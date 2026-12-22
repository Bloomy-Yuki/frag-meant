"""The ``frag:<id>`` comments that tie source snippets to markdown fragments.

A marker is a whole-line comment directly above the snippet it names::

    # frag:3f9a1c2e
    def load_config(path):
        ...

Markers are recognised only when tree-sitter says the line really is a
comment, so a string that happens to contain ``# frag:...`` is never touched.

The fragmenter never edits code around markers. It strips every marker,
chunks the clean text, then writes the markers back in the right places. Before
anything is written, the old and new files are parsed and compared
(``parsing.tree_signature``, plus ``ast`` for Python; the token stream for Lean). If anything other than
comments changed, the file is left alone.
"""

from __future__ import annotations

import ast
import hashlib
import re
import warnings
from dataclasses import dataclass, field

from .languages import Lang
from .parsing import end_row, is_comment, parse, start_row, tree_signature
from .textutil import detect_newline, indent_of, is_blank, split_lines, strip_eol

ID_LEN = 8
MARKER_LINE_RE = re.compile(
    r"^[ \t]*(?:#|//|--|;+|%|!|/\*|<!--|\(\*)[ \t]*frag:(?P<id>[0-9a-f]{8})[ \t]*(?:\*/|-->|\*\))?[ \t]*$"
)
ID_RE = re.compile(r"\bfrag:([0-9a-f]{8})\b")

_ENCODING_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")
_DOCKER_DIRECTIVE_RE = re.compile(r"^#\s*(syntax|escape|check)\s*=", re.I)


@dataclass
class MarkerScan:
    """A source file with its markers lifted out."""

    clean: str
    clean_lines: list[str]
    newline: str
    # clean row -> ids of the markers that sat directly above that row
    before: dict[int, list[str]] = field(default_factory=dict)
    count: int = 0


def scan(text: str, tree) -> MarkerScan:
    lines = split_lines(text)
    rows: dict[int, str] = {}
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if is_comment(node):
            r = start_row(node)
            if r == end_row(node) and r < len(lines):
                m = MARKER_LINE_RE.match(strip_eol(lines[r]))
                if m:
                    rows[r] = m.group("id")
            continue
        stack.extend(node.children)
    clean_lines: list[str] = []
    before: dict[int, list[str]] = {}
    for i, line in enumerate(lines):
        if i in rows:
            before.setdefault(len(clean_lines), []).append(rows[i])
            continue
        clean_lines.append(line)
    # A file whose last line was a marker loses its final newline otherwise.
    if clean_lines and lines and not lines[-1].endswith("\n") and clean_lines[-1].endswith("\n") \
            and (len(lines) - 1) in rows:
        clean_lines[-1] = clean_lines[-1].rstrip("\r\n")
    return MarkerScan("".join(clean_lines), clean_lines, detect_newline(text), before, len(rows))


def new_id(seed: str, *used: set[str]) -> str:
    salt = 0
    while True:
        h = hashlib.sha256(f"{seed}\0{salt}".encode("utf-8", "surrogatepass")).hexdigest()[:ID_LEN]
        if not any(h in ids for ids in used):
            return h
        salt += 1


def preamble_end(lines: list[str], lang: Lang) -> int:
    """First row after lines that must stay at the very top of the file."""
    row = 0
    if row < len(lines) and lines[row].startswith("#!"):
        row += 1
    if lang.name == "python":
        for r in (0, 1):
            if r < len(lines) and r >= row and _ENCODING_RE.match(lines[r]):
                row = r + 1
    if lang.name == "php":
        for r in range(row, min(len(lines), row + 3)):
            if lines[r].lstrip().startswith("<?"):
                row = r + 1
                break
    if lang.name == "dockerfile":
        while row < len(lines) and _DOCKER_DIRECTIVE_RE.match(lines[row]):
            row += 1
    if lang.name in ("xml", "html") and row < len(lines) and lines[row].lstrip().startswith("<?xml"):
        row += 1
    return row


def first_code_row(lines: list[str], start: int, end: int, comment_rows: set[int]) -> int:
    for r in range(start, end + 1):
        if not is_blank(lines[r]) and r not in comment_rows:
            return r
    return end


@dataclass
class Annotation:
    text: str                  # what the file should contain
    clean_to_final: list[int]  # clean row -> row in ``text``
    status: str                # unchanged | annotated | partial | verify-failed | disabled
    detail: str = ""


def marker_row(block, lines: list[str], lang: Lang, is_first: bool) -> int:
    row = block.start
    if is_first:
        row = max(row, preamble_end(lines, lang))
    return min(row, block.end + 1)


def render(scan_: MarkerScan, placements: list[tuple[int, str]], lang: Lang) -> tuple[str, list[int]]:
    """Insert ``(row, id)`` markers above clean rows; return text and row map."""
    lines = scan_.clean_lines
    by_row: dict[int, list[str]] = {}
    for row, frag_id in placements:
        by_row.setdefault(row, []).append(frag_id)
    out: list[str] = []
    mapping: list[int] = []
    nl = scan_.newline
    for i in range(len(lines) + 1):
        for frag_id in by_row.get(i, []):
            ref = lines[i] if i < len(lines) else ""
            if is_blank(ref):
                ref = next((lines[j] for j in range(i, len(lines)) if not is_blank(lines[j])), "")
            if i == len(lines) and out and not out[-1].endswith("\n"):
                out[-1] += nl
            out.append(f"{indent_of(ref)}{lang.marker(frag_id)}{nl}")
        if i < len(lines):
            mapping.append(len(out))
            out.append(lines[i])
    return "".join(out), mapping


def _python_ast_equal(a: str, b: str) -> bool | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ta = ast.dump(ast.parse(a))
            tb = ast.dump(ast.parse(b))
    except (SyntaxError, ValueError, RecursionError):
        return None  # syntax our interpreter does not know; rely on tree-sitter
    return ta == tb


def same_program(lang: Lang, a: str, b: str) -> tuple[bool, str]:
    """True if ``a`` and ``b`` differ only in comments / whitespace."""
    if lang.name == "lean":
        from . import lean

        same = lean.signature(lean.parse(a)) == lean.signature(lean.parse(b))
        return same, "" if same else "tokens changed"
    try:
        sa = tree_signature(parse(lang.name, a), a.encode("utf-8"))
        sb = tree_signature(parse(lang.name, b), b.encode("utf-8"))
    except Exception as exc:  # pragma: no cover - parser crash
        return False, f"parser error: {exc}"
    if sa != sb:
        return False, "syntax tree changed"
    if lang.name == "python":
        eq = _python_ast_equal(a, b)
        if eq is False:
            return False, "python AST changed"
    return True, ""


def _safe(lang: Lang, scan_: MarkerScan, text: str, n_markers: int) -> tuple[bool, str]:
    """The program is unchanged, and every marker can be found (and stripped) again."""
    ok, why = same_program(lang, scan_.clean, text)
    if ok and scan(text, parse(lang.name, text)).count != n_markers:
        return False, "a marker would end up inside a comment"
    return ok, why


def annotate(scan_: MarkerScan, original: str, units, lang: Lang, enabled: bool) -> Annotation:
    """Compute the annotated text for ``units`` (whose blocks already have ids)."""
    lines = scan_.clean_lines
    blocks = [b for u in units for b in u.blocks]
    if not enabled:
        # Keep the file as is; map clean rows onto it.
        final = original
        mapping = _map_rows_to(original, scan_)
        return Annotation(final, mapping, "disabled")
    placements = [
        (marker_row(b, lines, lang, i == 0), b.id) for i, b in enumerate(blocks)
    ]
    text, mapping = render(scan_, placements, lang)
    if text == original:
        return Annotation(text, mapping, "unchanged")
    ok, why = _safe(lang, scan_, text, len(placements))
    if ok:
        return Annotation(text, mapping, "annotated")
    # Fall back to one marker per unit (outside of function bodies).
    first_ids = {u.blocks[0].id for u in units}
    reduced = [p for p in placements if p[1] in first_ids]
    text2, mapping2 = render(scan_, reduced, lang)
    ok2, _ = _safe(lang, scan_, text2, len(reduced))
    if ok2:
        if text2 == original:
            return Annotation(text2, mapping2, "unchanged", why)
        return Annotation(text2, mapping2, "partial", why)
    return Annotation(original, _map_rows_to(original, scan_), "verify-failed", why)


def _map_rows_to(original: str, scan_: MarkerScan) -> list[int]:
    """Clean rows -> rows of the original text (which still has its markers)."""
    mapping: list[int] = []
    row = 0
    for i in range(len(scan_.clean_lines)):
        row += len(scan_.before.get(i, []))
        mapping.append(row)
        row += 1
    return mapping

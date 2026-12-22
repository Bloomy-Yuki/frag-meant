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
(``parsing.tree_signature``, plus ``ast`` for Python), and the new file is
stripped again to prove that this gives back the exact original. Markers that
fail either check are left out.
"""

from __future__ import annotations

import ast
import hashlib
import re
import warnings
from dataclasses import dataclass, field
from functools import lru_cache

from .languages import Lang
from .parsing import end_row, is_comment, parse, start_row, tree_signature
from .textutil import detect_newline, indent_of, is_blank, split_lines, strip_eol

ID_LEN = 8
MARKER_LINE_RE = re.compile(
    r"^[ \t]*(?:#|//|--|;+|%|!|/\*|<!--|\(\*)[ \t]*frag:(?P<id>[0-9a-f]{8})[ \t]*(?:\*/|-->|\*\))?[ \t]*$"
)
ID_RE = re.compile(r"\bfrag:([0-9a-f]{8})\b")

# Openers of comments that can span lines. A marker look-alike inside one is text.
_BLOCK_OPENERS = ("/*", "/+", "/-", "<!--", "(*", "{-", "#|", "#=", "#[", "--[", "%{", "=", '"""', "'''")

# Lines that only work at the very top of a file, so the first marker goes below them.
_TOP_LINES = {
    "ruby": re.compile(r"^#.*\b(?:(?:en)?coding|frozen[_-]string[_-]literal|warn[_-]indent|"
                       r"shareable[_-]constant[_-]value|typed)\s*:", re.I),
    "php": re.compile(r"^\s*<\?"),
    "dockerfile": re.compile(r"^#\s*(?:syntax|escape|check)\s*=", re.I),
    "xml": re.compile(r"^\s*<\?xml", re.I),
    "html": re.compile(r"^\s*<(?:\?xml|!doctype)", re.I),
    "css": re.compile(r"^@charset\b"),
    "scss": re.compile(r"^@charset\b"),
    "less": re.compile(r"^@charset\b"),
    "yaml": re.compile(r"^(?:#cloud-config|%YAML)"),
    "tcl": re.compile(r"^#%Module"),
}
_PY_ENCODING_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")
# Jest, Prettier and Flow only read these from a comment that starts the file.
_JS_PRAGMA_RE = re.compile(r"@(?:jest|vitest)-|@(?:no)?(?:format|prettier|flow)\b|@jsx")


@dataclass
class MarkerScan:
    """A source file with its markers lifted out."""

    clean: str
    clean_lines: list[str]
    newline: str
    # clean row -> ids of the markers that sat directly above that row
    before: dict[int, list[str]] = field(default_factory=dict)
    rows: list[int] = field(default_factory=list)   # clean row -> row in the scanned text
    count: int = 0


def _is_comment_line(line: str, lang: Lang) -> bool:
    text = line.lstrip()
    return text.startswith(lang.comment) or (lang.comment == "//" and text.startswith("/*"))


def scan(text: str, tree, lang: Lang | None = None) -> MarkerScan:
    lines = split_lines(text)
    markers: dict[int, str] = {}
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if not is_comment(node):
            stack.extend(node.children)
            continue
        r1, r2 = start_row(node), min(end_row(node), len(lines) - 1)
        # Some grammars (Haskell, Elm ...) join consecutive line comments into one node.
        if r1 == r2 or not lines[r1].lstrip().startswith(_BLOCK_OPENERS):
            for r in range(r1, r2 + 1):
                m = MARKER_LINE_RE.match(strip_eol(lines[r]))
                if m:
                    markers[r] = m.group("id")
    gaps: set[int] = set()   # the blank line ``render`` puts between a marker and a doc comment
    if lang is not None and lang.doc_comments:
        gaps = {r + 1 for r in markers
                if r + 2 < len(lines) and is_blank(lines[r + 1]) and _is_comment_line(lines[r + 2], lang)}
    out = MarkerScan("", [], detect_newline(text), count=len(markers))
    for i, line in enumerate(lines):
        if i in markers:
            out.before.setdefault(len(out.clean_lines), []).append(markers[i])
        elif i not in gaps:
            out.rows.append(i)
            out.clean_lines.append(line)
    # A file whose last line was a marker loses its final newline otherwise.
    if out.clean_lines and len(lines) - 1 in markers and not lines[-1].endswith("\n"):
        out.clean_lines[-1] = out.clean_lines[-1].rstrip("\r\n")
    out.clean = "".join(out.clean_lines)
    return out


def new_id(seed: str, *used: set[str]) -> str:
    salt = 0
    while True:
        h = hashlib.sha256(f"{seed}\0{salt}".encode("utf-8", "surrogatepass")).hexdigest()[:ID_LEN]
        if not any(h in ids for ids in used):
            return h
        salt += 1


def preamble_end(lines: list[str], lang: Lang) -> int:
    """First row after the lines that must stay at the very top of the file."""
    row = 1 if lines and lines[0].startswith("#!") else 0
    if lang.name == "python":
        for r in (0, 1):  # PEP 263: only the first two lines count
            if row <= r < len(lines) and _PY_ENCODING_RE.match(lines[r]):
                row = r + 1
    top = _TOP_LINES.get(lang.name)
    while top and row < len(lines) and (top.match(lines[row]) or (row == 0 and is_blank(lines[0]) and len(lines) > 1
                                                                  and top.match(lines[1]))):
        row += 1
    if lang.fam == "js" and not lang.comment_close:
        r = row
        while r < len(lines) and is_blank(lines[r]):
            r += 1
        if r < len(lines) and lines[r].lstrip().startswith("/*"):
            z = r
            while z < len(lines) - 1 and "*/" not in lines[z]:
                z += 1
            if _JS_PRAGMA_RE.search("".join(lines[r:z + 1])):
                row = z + 1
    return row


def first_code_row(lines: list[str], start: int, end: int, comment_rows) -> int:
    for r in range(start, end + 1):
        if not is_blank(lines[r]) and r not in comment_rows:
            return r
    return end


@dataclass
class Annotation:
    text: str                  # what the file should contain
    clean_to_final: list[int]  # clean row -> row in ``text``
    status: str                # unchanged | annotated | partial | verify-failed | disabled
    placed: set[str] = field(default_factory=set)   # ids whose marker is in ``text``
    detail: str = ""


def marker_row(block, lines: list[str], lang: Lang, is_first: bool) -> int:
    """The row to put a block's marker above: its first line that is not blank."""
    row = block.start
    if is_first:
        row = max(row, preamble_end(lines, lang))
    while row < block.end and is_blank(lines[row]):
        row += 1
    return min(row, block.end + 1)


def render(scan_: MarkerScan, placements: list[tuple[int, str]], lang: Lang) -> tuple[str, list[int]]:
    """Insert ``(row, id)`` markers above clean rows; return text and row map.

    Where plain comments above a definition are its documentation (Go, Ruby ...),
    a blank line keeps the marker out of the docs. It also stops gofmt from
    moving the marker to the end of the doc comment.
    """
    lines = scan_.clean_lines
    by_row: dict[int, list[str]] = {}
    for row, frag_id in placements:
        by_row.setdefault(row, []).append(frag_id)
    out: list[str] = []
    mapping: list[int] = []
    nl = scan_.newline
    for i in range(len(lines) + 1):
        for frag_id in by_row.get(i, ()):
            ref = lines[i] if i < len(lines) else ""
            if i == len(lines) and out and not out[-1].endswith("\n"):
                out[-1] += nl
            out.append(f"{indent_of(ref)}{lang.marker(frag_id)}{nl}")
        if i < len(lines):
            if i in by_row and lang.doc_comments and _is_comment_line(lines[i], lang):
                out.append(nl)
            mapping.append(len(out))
            out.append(lines[i])
    return "".join(out), mapping


@lru_cache(maxsize=4)
def _python_ast(text: str) -> str | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.dump(ast.parse(text))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None  # syntax our interpreter does not know; rely on tree-sitter


@lru_cache(maxsize=4)
def _signature(lang_name: str, text: str) -> list:
    return tree_signature(parse(lang_name, text), text.encode("utf-8"))


def same_program(lang: Lang, a: str, b: str) -> tuple[bool, str]:
    """True if ``a`` and ``b`` differ only in comments / whitespace."""
    if lang.name == "lean":
        from . import lean

        same = lean.signature(lean.parse(a)) == lean.signature(lean.parse(b))
        return same, "" if same else "tokens changed"
    try:
        if _signature(lang.name, a) != _signature(lang.name, b):
            return False, "syntax tree changed"
    except Exception as exc:  # pragma: no cover - parser crash
        return False, f"parser error: {exc}"
    if lang.name == "python":
        ta, tb = _python_ast(a), _python_ast(b)
        if ta is not None and tb is not None and ta != tb:
            return False, "python AST changed"
    return True, ""


def _safe(lang: Lang, scan_: MarkerScan, text: str, n_markers: int) -> tuple[bool, str]:
    """The program is unchanged, and stripping the markers gives back the original."""
    ok, why = same_program(lang, scan_.clean, text)
    if ok:
        again = scan(text, parse(lang.name, text), lang)
        if again.count != n_markers or again.clean != scan_.clean:
            return False, "a marker would not be readable as a comment"
    return ok, why


def _placeable(placements: list, ok) -> list:
    """Leave out the few markers that cannot be placed safely; keep the rest."""
    if not placements or ok(placements):
        return placements
    if len(placements) == 1:
        return []
    mid = len(placements) // 2
    left, right = _placeable(placements[:mid], ok), _placeable(placements[mid:], ok)
    return left + right if ok(left + right) else max(left, right, key=len)


def annotate(scan_: MarkerScan, original: str, units, lang: Lang, enabled: bool) -> Annotation:
    """Compute the annotated text for ``units`` (whose blocks already have ids)."""
    lines = scan_.clean_lines
    blocks = [b for u in units for b in u.blocks]
    present = {i for ids in scan_.before.values() for i in ids}
    if not enabled:  # keep the file as it is
        return Annotation(original, scan_.rows, "disabled", present)
    wanted = [(marker_row(b, lines, lang, i == 0), b.id) for i, b in enumerate(blocks)]
    text, mapping = render(scan_, wanted, lang)
    if text == original:
        return Annotation(text, mapping, "unchanged", {b.id for b in blocks})
    ok, why = _safe(lang, scan_, text, len(wanted))
    if ok:
        return Annotation(text, mapping, "annotated", {b.id for b in blocks})
    placements = _placeable(wanted, lambda p: _safe(lang, scan_, render(scan_, p, lang)[0], len(p))[0])
    if not placements:
        return Annotation(original, scan_.rows, "verify-failed", present, why)
    text, mapping = render(scan_, placements, lang)
    return Annotation(text, mapping, "partial", {frag_id for _, frag_id in placements}, why)

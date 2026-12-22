"""Lean 4 support: lexer, command scanner, chunker and dependency links.

Lean's syntax is extensible, so no fixed grammar can parse it: the tree-sitter
grammar reports errors on most files that use Mathlib notation. We don't need
a full parse. We need to know

* what is a comment or a string (block comments nest, ``x'`` is a name),
* where each top-level command (``theorem``, ``def``, ``open`` ...) starts,
* where a theorem's statement ends and its proof begins,
* which namespace and ``open``s a name is resolved in.

``parse`` returns a ``LeanTree``. Its ``root_node`` only holds the comments,
which is all that ``markers.scan`` and ``Chunker.comment_rows`` look at.

Known limits: commands are found by their keyword at the start of a line, so a
project's own command macros are read as part of the command above them, and
links are name-based: ``D.foo`` is followed when ``D`` has a declared type (a
binder or ``variable``), but not when Lean has to infer the type.
"""

from __future__ import annotations

import bisect
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .chunker import Block, Chunker, Item, Unit
from .textutil import indent_of, is_blank, one_line, slugify

# --------------------------------------------------------------------------
# Lexer
# --------------------------------------------------------------------------

_LEX_RE = re.compile(r"--|/-|\"|'|«|r#*\"")
_NEST_RE = re.compile(r"/-|-/")
_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"', re.S)
_CHAR_RE = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)|[^\\'\n])'")
_NOT_NL_RE = re.compile(r"[^\n]")
_STR = "\x01"  # stands for string contents in ``LeanTree.masked``


@dataclass(slots=True)
class CommentNode:
    type: str
    start_point: tuple[int, int]
    end_point: tuple[int, int]
    children: tuple = ()


@dataclass(slots=True)
class _Root:
    children: list
    type: str = "source_file"


@dataclass
class LeanTree:
    text: str
    masked: str                                  # same length; comments blanked, strings filled
    spans: list[tuple[str, int, int]]            # ("comment" | "doc" | "string", start, end)
    line_starts: list[int]
    root_node: _Root = field(default_factory=lambda: _Root([]))

    def row(self, offset: int) -> int:
        return bisect.bisect_right(self.line_starts, offset) - 1


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in "_'!?"


def _lex(text: str) -> list[tuple[str, int, int]]:
    spans = []
    pos, n = 0, len(text)
    while True:
        m = _LEX_RE.search(text, pos)
        if m is None:
            return spans
        a, tok = m.start(), m.group()
        after_ident = a > 0 and _is_ident_char(text[a - 1])
        if tok == "--":
            z = text.find("\n", a)
            z = n if z < 0 else z
            spans.append(("comment", a, z))
        elif tok == "/-":
            depth, z = 1, a + 2
            while depth:
                k = _NEST_RE.search(text, z)
                if k is None:
                    z = n
                    break
                depth += 1 if k.group() == "/-" else -1
                z = k.end()
            spans.append(("doc" if text.startswith(("/--", "/-!"), a) else "comment", a, z))
        elif tok == "«":
            z = text.find("»", a)
            z = a + 1 if z < 0 else z + 1
        elif tok == "'":
            k = None if after_ident else _CHAR_RE.match(text, a)
            z = k.end() if k else a + 1
            if k:
                spans.append(("string", a, z))
        elif tok[0] == "r" and not after_ident:
            close = '"' + "#" * (len(tok) - 2)
            z = text.find(close, m.end())
            z = n if z < 0 else z + len(close)
            spans.append(("string", a, z))
        else:
            a = m.end() - 1  # the quote (``bar"`` is a name followed by a string)
            k = _STRING_RE.match(text, a)
            z = k.end() if k else n
            spans.append(("string", a, z))
        pos = z


def parse(text: str) -> LeanTree:
    spans = _lex(text)
    out, pos = [], 0
    for kind, a, z in spans:
        out += [text[pos:a], _NOT_NL_RE.sub(_STR if kind == "string" else " ", text[a:z])]
        pos = z
    out.append(text[pos:])
    starts = [0]
    starts += [m.end() for m in re.finditer("\n", text)]
    tree = LeanTree(text, "".join(out), spans, starts)

    def point(offset: int) -> tuple[int, int]:
        row = tree.row(offset)
        return row, len(text[starts[row]:offset].encode("utf-8", "surrogatepass"))

    tree.root_node.children = [
        CommentNode("doc_comment" if kind == "doc" else "comment", point(a), point(z))
        for kind, a, z in spans if kind != "string"
    ]
    return tree


def signature(tree: LeanTree) -> list[str]:
    """Every token, with plain comments dropped. Doc comments and strings are kept verbatim."""
    out: list[str] = []
    pos = 0
    for kind, a, z in tree.spans:
        out += tree.text[pos:a].split()
        if kind != "comment":
            out.append(tree.text[a:z])
        pos = z
    return out + tree.text[pos:].split()


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

_PART = r"(?:«[^»\n]*»|[^\W\d][\w'!?]*)"
IDENT_RE = re.compile(rf"{_PART}(?:\.{_PART})*")
_REF_RE = re.compile(rf"(?<![\w.'!?»]){_PART}(?:\.{_PART})*")

THEOREMS = {"theorem", "lemma"}
DEFS = {"def", "abbrev", "instance", "structure", "class", "inductive", "coinductive",
        "irreducible_def", "example"}
ASSUMED = {"axiom", "opaque", "constant"}      # taken on trust: always get their own page
DECLS = THEOREMS | DEFS | ASSUMED
IMPORTS = {"import", "prelude", "module"}
CONTEXT = {"namespace", "section", "end", "open", "variable", "universe", "set_option", "omit", "include"}
META = {
    "attribute", "export", "alias", "macro", "macro_rules", "syntax", "notation", "notation3", "infix",
    "infixl", "infixr", "prefix", "postfix", "elab", "elab_rules", "declare_syntax_cat", "initialize",
    "builtin_initialize", "run_cmd", "run_elab", "run_meta", "simproc", "dsimproc", "deriving",
    "unseal", "seal", "add_decl_doc", "library_note", "register_simp_attr", "register_option",
}
MODIFIERS = {"private", "protected", "public", "noncomputable", "unsafe", "partial", "nonrec",
             "local", "scoped", "meta"}
_PREFIXABLE = {"open", "set_option", "omit", "include", "variable", "attribute", "universe", "notation"}
_KEYWORDS = DECLS | IMPORTS | CONTEXT | META | {"mutual"}
_STARTERS = _KEYWORDS | MODIFIERS
# Reserved words that cannot start a line inside a term or a tactic block, so
# they start a command even when they are indented.
_STRONG = {"theorem", "lemma", "def", "abbrev", "structure", "inductive", "axiom", "namespace", "section"}

_START_RE = re.compile(r"[ \t]*(?:(?P<attr>@\[)|(?P<hash>#[a-z]\w*)|(?P<word>[A-Za-z_]\w*)(?![\w'.!?]))")
_WORD_RE = re.compile(r"#?[A-Za-z_]\w*")
_IN_NEXT_RE = re.compile(
    r"\sin\s+(?=@\[|(?:" + "|".join(sorted(_STARTERS, key=len, reverse=True)) + r")\b)")
_ENDS_IN_RE = re.compile(r"\sin\s*$")
_OPENERS, _CLOSERS = "([{⟨⦃", ")]}⟩⦄"
_BRACKET_RE = re.compile(r"[()\[\]{}⟨⟩⦃⦄]")
_SIG_RE = re.compile(
    r"[()\[\]{}⟨⟩⦃⦄]|:=|(?<![\w.'])(?:let|have|letI|haveI|let_fun|where|match)(?![\w'])|^[ \t]*\|(?=\s)", re.M)
_BINDER_RE = re.compile(
    r"[(\[{⦃]\s*(?P<a>[^()\[\]{}⦃⦄:=,\n]+?)\s*:(?!=)"
    r"|(?<![\w.'])(?:fun|λ|intro|intros|rintro|have|let|set|suffices|choose|ext|funext|rename_i|generalize)\s+"
    r"(?P<b>[^:=,\n↦∈<≤>≥|]*)"
    r"|(?<![\w.'])(?:obtain|with)\s+(?P<c>[^:=\n]*)"
    r"|[∀∃λ∑∏⋃⋂⨆⨅∫]\!?\s*(?P<d>[^:=,\n∈<≤>≥|]*)")

_TYPED_RE = re.compile(
    rf"(?:[(\[{{⦃]|[∀∃λ]|(?<![\w.'])fun\s)\s*(?P<names>{_PART}(?:\s+{_PART})*)\s*:\s*(?P<type>{_PART}(?:\.{_PART})*)")


@dataclass
class Head:
    """One declaration name and where its keyword is."""
    kw: str
    name: str
    offset: int             # of the keyword
    name_end: int           # just past the name (or the keyword)


@dataclass
class Command:
    start: int              # offsets into the text
    end: int
    kw: str
    heads: list[Head]
    row: int                # first row
    end_row: int            # last row holding code
    ns: tuple[str, ...] = ()
    opens: tuple[str, ...] = ()
    variables: frozenset = frozenset()
    types: dict = field(default_factory=dict)   # variable -> head of its declared type


def _skip_brackets(s: str, i: int) -> int:
    """``i`` is at an opening bracket: the offset just past its partner."""
    depth = 0
    for m in _BRACKET_RE.finditer(s, i):
        depth += 1 if m.group() in _OPENERS else -1
        if depth == 0:
            return m.end()
    return len(s)


def _open_names(text: str) -> list[str]:
    text = re.split(r"\(|\bhiding\b|\brenaming\b", text)[0]
    return [n for n in IDENT_RE.findall(text) if n != "scoped"]


def _head(s: str, i: int = 0) -> tuple[Head | None, list[str]]:
    """The main keyword of a command, looking past attributes, modifiers and ``open X in``."""
    opens: list[str] = []
    while True:
        while i < len(s) and s[i].isspace():
            i += 1
        if s.startswith("@[", i):
            i = _skip_brackets(s, i + 1)
            continue
        m = _WORD_RE.match(s, i)
        if m is None:
            # Text we cannot read is still a command. Calling it an unfinished
            # prefix would make it swallow every command below it.
            return (Head("attribute", "", i, i) if i < len(s) else None), opens
        w = m.group()
        if w in MODIFIERS:
            i = m.end()
            if s.startswith("[", i):  # ``scoped[Namespace] attribute ...``
                i = _skip_brackets(s, i)
            continue
        if w in _PREFIXABLE:
            nxt = _IN_NEXT_RE.search(s, m.end())
            if nxt:
                if w == "open":
                    opens += _open_names(s[m.end():nxt.start()])
                i = nxt.end()
                continue
        end = m.end()
        if w == "class":  # ``class inductive``
            k = re.compile(r"\s+inductive\b").match(s, end)
            end = k.end() if k else end
        name = ""
        if w in DECLS and w != "example":
            j = end
            while j < len(s) and s[j].isspace():
                j += 1
            if w == "instance" and s.startswith("(priority", j):
                j = _skip_brackets(s, j)
                while j < len(s) and s[j].isspace():
                    j += 1
            k = IDENT_RE.match(s, j)
            if k:
                name, end = k.group(), k.end()
        return Head(w, name, m.start(), end), opens


def _starts(tree: LeanTree) -> list[tuple[int, int, str]]:
    """``(row, indent, word)`` of every line that may start a command."""
    out = []
    text, masked, starts = tree.text, tree.masked, tree.line_starts
    for row, a in enumerate(starts):
        m = _START_RE.match(masked, a)
        if m is None:
            continue
        word = m.group("word") or m.group("hash") or "@["
        if m.group("word"):
            if word not in _STARTERS:
                continue
            rest = masked[m.end():starts[row + 1] if row + 1 < len(starts) else len(masked)]
            if word == "deriving" and not re.match(r"\s+(?:noncomputable\s+)?instance\b", rest):
                continue  # the ``deriving`` clause of a structure
            if word in ("module", "prelude") and rest.strip():
                continue
        line = text[a:m.end()]
        out.append((row, len(line) - len(line.lstrip(" \t")), word))
    return out


def scan_commands(tree: LeanTree) -> list[Command]:
    masked, starts = tree.masked, tree.line_starts
    raw: list[tuple[int, int, list[int]]] = []   # (start, end, offsets of inner starts for ``mutual``)
    cur = cur_indent = depth = 0
    active = in_mutual = closed = False
    inner: list[int] = []
    seen = 0

    def pending(at: int) -> bool:
        """The current command so far is only a prefix (attributes, ``open X in``)."""
        head, _ = _head(masked[cur:at])
        return head is None or bool(
            head.kw in _PREFIXABLE and _ENDS_IN_RE.search(masked, max(cur, at - 400), at))

    for row, indent, word in _starts(tree):
        at = starts[row]
        if active:
            for m in _BRACKET_RE.finditer(masked, seen, at):
                depth += 1 if m.group() in _OPENERS else -1
            seen = at
            if in_mutual and not closed:
                if word == "end" and indent <= cur_indent:
                    closed = True
                else:
                    inner.append(at)
                continue
            if indent > cur_indent and not (word in _STRONG and depth <= 0):
                continue
            if pending(at):
                continue
            raw.append((cur, at, inner))
        active, cur, cur_indent, depth, seen, inner = True, at, indent, 0, at, []
        in_mutual, closed = word == "mutual", False
    if active:
        raw.append((cur, len(masked), inner))

    out: list[Command] = []
    scopes: list[tuple[str, int, frozenset, dict]] = []   # (namespace part or "", len(opens), variables, types)
    opens: list[str] = []
    variables: frozenset = frozenset()
    types: dict[str, str] = {}
    for a, z, inner in raw:
        body = masked[a:z]
        head, local_opens = _head(body)
        code_end = a + max(len(body.rstrip()) - 1, 0)
        if head is None:
            head = Head("attribute", "", 0, 0)
        heads = [head]
        if head.kw == "mutual":
            for i in inner:
                h, _ = _head(masked[i:z])
                if h is not None and h.kw in DECLS:
                    heads.append(Head(h.kw, h.name, h.offset + i - a, h.name_end + i - a))
        ns = tuple(s[0] for s in scopes if s[0])
        cmd = Command(a, z, head.kw, [Head(h.kw, h.name, h.offset + a, h.name_end + a) for h in heads],
                      tree.row(a), tree.row(code_end), ns, tuple(dict.fromkeys(opens + local_opens)), variables, types)
        out.append(cmd)
        rest = body[head.name_end:]
        k = re.compile(rf"[ \t]*({IDENT_RE.pattern})").match(rest)
        parts = _split_name(k.group(1)) if k else []
        if head.kw in ("namespace", "section"):
            for part in parts or [""]:
                scopes.append((part if head.kw == "namespace" else "", len(opens), variables, types))
        elif head.kw == "end":
            for _ in parts or [""]:
                if scopes:
                    _, n_opens, variables, types = scopes.pop()
                    del opens[n_opens:]
        elif head.kw == "open":
            opens += _open_names(rest)
        elif head.kw == "variable":
            variables = variables | binders(rest)
            types = types | typed_binders(rest)
    return out


def _split_name(name: str) -> list[str]:
    return re.findall(_PART, name)


def binders(masked: str) -> frozenset:
    """Names bound inside a command. They shadow project declarations."""
    out: set[str] = set()
    for m in _BINDER_RE.finditer(masked):
        out.update(p for p in re.findall(_PART, next(g for g in m.groups() if g is not None)))
    return frozenset(out)


def typed_binders(masked: str) -> dict[str, str]:
    """``(D : Data P)`` -> ``{"D": "Data"}``."""
    return {n: m.group("type") for m in _TYPED_RE.finditer(masked)
            for n in re.findall(_PART, m.group("names"))}


def proof_start(tree: LeanTree, cmd: Command) -> int | None:
    """First row of a theorem's proof, or None when it shares the statement's lines."""
    masked = tree.masked
    depth = nested = 0
    in_match = False
    for m in _SIG_RE.finditer(masked, cmd.heads[0].name_end, cmd.end):
        tok = m.group()
        if tok in _OPENERS:
            depth += 1
        elif tok in _CLOSERS:
            depth -= 1
        elif depth > 0:
            continue
        elif tok == "match":
            in_match = True      # its ``| ... =>`` arms belong to the statement
        elif tok.endswith("|"):  # pattern-matching equations: ``| 0, h => ...``
            if in_match:
                continue
            line_end = masked.find("\n", m.end())
            if "=>" in masked[m.end():line_end if line_end >= 0 else cmd.end]:
                return tree.row(m.end() - 1)
        elif tok == ":=" and nested:
            nested -= 1      # ``let x := 1`` inside the statement
        elif tok in (":=", "where"):
            row = tree.row(m.start())
            line_start = tree.line_starts[row]
            if not masked[line_start:m.start()].strip() and row > cmd.row:
                return row   # ``  := by`` on its own line
            return row + 1 if row < cmd.end_row else None
        else:
            nested += 1
    return None


# --------------------------------------------------------------------------
# Chunker
# --------------------------------------------------------------------------

_BAD_LEAD_RE = re.compile(r"[ \t]*(?:[)\]}⟩⦄,]|<;>|:=|(?:by|then|else|from|using|at|with|in|end)\b)")


class LeanChunker(Chunker):
    """Statement and proof become separate blocks: the kernel checks the proof,
    but only a person can check that the statement says the right thing."""

    def __init__(self, text, tree: LeanTree, lang, opts=None):
        super().__init__(text, tree, lang, opts)
        self.commands = scan_commands(tree)
        self.by_row = {c.row: c for c in self.commands}
        # Rows that begin inside a string or a comment: a marker there would not be a comment.
        self.inside: set[int] = set()
        for _, a, z in tree.spans:
            r1, r2 = tree.row(a), tree.row(z - 1)
            self.inside.update(range(r1 + 1, r2 + 1))

    # -------------------------------------------------------------- items

    def _top_items(self) -> list[Item]:
        items: list[Item] = []
        for c in self.commands:
            if items and c.row <= items[-1].end:
                items[-1].end = max(items[-1].end, c.end_row)
                continue
            names = [h.name for h in c.heads if h.name]
            it = Item(c, c, c, c, code_start=c.row, end=c.end_row, name=names[0] if names else "",
                      names=names, keyword=c.kw)
            it.kind = ("import" if c.kw in IMPORTS else "context" if c.kw in CONTEXT
                       else "theorem" if c.kw in THEOREMS else "assumed" if c.kw in ASSUMED
                       else "definition" if c.kw in DECLS or c.kw == "mutual" else "other")
            it.display = names[0] if names else self._display(c)
            items.append(it)
        return self._fold_context(items)

    def _display(self, c: Command) -> str:
        a = c.heads[0].offset
        text = re.split(r":=|\bwhere\b|\n[ \t]*\n", self.tree.text[a:c.end], maxsplit=1)[0]
        return one_line(text, 60).replace("`", "'")

    def _fold_context(self, items: list[Item]) -> list[Item]:
        """``end X`` closes what came before it; ``namespace`` / ``open`` / ``variable``
        belong to the declaration they introduce. Long runs, and the setup right
        after the imports, stay separate."""
        out: list[Item] = []
        i = 0
        while i < len(items):
            if items[i].kind != "context":
                out.append(items[i])
                i += 1
                continue
            j = i
            while j < len(items) and items[j].kind == "context":
                j += 1
            run = items[i:j]
            i = j
            foldable = bool(out) and out[-1].kind != "import"
            while foldable and run and (run[0].keyword == "end" or j == len(items)):
                out[-1].end = run.pop(0).end
            if not run:
                continue
            if foldable and items[j].kind != "other" and \
                    run[-1].end - run[0].code_start < 2 * self.o.small_lines:
                items[j].anchor = run[0].code_start
                continue
            for it in run:
                it.kind = "other"
            out += run
        return out

    # ------------------------------------------------------------ grouping

    def _category(self, item: Item) -> str:
        if item.kind == "import":
            return "import"
        if item.kind == "other":
            return "decl"
        if item.kind in ("theorem", "definition") and self._lines(item) <= self.o.small_lines:
            return f"small_{item.kind}"
        return "solo"

    def _group(self, items):
        groups: list[tuple[str, list[Item]]] = []
        for item in items:
            cat = self._category(item)
            if groups and groups[-1][0] == cat and cat != "solo" and (
                    not cat.startswith("small_") or len(groups[-1][1]) < self.o.pack_max):
                groups[-1][1].append(item)
            else:
                groups.append((cat, [item]))
        return groups

    # -------------------------------------------------------------- units

    def full_names(self, item: Item) -> list[str]:
        return [full_name(item.core, h.name) for h in item.core.heads if h.name]

    def _make_units(self, cat, group, start, end):
        if cat == "import":
            return super()._make_units(cat, group, start, end)
        symbols = [n for it in group for n in self.full_names(it)]
        if cat == "decl":
            blocks = self._budget_blocks(group, start, end, "commands", "commands", key="commands")
            shown = ", ".join(f"`{it.display}`" for it in group[:3]) + (" …" if len(group) > 3 else "")
            unit = Unit("commands", "", f"Commands: {shown}", "commands", blocks, symbols)
            unit.absorbable = sum(self._lines(it) for it in group) <= 2 * self.o.small_lines
        elif len(group) > 1:
            blocks = []
            for idx, it in enumerate(group):
                b_end = group[idx + 1].start - 1 if idx + 1 < len(group) else end
                blocks.append(self._block(it, start if idx == 0 else it.start, b_end, it.keyword))
            what = "theorems" if cat == "small_theorem" else "definitions"
            names = [it.display for it in group]
            unit = Unit(what, names[0], f"Short {what}: " + ", ".join(f"`{n}`" for n in names),
                        f"{slugify(names[0], 50)}-and-{len(names) - 1}-more", blocks, symbols)
        else:
            it = group[0]
            unit = Unit(it.keyword, it.name, f"`{it.display}` · {it.keyword}", slugify(it.display),
                        self._decl_blocks(it, start, end), symbols)
        parts = self._parts(unit)
        for p in parts:
            p.symbols = unit.symbols
        return parts

    def _block(self, it: Item, start: int, end: int, kind: str, part=None) -> Block:
        label = f"`{it.display}` — {kind}" + (f", part {part[0]}/{part[1]}" if part else "")
        key = f"{it.display}:{kind}" + (f"#{part[0]}" if part else "")
        return Block(start, end, kind, label, symbol=it.display, part=part, key=key)

    def _decl_blocks(self, it: Item, start: int, end: int) -> list[Block]:
        sections = [(it.keyword, start, end)]
        if it.kind == "theorem":
            row = proof_start(self.tree, it.core)
            if row is not None and row > it.code_start and it.core.end_row - row + 1 > self.o.small_lines:
                sections = [("statement", start, row - 1), ("proof", row, end)]
        blocks = []
        for kind, a, z in sections:
            pieces = self._pieces(a, z, -1)
            for n, (p, q) in enumerate(pieces, 1):
                blocks.append(self._block(it, p, q, kind, (n, len(pieces)) if len(pieces) > 1 else None))
        return blocks

    def _pieces(self, a: int, b: int, floor: int) -> list[tuple[int, int]]:
        """Cut at the outermost steps first, then inside steps that are still too long."""
        limit = self.o.max_block_lines
        if b - a + 1 <= limit + max(5, limit // 6):
            return [(a, b)]
        rows = []
        for r in range(a + 1, b + 1):
            line = self.lines[r]
            if r in self.comment_rows or r in self.inside or is_blank(line) or _BAD_LEAD_RE.match(line):
                continue
            indent = len(indent_of(line))
            if indent > floor:
                rows.append((indent, r))
        if not rows:
            return [(a, b)]
        level = min(rows)[0]
        cuts = []
        for indent, r in rows:
            if indent == level:
                while self.comment_rows.get(r - 1, a) > a:
                    r = self.comment_rows[r - 1]
                cuts.append(r)
        return [piece for p, q in self._greedy(a, b, cuts, limit) for piece in self._pieces(p, q, level)]


def full_name(cmd: Command, name: str) -> str:
    if name.startswith("_root_."):
        return name[len("_root_."):]
    return ".".join([*cmd.ns, name])


# --------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------

_IMPORT_RE = re.compile(rf"\bimport\s+(?:all\s+)?({IDENT_RE.pattern})")


def _resolve_module(module: str, from_rel: str, by_base: dict[str, list[str]]) -> str | None:
    path = "/".join(p.strip("«»") for p in _split_name(module)) + ".lean"
    hits = [r for r in by_base.get(posixpath.basename(path), []) if r == path or r.endswith("/" + path)]
    if not hits:
        return None
    here = from_rel.split("/")

    def shared(rel: str) -> int:  # several Lake packages may have a module of the same name
        n = 0
        for x, y in zip(rel.split("/"), here):
            if x != y:
                break
            n += 1
        return n

    return max(hits, key=lambda r: (shared(r), -len(r)))


def link(files, graph) -> None:
    """Add the Lean files' links to ``graph``. ``files``: FileFacts with ``lean`` set.

    A name resolves the way Lean does it: innermost namespace first, then the
    ``open``ed ones, and only to declarations that come earlier in the file or
    live in a (transitively) imported file.
    """
    by_base: dict[str, list[str]] = defaultdict(list)
    for f in files:
        by_base[posixpath.basename(f.rel)].append(f.rel)
    direct: dict[str, set[str]] = {}
    index: dict[str, list[tuple[str, int, object]]] = defaultdict(list)   # full name -> (rel, offset, block)
    spans = {}
    for f in files:
        direct[f.rel] = set()
        blocks = [b for u in f.units for b in u.blocks]
        starts = [b.start for b in blocks]
        spans[f.rel] = (starts, blocks)
        for c in f.lean.commands:
            if c.kw in IMPORTS:
                for module in _IMPORT_RE.findall(f.lean.tree.masked[c.start:c.end]):
                    target = _resolve_module(module, f.rel, by_base)
                    if target is None:
                        graph.file_externals.setdefault(f.rel, set()).add(module.split(".")[0])
                    elif target != f.rel:
                        direct[f.rel].add(target)
                continue
            for h in c.heads:
                if h.name:
                    row = f.lean.tree.row(h.offset)
                    block = blocks[bisect.bisect_right(starts, row) - 1]
                    index[full_name(c, h.name)].append((f.rel, h.offset, block))
        if direct[f.rel]:
            graph.file_uses.setdefault(f.rel, set()).update(direct[f.rel])

    candidates: dict[tuple, list] = {}

    def lookup(name: str, ns: tuple, opens: tuple, least: int = 1) -> list:
        """``(full name, entry)`` pairs, best first; at least ``least`` parts of the name must match."""
        key = (name, ns, opens, least)
        if key in candidates:
            return candidates[key]
        parts = _split_name(name)
        rooted = parts[0] == "_root_"
        if rooted:
            parts = parts[1:]
        spaces = [""] if rooted else [".".join(ns[:i]) for i in range(len(ns), -1, -1)]
        scopes = spaces + ([] if rooted else [f"{s}.{o}" if s else o for o in opens for s in spaces])
        found = []
        for k in range(len(parts), least - 1, -1):  # ``foo.symm`` -> ``foo``
            tail = ".".join(parts[:k])
            for s in scopes:
                full = f"{s}.{tail}" if s else tail
                found += [(full, entry) for entry in index.get(full, ())]
        candidates[key] = found
        return found

    def on_variable(name: str, types: dict, ns: tuple, opens: tuple, depth: int = 0) -> list:
        """``D.foo`` with ``D : Data P`` -> the entries of ``Data.foo``."""
        first, _, rest = name.partition(".")
        if not rest or first not in types or depth > 3:
            return []
        of = types[first]
        owner = on_variable(of, types, ns, opens, depth + 1) if of.partition(".")[0] in types \
            else lookup(of, ns, opens, len(_split_name(of)))
        if not owner:
            return []
        full = owner[0][0]
        return lookup(f"_root_.{full}.{rest}", (), (), len(_split_name(full)) + 1)

    for f in files:
        visible: set[str] = set()
        stack = list(direct[f.rel])
        while stack:
            rel = stack.pop()
            if rel not in visible:
                visible.add(rel)
                stack.extend(direct.get(rel, ()))
        tree = f.lean.tree
        starts, blocks = spans[f.rel]
        uses: dict[str, dict[str, str]] = defaultdict(dict)
        for c in f.lean.commands:
            if c.kw in IMPORTS or c.kw in ("namespace", "section", "end", "open", "set_option", "universe"):
                continue
            bound = c.variables | binders(tree.masked[c.start:c.end])
            types = c.types | typed_binders(tree.masked[c.start:c.end])
            own = {h.offset: h for h in c.heads}
            names = {h.name_end for h in c.heads if h.name}
            # ``theorem Foo.bar`` also sees the names in ``Foo``
            ns = c.ns + tuple(_split_name(c.heads[0].name)[:-1]) if c.heads[0].name else c.ns
            for m in _REF_RE.finditer(tree.masked, c.start, c.end):
                if m.end() in names or m.start() in own:
                    continue
                name = m.group()
                first = name.split(".", 1)[0]
                if first in bound or first in types:
                    found = on_variable(name, types, ns, c.opens)
                else:
                    found = lookup(name, ns, c.opens)
                best = None
                for _, (rel, offset, block) in found:
                    if rel == f.rel:
                        if offset < c.start:
                            best = block
                            break
                    elif rel in visible:
                        best = block
                        break
                if best is None:
                    continue
                src = blocks[bisect.bisect_right(starts, tree.row(m.start())) - 1]
                if best.id != src.id:
                    uses[src.id].setdefault(best.id, best.symbol)
        for bid, targets in uses.items():
            graph.uses[bid] = list(targets.items())

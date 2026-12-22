"""Turn a syntax tree into reviewable units and blocks.

Vocabulary
----------
item   one syntactic thing at one nesting level: an import, a function, a
       class, a statement. Items carry the line where their "attached"
       leading comments / decorators start.
unit   what becomes one markdown file: a function, a class, a group of
       imports, a run of module-level declarations, or a pack of small
       functions.
block  one code block inside a unit, with its own ``frag:<id>`` hash: a whole
       function, a class header, one method, a slice of a long body, ...

All line numbers are 0-based rows of the *clean* text (markers removed).
Units partition the file and blocks partition their unit, so every line of
the source shows up in exactly one code block.

The classification is deliberately grammar-agnostic: it works on naming
conventions shared by tree-sitter grammars (``*_declaration``, ``body``
fields, ``class_body`` ...) plus a handful of special cases (Go receivers,
Rust impls, C declarators, Dart split signatures, Elixir ``def`` calls).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .languages import Lang
from .parsing import (
    _row,
    end_col,
    end_row,
    find_body,
    is_comment,
    named_kids,
    node_text,
    start_col,
    start_row,
)
from .textutil import indent_of, is_blank, one_line, slugify, split_lines

# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------


@dataclass
class ChunkOptions:
    max_block_lines: int = 80     # split callables/statements longer than this
    max_md_lines: int = 300       # split a unit into several .md parts above this
    small_lines: int = 6          # functions this short get packed together
    pack_max: int = 10            # at most this many small functions per pack
    min_split_class_lines: int = 16  # classes shorter than this stay one block
    big_statement_lines: int = 15  # module-level statements longer than this get their own .md


# --------------------------------------------------------------------------
# Node classification tables
# --------------------------------------------------------------------------

PREFIX_TYPES = {
    "decorator", "attribute_item", "attribute", "annotation", "marker_annotation",
    "attribute_list", "attributes",
}
SIGNATURE_TYPES = {
    "function_signature", "method_signature", "getter_signature", "setter_signature",
    "constructor_signature", "factory_constructor_signature", "operator_signature",
}
NAMESPACE_TYPES = {
    "namespace_definition", "namespace_declaration", "internal_module", "module",
    "linkage_specification", "mod_item", "namespace_block",
}
PREAMBLE_TYPES = {"docstring", "php_tag", "inner_attribute_item", "shebang", "hash_bang_line"}

IMPORT_RE = re.compile(
    r"(?:^|_)(?:import|imports|include|use|using|require|package|extern_crate|"
    r"library|part|file_scoped_namespace)(?:_|$)"
)
# Imports that are ordinary calls: const x = require("x"), load(":b.bzl"), source ./lib.sh
IMPORT_TEXT_RE = re.compile(
    r"^\s*(?:(?:const|let|var|local)\s+[\w${}\s,:*]+=\s*)?(?:require(?:_relative)?|load)\s*\(?\s*['\"`]"
    r"|^\s*(?:source|\.)\s+\S"
)
IMPORT_CALL_RE = re.compile(r"(?:^|_)(?:call|call_expression|command|expression_statement|assignment|"
                            r"lexical_declaration|variable_declaration)$")
CALLABLE_RE = re.compile(
    r"(function|method|constructor|destructor|subroutine|procedure|macro_definition|"
    r"init_declaration|deinit_declaration|subscript_declaration|getter|setter|"
    r"operator_declaration|test_declaration|^def$|^fn$|_fn$|^func$|^fun_decl$)"
)
CALLABLE_EXCLUDE_RE = re.compile(
    r"(call|invocation|_type$|type_|parameter|argument|_body$|reference|_name$|_list$|"
    r"modifier|_expression$|_literal$|_identifier$|_specifier$|_clause$)"
)
CONTAINER_RE = re.compile(
    r"(class|struct|interface|trait|impl|enum|protocol|extension|object|record|union|"
    r"actor|mixin|companion|contract)"
)
CONTAINER_EXCLUDE_RE = re.compile(
    r"(_body$|_list$|_type$|_expression$|_reference$|_identifier$|_heritage$|_clause$|"
    r"_pattern$|parameter|_constraint|argument|^enum_variant$|_member$|_case$|_entry$|"
    r"_literal$|_name$|_selector)"
)
TYPE_RE = re.compile(r"(?:^|_)(?:type|typedef|typealias|alias)(?:_|$)")
DECL_TYPES = {"lexical_declaration", "variable_declaration", "variable_statement"}
FIELD_TYPES = {"public_field_definition", "field_definition", "property_declaration"}
FUNCTION_VALUE_TYPES = {
    "arrow_function", "function_expression", "function", "generator_function",
    "lambda", "lambda_expression", "anonymous_function",
}
DESCEND_RE = re.compile(
    r"^(?:statement_list|statements|block|body_statement|compound_statement|"
    r"function_body|statement_block|do_block|block_statement|declaration_list)$"
)
NAME_TYPES = {
    "identifier", "type_identifier", "field_identifier", "property_identifier",
    "simple_identifier", "constant", "name", "word", "scoped_identifier",
    "qualified_identifier", "dotted_name", "scoped_type_identifier",
    "namespace_identifier", "package_identifier", "private_property_identifier",
    "operator_name", "destructor_name", "tag_name", "simple_symbol",
}
CONTAINER_KEYWORDS = [
    "class", "struct", "interface", "trait", "impl", "enum", "protocol", "extension",
    "object", "record", "union", "actor", "mixin", "module", "namespace", "mod",
    "contract", "library", "typealias", "type",
]
ELIXIR_DEFS = {"def", "defp", "defmacro", "defmacrop", "defguard", "defguardp", "defdelegate", "test"}
ELIXIR_CONTAINERS = {"defmodule", "defprotocol", "defimpl", "describe"}


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass
class Item:
    node: object            # first node (includes decorator / attribute siblings)
    core: object            # the declaration node as it appears in the tree
    inner: object           # unwrapped declaration (no export/decorator wrapper)
    last: object            # last node (Dart: the separate function_body)
    code_start: int
    end: int
    kind: str = "other"     # import | callable | container | namespace | type | other
    name: str = ""
    names: list[str] = field(default_factory=list)
    keyword: str = ""
    qual: str = ""          # owner for Go receivers / C++ ``Foo::bar``
    display: str = ""
    default_export: bool = False
    start: int = -1         # first line including attached comments
    anchor: int = -1        # where comment attachment starts (namespace opener)
    ns: str = ""

    def all_names(self) -> list[str]:
        out = [self.name] if self.name else []
        out += [n for n in self.names if n and n not in out]
        return out


@dataclass
class Block:
    start: int
    end: int
    kind: str               # header | method | members | nested | function | part | statements | imports | <keyword>
    label: str              # markdown heading text (may contain `code`)
    symbol: str = ""        # qualified symbol, "." separated
    defines_top: list[str] = field(default_factory=list)
    defines_member: list[tuple[str, str]] = field(default_factory=list)
    container: str = ""     # qualified owner when this block lives in a class
    default_export: bool = False
    part: tuple[int, int] | None = None
    key: str = ""           # stable identity seed for new ids
    absorbed: list[str] = field(default_factory=list)   # ids of old blocks now inside this one
    # Filled in by the pipeline:
    id: str = ""
    code: str = ""
    sha: str = ""
    first_line: int = 0     # 1-based, in the annotated file (code only)
    last_line: int = 0


@dataclass
class Unit:
    kind: str               # imports | module-code | function | functions | method | statement | <keyword>
    name: str
    title: str
    slug: str
    blocks: list[Block]
    symbols: list[str] = field(default_factory=list)
    part: tuple[int, int] | None = None   # (i, n) when a big unit spans several .md files
    absorbable: bool = False              # tiny module-level code that can join a neighbour

    def __post_init__(self):
        self.symbols = list(dict.fromkeys(s for s in self.symbols if s))

    @property
    def label(self) -> str:
        """Title without the trailing ``· kind`` (for index tables)."""
        return self.title.split(" · ")[0]

    @property
    def start(self) -> int:
        return self.blocks[0].start

    @property
    def end(self) -> int:
        return self.blocks[-1].end


# --------------------------------------------------------------------------
# Chunker
# --------------------------------------------------------------------------


class Chunker:
    def __init__(self, text: str, tree, lang: Lang, opts: ChunkOptions | None = None):
        self.text = text
        self.tree = tree
        self.lang = lang
        self.o = opts or ChunkOptions()
        self.src = text.encode("utf-8")
        self.lines = split_lines(text)
        self.line_bytes = [line.encode("utf-8") for line in self.lines]
        self.nlines = len(self.lines)
        self.comment_rows = self._comment_rows()
        self.default_name = ""      # ``export default Foo`` / ``module.exports = Foo``

    # ---------------------------------------------------------------- utils

    def _t(self, node) -> str:
        return node_text(node, self.src)

    def _comment_rows(self) -> dict[int, int]:
        """Rows that hold nothing but comments -> first row of that comment."""
        rows: dict[int, int] = {}
        stack = [self.tree.root_node]
        while stack:
            node = stack.pop()
            if is_comment(node):
                r1, r2 = start_row(node), end_row(node)
                if r1 < self.nlines and r2 < self.nlines:
                    before = self.line_bytes[r1][: start_col(node)]
                    after_line = self.line_bytes[r2]
                    spills = r2 != _row(node.end_point)  # token ends with the newline
                    after = b"" if spills else after_line[end_col(node):]
                    if not before.strip() and not after.strip():
                        for r in range(r1, r2 + 1):
                            rows.setdefault(r, r1)
                continue
            stack.extend(node.children)
        return rows

    def _starts_line(self, node) -> bool:
        """True when nothing but whitespace precedes ``node`` on its first row."""
        row = start_row(node)
        if row >= self.nlines:
            return False
        return not self.line_bytes[row][: start_col(node)].strip()

    def _attach(self, anchor: int, floor: int) -> int:
        """Move ``anchor`` up over the comments that belong to it."""
        if anchor >= self.nlines:
            return anchor
        indent = len(indent_of(self.lines[anchor]))
        start = anchor
        row = anchor - 1
        while row >= floor:
            line = self.lines[row]
            if is_blank(line):
                row -= 1
                continue
            # A block comment is taken whole: its inner lines may be indented further.
            top = self.comment_rows.get(row)
            if top is not None and top >= floor and len(indent_of(self.lines[top])) <= indent:
                start = top
                row = top - 1
                continue
            break
        return start

    def _attach_all(self, items: list[Item], floor: int) -> None:
        prev_end = floor - 1
        for item in items:
            anchor = item.anchor if item.anchor >= 0 else item.code_start
            item.start = max(self._attach(anchor, prev_end + 1), prev_end + 1)
            prev_end = item.end

    # ------------------------------------------------------ classification

    def _unwrap(self, node):
        for _ in range(6):
            inner = None
            t = node.type
            if t == "decorated_definition":
                inner = node.child_by_field_name("definition")
            elif t in ("export_statement", "export_declaration"):
                inner = node.child_by_field_name("declaration")
                if inner is None:
                    kids = [c for c in named_kids(node) if c.type not in PREFIX_TYPES and c.type != "string"]
                    inner = kids[-1] if kids else None
            elif t in ("template_declaration", "ambient_declaration"):
                kids = [c for c in named_kids(node) if "parameter" not in c.type]
                inner = kids[-1] if kids else None
            elif t == "expression_statement":
                kids = named_kids(node)
                if len(kids) == 1 and kids[0].type in ("internal_module", "module"):
                    inner = kids[0]
            if inner is None or inner == node:
                break
            node = inner
        return node

    def _assigned_function(self, node):
        """``obj.method = function () {}`` / ``f = () => {}``: (left, function) or None."""
        if node.type != "expression_statement":
            return None
        kids = named_kids(node)
        if len(kids) != 1 or kids[0].type not in ("assignment_expression", "assignment"):
            return None
        left = kids[0].child_by_field_name("left")
        right = kids[0].child_by_field_name("right")
        if left is not None and right is not None and right.type in FUNCTION_VALUE_TYPES:
            return left, right
        return None

    def _module_exports(self, node):
        """The value of ``module.exports = value``, or None."""
        kids = named_kids(node) if node.type == "expression_statement" else []
        value = kids[0] if len(kids) == 1 else None
        found = False
        while value is not None and value.type == "assignment_expression":
            left = value.child_by_field_name("left")
            found = found or (left is not None and self._t(left) == "module.exports")
            value = value.child_by_field_name("right")
        return value if found else None

    def _function_value(self, node):
        """For ``const f = () => {}`` style declarations: the function node."""
        assigned = self._assigned_function(node)
        if assigned is not None:
            return assigned[1]
        decls = [c for c in named_kids(node) if c.type in ("variable_declarator", "init_declarator")]
        if len(decls) != 1:
            if node.type in FIELD_TYPES:
                value = node.child_by_field_name("value")
                if value is not None and value.type in FUNCTION_VALUE_TYPES:
                    return value
            return None
        value = decls[0].child_by_field_name("value")
        if value is not None and value.type in FUNCTION_VALUE_TYPES:
            return value
        return None

    def _keyword(self, node) -> str:
        for child in node.children:
            if not child.is_named:
                word = self._t(child)
                if word in CONTAINER_KEYWORDS:
                    return word
        t = node.type
        for kw in CONTAINER_KEYWORDS:
            if re.search(rf"(?:^|_){kw}(?:_|$)", t):
                return kw
        return re.sub(r"_(declaration|definition|item|specifier|statement)$", "", t).replace("_", " ")

    def _strip_generics(self, text: str) -> str:
        text = re.sub(r"<.*>", "", text)
        text = re.sub(r"\[.*\]", "", text)
        return text.strip().lstrip("*&").strip()

    def _declarator_name(self, node) -> str:
        cur = node.child_by_field_name("declarator")
        for _ in range(8):
            if cur is None:
                return ""
            if cur.type in NAME_TYPES or cur.type.endswith("identifier"):
                return self._t(cur)
            nxt = cur.child_by_field_name("declarator") or cur.child_by_field_name("name")
            if nxt is None:
                for child in cur.named_children:
                    if child.type in NAME_TYPES or child.type.endswith("identifier"):
                        return self._t(child)
                return ""
            cur = nxt
        return ""

    def _name_of(self, node) -> str:
        name = node.child_by_field_name("name")
        if name is not None:
            text = self._t(name)
            if name.type in ("string", "string_literal"):
                text = text.strip("\"'`")
            return text
        if node.type == "impl_item":
            ty = node.child_by_field_name("type")
            return self._strip_generics(self._t(ty)) if ty is not None else ""
        dname = self._declarator_name(node)
        if dname:
            return dname
        for child in named_kids(node):
            if child.type in ("variable_declarator", "init_declarator", "const_spec", "var_spec",
                              "type_spec", "type_alias", "assignment", "alias_declaration",
                              "type_definition", "variable_declaration", "property_declaration"):
                sub = self._name_of(child)
                if sub:
                    return sub
        left = node.child_by_field_name("left")
        if left is not None and left.type in NAME_TYPES:
            return self._t(left)
        for child in named_kids(node):
            if child.type in ("type_identifier", "simple_identifier", "identifier", "constant", "name"):
                return self._t(child)
        for child in named_kids(node):  # Dart: method_signature > function_signature > name
            if child.type in SIGNATURE_TYPES:
                sub = self._name_of(child)
                if sub:
                    return sub
        return ""

    def _all_names(self, node) -> list[str]:
        """Every name a declaration defines (``const (A = 1; B = 2)``)."""
        out = []
        for child in named_kids(node):
            if child.type in ("const_spec", "var_spec", "type_spec", "variable_declarator",
                              "init_declarator", "alias_declaration"):
                name = self._name_of(child)
                if name:
                    out.append(name)
        return out

    def _go_receiver(self, node) -> str:
        recv = node.child_by_field_name("receiver")
        if recv is None:
            return ""
        for child in recv.named_children:
            ty = child.child_by_field_name("type")
            if ty is not None:
                return self._strip_generics(self._t(ty))
        return ""

    def _has_body(self, node) -> bool:
        if find_body(node) is not None:
            return True
        value = node.child_by_field_name("value")
        return value is not None and node.type not in DECL_TYPES

    def _classify(self, item: Item) -> None:
        inner = item.inner
        t = inner.type
        text_first = self.lines[item.code_start] if item.code_start < self.nlines else ""

        if item.core.type in ("export_statement", "export_declaration"):
            if item.core.child_by_field_name("source") is not None:
                item.kind, item.keyword = "import", "re-export"
                return
            item.default_export = any(
                (not c.is_named) and self._t(c) == "default" for c in item.core.children
            )
            if item.default_export and t == "identifier":
                self.default_name, item.default_export = self._t(inner), False
        exported = self._module_exports(inner)
        if exported is not None:
            if exported.type == "identifier":
                self.default_name = self._t(exported)
            else:
                item.default_export = True

        # Elixir & friends: definitions are calls (def foo do ... end)
        if t == "call":
            target = inner.child_by_field_name("target")
            word = self._t(target) if target is not None else ""
            if word in ELIXIR_DEFS:
                item.kind, item.keyword = "callable", word
                args = next((c for c in inner.named_children if c.type == "arguments"), None)
                if args is not None and args.named_children:
                    first = args.named_children[0]
                    tgt = first.child_by_field_name("target") if first.type == "call" else None
                    item.name = self._t(tgt if tgt is not None else first).split("(")[0].strip()
                return
            if word in ELIXIR_CONTAINERS:
                item.kind, item.keyword = "container", word
                args = next((c for c in inner.named_children if c.type == "arguments"), None)
                if args is not None:
                    item.name = one_line(self._t(args), 60)
                return
            if word in ("require", "require_relative", "load", "import", "alias", "use"):
                item.kind = "import"
                return

        if t in PREAMBLE_TYPES:
            item.kind = "preamble"
            return
        if t == "expression_statement":
            kids = named_kids(inner)
            if len(kids) == 1 and kids[0].type in ("string", "string_literal", "concatenated_string"):
                item.kind = "preamble"
                return

        if IMPORT_RE.search(t) or (IMPORT_CALL_RE.search(t) and IMPORT_TEXT_RE.search(text_first)):
            item.kind = "import"
            return
        if t in NAMESPACE_TYPES and find_body(inner) is None:
            item.kind = "import"  # `mod inner;`, PHP `namespace App;`
            return
        if t in NAMESPACE_TYPES and find_body(inner) is not None:
            item.kind = "namespace"
            item.keyword = self._keyword(inner)
            item.name = self._name_of(inner)
            return

        if CALLABLE_RE.search(t) and not CALLABLE_EXCLUDE_RE.search(t):
            item.name = self._name_of(inner)
            if self._has_body(inner) or item.last is not item.core:
                item.kind, item.keyword = "callable", "function"
                if t == "method_declaration" and self.lang.name == "go":
                    item.qual = self._go_receiver(inner)
                elif "::" in item.name:
                    owner, _, simple = item.name.rpartition("::")
                    item.qual, item.name = self._strip_generics(owner), simple
            else:
                item.kind = "other"
            return

        if t in DECL_TYPES or t in FIELD_TYPES:
            if self._function_value(inner) is not None:
                item.kind, item.keyword = "callable", "function"
                item.name = self._name_of(inner)
                return
        assigned = self._assigned_function(inner)
        if assigned is not None:  # res.send = function send(body) { ... }
            target = self._t(assigned[0]).replace(".prototype.", ".")
            owner, _, simple = target.rpartition(".")
            item.kind, item.keyword = "callable", "function"
            item.name, item.qual = simple or target, owner
            return

        if CONTAINER_RE.search(t) and not CONTAINER_EXCLUDE_RE.search(t) and find_body(inner) is not None:
            item.kind = "container"
            item.keyword = self._keyword(inner)
            item.name = self._name_of(inner)
            if t == "impl_item":
                trait = inner.child_by_field_name("trait")
                item.display = (
                    f"impl {self._strip_generics(self._t(trait))} for {item.name}"
                    if trait is not None else f"impl {item.name}"
                )
            return

        if TYPE_RE.search(t) or (CONTAINER_RE.search(t) and not CONTAINER_EXCLUDE_RE.search(t)):
            item.kind = "type"
            item.keyword = self._keyword(inner)
            item.name = self._name_of(inner)
            item.names = self._all_names(inner)
            return

        item.kind = "other"
        item.name = self._name_of(inner) if t not in ("expression_statement", "if_statement") else ""
        item.names = self._all_names(inner)

    # ------------------------------------------------------------- items

    def _items(self, parent) -> list[Item]:
        kids = named_kids(parent) if parent is not None else []
        items: list[Item] = []
        prefix = None
        i = 0
        while i < len(kids):
            node = kids[i]
            if node.type in PREFIX_TYPES:
                prefix = prefix or node
                i += 1
                continue
            last = node
            if node.type in SIGNATURE_TYPES and i + 1 < len(kids) and kids[i + 1].type == "function_body":
                last = kids[i + 1]
                i += 1
            first = prefix or node
            prefix = None
            item = Item(
                node=first, core=node, inner=self._unwrap(node), last=last,
                code_start=start_row(first), end=end_row(last),
            )
            self._classify(item)
            items.append(item)
            i += 1
        if prefix is not None:
            item = Item(node=prefix, core=prefix, inner=prefix, last=prefix,
                        code_start=start_row(prefix), end=end_row(prefix))
            items.append(item)
        return self._merge_inline(items)

    def _merge_inline(self, items: list[Item]) -> list[Item]:
        """Items that share a line cannot be cut apart: merge them."""
        out: list[Item] = []
        for item in items:
            if out and (item.code_start <= out[-1].end or not self._starts_line(item.node)):
                prev = out[-1]
                prev.end = max(prev.end, item.end)
                for name in item.all_names():
                    if name not in prev.names:
                        prev.names.append(name)
                if prev.kind not in ("callable", "container") and prev.kind != item.kind:
                    prev.kind = "other"
                continue
            out.append(item)
        return out

    def _flatten(self, items: list[Item], depth: int = 0, ns: str = "") -> list[Item]:
        """Namespaces that wrap classes are see-through: their members become units."""
        out: list[Item] = []
        for item in items:
            if item.kind == "namespace" and depth < 6:
                body = find_body(item.inner)
                kids = self._items(body)
                transparent = bool(kids) and (
                    any(k.kind in ("container", "namespace") for k in kids)
                    or sum(k.kind == "callable" for k in kids) >= 2
                    or len(kids) >= 3
                )
                if transparent:
                    inner_ns = f"{ns}.{item.name}" if ns and item.name else (item.name or ns)
                    kids = self._flatten(kids, depth + 1, inner_ns)
                    first_anchor = kids[0].anchor if kids[0].anchor >= 0 else kids[0].code_start
                    kids[0].anchor = min(item.code_start, first_anchor)
                    out.extend(kids)
                    continue
                item.kind = "container"
            item.ns = item.ns or ns
            out.append(item)
        return out

    # ------------------------------------------------------------ chunking

    def _top_items(self) -> list[Item]:
        return self._flatten(self._items(self.tree.root_node))

    def chunk(self) -> list[Unit]:
        if not any(line.strip() for line in self.lines):
            return []
        items = self._top_items()
        self._attach_all(items, floor=0)
        # The module docstring, "use strict", <?php ... ride along with what follows.
        while len(items) > 1 and items[0].kind == "preamble":
            items.pop(0)
        if not items:
            return [self._whole_file_unit()]
        items[0].start = 0
        groups = self._group(items)
        units: list[Unit] = []
        for gi, (cat, group) in enumerate(groups):
            u_start = group[0].start if gi else 0
            u_end = groups[gi + 1][1][0].start - 1 if gi + 1 < len(groups) else self.nlines - 1
            units.extend(self._make_units(cat, group, u_start, u_end))
        for b in (b for u in units for b in u.blocks if self.default_name in b.defines_top):
            b.default_export = True
            break
        return self._absorb(units)

    def _absorb(self, units: list[Unit]) -> list[Unit]:
        """Fold tiny module-level code (a logger, a constant, a main guard) into a neighbour.

        After imports it joins the imports page ("module setup"); otherwise it
        joins the unit that follows (constants usually sit right above their
        first user), or the previous one at the end of the file.
        """
        out: list[Unit] = []
        i = 0
        while i < len(units):
            u = units[i]
            if out and u.kind == "imports" and out[-1].kind == "imports" and u.part is None \
                    and out[-1].part is None:
                out[-1].blocks.extend(u.blocks)  # imports interrupted by a tiny statement
                i += 1
                continue
            if u.absorbable and len(units) > 1:
                prev = out[-1] if out else None
                nxt = units[i + 1] if i + 1 < len(units) else None
                if prev is not None and (prev.kind == "imports" or nxt is None):
                    prev.blocks.extend(u.blocks)
                    prev.symbols = list(dict.fromkeys(prev.symbols + u.symbols))
                    if prev.kind == "imports":
                        _, sep, part = prev.title.partition(" (part")
                        prev.title = "Imports and module setup" + sep + part
                    i += 1
                    continue
                if nxt is not None and nxt.part is None:
                    nxt.blocks[:0] = u.blocks
                    nxt.symbols = list(dict.fromkeys(u.symbols + nxt.symbols))
                    i += 1
                    continue
            out.append(u)
            i += 1
        return out

    def _whole_file_unit(self) -> Unit:
        block = Block(0, self.nlines - 1, "statements", "module-level code", key="file")
        return Unit("module-code", "", "Module-level code", "module-code", [block])

    def _lines(self, item: Item) -> int:
        return item.end - item.code_start + 1

    def _container_has_members(self, item: Item) -> bool:
        body = find_body(item.inner)
        if body is None:
            return False
        return any(k.kind in ("callable", "container", "namespace") for k in self._items(body))

    def _category(self, item: Item) -> str:
        n = self._lines(item)
        if item.kind in ("import", "preamble"):
            return "import" if item.kind == "import" else "decl"
        if item.kind == "callable":
            return "small_fn" if n <= self.o.small_lines else "solo"
        if item.kind == "container":
            if self._container_has_members(item):
                return "solo"
            return "decl" if n <= self.o.small_lines else "solo"
        if item.kind == "type":
            return "decl" if n <= self.o.small_lines else "solo"
        return "solo" if n > self.o.big_statement_lines else "decl"

    def _group(self, items: list[Item]) -> list[tuple[str, list[Item]]]:
        groups: list[tuple[str, list[Item]]] = []
        for item in items:
            cat = self._category(item)
            if groups and cat in ("import", "decl") and groups[-1][0] == cat:
                groups[-1][1].append(item)
                continue
            if groups and cat == "small_fn" and groups[-1][0] == "small_fn" and len(groups[-1][1]) < self.o.pack_max:
                groups[-1][1].append(item)
                continue
            groups.append((cat, [item]))
        return groups

    # -------------------------------------------------------------- units

    def _qual(self, item: Item) -> str:
        # Namespaces are left out on purpose: they mostly mirror folders and
        # would make every title twice as long.
        parts = [p for p in (item.qual, item.name) if p]
        return ".".join(parts).replace("::", ".")

    def _make_units(self, cat: str, group: list[Item], start: int, end: int) -> list[Unit]:
        if cat == "import":
            blocks = self._budget_blocks(group, start, end, "imports", "imports", key="imports")
            exports = [it.keyword == "re-export" for it in group]
            title = "Re-exports" if all(exports) else "Imports and re-exports" if any(exports) else "Imports"
            return self._parts(Unit("imports", "", title, "imports", blocks))

        if cat == "decl":
            names = [n for it in group for n in it.all_names()]
            if len(group) == 1 and group[0].name and group[0].kind in ("type", "container"):
                it = group[0]
                q = self._qual(it)
                kw = it.keyword or "type"
                blocks = [Block(start, end, kw, f"`{q}` — {kw}", symbol=q, defines_top=it.all_names(), key=q,
                                default_export=it.default_export)]
                return self._parts(Unit(kw, q, f"`{q}` · {kw}", slugify(q), blocks, [q]))
            title = "Module-level code"
            if names:
                shown = ", ".join(f"`{n}`" for n in names[:6]) + (" …" if len(names) > 6 else "")
                title += f": {shown}"
            slug = slugify(names[0]) if len(group) == 1 and names else "module-code"
            blocks = self._budget_blocks(group, start, end, "statements", "module-level code", key="decl")
            for b in blocks:
                shown = ", ".join(f"`{n}`" for n in b.defines_top[:4]) + (" …" if len(b.defines_top) > 4 else "")
                b.label = f"module-level code ({shown})" if b.defines_top else "module-level code"
            unit = Unit("module-code", names[0] if len(names) == 1 else "", title, slug, blocks, names)
            unit.absorbable = (
                all(it.kind in ("other", "preamble") for it in group)
                and sum(self._lines(it) for it in group) <= 2 * self.o.small_lines
            )
            return self._parts(unit)

        if cat == "small_fn" and len(group) > 1:
            blocks = []
            runs = self._runs(group)
            for idx, items in enumerate(runs):
                b_start = start if idx == 0 else items[0].start
                b_end = runs[idx + 1][0].start - 1 if idx + 1 < len(runs) else end
                kind = "method" if items[0].qual else "function"
                blocks.append(self._callable_block(items, b_start, b_end, [self._qual(it) for it in items], kind))
            names = [self._qual(it) for it in group]
            title = "Small functions: " + ", ".join(f"`{n}`" for n in names)
            slug = f"{slugify(names[0])}-and-{len(names) - 1}-more"
            return self._parts(Unit("functions", names[0], title, slug, blocks, names))

        it = group[0]
        q = self._qual(it)
        if it.kind == "callable":
            kind = "method" if it.qual else "function"
            blocks = self._split_long(it, start, end, f"`{q}()`", q, kind, defines=self._defines(it, q))
            return self._parts(Unit(kind, q, f"`{q}()` · {kind}", slugify(q or kind), blocks, [q]))
        if it.kind == "container":
            disp = it.display or q
            kw = it.keyword or "class"
            blocks, symbols = self._split_container(it, start, end, q, disp, kw)
            slug = slugify(disp.replace(" ", "-")) if it.display else slugify(q or kw)
            return self._parts(Unit(kw, q, f"`{disp}` · {kw}", slug, blocks, symbols))
        if it.kind == "type":
            kw = it.keyword or "type"
            blocks = self._split_long(it, start, end, f"`{q}`", q, kw, defines=it.all_names())
            return self._parts(Unit(kw, q, f"`{q}` · {kw}", slugify(q or kw), blocks, [q] if q else []))
        if it.name:  # e.g. a 40-line CONFIG = {...}
            blocks = self._split_long(it, start, end, f"`{it.name}`", it.name, "module-code",
                                      defines=it.all_names())
            return self._parts(Unit("module-code", it.name, f"`{it.name}` · module-level code",
                                    slugify(it.name), blocks, it.all_names()))
        # A big module-level statement: route handler, test suite, main guard ...
        label = self._statement_name(it)
        blocks = self._split_long(it, start, end, f"`{label}`", "", "statement", defines=it.all_names())
        return self._parts(Unit("statement", "", f"`{label}` · statement", slugify(label), blocks, it.all_names()))

    def _defines(self, item: Item, q: str) -> list[str]:
        return [item.name] if item.name and not item.qual else []

    def _runs(self, items: list[Item]) -> list[list[Item]]:
        """Neighbouring one-line functions read, and get formatted, as one group."""
        runs: list[list[Item]] = []
        for it in items:
            prev = runs[-1][-1] if runs else None
            if prev is not None and prev.kind == it.kind == "callable" and prev.code_start == prev.end \
                    and it.start == it.code_start == it.end == prev.end + 1:
                runs[-1].append(it)
            else:
                runs.append([it])
        return runs

    def _callable_block(self, items: list[Item], start: int, end: int, quals: list[str], kind: str,
                        container: str = "") -> Block:
        """One block for a function, or for a run of one-liners."""
        owners = [container or it.qual.replace("::", ".") for it in items]
        one = len(items) == 1
        return Block(
            start, end, kind, ", ".join(f"`{q}()`" for q in quals) + f" — {kind}{'' if one else 's'}",
            symbol=quals[0] if one else "",
            defines_top=[it.name for it, owner in zip(items, owners) if it.name and not owner],
            defines_member=[(owner, it.name) for it, owner in zip(items, owners) if owner and it.name],
            container=owners[0] if len(set(owners)) == 1 else "", key=quals[0],
            default_export=any(it.default_export for it in items),
        )

    def _statement_name(self, item: Item) -> str:
        node = item.inner
        call = None
        for cand in [node] + named_kids(node):
            if "call" in cand.type:
                call = cand
                break
        if call is not None:
            fn = call.child_by_field_name("function") or call.child_by_field_name("target") \
                or call.child_by_field_name("method")
            args = call.child_by_field_name("arguments")
            callee = self._t(fn) if fn is not None else ""
            first_str = ""
            if args is not None:
                for a in args.named_children:
                    if "string" in a.type:
                        first_str = self._t(a)
                        break
            if callee:
                return one_line(f"{callee}({first_str})" if first_str else callee, 60)
        return one_line(self.lines[item.code_start].strip().rstrip("{:(").strip(), 60)

    # ----------------------------------------------------------- blocks

    def _budget_blocks(self, items: list[Item], start: int, end: int, kind: str, label: str, key: str) -> list[Block]:
        """One block, cut at item boundaries when it would exceed the budget."""
        blocks: list[Block] = []
        cur, cur_items = start, []
        for item in items:
            if cur_items and item.end - cur + 1 > self.o.max_block_lines and item.start > cur \
                    and self._may_cut(item.start):
                blocks.append(self._stmt_block(cur, item.start - 1, kind, label, cur_items, key, len(blocks)))
                cur, cur_items = item.start, []
            cur_items.append(item)
        blocks.append(self._stmt_block(cur, end, kind, label, cur_items, key, len(blocks)))
        return blocks

    def _stmt_block(self, start, end, kind, label, items, key, idx) -> Block:
        names = [n for it in items for n in it.all_names()]
        return Block(start, end, kind, label, defines_top=names, key=f"{key}:{idx}",
                     default_export=any(it.default_export for it in items))

    def _main_body(self, node):
        body = None
        if node.type in DECL_TYPES or node.type in FIELD_TYPES or node.type == "expression_statement":
            fn = self._function_value(node)
            body = find_body(fn) if fn is not None else None
        if body is None:
            body = find_body(node)
        if body is None:
            # Calls with a trailing callback: describe("x", () => { ... })
            for cand in [node] + named_kids(node):
                args = cand.child_by_field_name("arguments")
                if args is None:
                    continue
                fns = [a for a in args.named_children if a.type in FUNCTION_VALUE_TYPES]
                if fns:
                    body = find_body(fns[-1])
                    break
                blocks = [a for a in args.named_children if a.type in ("block", "do_block")]
                if blocks:
                    body = blocks[-1]
                    break
            else:
                do_block = next((c for c in node.named_children if c.type == "do_block"), None)
                body = do_block
        for _ in range(4):
            if body is None:
                break
            kids = named_kids(body)
            if len(kids) == 1 and DESCEND_RE.match(kids[0].type):
                body = kids[0]
            else:
                break
        return body

    _NO_SPLIT_RE = re.compile(r"(string|template|heredoc|comment|regex|raw|interpolation)")

    def _largest_list(self, node, max_depth: int = 6):
        """The descendant with the most children on separate lines (a big literal,
        argument list or rule list), or None. Never looks inside strings."""
        best, best_n = None, 2
        frontier = [(node, 0)]
        while frontier:
            cur, depth = frontier.pop()
            if self._NO_SPLIT_RE.search(cur.type):
                continue
            rows = {start_row(c) for c in named_kids(cur) if self._starts_line(c)}
            if len(rows) > best_n:
                best, best_n = cur, len(rows)
            if depth < max_depth:
                frontier.extend((c, depth + 1) for c in cur.named_children)
        return best

    def _points_in(self, node, floor: int, depth: int) -> list[int]:
        """Line starts inside ``node`` where a block may begin (recursive)."""
        container = self._main_body(node)
        if container is None:
            container = self._largest_list(node)
        if container is None:
            return []
        kids = self._items(container)
        self._attach_all(kids, floor=floor)
        points = []
        for k in kids:
            if k.start > floor - 1 and self._starts_line(k.node):
                points.append(k.start)
            if depth < 4 and k.end - k.code_start + 1 > self.o.max_block_lines:
                points += self._points_in(k.inner, k.code_start + 1, depth + 1)
        return points

    def _may_cut(self, row: int) -> bool:
        """gofmt lines up neighbouring fields, values and comments. A marker between
        them breaks that, so only cut after a blank line or a closing bracket."""
        if not self.lang.aligned or row == 0:
            return True
        above = self.lines[row - 1].strip()
        return not above or above.endswith(("}", "},", ")", "),", "{", "(", "`", "`,", ":"))

    def _split_points(self, item: Item, start: int) -> list[int]:
        floor = max(start, item.code_start) + 1
        points = self._points_in(item.inner, item.code_start + 1, 0)
        # Decorators and attributes (e.g. a 200-line @pytest.mark.parametrize list)
        for prefix in (c for c in item.core.children if c.type in PREFIX_TYPES):
            if end_row(prefix) - start_row(prefix) + 1 > self.o.max_block_lines:
                points += self._points_in(prefix, start_row(prefix) + 1, 1)
        return [p for p in points if p >= floor and self._may_cut(p)]

    def _greedy(self, start: int, end: int, cuts: list[int], limit: int) -> list[tuple[int, int]]:
        cuts = sorted(c for c in set(cuts) if start < c <= end)
        pieces, cur, i = [], start, 0
        while end - cur + 1 > limit and i < len(cuts):
            best = None
            while i < len(cuts) and cuts[i] - cur <= limit:
                best = cuts[i]
                i += 1
            if best is None:
                best = cuts[i]
                i += 1
            if best <= cur:
                continue
            pieces.append((cur, best - 1))
            cur = best
        pieces.append((cur, end))
        # Avoid a tiny tail piece.
        if len(pieces) > 1 and pieces[-1][1] - pieces[-1][0] + 1 < max(5, limit // 6):
            last = pieces.pop()
            prev = pieces.pop()
            pieces.append((prev[0], last[1]))
        return pieces

    def _split_long(self, item: Item, start: int, end: int, label: str, q: str, kind: str,
                    defines: list[str] | None = None, container: str = "") -> list[Block]:
        defines = defines or []
        owner = container or item.qual.replace("::", ".")
        members = [(owner, item.name)] if owner and item.name and kind in ("method", "function") else []
        tops = [] if members else defines
        if end - start + 1 <= self.o.max_block_lines:
            return [Block(start, end, kind, f"{label} — {kind}", symbol=q, defines_top=tops,
                          defines_member=members, container=owner, key=q or label,
                          default_export=item.default_export)]
        pieces = self._greedy(start, end, self._split_points(item, start), self.o.max_block_lines)
        n = len(pieces)
        blocks = []
        for idx, (a, b) in enumerate(pieces, 1):
            first = idx == 1
            blocks.append(Block(
                a, b, kind if first else "part",
                f"{label} — {kind}" + (f", part {idx}/{n}" if n > 1 else ""),
                symbol=q, defines_top=tops if first else [], defines_member=members if first else [],
                container=owner if (first or owner) else "", part=(idx, n) if n > 1 else None,
                key=f"{q or label}#{idx}", default_export=item.default_export and first,
            ))
        return blocks

    def _split_container(self, it: Item, start: int, end: int, q: str, disp: str, kw: str):
        body = find_body(it.inner)
        members = self._flatten(self._items(body), depth=1) if body is not None else []
        self._attach_all(members, floor=it.code_start + 1)
        owner = q
        member_syms = [f"{owner}.{m.name}" for m in members if m.kind in ("callable", "container") and m.name]
        symbols = ([q] if q else []) + member_syms
        has_inner = any(m.kind in ("callable", "container", "namespace") for m in members)
        defines = [it.name] if it.name and it.inner.type != "impl_item" else []
        member_defs = [(owner, m.name) for m in members if m.kind in ("callable", "container") and m.name]
        if not has_inner or end - start + 1 < self.o.min_split_class_lines:
            blocks = self._split_long(it, start, end, f"`{disp}`", q, kw, defines=defines)
            blocks[0].defines_member = member_defs
            blocks[0].container = ""
            return blocks, symbols

        cuts: list[tuple[int, list[Item]]] = []
        prev_big = False
        for run in self._runs(members):
            m = run[0]
            big = m.kind in ("callable", "container", "namespace")
            if (big or prev_big) and m.start > it.code_start and self._starts_line(m.node):
                cuts.append((m.start, run))
            prev_big = big
        header_end = cuts[0][0] - 1 if cuts else end
        blocks = [Block(start, header_end, "header", f"`{disp}` — {kw} header", symbol=q,
                        defines_top=defines, key=f"{q}:header", default_export=it.default_export)]
        # Fields that live in the header belong to the class.
        for idx, (cut, run) in enumerate(cuts):
            b_end = cuts[idx + 1][0] - 1 if idx + 1 < len(cuts) else end
            m = run[0]
            msym = f"{owner}.{m.name}" if m.name else owner
            if len(run) > 1:
                blocks.append(self._callable_block(
                    run, cut, b_end, [f"{owner}.{r.name}" for r in run], "method", owner))
                continue
            if m.kind == "callable":
                blocks.extend(self._split_long(m, cut, b_end, f"`{msym}()`", msym, "method",
                                               defines=[m.name], container=owner))
            elif m.kind in ("container", "namespace"):
                nested = self._split_long(m, cut, b_end, f"`{msym}`", msym, f"nested {m.keyword or 'class'}",
                                          defines=[], container=owner)
                nested[0].defines_member = [(owner, m.name)] if m.name else []
                nested[0].container = owner
                blocks.extend(nested)
            else:
                blocks.append(Block(cut, b_end, "members", f"`{owner}` — members", symbol=owner,
                                    container=owner, key=f"{owner}:members@{m.name or cut - start}"))
        return blocks, symbols

    # -------------------------------------------------------------- parts

    def _parts(self, unit: Unit) -> list[Unit]:
        """Split a unit whose blocks add up to more than ``max_md_lines``."""
        total = unit.end - unit.start + 1
        if total <= self.o.max_md_lines or len(unit.blocks) == 1:
            return [unit]
        parts: list[list[Block]] = [[]]
        size = 0
        for block in unit.blocks:
            n = block.end - block.start + 1
            if parts[-1] and size + n > self.o.max_md_lines:
                parts.append([])
                size = 0
            parts[-1].append(block)
            size += n
        if len(parts) == 1:
            return [unit]
        out = []
        for idx, blocks in enumerate(parts, 1):
            symbols = [b.symbol for b in blocks if b.symbol]
            symbols = list(dict.fromkeys(symbols)) or unit.symbols
            out.append(Unit(
                unit.kind, unit.name, f"{unit.title} (part {idx}/{len(parts)})",
                unit.slug, blocks, symbols, part=(idx, len(parts)),
            ))
        return out


def chunk(text: str, tree, lang: Lang, opts: ChunkOptions | None = None) -> list[Unit]:
    return Chunker(text, tree, lang, opts).chunk()

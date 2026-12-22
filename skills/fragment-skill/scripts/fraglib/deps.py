"""Dependency links between blocks ("Depends on" / "Used by").

How it works:

1. ``collect_refs`` walks a file's syntax tree and records every identifier
   that is *used* (not defined), with its qualifier if it is accessed as
   ``qual.name`` / ``qual::name`` / ``qual->name``. The same walk notes which
   names each function binds (a local ``data`` is not the module's ``data``) and
   the class a variable holds when the code says so: ``store = LinkStore()``,
   ``store: LinkStore``, ``func (s *Store)``.
2. ``extract_imports`` reads the import statements (with per-language
   regexes over the import node's text, which is sturdier across grammar
   versions than walking node types).
3. ``Resolver`` maps import strings onto project files (relative paths,
   dotted modules, Go package folders, Rust ``crate::`` paths, C includes ...).
4. ``build_graph`` resolves each reference: same file first, then imported
   names / module aliases (through re-exports), then (for Go/Java/Kotlin/Scala/
   C#/Swift) the files of the same folder. ``store.create()`` goes to
   ``LinkStore.create`` when the class of ``store`` is known.

It is a heuristic, not a compiler: it prefers missing a link to inventing one.
The agent filling in the fragments is told to double-check surprising links.
"""

from __future__ import annotations

import bisect
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .chunker import (
    CALLABLE_EXCLUDE_RE, CALLABLE_RE, FUNCTION_VALUE_TYPES, IMPORT_CALL_RE, IMPORT_RE, IMPORT_TEXT_RE,
)
from .languages import Lang
from .parsing import field_children, is_comment, node_text, start_row

# --------------------------------------------------------------------------
# References
# --------------------------------------------------------------------------

IDENT_LEAF = {
    "identifier", "type_identifier", "field_identifier", "property_identifier",
    "simple_identifier", "constant", "name", "word", "namespace_identifier",
    "package_identifier", "shorthand_property_identifier", "private_property_identifier",
}
DEF_PARENT_RE = re.compile(
    r"(function|method|class|struct|interface|trait|enum|module|namespace|declarator|_spec$|"
    r"parameter|keyword_argument|named_argument|pair|label|field_declaration|property_signature|"
    r"import|alias|type_alias|variant|_definition$|_declaration$|_item$)"
)
CALL_PARENT_RE = re.compile(r"(call|invocation|access|expression|reference|selector|navigation)")
MEMBER_TOKENS = {".", "->", "::", "?.", "!.", ":", ".?", "?->", "\\"}
SELF_NAMES = {"self", "this", "$this", "cls", "Self", "@", "super"}
_IN_PARAMS, _IN_TYPE, _IN_IMPORT = 1, 2, 4

STOP_NAMES = {
    # too generic to link on name alone, in any language
    "self", "this", "cls", "super", "true", "false", "null", "nil", "none", "None",
    "True", "False", "undefined", "NaN", "Infinity", "new", "init", "main", "get", "set",
    "run", "start", "stop", "close", "open", "read", "write", "len", "str", "int", "float",
    "bool", "list", "dict", "map", "filter", "print", "println", "printf", "console", "log",
    "error", "Error", "Exception", "Object", "String", "Number", "Array", "Promise", "Math",
    "JSON", "Date", "id", "name", "type", "value", "key", "data", "result", "args", "kwargs",
    "err", "ctx", "req", "res", "e", "i", "j", "k", "x", "y", "n", "fmt", "os", "sys",
    "string", "number", "boolean", "void", "any", "unknown", "object", "Self", "default",
}


class Scope:
    """What one function (or the file) binds: name -> the types it may hold."""

    __slots__ = ("names", "parent", "outer")

    def __init__(self, parent: "Scope | None" = None):
        self.names: dict[str, set[str]] = {}
        self.outer: set[str] = set()      # ``global x`` / ``nonlocal x``
        self.parent = parent

    def bind(self, name: str, types: set[str]) -> None:
        self.names.setdefault(name, set()).update(types)

    def local(self, name: str) -> "Scope | None":
        """The enclosing function that binds ``name``; None if only the file might."""
        scope = self
        while scope.parent is not None:
            if name in scope.names and name not in scope.outer:
                return scope
            scope = scope.parent
        return None


@dataclass
class Ref:
    row: int
    name: str
    qual: str | None = None
    scope: Scope = field(default_factory=Scope)


@dataclass
class FileRefs:
    refs: list[Ref] = field(default_factory=list)
    top: Scope = field(default_factory=Scope)                        # module- and class-level names
    attrs: dict[str, set[str]] = field(default_factory=dict)         # self.x, struct fields -> types
    returns: dict[str, set[str]] = field(default_factory=dict)       # function -> declared return types


def _qualifier(node, src: bytes) -> str | None:
    prev = node.prev_sibling
    if prev is None:
        return None
    if prev.is_named or node_text(prev, src) not in MEMBER_TOKENS:
        return None
    obj = prev.prev_sibling
    if obj is None and node.parent is not None and "suffix" in node.parent.type:
        obj = node.parent.prev_sibling  # Kotlin / Swift navigation_suffix
    if obj is None and node.parent is not None and "selector" in node.parent.type:
        obj = node.parent.prev_sibling  # Dart selectors
    if obj is None:
        return "?"
    text = node_text(obj, src)
    if len(text) > 80 or "\n" in text or "(" in text:
        return "?"
    return text


# Nodes that give names a value. Grammars differ, but the names of these nodes and
# of their fields (left/pattern/name/declarator, type, value/right) are shared.
_BIND_RE = re.compile(
    r"(?:^|_)(?:assignment|named_expression|variable_declarator|init_declarator|short_var_declaration|"
    r"var_spec|const_spec|let_declaration|let_condition|parameter|parameter_declaration|for_statement|"
    r"for_in_statement|for_in_clause|for_expression|foreach_statement|range_clause|catch_clause|as_pattern|"
    r"local_variable_declaration|variable_declaration|property_declaration|field_declaration|"
    r"field_definition|val_definition|var_definition|const_item|static_item)$|^declaration$"
)
_FIELD_NODE_RE = re.compile(r"(?:^|_)(?:property_declaration|field_declaration|field_definition)$")
_PARAM_LIST_RE = re.compile(r"(?:^|_)(?:parameters|parameter_list)$")
_TARGET_FIELDS = {"left", "pattern", "name", "declarator", "alias", "parameter"}
_ATTR_TARGETS = {
    "attribute", "member_expression", "selector_expression", "field_expression", "field_access",
    "member_access_expression", "navigation_expression", "instance_variable", "dot_index_expression",
}
_UNWRAP = {
    "await", "await_expression", "parenthesized_expression", "unary_expression", "reference_expression",
    "try_expression", "non_null_expression", "as_expression", "satisfies_expression", "expression_list",
}
_TYPE_WRAPPERS = {
    "Optional", "Option", "Union", "Annotated", "Final", "ClassVar", "Type", "Promise", "Awaitable", "Future",
    "Readonly", "Partial", "Required", "Box", "Rc", "Arc", "RefCell", "Mutex", "RwLock", "Result", "Lazy", "Ref",
    "std", "shared_ptr", "unique_ptr", "const", "mut", "ref", "dyn", "impl", "None", "null", "undefined",
}
_CLOSURES = {"closure_expression", "lambda_literal", "lambda_function_definition"}


def _is_function(node) -> bool:
    t = node.type
    if t in FUNCTION_VALUE_TYPES or t in _CLOSURES:
        return bool(node.children)
    return bool(node.children) and bool(CALLABLE_RE.search(t)) and not CALLABLE_EXCLUDE_RE.search(t) \
        and not t.endswith("declarator")


def _type_names(text: str) -> set[str]:
    """``*db.Store`` -> {db, Store}; ``Optional[Link]`` -> {Link}; ``List<Link>`` -> {List}."""
    words = re.findall(r"[A-Za-z_]\w*", text[:200])
    if ("[" in text or "<" in text) and words and words[0] not in _TYPE_WRAPPERS:
        words = words[:1]
    return {w for w in words if w not in _TYPE_WRAPPERS}


def _value_types(node, src: bytes, depth: int = 0) -> set[str]:
    """Class names a value may be an instance of. ``()f`` stands for "what f returns"."""
    t = node.type
    if t in ("new_expression", "object_creation_expression", "composite_literal", "struct_expression"):
        target = next((c for f in ("constructor", "type", "name")
                       if (c := node.child_by_field_name(f)) is not None), None)
        if target is None:
            target = next((c for c in node.named_children if "argument" not in c.type), None)
        if target is None:
            return set()
        return set(re.findall(r"[A-Za-z_]\w*", node_text(target, src).split("<")[0])[-1:])
    if "call" in t or t in ("invocation_expression", "method_invocation"):
        receiver = node.child_by_field_name("receiver")
        method = node.child_by_field_name("method")
        if receiver is not None and method is not None and node_text(method, src) == "new":
            return {re.split(r"::", node_text(receiver, src))[-1]}  # Ruby: Store.new
        fn = node.child_by_field_name("function") or (node.named_children[0] if node.named_children else None)
        text = node_text(fn, src) if fn is not None else ""
        if not re.fullmatch(r"[\w.:]{1,80}", text):
            return set()
        parts = [p for p in re.split(r"::|\.", text) if p]
        if "::" in text and len(parts) > 1 and parts[-2][:1].isupper():
            return {parts[-2]}                                     # Rust: Store::new()
        out = {"()" + text}
        if parts and parts[-1][:1].isupper():
            out.add(parts[-1])                                      # Python, Kotlin ...: Store()
        return out
    if t in _UNWRAP and depth < 4 and node.named_children:
        return _value_types(node.named_children[0], src, depth + 1)
    return set()


def _leaves(node) -> list:
    out, stack = [], [node]
    while stack:
        cur = stack.pop()
        if not cur.children:
            if cur.is_named and cur.type in IDENT_LEAF:
                out.append(cur)
            continue
        stack.extend(reversed(cur.children))
    return out


def _collect_bindings(node, src: bytes, scope: Scope, out: FileRefs) -> None:
    t = node.type
    if _PARAM_LIST_RE.search(t) and "type" not in t:
        for child in node.named_children:
            if child.type in IDENT_LEAF or child.type.endswith("_pattern"):
                for leaf in _leaves(child):
                    scope.bind(node_text(leaf, src), set())
        return
    attr_only = t == "assignment_expression"   # JS, Java, C ...: assigns, does not declare
    if not attr_only and (not _BIND_RE.search(t) or "type_parameter" in t):
        return
    targets, type_node, value = [], None, None
    for name, child in field_children(node):
        if name in _TARGET_FIELDS:
            targets.append(child)
        elif name in ("type", "return_type"):
            type_node = child
        elif name in ("value", "right"):
            value = child
    if not targets:   # grammars without fields: Kotlin parameters, C# declarators, ``except E as e``
        kids = [c for c in node.named_children if not is_comment(c)]
        targets = [c for c in kids if c.type.endswith("declarator")] or \
            [c for c in kids if c.type in IDENT_LEAF or c.type in ("variable_declaration", "as_pattern_target")][:1]
        type_node = type_node or next((c for c in kids if c.type.endswith(("_type", "type_annotation"))), None)
    if t == "as_pattern" and value is None and node.named_children:
        value = node.named_children[0]          # with LinkStore() as store
    if value is not None and "require(" in node_text(value, src)[:40]:
        return                                   # an import, see ``collect_imports``
    declared = _type_names(node_text(type_node, src)) if type_node is not None else set()
    loop = "for" in t or "range" in t
    pairs = [(target, value) for target in targets]
    if len(targets) == 1 and targets[0].type == "expression_list":           # Go: a, b := f(), g()
        lefts = targets[0].named_children
        rights = value.named_children if value is not None and value.type == "expression_list" else []
        pairs = [(left, rights[i] if len(rights) == len(lefts) or i < len(rights) == 1 else None)
                 for i, left in enumerate(lefts)]
    for target, val in pairs:
        types = set(declared)
        if val is not None and not loop:
            types |= _value_types(val, src)
        while target.type.endswith("declarator") or target.type in ("variable_declaration", "as_pattern_target"):
            inner = target.child_by_field_name("name") or target.child_by_field_name("declarator") or \
                next((c for c in target.named_children if c.type in IDENT_LEAF or c.type.endswith("declarator")), None)
            if inner is None:
                break
            if not declared and target.type == "variable_declaration":
                types |= {n for c in target.named_children if c.type.endswith("_type")
                          for n in _type_names(node_text(c, src))}
            target = inner
        if target.type in _ATTR_TARGETS:
            leaf = target if not target.children else (_leaves(target) or [None])[-1]
            if leaf is not None and types:
                out.attrs.setdefault(node_text(leaf, src).lstrip("@#"), set()).update(types)
            continue
        if attr_only:
            continue
        leaves = [target] if not target.children else _leaves(target)
        for leaf in leaves:
            name = node_text(leaf, src)
            scope.bind(name, types if len(leaves) == 1 else set())
            if len(leaves) == 1 and types and _FIELD_NODE_RE.search(t):
                out.attrs.setdefault(name.lstrip("#"), set()).update(types)


def collect_refs(tree, src: bytes) -> FileRefs:
    out = FileRefs()
    stack = [(tree.root_node, None, 0, out.top)]
    while stack:
        node, fld, flags, scope = stack.pop()
        if is_comment(node) or node.type in ("attribute_item", "inner_attribute_item"):
            continue                             # Rust: #[cfg(not(test))] refers to nothing here
        t = node.type
        if not node.children:
            if not node.is_named or t not in IDENT_LEAF:
                continue
            if fld in ("key", "label", "alias"):
                continue
            parent = node.parent
            ptype = parent.type if parent is not None else ""
            if fld in ("name", "left", "pattern") and DEF_PARENT_RE.search(ptype) and not CALL_PARENT_RE.search(ptype):
                continue
            if fld == "left" and "assignment" in ptype:
                continue
            if flags & _IN_IMPORT:
                continue
            if flags & _IN_PARAMS and not flags & _IN_TYPE:
                continue
            out.refs.append(Ref(start_row(node), node_text(node, src), _qualifier(node, src), scope))
            continue
        nflags = flags
        if IMPORT_RE.search(t):
            nflags |= _IN_IMPORT
        if "parameter" in t and "type" not in t:
            nflags |= _IN_PARAMS
        if "type" in t or fld in ("type", "return_type"):
            nflags |= _IN_TYPE
        if t in ("global_statement", "nonlocal_statement"):
            scope.outer.update(node_text(leaf, src) for leaf in _leaves(node))
            continue
        if _is_function(node):
            name = node.child_by_field_name("name")
            if name is not None:
                fname = node_text(name, src)
                if scope.parent is not None:
                    scope.bind(fname, set())     # a nested function is a local name
                declared = next((c for f in ("return_type", "result", "type")
                                 if (c := node.child_by_field_name(f)) is not None), None)
                if declared is not None:
                    out.returns.setdefault(fname, set()).update(_type_names(node_text(declared, src)))
            scope = Scope(scope)
        elif not nflags & _IN_IMPORT:
            _collect_bindings(node, src, scope, out)
        kids = node.children
        for i in range(len(kids) - 1, -1, -1):
            try:
                child_field = node.field_name_for_child(i)
            except Exception:  # pragma: no cover
                child_field = None
            stack.append((kids[i], child_field, nflags, scope))
    return out


# --------------------------------------------------------------------------
# Imports
# --------------------------------------------------------------------------


@dataclass
class ImportInfo:
    module: str
    names: dict[str, str] = field(default_factory=dict)   # local -> original
    aliases: list[str] = field(default_factory=list)       # usable as qualifiers
    wildcard: bool = False
    relative: bool = False      # path relative to the importing file
    external_hint: bool = False  # e.g. #include <...>
    row: int = 0


def _split_names(text: str, sep_alias: str = r"\s+as\s+") -> list[tuple[str, str]]:
    out = []
    for part in re.split(r"[,\n]", text):
        part = part.strip().strip("()").strip()
        if not part or part.startswith("#"):
            continue
        part = re.sub(r"^(type|typeof)\s+", "", part)
        bits = re.split(sep_alias, part)
        orig = bits[0].strip()
        local = bits[1].strip() if len(bits) > 1 else orig
        if orig:
            out.append((local, orig))
    return out


def _py(text: str) -> list[ImportInfo]:
    text = re.sub(r"#.*", "", text).replace("\\\n", " ")
    m = re.match(r"\s*from\s+(\.*[\w.]*)\s+import\s+([\s\S]+)", text)
    if m:
        module, rest = m.group(1), m.group(2).replace("(", " ").replace(")", " ")
        if rest.strip() == "*":
            return [ImportInfo(module, wildcard=True)]
        return [ImportInfo(module, names=dict(_split_names(rest)))]
    m = re.match(r"\s*import\s+([\s\S]+)", text)
    out = []
    if m:
        for local, orig in _split_names(m.group(1)):
            aliases = [local] if local != orig else [orig, orig.split(".")[0]]
            out.append(ImportInfo(orig, aliases=aliases))
    return out


_JS_FROM = re.compile(r"^\s*(?:import|export)\s+(?:type\s+)?([\s\S]*?)\s*from\s*['\"]([^'\"]+)['\"]")
_JS_BARE = re.compile(r"^\s*import\s*['\"]([^'\"]+)['\"]")
_JS_REQ = re.compile(r"(?:(?:const|let|var)\s+([\w$]+|\{[^}]*\})\s*=\s*)?require\(\s*['\"]([^'\"]+)['\"]\s*\)")


def _js(text: str) -> list[ImportInfo]:
    m = _JS_FROM.match(text)
    if m:
        clause, module = m.group(1), m.group(2)
        info = ImportInfo(module, relative=module.startswith("."))
        if text.lstrip().startswith("export"):
            if clause.strip() == "*":
                info.wildcard = True
            braces = re.search(r"\{([^}]*)\}", clause)
            if braces:
                info.names.update(_split_names(braces.group(1)))
            return [info]
        ns = re.search(r"\*\s*as\s+([\w$]+)", clause)
        if ns:
            info.aliases.append(ns.group(1))
        braces = re.search(r"\{([^}]*)\}", clause)
        if braces:
            info.names.update(_split_names(braces.group(1)))
        default = re.match(r"\s*([\w$]+)\s*(?:,|$)", clause)
        if default and default.group(1) not in ("type",):
            info.names[default.group(1)] = "default"
        return [info]
    m = _JS_BARE.match(text)
    if m:
        return [ImportInfo(m.group(1), relative=m.group(1).startswith("."))]
    out = []
    for m in _JS_REQ.finditer(text):
        lhs, module = m.group(1), m.group(2)
        info = ImportInfo(module, relative=module.startswith("."))
        if lhs and lhs.startswith("{"):
            info.names.update(_split_names(lhs.strip("{}"), r"\s*:\s*"))
        elif lhs:
            info.aliases.append(lhs)
        out.append(info)
    return out


def _go(text: str) -> list[ImportInfo]:
    out = []
    for m in re.finditer(r"(?:(?P<alias>[\w.]+)\s+)?\"(?P<path>[^\"]+)\"", text):
        path, alias = m.group("path"), m.group("alias")
        segs = [s for s in path.split("/") if s]
        last = segs[-1] if segs else path
        if re.fullmatch(r"v\d+", last) and len(segs) > 1:
            last = segs[-2]
        last = last.replace("-", "_").split(".")[0]
        info = ImportInfo(path)
        if alias == ".":
            info.wildcard = True
        elif alias != "_":
            info.aliases.append(alias or last)
        out.append(info)
    return out


def _rust_expand(spec: str, prefix: str = "") -> list[tuple[str, str]]:
    spec = spec.strip()
    m = re.match(r"^(.*?)\{(.*)\}$", spec, re.S)
    if m:
        head = (prefix + m.group(1)).rstrip(":")
        parts, depth, cur = [], 0, ""
        for ch in m.group(2):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        out = []
        for part in parts:
            if part.strip():
                out += _rust_expand(part, head + "::" if head else "")
        return out
    alias = ""
    am = re.match(r"^(.*)\s+as\s+(\w+)$", spec)
    if am:
        spec, alias = am.group(1).strip(), am.group(2)
    return [(prefix + spec, alias)]


def _rust(text: str, node_type: str) -> list[ImportInfo]:
    if node_type == "mod_item":
        m = re.search(r"\bmod\s+(\w+)", text)
        return [ImportInfo(f"self::{m.group(1)}", aliases=[m.group(1)], relative=True)] if m else []
    m = re.search(r"\buse\s+([\s\S]+?);", text)
    if not m:
        return []
    out = []
    for path, alias in _rust_expand(m.group(1)):
        segs = path.split("::")
        last = segs[-1]
        module = "::".join(segs[:-1])
        if last == "*":
            out.append(ImportInfo(module, wildcard=True))
        elif last == "self":
            out.append(ImportInfo(module, aliases=[alias or segs[-2] if len(segs) > 1 else module]))
        else:
            # `use crate::db;` (module) and `use crate::db::Db;` (item) look alike:
            # record both readings; resolution keeps whichever exists.
            out.append(ImportInfo(module or last, names={alias or last: last}, aliases=[alias or last]))
            out.append(ImportInfo(path, aliases=[alias or last]))
    return out


def _jvm(text: str) -> list[ImportInfo]:
    text = text.strip().rstrip(";")
    m = re.match(r"import\s+(?:static\s+)?([\w.`]+?)(\.\*|\._)?(?:\s+as\s+(\w+))?\s*$", text)
    if m:
        path = m.group(1).replace("`", "")
        if m.group(2):
            return [ImportInfo(path, wildcard=True)]
        last = path.split(".")[-1]
        return [ImportInfo(path, names={m.group(3) or last: last}),
                ImportInfo(".".join(path.split(".")[:-1]), names={m.group(3) or last: last})]
    m = re.match(r"import\s+([\w.]+)\.\{(.+)\}", text)  # scala selectors
    if m:
        names = dict(_split_names(m.group(2), r"\s*=>\s*"))
        return [ImportInfo(m.group(1), names=names)]
    return []


def _c(text: str) -> list[ImportInfo]:
    m = re.search(r"#\s*(?:include|import)\s*([<\"])([^>\"]+)[>\"]", text)
    if not m:
        return []
    local = m.group(1) == '"'
    return [ImportInfo(m.group(2), wildcard=True, relative=local, external_hint=not local)]


def _csharp(text: str) -> list[ImportInfo]:
    m = re.search(r"using\s+(?:static\s+)?(?:(\w+)\s*=\s*)?([\w.]+)\s*;", text)
    if not m:
        return []
    if m.group(1):
        return [ImportInfo(m.group(2), aliases=[m.group(1)])]
    return [ImportInfo(m.group(2), wildcard=True)]


def _php(text: str) -> list[ImportInfo]:
    out = []
    m = re.search(r"\buse\s+(?:function\s+|const\s+)?([\w\\]+)\\\{([^}]*)\}", text)
    if m:
        for local, orig in _split_names(m.group(2)):
            out.append(ImportInfo(m.group(1) + "\\" + orig, names={local: orig.split("\\")[-1]}))
        return out
    for m in re.finditer(r"\buse\s+(?:function\s+|const\s+)?([\w\\]+)(?:\s+as\s+(\w+))?", text):
        path = m.group(1)
        last = path.split("\\")[-1]
        out.append(ImportInfo(path, names={m.group(2) or last: last}))
    for m in re.finditer(r"\b(?:require|include)(?:_once)?\s*\(?\s*['\"]([^'\"]+)['\"]", text):
        out.append(ImportInfo(m.group(1), wildcard=True, relative=True))
    return out


def _ruby(text: str) -> list[ImportInfo]:
    m = re.search(r"\b(require_relative|require|load)\s*\(?\s*['\"]([^'\"]+)['\"]", text)
    if not m:
        return []
    return [ImportInfo(m.group(2), wildcard=True, relative=m.group(1) == "require_relative")]


def _lua(text: str) -> list[ImportInfo]:
    m = re.search(r"(?:local\s+(\w+)\s*=\s*)?require\s*\(?\s*['\"]([^'\"]+)['\"]", text)
    if not m:
        return []
    return [ImportInfo(m.group(2), aliases=[m.group(1)] if m.group(1) else [], wildcard=not m.group(1))]


def _dart(text: str) -> list[ImportInfo]:
    m = re.search(r"\b(?:import|export|part)\s+['\"]([^'\"]+)['\"](?:\s+as\s+(\w+))?(?:\s+show\s+([\w\s,]+))?", text)
    if not m:
        return []
    uri = m.group(1)
    info = ImportInfo(uri, relative=not uri.startswith(("package:", "dart:")))
    if m.group(2):
        info.aliases.append(m.group(2))
    elif m.group(3):
        info.names = {n.strip(): n.strip() for n in m.group(3).split(",") if n.strip()}
    else:
        info.wildcard = True
    return [info]


def _elixir(text: str) -> list[ImportInfo]:
    m = re.match(r"\s*alias\s+([\w.]+)(?:\s*,\s*as:\s*(\w+))?", text)
    if m:
        return [ImportInfo(m.group(1), aliases=[m.group(2) or m.group(1).split(".")[-1]])]
    m = re.match(r"\s*(?:import|use|require)\s+([\w.]+)", text)
    return [ImportInfo(m.group(1), wildcard=True)] if m else []


def _shell(text: str) -> list[ImportInfo]:
    m = re.match(r"\s*(?:source|\.)\s+['\"]?([^\s'\"]+)", text)
    return [ImportInfo(m.group(1), wildcard=True, relative=True)] if m else []


def _generic(text: str) -> list[ImportInfo]:
    m = re.search(r"['\"]([^'\"]+)['\"]", text)
    if m:
        return [ImportInfo(m.group(1), wildcard=True)]
    m = re.match(r"\s*\w+\s+([\w.:/\\]+)", text)
    return [ImportInfo(m.group(1), wildcard=True)] if m else []


def extract_imports(lang: Lang, node_type: str, text: str) -> list[ImportInfo]:
    fam = lang.fam
    if lang.name == "python":
        return _py(text)
    if fam == "js":
        return _js(text)
    if lang.name == "go":
        return _go(text)
    if lang.name == "rust":
        return _rust(text, node_type)
    if fam == "jvm":
        return _jvm(text)
    if fam == "c":
        return _c(text)
    if lang.name == "csharp":
        return _csharp(text)
    if lang.name == "php":
        return _php(text)
    if lang.name == "ruby":
        return _ruby(text)
    if lang.name == "lua":
        return _lua(text)
    if lang.name == "dart":
        return _dart(text)
    if lang.name == "elixir":
        return _elixir(text)
    if fam == "sh":
        return _shell(text)
    if lang.name == "swift":
        m = re.match(r"\s*import\s+(?:\w+\s+)?([\w.]+)", text)
        return [ImportInfo(m.group(1), wildcard=True, external_hint=True)] if m else []
    return _generic(text)


def collect_imports(tree, src: bytes, lang: Lang) -> list[ImportInfo]:
    out: list[ImportInfo] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if is_comment(node):
            continue
        t = node.type
        text = None
        if IMPORT_RE.search(t) and not t.endswith(("_list", "_clause", "_spec", "_specifier", "_name")):
            text = node_text(node, src)
        elif IMPORT_CALL_RE.search(t) and IMPORT_TEXT_RE.search(node_text(node, src).split("\n")[0]):
            text = node_text(node, src)
        elif t == "mod_item" and node.child_by_field_name("body") is None:
            text = node_text(node, src)
        elif t == "export_statement" and node.child_by_field_name("source") is not None:
            text = node_text(node, src)          # export { a } from "./b"
        if text is not None:
            for info in extract_imports(lang, t, text):
                info.row = start_row(node)
                out.append(info)
            continue
        stack.extend(node.children)
    return out


# --------------------------------------------------------------------------
# Resolving import strings to project files
# --------------------------------------------------------------------------

_EXTS = {
    "python": [".py", ".pyi"],
    "js": [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte", ".d.ts"],
    "c": [".h", ".hpp", ".hh", ".c", ".cc", ".cpp", ".cxx", ".m", ".mm", ".cu", ".cuh"],
    "jvm": [".java", ".kt", ".kts", ".scala", ".groovy"],
}
_INDEX_STEMS = {"index", "__init__", "mod", "lib", "main"}


def _stem(rel: str) -> str:
    base = posixpath.basename(rel)
    if base.endswith(".d.ts"):
        return base[:-5]
    return posixpath.splitext(base)[0]


class Resolver:
    def __init__(self, files: dict[str, Lang]):
        self.files = files
        self.by_stem: dict[str, list[str]] = defaultdict(list)
        self.dirs: dict[str, list[str]] = defaultdict(list)
        for rel in files:
            stem = _stem(rel)
            self.by_stem[stem].append(rel)
            if stem in _INDEX_STEMS:
                parent = posixpath.basename(posixpath.dirname(rel))
                if parent:
                    self.by_stem[parent].append(rel)
            self.dirs[posixpath.dirname(rel)].append(rel)

    def _same_family(self, rel: str, fam: str) -> bool:
        return self.files[rel].fam == fam

    def _exact(self, base: str, fam: str) -> list[str]:
        base = base.lstrip("./") if base.startswith("./") else base
        cands = [base]
        root, ext = posixpath.splitext(base)
        if fam == "js" and ext in (".js", ".jsx", ".mjs", ".cjs"):
            cands += [root + e for e in (".ts", ".tsx", ".mts", ".cts")]
        for e in _EXTS.get(fam, []) + [".rs", ".go", ".rb", ".lua", ".php", ".ex", ".exs", ".dart", ".sh", ".swift", ".cs"]:
            cands.append(base + e)
        for idx in _INDEX_STEMS:
            for e in _EXTS.get(fam, []) + [".rs", ".lua", ".rb"]:
                cands.append(posixpath.join(base, idx + e))
        seen, hits = set(), []
        for c in cands:
            c = posixpath.normpath(c)
            if c in self.files and c not in seen and self._same_family(c, fam):
                seen.add(c)
                hits.append(c)
        return hits[:3]

    def _suffix(self, path: str, fam: str) -> list[str]:
        path = path.strip("/")
        if not path:
            return []
        last = path.split("/")[-1]
        hits = []
        for rel in self.by_stem.get(last, []):
            if not self._same_family(rel, fam):
                continue
            noext = posixpath.splitext(rel)[0]
            if rel.endswith(".d.ts"):
                noext = rel[:-5]
            parent = posixpath.dirname(rel)
            if noext == path or noext.endswith("/" + path) or (
                _stem(rel) in _INDEX_STEMS and (parent == path or parent.endswith("/" + path))
            ):
                hits.append(rel)
        return hits

    def _dir(self, path: str, fam: str) -> list[str]:
        segs = [s for s in path.strip("/").split("/") if s]
        for k in range(len(segs)):
            suffix = "/".join(segs[k:])
            matches = [d for d in self.dirs if d == suffix or d.endswith("/" + suffix)]
            if len(matches) == 1 or (matches and k == 0):
                return [r for d in matches for r in self.dirs[d] if self._same_family(r, fam)]
            if len(segs) - k <= 1:
                break
        return []

    def resolve(self, info: ImportInfo, lang: Lang, from_rel: str) -> list[str]:
        m = info.module.strip()
        fam = lang.fam
        if not m or info.external_hint:
            return []
        from_dir = posixpath.dirname(from_rel)
        if m.startswith(("./", "../")) or info.relative:
            if lang.name == "rust":
                return self._rust_relative(m, from_rel)
            base = posixpath.normpath(posixpath.join(from_dir, m))
            hits = self._exact(base, fam)
            if not hits and fam == "c":
                hits = self._suffix(posixpath.splitext(m)[0], fam)
            if hits and fam == "c":  # util.h -> also util.c / util.cpp next to it
                stem = posixpath.join(posixpath.dirname(hits[0]), _stem(hits[0]))
                hits += [r for r in self._exact(stem, fam) if r not in hits]
            return hits
        if lang.name == "python":
            return self._python(m, from_dir, info)
        path = m
        path = re.sub(r"^package:[^/]+/", "", path)
        path = re.sub(r"^[@~#]/", "", path)
        path = path.replace("::", "/").replace("\\", "/")
        if fam in ("jvm",) or lang.name in ("csharp", "elixir", "lua", "php"):
            path = path.replace(".", "/")
        if lang.name == "elixir":
            path = re.sub(r"(?<!^)(?<!/)([A-Z])", r"_\1", path).lower()
        segs = [s for s in path.split("/") if s and s not in ("crate", "self", "super")]
        if not segs:
            return []
        if lang.name == "go":
            return self._dir("/".join(segs), fam)
        for drop in range(0, min(2, len(segs))):
            cand = "/".join(segs[: len(segs) - drop])
            hits = self._suffix(cand, fam)
            if hits:
                return hits
        if info.wildcard or lang.package_scope:
            return self._dir("/".join(segs), fam)
        return []

    def _python(self, module: str, from_dir: str, info: ImportInfo) -> list[str]:
        if module.startswith("."):
            dots = len(module) - len(module.lstrip("."))
            pkg = from_dir
            for _ in range(dots - 1):
                pkg = posixpath.dirname(pkg)
            rest = module.lstrip(".")
            base = posixpath.join(pkg, *rest.split(".")) if rest else pkg
            hits = self._exact(base, "python") if rest else []
            if not hits:  # from . import x  -> x is a module
                for orig in info.names.values():
                    hits += self._exact(posixpath.join(base, orig), "python")
            return hits
        hits = self._suffix(module.replace(".", "/"), "python")
        if not hits and "." in module:  # from pkg.mod import Name, where Name is a class in pkg/mod.py
            hits = self._suffix(module.rsplit(".", 1)[0].replace(".", "/"), "python")
        return hits

    def _rust_relative(self, module: str, from_rel: str) -> list[str]:
        name = module.split("::")[-1]
        here = posixpath.dirname(from_rel)
        stem = _stem(from_rel)
        bases = [posixpath.join(here, name)]
        if stem not in ("mod", "lib", "main"):
            bases.append(posixpath.join(here, stem, name))
        hits = []
        for base in bases:
            for cand in (base + ".rs", posixpath.join(base, "mod.rs")):
                if cand in self.files:
                    hits.append(cand)
        return hits


def external_name(info: ImportInfo, lang: Lang) -> str:
    m = info.module.strip()
    if lang.name == "python":
        return m.lstrip(".").split(".")[0] or m
    if lang.fam == "js":
        parts = m.split("/")
        return "/".join(parts[:2]) if m.startswith("@") else parts[0]
    if lang.name == "rust":
        return m.split("::")[0]
    return m


# --------------------------------------------------------------------------
# The graph
# --------------------------------------------------------------------------


@dataclass
class BlockRef:
    id: str
    rel: str
    kind: str
    symbol: str


@dataclass
class FileFacts:
    rel: str
    lang: Lang
    units: list
    refs: FileRefs
    imports: list[ImportInfo]
    lean: object = None            # LeanChunker; Lean files are linked by ``lean.link``


@dataclass
class Graph:
    uses: dict[str, list[tuple[str, str]]]        # block id -> [(target id, name used)]
    externals: dict[str, list[str]]               # block id -> [package]
    file_uses: dict[str, set[str]]                # rel -> rels it imports
    file_externals: dict[str, set[str]]           # rel -> packages


@dataclass
class _Imports:
    names: dict[str, list[tuple[list[str], str, ImportInfo]]] = field(default_factory=lambda: defaultdict(list))
    aliases: dict[str, list[tuple[list[str], ImportInfo]]] = field(default_factory=lambda: defaultdict(list))
    wildcards: list[str] = field(default_factory=list)
    siblings: list[str] = field(default_factory=list)    # files of the same package folder


_RANK = {"function": 0, "method": 0, "class": 0, "header": 0, "struct": 0, "interface": 0,
         "trait": 0, "enum": 0, "type": 1, "statements": 2, "members": 3}


class Linker:
    """Resolves references to blocks. When in doubt it makes no link."""

    def __init__(self, files: list[FileFacts]):
        self.files = {f.rel: f for f in files}
        self.resolver = Resolver({f.rel: f.lang for f in files})
        self.top: dict[str, dict[str, list[BlockRef]]] = defaultdict(lambda: defaultdict(list))
        self.member: dict[str, dict[tuple[str, str], list[BlockRef]]] = defaultdict(lambda: defaultdict(list))
        self.owners: dict[str, list[str]] = defaultdict(list)     # class name -> files with its members
        self.spans: dict[str, tuple[list[int], list]] = {}
        self.externals: dict[str, set[str]] = defaultdict(set)
        self.file_uses: dict[str, set[str]] = defaultdict(set)
        self.file_externals: dict[str, set[str]] = defaultdict(set)
        for f in files:
            self._index(f)
        self.imports = {f.rel: self._import_table(f) for f in files}

    def _index(self, f: FileFacts) -> None:
        blocks = [b for unit in f.units for b in unit.blocks]
        self.spans[f.rel] = ([b.start for b in blocks], blocks)
        top, member = self.top[f.rel], self.member[f.rel]
        for b in blocks:
            ref = BlockRef(b.id, f.rel, b.kind, b.symbol)
            for name in b.defines_top:
                top[name].append(ref)
            if b.default_export:
                top["default"].append(ref)
            named = [b.symbol.split(".")[-1]] if b.kind == "header" and b.symbol else []
            for owner, name in b.defines_member:
                short = owner.split(".")[-1]
                member[(owner, name)].append(ref)
                if short != owner:
                    member[(short, name)].append(ref)
                named.append(short)
            for name in named:
                if f.rel not in self.owners[name]:
                    self.owners[name].append(f.rel)
        for refs in top.values():
            refs.sort(key=lambda r: _RANK.get(r.kind, 1))

    def _import_table(self, f: FileFacts) -> _Imports:
        table = _Imports()
        for info in f.imports:
            targets = [t for t in self.resolver.resolve(info, f.lang, f.rel) if t != f.rel]
            if targets:
                self.file_uses[f.rel].update(targets)
            elif not info.module.startswith((".", "/")) and info.module:
                self.file_externals[f.rel].add(external_name(info, f.lang))
            for local, orig in info.names.items():
                table.names[local].append((targets, orig, info))
                modules = [t for t in targets if _stem(t) == orig and orig not in self.top[t]]
                if modules:                       # from . import codes
                    table.aliases[local].append((modules, info))
            for alias in info.aliases:
                table.aliases[alias].append((targets, info))
            if info.wildcard:
                table.wildcards += targets
        if f.lang.package_scope:
            table.siblings = [r for r in self.resolver.dirs.get(posixpath.dirname(f.rel), [])
                              if r != f.rel and self.files[r].lang.fam == f.lang.fam]
        return table

    # ------------------------------------------------------------- lookups

    def _block_at(self, rel: str, row: int):
        starts, blocks = self.spans[rel]
        i = bisect.bisect_right(starts, row) - 1
        return blocks[i] if i >= 0 else None

    def _find_top(self, rel: str, name: str, depth: int = 0) -> list[BlockRef]:
        """``name`` as seen by an importer of ``rel``: defined there, or re-exported."""
        hit = self.top[rel].get(name) if rel in self.top else None
        if hit:
            return hit[:1]
        table = self.imports.get(rel)
        if depth > 3 or table is None:
            return []
        for targets, orig, _info in table.names.get(name, ()):
            for t in targets:
                hit = self._find_top(t, orig, depth + 1)
                if hit:
                    return hit
        for t in table.wildcards if name != "default" else ():
            hit = self._find_top(t, name, depth + 1)
            if hit:
                return hit
        return []

    def _imported(self, f: FileFacts, block, entries) -> list[BlockRef]:
        out = []
        for targets, orig, info in entries:
            for t in targets:
                out += self._find_top(t, orig)
            if not targets and info.module:
                self.externals[block.id].add(external_name(info, f.lang))
        return out[:2]

    def _class_files(self, f: FileFacts, name: str) -> list[tuple[str, str]]:
        """Where members of the class that ``f`` calls ``name`` live: (file, class name)."""
        table = self.imports[f.rel]
        out: list[tuple[str, str]] = []
        if name in self.top[f.rel] or f.rel in self.owners.get(name, ()):
            out.append((f.rel, name))
        for targets, orig, _info in table.names.get(name, ()):
            for t in targets:
                out += [(hit.rel, orig if orig != "default" else hit.symbol) for hit in self._find_top(t, orig)]
        near = {posixpath.dirname(rel) for rel, _ in out} | {posixpath.dirname(f.rel)}
        others = [r for r in self.owners.get(name, ()) if self.files[r].lang.fam == f.lang.fam]
        if f.lang.package_scope:                 # methods may sit in another file of the package
            out += [(r, name) for r in others if posixpath.dirname(r) in near]
        if not out and len(others) == 1:
            out.append((others[0], name))
        return out

    def _member_of(self, f: FileFacts, class_name: str, name: str) -> list[BlockRef]:
        for rel, owner in self._class_files(f, class_name):
            hit = self.member[rel].get((owner, name))
            if hit:
                return hit[:1]
        return []

    def _types_of(self, f: FileFacts, ref: Ref, parts: list[str]) -> set[str]:
        """Classes that the variable ``a`` / ``self.a`` / ``x.a`` may hold."""
        table, var = self.imports[f.rel], parts[-1].lstrip("@#")
        found: list[tuple[FileFacts, set[str]]] = []
        if len(parts) > 1:
            found.append((f, f.refs.attrs.get(var, set())))
        else:
            scope = ref.scope.local(var)
            if scope is not None:
                found.append((f, scope.names[var]))
            else:
                found.append((f, f.refs.top.names.get(var, set()) | f.refs.attrs.get(var, set())))
                for targets, orig, _info in table.names.get(var, ()):   # from .api import store
                    found += [(self.files[t], self.files[t].refs.top.names.get(orig, set())) for t in targets]
        out = set()
        for owner, types in found:
            for t in types:
                if not t.startswith("()"):
                    out.add(t)
                    continue
                fn = [p for p in re.split(r"::|\.", t[2:]) if p]
                sources = [owner.rel] + self.imports[owner.rel].siblings
                if len(fn) > 1:
                    sources = [r for ts, _ in self.imports[owner.rel].aliases.get(fn[-2], ()) for r in ts]
                else:
                    sources += [r for ts, _o, _i in self.imports[owner.rel].names.get(fn[-1], ()) for r in ts]
                for rel in sources:
                    out |= self.files[rel].refs.returns.get(fn[-1], set())
        return out

    def _bare(self, f: FileFacts, ref: Ref, block) -> list[BlockRef]:
        name, table = ref.name, self.imports[f.rel]
        if ref.scope.local(name) is not None:
            return []                             # a parameter or local variable
        if block.container and f.lang.implicit_this:
            hit = self.member[f.rel].get((block.container, name))
            if hit:
                return hit[:1]
        if name in self.top[f.rel]:
            return self.top[f.rel][name][:1]
        if name in table.names:
            return self._imported(f, block, table.names[name])
        if name in table.aliases:                 # const app = require("./app"); app()
            return self._imported(f, block, [(t, "default", i) for t, i in table.aliases[name]])
        if name in STOP_NAMES or len(name) < 2:
            return []
        for t in table.wildcards + table.siblings:
            hit = self._find_top(t, name)
            if hit:
                return hit
        return []

    def _qualified(self, f: FileFacts, ref: Ref, block) -> list[BlockRef]:
        name, qual, table = ref.name, ref.qual, self.imports[f.rel]
        if qual == "?":
            return []
        if qual in SELF_NAMES:
            return self._member_of(f, block.container.split(".")[-1], name) if block.container else []
        parts = [p for p in re.split(r"::|->|\?\.|!\.|\.", qual) if p] or [qual]
        shadowed = len(parts) == 1 and ref.scope.local(parts[0]) is not None
        if qual in table.aliases and not shadowed:
            entries = [(t, name, i) for t, i in table.aliases[qual]]
            hit = self._imported(f, block, entries)
            if hit or qual not in table.names:
                return hit
        if not shadowed:
            hit = self._member_of(f, parts[-1], name)
            if hit:
                return hit
        hits = {h.id: h for t in self._types_of(f, ref, parts) for h in self._member_of(f, t, name)}
        return list(hits.values()) if len(hits) == 1 else []

    # --------------------------------------------------------------- graph

    def graph(self) -> Graph:
        uses: dict[str, dict[tuple[str, str], None]] = defaultdict(dict)

        def add(block, target: BlockRef, name: str) -> None:
            if target.id != block.id:
                uses[block.id][(target.id, name)] = None

        for f in self.files.values():
            table = self.imports[f.rel]
            for info in f.imports:                # what the import lines bring in
                block = self._block_at(f.rel, info.row)
                if block is None or block.kind != "imports":
                    continue
                for local, orig in info.names.items():
                    for targets, o, i in table.names.get(local, ()):
                        if i is info and o == orig:
                            for t in targets:
                                for hit in self._find_top(t, orig):
                                    add(block, hit, local if orig == "default" else orig)
            for ref in f.refs.refs:
                block = self._block_at(f.rel, ref.row)
                if block is None or block.kind == "imports":
                    continue
                if ref.qual is None and ref.name in block.defines_top:
                    continue
                for target in (self._bare if ref.qual is None else self._qualified)(f, ref, block):
                    add(block, target, ref.name)
        return Graph(
            uses={k: list(v) for k, v in uses.items()},
            externals={k: sorted(v) for k, v in self.externals.items()},
            file_uses=self.file_uses,
            file_externals=self.file_externals,
        )


def build_graph(files: list[FileFacts]) -> Graph:
    graph = Linker([f for f in files if f.lean is None]).graph()
    lean_files = [f for f in files if f.lean is not None]
    if lean_files:
        from . import lean

        lean.link(lean_files, graph)
    return graph

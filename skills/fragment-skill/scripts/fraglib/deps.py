"""Dependency links between blocks ("Depends on" / "Used by").

How it works:

1. ``collect_refs`` walks a file's syntax tree and records every identifier
   that is *used* (not defined), with its qualifier if it is accessed as
   ``qual.name`` / ``qual::name`` / ``qual->name``.
2. ``extract_imports`` reads the import statements (with per-language
   regexes over the import node's text, which is sturdier across grammar
   versions than walking node types).
3. ``Resolver`` maps import strings onto project files (relative paths,
   dotted modules, Go package folders, Rust ``crate::`` paths, C includes ...).
4. ``build_graph`` resolves each reference: same file first, then imported
   names / module aliases, then (for Go/Java/Kotlin/Scala/C#/Swift) the files
   of the same folder.

It is a heuristic, not a compiler: it prefers missing a link to inventing one.
The agent filling in the fragments is told to double-check surprising links.
"""

from __future__ import annotations

import bisect
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .chunker import IMPORT_RE, IMPORT_TEXT_RE
from .languages import Lang
from .parsing import is_comment, node_text, start_row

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


@dataclass
class Ref:
    row: int
    name: str
    qual: str | None = None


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


def collect_refs(tree, src: bytes) -> list[Ref]:
    refs: list[Ref] = []
    stack = [(tree.root_node, None, 0)]
    while stack:
        node, fld, flags = stack.pop()
        if is_comment(node):
            continue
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
            refs.append(Ref(start_row(node), node_text(node, src), _qualifier(node, src)))
            continue
        nflags = flags
        if IMPORT_RE.search(t):
            nflags |= _IN_IMPORT
        if "parameter" in t and "type" not in t:
            nflags |= _IN_PARAMS
        if "type" in t or fld in ("type", "return_type"):
            nflags |= _IN_TYPE
        kids = node.children
        for i in range(len(kids) - 1, -1, -1):
            try:
                child_field = node.field_name_for_child(i)
            except Exception:  # pragma: no cover
                child_field = None
            stack.append((kids[i], child_field, nflags))
    return refs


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
        elif t in ("call", "call_expression", "command", "function_call", "lexical_declaration",
                   "variable_declaration", "local_variable_declaration") and \
                IMPORT_TEXT_RE.search(node_text(node, src).split("\n")[0]):
            text = node_text(node, src)
        elif t == "mod_item" and node.child_by_field_name("body") is None:
            text = node_text(node, src)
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
    refs: list[Ref]
    imports: list[ImportInfo]
    lean: object = None            # LeanChunker; Lean files are linked by ``lean.link``


@dataclass
class Graph:
    uses: dict[str, list[tuple[str, str]]]        # block id -> [(target id, symbol)]
    externals: dict[str, list[str]]               # block id -> [package]
    file_uses: dict[str, set[str]]                # rel -> rels it imports
    file_externals: dict[str, set[str]]           # rel -> packages


_RANK = {"function": 0, "method": 0, "class": 0, "header": 0, "struct": 0, "interface": 0,
         "trait": 0, "enum": 0, "type": 1, "statements": 2, "members": 3}


def build_graph(files: list[FileFacts]) -> Graph:
    lean_files = [f for f in files if f.lean is not None]
    graph = _build_graph([f for f in files if f.lean is None])
    if lean_files:
        from . import lean

        lean.link(lean_files, graph)
    return graph


def _build_graph(files: list[FileFacts]) -> Graph:
    langs = {f.rel: f.lang for f in files}
    resolver = Resolver(langs)
    top: dict[str, dict[str, list[BlockRef]]] = defaultdict(lambda: defaultdict(list))
    member: dict[str, dict[tuple[str, str], list[BlockRef]]] = defaultdict(lambda: defaultdict(list))
    containers: dict[str, list[str]] = defaultdict(list)
    spans: dict[str, tuple[list[int], list]] = {}

    for f in files:
        starts, blocks = [], []
        for unit in f.units:
            for b in unit.blocks:
                ref = BlockRef(b.id, f.rel, b.kind, b.symbol)
                for name in b.defines_top:
                    top[f.rel][name].append(ref)
                if b.default_export and b.defines_top:
                    top[f.rel]["default"].append(ref)
                for owner, name in b.defines_member:
                    member[f.rel][(owner, name)].append(ref)
                    member[f.rel][(owner.split(".")[-1], name)].append(ref)
                if b.kind in ("header",) or (b.defines_member and b.defines_top):
                    for name in b.defines_top:
                        containers[name].append(f.rel)
                starts.append(b.start)
                blocks.append(b)
        for d in top[f.rel].values():
            d.sort(key=lambda r: _RANK.get(r.kind, 1))
        spans[f.rel] = (starts, blocks)

    uses: dict[str, dict[str, str]] = defaultdict(dict)
    externals: dict[str, set[str]] = defaultdict(set)
    file_uses: dict[str, set[str]] = defaultdict(set)
    file_ext: dict[str, set[str]] = defaultdict(set)

    for f in files:
        names: dict[str, list[tuple[list[str], str, ImportInfo]]] = defaultdict(list)
        aliases: dict[str, list[tuple[list[str], ImportInfo]]] = defaultdict(list)
        wildcard_files: list[str] = []
        for info in f.imports:
            targets = [t for t in resolver.resolve(info, f.lang, f.rel) if t != f.rel]
            if targets:
                file_uses[f.rel].update(targets)
            elif not info.module.startswith((".", "/")) and info.module:
                file_ext[f.rel].add(external_name(info, f.lang))
            for local, orig in info.names.items():
                names[local].append((targets, orig, info))
            for alias in info.aliases:
                aliases[alias].append((targets, info))
            if info.wildcard:
                wildcard_files += targets
        same_dir = []
        if f.lang.package_scope:
            d = posixpath.dirname(f.rel)
            same_dir = [r for r in resolver.dirs.get(d, []) if r != f.rel and langs[r].fam == f.lang.fam]

        starts, blocks = spans[f.rel]
        for ref in f.refs:
            idx = bisect.bisect_right(starts, ref.row) - 1
            if idx < 0:
                continue
            src_block = blocks[idx]
            if src_block.kind == "imports":
                continue
            found = _resolve_ref(ref, src_block, f, top, member, containers, names, aliases,
                                 wildcard_files, same_dir, externals)
            for target in found:
                if target.id != src_block.id:
                    uses[src_block.id].setdefault(target.id, target.symbol)

    return Graph(
        uses={k: list(v.items()) for k, v in uses.items()},
        externals={k: sorted(v) for k, v in externals.items()},
        file_uses=file_uses,
        file_externals=file_ext,
    )


def _resolve_ref(ref, block, f, top, member, containers, names, aliases, wildcard_files,
                 same_dir, externals) -> list[BlockRef]:
    name, qual = ref.name, ref.qual
    if name in block.defines_top:
        return []
    rel = f.rel
    if qual is None:
        if name in STOP_NAMES or len(name) < 2:
            return []
        if block.container and f.lang.implicit_this:
            hit = member[rel].get((block.container, name))
            if hit:
                return hit[:1]
        if name in top[rel]:
            return top[rel][name][:1]
        if name in names:
            out = []
            for targets, orig, info in names[name]:
                for t in targets:
                    hit = top[t].get(orig) or (top[t].get("default") if orig == "default" else None)
                    if hit:
                        out.append(hit[0])
                if not targets and info.module:
                    externals[block.id].add(external_name(info, f.lang))
            if out:
                return out[:2]
            return []
        for t in wildcard_files:
            if name in top[t]:
                return top[t][name][:1]
        for t in same_dir:
            if name in top[t]:
                return top[t][name][:1]
        return []
    # qualified: qual.name
    if qual == "?":
        return []
    if qual in SELF_NAMES:
        owner = block.container
        if not owner:
            return []
        hit = member[rel].get((owner, name))
        if hit:
            return hit[:1]
        for t in containers.get(owner.split(".")[-1], []):
            hit = member[t].get((owner.split(".")[-1], name))
            if hit:
                return hit[:1]
        return []
    if qual in aliases:
        out = []
        for targets, info in aliases[qual]:
            for t in targets:
                hit = top[t].get(name)
                if hit:
                    out.append(hit[0])
            if not targets and info.module:
                externals[block.id].add(external_name(info, f.lang))
        return out[:2]
    head = qual.split(".")[-1].split("::")[-1]
    candidates: list[tuple[str, str]] = []   # (file, owner name in that file)
    if head in top[rel]:
        candidates.append((rel, head))
    for targets, orig, _info in names.get(head, []):
        candidates += [(t, orig) for t in targets]
    candidates += [(t, head) for t in containers.get(head, []) if (t, head) not in candidates]
    for t, owner in candidates:
        hit = member[t].get((owner, name))
        if hit:
            return hit[:1]
    return []

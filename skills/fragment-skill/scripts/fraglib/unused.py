"""Which functions, classes and methods nothing in the project seems to use.

This is a search by name, not a compiler. A declaration counts as used when its name
appears in any code that is used itself: in another function, at the top level of a file,
in a string, in a template or a config file. Comments, docstrings and documentation do
not count. Two things with the same name are used together, so the check misses some
unused code, but what it lists is rarely in use.

How it works:

1. Every file is cut into regions: one per declaration, and the rest of the file. A region
   knows which declared names it mentions.
2. The search starts at what runs by itself: top-level code, and declarations that
   something outside the project calls (``main``, ``@app.route``, ``override``, methods of a
   class that extends a library class). From there it follows the names.
3. The same search from the test files finds what only tests use.
4. Everything else is unused: nobody mentions it, or only other unused code does.
"""

from __future__ import annotations

import bisect
import fnmatch
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .chunker import Chunker
from .languages import Lang
from .lean import IMPORTS, full_name, scan_commands
from .markers import scan
from .parsing import find_body, is_comment, parse, walk
from .pipeline import (
    DEFAULT_OUT, EXCLUDE_DIRS, GENERATED, OPTION_DEFAULTS, Config, FragError, _git_files, _looks_minified, _read,
    _walk_files, discover, find_out_dir, git_toplevel, load_config,
)

# The languages whose declarations are judged. Files in other languages still count as users.
JUDGED = {
    "python", "javascript", "typescript", "tsx", "go", "rust", "java", "kotlin", "scala", "csharp", "c", "cpp",
    "swift", "dart", "php", "ruby", "bash", "zsh", "lua", "elixir", "lean",
}
MAX_OTHER_BYTES = 2_000_000     # larger data files are not searched for names

_WORD_RE = re.compile(r"[^\W\d]\w*")
_LEAN_WORD_RE = re.compile(r"[^\W\d][\w'!?]*")

_TEST_RE = re.compile(
    r"(?:^|/)(?i:(?:[^/]*[._ -])?(?:tests?|testing)(?:[._ -][^/]*)?|specs?|__mocks__|e2e|testdata)/|(?:^|/)[^/]*[a-z0-9]Tests?/"
    r"|(?:^|/)(?:test_[^/]*|conftest|[^/]*(?:_test|_spec|\.test|\.spec))\.\w+$"
    r"|[a-z0-9]Tests?\.(?:java|kt|kts|scala|groovy|swift|cs|php|dart|cpp|cc|m|mm)$")
_GENERATED_RE = re.compile(r"@generated|\bauto[- ]?generated\b|\bdo not (?:edit|modify)\b|\bgenerated (?:by|from|with)\b", re.I)
_DOC_RE = re.compile(r"\.(?:md|markdown|mdx|rst|adoc|org|tex|bib|log|csv|tsv|svg)$"
                     r"|(?:^|/)(?:licen[cs]e|notice|changelog|authors|contributors|readme)[^/]*$", re.I)

# Called by a runtime, a framework or the language, not by name.
HOOKS = {
    "main", "init", "deinit", "constructor", "initialize", "new", "setup", "teardown", "setUp", "tearDown", "handler",
    "lambda_handler", "application", "app", "create_app", "activate", "deactivate", "middleware", "upgrade", "downgrade",
    "getServerSideProps", "getStaticProps", "getStaticPaths", "generateMetadata", "generateStaticParams", "loader", "action",
    "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "toString", "equals", "hashCode", "compareTo", "compare",
    "clone", "finalize", "hash", "encode", "toJSON", "valueOf", "respond_to_missing", "method_missing", "inspect", "to_s",
    "dispose", "Dispose", "ToString", "Equals", "GetHashCode", "Main", "drop", "fmt", "readObject", "writeObject", "readResolve",
    "writeReplace", "readObjectNoData",
}
# Attributes and decorators that leave it to the project to call the declaration.
_QUIET_ATTRS = {
    "property", "staticmethod", "classmethod", "cached_property", "lru_cache", "cache", "wraps", "dataclass", "contextmanager",
    "asynccontextmanager", "total_ordering", "abstractmethod", "overload", "final", "unique", "runtime_checkable", "setter",
    "getter", "deleter",
    "inline", "must_use", "derive", "cold", "doc", "track_caller", "non_exhaustive", "repr",
    "Suppress", "SuppressWarnings", "Nullable", "NotNull", "NonNull", "SafeVarargs", "JvmStatic",
    "JvmOverloads", "JvmField", "Throws", "FunctionalInterface", "Serializable", "Composable",
    "MainActor", "discardableResult", "available", "inlinable", "ViewBuilder", "Observable", "frozen", "unchecked", "Sendable",
    "nodiscard", "maybe_unused", "noreturn",
    # Lean
    "reducible", "irreducible", "nolint", "expose", "semireducible", "noinline", "specialize", "always_inline",
}
# A class with only these above it gets no calls from a library.
_QUIET_BASES = {
    "object", "ABC", "ABCMeta", "Generic", "Protocol", "NamedTuple", "TypedDict", "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag",
    "Exception", "BaseException", "Error", "RuntimeException", "Throwable", "ValueError", "TypeError", "KeyError", "RuntimeError",
    "LookupError", "OSError", "IOError", "ArithmeticError", "StandardError", "ArgumentError", "Object", "Any", "AnyObject",
    "Record",
    "Sendable", "Codable", "Decodable", "Encodable", "Equatable", "Hashable", "Identifiable", "CaseIterable", "Comparable",
    "LocalizedError", "String", "Int", "Serializable", "Cloneable", "Parcelable", "metaclass", "tuple",
    "list", "dict", "set", "str", "int",
}
_HEADER_WORDS = {
    "class", "struct", "interface", "enum", "object", "record", "union", "trait", "protocol", "extension", "actor", "mixin", "module",
    "impl", "type", "extends", "implements", "with", "on", "where", "for", "public", "private", "protected", "internal", "fileprivate",
    "final", "sealed", "abstract", "static", "open", "data", "export", "default", "declare", "template", "typename", "partial",
    "readonly", "indirect", "companion", "inner", "value", "annotation", "override", "base", "virtual", "const", "unsafe", "case", "pub",
    "crate", "def", "end", "in", "out", "constructor", "typedef",
}
_ATTR_RE = re.compile(r"@([\w.:]+)|#\[\s*([\w:]+)|(?<![\w\])])\[\[?\s*([A-Za-z_][\w:]*)")
_PUBLIC_RE = re.compile(r"\b(?:export|public|open)\b|\bpub\b(?!\s*\()")
_PRIVATE_RE = re.compile(r"\b(?:private|fileprivate|defp)\b")
_CALLED_RE = re.compile(r"\b(?:override|extern|operator|virtual|abstract|export\s+default)\b")
_NOT_JUDGED_RE = re.compile(r"^enum_(?:constant|member|entry|case|variant)|_enum_entry$|^enum_member|^alias$")
_ABOVE_TYPES = {"class", "struct", "interface", "enum", "object", "record", "union", "trait", "protocol", "actor", "mixin",
                "module", "type", "typealias", "structure", "inductive"}


@dataclass(eq=False)
class Node:
    """A declaration, or (``short == ""``) a container that only adds members to a type."""

    rel: str
    start: int              # characters in the text without markers
    end: int
    short: str = ""         # the last part of the name, as it is used
    name: str = ""
    kind: str = ""
    row: int = 0            # row of the name, in the text without markers
    line: int = 0           # 1-based, in the file as it is
    id: str = ""            # hash of the snippet it is in, when the source has markers
    parent: "Node | None" = None
    attach: str = ""        # the type this belongs to when it is written outside of it
    called: bool = False    # something outside the project calls it
    public: bool = False    # visible from outside the project
    private: bool = False   # a library cannot call it
    attributes: bool = False    # carries an attribute that something else may look for
    by_member: bool = False     # used through its members, which do not name it (C# extension methods)
    bases: set[str] = field(default_factory=set)
    checkable: bool = True
    # Filled in by the search:
    names: set[str] = field(default_factory=set)
    children: list["Node"] = field(default_factory=list)
    mentioned: bool = False
    state: str = ""         # "" | "live" | "tests"

    @property
    def is_type(self) -> bool:
        return self.kind in _ABOVE_TYPES


@dataclass
class Found:
    node: Node
    why: str                # "nothing" | "tests" | "unused"
    by: list[str]           # what mentions it, unless that is a test file
    extends: list[str]      # classes from outside the project: a framework may look for these

    def as_dict(self) -> dict:
        n = self.node
        return {"name": n.name, "kind": n.kind, "file": n.rel, "line": n.line, "used_by": self.why, "through": self.by,
                "extends": self.extends, "public": n.public, "id": n.id or None}


@dataclass
class Result:
    checked: int
    files: int
    found: list[Found]
    other_langs: list[str]      # languages in the chosen files that are not judged


# --------------------------------------------------------------------------
# Reading files
# --------------------------------------------------------------------------


class _File:
    """The declarations of one source file, and its text without comments and docstrings."""

    def __init__(self, rel: str, text: str, tree, lang: Lang):
        self.rel, self.lang = rel, lang
        self.nodes: list[Node] = []
        self.skip: list[tuple[int, int]] = []       # where the names of declarations are written
        if lang.name == "lean":
            self._lean(tree)
        else:
            self._syntax_tree(text, tree)

    # ------------------------------------------------------------ Lean

    def _lean(self, tree) -> None:
        parts, pos = [], 0
        for kind, a, z in tree.spans:               # strings stay: s!"{foo x}" uses foo
            if kind != "string":
                parts += [tree.text[pos:a], re.sub(r"[^\n]", " ", tree.text[a:z])]
                pos = z
        self.text = "".join(parts) + tree.text[pos:]
        for c in scan_commands(tree):
            if c.kw in IMPORTS or c.kw in ("namespace", "section", "end", "open"):
                self.skip.append((c.start, c.end))  # names a namespace, not the type of the same name
                continue
            head = c.heads[0]
            if len(c.heads) != 1 or not head.name or c.kw in ("instance", "example"):
                continue
            before = tree.masked[c.start:head.offset]
            short = re.findall(r"«[^»]*»|[^.«»]+", head.name)[-1]
            attrs = [w for group in re.findall(r"@\[([^\]]*)\]", before) for part in group.split(",")
                     for w in [w for w in _WORD_RE.findall(part) if w not in ("local", "scoped")][:1]]
            self.nodes.append(Node(
                self.rel, c.start, c.end, short, full_name(c, head.name), c.kw, tree.row(head.name_end - 1),
                called=short == "main" or any(a not in _QUIET_ATTRS for a in attrs),
                private="private" in before.split(), checkable=not short.startswith("«")))
            self.nodes[-1].called |= not self.nodes[-1].checkable
            self.skip.append((head.name_end - len(head.name), head.name_end))

    # ------------------------------------------------- other languages

    def _syntax_tree(self, text: str, tree) -> None:
        src = bytearray(text.encode("utf-8"))
        for node in walk(tree.root_node):
            if is_comment(node) or self._is_docstring(node):
                a, z = node.start_byte, node.end_byte
                src[a:z] = re.sub(rb"[^\n]", b" ", bytes(src[a:z]))
        self.src = bytes(src)
        self.text = self.src.decode("utf-8", "replace")
        self.wide = [i for i, b in enumerate(self.src) if 0x80 <= b < 0xC0]     # inside a character
        self.starts = [0] + [m.end() for m in re.finditer("\n", self.text)]
        self.chunker = Chunker(text, tree, self.lang)
        if self.lang.name in JUDGED:
            self._items(self.chunker._top_items(), None)

    def _is_docstring(self, node) -> bool:
        if node.type == "docstring":
            return True
        if self.lang.name != "python" or node.type != "expression_statement":
            return False
        kids = node.named_children
        return len(kids) == 1 and kids[0].type in ("string", "concatenated_string")

    def _at(self, byte: int) -> int:
        return byte - bisect.bisect_left(self.wide, byte)

    def _items(self, items: list, parent: Node | None) -> None:
        for it in items:
            if it.kind not in ("callable", "container", "type"):
                continue
            a, inner, z = self._at(it.node.start_byte), self._at(it.inner.start_byte), self._at(it.last.end_byte)
            full = it.name.replace("::", ".").replace(":", ".")
            short = re.sub(r"[?!=]$", "", full.rpartition(".")[2])
            keyword = it.keyword or "type"
            owner = it.qual.replace("::", ".").rpartition(".")[2] or full.rpartition(".")[0].rpartition(".")[2]
            node = Node(self.rel, a, z, parent=parent, attach=owner)
            short = short.lstrip("#")
            body = find_body(it.inner) if it.kind == "container" else None
            at = re.compile(rf"(?<!\w){re.escape(short)}(?!\w)").search(self.text, inner, z) if short else None
            head = self.text[a:at.start()] if at else self.text[a:inner]
            if it.kind == "container" and (it.inner.type == "impl_item" or keyword in ("impl", "extension")):
                node.attach = short                             # adds to a type that is declared elsewhere
                node.called = it.inner.child_by_field_name("trait") is not None
            elif short and at and len(it.all_names()) <= 1 and not _NOT_JUDGED_RE.search(it.inner.type):
                above = (parent.name or parent.attach) if parent else ""
                node.short, node.name = short, f"{above}.{full}" if above else f"{owner}.{short}" if owner else full
                node.kind = ("method" if parent or owner else "function") if it.kind == "callable" else keyword
                node.checkable = bool(_WORD_RE.fullmatch(short)) and keyword != "test"
                node.row = bisect.bisect_right(self.starts, at.start()) - 1
                node.public = bool(_PUBLIC_RE.search(head)) or owner == "exports" or (
                    self.lang.name == "go" and short[:1].isupper())
                node.private = short.startswith("__") or "#" in it.name or bool(_PRIVATE_RE.search(head))
                node.by_member = bool(re.search(r"\bstatic\s+(?:\w+\s+)*class\b|\bimplicit\s+class\b", head))
                node.called = not node.checkable or it.default_export or self._called_from_outside(it, node, head)
                self.skip.append((at.start(), at.end()))
            else:                                               # several on one line, or no name: not judged
                node.kind = keyword if it.kind != "callable" else "function"
                node.called = True
            if parent and node.attributes:
                parent.called = True                            # @Test, @GetMapping ...: a framework looks for the class
            if self.rel.endswith(".d.ts") or (self.lang.fam == "js" and it.ns and not _WORD_RE.fullmatch(it.ns)):
                node.called = True                              # adds to the types of a library
            if it.kind != "callable":
                node.bases = self._bases(it, body, at.end() if at else inner)
            if self.lang.name == "rust" and "test" in (it.ns or it.name).split(".")[-1]:
                node.kind, node.short, node.called = "tests", "", True
            self.nodes.append(node)
            if body is not None and node.kind != "tests":
                inside = self.chunker._flatten(self.chunker._items(body), depth=1)
                node.called |= any(m.kind == "callable" and m.name in ("main", "Main") for m in inside)
                self._items(inside, node)

    def _bases(self, it, body, name_end: int) -> set[str]:
        """The classes, interfaces and traits in the head of a type."""
        end = self._at(body.start_byte) if body is not None else name_end
        text = self.text[name_end:end]
        if self.lang.name != "python":
            text = re.sub(r"<[^<>]*>", " ", re.sub(r"<[^<>]*>", " ", text)) if self.lang.name != "ruby" else text
            text = re.sub(r"\([^()]*\)", " ", re.sub(r"\([^()]*\)", " ", text))
        return {w for w in _WORD_RE.findall(text) if w not in _HEADER_WORDS and w not in _QUIET_BASES
                and not re.fullmatch(r"[A-Z]\d?", w)}

    def _called_from_outside(self, it, node: Node, head: str) -> bool:
        short, lang = node.short, self.lang.name
        if short in HOOKS or re.fullmatch(r"__\w+__|__construct|__destruct|_|\w+Previews|pytest_\w+", short):
            return True
        if _CALLED_RE.search(head):
            return True
        found = [next(g for g in m.groups() if g).replace("::", ".").split(".")[-1] for m in _ATTR_RE.finditer(head)
                 if m.group(3) is None or lang in ("csharp", "cpp", "c")]
        if any(a not in _QUIET_ATTRS for a in found):
            node.attributes = True
            return True
        parent = node.parent
        if it.kind == "callable" and (short == node.attach or (parent and short == parent.short)):
            return True                                         # a constructor
        if lang == "go" and node.attach and short[:1].isupper():
            return True                                         # may be there to satisfy an interface
        if lang == "elixir" and it.keyword != "defp":
            return True                                         # callbacks and the public API look alike
        return False


# --------------------------------------------------------------------------
# The search
# --------------------------------------------------------------------------


class _Search:
    def __init__(self, nodes: list[Node], roots: list[Node], tests: list[Node]):
        self.nodes, self.roots, self.tests = nodes, roots, tests
        self.by_name: dict[str, list[Node]] = defaultdict(list)
        self.types: dict[str, list[Node]] = defaultdict(list)
        self.attached: dict[str, list[Node]] = defaultdict(list)
        for n in nodes:
            if n.short:
                self.by_name[n.short].append(n)
                if n.is_type:
                    self.types[n.short].append(n)
            if n.parent:
                n.parent.children.append(n)
        for n in nodes:
            if n.attach in self.types:
                self.attached[n.attach].append(n)
        self.outside_memo: dict[int, bool] = {}
        for n in nodes:
            self._library_calls(n)

    def _outside(self, t: Node, depth: int = 0) -> bool:
        """Does ``t`` extend something the project does not declare?"""
        if id(t) not in self.outside_memo:
            self.outside_memo[id(t)] = False                    # for circles
            self.outside_memo[id(t)] = any(
                b not in self.types or (depth < 20 and any(self._outside(u, depth + 1) for u in self.types[b] if u is not t))
                for b in t.bases)
        return self.outside_memo[id(t)]

    def _library_calls(self, n: Node) -> None:
        """Methods that a library may call because their class extends one of its classes."""
        if n.parent and not n.parent.short and n.parent.called:
            n.called = True                                     # the methods of a trait
        if n.kind != "method" or n.called or n.private:
            return
        above = ([n.parent] if n.parent else []) + self.types.get(n.attach or (n.parent.attach if n.parent else ""), [])
        n.called = any(self._outside(t) for t in above)

    def _ready(self, n: Node) -> bool:
        """Is what ``n`` belongs to in use, and does something use ``n``?"""
        if n.parent and not n.parent.state:
            return False
        if n.attach in self.types and not any(t.state for t in self.types[n.attach]):
            return False
        return n.mentioned or n.called or not n.short

    def spread(self, start: list[Node], state: str) -> None:
        todo = []

        def wake(n: Node) -> None:
            if not n.state and self._ready(n):
                n.state = state
                todo.append(n)

        for n in start:
            n.state = state
            todo.append(n)
        for n in self.nodes:
            wake(n)
        while todo:
            n = todo.pop()
            for name in n.names:
                for target in self.by_name.get(name, ()):
                    if not target.mentioned:
                        target.mentioned = True
                        if target.parent and target.parent.by_member and not target.parent.mentioned:
                            target.parent.mentioned = True
                            wake(target.parent)
                        wake(target)
            for child in n.children:
                wake(child)
            for other in self.attached.get(n.short, ()) if n.is_type else ():
                wake(other)

    def run(self) -> None:
        self.spread(self.roots, "live")
        self.spread(self.tests, "tests")

    def explain(self, wanted) -> list[Found]:
        test_files = {id(r) for r in self.tests}
        users: dict[str, list[Node]] = defaultdict(list)        # name -> regions that mention it and are not live
        open_names = {n.short for n in self.nodes if n.short and n.state != "live"}
        for r in [*self.tests, *self.nodes]:
            if r.state != "live":
                for name in r.names & open_names:
                    users[name].append(r)
        out = []
        for n in self.nodes:
            if not n.short or n.state == "live" or not n.checkable or not wanted(n):
                continue
            above = ([n.parent] if n.parent else []) + (self.types.get(n.attach) or [])
            if above and not any(t.state == "live" for t in above):
                continue                                        # its whole class is listed
            by = [r for r in users[n.short] if not self._inside(r, n)]
            direct = any(id(r) in test_files for r in by)
            names = list(dict.fromkeys(self._label(r) for r in by if self._label(r)))
            why = "tests" if n.state == "tests" else "unused" if names else "nothing"
            out.append(Found(n, why, [] if direct else names, sorted(b for b in n.bases if b not in self.types)))
        return out

    def _inside(self, r: Node | None, n: Node) -> bool:
        while r is not None:
            if r is n or (n.is_type and r.attach == n.short):
                return True
            r = r.parent
        return False

    def _label(self, r: Node | None) -> str:
        while r is not None and not r.short:
            if r.attach:
                return r.attach
            r = r.parent
        return r.name if r is not None else ""


# --------------------------------------------------------------------------
# The project
# --------------------------------------------------------------------------


def project(paths: list[str], out: str | None) -> Config:
    """What to look at: the tracked files of a fragment tree, or any folder without one."""
    targets = [Path(p).resolve() for p in paths]
    for t in targets:
        if not t.exists():
            raise FragError(f"no such file or folder: {t}")
    start = targets[0] if targets else Path.cwd().resolve()
    found = Path(out).resolve() if out else find_out_dir(start)
    cfg = load_config(found) if found else None
    if out and cfg is None:
        raise FragError(f"{found} is not a fragments folder")
    if cfg is None:
        cwd = Path.cwd().resolve()
        root = git_toplevel(start) or (cwd if cwd in [start, *start.parents] else start if start.is_dir() else start.parent)
        cfg = Config(root / DEFAULT_OUT, root, [], dict(OPTION_DEFAULTS))
        targets = targets or [start]
    if targets:
        try:
            rels = [t.relative_to(cfg.root).as_posix() for t in targets]
        except ValueError as exc:
            raise FragError(f"all paths have to be inside the project {cfg.root}") from exc
        cfg.paths = ["" if r == "." else r for r in rels]
    return cfg


def _other_files(cfg: Config, code: set[str]) -> list[str]:
    """Templates, configs, scripts ...: not judged, but they may name a function."""
    listed = _git_files(cfg.root)
    try:
        own = cfg.out.relative_to(cfg.root).as_posix() + "/"
    except ValueError:
        own = "\0"
    out = []
    for rel in sorted(set(listed if listed is not None else _walk_files(cfg.root))):
        base = posixpath.basename(rel)
        if rel in code or rel.startswith(own) or _DOC_RE.search(rel) or any(p in EXCLUDE_DIRS for p in rel.split("/")[:-1]):
            continue
        if any(fnmatch.fnmatch(base, g) for g in GENERATED):
            continue
        out.append(rel)
    return out


def _plain_words(path: Path) -> set[str]:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_OTHER_BYTES:
            return set()
        raw = path.read_bytes()
    except OSError:
        return set()
    return set() if b"\0" in raw[:4096] else set(_WORD_RE.findall(raw.decode("utf-8", "replace")))


def _load(cfg: Config, rel: str, lang: Lang) -> tuple[_File, object] | None:
    res = _read(cfg.root / rel)
    if res is None or _looks_minified(res[0]):
        return None
    try:
        marks = scan(res[0], parse(lang.name, res[0]), lang)
        return _File(rel, marks.clean, parse(lang.name, marks.clean), lang), marks
    except Exception:  # grammar download failed, parser crash: search it as plain text
        return None


def _by_prefix(known: set[str]) -> dict[str, set[str]]:
    """``"visit_" + kind`` or ``startswith("cmd_")`` may stand for every name that begins like this."""
    out: dict[str, set[str]] = defaultdict(set)
    for name in known:
        for m in re.finditer("_", name[:-1]):
            if m.end() >= 3:
                out[name[:m.end()]].add(name)
    return out


def _give_names(file: _File, rest: Node, known: set[str], prefixes: dict[str, set[str]]) -> None:
    """Note for every region which declared names it mentions."""
    spans = sorted(file.nodes, key=lambda n: (n.start, -n.end))
    skip, i, stack, k = sorted(file.skip), 0, [], 0
    for m in (_LEAN_WORD_RE if file.lang.name == "lean" else _WORD_RE).finditer(file.text):
        word, at = m.group(), m.start()
        if word not in known and word not in prefixes:
            continue
        while i < len(skip) and skip[i][1] <= at:
            i += 1
        if i < len(skip) and skip[i][0] <= at:
            continue
        while k < len(spans) and spans[k].start <= at:
            stack.append(spans[k])
            k += 1
        while stack and stack[-1].end <= at:
            stack.pop()
        inner = next((n for n in reversed(stack) if n.end > at), rest)
        if word in known:
            inner.names.add(word)
        inner.names |= prefixes.get(word, set())


def _is_generated(rel: str, text: str) -> bool:
    return ".gen." in posixpath.basename(rel) or bool(_GENERATED_RE.search("\n".join(text.split("\n", 8)[:8])))


def _place(file: _File, marks) -> None:
    """Line numbers and hashes as they are in the file on disk."""
    rows = sorted(marks.before)
    for n in file.nodes:
        n.line = marks.rows[n.row] + 1 if n.row < len(marks.rows) else n.row + 1
        i = bisect.bisect_right(rows, n.row) - 1
        n.id = marks.before[rows[i]][-1] if i >= 0 else ""


def find_unused(cfg: Config) -> Result:
    options = {**cfg.options, "exclude": [], "langs": None, "all_langs": False}
    everything, _ = discover(Config(cfg.out, cfg.root, [""], options))
    chosen = dict(discover(cfg)[0])
    files, plain = [], []
    tests: list[Node] = []
    rests: list[Node] = []
    for rel, lang in everything:
        loaded = _load(cfg, rel, lang)
        if loaded is None:
            plain.append(rel)
            continue
        file, marks = loaded
        _place(file, marks)
        if _is_generated(rel, marks.clean):
            chosen.pop(rel, None)
        rest = Node(rel, 0, 0, kind="file")
        if _TEST_RE.search(rel):
            file.nodes, file.skip = [], []                      # a test file is one big user
            tests.append(rest)
        else:
            rests.append(rest)
        files.append((file, rest))
    nodes = [n for file, _ in files for n in file.nodes]
    known = {n.short for n in nodes if n.short}
    prefixes = _by_prefix(known)
    for file, rest in files:
        _give_names(file, rest, known, prefixes)
    for rel in plain + _other_files(cfg, {rel for rel, _ in everything}):
        rest = Node(rel, 0, 0, kind="file", names=_plain_words(cfg.root / rel) & known)
        (tests if _TEST_RE.search(rel) else rests).append(rest)
    tests += [n for n in nodes if n.kind == "tests"]            # Rust: mod tests { ... }
    nodes = [n for n in nodes if n.kind != "tests"]

    search = _Search(nodes, rests, tests)
    search.run()
    found = search.explain(lambda n: n.rel in chosen)
    judged = [n for n in nodes if n.short and not n.called and n.rel in chosen]
    found.sort(key=lambda f: (f.node.rel, f.node.line))
    other = sorted({lang.name for rel, lang in chosen.items() if lang.name not in JUDGED})
    return Result(len(judged), len({n.rel for n in judged}), found, other)

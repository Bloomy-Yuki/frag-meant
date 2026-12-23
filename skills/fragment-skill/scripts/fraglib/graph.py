"""``frag-graph.html``: the whole fragment tree as a 3D graph that runs in the browser.

One dot per fragment page, one line per **Depends on** link. The pages themselves are the
only input, so the graph always says what the pages say.

A small graph is a single HTML file. A big one keeps its data in ``frag-graph/`` next to
the page, so the browser can show the dots before the rest has arrived, and only fetches
the summaries somebody looks at. The data files are scripts rather than plain data,
because browsers do not let a page opened from disk read other files.

Every part is stored with a hash of what it was made from and is copied as it is when that
has not changed. That makes re-runs fast, keeps the dots in place while only the notes
change, and leaves clean diffs even though zlib versions compress differently.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import posixpath
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .textutil import TODO
from .yamlish import FrontMatter, split_document

PAGE = "frag-graph.html"
DATA_DIR = "frag-graph"
DATA_FORMAT = 1
LAYOUT_VERSION = 1              # raise this when ``layout`` changes, so old pages get new positions
INLINE_LIMIT = 4_000_000        # characters of data; more than this goes into DATA_DIR
DETAILS_PER_PART = 2048         # pages per file of summaries and categories
MAX_COLORS = 12
NOT_SET = "not set"
MAX_VALUES = 254                # per field with free values; the rarest ones become "other"
# What pages can be filtered and colored by: key, name, and the values in their natural
# order (None: whatever the pages use, most common first). ``category`` can have several.
LISTED = ["yes", "none", NOT_SET]
FACETS = [
    ("review", "Review", ["reviewed", "not reviewed"]),
    ("notes", "Notes", ["up to date", "stale", "not written"]),
    ("risk", "Risk", ["high", "medium", "low", NOT_SET]),
    ("health", "Code health", [*(str(n) for n in range(1, 11)), NOT_SET]),
    ("category", "Category", None),
    ("kind", "Kind", None),
    ("language", "Language", None),
    ("tested_by", "Tests", LISTED),
    ("security_notes", "Security notes", LISTED),
    ("exceptions", "Exceptions", LISTED),
    ("side_effects", "Side effects", LISTED),
    ("suggestions", "Suggestions", LISTED),
    ("reviewer", "Reviewer", None),
]
VIEWER = Path(__file__).resolve().parent / "viewer"

_LINKS_RE = re.compile(r"^<!-- frag:links -->\n(.*?)^<!-- /frag:links -->", re.S | re.M)
_DEPENDS_RE = re.compile(r"^\*\*Depends on:\*\*\n((?:- .*\n?)+)", re.M)
_TARGET_RE = re.compile(r"\]\(([^()\s#]+)(?:#[^()\s]*)?\)(?: · `[^`]*`)?$", re.M)
_TITLE_RE = re.compile(r"^# (.+)$", re.M)
_META_RE = re.compile(r'<script type="application/json" id="meta">(.*?)</script>', re.S)
_INLINE_RE = re.compile(r'<script type="text/plain" id="part-([\w-]+)">([^<]*)</script>')
_FILE_RE = re.compile(r'^FRAG\("[\w-]+","([^"]*)"\);?\s*$')


class GraphError(RuntimeError):
    pass


def available() -> bool:
    """Can positions be computed here?"""
    try:
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------
# Reading the pages
# --------------------------------------------------------------------------


@dataclass
class Page:
    path: str               # relative to the fragments folder
    label: str
    detail: list            # what the sidebar shows, see ``read_page``
    targets: list[str]      # pages it depends on
    facets: dict = field(default_factory=dict)      # FACETS key -> value; a list for ``category``


def _text(value) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def read_page(path: str, text: str) -> Page | None:
    """The graph's view of one page, or None for READMEs and foreign files."""
    fm_text, body = split_document(text)
    if fm_text is None or "<!-- frag:links -->" not in body:
        return None
    fm = FrontMatter.parse(fm_text)
    title = _TITLE_RE.search(body)
    label = _text(title.group(1)) if title else posixpath.basename(path)
    kind = _text(fm.get("kind"))
    label = label.removesuffix(f" · {kind}").replace("`", "")
    here = posixpath.dirname(path)
    pages, files = [], []
    region = _LINKS_RE.search(body)
    depends = _DEPENDS_RE.search(region.group(1)) if region else None
    for url in _TARGET_RE.findall(depends.group(1)) if depends else ():
        target = posixpath.normpath(posixpath.join(here, unquote(url)))
        # An import of a whole file links to that file's README, which is not a dot.
        (files if posixpath.basename(target) == "README.md" else pages).append(target)
    categories = fm.get("category")
    health = fm.get("code_health")
    detail = [
        kind, _text(fm.get("lines")) or str(fm.get("lines") or ""), _text(fm.get("summary")),
        [_text(c) for c in categories if _text(c)] if isinstance(categories, list) else [],
        health if isinstance(health, int) and not isinstance(health, bool) else None,
        _text(fm.get("risk")), int(fm.get("reviewed_by_human") is True), int(fm.get("stale") is True),
        [posixpath.dirname(f) for f in files],
    ]
    return Page(path, label, detail, pages, _facets(fm, detail))


def _facets(fm: FrontMatter, detail: list) -> dict:
    kind, _, summary, categories, health, risk, reviewed, stale, _ = detail
    written = summary and TODO not in summary
    values = {
        "review": "reviewed" if reviewed else "not reviewed",
        "notes": "stale" if stale else "up to date" if written else "not written",
        "risk": risk if risk in ("high", "medium", "low") else NOT_SET,
        "health": str(health) if health is not None and 1 <= health <= 10 else NOT_SET,
        "category": categories or [NOT_SET],
        "kind": kind or NOT_SET,
        "language": _text(fm.get("language")) or NOT_SET,
        "reviewer": _text(fm.get("reviewer")) or NOT_SET,
    }
    for key in ("tested_by", "security_notes", "exceptions", "side_effects", "suggestions"):
        value = fm.get(key)
        values[key] = NOT_SET if value is None or value == "" else "yes" if value else "none"
    return values


def read_tree(out: Path):
    """(path, text) of every markdown file below ``out``."""
    for path in out.rglob("*.md"):
        if path.name != "README.md":
            try:
                yield path.relative_to(out).as_posix(), path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue


@dataclass
class Tree:
    """All pages, sorted so that every folder is one run of consecutive pages."""

    pages: list[Page]
    links: list[list[int]] = field(default_factory=list)    # page -> sorted pages it depends on

    @classmethod
    def load(cls, texts) -> "Tree":
        pages = [p for p in (read_page(path, text) for path, text in texts) if p is not None]

        def order(p: Page):
            folder, _, _ = p.path.rpartition("/")
            parent, _, file = folder.rpartition("/")
            return parent.split("/") if parent else [], file, p.path

        pages.sort(key=order)
        at = {p.path: i for i, p in enumerate(pages)}
        links = [sorted({at[t] for t in p.targets if t in at} - {i}) for i, p in enumerate(pages)]
        return cls(pages, links)

    def files(self) -> list[tuple[str, int]]:
        """(source file, number of pages) in page order."""
        out: list[tuple[str, int]] = []
        for p in self.pages:
            name = posixpath.dirname(p.path)
            if out and out[-1][0] == name:
                out[-1] = (name, out[-1][1] + 1)
            else:
                out.append((name, 1))
        return out


# --------------------------------------------------------------------------
# Encoding
# --------------------------------------------------------------------------


def _varint(out: bytearray, value: int) -> None:
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)


def encode_links(links: list[list[int]]) -> bytes:
    """Per page: how many links, the first target relative to the page, then the gaps."""
    out = bytearray()
    for i, targets in enumerate(links):
        _varint(out, len(targets))
        last = None
        for t in targets:
            step = (t - i) * 2 if t >= i else (i - t) * 2 - 1
            _varint(out, step if last is None else t - last)
            last = t
    return bytes(out)


def encode_names(tree: Tree, files: list[tuple[str, int]]) -> bytes:
    return "\0".join([
        "\n".join(name for name, _ in files),
        "\n".join(str(count) for _, count in files),
        "\n".join(posixpath.basename(p.path) for p in tree.pages),
        "\n".join(p.label for p in tree.pages),
    ]).encode("utf-8", "replace")


def encode_facets(pages: list[Page]) -> tuple[list[dict], bytes]:
    """The fields that tell pages apart, and per field one byte per page. A page can have
    several categories: there it is a count per page, followed by all the values."""
    about, out = [], bytearray()
    for key, name, values in FACETS:
        many = key == "category"
        found = [p.facets.get(key) or NOT_SET for p in pages]
        lists = [list(dict.fromkeys(v if isinstance(v, list) else [v])) for v in found]
        counts = Counter(v for vs in lists for v in vs)
        if len(counts) < 2 and key != "review":     # the same everywhere: nothing to tell apart
            continue
        if values is None:
            ranked = sorted((v for v in counts if v != NOT_SET), key=lambda v: (-counts[v], v))
            values = ranked[:MAX_VALUES - 1]
            if len(ranked) > len(values):
                values.append("other")
            if NOT_SET in counts:
                values.append(NOT_SET)
        number = {v: k for k, v in enumerate(values)}
        coded = [sorted({number.get(v, number.get("other", 0)) for v in vs})[:255] for vs in lists]
        if many:
            out += bytes(len(vs) for vs in coded)
        out += bytes(v for vs in coded for v in vs)
        total = Counter(v for vs in coded for v in vs)
        about.append({"key": key, "name": name, "values": values, "counts": [total[k] for k in range(len(values))],
                      **({"many": sum(map(len, coded))} if many else {})})
    return about, bytes(out)


def color_groups(files: list[tuple[str, int]]) -> dict:
    """At most ``MAX_COLORS`` groups of folders that together cover all pages, made by
    splitting the biggest folder again and again. ``runs`` is [pages, group, pages, group ...]
    and ``rest`` lists the groups that only collect what is left over."""
    folders = [tuple(name.split("/")[:-1]) for name, _ in files]
    counts = [count for _, count in files]

    def size(members: list[int]) -> int:
        return sum(counts[i] for i in members)

    groups: dict[str, list[int]] = {"": list(range(len(files)))}
    open_folders: dict[str, tuple] = {"": ()}       # groups that can still be split
    rest: set[str] = set()
    while open_folders:
        name = max(open_folders, key=lambda g: size(groups[g]))
        prefix = open_folders.pop(name)
        parts: dict[tuple, list[int]] = {}
        for i in groups[name]:
            parts.setdefault(folders[i][:len(prefix) + 1], []).append(i)
        room = MAX_COLORS - len(groups) + 1
        if list(parts) == [prefix] or (room < 3 and len(parts) > room):
            continue
        left: list[int] = []
        if len(parts) > room:                       # leave some colors for the other big folders
            ranked = sorted(parts, key=lambda p: (-size(parts[p]), p))
            keep = ranked[:room - 1 if len(groups) == 1 else max(2, room // 2)]
            left = sorted(i for p in ranked[len(keep):] for i in parts[p])
            parts = {p: parts[p] for p in keep}
        del groups[name]
        folder = "/".join(prefix) + "/" if prefix else ""
        for part, members in parts.items():
            if part == prefix:                      # files right in the folder that is split
                groups[f"{folder or './'}*"] = members
            else:
                shown = "/".join(part) + "/"
                groups[shown] = members
                open_folders[shown] = part
        if left:
            label = f"{folder} (rest)" if folder else "other folders"
            groups[label] = left
            rest.add(label)
    if "" in groups:
        groups["./*"] = groups.pop("")
    names = sorted(groups, key=lambda g: groups[g][0])
    of_file = [0] * len(files)
    for number, name in enumerate(names):
        for i in groups[name]:
            of_file[i] = number
    runs: list[int] = []
    for number, count in zip(of_file, counts):
        if runs and runs[-1] == number:
            runs[-2] += count
        else:
            runs += [count, number]
    return {"names": names, "sizes": [size(groups[g]) for g in names],
            "rest": [k for k, g in enumerate(names) if g in rest], "runs": runs}


def _positions(tree: Tree, files: list[tuple[str, int]], progress) -> dict[str, bytes]:
    """The two arrangements: by links only, and by links and folders."""
    import numpy as np

    from .layout import layout, quantize

    n = len(tree.pages)
    degree = np.fromiter((len(t) for t in tree.links), dtype=np.int64, count=n)
    a = np.repeat(np.arange(n), degree)
    b = np.fromiter((t for targets in tree.links for t in targets), dtype=np.int64, count=int(degree.sum()))

    def packed(pos) -> bytes:
        return quantize(pos).astype("<u2").T.tobytes()

    result = {}
    if progress:
        progress("arranging by links")
    result["links"] = packed(layout(n, a, b))

    # Every file and folder becomes a node of its own that holds its content together.
    number: dict[tuple, int] = {}
    child: list[int] = []
    parent: list[int] = []
    of_file = []
    for name, _ in files:
        parts = tuple(name.split("/"))
        for depth in range(1, len(parts) + 1):
            if parts[:depth] not in number:
                number[parts[:depth]] = n + len(number)
                if depth > 1:
                    child.append(number[parts[:depth]])
                    parent.append(number[parts[:depth - 1]])
        of_file.append(number[parts])
    holder = np.repeat(np.array(of_file, dtype=np.int64), [count for _, count in files])
    total = n + len(number)
    weights = np.concatenate([np.full(len(a), 0.25), np.full(n, 2.0), np.full(len(child), 3.0)])
    if progress:
        progress("arranging by links and folders")
    pos = layout(total, np.concatenate([a, np.arange(n), np.array(child, dtype=np.int64)]),
                 np.concatenate([b, holder, np.array(parent, dtype=np.int64)]), weights)
    result["folders"] = packed(pos[:n])
    return result


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------


def _key(*chunks: bytes) -> str:
    h = hashlib.sha256()
    for c in chunks:
        h.update(len(c).to_bytes(8, "little"))
        h.update(c)
    return h.hexdigest()[:16]


def _pack(raw: bytes) -> str:
    return base64.b64encode(gzip.compress(raw, 9 if len(raw) < 20_000_000 else 6, mtime=0)).decode("ascii")


class _Old:
    """The data of the last run, to copy what is still right."""

    def __init__(self, out: Path):
        self.folder = out / DATA_DIR
        self.keys: dict[str, str] = {}
        self.inline: dict[str, str] = {}
        self.options: dict = {}
        try:
            html = (out / PAGE).read_text(encoding="utf-8")
            meta = json.loads(_META_RE.search(html).group(1))
            if meta["format"] == DATA_FORMAT:
                self.keys = dict(meta["parts"])
                self.inline = dict(_INLINE_RE.findall(html))
                self.options = {"link_base": meta.get("linkBase") or None}
        except (OSError, UnicodeDecodeError, ValueError, AttributeError, KeyError, TypeError):
            pass

    def get(self, name: str, key: str) -> str | None:
        if self.keys.get(name) != key:
            return None
        if name in self.inline:
            return self.inline[name]
        try:
            m = _FILE_RE.match((self.folder / f"{name}.js").read_text(encoding="ascii"))
        except (OSError, UnicodeDecodeError):
            return None
        return m.group(1) if m else None


def _json(data) -> str:
    # "<" could end the script element the JSON is in
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def _write(path: Path, text: str) -> bool:
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def _html(meta: dict, inline: dict[str, str]) -> str:
    def asset(name: str) -> str:
        return (VIEWER / name).read_text(encoding="utf-8")

    fill = {
        "TITLE": meta["project"].replace("&", "&amp;").replace("<", "&lt;"),
        "STYLE": asset("style.css"),
        "META": _json(meta),
        "PARTS": "\n".join(f'<script type="text/plain" id="part-{k}">{v}</script>' for k, v in inline.items()),
        "WORKER": asset("worker.js"),
        "VIEWER": asset("viewer.js").replace("// {{EXPLORE}}\n", asset("explore.js")),
    }
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda m: fill[m.group(1)], asset("page.html"))


def build(out: Path, texts, project: str, link_base: str | None = None, progress=None) -> dict:
    """Write the graph page for ``texts`` ((path, text) of the pages) into ``out``."""
    tree = Tree.load(texts)
    if not tree.pages:
        removed = remove(out)
        return {"nodes": 0, "links": 0, "written": [], "deleted": removed, "bytes": 0, "single_file": True}
    old = _Old(out)
    files = tree.files()
    if link_base is None:
        link_base = old.options.get("link_base")

    facets, facet_data = encode_facets(tree.pages)
    raw: dict[str, bytes] = {"edges": encode_links(tree.links), "names": encode_names(tree, files),
                             "facets": facet_data}
    for i in range(0, len(tree.pages), DETAILS_PER_PART):
        raw[f"d{i // DETAILS_PER_PART}"] = _json([p.detail for p in tree.pages[i:i + DETAILS_PER_PART]]).encode("utf-8")
    keys = {name: _key(data) for name, data in raw.items()}

    shape = _key(str(LAYOUT_VERSION).encode(), raw["edges"], "\n".join(f"{f}\t{c}" for f, c in files).encode("utf-8", "replace"))
    keys = {"links": shape, "folders": shape, **keys}
    parts = {name: old.get(name, key) for name, key in keys.items()}
    if parts["links"] is None or parts["folders"] is None:
        if not available():
            raise GraphError("the graph page needs numpy; run `frag.py doctor --install` (or `pip install numpy`)")
        raw.update(_positions(tree, files, progress))
    parts = {name: old_part if old_part is not None else _pack(raw[name]) for name, old_part in parts.items()}

    size = sum(map(len, parts.values()))
    single = size <= INLINE_LIMIT
    meta = {
        "format": DATA_FORMAT, "project": project, "nodes": len(tree.pages), "links": sum(map(len, tree.links)),
        "linkBase": link_base or "", "perPart": DETAILS_PER_PART, "dir": "" if single else DATA_DIR,
        "colors": color_groups(files), "facets": facets, "parts": keys,
    }
    written, wanted = [], set()
    if not single:
        for name, data in parts.items():
            wanted.add(f"{name}.js")
            if _write(out / DATA_DIR / f"{name}.js", f'FRAG("{name}","{data}")\n'):
                written.append(f"{DATA_DIR}/{name}.js")
    if _write(out / PAGE, _html(meta, parts if single else {})):
        written.append(PAGE)
    return {"nodes": meta["nodes"], "links": meta["links"], "written": written,
            "deleted": _clean_data(out, wanted), "bytes": size, "single_file": single}


def _clean_data(out: Path, wanted: set[str]) -> list[str]:
    """Delete data files that are no longer used. Only files we wrote are touched."""
    folder, gone = out / DATA_DIR, []
    if not folder.is_dir():
        return gone
    for path in sorted(folder.glob("*.js")):
        if path.name in wanted or not re.fullmatch(r"(links|folders|edges|names|facets|d\d+)\.js", path.name):
            continue
        with open(path, "rb") as fh:
            if not fh.read(6) == b'FRAG("':
                continue
        path.unlink()
        gone.append(f"{DATA_DIR}/{path.name}")
    if not any(folder.iterdir()):
        folder.rmdir()
    return gone


def remove(out: Path) -> list[str]:
    """Take the graph page out again."""
    gone = _clean_data(out, set())
    page = out / PAGE
    if page.is_file():
        page.unlink()
        gone.append(PAGE)
    return gone

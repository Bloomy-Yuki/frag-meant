"""``frag.py fragment``: build the fragment tree, or bring it up to date.

Running it again is always safe. Anything people wrote (frontmatter values,
descriptions, notes) is carried over by hash. Code blocks, links and indexes
are regenerated. Snippets whose code changed are flagged ``stale``, and their
``reviewed_by_human`` goes back to ``false``.
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from . import FORMAT_VERSION, __version__
from .chunker import ChunkOptions, Chunker, Unit
from .deps import FileFacts, build_graph, collect_imports, collect_refs
from .indexes import DirEntry, FileRecord, FragRecord, dir_readme, file_readme, root_readme
from .languages import LANGS, Lang, detect, header_language
from .lean import LeanChunker
from .markers import Annotation, MarkerScan, annotate, first_code_row, new_id, scan
from .mdfile import (
    DESCRIPTION_TODO, DIR_TODO, FILE_TODO, INTRO_TODO, NOTES_TODO, ROOT_TODO,
    BlockView, ParsedBlock, ParsedDoc, ensure_keys, has_todo, parse_doc, render_fragment,
    skeleton_frontmatter,
)
from .parsing import parse
from .textutil import normalize_code, sha, split_lines, trim_range
from .yamlish import FrontMatter

CONFIG_NAME = "frag.json"
DEFAULT_OUT = "fragments"
EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "jspm_packages", ".venv", "venv",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".nox", ".eggs",
    "dist", "build", "target", ".next", ".nuxt", ".svelte-kit", ".turbo", ".parcel-cache",
    ".cache", "coverage", "htmlcov", ".coverage", "vendor", "third_party", "Pods",
    "DerivedData", ".gradle", ".idea", ".vscode", ".terraform", ".dart_tool", "_build",
    ".lake", ".stack-work", "elm-stuff", "zig-cache", "zig-out", ".expo", ".angular", "site-packages",
}
GENERATED = [
    "*.min.js", "*.min.css", "*-min.js", "*.bundle.js", "*.chunk.js", "*_pb2.py", "*_pb2_grpc.py",
    "*.pb.go", "*.pb.cc", "*.pb.h", "*.generated.*", "*.g.dart", "*.freezed.dart", "*.designer.cs",
    "*.lock", "package-lock.json", "*.snap", "*.d.ts.map", "*.map",
]
OPTION_DEFAULTS = {
    "max_block_lines": 80, "max_md_lines": 300, "small_lines": 6, "annotate": True,
    "langs": None, "all_langs": False, "exclude": [],
}


class FragError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


def git_toplevel(path: Path) -> Path | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(path if path.is_dir() else path.parent), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out.stdout.strip()).resolve() if out.returncode == 0 and out.stdout.strip() else None


def find_out_dir(start: Path) -> Path | None:
    """Nearest ``fragments/frag.json`` (or ``frag.json``) at or above ``start``."""
    cur = start.resolve()
    for d in [cur, *cur.parents]:
        if (d / CONFIG_NAME).is_file() and d.name == DEFAULT_OUT:
            return d
        if (d / DEFAULT_OUT / CONFIG_NAME).is_file():
            return d / DEFAULT_OUT
    return None


@dataclass
class Config:
    out: Path
    root: Path
    paths: list[str]
    options: dict

    @property
    def chunk_options(self) -> ChunkOptions:
        o = self.options
        return ChunkOptions(max_block_lines=int(o["max_block_lines"]), max_md_lines=int(o["max_md_lines"]),
                            small_lines=int(o["small_lines"]))

    def save(self) -> None:
        data = {
            "format": FORMAT_VERSION,
            "generator": f"frag-meant fragment-skill {__version__}",
            "root": os.path.relpath(self.root, self.out).replace(os.sep, "/"),
            "paths": sorted(set(self.paths)),
            "options": self.options,
        }
        self.out.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2) + "\n"
        path = self.out / CONFIG_NAME
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")


def load_config(out: Path | None) -> Config | None:
    out = out or find_out_dir(Path.cwd())
    if out is None or not (out / CONFIG_NAME).is_file():
        return None
    data = json.loads((out / CONFIG_NAME).read_text(encoding="utf-8"))
    root = (out / data.get("root", "..")).resolve()
    options = {**OPTION_DEFAULTS, **data.get("options", {})}
    return Config(out.resolve(), root, list(data.get("paths", [])), options)


def make_config(targets: list[str], out: str | None, root: str | None, overrides: dict) -> Config:
    """Merge command-line arguments with an existing ``frag.json``."""
    out_path = Path(out).resolve() if out else None
    cfg = load_config(out_path)
    target_paths = [Path(t).resolve() for t in targets]
    for t in target_paths:
        if not t.exists():
            raise FragError(f"no such file or folder: {t}")
    if cfg is None:
        if root:
            root_path = Path(root).resolve()
        else:
            first = target_paths[0] if target_paths else Path.cwd()
            cwd = Path.cwd().resolve()
            root_path = git_toplevel(first)
            if root_path is None:
                inside_cwd = first == cwd or cwd in first.parents
                root_path = cwd if inside_cwd else (first if first.is_dir() else first.parent)
        out_path = out_path or (root_path / DEFAULT_OUT)
        if out_path.is_dir() and any(out_path.iterdir()) and not (out_path / CONFIG_NAME).exists():
            raise FragError(
                f"{out_path} already exists and was not made by frag.py (no {CONFIG_NAME}); "
                "choose another output folder with -o")
        cfg = Config(out_path, root_path, [], dict(OPTION_DEFAULTS))
    for key, value in overrides.items():
        if value is not None:
            cfg.options[key] = value
    for t in target_paths:
        try:
            rel = t.relative_to(cfg.root).as_posix()
        except ValueError as exc:
            raise FragError(f"{t} is outside the project root {cfg.root}") from exc
        rel = "" if rel == "." else rel
        if rel == "":
            cfg.paths = [""]
            continue
        if any(p == "" or rel == p or rel.startswith(p + "/") for p in cfg.paths):
            continue  # already covered by a tracked folder
        cfg.paths = [p for p in cfg.paths if not p.startswith(rel + "/")]
        cfg.paths.append(rel)
    if not cfg.paths:
        raise FragError("nothing to fragment: pass a file or folder (e.g. `frag.py fragment src`)")
    return cfg


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


def _git_files(root: Path) -> list[str] | None:
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"],
            capture_output=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return [p for p in res.stdout.decode("utf-8", "replace").split("\0") if p]


def _walk_files(root: Path) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            out.append(Path(dirpath, name).relative_to(root).as_posix())
    return out


@dataclass
class Skipped:
    rel: str
    reason: str


def discover(cfg: Config) -> tuple[list[tuple[str, Lang]], list[Skipped]]:
    root = cfg.root
    listed = _git_files(root)
    rels = listed if listed is not None else _walk_files(root)
    try:
        out_rel = cfg.out.relative_to(root).as_posix()
    except ValueError:
        out_rel = None
    wanted = cfg.paths
    langs_opt = cfg.options.get("langs")
    allow = set(langs_opt) if langs_opt else None
    all_langs = bool(cfg.options.get("all_langs"))
    excludes = list(cfg.options.get("exclude") or [])
    files, skipped = [], []
    candidates = []
    for rel in sorted(set(rels)):
        if not any(w == "" or rel == w or rel.startswith(w + "/") for w in wanted):
            continue
        if out_rel and (rel == out_rel or rel.startswith(out_rel + "/")):
            continue
        parts = rel.split("/")
        if any(p in EXCLUDE_DIRS for p in parts[:-1]):
            continue
        base = parts[-1]
        if any(fnmatch.fnmatch(base, g) for g in GENERATED):
            continue
        if any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(base, g) for g in excludes):
            continue
        candidates.append(rel)
    header = header_language(candidates)
    for rel in candidates:
        path = root / rel
        if not path.is_file() or path.is_symlink():
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size == 0:
            continue
        with open(path, "rb") as fh:
            head = fh.read(4096)
        if b"\0" in head:
            continue
        lang = detect(rel, head.decode("utf-8", "replace"), header)
        if lang is None:
            continue
        if allow is not None and lang.name not in allow:
            continue
        if allow is None and not lang.default and not all_langs:
            continue
        if size > lang.max_bytes:
            skipped.append(Skipped(rel, f"larger than {lang.max_bytes // 1_000_000} MB"))
            continue
        files.append((rel, lang))
    return files, skipped


# --------------------------------------------------------------------------
# Existing fragments (the "store")
# --------------------------------------------------------------------------


@dataclass
class Store:
    docs: dict[str, ParsedDoc] = field(default_factory=dict)     # out-relative path -> doc
    by_primary: dict[str, str] = field(default_factory=dict)     # id -> doc path
    by_block: dict[str, str] = field(default_factory=dict)       # block id -> doc path
    blocks: dict[str, tuple[ParsedBlock, bool]] = field(default_factory=dict)
    readmes: dict[tuple[str, str], str] = field(default_factory=dict)
    readme_paths: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, out: Path) -> "Store":
        st = cls()
        if not out.is_dir():
            return st
        for path in sorted(out.rglob("*.md")):
            rel = path.relative_to(out).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if "<!-- frag:" not in text:
                continue
            doc = parse_doc(text)
            if doc.readme is not None:
                st.readme_paths.add(rel)
                if doc.description is not None:
                    st.readmes[doc.readme] = doc.description
                continue
            st.docs[rel] = doc
            stale = bool(doc.fm.get("stale")) if doc.fm else False
            primary = doc.fm.get("id") if doc.fm else None
            if isinstance(primary, str):
                st.by_primary.setdefault(primary, rel)
            for bid, block in doc.blocks.items():
                st.by_block.setdefault(bid, rel)
                st.blocks.setdefault(bid, (block, stale))
        return st

    def doc_for(self, ids: list[str]) -> tuple[str, ParsedDoc] | None:
        if ids and ids[0] in self.by_primary:
            rel = self.by_primary[ids[0]]
            return rel, self.docs[rel]
        counts: dict[str, int] = {}
        for bid in ids:
            if bid in self.by_block:
                counts[self.by_block[bid]] = counts.get(self.by_block[bid], 0) + 1
        if not counts:
            return None
        rel = max(counts, key=lambda r: counts[r])
        return rel, self.docs[rel]


# --------------------------------------------------------------------------
# Per-file work
# --------------------------------------------------------------------------


@dataclass
class Work:
    rel: str
    lang: Lang
    original: str
    bom: bool = False
    scan: MarkerScan | None = None
    tree: object = None
    chunker: Chunker | None = None
    units: list[Unit] = field(default_factory=list)
    ann: Annotation | None = None
    error: str = ""
    md_names: list[str] = field(default_factory=list)
    present: set[str] = field(default_factory=set)   # block ids whose marker is in the source

    @property
    def n_lines(self) -> int:
        return len(split_lines(self.ann.text)) if self.ann else 0


def _read(path: Path) -> tuple[str, bool] | None:
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    bom = text.startswith("\ufeff")
    return (text[1:] if bom else text), bom


def _looks_minified(text: str) -> bool:
    lines = text.split("\n")
    if len(lines) > 3:
        return False
    return len(text) > 5000


def _assign_ids(work: Work, used: set[str], claimed: set[str]) -> None:
    lines = work.scan.clean_lines
    comments = work.chunker.comment_rows
    for unit in work.units:
        for b in unit.blocks:
            fc = first_code_row(lines, b.start, b.end, comments)
            lead, inner = [], []
            for row in range(b.start, b.end + 1):
                ids = work.scan.before.get(row, [])
                (lead if row <= fc else inner).extend(ids)
            chosen = next((i for i in lead + inner if i not in claimed), None)
            if chosen is None:
                code = normalize_code(lines[b.start:b.end + 1])
                chosen = new_id(f"{work.rel}\0{b.key}\0{code}", used, claimed)
            claimed.add(chosen)
            b.id = chosen


def _fill_blocks(work: Work) -> None:
    lines = work.scan.clean_lines
    mapping = work.ann.clean_to_final
    for unit in work.units:
        for b in unit.blocks:
            a, z = trim_range(lines, b.start, b.end)
            b.code = "".join(lines[a:z + 1]).rstrip("\r\n").replace("\r\n", "\n")
            b.sha = sha(normalize_code(lines[b.start:b.end + 1]))
            b.first_line = mapping[a] + 1 if a < len(mapping) else a + 1
            b.last_line = mapping[z] + 1 if z < len(mapping) else z + 1


# --------------------------------------------------------------------------
# Rendering helpers
# --------------------------------------------------------------------------


def _md_names(units: list[Unit]) -> list[str]:
    groups: list[list[int]] = []
    for idx, u in enumerate(units):
        if u.part and u.part[0] > 1 and groups:
            groups[-1].append(idx)
        else:
            groups.append([idx])
    width = max(2, len(str(len(groups))))
    names = [""] * len(units)
    for gi, group in enumerate(groups, 1):
        for pos, idx in enumerate(group):
            letter = "" if len(group) == 1 else (chr(ord("a") + pos) if pos < 26 else f"z{pos}")
            names[idx] = f"{gi:0{width}d}{letter}-{units[idx].slug}.md"
    return names


def _link(from_md: str, to: str) -> str:
    return quote(posixpath.relpath(to, posixpath.dirname(from_md) or "."))


def _sym(symbol: str, kind: str) -> str:
    if not symbol:
        return "code"
    return f"{symbol}()" if kind in ("function", "method", "part") else symbol


@dataclass
class Placed:
    md: str          # out-relative path of the .md that holds the block
    unit_title: str
    symbol: str
    rel: str


def run(cfg: Config, dry_run: bool = False, log=print) -> dict:
    opts = cfg.chunk_options
    files, skipped = discover(cfg)
    store = Store.load(cfg.out)
    works: list[Work] = []
    used: set[str] = set()

    # 1. read, find existing markers
    for rel, lang in files:
        res = _read(cfg.root / rel)
        if res is None:
            skipped.append(Skipped(rel, "not UTF-8 text"))
            continue
        text, bom = res
        if _looks_minified(text):
            skipped.append(Skipped(rel, "looks minified"))
            continue
        w = Work(rel, lang, text, bom)
        try:
            w.scan = scan(text, parse(lang.name, text))
        except Exception as exc:  # pragma: no cover - grammar download / parser crash
            skipped.append(Skipped(rel, f"could not parse ({type(exc).__name__}: {exc})"))
            continue
        for ids in w.scan.before.values():
            used.update(ids)
        works.append(w)

    # 2. chunk, assign ids, annotate
    claimed: set[str] = set()
    annotate_on = bool(cfg.options.get("annotate", True))
    for w in works:
        w.tree = parse(w.lang.name, w.scan.clean)
        w.chunker = (LeanChunker if w.lang.name == "lean" else Chunker)(w.scan.clean, w.tree, w.lang, opts)
        w.units = w.chunker.chunk()
        _assign_ids(w, used, claimed)
        w.ann = annotate(w.scan, w.original, w.units, w.lang, annotate_on)
        all_ids = {b.id for u in w.units for b in u.blocks}
        if w.ann.status in ("annotated", "unchanged"):
            w.present = all_ids
        elif w.ann.status == "partial":
            w.present = {u.blocks[0].id for u in w.units}
        else:
            w.present = all_ids & {i for ids in w.scan.before.values() for i in ids}
        _fill_blocks(w)
        w.md_names = _md_names(w.units)
    works = [w for w in works if w.units]

    # 3. dependency graph
    facts = []
    for w in works:
        if w.lang.name == "lean":
            facts.append(FileFacts(w.rel, w.lang, w.units, [], [], lean=w.chunker))
            continue
        src = w.scan.clean.encode("utf-8")
        facts.append(FileFacts(w.rel, w.lang, w.units, collect_refs(w.tree, src),
                               collect_imports(w.tree, src, w.lang)))
    graph = build_graph(facts)

    placed: dict[str, Placed] = {}
    for w in works:
        for unit, name in zip(w.units, w.md_names):
            md = f"{w.rel}/{name}"
            for b in unit.blocks:
                placed[b.id] = Placed(md, unit.title, _sym(b.symbol, b.kind), w.rel)
    used_by: dict[str, set[str]] = {}
    for src_id, targets in graph.uses.items():
        for tid, _sym_name in targets:
            used_by.setdefault(tid, set()).add(src_id)

    # 4. render fragments
    to_root = os.path.relpath(cfg.root, cfg.out).replace(os.sep, "/")
    outputs: dict[str, str] = {}
    records: dict[str, FileRecord] = {}
    stats = {"new": 0, "stale": 0, "reset_reviews": 0}
    for w in works:
        rec = FileRecord(w.rel, w.lang.name, w.n_lines, annotation=w.ann.status)
        records[w.rel] = rec
        for ui, (unit, name) in enumerate(zip(w.units, w.md_names)):
            md = f"{w.rel}/{name}"
            text, frag_rec, flags = _render_unit(
                cfg, w, unit, md, ui, store, graph, placed, used_by, to_root)
            outputs[md] = text
            rec.fragments.append(frag_rec)
            for k in stats:
                stats[k] += flags.get(k, 0)

    # 5. READMEs
    _render_readmes(cfg, works, records, store, graph, outputs, skipped)

    # 6. write
    changed_src = []
    for w in works:
        final = ("\ufeff" if w.bom else "") + w.ann.text
        original = ("\ufeff" if w.bom else "") + w.original
        if w.ann.status in ("annotated", "partial") and final != original:
            changed_src.append(w.rel)
            if not dry_run:
                with open(cfg.root / w.rel, "w", encoding="utf-8", newline="") as fh:
                    fh.write(final)
    written, deleted = _write_outputs(cfg.out, outputs, store, dry_run)
    if not dry_run:
        cfg.save()

    failures = [w.rel for w in works if w.ann.status == "verify-failed"]
    partial = [w.rel for w in works if w.ann.status == "partial"]
    return {
        "out": str(cfg.out), "root": str(cfg.root), "files": len(works),
        "fragments": sum(len(r.fragments) for r in records.values()),
        "blocks": sum(len(u.blocks) for w in works for u in w.units),
        "source_files_annotated": changed_src, "annotation_failed": failures,
        "annotation_partial": partial, "md_written": written, "md_deleted": deleted,
        "skipped": [f"{s.rel}: {s.reason}" for s in skipped], **stats, "dry_run": dry_run,
    }


def _render_unit(cfg, w: Work, unit: Unit, md: str, ui: int, store: Store, graph, placed, used_by, to_root):
    ids = [b.id for b in unit.blocks]
    found = store.doc_for(ids)
    old_doc = found[1] if found else None
    flags = {"new": 0, "stale": 0, "reset_reviews": 0}

    # --- blocks
    views: list[BlockView] = []
    any_stale = False
    for b in unit.blocks:
        prev = store.blocks.get(b.id)
        if prev:
            pb, md_stale = prev
            intro = pb.intro if pb.intro is not None else INTRO_TODO
            notes = pb.notes if pb.notes is not None else NOTES_TODO
            noted = (pb.noted or pb.sha) if md_stale else (pb.sha or b.sha)
        else:
            intro, notes, noted = INTRO_TODO, NOTES_TODO, b.sha
        described = not (has_todo(intro) and has_todo(notes))
        stale = described and noted != b.sha
        if not described:
            noted = b.sha
        any_stale |= stale
        uses = []
        for tid, _s in graph.uses.get(b.id, []):
            p = placed.get(tid)
            if p is None:
                continue
            target = f"#frag-{tid}" if p.md == md else f"{_link(md, p.md)}#frag-{tid}"
            uses.append(f"[`{p.symbol}`]({target})")
        uses = list(dict.fromkeys(uses))
        ext = graph.externals.get(b.id, [])
        bits = [f"`frag:{b.id}`", f"L{b.first_line}–{b.last_line}"]
        if uses:
            bits.append("uses " + ", ".join(uses[:8]) + (f" +{len(uses) - 8} more" if len(uses) > 8 else ""))
        if ext:
            bits.append("external " + ", ".join(f"`{e}`" for e in ext[:6]))
        if b.id not in w.present:
            bits.append("*marker not in source*")
        views.append(BlockView(b.id, b.label, intro, notes, b.code, w.lang.fence, b.sha, noted, stale,
                               "<sub>" + " · ".join(bits) + "</sub>"))
    flags["stale"] = int(any_stale)

    # --- frontmatter (a copy: one old .md may feed several new ones after a split)
    if old_doc is not None and old_doc.fm is not None:
        fm = FrontMatter.parse(old_doc.fm.text())
        ensure_keys(fm)
    else:
        fm = skeleton_frontmatter()
        flags["new"] = 1
    content_hash = sha("".join(b.sha for b in unit.blocks))
    old_hash = old_doc.fm.get("content_hash") if old_doc is not None and old_doc.fm is not None else None
    if old_doc is not None and old_hash != content_hash and fm.get("reviewed_by_human") is True:
        fm.set("reviewed_by_human", False)
        flags["reset_reviews"] = 1
    first, last = unit.blocks[0].first_line, unit.blocks[-1].last_line
    fm.set("stale", bool(any_stale))
    fm.set("id", ids[0])
    fm.set("source", w.rel)
    fm.set("lines", f"{first}-{last}")
    fm.set("language", w.lang.name)
    fm.set("kind", unit.kind)
    fm.set("symbols", unit.symbols)
    fm.set("blocks", ids)
    fm.set("part", f"{unit.part[0]}/{unit.part[1]}" if unit.part else "1/1")
    fm.set("content_hash", content_hash)

    description = old_doc.description if old_doc is not None and old_doc.description is not None else DESCRIPTION_TODO

    # --- links
    src_path = posixpath.join(to_root, w.rel) if to_root != "." else w.rel
    src_link = _link(md, src_path)
    md_dir_readme = f"{w.rel}/README.md"
    lines_out = [
        f"**Source:** [`{w.rel}` L{first}–{last}]({src_link}#L{first}-L{last}) · "
        f"**File overview:** [{w.rel.split('/')[-1]}]({_link(md, md_dir_readme)})", "",
    ]
    own = set(ids)
    deps: dict[str, list[str]] = {}
    dep_anchor: dict[str, str] = {}
    for b in unit.blocks:
        for tid, _s in graph.uses.get(b.id, []):
            p = placed.get(tid)
            if p is None or tid in own:
                continue
            deps.setdefault(p.md, [])
            if p.symbol not in deps[p.md]:
                deps[p.md].append(p.symbol)
            dep_anchor.setdefault(p.md, tid)
    users: dict[str, list[str]] = {}
    user_anchor: dict[str, str] = {}
    for b in unit.blocks:
        for sid in sorted(used_by.get(b.id, ())):
            p = placed.get(sid)
            if p is None or sid in own:
                continue
            users.setdefault(p.md, [])
            if p.symbol not in users[p.md]:
                users[p.md].append(p.symbol)
            user_anchor.setdefault(p.md, sid)

    def bullet(target_md: str, symbols: list[str], anchor: str) -> str:
        shown = ", ".join(f"`{s}`" for s in symbols[:5]) + (" …" if len(symbols) > 5 else "")
        where = "" if posixpath.dirname(target_md) == w.rel else f" · `{posixpath.dirname(target_md)}`"
        return f"- [{shown}]({_link(md, target_md)}#frag-{anchor}){where}"

    if deps:
        lines_out += ["**Depends on:**", *[bullet(t, s, dep_anchor[t]) for t, s in deps.items()], ""]
    else:
        lines_out += ["**Depends on:** nothing else in this project.", ""]
    if users:
        lines_out += ["**Used by:**", *[bullet(t, s, user_anchor[t]) for t, s in users.items()], ""]
    else:
        lines_out += ["**Used by:** nothing found in this project (an entry point, test, "
                      "public API, or called dynamically).", ""]
    externals = sorted({e for b in unit.blocks for e in graph.externals.get(b.id, [])})
    if externals:
        lines_out += ["**External packages:** " + ", ".join(f"`{e}`" for e in externals), ""]
    links = "\n".join(lines_out).rstrip()

    # --- nav
    names = w.md_names
    nav_bits = []
    if ui > 0:
        nav_bits.append(f"[← {names[ui - 1][:-3]}]({quote(names[ui - 1])})")
    nav_bits.append(f"[↑ {w.rel.split('/')[-1]} overview](README.md)")
    if ui + 1 < len(names):
        nav_bits.append(f"[{names[ui + 1][:-3]} →]({quote(names[ui + 1])})")
    nav = "---\n" + " · ".join(nav_bits)

    text = render_fragment(fm, unit.title, description, links, views, nav)
    summary = fm.get("summary")
    health = fm.get("code_health")
    risk = fm.get("risk")
    rec = FragRecord(
        link=md, rel=w.rel, title=unit.label, kind=unit.kind,
        lines=f"{first}–{last}", first_line=first,
        health=health if isinstance(health, int) and not isinstance(health, bool) else None,
        risk=risk if isinstance(risk, str) else None,
        reviewed=fm.get("reviewed_by_human") is True, stale=bool(any_stale),
        summary=summary if isinstance(summary, str) else None,
        described=not has_todo(description) and all(not has_todo(v.intro) and not has_todo(v.notes) for v in views)
        and summary not in (None, ""),
    )
    return text, rec, flags


def _render_readmes(cfg: Config, works: list[Work], records: dict[str, FileRecord], store: Store,
                    graph, outputs: dict[str, str], skipped: list[Skipped]) -> None:
    to_root = os.path.relpath(cfg.root, cfg.out).replace(os.sep, "/")
    tracked = {w.rel for w in works}
    imported_by: dict[str, set[str]] = {}
    for rel, targets in graph.file_uses.items():
        for t in targets:
            imported_by.setdefault(t, set()).add(rel)

    for w in works:
        rec = records[w.rel]
        md_dir = w.rel
        desc = store.readmes.get(("file", w.rel), FILE_TODO)
        src_path = posixpath.join(to_root, w.rel) if to_root != "." else w.rel
        imports = [(t.split("/")[-1], _link(f"{md_dir}/README.md", f"{t}/README.md"))
                   for t in sorted(graph.file_uses.get(w.rel, ())) if t in tracked]
        users = [(t.split("/")[-1], _link(f"{md_dir}/README.md", f"{t}/README.md"))
                 for t in sorted(imported_by.get(w.rel, ())) if t in tracked]
        outputs[f"{md_dir}/README.md"] = file_readme(
            rec, md_dir, _link(f"{md_dir}/README.md", src_path), desc, imports, users,
            sorted(graph.file_externals.get(w.rel, ())))

    # folders
    dirs: dict[str, set[str]] = {}
    for rel in tracked:
        parts = rel.split("/")
        for i in range(len(parts)):
            parent = "/".join(parts[:i])
            child = "/".join(parts[:i + 1])
            dirs.setdefault(parent, set()).add(child)

    def frags_under(path: str) -> list[FragRecord]:
        return [f for r, rec in records.items() if r == path or r.startswith(path + "/")
                for f in rec.fragments]

    for d, children in dirs.items():
        if d == "":
            continue
        entries = []
        for c in sorted(children, key=lambda x: (x in tracked, x.lower())):
            is_dir = c not in tracked
            entries.append(DirEntry(c.split("/")[-1] + ("/" if is_dir else ""),
                                    quote(posixpath.relpath(f"{c}/README.md", d)), is_dir, frags_under(c)))
        desc = store.readmes.get(("dir", d), DIR_TODO)
        outputs[f"{d}/README.md"] = dir_readme(d, desc, entries)

    tree_lines: list[str] = []

    def walk_tree(d: str, depth: int) -> None:
        for c in sorted(dirs.get(d, ()), key=lambda x: (x in tracked, x.lower())):
            fr = frags_under(c)
            rev = sum(f.reviewed for f in fr)
            name = c.split("/")[-1] + ("" if c in tracked else "/")
            tree_lines.append(f"{'  ' * depth}- [`{name}`]({quote(c + '/README.md')}) · "
                              f"{len(fr)} fragments, {rev} reviewed")
            if c not in tracked:
                walk_tree(c, depth + 1)

    walk_tree("", 0)
    all_frags = [f for rec in records.values() for f in rec.fragments]
    notable = [f"`{s.rel}`: {s.reason}" for s in skipped]
    notable += [f"`{w.rel}`: markers could not be inserted safely ({w.ann.detail})"
                for w in works if w.ann.status == "verify-failed"]
    desc = store.readmes.get(("root", ""), ROOT_TODO)
    outputs["README.md"] = root_readme(cfg.root.name, desc, all_frags, tree_lines, notable)


def _write_outputs(out: Path, outputs: dict[str, str], store: Store, dry_run: bool) -> tuple[list[str], list[str]]:
    written, deleted = [], []
    for rel, text in sorted(outputs.items()):
        path = out / rel
        old = None
        if path.exists():
            try:
                old = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                old = None
        if old == text:
            continue
        written.append(rel)
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    known = set(store.docs) | store.readme_paths
    for rel in sorted(known - set(outputs)):
        deleted.append(rel)
        if not dry_run:
            try:
                (out / rel).unlink()
            except OSError:
                pass
    if not dry_run and out.is_dir():
        for d in sorted((p for p in out.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
    return written, deleted


# --------------------------------------------------------------------------
# strip
# --------------------------------------------------------------------------


def strip_markers(cfg: Config | None, targets: list[str], dry_run: bool = False) -> list[str]:
    """Remove every ``frag:`` marker from the given files / folders."""
    if cfg is not None and not targets:
        files, _ = discover(cfg)
        paths = [(cfg.root / rel, lang) for rel, lang in files]
    else:
        paths = []
        for t in targets:
            p = Path(t).resolve()
            if p.is_dir():
                tmp = Config(p / DEFAULT_OUT, p, [""], {**OPTION_DEFAULTS, "all_langs": True})
                files, _ = discover(tmp)
                paths += [(p / rel, lang) for rel, lang in files]
            elif p.is_file():
                lang = detect(p.name, p.read_text(encoding="utf-8", errors="replace")[:4096])
                if lang is not None:
                    paths.append((p, lang))
    changed = []
    from .markers import same_program

    for path, lang in paths:
        res = _read(path)
        if res is None:
            continue
        text, bom = res
        sc = scan(text, parse(lang.name, text))
        if not sc.count:
            continue
        ok, _why = same_program(lang, text, sc.clean)
        if not ok:
            continue
        changed.append(str(path))
        if not dry_run:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(("\ufeff" if bom else "") + sc.clean)
    return changed


__all__ = ["Config", "FragError", "make_config", "load_config", "run", "strip_markers", "LANGS"]

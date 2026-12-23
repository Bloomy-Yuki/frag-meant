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
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import FORMAT_VERSION, __version__, graph
from .chunker import ChunkOptions, Chunker, Unit
from .deps import FileFacts, build_graph, collect_imports, collect_refs
from .languages import Lang, detect, header_language
from .lean import LeanChunker
from .markers import Annotation, MarkerScan, annotate, same_program, scan
from .parsing import parse
from .render import Site, page_names
from .store import Store, assign_ids
from .textutil import normalize_code, sha, split_lines, trim_range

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
    "langs": None, "all_langs": False, "exclude": [], "graph": True,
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


def _is_ours(folder: Path) -> bool:
    try:
        data = json.loads((folder / CONFIG_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and "format" in data and "paths" in data


def find_out_dir(start: Path) -> Path | None:
    """Nearest folder with our ``frag.json`` at or above ``start`` (also in ``fragments/``)."""
    cur = start.resolve()
    for d in [cur, *cur.parents]:
        for candidate in (d, d / DEFAULT_OUT):
            if _is_ours(candidate):
                return candidate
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
    target_paths = [Path(t).resolve() for t in targets]
    for t in target_paths:
        if not t.exists():
            raise FragError(f"no such file or folder: {t}")
    cfg = load_config(out_path or (find_out_dir(target_paths[0]) if target_paths else None))
    if cfg is not None and out is None and target_paths and cfg.root not in [target_paths[0], *target_paths[0].parents]:
        cfg = None      # the working directory belongs to another project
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
    md_names: list[str] = field(default_factory=list)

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


def _fill_code(work: Work) -> None:
    lines = work.scan.clean_lines
    for b in (b for u in work.units for b in u.blocks):
        a, z = trim_range(lines, b.start, b.end)
        b.code = "".join(lines[a:z + 1]).rstrip("\r\n").replace("\r\n", "\n")
        b.sha = sha(normalize_code(lines[b.start:b.end + 1]))


def _fill_lines(work: Work) -> None:
    lines, mapping = work.scan.clean_lines, work.ann.clean_to_final
    for b in (b for u in work.units for b in u.blocks):
        a, z = trim_range(lines, b.start, b.end)
        b.first_line, b.last_line = mapping[a] + 1, mapping[z] + 1


# --------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------


def _load_works(cfg: Config, files: list[tuple[str, Lang]], skipped: list[Skipped]) -> list[Work]:
    works = []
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
            w.scan = scan(text, parse(lang.name, text), lang)
            w.tree = parse(lang.name, w.scan.clean)
        except Exception as exc:  # grammar download failed, parser crash
            skipped.append(Skipped(rel, f"could not parse ({type(exc).__name__}: {exc})"))
            continue
        w.chunker = (LeanChunker if lang.name == "lean" else Chunker)(w.scan.clean, w.tree, lang, cfg.chunk_options)
        w.units = w.chunker.chunk()
        if w.units:
            _fill_code(w)
            works.append(w)
    return works


def run(cfg: Config, dry_run: bool = False) -> dict:
    files, skipped = discover(cfg)
    store = Store.load(cfg.out)
    works = _load_works(cfg, files, skipped)
    dropped = assign_ids(works, store)
    for w in works:
        w.ann = annotate(w.scan, w.original, w.units, w.lang, bool(cfg.options.get("annotate", True)))
        _fill_lines(w)
        w.md_names = page_names(w.units)

    facts = []
    for w in works:
        if w.lang.name == "lean":
            facts.append(FileFacts(w.rel, w.lang, w.units, [], [], lean=w.chunker))
            continue
        src = w.scan.clean.encode("utf-8")
        facts.append(FileFacts(w.rel, w.lang, w.units, collect_refs(w.tree, src), collect_imports(w.tree, src, w.lang)))

    failed = [w for w in works if w.ann.status == "verify-failed"]
    with_graph = bool(cfg.options.get("graph", True))
    has_page = with_graph and bool(works) and (graph.available() or (cfg.out / graph.PAGE).is_file())
    site = Site(cfg.root, cfg.out, works, store, build_graph(facts), graph.PAGE if has_page else None)
    site.render([f"`{s.rel}`: {s.reason}" for s in skipped]
                + [f"`{w.rel}`: markers could not be inserted safely ({w.ann.detail})" for w in failed])

    changed = []
    for w in works:
        if w.ann.status in ("annotated", "partial") and w.ann.text != w.original:
            changed.append(w.rel)
            if not dry_run:
                with open(cfg.root / w.rel, "w", encoding="utf-8", newline="") as fh:
                    fh.write(("\ufeff" if w.bom else "") + w.ann.text)
    written, deleted = _write_outputs(cfg.out, site.outputs, store, dry_run)
    if not dry_run:
        cfg.save()
    graph_result = None
    if not dry_run:
        graph_result = _graph_page(cfg, site.outputs) if with_graph else None
        if not with_graph:
            graph.remove(cfg.out)
    return {
        "out": str(cfg.out), "root": str(cfg.root), "files": len(works),
        "fragments": sum(len(r.fragments) for r in site.records.values()),
        "blocks": sum(len(u.blocks) for w in works for u in w.units),
        "source_files_annotated": changed,
        "annotation_failed": [w.rel for w in failed],
        "annotation_partial": {w.rel: sum(len(u.blocks) for u in w.units) - len(w.ann.placed)
                               for w in works if w.ann.status == "partial"},
        "md_written": written, "md_deleted": deleted, "graph": graph_result,
        "notes_dropped": [f"{o.rel}: {o.block.label}" for o in dropped],
        "skipped": [f"{s.rel}: {s.reason}" for s in skipped], **site.stats, "dry_run": dry_run,
    }


def _graph_page(cfg: Config, outputs: dict[str, str]) -> dict:
    """Everything else is written by now, so a problem here must not fail the run."""
    try:
        return graph.build(cfg.out, outputs.items(), cfg.root.name)
    except (graph.GraphError, OSError) as exc:
        return {"problem": str(exc)}


def _write_outputs(out: Path, outputs: dict[str, str], store: Store, dry_run: bool) -> tuple[list[str], list[str]]:
    """Write what changed; delete our own pages that are not part of the tree any more."""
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


def strip_markers(cfg: Config | None, targets: list[str], dry_run: bool = False) -> tuple[list[str], list[str]]:
    """Remove every ``frag:`` marker from the given files / folders.

    Returns the changed files, and those left alone because removing the
    markers would change more than comments.
    """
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
    changed, failed = [], []
    for path, lang in paths:
        res = _read(path)
        if res is None:
            continue
        text, bom = res
        sc = scan(text, parse(lang.name, text), lang)
        if not sc.count:
            continue
        ok, _why = same_program(lang, text, sc.clean)
        if not ok:
            failed.append(str(path))
            continue
        changed.append(str(path))
        if not dry_run:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(("\ufeff" if bom else "") + sc.clean)
    return changed, failed

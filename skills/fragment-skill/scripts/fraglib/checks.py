"""``todo``, ``validate``, ``status`` and ``find``: read-only views of the tree."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .markers import ID_RE, MARKER_LINE_RE
from .mdfile import ALL_KEYS, ParsedDoc, has_todo, parse_doc
from .textutil import TODO, normalize_code, split_lines

FILL_KEYS = ["summary", "category", "code_health", "risk", "exceptions", "side_effects",
             "security_notes", "tested_by", "suggestions"]
LIST_KEYS = ["category", "exceptions", "side_effects", "security_notes", "tested_by", "suggestions"]
RISKS = ("low", "medium", "high")
SUGGESTED_CATEGORIES = {
    "entrypoint", "api", "cli", "ui", "config", "io", "filesystem", "network", "database",
    "auth", "security", "crypto", "parsing", "validation", "serialization", "data-model",
    "business-logic", "algorithm", "concurrency", "caching", "logging", "error-handling",
    "util", "test", "build", "glue", "generated", "deprecated", "types", "state",
    # Lean
    "main-result", "definition", "lemma", "axiom", "notation", "computation",
}


@dataclass
class Doc:
    rel: str            # path relative to the output root
    path: Path
    text: str
    doc: ParsedDoc


def iter_docs(out: Path):
    for path in sorted(out.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "<!-- frag:" not in text:
            continue
        yield Doc(path.relative_to(out).as_posix(), path, text, parse_doc(text))


def _empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# --------------------------------------------------------------------------
# todo
# --------------------------------------------------------------------------


def todo(out: Path) -> list[dict]:
    items = []
    for d in iter_docs(out):
        doc = d.doc
        if doc.readme is not None:
            if has_todo(doc.description):
                kind = doc.readme[0]
                items.append({"md": d.rel, "type": f"{kind}-readme", "source": doc.readme[1],
                              "missing": ["description"], "blocks": [], "stale": False})
            continue
        fm = doc.fm
        missing = [k for k in FILL_KEYS if fm is None or _empty(fm.get(k))]
        if has_todo(doc.description):
            missing.append("description")
        blocks = []
        for bid in doc.order:
            b = doc.blocks[bid]
            gaps = [name for name in ("intro", "notes") if has_todo(getattr(b, name))]
            if gaps:
                blocks.append({"id": bid, "missing": gaps})
        stale = bool(fm.get("stale")) if fm else False
        if missing or blocks or stale:
            items.append({
                "md": d.rel, "type": "fragment", "source": fm.get("source") if fm else None,
                "lines": fm.get("lines") if fm else None, "missing": missing, "blocks": blocks,
                "stale": stale,
            })
    return items


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------


@dataclass
class Issue:
    md: str
    level: str          # error | warning
    message: str


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)
    fragments: int = 0
    readmes: int = 0

    def add(self, md: str, level: str, message: str) -> None:
        self.issues.append(Issue(md, level, message))

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]


_YAML_RISKY = re.compile(r"(:\s|\s#|^[&*!|>%@`])")


def _strict_yaml_problems(fm) -> list[str]:
    """Plain values that real YAML parsers (and GitHub's renderer) reject."""
    problems = []
    for key, entry in fm.entries.items():
        raw = (entry.raw or "").strip()
        if not raw or raw[0] in ("'", '"', "[", "|", ">"):
            continue
        if _YAML_RISKY.search(raw):
            problems.append(key)
    for i, line in enumerate(fm.lines):
        s = line.strip()
        if s.startswith("- ") and not s[2:].lstrip().startswith(("'", '"')) and re.search(r":\s", s[2:]):
            problems.append(f"line {i + 1}")
    return problems


def _source_lines(root: Path, rel: str, cache: dict) -> list[str] | None:
    if rel not in cache:
        try:
            cache[rel] = split_lines((root / rel).read_text(encoding="utf-8").lstrip("\ufeff"))
        except (OSError, UnicodeDecodeError):
            cache[rel] = None
    return cache[rel]


def validate(out: Path, root: Path | None, strict: bool = False) -> Report:
    rep = Report()
    cache: dict = {}
    marker_ids: dict[str, set[str]] = {}
    seen_ids: dict[str, str] = {}
    todo_level = "error" if strict else "warning"
    for d in iter_docs(out):
        doc = d.doc
        if doc.readme is not None:
            rep.readmes += 1
            if "description" not in doc.regions_seen:
                rep.add(d.rel, "error", "the <!-- frag:description --> region is missing")
            elif has_todo(doc.description):
                rep.add(d.rel, todo_level, "description not written yet")
            continue
        rep.fragments += 1
        fm = doc.fm
        if fm is None:
            rep.add(d.rel, "error", "no frontmatter (the file must start with a --- block)")
            continue
        for err in fm.errors:
            rep.add(d.rel, "error", f"frontmatter: {err}")
        for key in ALL_KEYS:
            if not fm.has(key):
                rep.add(d.rel, "error", f"frontmatter key `{key}` is missing")
        risky = _strict_yaml_problems(fm)
        if risky:
            rep.add(d.rel, "error", "quote these values, standard YAML cannot read them: " + ", ".join(risky))

        rbh = fm.get("reviewed_by_human")
        if not isinstance(rbh, bool):
            rep.add(d.rel, "error", "`reviewed_by_human` must be true or false")
        elif rbh and _empty(fm.get("reviewer")):
            rep.add(d.rel, "warning", "reviewed_by_human is true but `reviewer` is empty")
        health = fm.get("code_health")
        if health is None:
            rep.add(d.rel, todo_level, "`code_health` not set")
        elif isinstance(health, bool) or not isinstance(health, int) or not 1 <= health <= 10:
            rep.add(d.rel, "error", f"`code_health` must be a whole number from 1 to 10 (got {health!r})")
        risk = fm.get("risk")
        if risk is None:
            rep.add(d.rel, todo_level, "`risk` not set")
        elif risk not in RISKS:
            rep.add(d.rel, "error", f"`risk` must be one of {', '.join(RISKS)} (got {risk!r})")
        summary = fm.get("summary")
        if _empty(summary):
            rep.add(d.rel, todo_level, "`summary` not set")
        elif not isinstance(summary, str):
            rep.add(d.rel, "error", "`summary` must be a string")
        elif len(summary) > 160:
            rep.add(d.rel, "warning", f"`summary` is {len(summary)} characters; keep it under 160")
        for key in LIST_KEYS:
            value = fm.get(key)
            if value is None:
                rep.add(d.rel, todo_level, f"`{key}` not set (use [] when there is nothing to say)")
            elif not isinstance(value, list):
                rep.add(d.rel, "error", f"`{key}` must be a list")
            elif any(not isinstance(v, str) or not v.strip() for v in value):
                rep.add(d.rel, "error", f"`{key}` must be a list of non-empty strings")
        cats = fm.get("category")
        if isinstance(cats, list) and not cats:
            rep.add(d.rel, "warning", "`category` is empty; give at least one tag")
        elif isinstance(cats, list):
            odd = [c for c in cats if isinstance(c, str) and c not in SUGGESTED_CATEGORIES]
            if odd:
                rep.add(d.rel, "warning", f"uncommon category tags (fine if intended): {', '.join(odd)}")
        if fm.get("stale") is True:
            rep.add(d.rel, todo_level, "stale: code changed since the notes were written; update them, then set stale: false")

        if "description" not in doc.regions_seen:
            rep.add(d.rel, "error", "the <!-- frag:description --> region is missing")
        elif has_todo(doc.description):
            rep.add(d.rel, todo_level, "description not written yet")
        if isinstance(summary, str) and TODO in summary:
            rep.add(d.rel, todo_level, "summary still contains the placeholder")

        ids = fm.get("blocks") or []
        if list(doc.order) != list(ids):
            rep.add(d.rel, "error", "code blocks do not match the `blocks` list; run `frag.py fragment`")
        for bid in doc.order:
            if bid in seen_ids:
                rep.add(d.rel, "error", f"hash {bid} also appears in {seen_ids[bid]}")
            seen_ids[bid] = d.rel
            b = doc.blocks[bid]
            if not b.has_code_region:
                rep.add(d.rel, "error", f"block {bid}: the code region is missing; run `frag.py fragment`")
            for name in ("intro", "notes"):
                value = getattr(b, name)
                if value is None:
                    rep.add(d.rel, "error", f"block {bid}: the <!-- frag:{name} --> region is missing")
                elif has_todo(value):
                    rep.add(d.rel, todo_level, f"block {bid}: {name} not written yet")

        # Is the page still in sync with the source?
        source = fm.get("source")
        if root is not None and isinstance(source, str):
            src = _source_lines(root, source, cache)
            if src is None:
                rep.add(d.rel, "error", f"source file {source} not found")
                continue
            if source not in marker_ids:
                marker_ids[source] = {i for ln in src if "frag:" in ln for i in ID_RE.findall(ln)}
            for bid in doc.order:
                b = doc.blocks[bid]
                if bid not in marker_ids[source]:
                    rep.add(d.rel, "warning", f"block {bid}: no `frag:{bid}` marker in {source}")
                if b.lines and b.code is not None:
                    a, z = b.lines
                    current = None
                    if 0 < a <= z <= len(src):
                        # the first block of a file with a shebang has its marker inside its range
                        current = normalize_code([ln for ln in src[a - 1:z]
                                                  if not MARKER_LINE_RE.match(ln.rstrip("\r\n"))])
                    if current != normalize_code(b.code.split("\n")):
                        rep.add(d.rel, "error",
                                f"block {bid}: code differs from {source} L{a}-{z}; run `frag.py fragment`")
                        break
    return rep


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------


def status(out: Path) -> dict:
    files: dict[str, dict] = {}
    totals = {"fragments": 0, "reviewed": 0, "stale": 0, "todo": 0, "health_sum": 0, "health_n": 0,
              "risk": {"low": 0, "medium": 0, "high": 0, "unset": 0}}
    todo_mds = {item["md"] for item in todo(out) if item["type"] == "fragment"}
    for d in iter_docs(out):
        if d.doc.readme is not None or d.doc.fm is None:
            continue
        fm = d.doc.fm
        src = fm.get("source") or "?"
        f = files.setdefault(src, {"fragments": 0, "reviewed": 0, "stale": 0, "todo": 0})
        f["fragments"] += 1
        totals["fragments"] += 1
        if fm.get("reviewed_by_human") is True:
            f["reviewed"] += 1
            totals["reviewed"] += 1
        if fm.get("stale") is True:
            f["stale"] += 1
            totals["stale"] += 1
        if d.rel in todo_mds:
            f["todo"] += 1
            totals["todo"] += 1
        h = fm.get("code_health")
        if isinstance(h, int) and not isinstance(h, bool):
            totals["health_sum"] += h
            totals["health_n"] += 1
        r = fm.get("risk")
        totals["risk"][r if r in RISKS else "unset"] += 1
    avg = round(totals["health_sum"] / totals["health_n"], 1) if totals["health_n"] else None
    return {"totals": {**{k: v for k, v in totals.items() if not k.startswith("health_")},
                       "avg_code_health": avg}, "files": files}


# --------------------------------------------------------------------------
# find
# --------------------------------------------------------------------------


def find(out: Path, root: Path | None, frag_id: str, source_files: list[str]) -> dict:
    frag_id = frag_id.lower().removeprefix("frag:")
    hits = {"id": frag_id, "fragments": [], "source": []}
    for d in iter_docs(out):
        if frag_id in d.doc.blocks:
            heading = ""
            lines = d.text.split("\n")
            for i, line in enumerate(lines):
                if line.startswith(f'<a id="frag-{frag_id}">') and i + 1 < len(lines):
                    heading = lines[i + 1].lstrip("# ").strip()
                    break
            hits["fragments"].append({"md": d.rel, "heading": heading})
    if root is not None:
        for rel in source_files:
            try:
                text = (root / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if f"frag:{frag_id}" not in text:
                continue
            for n, line in enumerate(text.split("\n"), 1):
                if any(m == frag_id for m in ID_RE.findall(line)):
                    hits["source"].append({"file": rel, "line": n})
    return hits

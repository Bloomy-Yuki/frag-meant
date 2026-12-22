"""``todo``, ``validate``, ``status`` and ``find``: read-only views of the tree."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .markers import ID_RE, MARKER_LINE_RE
from .mdfile import ALL_KEYS, FENCE_RE, TODO, ParsedDoc, has_todo, parse_doc
from .textutil import normalize_code, split_lines
from .yamlish import problems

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
# A page has to be quicker to read than to work out from the code.
MAX_SUMMARY_CHARS = 120
MAX_WORDS = {"description": 80, "intro": 25, "notes": 90}
MAX_ITEMS, MAX_ITEM_WORDS = 6, 30
PAGE_WORDS, PAGE_WORDS_PER_LINE = 60, 8      # for everything the agent writes on a page
# "L42" in prose goes stale as soon as a line is added above. ("L2 cache" is fine.)
LINE_REF_RE = re.compile(
    r"(?<![\w#/.])L\d{1,6}\b(?![\s-]*(?:cache|norm|regulari|penalt|loss|distance|layer|load|proxy|switch))")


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


def value_problem(key: str, value) -> str | None:
    """Why ``value`` is not acceptable for an assessment field; None if it is fine."""
    if key == "code_health":
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
            return f"`code_health` must be a whole number from 1 to 10 (got {value!r})"
    elif key == "risk":
        if value not in RISKS:
            return f"`risk` must be one of {', '.join(RISKS)} (got {value!r})"
    elif key == "summary":
        if not isinstance(value, str):
            return "`summary` must be a string"
    elif not isinstance(value, list):
        return f"`{key}` must be a list"
    elif any(not isinstance(v, str) or not v.strip() for v in value):
        return f"`{key}` must be a list of non-empty strings"
    return None


# --------------------------------------------------------------------------
# todo
# --------------------------------------------------------------------------


def _missing(doc: ParsedDoc, bid: str) -> list[str]:
    """Regions of a block that still have to be written (an empty intro is fine)."""
    b = doc.blocks[bid]
    return (["intro"] if b.intro is None or TODO in b.intro else []) + (["notes"] if has_todo(b.notes) else [])


def todo(out: Path) -> list[dict]:
    items = []
    for d in iter_docs(out):
        doc = d.doc
        if doc.readme is not None:
            if doc.description is None or TODO in doc.description:   # an emptied one is refilled by ``fragment``
                kind = doc.readme[0]
                items.append({"md": d.rel, "type": f"{kind}-readme", "source": doc.readme[1],
                              "missing": ["description"], "blocks": [], "stale": False, "stale_blocks": []})
            continue
        fm = doc.fm
        missing = [k for k in FILL_KEYS if fm is None or _empty(fm.get(k))]
        if has_todo(doc.description):
            missing.append("description")
        blocks = [{"id": bid, "label": doc.blocks[bid].label, "missing": gaps}
                  for bid in doc.order if (gaps := _missing(doc, bid))]
        stale = fm is not None and fm.get("stale") is True
        if missing or blocks or stale:
            items.append({
                "md": d.rel, "type": "fragment", "source": fm.get("source") if fm else None,
                "lines": fm.get("lines") if fm else None, "missing": missing, "blocks": blocks,
                "stale": stale,
                "stale_blocks": [i for i in doc.order if doc.blocks[i].noted != doc.blocks[i].sha] if stale else [],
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


_URL_RE = re.compile(r"\]\(<?([^()\s<>]+(?:\([^()\s]*\)[^()\s<>]*)*)>?\)")
_CODE_SPAN_RE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)")


def _links(text: str) -> list[str]:
    """Link targets outside of code."""
    urls, fence = [], None
    for line in text.split("\n"):
        m = FENCE_RE.match(line)
        if m:
            mark = m.group(2)
            if fence is None:
                fence = mark
            elif mark.startswith(fence) and line.strip() == mark:
                fence = None
            continue
        if fence is None:
            urls += _URL_RE.findall(_CODE_SPAN_RE.sub("`", line))
    return urls


def _broken_links(d: Doc, out: Path, anchors: dict[str, set[str]]) -> list[str]:
    known = set().union(*anchors.values())
    broken = []
    for url in dict.fromkeys(_links(d.text)):
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url) or url.startswith("//"):
            continue
        path, _, anchor = url.partition("#")
        target = posixpath.normpath(posixpath.join(posixpath.dirname(d.rel), unquote(path))) if path else d.rel
        if path and not (out / target).exists():
            broken.append(url)
        elif anchor.startswith("frag-") and anchor[5:] not in anchors.get(target, ()):
            hint = " (run `frag.py fragment` to point it at the right page)" if anchor[5:] in known else ""
            broken.append(url + hint)
    return broken


def _prose(doc: ParsedDoc) -> list[tuple[str, str, str]]:
    """(where, region, text) for everything the agent wrote outside the frontmatter."""
    out = [("description", "description", doc.description or "")]
    for bid in doc.order:
        b = doc.blocks[bid]
        out += [(f"block {bid}: {name}", name, getattr(b, name) or "") for name in ("intro", "notes")]
    return out


def style_warnings(doc: ParsedDoc) -> list[str]:
    """Texts that are too long to be useful, or that will be wrong soon."""
    out: list[str] = []
    refs: list[str] = []
    total = 0
    for where, region, text in _prose(doc):
        n = 0 if TODO in text else len(text.split())
        total += n
        refs += LINE_REF_RE.findall(text)
        if n > MAX_WORDS[region]:
            out.append(f"{where} has {n} words; aim for {MAX_WORDS[region]} at most")
    if doc.fm is not None:
        total += len(str(doc.fm.get("summary") or "").split())
        for key in LIST_KEYS:
            value = doc.fm.get(key)
            value = [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
            refs += [r for v in value for r in LINE_REF_RE.findall(v)]
            total += sum(len(v.split()) for v in value)
            if len(value) > MAX_ITEMS:
                out.append(f"`{key}` has {len(value)} items; keep the {MAX_ITEMS} that matter most")
            out += [f"`{key}`: an item has {len(v.split())} words; aim for {MAX_ITEM_WORDS} at most ({v[:40]}...)"
                    for v in value if len(v.split()) > MAX_ITEM_WORDS]
        lines = sum(b.lines[1] - b.lines[0] + 1 for b in doc.blocks.values() if b.lines)
        limit = PAGE_WORDS + PAGE_WORDS_PER_LINE * lines
        if total > limit:
            out.append(f"the page has {total} words for {lines} lines of code; aim for {limit} at most")
    if refs:
        out.append(f"line numbers go stale when code moves; quote the code or link the snippet instead of "
                   f"{', '.join(dict.fromkeys(refs))}")
    return out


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
    docs = list(iter_docs(out))
    anchors = {d.rel: set(d.doc.blocks) for d in docs}
    for d in docs:
        doc = d.doc
        for url in _broken_links(d, out, anchors):
            rep.add(d.rel, "error", f"broken link: {url}")
        if "description" not in doc.regions_seen:
            rep.add(d.rel, "error", "the <!-- frag:description --> region is missing")
        elif has_todo(doc.description):
            rep.add(d.rel, todo_level, "description not written yet")
        for warning in style_warnings(doc):
            rep.add(d.rel, "warning", warning)
        if doc.readme is not None:
            rep.readmes += 1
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
        risky = problems(fm, {"summary", "reviewer", "review_notes", *LIST_KEYS})
        if risky:
            rep.add(d.rel, "error", "put quotes around the text in these fields, YAML misreads it otherwise: "
                                    + ", ".join(risky))

        rbh = fm.get("reviewed_by_human")
        if not isinstance(rbh, bool):
            rep.add(d.rel, "error", "`reviewed_by_human` must be true or false")
        elif rbh and _empty(fm.get("reviewer")):
            rep.add(d.rel, "warning", "reviewed_by_human is true but `reviewer` is empty")
        for key in FILL_KEYS:
            value = fm.get(key)
            if _empty(value):
                hint = " (use [] when there is nothing to say)" if key in LIST_KEYS else ""
                rep.add(d.rel, todo_level, f"`{key}` not set{hint}")
                continue
            problem = value_problem(key, value)
            if problem:
                rep.add(d.rel, "error", problem)
            elif key == "summary" and TODO in value:
                rep.add(d.rel, todo_level, "summary still contains the placeholder")
            elif key == "summary" and len(value) > MAX_SUMMARY_CHARS:
                rep.add(d.rel, "warning", f"`summary` is {len(value)} characters; keep it under {MAX_SUMMARY_CHARS}")
            elif key == "category":
                odd = [c for c in value if c not in SUGGESTED_CATEGORIES]
                if not value:
                    rep.add(d.rel, "warning", "`category` is empty; give at least one tag")
                elif odd:
                    rep.add(d.rel, "warning", f"uncommon category tags (fine if intended): {', '.join(odd)}")
        if fm.get("stale") is True:
            rep.add(d.rel, todo_level, "stale: code changed since the notes were written; update them, then set stale: false")

        if list(doc.order) != list(fm.get("blocks") or []):
            rep.add(d.rel, "error", "code blocks do not match the `blocks` list; run `frag.py fragment`")
        for bid in doc.order:
            if bid in seen_ids:
                rep.add(d.rel, "error", f"hash {bid} also appears in {seen_ids[bid]}")
            seen_ids[bid] = d.rel
            b = doc.blocks[bid]
            if not b.has_code_region:
                rep.add(d.rel, "error", f"block {bid}: the code region is missing; run `frag.py fragment`")
            for name in ("intro", "notes"):
                if getattr(b, name) is None:
                    rep.add(d.rel, "error", f"block {bid}: the <!-- frag:{name} --> region is missing")
                elif name in _missing(doc, bid):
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
                if bid not in marker_ids[source] and "*marker not in source*" not in d.text:
                    rep.add(d.rel, "warning", f"block {bid}: no `frag:{bid}` marker in {source}; run `frag.py fragment`")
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

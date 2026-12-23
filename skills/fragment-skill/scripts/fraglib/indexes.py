"""README dashboards: one for the whole review, one per folder, one per file.

On GitHub (and most editors) a folder's README.md shows up when you open the
folder, so the fragment tree can be browsed like the source tree. Only the
``description`` region is written by people; the rest is regenerated.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field

from .textutil import one_line, rel_url

SUMMARY_CHARS = 120


@dataclass
class FragRecord:
    link: str                 # path of the .md relative to the output root
    rel: str                  # source file
    title: str
    kind: str
    lines: str
    health: int | None
    risk: str | None
    reviewed: bool
    stale: bool
    summary: str | None
    described: bool


@dataclass
class FileRecord:
    rel: str
    language: str
    n_lines: int
    fragments: list[FragRecord] = field(default_factory=list)
    annotation: str = ""


def _health(h) -> str:
    return f"{h}/10" if isinstance(h, int) else "—"


def _check(flag: bool) -> str:
    return "✅" if flag else "⬜"


def _esc(text: str) -> str:
    return text.replace("|", "\\|")


def _stats(frags: list[FragRecord]) -> dict:
    healths = [f.health for f in frags if isinstance(f.health, int)]
    return {
        "total": len(frags),
        "reviewed": sum(f.reviewed for f in frags),
        "stale": sum(f.stale for f in frags),
        "undescribed": sum(not f.described for f in frags),
        "high_risk": sum((f.risk or "") == "high" for f in frags),
        "avg": round(sum(healths) / len(healths), 1) if healths else None,
    }


def file_readme(rec: FileRecord, src_link: str, description: str, imports: list[str],
                imported_by: list[str], externals: list[str]) -> str:
    st = _stats(rec.fragments)
    head = (
        f"**Language:** {rec.language} · **Lines:** {rec.n_lines} · **Fragments:** {st['total']} · "
        f"**Reviewed:** {st['reviewed']}/{st['total']} · **Source:** [{posixpath.basename(rec.rel)}]({src_link})"
    )
    if rec.annotation in ("verify-failed",):
        head += (
            "\n\n> [!WARNING]\n> The `frag:` markers could not be written into this source file safely, "
            "so the hashes below exist only here. See `frag.py fragment` output."
        )
    rows = ["| # | Fragment | Kind | Lines | Health | Risk | Reviewed | Summary |",
            "|---|---|---|---|---|---|---|---|"]
    for n, f in enumerate(rec.fragments, 1):
        summary = _esc(one_line(f.summary, SUMMARY_CHARS)) if f.summary else ("*not described yet*" if not f.described else "")
        flag = " ⚠" if f.stale else ""
        rows.append(
            f"| {n} | [{_esc(f.title)}]({rel_url(f.link, rec.rel)}){flag} | {f.kind} | {f.lines} | "
            f"{_health(f.health)} | {f.risk or '—'} | {_check(f.reviewed)} | {summary} |"
        )
    parts = [head, "", *rows]
    if imports:
        parts += ["", "**Uses files:** " + " · ".join(imports)]
    if imported_by:
        parts += ["", "**Used by files:** " + " · ".join(imported_by)]
    if externals:
        parts += ["", "**External packages:** " + ", ".join(f"`{e}`" for e in externals)]
    body = "\n".join(parts)
    return "\n".join([
        f"<!-- frag:readme file {rec.rel} -->",
        f"# `{rec.rel}`", "",
        "<!-- frag:description -->", description, "<!-- /frag:description -->", "",
        "<!-- frag:index -->", body, "<!-- /frag:index -->", "",
    ])


@dataclass
class DirEntry:
    name: str
    link: str
    is_dir: bool
    frags: list[FragRecord]


def dir_readme(dir_rel: str, description: str, entries: list[DirEntry]) -> str:
    rows = ["| Entry | Type | Fragments | Reviewed | Avg health | Needs attention |",
            "|---|---|---|---|---|---|"]
    for e in entries:
        st = _stats(e.frags)
        attention = []
        if st["high_risk"]:
            attention.append(f"{st['high_risk']} high risk")
        if st["stale"]:
            attention.append(f"{st['stale']} stale")
        if st["undescribed"]:
            attention.append(f"{st['undescribed']} not described")
        avg = f"{st['avg']}/10" if st["avg"] is not None else "—"
        rows.append(
            f"| [{_esc(e.name)}]({e.link}) | {'folder' if e.is_dir else 'file'} | {st['total']} | "
            f"{st['reviewed']}/{st['total']} | {avg} | {', '.join(attention)} |"
        )
    title = f"`{dir_rel}/`" if dir_rel else "`./`"
    return "\n".join([
        f"<!-- frag:readme dir {dir_rel} -->",
        f"# {title}", "",
        "<!-- frag:description -->", description, "<!-- /frag:description -->", "",
        "<!-- frag:index -->", "\n".join(rows), "<!-- /frag:index -->", "",
    ])


ATTENTION_ROWS = 15


def _attention(frags: list[FragRecord]) -> list[FragRecord]:
    risk_rank = {"high": 0, "medium": 1, "low": 2}

    def score(f: FragRecord):
        return (
            f.reviewed,
            f.health if isinstance(f.health, int) else 11,
            risk_rank.get(f.risk or "", 3),
        )

    picked = [f for f in frags if not f.reviewed and (
        (isinstance(f.health, int) and f.health <= 6) or (f.risk in ("high", "medium")) or f.stale)]
    return sorted(picked, key=score)


def root_readme(project: str, description: str, frags: list[FragRecord],
                tree_lines: list[str], skipped: list[str], graph_page: str | None = None) -> str:
    st = _stats(frags)
    pct = f" ({round(100 * st['reviewed'] / st['total'])}%)" if st["total"] else ""
    avg = f"{st['avg']}/10" if st["avg"] is not None else "—"
    out = [
        "## Progress", "",
        "| Fragments | Reviewed by a human | Stale | Not described yet | High risk | Avg code health |",
        "|---|---|---|---|---|---|",
        f"| {st['total']} | {st['reviewed']}{pct} | {st['stale']} | {st['undescribed']} | "
        f"{st['high_risk']} | {avg} |", "",
    ]
    attention = _attention(frags)
    out += ["## Start here: needs attention", ""]
    if attention:
        out += ["Unreviewed fragments with the lowest code health or the highest risk come first.", "",
                "| Fragment | File | Health | Risk | Summary |", "|---|---|---|---|---|"]
        for f in attention[:ATTENTION_ROWS]:
            flag = " ⚠ stale" if f.stale else ""
            out.append(
                f"| [{_esc(f.title)}]({rel_url(f.link, '')}){flag} | `{f.rel}` | {_health(f.health)} | "
                f"{f.risk or '—'} | {_esc(one_line(f.summary or '', SUMMARY_CHARS))} |"
            )
        if len(attention) > ATTENTION_ROWS:
            out += ["", f"These are the first {ATTENTION_ROWS} of {len(attention)}. The rest move up as you review."]
    else:
        out.append("Nothing flagged yet. Fragments show up here once they have a `code_health` "
                   "of 6 or less, a medium/high `risk`, or stale notes.")
    out += ["", "## Map", ""]
    if graph_page:
        out += [f"[`{graph_page}`]({graph_page}) shows all pages and their links as a 3D graph. "
                "Open it in a browser from a local copy; GitHub only shows its source.", ""]
    out += [*tree_lines, ""]
    if skipped:
        out += ["<details><summary>Files that were not fragmented</summary>", "",
                *[f"- {s}" for s in skipped], "", "</details>", ""]
    out += [
        "## How to review", "",
        "1. Start with **needs attention**, or walk the map folder by folder.",
        "2. Read a fragment's description and the notes under each code block. Follow "
        "**Depends on** / **Used by** links when something is unclear.",
        "3. When you are satisfied, edit the fragment's frontmatter: `reviewed_by_human: true`, "
        "`reviewer`, `reviewed_at` (YYYY-MM-DD), and, if you like, `review_notes` or a corrected `code_health`.",
        "4. Re-run `frag.py fragment` (in the fragment-skill `scripts/` folder) to refresh these pages. "
        "It also picks up code changes: changed snippets are marked ⚠ stale and their "
        "`reviewed_by_human` goes back to `false`.",
        "",
        "Each snippet has a hash such as `frag:3f9a1c2e` under its code block, and the same hash "
        "sits in a comment right above that code in the source. Search for it to jump between code "
        "and review notes (`frag.py find 3f9a1c2e`).",
    ]
    return "\n".join([
        "<!-- frag:readme root -->",
        f"# Code review map: `{project}`", "",
        "<!-- frag:description -->", description, "<!-- /frag:description -->", "",
        "<!-- frag:index -->", "\n".join(out), "<!-- /frag:index -->", "",
    ])

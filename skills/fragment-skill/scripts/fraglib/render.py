"""Turn chunked files into fragment pages and READMEs, carrying over what people wrote."""

from __future__ import annotations

import posixpath
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .chunker import Unit
from .deps import Graph
from .indexes import DirEntry, FileRecord, FragRecord, dir_readme, file_readme, root_readme
from .mdfile import (
    AUTO, DESCRIPTION_TODO, DIR_TODO, FILE_TODO, INTRO_TODO, NOTES_TODO, PLAIN_NOTES_TODO, ROOT_TODO,
    BlockView, ensure_keys, has_todo, relink, render_fragment, skeleton_frontmatter,
)
from .store import Store
from .textutil import plural, rel_url, sha
from .yamlish import FrontMatter


def page_names(units: list[Unit]) -> list[str]:
    """``01-imports.md``, ``02-Server.md``, ``03a-run.md``, ``03b-run.md`` ..."""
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


@dataclass
class Placed:
    """Where a block ended up, and what to call it in links."""

    md: str          # page that holds the block, relative to the output folder
    rel: str         # source file
    kind: str
    label: str       # markdown: `load()`, `Config`, or "imports"
    named: bool      # False for module-level code: links then show the name that is used


class Site:
    """Renders all pages of one run."""

    def __init__(self, root: Path, out: Path, works: list, store: Store, graph: Graph, graph_page: str | None = None):
        self.root, self.out = root, out
        self.works, self.store, self.graph, self.graph_page = works, store, graph, graph_page
        self.outputs: dict[str, str] = {}
        self.records: dict[str, FileRecord] = {}
        self.stats = {"new": 0, "stale": 0, "reset_reviews": 0}
        self.placed: dict[str, Placed] = {}
        for w in works:
            for unit, name in zip(w.units, w.md_names):
                for b in unit.blocks:
                    label = b.label.split(" — ")[0]
                    self.placed[b.id] = Placed(f"{w.rel}/{name}", w.rel, b.kind, label, bool(b.symbol))
        self.used_by = self._used_by()

    def _used_by(self) -> dict[str, list[str]]:
        users: dict[str, list[str]] = defaultdict(list)
        for src, targets in self.graph.uses.items():
            for tid in dict.fromkeys(t for t, _name in targets):
                users[tid].append(src)
        # An import line only matters when nothing else in that file uses the name (a re-export).
        for tid, sources in users.items():
            busy = {self.placed[s].rel for s in sources if s in self.placed and self.placed[s].kind != "imports"}
            users[tid] = [s for s in sources if s in self.placed and not (
                self.placed[s].kind == "imports" and self.placed[s].rel in busy)]
        return users

    def render(self, skipped: list[str]) -> None:
        for w in self.works:
            self.records[w.rel] = FileRecord(w.rel, w.lang.name, w.n_lines, annotation=w.ann.status)
            for ui, unit in enumerate(w.units):
                self._page(w, unit, ui)
        self._readmes(skipped)

    # --------------------------------------------------------------- links

    def _source_url(self, rel: str, from_md: str) -> str:
        return rel_url(f"{self.root.as_posix()}/{rel}", posixpath.dirname(f"{self.out.as_posix()}/{from_md}"))

    def _block_url(self, bid: str, from_md: str) -> str | None:
        p = self.placed.get(bid)
        if p is None:
            return None
        page = "" if p.md == from_md else rel_url(p.md, posixpath.dirname(from_md))
        return f"{page}#frag-{bid}"

    def _prose(self, text: str, from_md: str) -> str:
        return relink(text, lambda bid: self._block_url(bid, from_md))

    def _file_links(self, rels, from_md: str) -> list[str]:
        """Links to file overviews; to the folder when many files of it are meant."""
        by_dir: dict[str, list[str]] = defaultdict(list)
        for rel in sorted(rels):
            by_dir[posixpath.dirname(rel)].append(rel)
        here = posixpath.dirname(from_md)
        out = []
        for folder, files in by_dir.items():
            if len(files) > 3 and folder:
                out.append(f"[`{folder}/`]({rel_url(f'{folder}/README.md', here)})")
            else:
                out += [f"[`{r}`]({rel_url(f'{r}/README.md', here)})" for r in files]
        return out

    # --------------------------------------------------------------- pages

    def _block_view(self, w, unit: Unit, b, md: str) -> BlockView:
        old = self.store.blocks.get(b.id)
        needs_intro = len(unit.blocks) > 1 and b.kind != "imports"
        notes_todo = PLAIN_NOTES_TODO if b.kind == "imports" else NOTES_TODO
        intro = old.block.intro if old and old.block.intro is not None else ""
        if has_todo(intro):
            intro = INTRO_TODO if needs_intro else ""
        notes = old.block.notes if old and not has_todo(old.block.notes) else ""
        if old and notes == "" and old.block.notes and has_todo(old.block.notes) \
                and old.block.notes not in (NOTES_TODO, PLAIN_NOTES_TODO):
            notes = old.block.notes                       # half written: keep what is there
        merged = [self.store.blocks[i].block.notes for i in b.absorbed
                  if i in self.store.blocks and not has_todo(self.store.blocks[i].block.notes)]
        notes = "\n\n".join([n for n in (notes, *merged) if n]) or notes_todo

        described = not (has_todo(intro) and has_todo(notes))
        noted = b.sha
        if old and described:
            noted = (old.block.noted or old.block.sha) if old.stale else (old.block.sha or b.sha)
        if merged:
            noted = "0" * len(b.sha)                      # written for smaller blocks
        uses: dict[str, None] = {}
        for tid, name in self.graph.uses.get(b.id, ()):
            p = self.placed.get(tid)
            if p is not None:
                uses[f"[{p.label if p.named else f'`{name}`'}]({self._block_url(tid, md)})"] = None
        ext = self.graph.externals.get(b.id, [])
        bits = [f"`frag:{b.id}`", f"L{b.first_line}–{b.last_line}"]
        if uses:
            shown = list(uses)
            bits.append("uses " + ", ".join(shown[:8]) + (f" +{len(shown) - 8} more" if len(shown) > 8 else ""))
        if ext:
            bits.append("external " + ", ".join(f"`{e}`" for e in ext[:6]))
        if b.id not in w.ann.placed:
            bits.append("*marker not in source*")
        return BlockView(b.id, b.label, self._prose(intro, md), self._prose(notes, md), b.code, w.lang.fence,
                         b.sha, noted, noted != b.sha, "<sub>" + " · ".join(bits) + "</sub>")

    def _links(self, w, unit: Unit, md: str) -> str:
        own = {b.id for b in unit.blocks}
        first, last = unit.blocks[0].first_line, unit.blocks[-1].last_line
        lines = [f"**Source:** [`{w.rel}` L{first}–{last}]({self._source_url(w.rel, md)}#L{first}-L{last}) · "
                 f"**File overview:** [{w.rel.split('/')[-1]}](README.md)", ""]

        def grouped(pairs) -> list[str]:
            """One bullet per page: ``[`a()`, `b()`](page#first) · `file` ``."""
            pages: dict[str, tuple[str, dict[str, None]]] = {}
            for bid, label in pairs:
                pages.setdefault(self.placed[bid].md, (bid, {}))[1][label] = None
            out = []
            for page, (bid, labels) in pages.items():
                shown = ", ".join(list(labels)[:5]) + (" …" if len(labels) > 5 else "")
                where = "" if self.placed[bid].rel == w.rel else f" · `{self.placed[bid].rel}`"
                out.append(f"- [{shown}]({self._block_url(bid, md)}){where}")
            return out

        deps, users = [], []
        for b in unit.blocks:
            for tid, name in self.graph.uses.get(b.id, ()):
                if tid in self.placed and tid not in own:
                    p = self.placed[tid]
                    deps.append((tid, p.label if p.named else f"`{name}`"))
            users += [(sid, self.placed[sid].label) for sid in self.used_by.get(b.id, ()) if sid not in own]
        depends = grouped(deps)
        importer = next((u for u in w.units if any(b.kind == "imports" for b in u.blocks)), None)
        if unit is importer:   # imports that are not tied to a name: whole modules, side effects
            named = {self.placed[tid].rel for tid, _ in deps}
            depends += [f"- {link}" for link in self._file_links(
                {r for r in self.graph.file_uses.get(w.rel, ()) if r not in named}, md)]
        lines += ["**Depends on:**", *depends, ""] if depends else \
            ["**Depends on:** nothing else in this project.", ""]
        if users:
            lines += ["**Used by:**", *grouped(users), ""]
        elif unit.kind != "imports":
            lines += ["**Used by:** nothing found in this project (an entry point, test, "
                      "public API, or called dynamically).", ""]
        externals = sorted({e for b in unit.blocks for e in self.graph.externals.get(b.id, ())})
        if externals:
            lines += ["**External packages:** " + ", ".join(f"`{e}`" for e in externals), ""]
        return "\n".join(lines).rstrip()

    def _page(self, w, unit: Unit, ui: int) -> None:
        names = w.md_names
        md = f"{w.rel}/{names[ui]}"
        ids = [b.id for b in unit.blocks]
        old_doc = self.store.doc_for(ids)
        views = [self._block_view(w, unit, b, md) for b in unit.blocks]
        stale = any(v.stale for v in views)
        self.stats["stale"] += stale

        # frontmatter (a copy: one old page may feed several new ones after a split)
        content_hash = sha("".join(b.sha for b in unit.blocks))
        if old_doc is not None and old_doc.fm is not None:
            fm = FrontMatter.parse(old_doc.fm.text())
            ensure_keys(fm)
            if old_doc.fm.get("content_hash") != content_hash and fm.get("reviewed_by_human") is True:
                fm.set("reviewed_by_human", False)
                self.stats["reset_reviews"] += 1
        else:
            fm = skeleton_frontmatter()
            self.stats["new"] += 1
        first, last = unit.blocks[0].first_line, unit.blocks[-1].last_line
        for key, value in {
            "stale": stale, "id": ids[0], "source": w.rel, "lines": f"{first}-{last}",
            "language": w.lang.name, "kind": unit.kind, "symbols": unit.symbols, "blocks": ids,
            "part": f"{unit.part[0]}/{unit.part[1]}" if unit.part else "1/1", "content_hash": content_hash,
        }.items():
            fm.set(key, value)
        description = old_doc.description if old_doc is not None and old_doc.description else DESCRIPTION_TODO
        description = self._prose(description, md)

        nav = [f"[← {names[ui - 1][:-3]}]({quote(names[ui - 1])})"] if ui else []
        nav.append(f"[↑ {w.rel.split('/')[-1]} overview](README.md)")
        if ui + 1 < len(names):
            nav.append(f"[{names[ui + 1][:-3]} →]({quote(names[ui + 1])})")
        self.outputs[md] = render_fragment(fm, unit.title, description, self._links(w, unit, md), views,
                                           "---\n" + " · ".join(nav))
        summary, health, risk = fm.get("summary"), fm.get("code_health"), fm.get("risk")
        self.records[w.rel].fragments.append(FragRecord(
            link=md, rel=w.rel, title=unit.label, kind=unit.kind, lines=f"{first}–{last}",
            health=health if isinstance(health, int) and not isinstance(health, bool) else None,
            risk=risk if isinstance(risk, str) else None,
            reviewed=fm.get("reviewed_by_human") is True, stale=stale,
            summary=summary if isinstance(summary, str) else None,
            described=bool(summary) and not has_todo(description) and not any(has_todo(v.notes) for v in views),
        ))

    # -------------------------------------------------------------- README

    def _description(self, key: tuple[str, str], md: str, default: str) -> str:
        written = self.store.readmes.get(key)
        return self._prose(default if not written or written in (FILE_TODO, DIR_TODO, ROOT_TODO) else written, md)

    def _readmes(self, skipped: list[str]) -> None:
        tracked = {w.rel for w in self.works}
        imported_by: dict[str, set[str]] = defaultdict(set)
        for rel, targets in self.graph.file_uses.items():
            for t in targets:
                imported_by[t].add(rel)
        for w in self.works:
            rec, md = self.records[w.rel], f"{w.rel}/README.md"
            default = FILE_TODO
            if len(rec.fragments) == 1:
                only = rec.fragments[0]
                default = f"{AUTO}\nThis file has a single page: [{only.title}]({rel_url(only.link, w.rel)})."
            self.outputs[md] = file_readme(
                rec, self._source_url(w.rel, md), self._description(("file", w.rel), md, default),
                self._file_links(set(self.graph.file_uses.get(w.rel, ())) & tracked, md),
                self._file_links(imported_by.get(w.rel, set()) & tracked, md),
                sorted(self.graph.file_externals.get(w.rel, ())))

        children: dict[str, set[str]] = defaultdict(set)
        for rel in tracked:
            parts = rel.split("/")
            for i in range(len(parts)):
                children["/".join(parts[:i])].add("/".join(parts[:i + 1]))

        def under(path: str) -> list[FragRecord]:
            return [f for r, rec in self.records.items() if r == path or r.startswith(path + "/")
                    for f in rec.fragments]

        def order(path: str):
            return (path in tracked, path.lower())

        def shown(path: str) -> str:
            return path.split("/")[-1] + ("" if path in tracked else "/")

        for d, kids in children.items():
            if not d:
                continue
            entries = [DirEntry(shown(c), rel_url(f"{c}/README.md", d), c not in tracked, under(c))
                       for c in sorted(kids, key=order)]
            default = DIR_TODO
            if len(entries) == 1:
                default = f"{AUTO}\nThis folder only contains [`{entries[0].name}`]({entries[0].link})."
            md = f"{d}/README.md"
            self.outputs[md] = dir_readme(d, self._description(("dir", d), md, default), entries)

        tree: list[str] = []

        def walk(d: str, depth: int) -> None:
            for c in sorted(children.get(d, ()), key=order):
                frags = under(c)
                tree.append(f"{'  ' * depth}- [`{shown(c)}`]({quote(c + '/README.md')}) · "
                            f"{plural(len(frags), 'fragment')}, {sum(f.reviewed for f in frags)} reviewed")
                if c not in tracked:
                    walk(c, depth + 1)

        walk("", 0)
        self.outputs["README.md"] = root_readme(
            self.root.name, self._description(("root", ""), "README.md", ROOT_TODO),
            [f for rec in self.records.values() for f in rec.fragments], tree, skipped, self.graph_page)

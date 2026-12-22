"""What earlier runs left behind, and which old hash belongs to which block now."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .markers import first_code_row, new_id
from .mdfile import AUTO, ParsedBlock, ParsedDoc, has_todo, parse_doc


@dataclass
class OldBlock:
    block: ParsedBlock
    rel: str            # the source file its page was made from
    stale: bool         # its page was marked stale and not updated since

    @property
    def described(self) -> bool:
        return not (has_todo(self.block.intro) and has_todo(self.block.notes))


@dataclass
class Store:
    docs: dict[str, ParsedDoc] = field(default_factory=dict)     # out-relative path -> doc
    by_primary: dict[str, str] = field(default_factory=dict)     # page id -> doc path
    by_block: dict[str, str] = field(default_factory=dict)       # block id -> doc path
    blocks: dict[str, OldBlock] = field(default_factory=dict)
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
                if doc.description is not None and not doc.description.startswith(AUTO):
                    st.readmes[doc.readme] = doc.description
                continue
            st.docs[rel] = doc
            stale = doc.fm is not None and doc.fm.get("stale") is True
            source = str(doc.fm.get("source") or "") if doc.fm else ""
            primary = doc.fm.get("id") if doc.fm else None
            if isinstance(primary, str):
                st.by_primary.setdefault(primary, rel)
            for bid, block in doc.blocks.items():
                st.by_block.setdefault(bid, rel)
                st.blocks.setdefault(bid, OldBlock(block, source, stale))
        return st

    def doc_for(self, ids: list[str]) -> ParsedDoc | None:
        """The old page for a new one: same id, else the page most of its blocks were on."""
        if ids and ids[0] in self.by_primary:
            return self.docs[self.by_primary[ids[0]]]
        counts: dict[str, int] = defaultdict(int)
        for bid in ids:
            if bid in self.by_block:
                counts[self.by_block[bid]] += 1
        return self.docs[max(counts, key=lambda r: counts[r])] if counts else None


def assign_ids(works: list, store: Store) -> list[OldBlock]:
    """Give every block its hash back, or a new one. Returns old blocks with notes
    whose code is gone.

    1. The marker above the block (or inside it, when blocks were merged). If a
       marker shows up twice, code was copied: the place that looks most like the
       old page keeps the hash.
    2. No marker (``--no-annotate``, ``strip``, or a rewrite that dropped the
       comment): the old block of the same file with the same code, then with the
       same name, then the same code in another file (it was moved).
    3. A new hash.
    """
    blocks = [(w, b) for w in works for u in w.units for b in u.blocks]
    lead: dict[int, list[str]] = defaultdict(list)
    inner: dict[int, list[str]] = defaultdict(list)
    where: dict[str, list] = defaultdict(list)
    for w, b in blocks:
        code_row = first_code_row(w.scan.clean_lines, b.start, b.end, w.chunker.comment_rows)
        for row in range(b.start, b.end + 1):
            for frag_id in w.scan.before.get(row, ()):
                (lead if row <= code_row else inner)[id(b)].append(frag_id)
                where[frag_id].append((w, b))

    def likeness(frag_id: str, w, b) -> tuple[bool, bool, bool]:
        old = store.blocks.get(frag_id)
        if old is None:
            return (False, False, False)
        return (old.rel == w.rel, old.block.sha == b.sha, old.block.label == b.label)

    owner = {i: max(places, key=lambda p: likeness(i, *p))[1] for i, places in where.items()}
    taken: set[str] = set()
    for w, b in blocks:
        above = [i for i in lead[id(b)] if owner[i] is b]
        inside = list(dict.fromkeys(i for i in inner[id(b)] if owner[i] is b))
        if above:   # a marker whose own code was deleted may sit on top: the nearest one wins
            b.id = max(enumerate(above), key=lambda p: (likeness(p[1], w, b)[1:], p[0]))[1]
        elif inside:
            b.id = inside.pop(0)
        b.absorbed = [i for i in inside if i != b.id]
        taken.update([b.id, *b.absorbed] if b.id else b.absorbed)

    free = {i: old for i, old in store.blocks.items() if i not in where}

    def recover(old_key, new_key) -> None:
        pool: dict = defaultdict(list)
        for i, old in free.items():
            pool[old_key(old)].append(i)
        for w, b in blocks:
            key = None if b.id else new_key(w, b)
            if key is not None and pool.get(key):
                b.id = pool[key].pop(0)
                taken.add(b.id)
                del free[b.id]

    recover(lambda o: (o.rel, o.block.sha), lambda w, b: (w.rel, b.sha))
    recover(lambda o: (o.rel, o.block.label),
            lambda w, b: (w.rel, b.label) if "`" in b.label or b.kind == "imports" else None)
    recover(lambda o: o.block.sha, lambda w, b: b.sha if b.code.count("\n") >= 2 else None)

    used = set(where) | set(store.blocks) | taken
    for w, b in blocks:
        if not b.id:
            b.id = new_id(f"{w.rel}\0{b.key}\0{b.code}", used)
            used.add(b.id)
    return [old for i, old in store.blocks.items() if i not in taken and old.described]

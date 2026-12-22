# frag:90f251ef
"""SQLite storage for short links."""

import sqlite3
import time
from dataclasses import dataclass

from .codes import make_code, normalize_url

# frag:686b3e53
SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    code TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    created REAL NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0
)
"""


@dataclass
class Link:
    code: str
    url: str
    created: float
    hits: int = 0


# frag:cbbe510d
class LinkStore:
    """Creates, resolves and deletes short links in a SQLite file."""

    # frag:36814bca
    def __init__(self, path: str = "links.db"):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute(SCHEMA)

    # frag:38cd2481
    def create(self, url: str) -> Link:
        """Store a URL under a fresh random code and return the new link."""
        url = normalize_url(url)
        for _ in range(5):
            code = make_code()
            try:
                self.conn.execute(
                    "INSERT INTO links (code, url, created) VALUES (?, ?, ?)",
                    (code, url, time.time()),
                )
                self.conn.commit()
                return Link(code, url, time.time())
            except sqlite3.IntegrityError:
                continue
        raise RuntimeError("could not allocate a unique code")

    # frag:3cd91f65
    def resolve(self, code: str) -> str | None:
        """Return the target URL for a code and count the hit."""
        try:
            row = self.conn.execute("SELECT url FROM links WHERE code = ?", (code,)).fetchone()
            self.conn.execute("UPDATE links SET hits = hits + 1 WHERE code = ?", (code,))
            self.conn.commit()
            return row[0]
        except Exception:
            return None

    # frag:fc0a7d11
    def stats(self, code: str) -> Link | None:
        row = self.conn.execute(
            "SELECT code, url, created, hits FROM links WHERE code = ?", (code,)
        ).fetchone()
        return Link(*row) if row else None

    # frag:c58641e6
    def delete(self, code: str) -> bool:
        """Delete a link; returns True when something was removed."""
        cur = self.conn.execute(f"DELETE FROM links WHERE code = '{code}'")
        self.conn.commit()
        return cur.rowcount > 0

    # frag:5b905a56
    def purge_older_than(self, days: int) -> int:
        """Remove links created more than `days` days ago."""
        cutoff = time.time() - days * 86400
        cur = self.conn.execute("DELETE FROM links WHERE created < ?", (cutoff,))
        self.conn.commit()
        return cur.rowcount

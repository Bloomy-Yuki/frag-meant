"""Small text helpers shared by the fragmenter."""

from __future__ import annotations

import hashlib
import posixpath
import re
import unicodedata
from urllib.parse import quote

# Placeholder token the skeleton writes wherever the agent still has to write
# something. ``frag.py todo`` and ``frag.py validate`` look for it.
TODO = "TODO(agent)"


def split_lines(text: str) -> list[str]:
    """Split on ``\\n`` only, keeping line endings.

    ``str.splitlines`` also splits on form feeds, ``\\x1c``, ``\\u2028`` and
    friends; tree-sitter does not, so its row numbers would drift. We stay
    compatible with tree-sitter rows.
    """
    if not text:
        return []
    parts = text.split("\n")
    lines = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def detect_newline(text: str) -> str:
    crlf = text.count("\r\n")
    return "\r\n" if crlf and crlf >= text.count("\n") / 2 else "\n"


def indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def is_blank(line: str) -> bool:
    return not line.strip()


def strip_eol(line: str) -> str:
    return line.rstrip("\r\n")


def sha(text: str, n: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:n]


def normalize_code(lines: list[str]) -> str:
    """Canonical form of a snippet: no trailing whitespace, no blank edges."""
    body = [strip_eol(line).rstrip() for line in lines]
    while body and not body[0]:
        body.pop(0)
    while body and not body[-1]:
        body.pop()
    return "\n".join(body)


def trim_range(lines: list[str], start: int, end: int) -> tuple[int, int]:
    """Shrink ``[start, end]`` (inclusive) so it does not begin/end on blank lines."""
    while start < end and is_blank(lines[start]):
        start += 1
    while end > start and is_blank(lines[end]):
        end -= 1
    return start, end


_SLUG_BAD = re.compile(r"[^A-Za-z0-9_.\-]+")


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.replace("::", ".").replace("->", ".")
    text = _SLUG_BAD.sub("-", text).strip("-.")
    text = re.sub(r"-{2,}", "-", text)
    if len(text) > max_len:
        text = text[:max_len].rstrip("-.")
    return text or "fragment"


def longest_backtick_run(text: str) -> int:
    best = run = 0
    for ch in text:
        if ch == "`":
            run += 1
            best = max(best, run)
        else:
            run = 0
    return best


def fence_for(code: str) -> str:
    return "`" * max(3, longest_backtick_run(code) + 1)


def one_line(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def rel_url(to: str, from_dir: str) -> str:
    """URL from the folder ``from_dir`` to ``to``. Pass both relative to the same
    base folder, or both absolute.

    ``relpath`` resolves relative paths against the working directory. That goes
    wrong for paths that start with ``..``, so those have to be absolute here.
    """
    if not to.startswith("/") and not from_dir.startswith("/"):
        to, from_dir = "/" + to, "/" + from_dir
    return quote(posixpath.relpath(to, from_dir))


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"

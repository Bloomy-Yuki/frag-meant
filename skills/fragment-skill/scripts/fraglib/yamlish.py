"""A small, predictable reader/writer for fragment frontmatter.

Fragment frontmatter is a flat mapping. This module understands the subset of
YAML that such a mapping needs:

* ``key: value`` with plain, ``'single'`` or ``"double"`` quoted scalars
* ``null`` / ``~`` / empty, ``true`` / ``false``, integers and floats
* flow lists ``[a, "b, c"]`` (may continue over several lines)
* block lists (``- item``), optionally indented, items may wrap
* block scalars (``|`` and ``>``, with ``-`` / ``+`` chomping)
* full-line ``#`` comments and trailing `` # comments`` after plain values

Nested mappings, anchors and tags are not supported. Values that cannot be
parsed are kept as raw strings, so nothing is lost silently.

Updates rewrite only the lines of the keys being changed. Everything else
the agent or the reviewer wrote (formatting, comments, key order) stays
byte-for-byte the same.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_\-]*)[ \t]*:(?:[ \t]+(.*?))?[ \t]*$")
_INT_RE = re.compile(r"^[-+]?\d+$")
_FLOAT_RE = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?$")
_NULLS = {"", "~", "null", "Null", "NULL"}


@dataclass
class Entry:
    key: str
    value: object
    start: int          # first line index (within the frontmatter lines)
    end: int            # last line index, inclusive
    raw: str = ""       # the value text as written (first line)


@dataclass
class FrontMatter:
    lines: list[str] = field(default_factory=list)  # without the --- fences, no newlines
    entries: dict[str, Entry] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    # -------------------------------------------------------------- reading

    @classmethod
    def parse(cls, text: str) -> "FrontMatter":
        fm = cls(lines=text.split("\n") if text else [])
        fm._index()
        return fm

    def _index(self) -> None:
        self.entries.clear()
        self.errors.clear()
        lines = self.lines
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.strip() or line.lstrip().startswith("#"):
                i += 1
                continue
            m = _KEY_RE.match(line)
            if not m or line[:1].isspace():
                self.errors.append(f"line {i + 1}: cannot read {line.strip()[:40]!r}")
                i += 1
                continue
            key, rest = m.group(1), (m.group(2) or "")
            start = i
            value, i = self._value(rest, i)
            if key in self.entries:
                self.errors.append(f"duplicate key {key!r}")
            self.entries[key] = Entry(key, value, start, i - 1, rest)

    def _continuation(self, i: int) -> int:
        """Index just past the lines that belong to the value started on ``i``."""
        j = i + 1
        while j < len(self.lines):
            line = self.lines[j]
            if line.strip() and not line[:1].isspace() and not line.startswith("-"):
                break
            if line.startswith("-") and not line.startswith("- ") and line.strip() != "-":
                break
            j += 1
        # trailing blank lines are not part of the value
        while j - 1 > i and not self.lines[j - 1].strip():
            j -= 1
        return j

    def _value(self, rest: str, i: int):
        rest_s = _strip_comment(rest)
        if rest_s.startswith("[") and not _balanced(rest_s):
            buf, j = rest_s, i + 1
            while j < len(self.lines) and not _balanced(buf):
                buf += " " + _strip_comment(self.lines[j].strip())
                j += 1
            return _flow_list(buf), j
        if rest_s.startswith("[") and rest_s.endswith("]"):
            return _flow_list(rest_s), i + 1
        if re.match(r"^[|>][-+]?\d*$", rest_s):
            j = self._continuation(i)
            return _block_scalar(rest_s, self.lines[i + 1:j]), j
        if rest_s == "":
            j = self._continuation(i)
            body = self.lines[i + 1:j]
            content = [line.strip() for line in body if line.strip() and not line.strip().startswith("#")]
            if not content:
                return None, i + 1
            if any(c == "-" or c.startswith("- ") for c in content):
                return _block_list(body), j
            return " ".join(content), j  # a plain scalar wrapped onto the next lines
        if rest_s[:1] in ("'", '"') and not _closed_quote(rest_s):
            buf, j = rest_s, i + 1
            while j < len(self.lines) and not _closed_quote(buf):
                buf += " " + self.lines[j].strip()
                j += 1
            return _scalar(buf), j
        # Plain scalars may wrap onto more-indented lines.
        j = i + 1
        extra = []
        while j < len(self.lines) and self.lines[j][:1].isspace() and self.lines[j].strip():
            extra.append(self.lines[j].strip())
            j += 1
        if extra:
            return " ".join([rest_s] + extra), j
        return _scalar(rest_s), i + 1

    def get(self, key: str, default=None):
        entry = self.entries.get(key)
        return default if entry is None else entry.value

    def has(self, key: str) -> bool:
        return key in self.entries

    # -------------------------------------------------------------- writing

    def set(self, key: str, value, after: str | None = None) -> None:
        """Set ``key`` to ``value``, rewriting only that key's lines."""
        new = emit(key, value)
        entry = self.entries.get(key)
        if entry is not None:
            if self.lines[entry.start:entry.end + 1] == new:
                return
            self.lines[entry.start:entry.end + 1] = new
        else:
            pos = len(self.lines)
            if after and after in self.entries:
                pos = self.entries[after].end + 1
            self.lines[pos:pos] = new
        self._index()

    def text(self) -> str:
        return "\n".join(self.lines)


def _strip_comment(text: str) -> str:
    text = text.strip()
    if not text or text[0] in ("'", '"'):
        q = text[:1]
        if q and _closed_quote(text):
            end = _quote_end(text)
            tail = text[end + 1:]
            if tail.strip().startswith("#"):
                return text[: end + 1]
        return text
    if text.startswith("["):
        return text
    m = re.search(r"\s#", text)
    return text[: m.start()].rstrip() if m else text


def _quote_end(text: str) -> int:
    q = text[0]
    i = 1
    while i < len(text):
        if q == '"' and text[i] == "\\":
            i += 2
            continue
        if text[i] == q:
            if q == "'" and i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            return i
        i += 1
    return -1


def _closed_quote(text: str) -> bool:
    return bool(text) and text[0] in ("'", '"') and _quote_end(text) > 0


def _opens_quote(before: str) -> bool:
    """Quotes only count at the start of an item: ``[don't, foo']`` has none."""
    return before.rstrip()[-1:] in ("", "[", ",")


def _balanced(text: str) -> bool:
    depth, quote, i = 0, "", 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in ("'", '"') and _opens_quote(text[:i]):
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        i += 1
    return depth <= 0


def _scalar(text: str):
    text = _strip_comment(text)
    if text in _NULLS:
        return None
    if text[:1] == '"' and _closed_quote(text):
        body = text[: _quote_end(text) + 1]
        try:
            return json.loads(body)
        except ValueError:
            return body[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if text[:1] == "'" and _closed_quote(text):
        return text[1:_quote_end(text)].replace("''", "'")
    low = text.lower()
    if low in ("true", "false"):
        return low == "true"
    if _INT_RE.match(text):
        try:
            return int(text)
        except ValueError:
            return text
    if _FLOAT_RE.match(text) and any(c in text for c in ".eE"):
        try:
            return float(text)
        except ValueError:
            return text
    return text


def _split_flow(body: str) -> list[str]:
    items, cur, quote, depth, i = [], "", "", 0, 0
    while i < len(body):
        ch = body[i]
        if quote:
            cur += ch
            if ch == "\\" and quote == '"' and i + 1 < len(body):
                cur += body[i + 1]
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in ("'", '"') and not cur.strip():
            quote = ch
            cur += ch
        elif ch in "[{":
            depth += 1
            cur += ch
        elif ch in "]}":
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    if cur.strip():
        items.append(cur)
    return [it.strip() for it in items if it.strip()]


def _flow_list(text: str) -> list:
    text = text.strip()
    if not (text.startswith("[") and text.endswith("]")):
        return [text]
    return [_scalar(item) for item in _split_flow(text[1:-1])]


def _block_list(lines: list[str]) -> list:
    items: list[str] = []
    cur: list[str] | None = None
    for line in lines:
        if not line.strip() or line.strip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") or stripped == "-":
            if cur is not None:
                items.append(" ".join(cur))
            cur = [stripped[2:].strip()] if stripped != "-" else [""]
        elif cur is not None:
            cur.append(stripped)  # the previous item wraps onto this line
        else:
            items.append(stripped)  # stray text before the first "- ": keep it
    if cur is not None:
        items.append(" ".join(cur))
    return [_scalar(item) for item in items]


def _block_scalar(header: str, lines: list[str]) -> str:
    folded = header.startswith(">")
    chomp = "-" if "-" in header else ("+" if "+" in header else "")
    content = [line for line in lines]
    indent = min((len(line) - len(line.lstrip()) for line in content if line.strip()), default=0)
    body = [line[indent:] if len(line) >= indent else "" for line in content]
    if folded:
        text, para = [], []
        for line in body:
            if line.strip():
                para.append(line.strip())
            else:
                text.append(" ".join(para))
                para = []
        text.append(" ".join(para))
        out = "\n".join(t for t in text)
    else:
        out = "\n".join(body)
    if chomp == "-":
        return out.rstrip("\n")
    if chomp == "+":
        return out + "\n"
    return out.rstrip("\n") + "\n" if out else ""


# ----------------------------------------------------------------- emitting

_PLAIN_BAD_START = set("-?:,[]{}#&*!|>'\"%@`")


def _plain_ok(text: str) -> bool:
    if not text or text != text.strip() or "\n" in text or "\t" in text:
        return False
    if text[0] in _PLAIN_BAD_START or ": " in text or " #" in text or text.endswith(":"):
        return False
    if text in _NULLS or text.lower() in ("true", "false", "yes", "no", "on", "off"):
        return False
    if _INT_RE.match(text) or _FLOAT_RE.match(text):
        return False
    return True


def scalar(value) -> str:
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if _plain_ok(text):
        return text
    return json.dumps(text, ensure_ascii=False)


def emit(key: str, value) -> list[str]:
    if value is None:
        return [f"{key}:"]
    if isinstance(value, (list, tuple)):
        if not value:
            return [f"{key}: []"]
        parts = [json.dumps(v, ensure_ascii=False) if isinstance(v, str) and re.search(r"[,\[\]{}]", v)
                 else scalar(v) for v in value]
        flow = f"{key}: [{', '.join(parts)}]"
        if len(flow) <= 100 and all(len(p) <= 40 for p in parts):
            return [flow]
        return [f"{key}:"] + [f"  - {scalar(v) or chr(34) * 2}" for v in value]
    if isinstance(value, str) and "\n" in value:
        return [f"{key}: |"] + [f"  {line}" if line else "" for line in value.rstrip("\n").split("\n")]
    text = scalar(value)
    return [f"{key}: {text}"] if text else [f"{key}: \"\""]


def problems(fm: FrontMatter, text_keys) -> list[str]:
    """Unquoted text that YAML rejects, or reads differently from what was meant."""
    def bad(item: str, flow: bool = False) -> bool:
        item = item.strip()
        if not item:
            return False
        if item[0] in "'\"":
            end = _quote_end(item)
            tail = item[end + 1:].strip() if end > 0 else "?"
            return bool(tail) and not tail.startswith("#")
        return item[0] in "&*!|>%@`{}[],#" or bool(re.search(r":(?:\s|$)|\s#", item)) \
            or (flow and bool(re.search(r"[\[\]{}]", item)))

    found = []
    for key, entry in fm.entries.items():
        raw = entry.raw.strip()
        if re.match(r"^[|>][-+]?\d*$", raw):
            continue
        if raw.startswith("["):
            body = " ".join([raw, *(line.strip() for line in fm.lines[entry.start + 1:entry.end + 1])])
            hit = any(bad(item, flow=True) for item in _split_flow(body.strip()[1:-1]))
        elif raw:
            hit = bad(raw if key in text_keys else _strip_comment(raw))
        else:
            hit = any(bad(line.strip()[2:]) for line in fm.lines[entry.start + 1:entry.end + 1]
                      if line.strip().startswith("- "))
        if hit:
            found.append(key)
    return found


# ------------------------------------------------------------ document split

def split_document(text: str) -> tuple[str | None, str]:
    """Return ``(frontmatter_text, body)``; frontmatter is None when absent."""
    if not text.startswith("---"):
        return None, text
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return None, text
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1:])
    return None, text

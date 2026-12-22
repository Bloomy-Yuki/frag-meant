"""Thin wrapper around py-tree-sitter and tree-sitter-language-pack.

Only the stable core of the tree-sitter API is used (``Parser``, ``Node``
attributes, ``field_name_for_child``) so grammar-pack upgrades are cheap.
Grammars are downloaded by the pack on first use and cached on disk.
"""

from __future__ import annotations

import re
from functools import lru_cache

INSTALL_HINT = """\
frag.py needs tree-sitter and tree-sitter-language-pack (Python >= 3.11).

  python3 scripts/frag.py doctor --install    # private venv in ~/.cache/frag-meant
  # or
  uv run scripts/frag.py ...                   # uses the inline script metadata
  # or, inside your own virtualenv
  pip install -r scripts/requirements.txt
"""


class MissingDependencies(RuntimeError):
    pass


@lru_cache(maxsize=1)
def tslp_module():
    try:
        import tree_sitter_language_pack as tslp
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise MissingDependencies(INSTALL_HINT) from exc
    return tslp


@lru_cache(maxsize=1)
def ts_module():
    try:
        import tree_sitter
    except ImportError as exc:  # pragma: no cover
        raise MissingDependencies(INSTALL_HINT) from exc
    return tree_sitter


@lru_cache(maxsize=None)
def get_parser(lang: str):
    return ts_module().Parser(tslp_module().get_language(lang))


def parse(lang: str, text: str):
    if lang == "lean":  # the tree-sitter grammar cannot read Lean's extensible syntax
        from . import lean

        return lean.parse(text)
    return get_parser(lang).parse(text.encode("utf-8"))


# --------------------------------------------------------------------------
# Node helpers
# --------------------------------------------------------------------------


def _row(point) -> int:
    return point.row if hasattr(point, "row") else point[0]


def _col(point) -> int:
    return point.column if hasattr(point, "column") else point[1]


def start_row(node) -> int:
    return _row(node.start_point)


def start_col(node) -> int:
    return _col(node.start_point)


def end_row(node) -> int:
    """Last row that holds part of ``node`` (tokens ending in '\\n' spill over)."""
    row, col = _row(node.end_point), _col(node.end_point)
    if col == 0 and row > start_row(node):
        return row - 1
    return row


def end_col(node) -> int:
    return _col(node.end_point)


def node_text(node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", "replace")


_COMMENT_RE = re.compile(r"comment|^haddock$|^pod$", re.I)


def is_comment(node) -> bool:
    return bool(_COMMENT_RE.search(node.type))


def named_kids(node) -> list:
    return [c for c in node.named_children if not is_comment(c)]


def field_children(node) -> list[tuple[str | None, object]]:
    out = []
    for i, child in enumerate(node.children):
        try:
            name = node.field_name_for_child(i)
        except Exception:  # pragma: no cover - very old bindings
            name = None
        out.append((name, child))
    return out


BODY_TYPE_RE = re.compile(
    r"(?:^|_)(?:body|block|declaration_list|field_declaration_list|enum_variant_list|"
    r"template_body|statement_block|compound_statement|do_block|members|"
    r"body_statement|statements|statement_list)$"
)


def find_body(node):
    """The child that holds a definition's members / statements, if any."""
    body = node.child_by_field_name("body")
    if body is not None:
        return body
    for child in node.named_children:
        if BODY_TYPE_RE.search(child.type) and not is_comment(child):
            return child
    return None


def walk(node):
    """Pre-order iterator over all nodes."""
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed(cur.children))


def tree_signature(tree, src: bytes) -> list:
    """Structure + token text of every non-comment node.

    Two trees with equal signatures differ at most in comments and in
    whitespace between tokens (some grammars have newline tokens), which is
    exactly what inserting or removing a marker comment may change. Text between
    child nodes is included (minus whitespace) so an insertion inside a token
    without inner nodes, e.g. a raw string, is still caught.
    """
    def counts(node) -> bool:
        return not is_comment(node) and bool(node.children or src[node.start_byte:node.end_byte].strip())

    out: list = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        kids = [c for c in node.children if counts(c)]
        if not node.children:
            out.append((node.type, src[node.start_byte:node.end_byte]))
            continue
        gaps = bytearray()
        pos = node.start_byte
        for child in node.children:
            gaps += src[pos:child.start_byte]
            pos = child.end_byte
        gaps += src[pos:node.end_byte]
        out.append((node.type, len(kids), b"".join(gaps.split())))
        stack.extend(reversed(kids))
    return out

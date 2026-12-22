"""Which files we fragment, and how to write a ``frag:<id>`` comment in each.

Every language here must exist in tree-sitter-language-pack (the ``name`` is
the pack's grammar name), except Lean, which has its own parser (``lean.py``). ``default=False`` marks markup, styling and data
formats: they are only fragmented when asked for (``--all-langs`` or
``--langs``).
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Lang:
    name: str                  # tree-sitter-language-pack grammar name
    fence: str                 # markdown fence info string
    comment: str               # comment opener used for markers
    comment_close: str = ""    # closer for block-only comment syntaxes
    tight: bool = False        # "//frag:id" instead of "// frag:id" (Go directives)
    doc_comments: bool = False  # plain comments above a definition are its documentation
    aligned: bool = False      # the formatter lines up neighbouring lines (gofmt); keep them together
    package_scope: bool = False  # files in one folder see each other's names
    implicit_this: bool = False  # bare method names inside a class mean self.m
    default: bool = True
    family: str = ""           # languages that can import each other
    max_bytes: int = 1_000_000  # larger files are skipped

    def marker(self, frag_id: str) -> str:
        sep = "" if self.tight else " "
        close = f" {self.comment_close}" if self.comment_close else ""
        return f"{self.comment}{sep}frag:{frag_id}{close}"

    @property
    def fam(self) -> str:
        return self.family or self.name


_L = Lang
_TABLE = [
    _L("python", "python", "#"),
    _L("javascript", "javascript", "//", family="js"),
    _L("typescript", "typescript", "//", family="js"),
    _L("tsx", "tsx", "//", family="js"),
    _L("vue", "vue", "<!--", "-->", family="js"),
    _L("svelte", "svelte", "<!--", "-->", family="js"),
    _L("go", "go", "//", tight=True, doc_comments=True, aligned=True, package_scope=True),
    _L("rust", "rust", "//"),
    _L("java", "java", "//", package_scope=True, implicit_this=True, family="jvm"),
    _L("kotlin", "kotlin", "//", package_scope=True, implicit_this=True, family="jvm"),
    _L("scala", "scala", "//", package_scope=True, implicit_this=True, family="jvm"),
    _L("groovy", "groovy", "//", implicit_this=True, family="jvm"),
    _L("csharp", "csharp", "//", package_scope=True, implicit_this=True),
    # C89 has no // comments, so C gets a block comment.
    _L("c", "c", "/*", "*/", family="c"),
    _L("cpp", "cpp", "//", implicit_this=True, family="c"),
    _L("objc", "objectivec", "//", implicit_this=True, family="c"),
    _L("cuda", "cuda", "//", implicit_this=True, family="c"),
    _L("swift", "swift", "//", package_scope=True, implicit_this=True),
    _L("dart", "dart", "//", implicit_this=True),
    _L("php", "php", "//"),
    _L("ruby", "ruby", "#", doc_comments=True, implicit_this=True),
    _L("bash", "bash", "#", family="sh"),
    _L("zsh", "zsh", "#", family="sh"),
    _L("fish", "fish", "#"),
    _L("powershell", "powershell", "#"),
    _L("lua", "lua", "--"),
    _L("perl", "perl", "#"),
    _L("r", "r", "#"),
    _L("julia", "julia", "#"),
    _L("elixir", "elixir", "#"),
    _L("erlang", "erlang", "%"),
    _L("haskell", "haskell", "--"),
    _L("elm", "elm", "--"),
    # Published proofs are often a single file of several MB.
    _L("lean", "lean4", "--", max_bytes=32_000_000),
    _L("purescript", "purescript", "--"),
    _L("ocaml", "ocaml", "(*", "*)"),
    _L("fsharp", "fsharp", "//"),
    _L("clojure", "clojure", ";;"),
    _L("scheme", "scheme", ";;"),
    _L("racket", "racket", ";;"),
    _L("commonlisp", "lisp", ";;"),
    _L("elisp", "emacs-lisp", ";;"),
    _L("zig", "zig", "//"),
    _L("nim", "nim", "#"),
    _L("crystal", "crystal", "#", doc_comments=True),
    _L("solidity", "solidity", "//"),
    _L("sql", "sql", "--"),
    _L("gdscript", "gdscript", "#"),
    _L("glsl", "glsl", "//"),
    _L("hlsl", "hlsl", "//"),
    _L("wgsl", "wgsl", "//"),
    _L("terraform", "hcl", "#", family="hcl"),
    _L("hcl", "hcl", "#", family="hcl"),
    _L("dockerfile", "dockerfile", "#"),
    _L("make", "makefile", "#"),
    _L("cmake", "cmake", "#"),
    _L("nix", "nix", "#"),
    _L("proto", "protobuf", "//", doc_comments=True),
    _L("gleam", "gleam", "//"),
    _L("v", "v", "//", doc_comments=True),
    _L("odin", "odin", "//", doc_comments=True),
    _L("d", "d", "//"),
    _L("verilog", "verilog", "//"),
    _L("vhdl", "vhdl", "--"),
    _L("matlab", "matlab", "%"),
    _L("fortran", "fortran", "!"),
    _L("ada", "ada", "--"),
    _L("tcl", "tcl", "#"),
    _L("awk", "awk", "#"),
    _L("starlark", "starlark", "#"),
    _L("haxe", "haxe", "//"),
    _L("apex", "apex", "//"),
    # Opt-in: markup, styles and data.
    _L("html", "html", "<!--", "-->", default=False),
    _L("xml", "xml", "<!--", "-->", default=False),
    _L("css", "css", "/*", "*/", default=False),
    _L("scss", "scss", "//", default=False),
    _L("less", "less", "//", default=False),
    _L("yaml", "yaml", "#", default=False),
    _L("toml", "toml", "#", default=False),
    _L("graphql", "graphql", "#", default=False),
]

LANGS: dict[str, Lang] = {lang.name: lang for lang in _TABLE}

# Extensions and file names the pack does not map (or maps unhelpfully).
_EXT = {
    ".mm": "objc", ".cu": "cuda", ".cuh": "cuda", ".sv": "verilog", ".svh": "verilog",
    ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp", ".cxx": "cpp", ".ipp": "cpp",
    ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".mts": "typescript", ".cts": "typescript", ".pyi": "python", ".pyw": "python",
    ".bzl": "starlark", ".star": "starlark", ".tf": "terraform", ".tfvars": "terraform",
    ".gd": "gdscript", ".kts": "kotlin", ".gradle": "groovy", ".rake": "ruby",
    ".gemspec": "ruby", ".psm1": "powershell", ".ps1": "powershell", ".exs": "elixir",
    ".lean": "lean", ".dockerfile": "dockerfile", ".mk": "make", ".cmake": "cmake",
}
_NAMES = {
    "dockerfile": "dockerfile", "containerfile": "dockerfile", "makefile": "make",
    "gnumakefile": "make", "cmakelists.txt": "cmake", "jenkinsfile": "groovy",
    "rakefile": "ruby", "gemfile": "ruby", "vagrantfile": "ruby", "brewfile": "ruby",
    "podfile": "ruby", "fastfile": "ruby", "build": "starlark", "build.bazel": "starlark",
    "workspace": "starlark", "workspace.bazel": "starlark", "tiltfile": "starlark",
}
# Extensions that several languages share: the first pattern found near the top decides.
_SHARED_EXT = {
    ".m": [(r"@interface|@implementation|@protocol|@class|#import|#include", "objc"),
           (r"^\s*(?:function|classdef)\b|^\s*%", "matlab"), (r"\(\*", ""), ("", "objc")],
    ".v": [(r"\bendmodule\b|^\s*`\w|\balways\b|^\s*module\s+\w+\s*[(#;]", "verilog"),
           (r"^\s*(?:Require|Theorem|Lemma|Definition|Inductive|Proof)\b", ""), ("", "v")],
    ".cls": [(r"^\s*[%\\]|^VERSION\s", ""), (r"\b(?:class|interface|enum)\s+\w+", "apex")],
}
_C_SOURCES = {".c"}
_CPP_SOURCES = {".cpp", ".cc", ".cxx", ".c++", ".hpp", ".hh", ".hxx"}
_OBJC_SOURCES = {".m", ".mm"}


def header_language(all_paths: list[str]) -> str:
    """Pick a grammar for ``.h`` files from what else the project contains."""
    exts = {posixpath.splitext(p)[1].lower() for p in all_paths}
    if exts & _OBJC_SOURCES:
        return "objc"
    if exts & _CPP_SOURCES:
        return "cpp"
    return "c"


def detect(path: str, head: str, header_lang: str = "c") -> Lang | None:
    """Return the language for ``path`` or None if we do not fragment it.

    ``head`` is the beginning of the file (used for shebang detection).
    """
    base = os.path.basename(path)
    low = base.lower()
    ext = os.path.splitext(low)[1]
    name: str | None = None
    if low in _NAMES:
        name = _NAMES[low]
    elif low.startswith(("dockerfile.", "containerfile.")):
        name = "dockerfile"
    elif ext == ".h":
        name = header_lang
    elif ext in _SHARED_EXT:
        name = next((lang for pattern, lang in _SHARED_EXT[ext] if re.search(pattern, head, re.M)), "")
    elif ext in _EXT:
        name = _EXT[ext]
    else:
        try:
            from .parsing import tslp_module

            tslp = tslp_module()
            name = tslp.detect_language_from_path(path)
            if name is None and not ext and head.startswith("#!"):
                name = tslp.detect_language_from_content(head)
        except Exception:  # pragma: no cover - detection is best effort
            name = None
    if name == "typescript" and ext == ".tsx":
        name = "tsx"
    return LANGS.get(name or "")

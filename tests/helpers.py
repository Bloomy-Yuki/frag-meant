"""Shared helpers for the frag-meant test-suite."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "skills" / "fragment-skill" / "scripts"
FRAG = SCRIPTS / "frag.py"
sys.path.insert(0, str(SCRIPTS))

try:
    import tree_sitter  # noqa: F401
    import tree_sitter_language_pack  # noqa: F401

    HAVE_DEPS = True
except ImportError:  # pragma: no cover
    HAVE_DEPS = False

needs_deps = unittest.skipUnless(HAVE_DEPS, "tree-sitter / tree-sitter-language-pack not installed")


def write_tree(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")


class ProjectCase(unittest.TestCase):
    """A temporary project folder (not a git repo unless ``git=True``)."""

    git = False

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="frag-test-"))
        self.root = self.tmp / "proj"
        self.root.mkdir()
        if self.git:
            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, files: dict[str, str | bytes]) -> None:
        write_tree(self.root, files)

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def fragment(self, *paths: str, **options):
        from fraglib.pipeline import make_config, run

        cfg = make_config([str(self.root / p) for p in (paths or ("",))], None, str(self.root), options)
        return run(cfg, log=lambda *a: None)

    @property
    def out(self) -> Path:
        return self.root / "fragments"

    def md_files(self, rel: str) -> list[Path]:
        return sorted(p for p in (self.out / rel).glob("*.md") if p.name != "README.md")

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(FRAG), *args], cwd=self.root,
                              capture_output=True, text=True)

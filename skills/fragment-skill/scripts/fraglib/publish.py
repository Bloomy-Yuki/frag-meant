"""``frag.py publish``: put the graph page online with GitHub Pages.

Without ``--push`` it only prepares files, so nothing leaves the computer by accident. With
``--push`` it also commits exactly those files, turns Pages on and pushes. It refuses when
that would publish more than the graph page: a private repository, or other commits that
have not been pushed yet.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .graph import DATA_DIR, PAGE

WORKFLOW = ".github/workflows/frag-graph.yml"
MARK = "# Written by frag-meant (`frag.py publish`)."
_REMOTE_RE = re.compile(r"^(?:https?://(?:[^@/]+@)?|ssh://git@|git@)github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
_BRANCH_RE = re.compile(r"[\w./+-]+")
_FOLDER_RE = re.compile(r"[^'\"\\\n\r\t$`*?\[\]!#]+")


class PublishError(RuntimeError):
    pass


def _run(root: Path, *cmd: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PublishError(f"could not run {cmd[0]}: {exc}") from exc


def _git(root: Path, *args: str) -> str:
    r = _run(root, "git", *args)
    if r.returncode:
        raise PublishError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


@dataclass
class Target:
    root: Path              # top folder of the git repository
    folder: str             # the fragments folder, relative to it
    owner: str
    repo: str
    branch: str             # the branch the site is built from

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def site(self) -> str:
        host = f"{self.owner.lower()}.github.io"
        return f"https://{host}/" if self.repo.lower() == host else f"https://{host}/{self.repo}/"

    @property
    def link_base(self) -> str:
        return f"https://github.com/{self.slug}/blob/{quote(self.branch)}/{quote(self.folder)}".rstrip("/")


def find_target(out: Path) -> Target:
    r = _run(out, "git", "rev-parse", "--show-toplevel")
    if r.returncode:
        raise PublishError(f"{out} is not in a git repository")
    root = Path(r.stdout.strip()).resolve()
    # As git uses it, or as it was written: `insteadOf` settings can turn one into the other.
    urls = [_run(root, "git", *cmd).stdout.strip() for cmd in (("remote", "get-url", "origin"),
                                                             ("config", "--get", "remote.origin.url"))]
    m = next(filter(None, map(_REMOTE_RE.match, urls)), None)
    if not m:
        raise PublishError("the git remote `origin` is not a GitHub repository")
    head = _run(root, "git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    branch = head.stdout.strip().removeprefix("origin/") if head.returncode == 0 else ""
    branch = branch or _run(root, "git", "symbolic-ref", "--short", "HEAD").stdout.strip()
    if not _BRANCH_RE.fullmatch(branch):
        raise PublishError("cannot tell which branch to publish from; check out the main branch first")
    folder = out.resolve().relative_to(root).as_posix()
    if not _FOLDER_RE.fullmatch(folder):
        raise PublishError(f"the path {folder!r} has characters that are not safe in a workflow file")
    return Target(root, "" if folder == "." else folder, m.group(1), m.group(2), branch)


def workflow_text(t: Target) -> str:
    at = f"{t.folder}/" if t.folder else ""
    return f"""{MARK}
# Publishes the 3D graph of the fragment pages at {t.site}
# Only the graph page goes online, not the rest of the repository.
name: graph page

on:
  push:
    branches: ["{t.branch}"]
    paths: ["{at}{PAGE}", "{at}{DATA_DIR}/**", "{WORKFLOW}"]
  workflow_dispatch:

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{{{ steps.deployment.outputs.page_url }}}}
    steps:
      - uses: actions/checkout@v7
        with:
          sparse-checkout: |
            /{at}{PAGE}
            /{at}{DATA_DIR}/
          sparse-checkout-cone-mode: false
      - name: Collect the page (and its data folder, if it has one)
        run: |
          mkdir _site
          cp "{at}{PAGE}" _site/index.html
          if [ -d "{at}{DATA_DIR}" ]; then cp -r "{at}{DATA_DIR}" _site/; fi
      - uses: actions/configure-pages@v6
      - uses: actions/upload-pages-artifact@v5
      - id: deployment
        uses: actions/deploy-pages@v5
"""


def write_workflow(t: Target) -> bool:
    """Returns whether the file changed. Never touches a workflow somebody else wrote."""
    path = t.root / WORKFLOW
    folder = path.parent
    for other in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]) if folder.is_dir() else ():
        text = other.read_text(encoding="utf-8", errors="replace")
        if other == path and text.startswith(MARK):
            continue
        if other == path or "actions/deploy-pages" in text:
            raise PublishError(f"{other.relative_to(t.root).as_posix()} already publishes a site for this repository. "
                               "A repository has only one, so remove that file first or add the graph page to it")
    text = workflow_text(t)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def files(t: Target) -> list[str]:
    at = f"{t.folder}/" if t.folder else ""
    found = [f"{at}{PAGE}", f"{at}{DATA_DIR}", WORKFLOW]
    known = _git(t.root, "ls-files", "--", *found).splitlines()      # also those that were deleted
    return [f for f in found if (t.root / f).exists() or any(k == f or k.startswith(f + "/") for k in known)]


def other_changes(t: Target) -> list[str]:
    """Changed fragment pages: the links on the site lead to the version on GitHub."""
    lines = _git(t.root, "status", "--porcelain", "--", t.folder or ".").splitlines()
    return [line[3:] for line in lines if PAGE not in line and f"{DATA_DIR}/" not in line and WORKFLOW not in line]


def check_push(t: Target, allow_private: bool) -> bool:
    """Everything that can stop ``push``, checked before a file is written.

    Returns whether Pages is already on."""
    if not shutil.which("gh"):
        raise PublishError("--push needs the GitHub command line tool: https://cli.github.com")
    r = _run(t.root, "gh", "api", f"repos/{t.slug}")
    if r.returncode:
        raise PublishError(f"cannot read {t.slug} on GitHub: {(r.stderr or r.stdout).strip()}")
    about = json.loads(r.stdout)
    if about.get("private") and not allow_private:
        raise PublishError(f"{t.slug} is private, but its site would normally be open to everyone: names, paths, "
                           "summaries and links of all pages. Add --allow-private if that is fine. GitHub needs a paid "
                           "plan for it, and the links to the .md files only work for people with access")
    here = _git(t.root, "rev-parse", "--abbrev-ref", "HEAD")
    main = about.get("default_branch") or t.branch      # GitHub only publishes from this one by default
    if here != main or t.branch != main:
        raise PublishError(f"the site is built from {main}, but {here} is checked out")
    _git(t.root, "fetch", "--quiet", "origin", t.branch)
    behind, ahead = _git(t.root, "rev-list", "--left-right", "--count", f"origin/{t.branch}...HEAD").split()
    if ahead != "0":
        raise PublishError(f"{ahead} earlier commit(s) are not pushed yet and would go online too. Push them first")
    if behind != "0":
        raise PublishError(f"origin/{t.branch} has newer commits. Pull them first")
    pages = _run(t.root, "gh", "api", f"repos/{t.slug}/pages")
    if pages.returncode:
        if "404" not in pages.stderr + pages.stdout:
            raise PublishError(f"cannot read the Pages settings: {(pages.stderr or pages.stdout).strip()}")
        return False
    if json.loads(pages.stdout).get("build_type") != "workflow":
        raise PublishError(f"{t.slug} already has a Pages site that is built from a branch, and this would replace it. "
                           "Change Settings > Pages > Source to GitHub Actions if you want that")
    return True


def push(t: Target, pages_on: bool) -> bool:
    """Commit the files of the site, turn Pages on, push. Returns whether there was a commit."""
    paths = files(t)
    _git(t.root, "add", "--", *paths)
    changed = _run(t.root, "git", "diff", "--cached", "--quiet", "--", *paths).returncode != 0
    if not pages_on:
        made = _run(t.root, "gh", "api", "-X", "POST", f"repos/{t.slug}/pages", "-f", "build_type=workflow")
        if made.returncode:
            raise PublishError(f"GitHub did not turn Pages on: {(made.stderr or made.stdout).strip()}")
    if changed:
        _git(t.root, "commit", "--quiet", "-m", "Publish the 3D graph of the fragment pages", "--", *paths)
        _git(t.root, "push", "--quiet", "origin", f"HEAD:{t.branch}")
    return changed

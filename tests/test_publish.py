import json
import os
import subprocess
import sys
import unittest

from helpers import FRAG, ProjectCase, needs_deps

from fraglib import graph, publish

SRC = "def f(x):\n    a = 1\n    b = 2\n    c = 3\n    d = 4\n    e = 5\n    return a\n"

# Stands in for GitHub: answers `gh api` from a file and writes down what was asked.
GH = """#!{python}
import json, sys
state = json.load(open({state!r}))
args = sys.argv[2:]
with open({log!r}, "a") as fh:
    fh.write(" ".join(args) + "\\n")
if args[0] == "-X":
    sys.exit(0)
if args[0].endswith("/pages"):
    if state["pages"] is None:
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{"build_type": state["pages"]}}))
else:
    print(json.dumps({{"private": state["private"], "default_branch": "main"}}))
"""


class RemoteTest(unittest.TestCase):
    def test_github_addresses(self):
        for url in ("https://github.com/me/my.repo.git", "https://github.com/me/my.repo", "git@github.com:me/my.repo.git",
                    "ssh://git@github.com/me/my.repo.git", "https://token@github.com/me/my.repo.git"):
            self.assertEqual(publish._REMOTE_RE.match(url).groups(), ("me", "my.repo"), url)
        for url in ("https://gitlab.com/me/repo.git", "https://github.com.evil.org/me/repo", "/tmp/github.com/me/repo", ""):
            self.assertIsNone(publish._REMOTE_RE.match(url), url)

    def test_addresses_of_the_site(self):
        t = publish.Target(None, "docs/my fragments", "Me", "repo", "main")
        self.assertEqual(t.site, "https://me.github.io/repo/")
        self.assertEqual(t.link_base, "https://github.com/Me/repo/blob/main/docs/my%20fragments")
        self.assertEqual(publish.Target(None, "f", "Me", "me.github.io", "main").site, "https://me.github.io/")


@needs_deps
@unittest.skipUnless(graph.available(), "numpy not installed")
@unittest.skipIf(os.name == "nt", "the stand-in for gh is a script")
class PublishTest(ProjectCase):
    git = True

    def setUp(self):
        super().setUp()
        self.remote, self.state, self.log = self.tmp / "remote.git", self.tmp / "state.json", self.tmp / "log.txt"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "gh").write_text(GH.format(python=sys.executable, state=str(self.state), log=str(self.log)))
        (self.bin / "gh").chmod(0o755)
        self.github(private=False, pages=None)
        self.run_git("symbolic-ref", "HEAD", "refs/heads/main")
        self.run_git("config", "user.name", "t")
        self.run_git("config", "user.email", "t@example.org")
        self.run_git("remote", "add", "origin", "https://github.com/me/repo.git")
        self.run_git("config", f"url.{self.remote}.insteadOf", "https://github.com/me/repo.git")
        self.write({"m.py": SRC})
        self.fragment()
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "start")
        self.run_git("push", "-q", "origin", "main")

    def github(self, **state):
        self.state.write_text(json.dumps(state))

    def run_git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def publish(self, *args):
        env = dict(os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        return subprocess.run([sys.executable, str(FRAG), "publish", *args], cwd=self.root, capture_output=True, text=True, env=env)

    def pushed(self):
        return subprocess.run(["git", "log", "--format=%s", "main"], cwd=self.remote, capture_output=True, text=True).stdout.split("\n")[:-1]

    def test_without_push_nothing_leaves_the_computer(self):
        r = self.publish()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Nothing is online yet", r.stdout)
        self.assertIn("https://me.github.io/repo/", r.stdout)
        self.assertEqual(self.pushed(), ["start"])
        self.assertFalse(self.log.exists())
        text = self.read(publish.WORKFLOW)
        self.assertIn('cp "fragments/frag-graph.html" _site/index.html', text)
        self.assertIn("${{ steps.deployment.outputs.page_url }}", text)
        self.assertIn('"linkBase":"https://github.com/me/repo/blob/main/fragments"', self.read("fragments/" + graph.PAGE))
        self.assertIn("unchanged: " + publish.WORKFLOW, self.publish().stdout)

    def test_push_publishes_only_the_page_and_its_workflow(self):
        self.write({"private.txt": "mine"})
        self.run_git("add", "private.txt")
        r = self.publish("--push")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.pushed(), ["Publish the 3D graph of the fragment pages", "start"])
        self.assertEqual(set(self.run_git("show", "--name-only", "--format=", "HEAD").split()),
                         {publish.WORKFLOW, "fragments/" + graph.PAGE})
        self.assertIn("A  private.txt", self.run_git("status", "--porcelain"))
        self.assertIn("-X POST repos/me/repo/pages -f build_type=workflow", self.log.read_text())
        self.github(private=False, pages="workflow")
        r = self.publish("--push")
        self.assertIn("Nothing new to push", r.stdout, r.stderr)
        self.assertEqual(len(self.pushed()), 2)

    def test_push_refuses_before_it_changes_anything(self):
        def refused(message, *args):
            r = self.publish("--push", *args)
            self.assertEqual(r.returncode, 2, r.stdout)
            self.assertIn(message, r.stderr)
            self.assertFalse((self.root / publish.WORKFLOW).exists())
            self.assertNotIn("-X POST", self.log.read_text())

        self.github(private=True, pages=None)
        refused("is private")
        self.github(private=False, pages="legacy")
        refused("already has a Pages site")
        self.github(private=False, pages=None)
        self.run_git("commit", "-q", "--allow-empty", "-m", "not pushed")
        refused("not pushed yet")
        self.run_git("switch", "-qc", "topic")
        refused("topic is checked out")
        self.assertEqual(self.pushed(), ["start"])

    def test_a_private_repository_needs_a_second_flag(self):
        self.github(private=True, pages=None)
        self.assertEqual(self.publish("--push", "--allow-private").returncode, 0)
        self.assertEqual(len(self.pushed()), 2)

    def test_other_workflows_are_left_alone(self):
        for name in (publish.WORKFLOW, ".github/workflows/site.yml"):
            text = "jobs: {d: {steps: [{uses: actions/deploy-pages@v4}]}}\n"
            self.write({name: text})
            r = self.publish()
            self.assertEqual(r.returncode, 2)
            self.assertIn(name, r.stderr)
            self.assertEqual(self.read(name), text)
            (self.root / name).unlink()

    def test_needs_a_github_remote(self):
        self.run_git("remote", "set-url", "origin", "https://gitlab.com/me/repo.git")
        r = self.publish()
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a GitHub repository", r.stderr)


if __name__ == "__main__":
    unittest.main()

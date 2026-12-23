import json
import re
import shutil
import subprocess
import unittest
from unittest import mock

from helpers import ProjectCase, needs_deps

from fraglib import graph

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

needs_numpy = unittest.skipUnless(np is not None, "numpy not installed")

FILES = {
    "app/config.py": """
        import json


        def load_config(path):
            with open(path) as fh:
                data = json.load(fh)
            data.setdefault("port", 80)
            data.setdefault("host", "")
            return data
        """,
    "app/server.py": """
        from app.config import load_config


        def serve(path):
            config = load_config(path)
            host = config["host"]
            port = config["port"]
            print("serving", host)
            print("on", port)
            return host, port
        """,
    "main.py": """
        from app.server import serve


        def main():
            address = serve("config.json")
            for part in address:
                print(part)
            print("a")
            print("b")
            print("c")
        """,
}


def page(path, label="f()", depends=(), **fm):
    front = "\n".join(f"{k}: {v}" for k, v in {"kind": "function", "lines": "1-9", **fm}.items())
    links = "\n".join(f"- [`x`]({d})" for d in depends)
    links = f"**Depends on:**\n{links}\n" if depends else "**Depends on:** nothing else in this project.\n"
    return path, (f"---\n{front}\n---\n# `{label}` · function\n\n<!-- frag:links -->\n**Source:** [a](../a#L1)\n\n{links}\n"
                  f"**Used by:**\n- [`y`](nowhere.md#frag-00000000)\n<!-- /frag:links -->\n")


@needs_deps
@needs_numpy
class GraphPageTest(ProjectCase):
    def meta(self):
        return json.loads(graph._META_RE.search(self.html).group(1))

    @property
    def html(self):
        return (self.out / graph.PAGE).read_text(encoding="utf-8")

    def parts(self):
        return dict(graph._INLINE_RE.findall(self.html))

    def test_dots_and_links_are_those_of_the_pages(self):
        self.write(FILES)
        result = self.fragment()["graph"]
        tree = graph.Tree.load(graph.read_tree(self.out))
        pages = {p.relative_to(self.out).as_posix() for p in self.out.rglob("*.md") if p.name != "README.md"}
        self.assertEqual({p.path for p in tree.pages}, pages)
        at = {p.path.rpartition("/")[0] + ":" + p.label: i for i, p in enumerate(tree.pages)}
        self.assertIn(at["app/config.py:load_config()"], tree.links[at["app/server.py:serve()"]])
        self.assertIn(at["app/server.py:serve()"], tree.links[at["main.py:main()"]])
        self.assertEqual((result["nodes"], result["links"]), (len(pages), sum(map(len, tree.links))))
        self.assertIn(f"]({graph.PAGE})", (self.out / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("validate").returncode, 0)

    def test_nothing_is_written_when_nothing_changed(self):
        self.write(FILES)
        self.fragment()
        before = self.html
        self.assertEqual(self.fragment()["graph"]["written"], [])
        r = self.cli("graph")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("unchanged", r.stdout)
        self.assertEqual(self.html, before)

    def test_new_notes_do_not_move_the_dots(self):
        self.write(FILES)
        self.fragment()
        before = self.parts()
        md = self.md_files("main.py")[-1]
        md.write_text(md.read_text(encoding="utf-8").replace("\nsummary:\n", "\nsummary: Prints it.\n"), encoding="utf-8")
        with mock.patch.object(graph, "available", return_value=False):     # not even numpy is needed
            self.assertEqual(self.fragment()["graph"]["written"], [graph.PAGE])
        after = self.parts()
        self.assertEqual({k for k in before if before[k] != after[k]}, {"d0", "facets"})

    def test_without_numpy_everything_else_still_works(self):
        self.write(FILES)
        with mock.patch.object(graph, "available", return_value=False):
            result = self.fragment()
        self.assertIn("numpy", result["graph"]["problem"])
        self.assertFalse((self.out / graph.PAGE).exists())
        self.assertNotIn(graph.PAGE, (self.out / "README.md").read_text(encoding="utf-8"))

    def test_no_graph_is_remembered_and_removes_the_page(self):
        self.write(FILES)
        self.fragment()
        self.assertEqual(self.cli("fragment", "--no-graph").returncode, 0)
        self.assertFalse((self.out / graph.PAGE).exists())
        self.fragment()
        self.assertFalse((self.out / graph.PAGE).exists())
        self.assertNotIn(graph.PAGE, (self.out / "README.md").read_text(encoding="utf-8"))

    def test_a_dry_run_writes_no_page(self):
        self.write(FILES)
        self.assertEqual(self.cli("fragment", "--dry-run", ".").returncode, 0)
        self.assertFalse((self.out / graph.PAGE).exists())

    def test_big_graphs_keep_their_data_next_to_the_page(self):
        self.write(FILES)
        single = self.fragment()["graph"]
        inline = self.parts()
        self.assertTrue(single["single_file"])
        folder = self.out / graph.DATA_DIR
        with mock.patch.object(graph, "INLINE_LIMIT", 10):
            self.assertFalse(self.fragment()["graph"]["single_file"])
            self.assertEqual({p.stem for p in folder.iterdir()}, set(self.meta()["parts"]))
            self.assertEqual(self.parts(), {})
            self.assertEqual(self.fragment()["graph"]["written"], [])
        (folder / "mine.js").write_text("hands off")
        self.fragment()
        self.assertEqual([p.name for p in folder.iterdir()], ["mine.js"])
        self.assertEqual(self.parts(), inline)

    def test_link_base_is_remembered(self):
        self.write(FILES)
        self.fragment()
        self.assertEqual(self.cli("graph", "--link-base", "javascript:alert(1)").returncode, 2)
        self.assertEqual(self.cli("graph", "--link-base", "https://example.org/f/").returncode, 0)
        self.fragment()
        self.assertEqual(self.meta()["linkBase"], "https://example.org/f/")
        self.assertEqual(self.cli("graph", "--link-base", "").returncode, 0)
        self.assertEqual(self.meta()["linkBase"], "")


class GraphDataTest(unittest.TestCase):
    def test_reading_a_page(self):
        _, text = page("a/x.py/02-f.md", depends=["../y%20z.py/01-g.md#frag-12345678", "../w.py/README.md", "01-e.md#frag-1234abcd"],
                       summary='"It: works"', category="[api, util]", code_health="7", risk="low")
        got = graph.read_page("a/x.py/02-f.md", text)
        self.assertEqual(got.label, "f()")
        self.assertEqual(got.targets, ["a/y z.py/01-g.md", "a/x.py/01-e.md"])
        self.assertEqual(got.detail, ["function", "1-9", "It: works", ["api", "util"], 7, "low", 0, 0, ["a/w.py"]])
        self.assertIsNone(graph.read_page("README.md", "<!-- frag:readme root -->\n# x\n"))

    def test_folders_are_runs_of_pages(self):
        paths = ["b/x.py/01-a.md", "b.py/01-a.md", "b/c/y.py/01-a.md", "b/z.py/01-a.md", "b-c/x.py/01-a.md", "b/c/y.py/02-b.md"]
        tree = graph.Tree.load(page(p) for p in paths)
        for folder in ("b/", "b/c/", "b/c/y.py/"):
            inside = [i for i, p in enumerate(tree.pages) if p.path.startswith(folder)]
            self.assertEqual(inside, list(range(inside[0], inside[-1] + 1)), folder)

    def test_fields_for_filters(self):
        def one(**fm):
            return graph.read_page(*page("a.py/01-f.md", **fm))

        got = one(reviewed_by_human="true", summary="x", risk="high", code_health="3", category="[api, util]", tested_by="[]",
                  security_notes="[leaks]").facets
        self.assertEqual([got[k] for k in ("review", "notes", "risk", "health", "category", "tested_by", "security_notes", "exceptions")],
                         ["reviewed", "up to date", "high", "3", ["api", "util"], "none", "yes", "not set"])
        self.assertEqual(one(summary="x", stale="true").facets["notes"], "stale")
        self.assertEqual(one(summary='"TODO(agent): x"').facets["notes"], "not written")
        odd = one(risk="huge", code_health="99", category="api").facets
        self.assertEqual((odd["risk"], odd["health"], odd["category"]), ("not set", "not set", ["not set"]))

        pages = [one(category="[b, a]", risk="low"), one(category="[a]"), one()]
        about, data = graph.encode_facets(pages)
        self.assertEqual([f["key"] for f in about], ["review", "risk", "category"])     # the others are the same everywhere
        self.assertEqual(about[2], {"key": "category", "name": "Category", "values": ["a", "b", "not set"], "counts": [2, 1, 1], "many": 4})
        self.assertEqual(list(data), [1, 1, 1] + [2, 3, 3] + [2, 1, 1] + [0, 1, 0, 2])

    def test_rare_values_are_put_together(self):
        pages = [graph.Page(f"{i}", "", [], [], {"category": [f"c{i:03}", "common"], "kind": f"k{i:03}"}) for i in range(300)]
        about, data = graph.encode_facets(pages)
        for f in about[1:]:
            self.assertLessEqual(len(f["values"]), 255)
            self.assertEqual(f["values"][-1], "other")
        self.assertEqual(len(data), 300 * 2 + 300 + about[1]["many"])

    def test_suggested_folders(self):
        def tree(*files):
            return sorted(files, key=lambda f: (f[0].split("/")[:-1], f[0]))

        big = graph.big_folders
        self.assertEqual(big(tree(("a.py", 3), ("b.py", 1))), [])                      # nothing but files
        self.assertEqual(big(tree(("a/b/c/d.py", 3))), ["a/b/c/"])
        self.assertEqual(big(tree(("src/x/a.py", 9), ("src/y/a.py", 5), ("tests/a.py", 2))), ["src/x/", "src/y/", "tests/"])
        many = big(tree(*[(f"d{i:02}/f.py", i + 1) for i in range(40)]))
        self.assertEqual(many, [f"d{i:02}/" for i in range(28, 40)])                    # the biggest ones
        mixed = big(tree(("z/x.py", 1), ("a/b/x.py", 90), *[(f"a/c/{i:02}/x.py", 5) for i in range(30)]))
        self.assertLessEqual(len(mixed), graph.MAX_COLORS)
        self.assertTrue({"z/", "a/b/"} < set(mixed))
        for x in mixed:                                                                 # none is inside another
            self.assertFalse([y for y in mixed if y != x and y.startswith(x)])

    @needs_numpy
    def test_text_from_the_code_cannot_end_the_script(self):
        import tempfile
        from pathlib import Path

        evil = "</script><script>alert(1)</script>"
        with tempfile.TemporaryDirectory() as tmp:
            graph.build(Path(tmp), [page("a.py/01-f.md", label=evil, summary=json.dumps(evil))], f"{evil}{{{{META}}}}")
            html = (Path(tmp) / graph.PAGE).read_text(encoding="utf-8")
        self.assertNotIn("<script>alert", html)
        self.assertEqual(len(re.findall(r"<script\b", html)), len(re.findall(r"</script>", html)))

    @needs_numpy
    def test_layout(self):
        from fraglib.layout import layout, quantize

        rng = np.random.default_rng(1)
        groups, each = 30, 60
        a = rng.integers(0, groups * each, 6000)
        b = a // each * each + rng.integers(0, each, 6000)          # links stay inside a group
        n = groups * each + 10                                     # and ten pages have none
        pos = layout(n, a, b)
        self.assertTrue(np.isfinite(pos).all())
        np.testing.assert_array_equal(pos, layout(n, a, b))
        linked = np.linalg.norm(pos[a] - pos[b], axis=1).mean()
        random = np.linalg.norm(pos[a] - pos[rng.permutation(b)], axis=1).mean()
        self.assertLess(linked, random / 3)
        self.assertGreater(len(np.unique(quantize(pos), axis=0)), 0.95 * n)
        for few in (0, 1, 2):
            self.assertEqual(quantize(layout(few, [], [])).shape, (few, 3))

    @needs_numpy
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_browser_code_reads_what_python_wrote(self):
        """Runs the worker code of the page on the packed data and compares."""
        rng = np.random.default_rng(2)
        n = 3000
        pages = [graph.Page(f"p{i % 7}/ü{i // 5:04}.py/{i:04}.md", f"f{i} é", [], []) for i in range(n)]
        links = [sorted(set(rng.integers(0, n, rng.integers(0, 9)).tolist()) - {i}) for i in range(n)]
        tree = graph.Tree(pages, links)
        files = tree.files()
        m = sum(map(len, links))
        pos = rng.integers(0, 65536, (n, 3)).astype("<u2")
        data = {"n": n, "m": m, "pos": graph._pack(pos.T.tobytes()), "edges": graph._pack(graph.encode_links(links)),
                "names": graph._pack(graph.encode_names(tree, files)), "mask": (rng.random(n) < 0.3).astype(int).tolist()}
        script = (graph.VIEWER / "worker.js").read_text(encoding="utf-8") + """
        (async () => {
          const d = JSON.parse(require("fs").readFileSync(0, "utf8")), n = d.n, m = d.m;
          const nodes = await tasks.nodes({ text: d.pos, n, which: 0 });
          const l = await tasks.links({ text: d.edges, n, m, pos: nodes.pos });
          const names = await tasks.names({ text: d.names, n });
          const cut = (at, i) => new TextDecoder().decode(names.raw.subarray(at[i], at[i + 1] - 1));
          const inside = (c, list, unit) => {          // everything in a chunk lies in its sphere
            for (let k = 0; k < c.starts.length; k++) for (let i = c.starts[k] * unit; i < (c.starts[k] + c.sizes[k]) * unit; i++) {
              const p = [0, 1, 2].map((a) => nodes.pos[list[i] * 4 + a] / 32767.5 - 1 - c.sphere[k * 4 + a]);
              if (Math.hypot(...p) > c.sphere[k * 4 + 3] + 1e-5) return false;
            }
            return true;
          };
          const part = await tasks.keep({ which: 0, mask: Uint8Array.from(d.mask) });
          const partNodes = { starts: part.starts, sizes: part.sizes, sphere: nodes.sphere };
          const partLinks = { starts: part.linkStarts, sizes: part.linkSizes, sphere: l.sphere };
          const range = (at, adj, i) => [...adj.subarray(at[i], at[i + 1])];
          const ids = Array.from({ length: n }, (_, i) => i);
          console.log(JSON.stringify({
            pos: ids.map((i) => [...nodes.pos.subarray(i * 4, i * 4 + 3)]), order: [...nodes.order].sort((a, b) => a - b),
            out: ids.map((i) => range(l.outAt, l.outAdj, i)), into: ids.map((i) => range(l.inAt, l.inAdj, i)),
            drawn: Array.from({ length: m }, (_, e) => [l.index[e * 2], l.index[e * 2 + 1]]),
            sums: [nodes.sizes, l.sizes].map((s) => s.reduce((a, b) => a + b, 0)),
            inside: [inside(nodes, nodes.order, 1), inside(l, l.index, 2), inside(partNodes, part.order, 1), inside(partLinks, part.index, 2)],
            part: [...part.order].sort((a, b) => a - b),
            partLinks: Array.from({ length: part.index.length / 2 }, (_, e) => [part.index[e * 2], part.index[e * 2 + 1]]),
            labels: ids.map((i) => cut(names.labels, i)), pages: ids.map((i) => cut(names.pages, i)),
            files: [...names.firstPage].slice(0, -1).map((_, f) => cut(names.files, f)), first: [...names.firstPage] }));
        })();"""
        r = subprocess.run(["node", "-e", script], input=json.dumps(data), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        got = json.loads(r.stdout)
        into = [[] for _ in range(n)]
        for i, targets in enumerate(links):
            for t in targets:
                into[t].append(i)
        self.assertEqual(got["pos"], pos.tolist())
        self.assertEqual(got["order"], list(range(n)))
        self.assertEqual((got["out"], got["into"]), (links, into))
        self.assertEqual(sorted(got["drawn"]), [[i, t] for i, targets in enumerate(links) for t in targets])
        self.assertEqual((got["sums"], got["inside"]), ([n, m], [True] * 4))
        mask = data["mask"]
        self.assertEqual(got["part"], [i for i in range(n) if mask[i]])
        self.assertEqual(sorted(got["partLinks"]), [[i, t] for i, ts in enumerate(links) for t in ts if mask[i] and mask[t]])
        self.assertEqual(got["labels"], [p.label for p in pages])
        self.assertEqual(got["pages"], [p.path.rpartition("/")[2] for p in pages])
        self.assertEqual(got["files"], [f for f, _ in files])
        self.assertEqual(got["first"], [0, *np.cumsum([c for _, c in files]).tolist()])

    @needs_numpy
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_scripts_of_the_page_parse(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            graph.build(Path(tmp), [page("a.py/01-f.md")], "p")
            html = (Path(tmp) / graph.PAGE).read_text(encoding="utf-8")
        self.assertNotRegex(html, r"\{\{[A-Z]+\}\}")
        script = re.search(r"<script>\n(.*?)</script>", html, re.S).group(1)
        r = subprocess.run(["node", "--check", "-"], input=script, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()

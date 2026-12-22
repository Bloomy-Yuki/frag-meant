"""Things that went wrong once: found by an agent using the skill, or on real repositories."""

import json
import os
import re
import unittest
from pathlib import Path

from helpers import ProjectCase, needs_deps
from test_pipeline import MARKER, fill_page

LONG = "".join(f"    x += {i}\n" for i in range(8))


def func(name: str, body: str = LONG) -> str:
    return f"def {name}(x):\n{body}    return x\n"


@needs_deps
class LinksTest(ProjectCase):
    def errors(self):
        from fraglib.checks import validate

        return [f"{i.md}: {i.message}" for i in validate(self.out, self.root).errors]

    def test_links_do_not_depend_on_the_working_directory(self):
        # The project folder and its package share a name: proj/proj/app.py
        self.write({"proj/app.py": "import os\n\n\n" + func("go")})
        pages = []
        for cwd in (self.root, self.root / "proj", Path("/")):
            before = os.getcwd()
            os.chdir(cwd)
            try:
                self.fragment()
            finally:
                os.chdir(before)
            self.assertEqual(self.errors(), [])
            pages.append((self.out / "proj/app.py/02-go.md").read_text())
        self.assertEqual(len(set(pages)), 1)
        self.assertIn("](../../../proj/app.py#L", pages[0])

    def test_validate_finds_broken_links(self):
        self.write({"a.py": func("go")})
        self.fragment()
        page = self.md_files("a.py")[0]
        page.write_text(page.read_text().replace("TODO(agent): 2-3 sentences.", "See [x](nope.md) and [y](#frag-00000000)."))
        self.assertEqual(len([e for e in self.errors() if "broken link" in e]), 2)

    def test_hash_links_in_prose_follow_the_snippet(self):
        self.write({"a.py": func("first") + "\n\n" + func("second")})
        self.fragment()
        first, second = self.md_files("a.py")
        target = MARKER.search(second.read_text()).group(1)
        first.write_text(first.read_text().replace("TODO(agent): 2-3 sentences.", f"Calls [second](#frag-{target})."))
        self.fragment()
        self.assertIn(f"[second](02-second.md#frag-{target})", first.read_text())
        src = self.read("a.py")
        (self.root / "a.py").write_text("import os\n\n\n" + src)     # every page gets a new number
        self.fragment()
        self.assertIn(f"[second](03-second.md#frag-{target})", (self.out / "a.py/02-first.md").read_text())
        self.assertEqual(self.errors(), [])


@needs_deps
class DependencyTest(ProjectCase):
    def page(self, rel: str, part: str) -> str:
        return next(p for p in self.md_files(rel) if part in p.name).read_text()

    def test_method_calls_through_variables(self):
        self.write({
            "app/store.py": "class Store:\n    def create(self, x):\n" + "        x += 1\n" * 8 + "        return x\n\n"
                            "    def delete(self, x):\n" + "        x -= 1\n" * 8 + "        return x\n",
            "app/api.py": "from .store import Store\n\nstore = Store()\n\n\ndef handler(x):\n    store.delete(x)\n" + LONG +
                          "\n\ndef typed(s: Store):\n    s.create(1)\n    x = 0\n" + LONG,
            "app/other.py": "def handler(store):\n    store.delete(1)\n    x = 0\n" + LONG,
        })
        self.fragment()
        handler = self.page("app/api.py", "handler")
        self.assertIn("[`Store.delete()`](../store.py/", handler)
        self.assertIn("[`store`](01-imports.md#frag-", handler)          # the name, not just "code"
        self.assertIn("[`Store.create()`](../store.py/", self.page("app/api.py", "typed"))
        self.assertNotIn("store.py", self.page("app/other.py", "handler"))   # unknown type: no guess

    def test_import_pages_list_what_they_import(self):
        self.write({"app/codes.py": func("make"), "app/use.py": "from . import codes\nfrom .codes import make\n\n\n" +
                    func("go", "    make(1)\n" + LONG)})
        self.fragment()
        self.assertIn("[`make()`](../codes.py/01-make.md#frag-", self.page("app/use.py", "imports"))
        self.assertNotIn("imports", self.page("app/codes.py", "make").split("**Used by:**")[1].split("<!--")[0])

    def test_locals_are_not_module_names(self):
        self.write({"a.py": "data = 1\nlimit = 2\n\n\n" + func("f", "    data = x\n    print(data, limit)\n" + LONG)})
        self.fragment()
        links = self.page("a.py", "f").split("<!-- frag:links -->")[1].split("<!-- /frag:links -->")[0]
        self.assertNotIn("`data`", links)

    def test_reexports_and_default_exports(self):
        body = "  a(p);\n" * 8
        self.write({
            "src/widget.js": f"function Widget(p) {{\n{body}}}\n\nexport default Widget;\n",
            "src/util.js": f"export function helper(p) {{\n{body}}}\n",
            "src/index.js": "export { helper } from './util';\nexport { default as Widget } from './widget';\n",
            "src/app.js": f"import {{ helper, Widget }} from './index';\n\nexport function app(p) {{\n  helper(p);\n  Widget(p);\n{body}}}\n",
            "lib/old.js": f"function old(p) {{\n{body}}}\n\nmodule.exports = old;\n",
            "lib/main.js": f"const old = require('./old');\n\nfunction main(p) {{\n  old(p);\n{body}}}\n",
        })
        self.fragment()
        app = self.page("src/app.js", "app")
        self.assertIn("[`helper()`](../util.js/", app)
        self.assertIn("[`Widget()`](../widget.js/", app)
        self.assertIn("[`old()`](../old.js/", self.page("lib/main.js", "main"))


@needs_deps
class KeepingNotesTest(ProjectCase):
    def test_file_rewritten_without_markers(self):
        self.write({"a.py": func("f") + "\n\n" + func("g")})
        self.fragment()
        for page, notes in zip(self.md_files("a.py"), ("Notes on f.", "Notes on g.")):
            fill_page(page, notes=notes)
        ids = MARKER.findall(self.read("a.py"))
        self.write({"a.py": "import os\n\n\n" + func("f") + "\n\n" + func("g", LONG + "    x *= 2\n")})
        res = self.fragment()
        self.assertEqual(res["notes_dropped"], [])
        self.assertEqual(MARKER.findall(self.read("a.py"))[1:], ids)
        _, f, g = [p.read_text() for p in self.md_files("a.py")]
        self.assertIn("Notes on f.", f)
        self.assertIn("stale: false", f)
        self.assertIn("Notes on g.", g)
        self.assertIn("stale: true", g)

    def test_strip_and_no_annotate_keep_notes(self):
        self.write({"a.py": func("f") + "\n\n" + func("g")})
        self.fragment()
        fill_page(self.md_files("a.py")[1], notes="Notes on g.")
        r = self.cli("strip")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("frag:", self.read("a.py"))
        self.assertIn("*marker not in source*", self.md_files("a.py")[1].read_text())
        self.write({"a.py": func("f") + "\n\n" + func("g", LONG + "    x *= 2\n")})
        self.fragment()                                         # still without markers
        self.assertNotIn("frag:", self.read("a.py"))
        page = self.md_files("a.py")[1].read_text()
        self.assertIn("Notes on g.", page)
        self.assertIn("stale: true", page)
        self.assertEqual(self.cli("fragment", "--annotate").returncode, 0)
        self.assertEqual(len(MARKER.findall(self.read("a.py"))), 2)

    def test_original_keeps_the_hash_when_code_is_copied_to_an_earlier_file(self):
        self.write({"b.py": func("f")})
        self.fragment()
        fill_page(self.md_files("b.py")[0], notes="Notes on the original.")
        original = MARKER.findall(self.read("b.py"))
        self.write({"a.py": self.read("b.py").replace("def f", "def copy")})
        self.fragment()
        self.assertEqual(MARKER.findall(self.read("b.py")), original)
        self.assertIn("Notes on the original.", self.md_files("b.py")[0].read_text())
        self.assertNotIn("Notes on the original.", self.md_files("a.py")[0].read_text())

    def test_marker_left_behind_by_deleted_code(self):
        self.write({"a.py": func("f") + "\n\n" + func("g")})
        self.fragment()
        for page, notes in zip(self.md_files("a.py"), ("Notes on f.", "Notes on g.")):
            fill_page(page, notes=notes)
        src = self.read("a.py")
        (self.root / "a.py").write_text(src.split("\n")[0] + "\n" + src[src.index("# frag:", 5):])
        res = self.fragment()
        self.assertEqual(res["notes_dropped"], ["a.py: `f()` — function"])
        self.assertIn("Notes on g.", self.md_files("a.py")[0].read_text())
        self.assertNotIn("Notes on f.", self.md_files("a.py")[0].read_text())

    def test_merged_blocks_keep_all_notes(self):
        body = "".join(f"    v{i} = {i}\n" + ("\n" if i % 10 == 9 else "") for i in range(60))
        self.write({"a.py": f"def big():\n{body}    return v1\n"})
        self.fragment(max_block_lines=30)
        page = self.md_files("a.py")[0]
        n = page.read_text().count("<!-- frag:notes -->")
        self.assertGreater(n, 1)
        for i in range(n):
            text = page.read_text()
            page.write_text(re.sub(r"TODO\(agent\): a short explanation.*?\n<!-- /frag:notes -->",
                                   f"Notes {i}.\n<!-- /frag:notes -->", text, count=1, flags=re.S))
        self.fragment(max_block_lines=200)
        text = page.read_text()
        self.assertEqual(text.count("<!-- frag:notes -->"), 1)
        for i in range(n):
            self.assertIn(f"Notes {i}.", text)


@needs_deps
class ChunkTest(ProjectCase):
    def test_block_comments_stay_with_their_function(self):
        body = "  a(x);\n" * 8
        self.write({"a.js": f"/**\n * First.\n */\nfunction first(x) {{\n{body}}}\n\n/**\n * Second.\n */\nfunction second(x) {{\n{body}}}\n"})
        self.fragment()
        first, second = [p.read_text() for p in self.md_files("a.js")]
        self.assertIn(" * First.", first)
        self.assertNotIn(" * Second.", first)
        self.assertIn(" * Second.", second)

    def test_go_markers_stay_out_of_doc_comments(self):
        src = "// Package s.\npackage s\n\n// Load loads.\nfunc Load() {\n" + "\trun()\n" * 8 + "}\n\n" \
              "type byName []string\n\nfunc (b byName) Len() int      { return len(b) }\nfunc (b byName) Swap(i, j int) {}\n"
        self.write({"s.go": src})
        self.fragment()
        text = self.read("s.go")
        self.assertRegex(text, r"^//frag:\w{8}\n\n// Package s\.\npackage s")
        self.assertRegex(text, r"//frag:\w{8}\n\n// Load loads\.\nfunc Load")
        self.assertRegex(text, r"\{ return len\(b\) \}\nfunc \(b byName\) Swap")   # aligned one-liners stay together
        self.cli("strip")
        self.assertEqual(self.read("s.go"), src)

    def test_a_function_called_load_is_not_an_import(self):
        self.write({"a.sh": "load() {\n" + "  echo hi\n" * 8 + "}\n"})
        self.fragment()
        self.assertEqual([p.name for p in self.md_files("a.sh")], ["01-load.md"])

    def test_descriptions_that_write_themselves(self):
        self.write({"src/deep/only.py": func("f")})
        self.fragment()
        self.assertIn("only contains [`deep/`](deep/README.md)", (self.out / "src/README.md").read_text())
        self.assertIn("single page: [`f()`](01-f.md)", (self.out / "src/deep/only.py/README.md").read_text())
        self.write({"src/deep/more.py": func("g")})
        self.fragment()
        self.assertIn("TODO(agent)", (self.out / "src/deep/README.md").read_text())   # now there is something to say


@needs_deps
class FillTest(ProjectCase):
    GOOD = {"summary": "Adds: numbers # up", "category": ["util"], "code_health": 7, "risk": "low", "exceptions": [],
            "side_effects": [], "security_notes": [], "tested_by": ["tests/t.py::test_f[a, b]"], "suggestions": ["Use `sum()`: shorter"],
            "description": "Adds things.", "notes": "It adds.\n\n- **Limits:** none."}

    def setUp(self):
        super().setUp()
        self.write({"a.py": func("f"), "b.py": "class C:\n    def m(self):\n" + "        self.x = 1\n" * 9 +
                    "\n    def n(self):\n" + "        self.x = 2\n" * 9})
        self.fragment()

    def fill(self, data):
        (self.tmp / "fill.json").write_text(json.dumps(data))
        return self.cli("fill", str(self.tmp / "fill.json"))

    def test_fill_then_validate_strict(self):
        page = self.md_files("b.py")[0].read_text()
        head, m, n = re.findall(r'<a id="frag-(\w+)">', page)
        blocks = {i: {"intro": "One line.", "notes": "Notes."} for i in (head, m, n)}
        many = {k: v for k, v in self.GOOD.items() if k != "notes"}
        r = self.fill({"fragments/a.py/01-f.md": self.GOOD, m: {**many, "blocks": blocks},
                       "README.md": {"description": "A small project."}})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing left to write", r.stdout)
        self.assertEqual(self.cli("fragment").returncode, 0)
        r = self.cli("validate", "--strict")
        self.assertEqual(r.returncode, 0, r.stdout)
        text = self.md_files("a.py")[0].read_text()
        self.assertIn('summary: "Adds: numbers # up"', text)
        self.assertIn("- **Limits:** none.", text)
        self.assertIn("reviewed_by_human: false", text)

    def test_export_is_a_template_and_a_round_trip(self):
        r = self.cli("export", "b.py")
        template = json.loads(r.stdout)
        self.assertEqual(list(template), ["b.py/01-C.md"])       # its README writes itself: one page
        page = template["b.py/01-C.md"]
        self.assertIsNone(page["summary"])
        self.assertEqual([set(b) for b in page["blocks"].values()], [{"intro", "notes"}] * 3)
        r = self.fill(template)                                     # nothing but nulls: nothing happens
        self.assertIn("filled 0 pages", r.stdout)
        self.fill({"a.py/01-f.md": self.GOOD})
        before = {p: p.read_text() for p in self.out.rglob("*.md")}
        everything = json.loads(self.cli("export").stdout)
        self.assertEqual(everything["a.py/01-f.md"], self.GOOD)
        self.assertEqual(self.fill(everything).returncode, 0)
        self.assertEqual(before, {p: p.read_text() for p in self.out.rglob("*.md")})
        self.assertNotIn("a.py/01-f.md", json.loads(self.cli("export", "--todo").stdout))
        self.assertEqual(self.cli("export", "nope").returncode, 1)

    def test_an_answer_given_twice_is_not_lost(self):
        (self.tmp / "fill.json").write_text('{"README.md": {"description": "a"}, "README.md": {"description": "b"}}')
        r = self.cli("fill", str(self.tmp / "fill.json"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("appears twice", r.stderr)

    def test_long_texts_are_mentioned_right_away(self):
        r = self.fill({"a.py/01-f.md": {"notes": "word " * 95}})
        self.assertIn("notes has 95 words", r.stdout)
        r = self.fill({"a.py/01-f.md": {"notes": "word " * 85, "description": "word " * 79}})
        self.assertIn("the page has 164 words for 10 lines of code; aim for 140 at most", r.stdout)

    def test_problems_are_reported_and_nothing_is_written(self):
        before = {p: p.read_text() for p in self.out.rglob("*.md")}
        for entry, message in [
            ({"reviewed_by_human": True}, "only the human reviewer"), ({"code_health": 11}, "from 1 to 10"),
            ({"risk": "huge"}, "must be one of"), ({"exceptions": "none"}, "must be a list"), ({"id": "x"}, "generated"),
            ({"colour": "red"}, "not a field"), ({"stale": True}, "can only be set to false"),
            ({"blocks": {"00000000": {"notes": "x"}}}, "no block 00000000"),
            ({"notes": "<!-- /frag:notes -->"}, "region markers"),
        ]:
            with self.subTest(message):
                r = self.fill({"a.py/01-f.md": {"summary": "fine", **entry}})
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(message, r.stdout)
        self.assertIn("no such page", self.fill({"nope.md": {}}).stdout)
        self.assertIn("several blocks", self.fill({"b.py/01-C.md": {"notes": "x"}}).stdout)
        self.assertEqual(before, {p: p.read_text() for p in self.out.rglob("*.md")})


@needs_deps
class ValidateTest(ProjectCase):
    def test_text_that_yaml_would_cut_off(self):
        self.write({"a.py": func("f")})
        self.fragment()
        page = self.md_files("a.py")[0]
        fill_page(page)
        from fraglib.checks import validate

        for item in ("Drops the fragment #section from URLs", "`f()` hides errors", "Fails: always"):
            page.write_text(re.sub(r"(?ms)^exceptions:.*?^side_effects", f"exceptions:\n  - {item}\nside_effects", page.read_text()))
            messages = [i.message for i in validate(self.out, self.root).errors]
            self.assertTrue(any("put quotes" in m and "exceptions" in m for m in messages), (item, messages))

    def test_line_numbers_and_long_text_are_warned_about(self):
        self.write({"a.py": func("f")})
        self.fragment()
        page = self.md_files("a.py")[0]
        fill_page(page, notes="See L42, not the L2 cache. " + "word " * 100)
        from fraglib.checks import validate

        messages = " | ".join(i.message for i in validate(self.out, self.root).issues)
        self.assertRegex(messages, r"line numbers go stale[^|]*instead of L42(?: \||$)")
        self.assertIn("aim for 90 at most", messages)


@needs_deps
class ConfigTest(ProjectCase):
    def test_target_in_another_project(self):
        self.write({"a.py": func("f")})
        self.fragment()
        other = self.tmp / "other"
        other.mkdir()
        (other / "b.py").write_text(func("g"))
        r = self.cli("fragment", str(other))                    # run from inside the first project
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((other / "fragments/b.py/01-g.md").is_file())


if __name__ == "__main__":
    unittest.main()

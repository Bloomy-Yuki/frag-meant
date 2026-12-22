import ast
import json
import re
import unittest

from helpers import ProjectCase, needs_deps

PY_CONFIG = '''
"""Configuration loading."""
import json
import os

DEFAULT_PORT = 8080


def load_config(path):
    """Read a JSON config file and fill defaults."""
    with open(path) as fh:
        data = json.load(fh)
    data.setdefault("port", DEFAULT_PORT)
    data["debug"] = os.environ.get("DEBUG") == "1"
    return data
'''

PY_SERVER = '''
#!/usr/bin/env python
"""Tiny HTTP server."""
import logging
from http.server import BaseHTTPRequestHandler, HTTPServer

from .config import load_config

log = logging.getLogger(__name__)


class Handler(BaseHTTPRequestHandler):
    """Answers every GET with the config."""

    routes = {}

    def do_GET(self):
        body = self.render()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())

    def render(self):
        try:
            return str(self.server.config)
        except Exception:
            return ""


def serve(path):
    cfg = load_config(path)
    httpd = HTTPServer(("", cfg["port"]), Handler)
    httpd.config = cfg
    log.info("listening on %s", cfg["port"])
    httpd.serve_forever()


if __name__ == "__main__":
    serve("config.json")
'''

MARKER = re.compile(r"frag:([0-9a-f]{8})")


def fill_page(path, summary="Does a thing", notes="Explained.", health=7, risk="low"):
    """Pretend to be the agent: fill every field and region of one page."""
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^summary:$", f"summary: {summary}", text)
    text = re.sub(r"(?m)^category:$", "category: [util]", text)
    text = re.sub(r"(?m)^code_health:$", f"code_health: {health}", text)
    text = re.sub(r"(?m)^risk:$", f"risk: {risk}", text)
    for key in ("exceptions", "side_effects", "security_notes", "tested_by", "suggestions"):
        text = re.sub(rf"(?m)^{key}:$", f"{key}: []", text)
    text = re.sub(r"<!-- frag:description -->\n.*?\n<!-- /frag:description -->",
                  "<!-- frag:description -->\nA description.\n<!-- /frag:description -->", text, flags=re.S)
    text = re.sub(r"<!-- frag:intro -->\n.*?\n<!-- /frag:intro -->",
                  "<!-- frag:intro -->\nAn intro.\n<!-- /frag:intro -->", text, flags=re.S)
    text = re.sub(r"<!-- frag:notes -->\n.*?\n<!-- /frag:notes -->",
                  f"<!-- frag:notes -->\n{notes}\n<!-- /frag:notes -->", text, flags=re.S)
    path.write_text(text, encoding="utf-8")


@needs_deps
class RoundTripTest(ProjectCase):
    def test_python_markers_keep_the_program_identical_and_strip_restores_bytes(self):
        self.write({"app/config.py": PY_CONFIG, "app/server.py": PY_SERVER})
        original = {p: self.read(p) for p in ("app/config.py", "app/server.py")}
        res = self.fragment()
        self.assertEqual(sorted(res["source_files_annotated"]), ["app/config.py", "app/server.py"])
        for rel, before in original.items():
            after = self.read(rel)
            self.assertNotEqual(before, after)
            self.assertEqual(ast.dump(ast.parse(before)), ast.dump(ast.parse(after)))
        server = self.read("app/server.py")
        self.assertTrue(server.startswith("#!/usr/bin/env python\n# frag:"), "marker goes after the shebang")
        self.assertRegex(server, r"\n    # frag:[0-9a-f]{8}\n    def do_GET")
        from fraglib.pipeline import load_config, strip_markers

        strip_markers(load_config(self.out), [])
        for rel, before in original.items():
            self.assertEqual(self.read(rel), before)

    def test_second_run_changes_nothing(self):
        self.write({"app/config.py": PY_CONFIG, "app/server.py": PY_SERVER})
        self.fragment()
        snapshot = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        res = self.fragment()
        self.assertEqual(res["md_written"], [])
        self.assertEqual(res["source_files_annotated"], [])
        self.assertEqual(snapshot, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_every_block_hash_matches_a_marker_in_the_source(self):
        self.write({"app/config.py": PY_CONFIG, "app/server.py": PY_SERVER})
        self.fragment()
        source_ids = set(MARKER.findall(self.read("app/server.py") + self.read("app/config.py")))
        page_ids = set()
        for md in self.out.rglob("*.md"):
            page_ids |= set(re.findall(r'<a id="frag-([0-9a-f]{8})"></a>', md.read_text()))
        self.assertEqual(source_ids, page_ids)

    def test_layout_mirrors_the_source_tree(self):
        self.write({"app/config.py": PY_CONFIG, "app/server.py": PY_SERVER})
        self.fragment()
        self.assertTrue((self.out / "README.md").is_file())
        self.assertTrue((self.out / "app" / "README.md").is_file())
        self.assertTrue((self.out / "app" / "server.py" / "README.md").is_file())
        names = [p.name for p in self.md_files("app/server.py")]
        self.assertEqual(names, ["01-imports.md", "02-Handler.md", "03-serve.md"])
        handler = (self.out / "app/server.py/02-Handler.md").read_text()
        self.assertIn("## 1 · `Handler` — class header", handler)
        self.assertIn("## 2 · `Handler.do_GET()` — method", handler)
        self.assertIn("[`serve()`](03-serve.md#frag-", handler)   # Used by
        self.assertIn("reviewed_by_human: false", handler)
        self.assertRegex(handler, r"(?m)^code_health:$")


@needs_deps
class MarkerSafetyTest(ProjectCase):
    def test_lookalike_lines_inside_strings_are_left_alone(self):
        src = 'def f():\n    """Docs.\n\n    # frag:deadbeef\n    """\n    return 1\n'
        self.write({"m.py": src})
        self.fragment()
        text = self.read("m.py")
        self.assertIn("    # frag:deadbeef\n    \"\"\"", text)
        self.assertEqual(ast.dump(ast.parse(src)), ast.dump(ast.parse(text)))
        from fraglib.pipeline import load_config, strip_markers

        strip_markers(load_config(self.out), [])
        self.assertEqual(self.read("m.py"), src)

    def test_crlf_bom_and_missing_final_newline_survive(self):
        raw = "\ufeffimport os\r\n\r\ndef f():\r\n    return os.name\r\n\r\n\r\ndef g():\r\n    return 2".encode()
        self.write({"w.py": raw})
        self.fragment()
        data = (self.root / "w.py").read_bytes()
        self.assertTrue(data.startswith("\ufeff".encode()))
        self.assertIn(b"# frag:", data)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""), "only CRLF line endings")
        self.assertFalse(data.endswith(b"\n"))
        from fraglib.pipeline import load_config, strip_markers

        strip_markers(load_config(self.out), [])
        self.assertEqual((self.root / "w.py").read_bytes(), raw)

    def test_comment_syntax_per_language(self):
        self.write({
            "go/s.go": "package s\n\nfunc A() int {\n\treturn 1\n}\n\nfunc B() int {\n\treturn 2\n}\n",
            "c/m.c": "#include <stdio.h>\n\nint add(int a, int b) {\n    return a + b;\n}\n",
            "lua/m.lua": "local M = {}\n\nfunction M.f(x)\n  return x\nend\n\nreturn M\n",
            "rb/m.rb": "require 'json'\n\ndef top(x)\n  x\nend\n",
            "js/m.js": "export function f(x) {\n  return x + 1;\n}\n",
        })
        res = self.fragment()
        self.assertEqual(res["annotation_failed"], [])
        self.assertRegex(self.read("go/s.go"), r"(?m)^//frag:[0-9a-f]{8}$")        # Go directive style
        self.assertRegex(self.read("c/m.c"), r"(?m)^/\* frag:[0-9a-f]{8} \*/$")     # C89-safe
        self.assertRegex(self.read("lua/m.lua"), r"(?m)^-- frag:[0-9a-f]{8}$")
        self.assertRegex(self.read("rb/m.rb"), r"(?m)^# frag:[0-9a-f]{8}$")
        self.assertRegex(self.read("js/m.js"), r"(?m)^// frag:[0-9a-f]{8}$")

    def test_refuses_to_write_into_a_foreign_fragments_folder(self):
        from fraglib.pipeline import FragError

        self.write({"app/config.py": PY_CONFIG, "fragments/user.graphql": "fragment F on User { id }\n"})
        with self.assertRaises(FragError):
            self.fragment("app")
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["user.graphql"])

    def test_no_annotate_leaves_sources_untouched(self):
        self.write({"app/config.py": PY_CONFIG})
        before = self.read("app/config.py")
        res = self.fragment(annotate=False)
        self.assertEqual(self.read("app/config.py"), before)
        self.assertGreater(res["fragments"], 0)
        page = self.md_files("app/config.py")[0].read_text()
        self.assertIn("*marker not in source*", page)


@needs_deps
class SyncTest(ProjectCase):
    def test_prose_survives_code_changes_and_reviews_reset_only_where_code_changed(self):
        self.write({"app/config.py": PY_CONFIG, "app/server.py": PY_SERVER})
        self.fragment()
        handler = self.out / "app/server.py/02-Handler.md"
        serve = self.out / "app/server.py/03-serve.md"
        for page in (handler, serve):
            fill_page(page, notes="Original notes.")
            page.write_text(page.read_text().replace("reviewed_by_human: false", "reviewed_by_human: true")
                            .replace("reviewer:\n", "reviewer: sam\n", 1))
        with open(handler, "a", encoding="utf-8") as fh:
            fh.write("\nA stray remark below the nav.\n")
        src = self.read("app/server.py").replace('            return ""',
                                                 '            log.exception("boom")\n            return ""')
        (self.root / "app/server.py").write_text(src)
        res = self.fragment()
        self.assertEqual(res["reset_reviews"], 1)
        h = handler.read_text()
        self.assertIn("reviewed_by_human: false", h)
        self.assertIn("reviewer: sam", h)                       # history kept
        self.assertIn("stale: true", h)
        self.assertIn("Original notes.", h)
        self.assertIn("A stray remark below the nav.", h)        # moved into a region, not lost
        self.assertEqual(h.count("[!CAUTION]"), 1)               # only render() changed
        self.assertIn("reviewed_by_human: true", serve.read_text())
        # The agent refreshes the notes and clears the flag: the warning disappears.
        handler.write_text(h.replace("stale: true", "stale: false"))
        self.fragment()
        self.assertNotIn("[!CAUTION]", handler.read_text())

    def test_moving_a_function_to_another_file_keeps_its_notes(self):
        moved = "def moved(x):\n" + "".join(f"    x += {i}\n" for i in range(8)) + "    return x\n"
        self.write({
            "a.py": "def keep():\n    return 1\n\n\n" + moved,
            "b.py": "def other():\n    return 2\n",
        })
        self.fragment()
        page = next(p for p in self.md_files("a.py") if "moved" in p.name)
        fill_page(page, notes="Notes about moved().")
        a = self.read("a.py")
        marker_and_fn = a[a.index("# frag:", a.index("def keep")):]
        (self.root / "a.py").write_text(a.replace(marker_and_fn, "").rstrip() + "\n")
        (self.root / "b.py").write_text(self.read("b.py") + "\n\n" + marker_and_fn)
        self.fragment()
        pages = "".join(p.read_text() for p in self.md_files("b.py"))
        self.assertIn("Notes about moved().", pages)
        self.assertFalse(any("moved" in p.name for p in self.md_files("a.py")))

    def test_copy_pasted_marker_gets_a_new_hash(self):
        self.write({"m.py": "def f(a):\n    b = a + 1\n    c = b * 2\n    d = c - 3\n    e = d / 4\n    return e\n"})
        self.fragment()
        text = self.read("m.py")
        (self.root / "m.py").write_text(text + "\n\n" + text.replace("def f", "def g"))
        self.fragment()
        ids = MARKER.findall(self.read("m.py"))
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 2)


@needs_deps
class ChunkingTest(ProjectCase):
    def test_long_function_is_split_with_markers_inside_the_body(self):
        body = "\n".join(f"    v{i} = {i}" + ("\n" if i % 10 == 9 else "") for i in range(150))
        src = f"def big():\n    '''Long.'''\n{body}\n    return v1\n"
        self.write({"big.py": src})
        res = self.fragment(max_block_lines=40)
        text = self.read("big.py")
        self.assertGreaterEqual(len(MARKER.findall(text)), 4)
        self.assertEqual(ast.dump(ast.parse(src)), ast.dump(ast.parse(text)))
        page = self.md_files("big.py")[0].read_text()
        self.assertIn("part 2/", page)
        self.assertGreater(res["blocks"], 3)

    def test_small_functions_are_packed_and_constants_join_a_neighbour(self):
        self.write({"u.py": "import os\n\nX = 1\n\ndef a():\n    return 1\n\ndef b():\n    return 2\n\ndef c():\n    return 3\n"})
        self.fragment()
        names = [p.name for p in self.md_files("u.py")]
        self.assertEqual(names, ["01-imports.md", "02-a-and-2-more.md"])
        self.assertIn("Imports and module setup", (self.out / "u.py/01-imports.md").read_text())

    def test_class_namespaces_and_impls_across_languages(self):
        self.write({
            "cs/S.cs": "using System;\nnamespace Acme {\n  public class S {\n    private int x;\n"
                       "    public S() {}\n    public void A() {\n      x++;\n      x++;\n    }\n"
                       "    public void B() {\n      x--;\n      x--;\n    }\n"
                       "    public void C() {\n      x = 0;\n      x = 1;\n    }\n  }\n}\n",
            "rs/lib.rs": "pub struct S { x: i32 }\nimpl S {\n    pub fn new() -> Self {\n        S { x: 0 }\n    }\n"
                         "    pub fn a(&mut self) {\n        self.x += 1;\n    }\n    pub fn b(&mut self) {\n"
                         "        self.x -= 1;\n    }\n    pub fn c(&self) -> i32 {\n        self.x\n    }\n}\n",
        })
        res = self.fragment()
        self.assertEqual(res["annotation_failed"], [])
        cs = "".join(p.read_text() for p in self.md_files("cs/S.cs"))
        self.assertIn("`S.A()` — method", cs)
        rs = [p.name for p in self.md_files("rs/lib.rs")]
        self.assertIn("02-impl-S.md", rs)


@needs_deps
class DepsTest(ProjectCase):
    def test_links_across_files_and_languages(self):
        self.write({
            "app/config.py": PY_CONFIG, "app/server.py": PY_SERVER,
            "web/format.ts": "export interface User { id: string; name: string }\n\n"
                             "export function formatUser(u: User): string {\n  return `${u.name}`;\n}\n",
            "web/api.ts": "import { formatUser } from \"./format\";\n\nexport function show(u) {\n"
                          "  const s = formatUser(u);\n  return s.trim();\n}\n",
            "store/a.go": "package store\n\ntype Store struct {\n\tm map[string]string\n}\n",
            "store/b.go": "package store\n\nfunc Use(s *Store) int {\n\tx := len(s.m)\n\treturn x\n}\n",
        })
        self.fragment()
        serve = (self.out / "app/server.py/03-serve.md").read_text()
        self.assertRegex(serve, r"\[`load_config\(\)`\]\(\.\./config\.py/02-load_config\.md#frag-[0-9a-f]{8}\)")
        api = "".join(p.read_text() for p in self.md_files("web/api.ts"))
        self.assertIn("../format.ts/", api)
        use = "".join(p.read_text() for p in self.md_files("store/b.go"))
        self.assertIn("../a.go/", use)
        config_page = (self.out / "app/config.py/02-load_config.md").read_text()
        self.assertIn("**Used by:**\n- [`serve()`](../server.py/03-serve.md#frag-", config_page)
        file_readme = (self.out / "app/server.py/README.md").read_text()
        self.assertIn("**Uses files:** [`app/config.py`](../config.py/README.md)", file_readme)


@needs_deps
class ChecksTest(ProjectCase):
    def test_todo_validate_status(self):
        self.write({"app/config.py": PY_CONFIG})
        self.fragment()
        from fraglib.checks import status, todo, validate

        items = todo(self.out)
        self.assertTrue(any(i["type"] == "fragment" and "summary" in i["missing"] for i in items))
        rep = validate(self.out, self.root)
        self.assertEqual([i.message for i in rep.errors], [])
        for page in self.md_files("app/config.py"):
            fill_page(page)
        page = self.md_files("app/config.py")[-1]
        page.write_text(page.read_text().replace("code_health: 7", "code_health: 11")
                        .replace("risk: low", "risk: extreme")
                        .replace("summary: Does a thing", "summary: Reads: config"))
        rep = validate(self.out, self.root)
        messages = " | ".join(i.message for i in rep.errors)
        self.assertIn("code_health", messages)
        self.assertIn("risk", messages)
        self.assertIn("put quotes around the text in these fields", messages)
        # a code change the pages do not know about yet
        (self.root / "app/config.py").write_text(self.read("app/config.py").replace("return data", "return dict(data)"))
        rep = validate(self.out, self.root)
        self.assertTrue(any("code differs" in i.message for i in rep.errors))
        st = status(self.out)
        self.assertEqual(st["totals"]["fragments"], len(self.md_files("app/config.py")))

    def test_cli_smoke(self):
        self.write({"app/config.py": PY_CONFIG})
        r = self.cli("fragment", "app", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(json.loads(r.stdout)["fragments"], 0)
        r = self.cli("todo", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout))
        r = self.cli("validate")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.cli("validate", "--strict")
        self.assertEqual(r.returncode, 1)
        r = self.cli("status", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        marker = MARKER.search(self.read("app/config.py")).group(1)
        r = self.cli("find", marker)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("app/config.py:", r.stdout)
        r = self.cli("strip", "--dry-run")
        self.assertIn("would strip", r.stdout)


if __name__ == "__main__":
    unittest.main()

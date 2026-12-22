import shutil
import subprocess
import sys
import unittest

from helpers import SCRIPTS, ProjectCase, needs_deps

SRC = "theorem two : 1 + 1 = 2 := rfl\n"


@needs_deps
class BatchTest(ProjectCase):
    def batch(self, *args):
        cmd, *rest = args
        return subprocess.run([sys.executable, str(SCRIPTS / "frag_batch.py"), cmd, "-o", str(self.out),
                               "-w", str(self.tmp / "work"), *rest], capture_output=True, text=True)

    def answer(self, pid, notes):
        fields = "summary: 1 + 1 = 2\ncategory: lemma\ncode_health: 9\nrisk: low\nexceptions: first ;; second\n" \
                 "side_effects:\nsecurity_notes:\ntested_by:\nsuggestions:\n"
        path = self.tmp / "work" / "answers.txt"
        path.write_text(f"@@page {pid}\n{fields}@@description\nWhat it is.\n@@block {pid}\nIntro.\n@@notes\n{notes}\n",
                        encoding="utf-8")
        return str(path)

    def test_math_is_made_safe_for_github(self):
        from frag_batch import formulas, tidy_math

        self.assertEqual(tidy_math(r"$\{x<y\}$ and `a < $b`"), r"$\lbrace x\lt y\rbrace$ and `a < $b`")
        self.assertEqual(formulas("cost $5")[1], True)
        self.assertEqual(formulas("`$x` is $x$"), (["x"], False))

    @unittest.skipUnless(shutil.which("node") and shutil.which("npm"), "needs node")
    def test_plan_export_check_apply(self):
        from fraglib.checks import validate

        self.write({"T.lean": SRC})
        self.fragment()
        self.assertEqual(self.batch("plan").returncode, 0)
        self.assertEqual(self.batch("export", "0").returncode, 0)
        sheet = (self.tmp / "work" / "batch-0000.txt").read_text(encoding="utf-8")
        self.assertIn(SRC.strip(), sheet)
        pid = sheet.split("==== PAGE ")[1][:8]
        # stands in for KaTeX: rejects anything that contains "bad"
        katex = self.tmp / "work" / "node_modules" / "katex"
        katex.mkdir(parents=True)
        (katex / "index.js").write_text("exports.renderToString=f=>{if(f.includes('bad'))throw Error('no')}")

        page = self.md_files("T.lean")[0]
        before = page.read_text(encoding="utf-8")
        for notes, complaint in (("$bad$", "LaTeX"), ("`inventedName`", "not in the source"),
                                 ("see L99", "outside this page"), ("$x", "unbalanced")):
            r = self.batch("apply", self.answer(pid, notes))
            self.assertEqual(r.returncode, 1)
            self.assertIn(complaint, r.stdout)
            self.assertEqual(page.read_text(encoding="utf-8"), before)

        r = self.batch("apply", self.answer(pid, r"**Says:** `two`, $1+1=2$, with \lbrace outside math."))
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        after = page.read_text(encoding="utf-8")
        self.assertIn("exceptions: [first, second]", after)
        self.assertIn("reviewed_by_human: false", after)
        self.assertIn(r"`two`, $1+1=2$", after)
        self.fragment()
        self.assertEqual([i.message for i in validate(self.out, self.root).errors], [])
        self.assertIn("$1+1=2$", page.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

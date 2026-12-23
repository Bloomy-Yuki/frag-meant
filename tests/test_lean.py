import re
import unittest

from helpers import ProjectCase, needs_deps

BASIC = '''
/-
Copyright: nobody
-/
import Mathlib

/-! # Big numbers -/

universe u

namespace Toy

variable {K : Type u}

/-- The headline definition.
    An indented line. -/
def IsBig (n : Nat) : Prop := n > 10

@[simp]
theorem isBig_iff (n : Nat) : IsBig n ↔ n > 10 := Iff.rfl

theorem isBig_mono {m n : Nat} (h : m ≤ n) (hm : IsBig m) : IsBig n :=
  Nat.lt_of_lt_of_le hm h

end Toy
'''

MAIN = '''
import Proj.Basic

namespace Toy.Main

section Inner

open Nat in
set_option maxRecDepth 1000 in
/-- Main result. -/
theorem main (n : Nat)
    (hn : 11 ≤ n) (opt : Nat := 0) :
    let k := n + 1
    IsBig k := by
  intro k
  -- a step
  have h1 : 11 ≤ k := by
    exact Nat.le_succ_of_le hn
  have h2 : IsBig 11 := by
    show 11 > 10
    decide
  have h3 := isBig_mono h1 h2
  exact h3

end Inner

axiom cheat : IsBig 0

theorem uses_a_local (IsBig : Nat → Prop) (h : IsBig 3) : IsBig 3 := h

end Toy.Main

#print axioms Toy.Main.main
'''

MARKER_LINE = re.compile(r"(?m)^[ \t]*-- frag:[0-9a-f]{8}\n")


def commands(src):
    from fraglib import lean

    return lean.scan_commands(lean.parse(src))


@needs_deps
class LeanScannerTest(unittest.TestCase):
    def test_lookalikes_in_comments_strings_and_chars(self):
        src = ('/- outer /- nested -/ theorem no1 : False -/\n'
               "def q : Char := '\"'\n"
               "def x' (f' : Nat) := f'\n"
               'def s := "\ntheorem no2 -- not a comment"\n'
               'def r := r#"a "quoted" /- "#\n'
               "theorem yes : True := trivial -- theorem no3\n")
        self.assertEqual([c.heads[0].name for c in commands(src)], ["q", "x'", "s", "r", "yes"])

    def test_namespaces_sections_and_opens(self):
        from fraglib.lean import full_name

        src = ("namespace A.B\nsection S\nopen Foo Bar\ntheorem t1 : True := trivial\nend S\nend A.B\n"
               "noncomputable section\nnamespace C\ndef d := 1\ntheorem _root_.top : True := trivial\nend C\nend\n"
               "theorem t2 : True := trivial\n")
        decls = [c for c in commands(src) if c.heads[0].name]
        self.assertEqual([full_name(c, c.heads[0].name) for c in decls], ["A.B.t1", "C.d", "top", "t2"])
        self.assertEqual([c.opens for c in decls], [("Foo", "Bar"), (), (), ()])

    def test_prefixes_attributes_and_mutual_stay_with_their_declaration(self):
        src = ("open Nat in\n@[simp,\n  norm_cast]\nprivate noncomputable\ndef a := 1\n\n"
               "mutual\ndef even : Nat → Bool\n  | 0 => true\n  | n+1 => odd n\ndef odd : Nat → Bool\n"
               "  | 0 => false\n  | n+1 => even n\nend\n\n"
               "structure P where\n  x : Nat\nderiving Repr\n\nderiving instance BEq for P\n")
        self.assertEqual([(c.kw, [h.name for h in c.heads if h.name]) for c in commands(src)],
                         [("def", ["a"]), ("mutual", ["even", "odd"]), ("structure", ["P"]), ("deriving", [])])

    def test_a_scoped_command_does_not_swallow_the_rest_of_the_file(self):
        cmds = commands("scoped[Toy.Inst] attribute [instance] Toy.a Toy.b\n  Toy.c\n\nopen Toy\n\n"
                        "/-- One. -/\nlemma one : True := trivial\n\nscoped[Toy] notation \"x\" => 1\n\n"
                        "theorem two : True := trivial\n")
        self.assertEqual([c.kw for c in cmds], ["attribute", "open", "lemma", "notation", "theorem"])

    def test_match_arms_in_a_statement_are_not_the_proof(self):
        from fraglib import lean

        tree = lean.parse("theorem t (n : Nat) :\n    f n =\n      match n with\n      | 0 => 1\n"
                          "      | k + 1 => k := by\n  simp\n")
        self.assertEqual(lean.proof_start(tree, lean.scan_commands(tree)[0]), 5)

    def test_statement_ends_where_the_proof_begins(self):
        from fraglib import lean

        cases = {
            "theorem a (x : Nat := 0) :\n    let y := x\n    y = x := by\n  rfl\n": 3,
            "theorem b (x y : Int) :\n    |x - y| =\n    |y - x|\n    := by\n  sorry\n": 3,
            "theorem c : ∀ n : Nat, n = n\n  | 0 => rfl\n  | _ + 1 => rfl\n": 1,
            "theorem d : True := trivial\n": None,
        }
        for src, row in cases.items():
            tree = lean.parse(src)
            self.assertEqual(lean.proof_start(tree, lean.scan_commands(tree)[0]), row, src)


@needs_deps
class LeanPipelineTest(ProjectCase):
    def project(self):
        self.write({"Proj/Basic.lean": BASIC, "Proj/Main.lean": MAIN})

    def page(self, rel, part):
        return next(p for p in self.md_files(rel) if part in p.name).read_text(encoding="utf-8")

    def test_statement_and_proof_are_separate_blocks(self):
        self.project()
        res = self.fragment()
        self.assertEqual((res["annotation_failed"], res["annotation_partial"]), ([], {}))
        self.assertEqual([p.name for p in self.md_files("Proj/Main.lean")],
                         ["01-imports.md", "02-main.md", "03-cheat.md", "04-uses_a_local.md"])
        page = self.page("Proj/Main.lean", "main")
        self.assertIn("## 1 · `main` — statement", page)
        self.assertIn("## 2 · `main` — proof", page)
        self.assertIn("symbols: [Toy.Main.main]", page)
        self.assertIn("```lean4\n", page)
        self.assertRegex(self.read("Proj/Main.lean"), r"IsBig k := by\n  -- frag:[0-9a-f]{8}\n  intro k")
        self.assertRegex(self.read("Proj/Basic.lean"), r"-- frag:[0-9a-f]{8}\n/-- The headline")

    def test_links_follow_namespaces_and_imports_but_not_local_names(self):
        self.project()
        self.write({"Other.lean": "theorem elsewhere : IsBig 3 := sorry\n"})
        self.fragment()
        page = self.page("Proj/Main.lean", "main")
        lines = [ln for ln in page.split("\n") if ln.startswith("<sub>")]
        self.assertIn("[`IsBig`](../Basic.lean/", lines[0])
        self.assertNotIn("isBig_mono", lines[0])            # only the proof uses it
        self.assertIn("[`isBig_mono`](../Basic.lean/", lines[1])
        self.assertNotIn("../Basic.lean/", self.page("Proj/Main.lean", "uses_a_local"))
        self.assertIn("nothing else in this project",       # Other.lean imports nothing
                      self.md_files("Other.lean")[0].read_text(encoding="utf-8"))
        readme = (self.out / "Proj/Main.lean/README.md").read_text(encoding="utf-8")
        self.assertIn("**Uses files:** [`Proj/Basic.lean`]", readme)
        self.assertIn("**External packages:** `Mathlib`",
                      (self.out / "Proj/Basic.lean/README.md").read_text(encoding="utf-8"))

    def test_dot_notation_follows_the_declared_type_of_a_variable(self):
        self.write({"D.lean": """
            namespace New

            structure Data (P : Nat) where
              x : Nat

            def Data.Twist {P : Nat} (D : Data P) : Type := Fin D.x

            def Data.size {P : Nat} (D : Data P) : Nat := D.x

            axiom Data.Twist.order {P : Nat} {D : Data P} (t : D.Twist) : Nat

            axiom unrelated (x : Nat) : x.size = x

            variable {P : Nat} (D : Data P)

            axiom bound (t : D.Twist) : t.order ≤ D.size

            end New
            """})
        self.fragment()
        page = self.page("D.lean", "bound")
        for name in ("Data.Twist`", "Data.size`", "Data.Twist.order`"):
            self.assertIn(name, page)
        self.assertNotIn("Data.size", self.page("D.lean", "unrelated"))

    def links(self, rel, part):
        """The names under **Depends on** of a page."""
        text = self.page(rel, part).split("**Used by:**")[0].split("**Depends on:**")[1]
        return {n for bullet in re.findall(r"^- \[(.*?)\]\(", text, re.M) for n in re.findall(r"`([^`]+)`", bullet)}

    def test_a_namespace_opened_inside_another_one(self):
        self.write({"N.lean": """
            namespace Floors.Groups

            theorem weyl (n : Nat) (h : n > 3) : n > 2 := Nat.lt_of_succ_lt h

            end Floors.Groups

            namespace Main
            open Floors Groups

            theorem uses_it (n : Nat) (h : n > 3) : n > 2 :=
              weyl n h

            end Main

            open scoped Floors.Groups in
            theorem only_notation (n : Nat) (h : n > 3) : n > 2 :=
              weyl n h
            """})
        self.fragment(small_lines=0)
        self.assertEqual(self.links("N.lean", "uses_it"), {"weyl"})
        self.assertIn("nothing else in this project", self.page("N.lean", "only_notation"))

    def test_using_a_variable_links_its_type(self):
        self.write({"V.lean": """
            structure Params where
              q : Nat
              big : q > 5

            structure Data (P : Params) where
              x : Nat
              small : x < P.q

            section
            variable (P : Params) (D : Data P)

            theorem with_data (h : D.x > 2) (k : D.x > 1) :
                D.x > 1 := by
              exact k

            theorem shadowed (D : Nat) (h : D > 2) (k : D > 1) :
                D > 1 := by
              exact k

            theorem without (n : Nat) (h : n > 2) (k : n > 1) :
                n > 1 := by
              exact k

            end
            """})
        self.fragment(small_lines=0)
        self.assertEqual(self.links("V.lean", "with_data"), {"Params", "Data"})
        for name in ("shadowed", "without"):
            self.assertIn("nothing else in this project", self.page("V.lean", name))

    def test_a_member_of_something_without_a_written_type(self):
        self.write({"Lib.lean": """
            structure Data where
              level : Nat
              x : Nat

            structure Other where
              y : Nat

            axiom Data.prime_bound (D : Data) : D.x > 1

            axiom Data.level (D : Nat) : D = D

            axiom Data.two_owners (D : Data) : D.x > 1

            axiom Other.two_owners (D : Other) : D.y > 1

            axiom Data.from_library (D : Data) : D.x > 1

            axiom exists_data : ∃ D : Data, D.x > 5
            """, "Early.lean": """
            theorem early (h : Foreign.Thing) (k : True) :
                True := by
              exact (Foreign.make h).from_library
            """, "Use.lean": """
            import Lib

            theorem unpacked (n : Nat) (h : n > 3) :
                True := by
              obtain ⟨D, hD⟩ := exists_data
              exact D.prime_bound D.level D.two_owners D.from_library

            theorem from_call (n : Nat) (h : n > 3) :
                True := by
              exact (exists_data n).prime_bound

            theorem from_foreign_call (n : Nat) (h : n > 3) :
                True := by
              exact (Foreign.make n).prime_bound

            theorem typed_have (n : Nat) (h : n > 3) :
                True := by
              have D : Data := sorry
              exact D.two_owners
            """, "Unrelated.lean": """
            theorem cannot_see_it (n : Nat) (h : n > 3) :
                True := by
              obtain ⟨D, hD⟩ := something
              exact D.unseen_name

            axiom Late.unseen_name : True
            """})
        self.fragment(small_lines=0)
        self.assertEqual(self.links("Use.lean", "unpacked"), {"exists_data", "Data.prime_bound"})
        self.assertEqual(self.links("Use.lean", "from_call"), {"exists_data", "Data.prime_bound"})
        self.assertIn("nothing else in this project", self.page("Use.lean", "from_foreign_call"))
        self.assertEqual(self.links("Use.lean", "typed_have"), {"Data", "Data.two_owners"})
        self.assertIn("nothing else in this project", self.page("Unrelated.lean", "cannot_see_it"))

    def test_only_marker_lines_are_added_and_strip_restores_the_file(self):
        self.project()
        before = {p: self.read(p) for p in ("Proj/Basic.lean", "Proj/Main.lean")}
        self.fragment(max_block_lines=5)
        for rel, text in before.items():
            self.assertNotEqual(self.read(rel), text)
            self.assertEqual(MARKER_LINE.sub("", self.read(rel)), text)
        res = self.fragment(max_block_lines=5)
        self.assertEqual((res["md_written"], res["source_files_annotated"]), ([], []))
        from fraglib.checks import validate
        from fraglib.pipeline import load_config, strip_markers

        self.assertEqual([i.message for i in validate(self.out, self.root).errors], [])
        strip_markers(load_config(self.out), [])
        self.assertEqual({p: self.read(p) for p in before}, before)

    def test_large_single_file_proofs_are_not_skipped(self):
        self.write({"Big.lean": "theorem t : True := trivial\n" + "-- padding\n" * 100_000})
        self.assertEqual(self.fragment()["skipped"], [])


@needs_deps
class BlockCommentTest(ProjectCase):
    def test_a_doc_comment_stays_with_the_function_below_it(self):
        body = "".join(f"  const v{i} = a;\n" for i in range(7)) + "  return a;\n}\n"
        src = f"/** One. */\nexport function one(a) {{\n{body}\n/**\n * Two: documented.\n */\nexport function two(a) {{\n{body}"
        self.write({"m.js": src})
        self.fragment()
        self.assertRegex(self.read("m.js"), r"// frag:[0-9a-f]{8}\n/\*\*\n \* Two")
        self.assertIn("Two: documented.", self.md_files("m.js")[1].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

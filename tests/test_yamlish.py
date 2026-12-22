import unittest

from helpers import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)

from fraglib.yamlish import FrontMatter, emit, split_document


class YamlishTest(unittest.TestCase):
    def test_reads_the_supported_subset(self):
        fm = FrontMatter.parse("\n".join([
            "# a comment",
            "reviewed_by_human: false",
            "reviewer:",
            "summary: Loads the config  # trailing comment",
            "quoted: \"a: b # not a comment\"",
            "single: 'it''s'",
            "category: [io, config, \"a, b\"]",
            "code_health: 7",
            "ratio: 0.5",
            "exceptions:",
            "  - first",
            "  - second item that",
            "    wraps onto the next line",
            "side_effects:",
            "- unindented item",
            "notes: |",
            "  line one",
            "  line two",
            "wrapped:",
            "  plain scalar on",
            "  two lines",
            "suggestions: [",
            "  \"one\", two]",
            "empty_list: []",
        ]))
        self.assertEqual(fm.errors, [])
        self.assertIs(fm.get("reviewed_by_human"), False)
        self.assertIsNone(fm.get("reviewer"))
        self.assertEqual(fm.get("summary"), "Loads the config")
        self.assertEqual(fm.get("quoted"), "a: b # not a comment")
        self.assertEqual(fm.get("single"), "it's")
        self.assertEqual(fm.get("category"), ["io", "config", "a, b"])
        self.assertEqual(fm.get("code_health"), 7)
        self.assertEqual(fm.get("ratio"), 0.5)
        self.assertEqual(fm.get("exceptions"), ["first", "second item that wraps onto the next line"])
        self.assertEqual(fm.get("side_effects"), ["unindented item"])
        self.assertEqual(fm.get("notes"), "line one\nline two\n")
        self.assertEqual(fm.get("wrapped"), "plain scalar on two lines")
        self.assertEqual(fm.get("suggestions"), ["one", "two"])
        self.assertEqual(fm.get("empty_list"), [])

    def test_set_rewrites_only_that_key(self):
        text = "a: 1  # keep me\nb:\n  - x\n  - y\nc: three"
        fm = FrontMatter.parse(text)
        fm.set("b", ["z"])
        self.assertEqual(fm.text(), "a: 1  # keep me\nb: [z]\nc: three")
        fm.set("d", True, after="a")
        self.assertEqual(fm.text().split("\n")[1], "d: true")

    def test_emit_quotes_what_yaml_would_misread(self):
        self.assertEqual(emit("id", "1731e834"), ['id: "1731e834"'])
        self.assertEqual(emit("id", "12345678"), ['id: "12345678"'])
        self.assertEqual(emit("id", "7f3a9c21"), ["id: 7f3a9c21"])
        self.assertEqual(emit("s", "a: b"), ['s: "a: b"'])
        self.assertEqual(emit("s", "yes"), ['s: "yes"'])
        self.assertEqual(emit("s", None), ["s:"])
        self.assertEqual(emit("l", []), ["l: []"])
        long = ["x" * 50, "y"]
        self.assertEqual(emit("l", long)[0], "l:")
        for value in ("1731e834", "a: b", "yes", "plain", "", "with # hash"):
            fm = FrontMatter.parse("\n".join(emit("k", value)))
            self.assertEqual(fm.get("k") if value != "" else fm.get("k", ""), value)

    def test_apostrophes_inside_words_do_not_swallow_the_next_keys(self):
        fm = FrontMatter.parse("suggestions: [don't retry, foo'_le, 'a, b']\nrisk: low")
        self.assertEqual(fm.get("suggestions"), ["don't retry", "foo'_le", "a, b"])
        self.assertEqual(fm.get("risk"), "low")

    def test_split_document(self):
        fm, body = split_document("---\na: 1\n---\n# Title\n")
        self.assertEqual(fm, "a: 1")
        self.assertEqual(body, "# Title\n")
        self.assertEqual(split_document("# no frontmatter"), (None, "# no frontmatter"))


if __name__ == "__main__":
    unittest.main()

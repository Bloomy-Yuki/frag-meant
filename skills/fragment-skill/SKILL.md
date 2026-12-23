---
name: fragment-skill
description: Turn a codebase, especially AI-generated code, into a reviewable "fragment tree". The tree is a folder of markdown files that mirrors the source, with one page per function, class or import group. Each page has YAML frontmatter (reviewed_by_human, code_health 1-10, exceptions, risk, side effects ...), links to the code it depends on and the code that uses it, and a short explanation under every code block. Each snippet in the source gets a matching `frag:<hash>` comment. Use this whenever someone wants to review, audit, understand, onboard onto or troubleshoot code they did not write (AI output, a large PR, an unfamiliar repo), wants to dissect or audit a Lean 4 proof or formalization, asks to "fragment", "chunk", "break down" or "map" code for human review, wants per-function review tracking or review notes, or says something like "explain this codebase piece by piece so I can check it", even if they never say "fragment".
license: MIT
compatibility: Needs Python 3.11+ with tree-sitter and tree-sitter-language-pack, plus numpy for the 3D graph page. Grammars (about 30 MB) are downloaded on first use.
---

# Fragment code for human review

People reviewing AI-written code get lost in it. They don't know what a piece of
code is for, what it touches, or what can go wrong with it. This skill breaks the code
into small pages a person can review one at a time. Your job is to read the code and
write down what a reviewer needs. The reviewer's job is to judge it. Keep that division
of labour in mind: you describe, assess and flag, and only a human marks code as reviewed.

## What gets produced

```
fragments/                         <- output (default: <project root>/fragments)
├── README.md                      <- dashboard: progress, "needs attention", map
├── frag.json                      <- settings + tracked paths (keeps re-runs consistent)
├── frag-graph.html                <- all pages and their links as a 3D graph, for the browser
└── src/                           <- one folder per source folder
    ├── README.md                  <- folder overview
    └── server.py/                 <- one folder per source file
        ├── README.md              <- file overview + table of its fragments
        ├── 01-imports.md          <- one page per unit, in source order
        ├── 02-Server.md           <- a class: header block + one block per method
        └── 03-serve.md
```

Each page starts with frontmatter, then a short description, then **Depends on /
Used by** links, then the code blocks. Under each code block are its `frag:<hash>`, its
line range and your notes. When a page has several blocks, each also has a one-line intro
above it. In the source, the same hash sits in a comment above the snippet
(`# frag:3f9a1c2e`, `// frag:3f9a1c2e`, Go: `//frag:3f9a1c2e`), so the reviewer can jump
between code and notes. The full format is in [references/format.md](references/format.md).

The scripts do everything mechanical: splitting, hashing, inserting markers, links,
indexes, and keeping your writing when the code changes. You never create or move these
files by hand.

## Before the first run

1. **Agree on scope.** Fragment what the user asked about. If they said "the repo", use
   the source folders and leave out vendored, generated and build output (the script
   already skips the common ones and respects `.gitignore`).
2. **Say that the source will change.** The first run adds one comment line per snippet
   to the source files. Check `git status`. Ideally the tree is clean or committed, so the
   markers show up as a reviewable diff and can be reverted. If the user does not want the
   source touched, use `--no-annotate`. The hashes then exist only in the markdown.
3. **Check the dependencies.** Run `python3 <skill-dir>/scripts/frag.py doctor`. If it
   reports them missing, tell the user and run
   `python3 <skill-dir>/scripts/frag.py doctor --install`. That creates a private venv in
   `~/.cache/frag-meant/`, and `frag.py` uses it automatically afterwards. (`uv run
   <skill-dir>/scripts/frag.py ...` also works.)

`<skill-dir>` is the folder this SKILL.md is in. Use its absolute path, and run the
commands from the project root.

## Workflow

### 1. Generate the skeleton

```bash
python3 <skill-dir>/scripts/frag.py fragment src lib/tools.py
```

The summary tells you how many files and fragments it made and which source files got
markers. If it says markers were `left out` or `not written` for a file, the script refused
to place them because the file would not have parsed the same afterwards (usually there was
a syntax error already). The pages still exist. Mention this to the user.

### 2. Fill in every fragment

First read [references/review-guide.md](references/review-guide.md). It explains every
field, has the rubrics for `code_health` and `risk`, a checklist for AI-written code and a
worked example.

**Lean files:** the fields mean something different for a proof. Read
[references/lean-guide.md](references/lean-guide.md) as well before you fill in a `.lean` page.

Run `python3 <skill-dir>/scripts/frag.py unused` once before you start. It lists code that nothing
seems to use, found by name. Check each entry by reading (is it public API, or called in a way the
text does not show?), and if it holds, say so in the page's `suggestions`: "Nothing uses it:
delete it, or say what it is for".

`frag.py todo` lists what is still empty. Work through it one source file at a time:

1. Read the source file. The `frag:` comments in it show which hash each snippet has. Follow
   the **Depends on** links until you understand what the code is for, and look at
   **Used by** to see who relies on it.
2. `python3 <skill-dir>/scripts/frag.py export src/server.py > <file.json>` writes all pages
   of that file into one JSON file, with every hash in place and `null` where something is
   missing. Keep it outside the project. Replace the nulls:

   ```json
   {
     "src/server.py/02-Server.md": {
       "summary": "Serves the loaded config on every GET.",
       "category": ["api", "error-handling"],
       "code_health": 4,
       "risk": "medium",
       "exceptions": ["render() fails: the client gets status 200 with an empty body"],
       "side_effects": ["Writes the HTTP response"],
       "security_notes": [],
       "tested_by": [],
       "suggestions": ["Return 500 when render() fails, and log the exception"],
       "description": "Request handler of the config server. Look at `render()` first: it swallows every exception.",
       "blocks": {
         "1731e834": {
           "intro": "Answers every GET request.",
           "notes": "Calls `render()` and always sends status 200.\n\n- **Can do:** answer any path.\n- **Limits:** no routing, no error status."
         }
       }
     },
     "src/server.py/README.md": {"description": "..."}
   }
   ```

3. `python3 <skill-dir>/scripts/frag.py fill <file.json>` writes it back into the pages.

`fill` checks everything first and writes nothing if something is wrong. It also takes care
of YAML quoting and tells you when a text is too long. Whatever you leave out or leave as
`null` stays as it is, so you can fill a page in steps. To revise pages later, `export` them
again. Editing them by hand works too.

A page is done when it has all nine assessment fields (`summary` to `suggestions`; `[]`
means "nothing to report", an empty value means "not written yet"), a description, and
notes for every block. Blocks need an intro only where `export` shows one. On a page with a
single block, `notes` sits next to `description` instead of under `blocks`.

Write the README descriptions last: files, then folders, then the root. The scripts already
fill in the ones that have nothing to add, such as a folder with a single entry.

### 3. Refresh and validate

```bash
python3 <skill-dir>/scripts/frag.py fragment             # no paths: refresh everything tracked
python3 <skill-dir>/scripts/frag.py validate --strict
```

Refreshing copies your `code_health` / `risk` values and summaries into the dashboards and
resolves the links you wrote. It is always safe to repeat and keeps everything you wrote.
Then fix every error that `validate` reports. A warning means that a text is too long or
will go stale. (Without `--strict`, unwritten fields are only warnings too.)

### 4. Hand over

Tell the user where to start (`fragments/README.md`, then its **needs attention** table),
the few most important findings (lowest health, highest risk, likely bugs), and how
review tracking works: they set `reviewed_by_human: true`, `reviewer` and `reviewed_at`
in a page's frontmatter and re-run `frag.py fragment`. Point them to
`fragments/frag-graph.html` as well: opened in a browser, it shows every page and its links as
a 3D graph (a click on a dot shows its summary, categories and links, and pages can be colored
and filtered by risk, code health and so on). Do not run `frag.py publish --push` unless the user
asks for it: it makes the graph public. Also mention that `frag.py strip`
takes the markers out of the source again. The pages keep their hashes and notes.

## Rules, and why they matter

- **Leave `reviewed_by_human`, `reviewer`, `reviewed_at` and `review_notes` alone.** They
  record a person's judgment. If you set them, the dashboard claims a review that never
  happened, and that is worse than no tool at all.
- **Write only in your places:** the assessment fields of the frontmatter and the
  `description`, `intro` and `notes` regions (between `<!-- frag:... -->` markers). The
  rest of the page is regenerated on every run. Text you put elsewhere gets moved into the
  nearest region, and generated frontmatter keys are overwritten.
- **Do not change the code, and do not move or edit the `frag:` comments.** You are
  documenting the code for a reviewer, not fixing it. Fixes go in `suggestions`. If the
  user asks you to fix something, do it as a separate step, then re-run `frag.py fragment`
  so the pages follow the change.
- **Be concrete and grounded.** Every claim should come from code you read. Name the
  input, the condition, the exception. If you suspect something but can't confirm it, write
  "Verify: ..." instead of stating it as fact. A wrong explanation costs a reviewer more
  than a missing one.
- **Be brief.** The reviewer should get through a page faster than through the bare code.
  Explain a finding once, in the notes of the block it is in. The description and the
  frontmatter only name it in a few words. `validate` warns about texts that are too long.
- **Point at code by quoting or linking it, not by line number.** `L42` is wrong as soon as
  somebody adds a line above it. Quote the code (`except Exception`) or link the snippet by
  its hash: `[resolve()](#frag-3cd91f65)`. The next `frag.py fragment` turns that into a
  link to the right page and keeps it right when pages are renamed.
- **Use one scale everywhere.** A 6 means the same thing in every file, so the dashboard
  can be sorted by it. Don't inflate scores: code with a probable bug scores 5 or lower.

## When the code changes

Run `frag.py fragment` again. Snippets whose code changed are marked: the page gets
`stale: true`, the block heading gets a ⚠ and a caution note, and `reviewed_by_human`
goes back to `false` for that page only. New code gets new pages. Moved code keeps its
notes, and so does code that lost its marker, for example because an agent rewrote the
file. The notes of deleted code are removed, and the summary says which ones.

`frag.py todo` lists the stale pages and which of their blocks changed. Update the text,
set `"stale": false` in the same `fill`, and run `frag.py fragment` once more to clear the
warnings.

## Large codebases

Hand out the work by folder. Give each sub-agent the absolute path of this skill, the
fragment folders it owns, and the instruction to follow `references/review-guide.md` and
never touch the review fields. `fill` only touches the pages it is given, so sub-agents can
work at the same time; `fragment` and `strip` should be run by one agent only. When all are
done, that agent writes the folder and root README descriptions and runs `fragment` and
`validate` for the whole tree. Start with the code the user cares about most, or with entry
points and anything that touches money, auth, data deletion or concurrency.

For Lean, `scripts/frag_batch.py` is much cheaper than editing pages one by one: `plan` and
`export` make worksheets, each agent follows
[references/lean-batch-brief.md](references/lean-batch-brief.md) and writes one answer file,
and `check` / `apply` test the LaTeX, names and line numbers before anything is written
(needs `npm install katex` in the work folder). Try one batch and read it before starting many.

## Command reference

| Command | What it does |
|---|---|
| `frag.py doctor [--install] [--prefetch DIR]` | check deps, install them into a private venv, download grammars |
| `frag.py fragment [PATHS] [--dry-run] [--no-annotate]` | build or refresh pages and markers (no paths: refresh what is tracked) |
| `frag.py todo [--json] [--limit N]` | what still needs writing, including stale pages |
| `frag.py export [NAMES] [--todo]` | the pages' texts and assessments as JSON, `null` where missing |
| `frag.py fill FILE.json [--dry-run]` | write that JSON back into the pages |
| `frag.py validate [--strict] [--json]` | values, structure, links, and whether the pages still match the source |
| `frag.py status [--files]` | review progress, average health, risk counts |
| `frag.py find HASH` | the page and the source line for a hash |
| `frag.py unused [PATHS] [--all] [--json]` | functions, classes and methods that nothing, or only tests, seem to use (works without a fragment tree) |
| `frag.py graph [--open] [--link-base URL]` | build the 3D graph page, `frag-graph.html`; `fragment` does it too, unless `--no-graph` was given |
| `frag.py publish [--push] [--allow-private]` | prepare a GitHub Pages site for the graph page; `--push` puts it online |
| `frag.py strip [PATHS]` | remove the `frag:` markers from the source; `fragment --annotate` puts them back |

Tuning (saved in `frag.json`, so later runs use the same values): `--max-block-lines`
(default 80: longer functions are split into parts), `--small-lines` (default 6:
functions this short are packed several to a page), `--max-md-lines` (default 300),
`--langs python,go`, `--all-langs` (also HTML/CSS/YAML ...), `--exclude GLOB`.

## Troubleshooting

- **`deps MISSING` / exit code 3**: run `frag.py doctor --install`, or install
  `scripts/requirements.txt` into the Python you are using.
- **Grammar download fails**: the first use of each language downloads a grammar bundle,
  so check the network or proxy, then run `frag.py doctor --prefetch .`.
- **A file is missing from the tree**: it may be in an unsupported or opt-in language
  (see `fraglib/languages.py`), ignored by git, generated or minified, or over 1 MB (Lean: 32 MB). The
  root README lists the files that were skipped for a reason other than language.
- **"frag-graph.html was not updated"**: numpy is missing. Run `frag.py doctor --install`.
  Everything else works without it.
- **Pages too big or too small**: adjust `--max-block-lines` / `--small-lines` and re-run.
  The notes follow the hashes.
- **validate says "code differs"**: the source changed after the last run. Run
  `frag.py fragment`.

---
name: fragment-skill
description: Turn a codebase, especially AI-generated code, into a reviewable "fragment tree". The tree is a folder of markdown files that mirrors the source, with one page per function, class or import group. Each page has YAML frontmatter (reviewed_by_human, code_health 1-10, exceptions, risk, side effects ...), links to the code it depends on and the code that uses it, and a short explanation under every code block. Each snippet in the source gets a matching `frag:<hash>` comment. Use this whenever someone wants to review, audit, understand, onboard onto or troubleshoot code they did not write (AI output, a large PR, an unfamiliar repo), wants to dissect or audit a Lean 4 proof or formalization, asks to "fragment", "chunk", "break down" or "map" code for human review, wants per-function review tracking or review notes, or says something like "explain this codebase piece by piece so I can check it", even if they never say "fragment".
license: MIT
compatibility: Needs Python 3.11+ with tree-sitter and tree-sitter-language-pack. Grammars (about 40 MB) are downloaded on first use.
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
└── src/                           <- one folder per source folder
    ├── README.md                  <- folder overview
    └── server.py/                 <- one folder per source file
        ├── README.md              <- file overview + table of its fragments
        ├── 01-imports.md          <- one page per unit, in source order
        ├── 02-Server.md           <- a class: header block + one block per method
        └── 03-serve.md
```

Each page starts with frontmatter, then a short description, then **Depends on /
Used by** links, then the code blocks. Each code block has a one-line intro above it,
its `frag:<hash>` and line range underneath, and your notes after that. In the source,
the same hash sits in a comment directly above the snippet (`# frag:3f9a1c2e`,
`// frag:3f9a1c2e`, Go: `//frag:3f9a1c2e`), so the reviewer can jump between code and
notes. The full format is in [references/format.md](references/format.md).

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
markers. If a file says `markers not written`, the script refused to touch it, because
the file would not have parsed the same afterwards (usually a syntax error that was
already there). Its pages still exist. Mention this to the user.

### 2. Fill in every fragment

`frag.py todo` lists what is still empty (`--json` for a machine-readable list). For each
fragment page:

1. Read its code blocks. Open the **Depends on** pages, or the source around it, until you
   understand what the code is for and how it is used. Check **Used by** to see who relies
   on it.
2. Fill the assessment fields in the frontmatter: `summary`, `category`, `code_health`,
   `risk`, `exceptions`, `side_effects`, `security_notes`, `tested_by`, `suggestions`.
   Use `[]` when a list really has nothing in it. An empty value means "not done yet".
3. Replace every `TODO(agent)` in the description (top of the page) and in each block's
   intro (one line above the code) and notes (below the code: what it does, then
   **Can do** / **Limits**, plus a callout when something is actually wrong).

How to judge and what to write, including the `code_health` and `risk` rubrics, a
checklist for AI-written code, and a worked example, is in
[references/review-guide.md](references/review-guide.md). Read it before your first
fragment.

**Lean files:** the fields mean something different for a proof. Read
[references/lean-guide.md](references/lean-guide.md) as well before you fill in a `.lean` page.

After the fragments, write the README descriptions: files first, then folders, then the
root. A summary is easier to write once the details are done.

### 3. Validate and refresh

```bash
python3 <skill-dir>/scripts/frag.py validate        # errors = broken values or structure
python3 <skill-dir>/scripts/frag.py fragment        # no paths: refresh everything tracked
```

Fix every error. Warnings mean something is still unwritten; `validate --strict` turns
them into errors, so use it for the final check. Re-running `fragment` is safe and
idempotent. It puts your `code_health`/`risk` values into the dashboards and keeps
everything you wrote.

### 4. Hand over

Tell the user where to start (`fragments/README.md`, then its **needs attention** table),
the few most important findings (lowest health, highest risk, likely bugs), and how
review tracking works: they set `reviewed_by_human: true`, `reviewer` and `reviewed_at`
in a page's frontmatter and re-run `frag.py fragment`. Also mention that
`frag.py strip` removes the markers from the source when they are done.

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
- **Be concrete and grounded.** Every claim should come from code you read. Name the line
  (`L42`), the input, the exception. If you suspect something but can't confirm it, write
  "Verify: ..." instead of stating it as fact. A wrong explanation costs a reviewer more
  than a missing one.
- **Be brief.** A page should take less time to read than the code it describes. Don't
  narrate the code line by line. Say what it is for, what it assumes, and what can go wrong.
- **Use one scale everywhere.** A 6 means the same thing in every file, so the dashboard
  can be sorted by it. Don't inflate scores: code with a probable bug scores 5 or lower.

## When the code changes

Run `frag.py fragment` again. Snippets whose code changed are marked: the page gets
`stale: true`, the block heading gets a ⚠ and a caution note, and `reviewed_by_human`
goes back to `false` for that page only. New code gets new pages, and pages for deleted
code are removed. Moved code (with its marker) keeps its notes. `frag.py todo` lists the
stale pages. Update their notes and frontmatter, set `stale: false`, and run
`frag.py fragment` once more to clear the warnings.

## Large codebases

Hand out the work by folder. Give each sub-agent the absolute path of this skill, the
fragment folders it owns, and the instruction to follow
`references/review-guide.md` and never touch the review fields. When they are done, one
agent writes the folder and root README descriptions and runs `validate` and `fragment`
for the whole tree. For Lean, `scripts/frag_batch.py` is much cheaper than editing pages one by
one: `plan` and `export` make worksheets, each agent follows
[references/lean-batch-brief.md](references/lean-batch-brief.md) and writes one answer file, and
`check` / `apply` test the LaTeX, names and line numbers before anything is written (needs
`npm install katex` in the work folder). Try one batch and read it before starting many. Start with the code the user cares about most, or with entry points
and anything that touches money, auth, data deletion or concurrency.

## Command reference

| Command | What it does |
|---|---|
| `frag.py doctor [--install] [--prefetch DIR]` | check deps, install them into a private venv, download grammars |
| `frag.py fragment [PATHS] [--dry-run] [--no-annotate]` | build or refresh pages and markers (no paths: refresh what is tracked) |
| `frag.py todo [--json] [--limit N]` | what still needs writing, including stale pages |
| `frag.py validate [--strict] [--json]` | value types, structure, and whether pages still match the source |
| `frag.py status [--files]` | review progress, average health, risk counts |
| `frag.py find HASH` | the page and the source line for a hash |
| `frag.py strip [PATHS]` | remove all `frag:` markers from the source |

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
- **Pages too big or too small**: adjust `--max-block-lines` / `--small-lines` and re-run.
  The notes follow the hashes.
- **validate says "code differs"**: the source changed after the last run. Run
  `frag.py fragment`.

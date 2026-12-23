<p align="center">
  <img src="frag-goat.png" width="192" alt="The frag-meant goat: a small red pixel-art goat with big curled horns">
</p>

# frag-meant

**`fragment-skill`: an agent skill that breaks code into small, reviewable markdown
fragments, so people can review AI-written code faster and troubleshoot it without
getting lost.**

Point your coding agent at a codebase and it produces a *fragment tree*: a folder of
markdown that mirrors your source, with one page per function, class or import group.
Each page carries:

- **YAML frontmatter** for review tracking and triage: `reviewed_by_human`,
  `code_health` (1-10), `risk`, `exceptions` (what can break the code), `side_effects`,
  `security_notes`, `tested_by`, `suggestions`, plus a reviewer log
- **Links** to the pages of the code it depends on, and of the code that uses it
- **The code itself**, split into blocks. Each block has a short explanation below it: what
  it does, what it can do, and where its limits are
- **A unique hash under every block** (`frag:3f9a1c2e`). The same hash is written as a
  comment directly above that snippet in the source, so code and review notes point at
  each other

Python scripts do the mechanical part: parsing with tree-sitter, splitting, hashing,
inserting markers, linking, indexing, and keeping everything in sync when the code
changes. The agent writes the explanations and the assessment. A human does the review.

```
your-project/
├── src/server.py              # gets one-line markers:  # frag:1731e834
└── fragments/
    ├── README.md              # dashboard: progress, "needs attention", map
    ├── frag-graph.html        # the same pages as a 3D graph
    └── src/
        ├── README.md          # folder overview
        └── server.py/
            ├── README.md      # file overview + table of fragments
            ├── 01-imports.md
            ├── 02-Handler.md  # class: header block + one block per method
            └── 03-serve.md
```

See a complete, filled-in example in **[`examples/shortener/fragments`](examples/shortener/fragments/README.md)**
(a small AI-written URL shortener with a few realistic flaws).

## What a fragment looks like

````markdown
---
reviewed_by_human: false
reviewer:
reviewed_at:
review_notes:
summary: Serves the loaded config on every GET.
category: [api, error-handling]
code_health: 4
risk: medium
exceptions:
  - "render() fails: the client gets status 200 with an empty body"
side_effects: [Writes the HTTP response]
security_notes: []
tested_by: []
suggestions: ["Return 500 when render() fails, and log the exception"]
stale: false
id: 04ede872
source: app/server.py
lines: 14-31
...
---
# `Handler` · class

Request handler of the config server. Look at `render()` first: it swallows every
exception, and the client can't tell.

**Depends on:** nothing else in this project.
**Used by:** [`serve()`](03-serve.md#frag-12b8e5c8)

## 2 · `Handler.do_GET()` — method

Answers every GET request.

```python
    def do_GET(self):
        body = self.render()
        ...
```
<sub>`frag:1731e834` · L20–24 · uses [`Handler.render()`](#frag-f1f0972e)</sub>

Calls `render()` and always sends status 200.

- **Can do:** answer any GET path with the current config.
- **Limits:** no routing, no error status.
````

## The 3D graph

**Live example: [a Lean 4 proof with 19,659 pages](https://bloomy-yuki.github.io/grh-fragmented/)**

`fragments/frag-graph.html` shows the whole tree as a graph you can fly through: one dot per
page, one line per **Depends on** link. Open it in a browser. It needs no server and loads
nothing from the internet.

- **Drag** to turn, **right-drag** to move sideways, **scroll** to zoom to the pointer,
  **W A S D** to fly, **/** to search.
- **Click a dot** for a sidebar with its summary, categories, a link to its `.md` page, what it
  depends on and what depends on it. The address in the browser then links to that page.
- **Follow all links** from a page, or to it, directly and through other pages. The rest can be
  dimmed or hidden. **Find a path** shows the shortest chain of links between two pages.
- **Color folders:** choose *Color by: folder* and pick the folders and files you care about. The
  rest stays gray, and a folder inside another one can have its own color.
- **Color by** review status, risk, code health, category and the other frontmatter fields. Click a
  color in the legend to change it. Your browser remembers your folders and colors.
- **Show only** some folders, or pages with certain values in those fields. Values of one field
  add up, and a page has to pass every field you use.
- **Group by folder** rearranges the dots so that folders stay together as well. By default
  only the links decide where a dot goes.

`frag.py fragment` keeps it up to date, and `frag.py graph --open` builds and shows it.
`frag.py fragment --no-graph` turns it off.

It is built for large trees. On an Apple M1, a generated graph with 1,000,000 pages
and 2.9 million links opens in about a second from disk and turns at 60 frames per second in
Chrome, and a real tree with 19,659 pages is one 1.3 MB file. On slower graphics cards it draws
fewer dots and links while you move and completes the picture when you stop. Above 4 MB of
data the page needs the folder `frag-graph/` next to it.

The links are the ones on the pages, so they show what the text of the code says and not
everything a compiler or proof checker uses (see [How it works](#how-it-works)).

**Put it online:** GitHub shows the source of an HTML file, not the page. `frag.py publish` prepares
a GitHub Pages site with only the graph page: it writes a workflow and points the page's links at
your repository. `frag.py publish --push` also commits these files, turns Pages on and pushes (it
needs the [GitHub CLI](https://cli.github.com)). A Pages site is normally open to everyone, so for a
private repository it stops unless you add `--allow-private`. For any other web address, use
`frag.py graph --link-base URL`.

## Finding unused code

AI-written code often leaves functions behind that nothing calls. `frag.py unused` lists them in
seconds, without an AI and without fragmenting anything first:

```
$ frag.py unused
Nothing seems to use (4):
  shortener/store.py:82  method LinkStore.purge_older_than
  web/client.ts:36       function getStats  (public)
  ...
Only tests seem to use (2):
  shortener/codes.py:20  function encode_id
  ...
Only used by something in this list (3):
  web/client.ts:9   interface LinkStats  (public; used by getStats)
  ...
```

It searches by name: something counts as used when other code, a template or a config file mentions
it. Comments and documentation don't count, and what a framework calls by itself (`main`,
`@app.route`, overridden methods ...) is left out. So it misses things, above all when two of them
share a name, but its list is short. On a proof with 803 files it listed 334 declarations. Lean's own
data covers 333 of them, and the main theorems need none. That is 64% of what they don't need.

**Look before you delete.** A library's public functions and a proof's final theorems show up too,
and so does code that is called in a way the text does not show. It checks Python, JavaScript,
TypeScript, Go, Rust, Java, Kotlin, Scala, C#, C, C++, Swift, Dart, PHP, Ruby, shell scripts, Lua,
Elixir (private functions) and Lean.

## Lean 4 proofs

`.lean` files work out of the box, which makes this useful for taking apart large
machine-written proofs. Lean's kernel already checks that a proof proves its statement.
What it cannot check is whether the statement says what the paper or press release claims,
so the pages are built around that question:

- **Statement and proof are separate blocks**, each with its own hash and its own `uses`
  links. You can read every statement and skip the proofs, or the other way round.
- **Links resolve names the way Lean does** (namespaces, `open`, transitive imports), so
  from a headline theorem you can click through to the definitions it rests on.
- **`axiom` and `opaque` always get their own page**, so nothing taken on trust hides in a
  pack of small lemmas.
- Long proofs are cut at their outermost tactic steps. `open ... in`, attributes, docstrings
  and `variable` lines stay with the declaration they belong to.

How to review a proof: [`references/lean-guide.md`](skills/fragment-skill/references/lean-guide.md).
Lean itself is not needed and is never run, so **a fragment tree is not evidence that a proof
compiles**. Check that separately with `lake build` and `#print axioms`.

## Install

The skill is the folder [`skills/fragment-skill`](skills/fragment-skill). It follows the
[Agent Skills](https://agentskills.io) format (`SKILL.md` + `scripts/` + `references/`),
so it works with Claude Code, OpenCode, Codex and other agents that load skills.

```bash
# any agent that supports skills, via the skills CLI
npx skills add Bloomy-Yuki/frag-meant

# or by hand: clone, then copy (or symlink) the skill folder
git clone https://github.com/Bloomy-Yuki/frag-meant.git
cp -r frag-meant/skills/fragment-skill ~/.claude/skills/            # Claude Code (user)
cp -r frag-meant/skills/fragment-skill .claude/skills/              # Claude Code (one project)
cp -r frag-meant/skills/fragment-skill ~/.config/opencode/skills/   # OpenCode
```

**Dependencies:** Python 3.11+ plus `tree-sitter`, `tree-sitter-language-pack` and, for the 3D
graph, `numpy`.
The easiest way to get them:

```bash
python3 ~/.claude/skills/fragment-skill/scripts/frag.py doctor --install
```

This creates a private virtualenv in `~/.cache/frag-meant/venv`, and `frag.py` switches to
it automatically from then on. Alternatives: `uv run .../frag.py ...` (the script has
inline dependency metadata), or `pip install -r scripts/requirements.txt` in your own
environment. Grammars for the languages you use (about 30 MB) are downloaded on first use.

The grammar pack ships ready-made wheels for macOS 15+, Windows, and Linux with glibc 2.34+
(Ubuntu 22.04, Debian 12 or newer).

## Use

Ask your agent, for example:

> Fragment `src/` for review. It was mostly written by an AI and I want to go through it
> function by function.

The skill tells the agent to:

1. confirm the scope and that the source will get `frag:` comments (commit first, or use `--no-annotate`)
2. run `frag.py fragment <paths>` to build the skeleton (empty frontmatter, hashes and links ready)
3. read the code file by file and write each page's assessment, description and notes (`frag.py export` and `fill`)
4. run `frag.py fragment` to refresh the dashboards, and `frag.py validate --strict` until it passes
5. tell you where to start and what the main findings are

Then you review. Open `fragments/README.md`, work through **needs attention**, and set
`reviewed_by_human: true`, `reviewer` and `reviewed_at` on each page you accept. When the
code changes, re-run `frag.py fragment`. Changed snippets are flagged ⚠ stale, their pages
go back to unreviewed, and everything else keeps its notes and review status.

Done reviewing? `frag.py strip` takes the comments out of the source again, byte for byte.
The pages stay, and keep working.

### The scripts on their own

```bash
S=skills/fragment-skill/scripts
python3 $S/frag.py fragment src            # build or refresh (adds markers to the source)
python3 $S/frag.py fragment src --dry-run  # show what would change
python3 $S/frag.py todo                    # what still needs writing
python3 $S/frag.py export src > notes.json # the pages' texts as JSON, null = still to write
python3 $S/frag.py fill notes.json         # write them back
python3 $S/frag.py validate --strict       # values, links, pages still match the source
python3 $S/frag.py status --files          # review progress
python3 $S/frag.py find 3f9a1c2e           # where a hash lives (page + source line)
python3 $S/frag.py unused                  # functions, classes and methods nothing seems to use
python3 $S/frag.py graph --open            # build the 3D graph page and show it
python3 $S/frag.py publish                 # prepare a GitHub Pages site for it (--push: put it online)
python3 $S/frag.py strip                   # remove all frag: markers from the source
```

## How it works

- **Parsing:** every language except Lean is parsed with [tree-sitter](https://tree-sitter.github.io)
  via [tree-sitter-language-pack](https://pypi.org/project/tree-sitter-language-pack/).
  About 70 languages are fragmented by default (Python, JS/TS, Go, Rust, Java, Kotlin, C#,
  C/C++, Swift, Ruby, PHP, ...); markup, styles and data formats are opt-in. Lean has its
  own scanner, because its syntax can be extended from inside a file and the tree-sitter
  grammar fails on most files that use Mathlib.
- **Units and blocks:** one page per function, class, big statement, import group, or
  pack of tiny functions. Classes are split into a header block and one block per method,
  and long functions are split at statement boundaries. Every source line lands in
  exactly one block.
- **Markers:** one comment line above each snippet, in the language's own comment syntax
  (`# frag:…`, `// frag:…`, Go `//frag:…`, C `/* frag:… */`, ...). Before any file is
  written, the original and the annotated version are parsed and compared (plus Python's
  `ast`), and stripping the new version has to give back the original exactly. Markers that
  fail either check are left out.
- **Sync:** re-running carries over everything people wrote, keyed by hash, even when code
  moves between files or a rewrite drops the comments. Code blocks, links and indexes are
  regenerated, and changed snippets are flagged. Nothing is written when nothing changed.
- **Dependencies:** frag-meant links what is written in the source, not what a compiler works
  out. Imports are resolved to project files for the major languages, and names are matched
  against definitions to build **Depends on / Used by**. Method calls are linked when the code
  shows which class a variable holds (`store = LinkStore()`). It prefers missing a link to
  inventing one.

Full format reference: [`references/format.md`](skills/fragment-skill/references/format.md).
Guide the agent follows when writing: [`references/review-guide.md`](skills/fragment-skill/references/review-guide.md).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r skills/fragment-skill/scripts/requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

## Limitations

- Dependency links are found without running the code. Dynamic dispatch, reflection and
  string lookups aren't followed, and method calls on a variable of unknown type get no link.
- Huge single statements, such as a 400-line string template, stay one block, because a
  marker inside a string would change the program.
- Files that can't hold comments (JSON) and files over 1 MB (Lean: 32 MB) are not
  fragmented.
- Lean: commands are recognised by keyword, so a project's own command macros are read as
  part of the command above them. `D.foo` is linked when the text says what `D` is, or when only
  one `foo` in the project can be meant. What Lean adds by itself, such as instances and the
  lemmas `simp` picks, is not linked. On a proof with 19,659 pages, 98% of the links that could be
  compared with Lean's own data were right, and they were 58% of the ones Lean uses.
- The first run needs network access to download the grammars.

## Contributors

- [@Bloomy-Yuki](https://github.com/Bloomy-Yuki)
- Claude (Anthropic), through [Claude Code](https://claude.com/claude-code)

## License

[MIT](LICENSE)

# Fragment format reference

Contents: [Layout](#layout) · [Units and blocks](#units-and-blocks) ·
[Fragment page](#fragment-page) · [Frontmatter](#frontmatter) · [Regions](#regions) ·
[Markers and hashes](#markers-and-hashes) · [Re-runs, stale, review reset](#re-runs-stale-and-review-reset) ·
[READMEs](#readmes) · [Graph page](#graph-page) · [frag.json](#fragjson) · [Languages](#languages)

## Layout

The output mirrors the source. Every source folder becomes a folder, and every source
file becomes a folder with the file's full name (`server.py/`, so `server.py` and
`server.ts` never collide). Each folder has a `README.md` that GitHub and most editors
show when the folder is opened.

```
fragments/
├── README.md               root dashboard
├── frag.json               settings
├── frag-graph.html         3D graph of all pages (big trees: plus the folder frag-graph/)
└── app/
    ├── README.md           folder overview
    └── server.py/
        ├── README.md       file overview + fragment table
        ├── 01-imports.md
        ├── 02-Handler.md
        ├── 03a-serve.md    one big unit split over several pages: 03a, 03b, ...
        └── 03b-serve.md
```

Pages are named `NN-<symbol>.md` in source order. Packs of small functions are
`NN-<first>-and-<n>-more.md`, and runs of module-level code are `NN-module-code.md`.

## Units and blocks

- A **unit** becomes one page. It is one of: a function, a class (or struct, interface,
  trait, impl, enum, module ...), a big module-level statement (a route registration, a
  `describe(...)` test suite, a main guard), the file's imports, a run of module-level
  declarations, or a pack of up to 10 consecutive small functions (6 lines or fewer
  each).
- A **block** becomes one code block with one hash. Functions are one block. Classes are a
  header block (signature, docstring, fields) plus one block per method. Neighbouring
  one-line functions or methods share a block. Long functions and statements are split at
  statement boundaries into "part 1/3, 2/3 ...". Splits also go inside nested callbacks and
  big list literals, but never inside a string.
- Tiny module-level code (a logger, a constant, a main guard) joins a neighbouring page
  instead of getting its own: after imports it joins the imports page ("Imports and
  module setup"), otherwise the page that follows (or precedes it at the end of a file).
- Namespaces that wrap classes (C#, C++, Ruby modules, TS namespaces) are see-through:
  their members become the units.
- **Lean:** a theorem whose proof is longer than 6 lines gets a `statement` block and one or
  more `proof` blocks. Short theorems and short definitions are packed separately, and
  `axiom` / `opaque` always get their own page. `end` closes the page before it.
  `namespace`, `open` and `variable` lines join the declaration they introduce, or get a
  `commands` page when there are many. `symbols` holds fully qualified names.
- Units tile the file and blocks tile their unit, so every source line appears in exactly
  one code block. Comments and decorators directly above a definition belong to it.

## Fragment page

```markdown
---
(frontmatter, see below)
---
# `Handler` · class

<!-- frag:description -->
Two or three sentences written by the agent.
<!-- /frag:description -->

<!-- frag:links -->
**Source:** [`app/server.py` L14–31](../../../app/server.py#L14-L31) · **File overview:** [server.py](README.md)

**Depends on:**
- [`load_config()`](../config.py/02-load_config.md#frag-988b3edb) · `app/config.py`

**Used by:**
- [`serve()`](03-serve.md#frag-12b8e5c8)

**External packages:** `http`
<!-- /frag:links -->

<a id="frag-1731e834"></a>
## 2 · `Handler.do_GET()` — method

<!-- frag:intro -->
One line written by the agent.
<!-- /frag:intro -->

<!-- frag:code sha=00a6e3128a4a noted=00a6e3128a4a -->
```python
    def do_GET(self):
        ...
```
<sub>`frag:1731e834` · L20–24 · uses [`Handler.render()`](#frag-f1f0972e)</sub>
<!-- /frag:code -->

<!-- frag:notes -->
Explanation written by the agent: what it does, **Can do**, **Limits**, callouts.
<!-- /frag:notes -->

<!-- frag:nav -->
---
[← 01-imports](01-imports.md) · [↑ server.py overview](README.md) · [03-serve →](03-serve.md)
<!-- /frag:nav -->
```

- The hash line under each block shows the block's own outgoing links (`uses ...`) and
  external packages. Same-page links point to `#frag-<hash>` anchors.
- **Depends on** lists the other pages this unit uses, and **Used by** the pages that use
  it. An imports page lists what the import lines bring in. The links come from imports,
  names, and the class a variable visibly holds (`store = LinkStore()`, `s: LinkStore`).
  They would rather miss a link than invent one: calls through dynamic dispatch, reflection
  or string lookups are not found.
- **Lean:** a variable from a `variable` line links the page that uses it to its type. When the
  text does not say what `D` is, `D.foo` is linked only if a single declaration `X.foo` can be
  meant: it can be seen from there, no structure has a field `foo`, and `foo` is not used
  elsewhere for something from a library.
- The intro region stays empty on pages with a single block and above import lists.

## Frontmatter

| Key | Type | Written by | Meaning |
|---|---|---|---|
| `reviewed_by_human` | bool | human | The reviewer read this page's code and accepts it. Reset to `false` when the code changes. |
| `reviewer` | string | human | Who reviewed. |
| `reviewed_at` | string | human | When (`YYYY-MM-DD`). |
| `review_notes` | string | human | The reviewer's own remarks. |
| `summary` | string | agent | One line, under 120 characters, starting with a verb. |
| `category` | list | agent | Tags, e.g. `[network, error-handling]` (see the review guide). |
| `code_health` | int 1-10 | agent, human may correct | Quality on the shared rubric. |
| `risk` | `low` / `medium` / `high` | agent | How bad it is if this code is wrong. |
| `exceptions` | list | agent | What can break this code: inputs, states, environment, raised errors. |
| `side_effects` | list | agent | I/O, network, global state, mutation of arguments, env vars, logging. |
| `security_notes` | list | agent | Security-relevant observations; `[]` if none. |
| `tested_by` | list | agent | Tests that exercise this code (`tests/test_x.py::test_y`); `[]` if none found. |
| `suggestions` | list | agent | Concrete improvements, most important first. |
| `stale` | bool | script sets, agent clears | The code changed after the notes were written. |
| `id` | string | script | Hash of the first block (the page's identity). |
| `source` | string | script | Source file, relative to the project root. |
| `lines` | string | script | `first-last` line of the page's code in the source. |
| `language` | string | script | tree-sitter grammar name. |
| `kind` | string | script | `imports`, `module-code`, `function`, `functions`, `method`, `class`, `struct`, `interface`, `impl`, `statement` ... |
| `symbols` | list | script | Names defined on the page (`Handler`, `Handler.do_GET` ...). |
| `blocks` | list | script | Hashes of the code blocks, in order. |
| `part` | string | script | `1/1`, or `2/3` when a unit spans several pages. |
| `content_hash` | string | script | Hash over the blocks' code; used to detect changes. |

An empty value (`summary:`) means "not written yet". `[]` means "written: nothing to
report". Keep values to strings, numbers, booleans and lists of strings. `frag.py fill`
quotes text where YAML needs it; when editing by hand, quote text that contains `: ` or
` #` or starts with a special character such as a backtick (`validate` tells you). The
reader understands block lists, flow lists, `|` block strings and comments.

## Regions

| Region | Written by | Survives re-runs |
|---|---|---|
| frontmatter: review + assessment keys | human / agent | yes, line for line |
| frontmatter: generated keys | script | regenerated |
| `<!-- frag:description -->` | agent | yes |
| `<!-- frag:links -->` | script | regenerated |
| `<!-- frag:intro -->` (per block) | agent | yes, follows the block's hash |
| `<!-- frag:code ... -->` (per block) | script | regenerated |
| `<!-- frag:notes -->` (per block) | agent | yes, follows the block's hash |
| `<!-- frag:nav -->` | script | regenerated |
| titles, `<a id>` anchors, block headings | script | regenerated |

Text written outside the regions is moved into the nearest region above it on the next
run (the description, or the previous block's notes). It is never dropped.

**Links between snippets:** a link that ends in `#frag-<hash>`, in any of the agent's
regions, is pointed at the page that currently holds that hash on every run. Writing
`[resolve()](#frag-3cd91f65)` is enough.

## Markers and hashes

- Every block gets an 8-hex-digit id, e.g. `3f9a1c2e`. On first creation it is derived
  from the file path, the symbol and the code, and it is unique across the project. After
  that it lives in the source as a comment directly above the snippet:

  | Language family | Marker |
  |---|---|
  | Python, Ruby, shell, R, Julia, Elixir, YAML, TOML, Make, Docker ... | `# frag:3f9a1c2e` |
  | JS/TS, Java, Kotlin, C#, C++, Rust, Swift, Dart, PHP, Scala, Zig ... | `// frag:3f9a1c2e` |
  | Go | `//frag:3f9a1c2e` (directive style) |
  | C | `/* frag:3f9a1c2e */` (valid in C89) |
  | Lua, SQL, Haskell, Elm, Ada, Lean | `-- frag:3f9a1c2e` |
  | Lisps | `;; frag:3f9a1c2e` |
  | Erlang, MATLAB | `% frag:3f9a1c2e` |
  | OCaml | `(* frag:3f9a1c2e *)` |
  | Vue, Svelte, HTML, XML | `<!-- frag:3f9a1c2e -->` |

- In Go, Ruby, Crystal, Protobuf, V and Odin, a comment directly above a definition is its
  documentation. There, a blank line separates the marker from such a comment. This keeps
  the hash out of the docs and stops gofmt from moving it. `strip` removes the blank line too.
- Lines that only work at the very top stay there, and the first marker goes below them: a
  shebang, a Python or Ruby encoding line, `<?php`, Dockerfile parser directives, a Jest,
  Flow or Prettier docblock, `@charset`, `<!DOCTYPE>`.
- A line counts as a marker only when tree-sitter says it is a comment. A string that
  happens to contain `# frag:...` is never touched.
- Before a file is written, the old and new versions are parsed and compared: the same
  syntax tree once comments are ignored (for Python also the same `ast`; for Lean the same
  tokens, docstrings included). Stripping the new version must also give back the old one
  byte for byte. Markers that fail this are left
  out, and their blocks say "marker not in source".
- Each block also stores `sha`, a hash of its normalised code (trailing whitespace and
  blank edge lines don't count). Each page stores `content_hash` over its blocks.

## Re-runs, stale and review reset

Running `frag.py fragment` again:

1. Lifts the markers out, re-chunks the clean code, and gives each block its hash back:
   from the marker above it; if that is gone, by the same code or the same name in the same
   file, then by the same code in another file. If a marker shows up twice because code was
   copied, the original keeps it and the copy gets a new one. Blocks that match nothing get
   a new hash.
2. Regenerates every page, carrying over the frontmatter (by the page's `id`, else by the
   page that held most of its blocks) and each block's intro and notes (by hash). When
   several blocks have become one, their notes are joined.
3. Marks a block stale when its notes were written for different code (`noted` ≠ `sha`),
   and sets `stale: true` on the page. When the agent sets `stale: false`, the next run
   treats the current notes as up to date.
4. Sets `reviewed_by_human: false` on any page whose `content_hash` changed. `reviewer`
   and `reviewed_at` are kept, so you can see who looked at the old version.
5. Deletes pages for code that no longer exists (only files with `<!-- frag:` markers are
   ever deleted), says whose notes went with it, and refreshes all READMEs.

`frag.py strip` takes the markers out of the source and switches the project to
`--no-annotate`: the pages keep their hashes, notes and line numbers, and later runs match
blocks as described in step 1. `frag.py fragment --annotate` puts the markers back.

Nothing is written when nothing changed, so re-runs are cheap and leave clean diffs.

## READMEs

- **File** (`<file>/README.md`): description region (agent), plus language, line count,
  fragment count, review progress, a table of the fragments (kind, lines, health, risk,
  reviewed, summary), and which project files it uses / is used by, plus its external
  packages.
- **Folder** (`<folder>/README.md`): description region (agent), plus a table of its
  entries with fragment count, review progress, average health and what needs attention.
- **Root** (`README.md`): description region (agent), plus progress totals, a "needs
  attention" table (unreviewed pages with health 6 or less, medium/high risk, or stale
  notes; the 15 most urgent), the map, how to review, and the files that were skipped and why.

A file with a single page and a folder with a single entry get a description from the
script (marked with an invisible `<!-- frag:auto -->`). It is updated on every run until
somebody replaces it.

The first line of each README is an invisible `<!-- frag:readme root|dir|file ... -->`
marker. It is how the scripts recognise their own files.

## Graph page

`frag-graph.html` is generated from the finished pages by `frag.py fragment` and
`frag.py graph`. Do not edit it.

- Every fragment page is a dot and every page listed under **Depends on** is a link. The
  sidebar's **Used by** is the same links read backwards, so it also lists import pages that a
  page's own **Used by** leaves out. READMEs are not dots; an import of a whole file is listed
  in the sidebar with a link to that file's README.
- The dots are arranged twice: by links only (the default), and by links and folders.
- Pages can be filtered and colored by `reviewed_by_human`, `reviewer`, `category`, `code_health`,
  `risk`, `kind` and `language`, by the state of the notes (up to date, stale, not written), and by
  whether `tested_by`, `security_notes`, `exceptions`, `side_effects` and `suggestions` list
  something (`yes`), are `[]` (`none`) or are empty (`not set`). Fields that are the same on every
  page are left out, except for the review status. Folders have no color until somebody picks
  one; picked folders and changed colors are kept in the browser, not in the page.
- Data (positions, links, names, these fields, and summaries in portions of 2048 pages) is
  gzipped and stored inside the page, or in `frag-graph/*.js` when it is larger than 4 MB. Each
  part is only rewritten when its content changed. Dots stay where they are until pages or links
  are added or removed.
- `#<path of a page>` at the end of the address opens the graph with that page selected.
- `frag.py publish` writes `.github/workflows/frag-graph.yml`, which publishes this page and
  nothing else. It never changes a workflow it did not write.
- `--link-base URL` sets where the links to the `.md` files go. It is remembered in the page.

## frag.json

```json
{
  "format": 1,
  "generator": "frag-meant fragment-skill 0.1.0",
  "root": "..",
  "paths": ["app", "web/api.ts"],
  "options": {"max_block_lines": 80, "max_md_lines": 300, "small_lines": 6,
              "annotate": true, "langs": null, "all_langs": false, "exclude": [], "graph": true}
}
```

`root` is the project root relative to the fragments folder. `paths` are the tracked
paths. Running `fragment NEWPATH` adds one, and `fragment` without arguments refreshes
them all. Options given on the command line are saved here.

## Languages

All of these except Lean, which has its own scanner (`fraglib/lean.py`), are parsed with
tree-sitter through `tree-sitter-language-pack`:

- **Fragmented by default:** Python, JavaScript, TypeScript/TSX, Vue, Svelte, Go, Rust,
  Java, Kotlin, Scala, Groovy, C#, C, C++, Objective-C, CUDA, Swift, Dart, PHP, Ruby,
  Bash, Zsh, Fish, PowerShell, Lua, Perl, R, Julia, Elixir, Erlang, Haskell, Elm,
  PureScript, OCaml, F#, Clojure, Scheme, Racket, Common Lisp, Emacs Lisp, Lean 4, Zig, Nim,
  Crystal, Solidity, SQL, GDScript, GLSL, HLSL, WGSL, Terraform/HCL, Dockerfile, Make,
  CMake, Nix, Protobuf, Gleam, V, Odin, D, Verilog, VHDL, MATLAB, Fortran, Ada, Tcl, AWK,
  Starlark, Haxe and Apex.
- **Opt-in** (`--all-langs` or `--langs`): HTML, XML, CSS, SCSS, Less, YAML, TOML and
  GraphQL.
- JSON and other formats without comments can't carry markers, so they are not
  fragmented.

Splitting is grammar-agnostic, using node-type naming conventions plus special cases for
Go receivers, Rust impls, C declarators, Dart split signatures, Elixir `def` calls, JS
`obj.method = function` assignments and similar. Precise import resolution exists for
Python, JS/TS, Go, Rust, Lean, JVM languages, C/C++, C#, PHP, Ruby, Lua, Dart, Elixir and
shell. Other languages link by same-file names and same-folder packages.

<!-- frag:readme root -->
# Code review map: `shortener`

<!-- frag:description -->
A URL shortener: a Python server with SQLite, a TypeScript client, and a Go tool for statistics. The server starts in [`run()`](shortener/api.py/03-run.md#frag-5e7a9224). Review these first: [`LinkStore`](shortener/store.py/03-LinkStore.md#frag-cbbe510d) (one request can delete every link, and parallel ones mix links up), [`ShortenerHandler`](shortener/api.py/02-ShortenerHandler.md#frag-8b390c02) (no login, bad input closes the connection) and [`normalize_url()`](shortener/codes.py/05-normalize_url.md#frag-8e86cc43) (cuts parts off saved URLs). Hardly any of this is tested.
<!-- /frag:description -->

<!-- frag:index -->
## Progress

| Fragments | Reviewed by a human | Stale | Not described yet | High risk | Avg code health |
|---|---|---|---|---|---|
| 24 | 0 (0%) | 0 | 0 | 4 | 5.8/10 |

## Start here: needs attention

Unreviewed fragments with the lowest code health or the highest risk come first.

| Fragment | File | Health | Risk | Summary |
|---|---|---|---|---|
| [`LinkStore`](shortener/store.py/03-LinkStore.md) | `shortener/store.py` | 1/10 | high | Stores, finds, counts and deletes links in a SQLite file. |
| [`ShortenerHandler`](shortener/api.py/02-ShortenerHandler.md) | `shortener/api.py` | 2/10 | high | Routes POST, GET and DELETE requests to the link store. |
| [`normalize_url()`](shortener/codes.py/05-normalize_url.md) | `shortener/codes.py` | 2/10 | high | Rewrites a URL before it is saved, and loses parts of it. |
| [`createWithRetry()`](web/client.ts/04-createWithRetry.md) | `web/client.ts` | 3/10 | medium | Creates a link and tries again when that fails. |
| [Small functions: `test_roundtrip`, `test_make_code_length`, `test_valid_urls`](tests/test_codes.py/02-test_roundtrip-and-2-more.md) | `tests/test_codes.py` | 3/10 | low | Tests base62 and code length; the URL test checks nothing. |
| [`topN()`](tools/linkstats/main.go/04-topN.md) | `tools/linkstats/main.go` | 3/10 | low | Returns the n rows with the most hits. |
| [Small functions: `decode_id`, `is_valid_url`](shortener/codes.py/04-decode_id-and-1-more.md) | `shortener/codes.py` | 4/10 | medium | Decodes base62, and checks which URLs may be shortened. |
| [`parseLine()`](tools/linkstats/main.go/03-parseLine.md) | `tools/linkstats/main.go` | 4/10 | low | Turns one line of the export into a Row. |
| [`main()`](tools/linkstats/main.go/05-main.md) | `tools/linkstats/main.go` | 4/10 | low | Reads the export and prints the most visited links. |
| [Imports and module setup](shortener/api.py/01-imports.md) | `shortener/api.py` | 5/10 | medium | Creates the logger and opens the database on import. |
| [`request()`](web/client.ts/02-request.md) | `web/client.ts` | 5/10 | medium | Sends a request and returns the parsed JSON. |
| [`make_code()`](shortener/codes.py/02-make_code.md) | `shortener/codes.py` | 6/10 | medium | Generates a random short code. |
| [`run()`](shortener/api.py/03-run.md) | `shortener/api.py` | 7/10 | medium | Starts the HTTP server and runs it until Ctrl+C. |
| [Module-level code: `SCHEMA`, `Link`](shortener/store.py/02-module-code.md) | `shortener/store.py` | 8/10 | high | Defines the links table and the Link record. |

## Map

[`frag-graph.html`](frag-graph.html) shows all pages and their links as a 3D graph. Open it in a browser from a local copy; GitHub only shows its source.

- [`shortener/`](shortener/README.md) · 12 fragments, 0 reviewed
  - [`__init__.py`](shortener/__init__.py/README.md) · 1 fragment, 0 reviewed
  - [`api.py`](shortener/api.py/README.md) · 3 fragments, 0 reviewed
  - [`codes.py`](shortener/codes.py/README.md) · 5 fragments, 0 reviewed
  - [`store.py`](shortener/store.py/README.md) · 3 fragments, 0 reviewed
- [`tests/`](tests/README.md) · 2 fragments, 0 reviewed
  - [`test_codes.py`](tests/test_codes.py/README.md) · 2 fragments, 0 reviewed
- [`tools/`](tools/README.md) · 5 fragments, 0 reviewed
  - [`linkstats/`](tools/linkstats/README.md) · 5 fragments, 0 reviewed
    - [`main.go`](tools/linkstats/main.go/README.md) · 5 fragments, 0 reviewed
- [`web/`](web/README.md) · 5 fragments, 0 reviewed
  - [`client.ts`](web/client.ts/README.md) · 5 fragments, 0 reviewed

## How to review

1. Start with **needs attention**, or walk the map folder by folder.
2. Read a fragment's description and the notes under each code block. Follow **Depends on** / **Used by** links when something is unclear.
3. When you are satisfied, edit the fragment's frontmatter: `reviewed_by_human: true`, `reviewer`, `reviewed_at` (YYYY-MM-DD), and, if you like, `review_notes` or a corrected `code_health`.
4. Re-run `frag.py fragment` (in the fragment-skill `scripts/` folder) to refresh these pages. It also picks up code changes: changed snippets are marked ⚠ stale and their `reviewed_by_human` goes back to `false`.

Each snippet has a hash such as `frag:3f9a1c2e` under its code block, and the same hash sits in a comment right above that code in the source. Search for it to jump between code and review notes (`frag.py find 3f9a1c2e`).
<!-- /frag:index -->

<!-- frag:readme file shortener/codes.py -->
# `shortener/codes.py`

<!-- frag:description -->
Helpers for codes and URLs, without I/O. `is_valid_url()` and `normalize_url()` decide what gets saved, and both have bugs.
<!-- /frag:description -->

<!-- frag:index -->
**Language:** python · **Lines:** 58 · **Fragments:** 5 · **Reviewed:** 0/5 · **Source:** [codes.py](../../../shortener/codes.py)

| # | Fragment | Kind | Lines | Health | Risk | Reviewed | Summary |
|---|---|---|---|---|---|---|---|
| 1 | [Imports and module setup](01-imports.md) | imports | 2–10 | 9/10 | low | ⬜ | Defines the alphabet and default length of short codes. |
| 2 | [`make_code()`](02-make_code.md) | function | 14–16 | 6/10 | medium | ⬜ | Generates a random short code. |
| 3 | [`encode_id()`](03-encode_id.md) | function | 20–28 | 7/10 | low | ⬜ | Converts a number to base62. |
| 4 | [Small functions: `decode_id`, `is_valid_url`](04-decode_id-and-1-more.md) | functions | 32–46 | 4/10 | medium | ⬜ | Decodes base62, and checks which URLs may be shortened. |
| 5 | [`normalize_url()`](05-normalize_url.md) | function | 50–58 | 2/10 | high | ⬜ | Rewrites a URL before it is saved, and loses parts of it. |

**Used by files:** [`shortener/api.py`](../api.py/README.md) · [`shortener/store.py`](../store.py/README.md) · [`tests/test_codes.py`](../../tests/test_codes.py/README.md)

**External packages:** `random`, `string`, `urllib`
<!-- /frag:index -->

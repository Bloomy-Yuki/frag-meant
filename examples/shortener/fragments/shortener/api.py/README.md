<!-- frag:readme file shortener/api.py -->
# `shortener/api.py`

<!-- frag:description -->
The HTTP server. No route requires a login, and unexpected errors close the connection without an answer.
<!-- /frag:description -->

<!-- frag:index -->
**Language:** python · **Lines:** 85 · **Fragments:** 3 · **Reviewed:** 0/3 · **Source:** [api.py](../../../shortener/api.py)

| # | Fragment | Kind | Lines | Health | Risk | Reviewed | Summary |
|---|---|---|---|---|---|---|---|
| 1 | [Imports and module setup](01-imports.md) | imports | 2–13 | 5/10 | medium | ⬜ | Creates the logger and opens the database on import. |
| 2 | [`ShortenerHandler`](02-ShortenerHandler.md) | class | 17–66 | 2/10 | high | ⬜ | Routes POST, GET and DELETE requests to the link store. |
| 3 | [`run()`](03-run.md) | function | 70–85 | 7/10 | medium | ⬜ | Starts the HTTP server and runs it until Ctrl+C. |

**Uses files:** [`shortener/codes.py`](../codes.py/README.md) · [`shortener/store.py`](../store.py/README.md)

**External packages:** `http`, `json`, `logging`
<!-- /frag:index -->

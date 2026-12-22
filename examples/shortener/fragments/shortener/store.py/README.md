<!-- frag:readme file shortener/store.py -->
# `shortener/store.py`

<!-- frag:description -->
The storage layer. `LinkStore` runs all the SQL, and one instance serves every request thread. Start with `delete()`.
<!-- /frag:description -->

<!-- frag:index -->
**Language:** python · **Lines:** 87 · **Fragments:** 3 · **Reviewed:** 0/3 · **Source:** [store.py](../../../shortener/store.py)

| # | Fragment | Kind | Lines | Health | Risk | Reviewed | Summary |
|---|---|---|---|---|---|---|---|
| 1 | [Imports](01-imports.md) | imports | 2–8 | 9/10 | low | ⬜ | Imports SQLite and two helpers. |
| 2 | [Module-level code: `SCHEMA`, `Link`](02-module-code.md) | module-code | 11–26 | 8/10 | high | ⬜ | Defines the links table and the Link record. |
| 3 | [`LinkStore`](03-LinkStore.md) | class | 30–87 | 1/10 | high | ⬜ | Stores, finds, counts and deletes links in a SQLite file. |

**Uses files:** [`shortener/codes.py`](../codes.py/README.md)

**Used by files:** [`shortener/api.py`](../api.py/README.md)

**External packages:** `dataclasses`, `sqlite3`, `time`
<!-- /frag:index -->

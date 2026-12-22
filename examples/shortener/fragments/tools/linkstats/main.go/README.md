<!-- frag:readme file tools/linkstats/main.go -->
# `tools/linkstats/main.go`

<!-- frag:description -->
Lists the most visited links from a CSV export. There is no `go.mod`, so run it with `go run tools/linkstats/main.go -n 10 export.csv`.
<!-- /frag:description -->

<!-- frag:index -->
**Language:** go · **Lines:** 70 · **Fragments:** 5 · **Reviewed:** 0/5 · **Source:** [main.go](../../../../tools/linkstats/main.go)

| # | Fragment | Kind | Lines | Health | Risk | Reviewed | Summary |
|---|---|---|---|---|---|---|---|
| 1 | [Imports](01-imports.md) | imports | 3–16 | 9/10 | low | ⬜ | Describes the command and imports packages. |
| 2 | [`Row`](02-Row.md) | type | 20–25 | 9/10 | low | ⬜ | Holds one line of the export. |
| 3 | [`parseLine()`](03-parseLine.md) | function | 28–38 | 4/10 | low | ⬜ | Turns one line of the export into a Row. |
| 4 | [`topN()`](04-topN.md) | function | 42–46 | 3/10 | low | ⬜ | Returns the n rows with the most hits. |
| 5 | [`main()`](05-main.md) | function | 49–70 | 4/10 | low | ⬜ | Reads the export and prints the most visited links. |

**External packages:** `bufio`, `flag`, `fmt`, `os`, `sort`, `strconv`, `strings`
<!-- /frag:index -->

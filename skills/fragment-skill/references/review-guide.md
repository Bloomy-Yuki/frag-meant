# Writing fragments for a reviewer

Contents: [Who you are writing for](#who-you-are-writing-for) · [Order of work](#order-of-work) ·
[Frontmatter, field by field](#frontmatter-field-by-field) · [code_health rubric](#code_health-rubric) ·
[risk rubric](#risk-rubric) · [The prose](#the-prose) · [What to look for in AI-written code](#what-to-look-for-in-ai-written-code) ·
[A filled-in page](#a-filled-in-page) · [READMEs](#readmes) · [Common mistakes](#common-mistakes)

## Who you are writing for

A person who has to decide whether this code is correct, safe and maintainable. They
can read code but did not write it, and they may not know the framework. They want three
things from each page:

1. **Orientation.** What is this for, and where does it sit in the program?
2. **Attention.** What should I look at hard, and what can I skim?
3. **Failure modes.** How can this break, and what breaks with it?

Write so they can answer those three faster than by reading the code cold. Leave out
anything that doesn't help them.

## Order of work

1. Skim the file's pages in order (`01-`, `02-`, ...) to get the shape of the file.
2. For each page: read the code blocks, follow **Depends on** links (or open the source)
   for anything you don't understand, and glance at **Used by** to see what relies on it.
3. Search the tests for the symbols (`grep -rn "load_config" tests/`) before filling in
   `tested_by`.
4. Fill the frontmatter, then the description, then each block's intro and notes.
5. Write the READMEs last: the file README, then the folder, then the root.

## Frontmatter, field by field

Empty means "not written yet". `[]` means "I looked, and there is nothing". Quote
strings that contain `: ` or ` #`.

- **`summary`**: one line, under 120 characters, starting with a verb. Say what it does,
  not how. *"Loads the JSON config file and fills in default values."*
- **`category`**: 1-3 tags, from this list where possible: `entrypoint api cli ui config
  io filesystem network database auth security crypto parsing validation serialization
  data-model business-logic algorithm concurrency caching logging error-handling util
  test build glue generated deprecated types state`.
- **`code_health`**: a whole number 1-10, from the rubric below.
- **`risk`**: `low`, `medium` or `high`, from the rubric below. It is about impact, not
  quality: perfect code that moves money is still `high`.
- **`exceptions`**: what can break this code. List concrete triggers and what happens:
  - `"Missing file: open() raises FileNotFoundError (not caught)"`
  - `"port in use: HTTPServer() raises OSError at L37"`
  - `"Non-numeric 'port' in the config is accepted and fails later inside HTTPServer"`
  Include bad inputs, missing or invalid configuration, network/disk failures,
  concurrency, unexpected `None`, and errors that are swallowed (that's an exception too,
  just a silent one).
- **`side_effects`**: everything observable besides the return value: files read or
  written, network calls, database writes, global or module state, mutated arguments,
  environment variables, logging, starting threads or processes. `[]` for pure code.
- **`security_notes`**: injection (SQL, shell, path, template), secrets in code or logs,
  missing auth/authz checks, unsafe deserialization, SSRF, weak crypto or randomness used
  for security, permissive CORS or file permissions. `[]` if you found nothing; don't
  invent theoretical issues.
- **`tested_by`**: tests that actually exercise this code, as
  `tests/test_config.py::test_defaults`. `[]` if none. Untested risky code deserves a
  suggestion.
- **`suggestions`**: concrete improvements, most important first, each actionable on its
  own: *"Catch json.JSONDecodeError and re-raise with the file path"*. Bugs and risks
  first, then clarity. Skip pure style nits unless they hide a bug.

## code_health rubric

Score the code as it is, for what it is meant to do. Use the whole scale.

| Score | Meaning | Typical signs |
|---|---|---|
| 9-10 | Exemplary | Clear purpose and names, handles edge cases and errors deliberately, tested, nothing to add |
| 7-8 | Good | Works and reads well; small gaps (a missing check, a vague name, an untested edge) |
| 5-6 | Acceptable but needs attention | Happy path works; real gaps in validation or error handling, duplication, no tests for logic that matters |
| 3-4 | Problematic | Probable bugs in realistic cases, swallowed errors, fragile assumptions, misleading names or comments |
| 1-2 | Broken or dangerous | Doesn't do what it claims, can't run, data loss or a security hole on a normal path |

Calibration:
- A probable bug means **5 or lower**. A security hole on a reachable path means
  **3 or lower**.
- Trivial code (an import list, a constant) is usually 8-10 unless something is wrong
  with it (unused imports, a hard-coded secret ...).
- Don't average a page with one bad method: score the page by its weakest important
  block, and say which block in the description.

## risk rubric

How much damage if this code is wrong, combined with how exposed it is.

| Risk | When |
|---|---|
| `high` | Money, auth/permissions, user data (deletion, leaks, corruption), security boundaries, concurrency/locking, migrations, anything that runs on every request or at startup and can take the system down |
| `medium` | User-visible behaviour, error handling on main paths, input parsing, integrations with external services, caching |
| `low` | Isolated helpers, formatting, logging, dev tooling, tests, dead or trivially correct code |

## The prose

**Description** (top of the page, 2-4 sentences): what this unit is for and how it fits
into the file. Then where the reviewer should look first. Mention the most important
finding here, because people may stop reading after this paragraph.

> Request handler for the tiny config server: every GET returns the loaded config as
> text. Start with `render()`: it swallows every exception and returns an empty body,
> which will look like a successful empty response.

**Intro** (one line above each code block): what this block is, in plain words.
*"Builds the response body and sends it with status 200."*

**Notes** (below each code block): a short explanation, then the optional parts that
apply. Usually 2-6 lines in total.

```markdown
Calls `render()` and always answers 200, even when `render()` failed and returned "".

- **Can do:** serve any GET path; the body is whatever `render()` returns.
- **Limits:** no routing (`routes` is never used), no content type, no error status.

> [!WARNING]
> Errors inside `render()` turn into an empty 200 response (L29), so clients can't
> tell failure from an empty config.
```

- **Can do / Limits** is the "what this code can do and where it stops" part. Keep both
  concrete. Skip them for trivial blocks such as an import list.
- Callouts: use `> [!WARNING]` for a real problem (bug, data loss, security), and
  `> [!CAUTION]` for things that are dangerous to change. `> [!NOTE]` is for something
  surprising but fine, and `> [!TIP]` is for debugging hints ("If X fails, check Y").
  One or two per page at most. If everything is highlighted, nothing is.
- Refer to lines as `L42` (source line numbers, shown under each block).
- For a split function (part 1/3, 2/3 ...), say what this part does within the whole.
- Mark uncertain points: *"Verify: assumes `items` is never empty. Callers in
  `api.py` seem to guarantee it."*

## What to look for in AI-written code

These come up again and again in generated code. Check for them explicitly:

- **APIs that don't exist or are misused**: methods, parameters or options the library
  doesn't have (or doesn't have in the pinned version), wrong argument order, sync vs
  async confusion (a missing `await`, a blocking call inside async code).
- **Silent failure**: `except: pass`, `catch {}`, `_ = err`, returning a default on
  error, logging and carrying on as if nothing happened.
- **Plausible but wrong logic**: off-by-one errors, inverted conditions, wrong units
  (ms vs s), timezone-naive dates, float money, mutable default arguments, shared state
  across requests.
- **Unfinished work that looks finished**: `TODO`, placeholder values, hard-coded test
  data, stub branches that return success, parameters or config keys that are accepted
  but ignored.
- **Inconsistency with the rest of the codebase**: duplicating a helper that already
  exists (check **Depends on** and the other pages), different error conventions, naming
  that contradicts behaviour, comments or docstrings that describe something else.
- **Resources and limits**: files, sockets or connections that are never closed;
  unbounded loops, retries, recursion, queues or caches; N+1 queries; reading whole files
  or responses into memory.
- **Security basics**: string-built SQL or shell commands, unvalidated paths, secrets in
  code or logs, missing permission checks on new endpoints, `verify=False`, permissive
  CORS.
- **Tests that test nothing**: no assertions, assertions that can't fail, mocks that
  replace the very thing under test.

Report what you find in `exceptions`, `security_notes`, `suggestions` and the notes, and
let it pull `code_health` down. Don't mention a checklist item just to say it's absent.

## A filled-in page

Frontmatter:

```yaml
reviewed_by_human: false
reviewer:
reviewed_at:
review_notes:
summary: Loads the JSON config file and fills in the default port and debug flag.
category: [config, io]
code_health: 6
risk: medium
exceptions:
  - "Missing or unreadable file: open() raises FileNotFoundError / PermissionError (L13, not caught)"
  - "Invalid JSON: json.load raises JSONDecodeError without the file name (L14)"
  - "A config that is a list, not an object, crashes on setdefault (L15)"
side_effects:
  - Reads the config file
  - Reads the DEBUG environment variable
security_notes: []
tested_by: []
suggestions:
  - Validate that the parsed config is a dict and that port is an int in range
  - Wrap JSON errors with the file path so start-up failures are understandable
  - Add tests for the defaults and for a malformed file
stale: false
```

Description:

> Reads the server's JSON config and adds defaults. Every start-up path goes through
> it (`serve()` calls it first). Worth checking: nothing validates the shape or types
> of the file, so a bad config fails later and further away from the cause.

Block notes:

> Opens the file, parses JSON, sets `port` to `DEFAULT_PORT` (8080) when missing, and
> sets `debug` from the environment, overriding any `debug` key in the file.
>
> - **Can do:** load any JSON object, so extra keys pass through untouched.
> - **Limits:** no validation; `debug` from the file is always overwritten (L16).
>
> > [!TIP]
> > A config with `"debug": true` is ignored unless `DEBUG=1` is set. That's a
> > likely source of "debug doesn't work" reports.

## READMEs

- **File README**: 2-4 sentences. What the file is responsible for, its entry points
  (which functions or classes the rest of the code uses), and anything that cuts across
  its fragments ("all handlers share the unsynchronised `CACHE` dict").
- **Folder README**: what lives here and how the parts work together. One short
  paragraph, or a few bullets.
- **Root README**: one paragraph. What the codebase does, its main parts, where execution
  starts, and the two or three areas a reviewer should prioritise.

## Common mistakes

- Paraphrasing the code line by line ("then it loops over items, then it appends..."). Say
  what and why, not how.
- Generic warnings that apply to any code ("could have bugs", "consider adding tests"
  everywhere). Be specific or leave it out.
- Scores everyone gets (every page a 7). Spread them by the rubric. The dashboard sorts
  by them.
- Writing outside the regions, editing generated keys, or touching `reviewed_by_human`.
- Forgetting `[]` for lists that are genuinely empty, which leaves the page "unwritten"
  for `todo`.

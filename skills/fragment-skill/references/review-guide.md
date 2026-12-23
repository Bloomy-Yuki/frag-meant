# Writing fragments for a reviewer

Contents: [Who you are writing for](#who-you-are-writing-for) · [Order of work](#order-of-work) · [How long](#how-long) ·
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

1. Read the whole source file once to get its shape. The `frag:` comments show where each
   snippet starts.
2. For anything you don't understand, follow the page's **Depends on** links, and glance at
   **Used by** to see what relies on the code.
3. Search the tests for the symbols (`grep -rn "load_config" tests/`) before you fill in
   `tested_by`.
4. Write the block notes first, because the findings belong there. Then the frontmatter,
   then the description, which sums them up.
5. Write the READMEs last: files, then folders, then the root.

## How long

| Text | At most |
|---|---|
| `summary` | 120 characters |
| description | 80 words |
| intro | 25 words, usually one short sentence |
| notes | 90 words per block, 1-2 sentences for simple code |
| frontmatter lists | 6 items of 30 words, usually 0-3 short ones |
| everything on a page | 60 words plus 8 per line of code |

These are limits, not targets. Most pages need far less, and `validate` warns above them.

**Say each finding once.** Explain it in the notes of the block it is in. Everywhere else,
name it in a few words. For example, for an SQL injection:

- notes: how the string is built, what an attacker can send, what happens
- `security_notes`: `"SQL injection in delete()"`
- description: "Look at `delete()` first: it can be made to delete everything."
- `suggestions`: `"Use a bound parameter in delete()"`

## Frontmatter, field by field

Empty means "not written yet". `[]` means "I looked, and there is nothing". If you edit the
pages by hand instead of using `fill`, put quotes around text that contains `: ` or ` #` or
starts with a backtick. YAML misreads it otherwise.

- **`summary`**: one line, under 120 characters, starting with a verb. Say what it does,
  not how. *"Loads the JSON config file and fills in default values."*
- **`category`**: 1-3 tags, from this list where possible: `entrypoint api cli ui config
  io filesystem network database auth security crypto parsing validation serialization
  data-model business-logic algorithm concurrency caching logging error-handling util
  test build glue generated deprecated types state`.
- **`code_health`**: a whole number 1-10, from the rubric below.
- **`risk`**: `low`, `medium` or `high`, from the rubric below. It is about impact, not
  quality: perfect code that moves money is still `high`.
- **`exceptions`**: what can break this code. Name the trigger and what happens:
  - `"Missing file: open() raises FileNotFoundError, nobody catches it"`
  - `"Port in use: HTTPServer() raises OSError"`
  - `"A port given as text is accepted and only fails later, inside HTTPServer"`

  Think of bad inputs, missing configuration, network and disk failures, concurrency,
  unexpected `None`, and errors that are swallowed (those count too, they are just silent).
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
| 5-6 | Needs attention | The happy path works; real gaps in validation or error handling, duplication, no tests for logic that matters |
| 3-4 | Problematic | Bugs in realistic cases, swallowed errors, fragile assumptions, misleading names or comments |
| 1-2 | Broken or dangerous | Doesn't do what it claims, can't run, loses data, or has a security hole that untrusted input can reach |

Calibration:
- A probable bug means **5 or lower**. A security hole that untrusted input can reach means
  **2 or lower**.
- Trivial code (an import list, a constant) is usually 8-10 unless something is wrong
  with it (unused imports, a hard-coded secret ...).
- Score a page by its weakest important block. At 5 or lower, say in the description which
  block that is.
- Score the code on the page, not the code it calls. A caller loses points for its own part,
  such as passing on unchecked input. If the function it calls has a serious problem, say so
  in one sentence in the notes; the generated **Depends on** list already links to it.
- A test that can't fail (no assertion, or it only checks a mock) scores 3 or lower.

## risk rubric

How much lasting damage is possible if this code is wrong? This is about impact, not
quality: perfect code that moves money is still `high`.

| Risk | When |
|---|---|
| `high` | The damage outlives the fix: money, permissions, user data (deletion, leaks, corruption), security boundaries, locking and concurrency on shared data, migrations |
| `medium` | Users notice, but a fix or a restart repairs it: start-up and request handling, user-visible behaviour, error handling on main paths, input parsing, external services, caching |
| `low` | Isolated helpers, formatting, logging, dev tooling, tests, trivially correct code |

In a small service almost everything runs on every request. That alone doesn't make it
`high`. Ask what is still broken after the bug has been fixed.

## The prose

Plain Markdown, no headings, and no block quote around a whole text.

**Description** (top of the page): what this unit is for and how it fits into the file. Then
where the reviewer should look first. Put the most important finding here, because people
may stop reading after this paragraph.

```markdown
Request handler of the config server: every GET returns the loaded config as text. Look at
`render()` first: it swallows every exception, and the client can't tell.
```

**Intro** (above a code block, only on pages with several blocks, and never above an import
list): what this block is, in plain words. *"Builds the response body and sends it."*

**Notes** (below each code block): a short explanation, then the parts that apply.

```markdown
Calls `render()` and always answers 200, even when `render()` failed and returned `""`.

- **Can do:** answer any GET path with the current config.
- **Limits:** no routing (`routes` is never used), no content type, no error status.

> [!WARNING]
> Errors inside `render()` turn into an empty 200 response, so clients can't tell a
> failure from an empty config.
```

- **Can do / Limits** is the "what this code can do and where it stops" part. Keep both
  concrete, and drop them for trivial blocks. For an import list, one line is enough:
  *"Nothing unusual."* or *"`requests` is imported but never used."*
- Callouts: `> [!WARNING]` for a real problem (bug, data loss, security), `> [!CAUTION]` for
  code that is dangerous to change, `> [!NOTE]` for something surprising but fine, and
  `> [!TIP]` for debugging hints ("If X fails, check Y"). One or two per page at most. If
  everything is highlighted, nothing is.
- **No line numbers.** `L42` is wrong as soon as a line is added above it. Quote the code
  (`except Exception`), or link the snippet by its hash:
  `[resolve()](#frag-3cd91f65)`. That works across pages: the next `frag.py fragment` fills
  in the path and keeps it right.
- For a split function (part 1/3, 2/3 ...), say what this part does within the whole.
- Mark uncertain points: *"Verify: assumes `items` is never empty. Callers in `api.py` seem
  to guarantee it."*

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
- **Leftovers**: functions that nothing calls, or only tests do. `frag.py unused` lists the
  likely ones.
- **Tests that test nothing**: no assertions, assertions that can't fail, mocks that
  replace the very thing under test.

Report what you find in `exceptions`, `security_notes`, `suggestions` and the notes, and
let it pull `code_health` down. Don't mention a checklist item just to say it's absent.

## A filled-in page

What an agent would pass to `frag.py fill` for a page with a single function:

```json
{
  "app/config.py/02-load_config.md": {
    "summary": "Loads the JSON config file and fills in the default port and debug flag.",
    "category": ["config", "io"],
    "code_health": 5,
    "risk": "medium",
    "exceptions": [
      "Missing file: open() raises FileNotFoundError, nobody catches it",
      "Invalid JSON: the error doesn't name the file",
      "A config that is a list instead of an object crashes on setdefault()"
    ],
    "side_effects": ["Reads the config file and the DEBUG environment variable"],
    "security_notes": [],
    "tested_by": [],
    "suggestions": [
      "Check that the config is an object and that port is a number in range",
      "Don't overwrite `debug` when DEBUG is not set",
      "Add tests for the defaults and for a malformed file"
    ],
    "description": "Reads the server's JSON config and adds defaults. `serve()` calls it before anything else. Nothing checks the shape of the file, so a bad config fails later and far away from the cause.",
    "notes": "Parses the file, sets `port` to 8080 when it is missing, and takes `debug` from the environment.\n\n- **Can do:** load any JSON object; extra keys pass through untouched.\n- **Limits:** no validation.\n\n> [!WARNING]\n> `data[\"debug\"] = ...` always overwrites the file's own `debug` key. A config with `\"debug\": true` does nothing unless `DEBUG=1` is set too."
  }
}
```

## READMEs

- **File README**: 2-3 sentences. What the file is responsible for, its entry points (which
  functions or classes the rest of the code uses), and anything that cuts across its pages
  ("all handlers share one unlocked connection").
- **Folder README**: what lives here and how the parts work together. One short paragraph.
- **Root README**: one paragraph. What the codebase does, its main parts, where execution
  starts, and the two or three areas a reviewer should prioritise.

Folders with a single entry and files with a single page get their description from the
script. You can still replace it.

## Common mistakes

- Retelling the code line by line ("then it loops over items, then it appends ..."). Say
  what it is for and what can go wrong, not how each line works.
- Explaining the same problem in the notes, the description, `exceptions`,
  `security_notes` and `suggestions`. Explain it once and name it elsewhere.
- Warnings that fit any code ("could have bugs", "consider adding tests" on every page). Be
  specific or leave them out.
- Giving every page a 7. The dashboard sorts by the score, so spread them by the rubric.
- Writing outside the regions, editing generated keys, or touching `reviewed_by_human`.
- Leaving a list empty instead of writing `[]`, so the page never counts as written.

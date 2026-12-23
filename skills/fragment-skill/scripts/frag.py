#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["tree-sitter>=0.23", "tree-sitter-language-pack>=1.29,<3", "numpy>=1.26"]
# [tool.uv]
# no-build-package = ["tree-sitter-language-pack"]
# ///
"""frag.py: break source code into reviewable markdown fragments.

Commands
  doctor     check (or --install) the dependencies, prefetch grammars
  fragment   build or refresh the fragment tree and the frag: markers in the source
  todo       list what still has to be written (descriptions, frontmatter values)
  export     print the texts and assessments as JSON (null = still to write)
  fill       write such a JSON file back into the pages
  validate   check frontmatter values, structure, and that pages match the source
  status     review progress
  find       locate a hash in the fragments and in the source
  unused     list functions, classes and methods that nothing seems to use
  graph      build the 3D graph page, frag-graph.html (``fragment`` does it too)
  publish    put the graph page online with GitHub Pages
  strip      remove the frag: markers from source files (the pages stay)

Run `frag.py <command> -h` for options.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SHOWN = 25      # entries per list, without --all
VENV = Path(os.environ.get("FRAG_VENV") or Path.home() / ".cache" / "frag-meant" / "venv")


def _venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _deps_ok() -> bool:
    try:
        import tree_sitter  # noqa: F401
        import tree_sitter_language_pack  # noqa: F401
    except ImportError:
        return False
    return True


def _has_numpy() -> bool:
    """Only the graph page needs it, so everything else works without."""
    from fraglib.graph import available

    return available()


def _in_private_venv() -> bool:
    # A venv's python is a symlink to the base interpreter, so compare prefixes,
    # not executables.
    try:
        return Path(sys.prefix).resolve() == VENV.resolve()
    except OSError:
        return False


def _reexec_in_venv(modules: str = "tree_sitter, tree_sitter_language_pack") -> None:
    """Run inside the private venv when the current interpreter lacks the deps."""
    py = _venv_python()
    if not py.exists() or os.environ.get("FRAG_REEXEC") == "1" or _in_private_venv():
        return
    # After a Python upgrade the venv may be broken. Then fall through to the install hint.
    check = subprocess.run([str(py), "-c", f"import {modules}"], capture_output=True)
    if check.returncode != 0:
        return
    env = dict(os.environ, FRAG_REEXEC="1")
    args = [str(py), str(Path(__file__).resolve()), *sys.argv[1:]]
    if os.name == "nt":
        sys.exit(subprocess.call(args, env=env))
    os.execve(str(py), args, env)


def _install() -> int:
    if sys.version_info < (3, 11):
        print(f"Python >= 3.11 is required (this is {sys.version.split()[0]}).", file=sys.stderr)
        return 3
    is_venv = (VENV / "pyvenv.cfg").exists()
    if VENV.exists() and not is_venv and any(VENV.iterdir()):
        print(f"{VENV} exists and is not a virtual environment; set FRAG_VENV to another folder.", file=sys.stderr)
        return 2
    print(f"Creating {VENV} and installing {HERE / 'requirements.txt'} ...", flush=True)
    # The command, not the ``venv`` module: it links the interpreter instead of copying
    # it, and a copied uv or Homebrew Python does not start.
    python = getattr(sys, "_base_executable", None) or sys.executable
    make = [python, "-m", "venv", *(["--clear"] if is_venv else []), str(VENV)]
    pip = [str(_venv_python()), "-m", "pip", "install", "-q", "--disable-pip-version-check",
           "-r", str(HERE / "requirements.txt")]
    try:
        subprocess.check_call(make)
        subprocess.check_call(pip)
    except (OSError, subprocess.CalledProcessError) as exc:
        shutil.rmtree(VENV, ignore_errors=True)     # half an environment would break every later run
        print(f"Installation failed: {exc}\nCheck the network connection, or use one of these instead:\n"
              f"  uv run {Path(__file__).resolve()} ...\n  pip install -r {HERE / 'requirements.txt'}", file=sys.stderr)
        return 3
    print("Done. frag.py will use this environment automatically from now on.", flush=True)
    return 0


# --------------------------------------------------------------------------


def cmd_doctor(args) -> int:
    if args.install and not (_deps_ok() and _has_numpy()):
        code = _install()
        if code:
            return code
        env = dict(os.environ, FRAG_REEXEC="1")
        cmd = [str(_venv_python()), str(Path(__file__).resolve()), "doctor"]
        if args.prefetch:
            cmd += ["--prefetch", *args.prefetch]
        return subprocess.call(cmd, env=env)
    print(f"python    {sys.version.split()[0]} ({sys.executable})")
    if sys.version_info < (3, 11):
        print("          needs >= 3.11")
    if not _deps_ok():
        from fraglib.parsing import INSTALL_HINT

        print("deps      MISSING\n")
        print(INSTALL_HINT)
        return 3
    import importlib.metadata as md

    for pkg in ("tree-sitter", "tree-sitter-language-pack"):
        try:
            print(f"{pkg:26} {md.version(pkg)}")
        except md.PackageNotFoundError:  # pragma: no cover
            print(f"{pkg:26} ?")
    if _has_numpy():
        print(f"{'numpy':26} {md.version('numpy')}")
    else:
        print(f"{'numpy':26} missing: no graph page (`frag.py doctor --install` adds it)")
    import tree_sitter_language_pack as tslp

    try:
        pack = tslp.Pack.default()
        print(f"grammar cache  {pack.cache_dir()}")
        print(f"downloaded     {', '.join(sorted(pack.downloaded_languages())) or '(none yet)'}")
    except Exception:  # pragma: no cover - older packs have no Pack
        pass
    if args.prefetch:
        from fraglib.pipeline import Config, OPTION_DEFAULTS, discover
        from fraglib.parsing import get_parser

        langs = set()
        for target in args.prefetch:
            p = Path(target).resolve()
            if p.is_dir():
                files, _ = discover(Config(p / "fragments", p, [""], dict(OPTION_DEFAULTS)))
                langs |= {lang.name for _, lang in files}
        for name in sorted(langs - {"lean"}) or ["python", "javascript", "typescript"]:
            try:
                get_parser(name)
                print(f"grammar ok     {name}")
            except Exception as exc:
                print(f"grammar FAILED {name}: {exc}")
                return 1
    print("ok")
    return 0


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_fragment(args) -> int:
    from fraglib.pipeline import FragError, make_config, run
    from fraglib.textutil import plural

    overrides = {
        "max_block_lines": args.max_block_lines, "max_md_lines": args.max_md_lines,
        "small_lines": args.small_lines, "all_langs": True if args.all_langs else None,
        "langs": [s.strip() for s in args.langs.split(",") if s.strip()] if args.langs else None,
        "annotate": args.annotate, "graph": args.graph,
    }
    try:
        cfg = make_config(args.paths, args.out, args.root, overrides)
        if args.exclude:
            cfg.options["exclude"] = sorted(set(cfg.options.get("exclude") or []) | set(args.exclude))
        result = run(cfg, dry_run=args.dry_run)
    except FragError as exc:
        print(f"frag: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json(result)
        return 0
    out = Path(result["out"])
    shown_out = _short(out)
    pre = "[dry run] would write" if args.dry_run else "wrote"
    print(f"frag: {plural(result['files'], 'file')} -> {plural(result['fragments'], 'fragment')} "
          f"({plural(result['blocks'], 'code block')}) in {shown_out}/")
    if result["source_files_annotated"]:
        verb = "would add/update" if args.dry_run else "added/updated"
        print(f"  {verb} frag: markers in {plural(len(result['source_files_annotated']), 'source file')}")
    print(f"  {pre} {len(result['md_written'])} markdown files, "
          f"{'would delete' if args.dry_run else 'deleted'} {len(result['md_deleted'])}")
    print(f"  new fragments: {result['new']} · stale: {result['stale']} · reviews reset by code changes: "
          f"{result['reset_reviews']}")
    _print_graph(result["graph"], out)
    for rel, n in result["annotation_partial"].items():
        print(f"  note: {rel}: {plural(n, 'marker')} left out (the file would not parse the same with them)")
    for rel in result["annotation_failed"]:
        print(f"  WARNING: {rel}: markers not written (the file would not parse the same afterwards)")
    if result["notes_dropped"]:
        gone = result["notes_dropped"]
        print(f"  {'would drop' if args.dry_run else 'dropped'} the notes of {plural(len(gone), 'snippet')} whose code "
              f"is no longer there: " + "; ".join(gone[:5]) + (" ..." if len(gone) > 5 else ""))
    if result["skipped"]:
        print(f"  skipped {len(result['skipped'])}: " + "; ".join(result["skipped"][:5])
              + (" ..." if len(result["skipped"]) > 5 else ""))
    if not args.dry_run and (result["new"] or result["stale"]):
        print(f"next: python3 {_short(Path(__file__).resolve())} todo -o {shown_out}")
    return 0


def _print_graph(graph: dict | None, out: Path) -> None:
    from fraglib.graph import DATA_DIR, PAGE
    from fraglib.textutil import plural

    if graph is None:
        return
    if "problem" in graph:
        print(f"  note: {PAGE} was not updated: {graph['problem']}")
    elif graph["nodes"]:
        data = "" if graph["single_file"] else f" (its data is in {DATA_DIR}/)"
        print(f"  graph: {_short(out / PAGE)}{data}: {plural(graph['nodes'], 'page')}, {plural(graph['links'], 'link')}, "
              f"{'updated' if graph['written'] or graph['deleted'] else 'unchanged'}")


def _short(path: Path) -> str:
    """A relative path when it is short and readable, else the absolute one."""
    try:
        rel = os.path.relpath(path)
    except ValueError:  # different drive on Windows
        return str(path)
    return rel if not rel.startswith("..") else str(path)


def _out_dir(args) -> Path:
    from fraglib.pipeline import find_out_dir

    if args.out:
        return Path(args.out).resolve()
    found = find_out_dir(Path.cwd())
    if found is None:
        print("frag: no fragments/frag.json found here or above; pass -o <fragments dir>", file=sys.stderr)
        sys.exit(2)
    return found


def _root_for(out: Path) -> Path | None:
    from fraglib.pipeline import load_config

    cfg = load_config(out)
    return cfg.root if cfg else None


def cmd_todo(args) -> int:
    from fraglib.checks import todo
    from fraglib.textutil import plural

    out = _out_dir(args)
    items = todo(out)
    if args.json:
        _print_json(items[: args.limit] if args.limit else items)
        return 0
    if not items:
        print("Nothing left to write. Run `frag.py validate` for a final check.")
        return 0
    shown = items[: args.limit] if args.limit else items
    for it in shown:
        tags = []
        if it["stale"]:
            tags.append("STALE: check " + (", ".join(it["stale_blocks"]) or "the page"))
        print(f"{out.name}/{it['md']}" + (f"  [{', '.join(tags)}]" if tags else ""))
        if it["missing"]:
            print(f"    fill: {', '.join(it['missing'])}")
        if it["blocks"]:
            blocks = ", ".join(f"{b['id']} ({'+'.join(b['missing'])})" for b in it["blocks"])
            print(f"    blocks: {blocks}")
    frags = sum(1 for i in items if i["type"] == "fragment")
    readmes = len(items) - frags
    more = f" (showing {len(shown)})" if len(shown) < len(items) else ""
    print(f"\nStill to write: {plural(frags, 'fragment')} and {plural(readmes, 'README')}{more}.")
    return 0


def cmd_export(args) -> int:
    from fraglib.fill import export

    data, unknown = export(_out_dir(args), args.names, only_todo=args.todo)
    if unknown:
        print(f"frag: nothing found for: {', '.join(unknown)}", file=sys.stderr)
        return 1
    _print_json(data)
    return 0


def _no_twins(pairs: list) -> dict:
    """JSON silently keeps the last of two equal keys; an answer would be lost."""
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"the key {key!r} appears twice")
        out[key] = value
    return out


def cmd_fill(args) -> int:
    from fraglib.checks import todo
    from fraglib.fill import fill
    from fraglib.textutil import plural

    out = _out_dir(args)
    data: dict = {}
    for name in args.json_file:
        try:
            text = sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")
            part = json.loads(text, object_pairs_hook=_no_twins)
        except OSError as exc:
            print(f"frag: cannot read {name}: {exc.strerror}", file=sys.stderr)
            return 2
        except ValueError as exc:
            print(f"frag: {name} is not valid: {exc}", file=sys.stderr)
            return 2
        if not isinstance(part, dict):
            print(f"frag: {name} must contain a JSON object with pages as keys", file=sys.stderr)
            return 2
        twice = sorted(set(part) & set(data))
        if twice:
            print(f"frag: {name}: already given in another file: {', '.join(twice)}", file=sys.stderr)
            return 2
        data.update(part)
    result = fill(out, data, dry_run=args.dry_run)
    if result.problems:
        for problem in result.problems:
            print(f"  {problem}")
        print(f"\n{plural(len(result.problems), 'problem')}; nothing was written.")
        return 1
    for warning in result.warnings:
        print(f"  note: {warning}")
    if args.dry_run:
        print(f"would fill {plural(len(result.pages), 'page')}; nothing was written.")
        return 0
    left = len(todo(out))
    print(f"filled {plural(len(result.pages), 'page')}; {left or 'nothing'} left to write. "
          "Run `frag.py fragment` to refresh the links and dashboards.")
    return 0


def cmd_validate(args) -> int:
    from fraglib.checks import validate
    from fraglib.textutil import plural

    out = _out_dir(args)
    rep = validate(out, _root_for(out), strict=args.strict)
    if args.json:
        _print_json({"fragments": rep.fragments, "readmes": rep.readmes,
                     "issues": [i.__dict__ for i in rep.issues]})
        return 1 if rep.errors else 0
    by_md: dict[str, list] = {}
    for issue in rep.issues:
        by_md.setdefault(issue.md, []).append(issue)
    for md, issues in by_md.items():
        print(f"{out.name}/{md}")
        for i in issues:
            print(f"    {i.level:7} {i.message}")
    n_err = len(rep.errors)
    n_warn = len(rep.issues) - n_err
    print(f"\nchecked {plural(rep.fragments, 'fragment')} and {plural(rep.readmes, 'README')}: "
          f"{plural(n_err, 'error')}, {plural(n_warn, 'warning')}")
    return 1 if n_err else 0


def cmd_status(args) -> int:
    from fraglib.checks import status

    out = _out_dir(args)
    data = status(out)
    if args.json:
        _print_json(data)
        return 0
    t = data["totals"]
    n = t["fragments"] or 1
    print(f"fragments        {t['fragments']}")
    print(f"reviewed (human) {t['reviewed']} ({round(100 * t['reviewed'] / n)}%)")
    print(f"still to write   {t['todo']}")
    print(f"stale            {t['stale']}")
    print(f"avg code health  {t['avg_code_health'] if t['avg_code_health'] is not None else '-'}")
    r = t["risk"]
    print(f"risk             high {r['high']} · medium {r['medium']} · low {r['low']} · unset {r['unset']}")
    if args.files:
        print()
        for rel, f in sorted(data["files"].items()):
            print(f"  {f['reviewed']:>3}/{f['fragments']:<3} reviewed  {f['todo']:>3} to write  {rel}")
    return 0


def cmd_find(args) -> int:
    from fraglib.checks import find
    from fraglib.pipeline import discover, load_config

    out = _out_dir(args)
    cfg = load_config(out)
    sources = [rel for rel, _ in discover(cfg)[0]] if cfg else []
    hits = find(out, cfg.root if cfg else None, args.id, sources)
    if args.json:
        _print_json(hits)
        return 0 if hits["fragments"] or hits["source"] else 1
    for h in hits["fragments"]:
        print(f"fragment  {out.name}/{h['md']}  ({h['heading']})")
    for h in hits["source"]:
        print(f"source    {h['file']}:{h['line']}")
    if not hits["fragments"] and not hits["source"]:
        print(f"frag:{hits['id']} not found")
        return 1
    return 0


def cmd_unused(args) -> int:
    from fraglib.pipeline import FragError
    from fraglib.textutil import plural
    from fraglib.unused import find_unused, project

    try:
        cfg = project(args.paths, args.out)
    except FragError as exc:
        print(f"frag: {exc}", file=sys.stderr)
        return 2
    result = find_unused(cfg)
    if args.json:
        _print_json({"checked": result.checked, "files": result.files, "not_checked": result.other_langs,
                     "found": [f.as_dict() for f in result.found]})
        return 0
    for why, title in (("nothing", "Nothing seems to use"), ("tests", "Only tests seem to use"),
                       ("unused", "Only used by something in this list")):
        found = [f for f in result.found if f.why == why]
        if not found:
            continue
        print(f"{title} ({len(found)}):")
        shown = found if args.all else found[:SHOWN]
        places = [f"{_short(cfg.root / f.node.rel)}:{f.node.line}" for f in shown]
        width = min(max(map(len, places)), 60)
        for place, f in zip(places, shown):
            notes = ["public"] if f.node.public else []
            if f.extends:
                notes.append("extends " + ", ".join(f.extends[:2]))
            if f.by:
                notes.append("used by " + ", ".join(f.by[:3]) + (" ..." if len(f.by) > 3 else ""))
            print(f"  {place:<{width}}  {f.node.kind} {f.node.name}" + (f"  ({'; '.join(notes)})" if notes else ""))
        if len(shown) < len(found):
            print(f"  ... and {len(found) - len(shown)} more (--all shows them)")
        print()
    print(f"checked {plural(result.checked, 'declaration')} in {plural(result.files, 'file')}: "
          f"{len(result.found) or 'nothing'} to look at")
    if result.other_langs:
        print(f"not checked: {', '.join(result.other_langs)}")
    if result.found:
        print("This is a search by name. Look before you delete: a library's public functions, a proof's final theorems and\n"
              "code that is called in a way the text does not show are listed too.")
    return 0


def cmd_graph(args) -> int:
    from fraglib.graph import GraphError, build, read_tree

    out = _out_dir(args)
    if args.link_base and not args.link_base.startswith(("https://", "http://")):
        print("frag: --link-base must be a web address that starts with https://", file=sys.stderr)
        return 2
    root = _root_for(out)
    try:
        result = build(out, read_tree(out), (root or out).name, link_base=args.link_base,
                       progress=None if args.json else lambda what: print(f"  {what} ...", flush=True))
    except GraphError as exc:
        print(f"frag: {exc}", file=sys.stderr)
        return 3
    if args.json:
        _print_json(result)
        return 0
    if not result["nodes"]:
        print("frag: there are no fragment pages here yet; run `frag.py fragment <paths>` first", file=sys.stderr)
        return 1
    _print_graph(result, out)
    if args.open:
        import webbrowser

        from fraglib.graph import PAGE

        webbrowser.open((out / PAGE).as_uri())
    return 0


def cmd_publish(args) -> int:
    from fraglib import publish as pub
    from fraglib.graph import GraphError, build, read_tree

    out = _out_dir(args)
    try:
        target = pub.find_target(out)
        pages_on = args.push and pub.check_push(target, args.allow_private)
        new = pub.write_workflow(target)
        result = build(out, read_tree(out), (_root_for(out) or out).name, link_base=target.link_base)
        if not result["nodes"]:
            print("frag: there are no fragment pages here yet; run `frag.py fragment <paths>` first", file=sys.stderr)
            return 1
        _print_graph(result, out)
        print(f"  {'wrote' if new else 'unchanged:'} {pub.WORKFLOW}")
        others = pub.other_changes(target)
        if others:
            print(f"  note: {len(others)} other changed file(s) in {_short(out)}/ are not part of this. Links on the site "
                  "lead to the version on GitHub, so commit and push them too.")
        if args.push:
            changed = pub.push(target, pages_on)
            print(f"{'Pushed. In a minute or two it is' if changed else 'Nothing new to push. It is'} at {target.site}")
            return 0
    except GraphError as exc:
        print(f"frag: {exc}", file=sys.stderr)
        return 3
    except pub.PublishError as exc:
        print(f"frag: {exc}", file=sys.stderr)
        return 2
    import shlex

    print(f"""
Nothing is online yet. `frag.py publish --push` does the rest, or do it by hand:
  1. On GitHub: Settings > Pages > Source: GitHub Actions
     (or: gh api -X POST repos/{target.slug}/pages -f build_type=workflow)
  2. git add {' '.join(shlex.quote(f) for f in pub.files(target))}
     git commit -m "Publish the graph page" && git push
Then it is at {target.site}
A Pages site is normally open to everyone, even when the repository is private.""")
    return 0


def cmd_strip(args) -> int:
    from fraglib.pipeline import load_config, run, strip_markers
    from fraglib.textutil import plural

    cfg = None if args.paths else load_config(_out_dir(args))
    changed, failed = strip_markers(cfg, args.paths, dry_run=args.dry_run)
    verb = "would strip" if args.dry_run else "stripped"
    for path in changed:
        print(f"{verb} {_short(Path(path))}")
    for path in failed:
        print(f"WARNING: {_short(Path(path))}: left alone (it would not parse the same without the markers)")
    print(f"{verb} markers from {plural(len(changed), 'file')}")
    if cfg is not None and not args.dry_run:
        cfg.options["annotate"] = False     # line numbers moved; keep the pages right
        run(cfg)
        print("The pages keep their hashes and notes. `frag.py fragment --annotate` puts the markers back.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="frag.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="check dependencies; --install sets up a private venv")
    d.add_argument("--install", action="store_true", help="create ~/.cache/frag-meant/venv with the dependencies")
    d.add_argument("--prefetch", nargs="*", metavar="PATH",
                   help="download the grammars needed for these folders")
    d.set_defaults(fn=cmd_doctor)

    f = sub.add_parser("fragment", help="build or refresh the fragment tree")
    f.add_argument("paths", nargs="*", help="files or folders to (re)fragment; omit to refresh what is tracked")
    f.add_argument("-o", "--out", help="output folder (default: <project root>/fragments)")
    f.add_argument("--root", help="project root (default: git top level of the first path)")
    f.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    f.add_argument("--annotate", action=argparse.BooleanOptionalAction, default=None,
                   help="write frag: markers into the source (on by default; the choice is remembered)")
    f.add_argument("--graph", action=argparse.BooleanOptionalAction, default=None,
                   help="build the 3D graph page as well (on by default; the choice is remembered)")
    f.add_argument("--max-block-lines", type=int, help="split longer functions into parts (default 80)")
    f.add_argument("--max-md-lines", type=int, help="split units bigger than this into several .md (default 300)")
    f.add_argument("--small-lines", type=int, help="functions up to this size are packed together (default 6)")
    f.add_argument("--langs", help="comma-separated grammar names to include (e.g. python,go)")
    f.add_argument("--all-langs", action="store_true", help="also fragment markup/styles/data (html, css, yaml, ...)")
    f.add_argument("--exclude", action="append", metavar="GLOB", help="skip matching paths (repeatable)")
    f.add_argument("--json", action="store_true", help="machine-readable summary")
    f.set_defaults(fn=cmd_fragment)

    for name, fn, helptext in (
        ("todo", cmd_todo, "list fragments and READMEs that still need writing"),
        ("validate", cmd_validate, "check frontmatter, structure, and sync with the source"),
        ("status", cmd_status, "review progress"),
    ):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("-o", "--out", help="fragments folder (default: nearest fragments/frag.json)")
        s.add_argument("--json", action="store_true")
        if name == "todo":
            s.add_argument("--limit", type=int, default=0, help="show at most N entries")
        if name == "validate":
            s.add_argument("--strict", action="store_true", help="treat unwritten fields as errors")
        if name == "status":
            s.add_argument("--files", action="store_true", help="per-file breakdown")
        s.set_defaults(fn=fn)

    ex = sub.add_parser("export", help="print the texts and assessments as JSON (null = still to write)")
    ex.add_argument("names", nargs="*", help="source files or folders, pages, or hashes (default: everything)")
    ex.add_argument("-o", "--out", help="fragments folder (default: nearest fragments/frag.json)")
    ex.add_argument("--todo", action="store_true", help="only pages that still need writing")
    ex.set_defaults(fn=cmd_export)

    fl = sub.add_parser("fill", help="write descriptions and assessments from JSON into the pages")
    fl.add_argument("json_file", nargs="+", help='JSON file(s), or "-" for stdin: {"<page>": {"summary": ..., ...}}')
    fl.add_argument("-o", "--out", help="fragments folder (default: nearest fragments/frag.json)")
    fl.add_argument("--dry-run", action="store_true", help="check the JSON, write nothing")
    fl.set_defaults(fn=cmd_fill)

    fi = sub.add_parser("find", help="locate a hash in fragments and source")
    fi.add_argument("id", help="the 8-character hash, with or without 'frag:'")
    fi.add_argument("-o", "--out")
    fi.add_argument("--json", action="store_true")
    fi.set_defaults(fn=cmd_find)

    un = sub.add_parser("unused", help="list functions, classes and methods that nothing seems to use")
    un.add_argument("paths", nargs="*", help="files or folders to check (default: what is tracked, else this folder)")
    un.add_argument("-o", "--out", help="fragments folder (default: the nearest one; not needed)")
    un.add_argument("--all", action="store_true", help=f"show everything, not only the first {SHOWN} of each list")
    un.add_argument("--json", action="store_true")
    un.set_defaults(fn=cmd_unused)

    gr = sub.add_parser("graph", help="build the 3D graph page from the fragment pages")
    gr.add_argument("-o", "--out", help="fragments folder (default: nearest fragments/frag.json)")
    gr.add_argument("--open", action="store_true", help="show it in the browser afterwards")
    gr.add_argument("--link-base", metavar="URL", help="web address of the fragments folder for links to the .md files "
                    '(remembered; "" goes back to links next to the page)')
    gr.add_argument("--json", action="store_true", help="machine-readable summary")
    gr.set_defaults(fn=cmd_graph)

    pb = sub.add_parser("publish", help="put the graph page online with GitHub Pages")
    pb.add_argument("-o", "--out", help="fragments folder (default: nearest fragments/frag.json)")
    pb.add_argument("--push", action="store_true",
                    help="really publish: commit the page and its workflow, turn Pages on, push (needs gh)")
    pb.add_argument("--allow-private", action="store_true", help="also publish when the repository is private")
    pb.set_defaults(fn=cmd_publish)

    st = sub.add_parser("strip", help="remove frag: markers from source files (the pages stay)")
    st.add_argument("paths", nargs="*", help="files or folders (default: everything tracked)")
    st.add_argument("-o", "--out")
    st.add_argument("--dry-run", action="store_true")
    st.set_defaults(fn=cmd_strip)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd in ("graph", "publish"):     # reads the pages only, so it does not need the parsers
        if not _has_numpy():
            _reexec_in_venv("numpy")
        return args.fn(args)
    if not _deps_ok():
        _reexec_in_venv()
    elif args.cmd == "fragment" and not _has_numpy():
        _reexec_in_venv("tree_sitter, tree_sitter_language_pack, numpy")
    if args.cmd != "doctor" and not _deps_ok():
        from fraglib.parsing import INSTALL_HINT

        print(INSTALL_HINT, file=sys.stderr)
        return 3
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["tree-sitter>=0.23", "tree-sitter-language-pack>=2.0,<3"]
# ///
"""frag.py: break source code into reviewable markdown fragments.

Commands
  doctor     check (or --install) the dependencies, prefetch grammars
  fragment   build or refresh the fragment tree and the frag: markers in the source
  todo       list what still has to be written (descriptions, frontmatter values)
  validate   check frontmatter values, structure, and that pages match the source
  status     review progress
  find       locate a hash in the fragments and in the source
  strip      remove the frag: markers from source files

Run `frag.py <command> -h` for options.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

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


def _in_private_venv() -> bool:
    # A venv's python is a symlink to the base interpreter, so compare prefixes,
    # not executables.
    try:
        return Path(sys.prefix).resolve() == VENV.resolve()
    except OSError:
        return False


def _reexec_in_venv() -> None:
    """Run inside the private venv when the current interpreter lacks the deps."""
    py = _venv_python()
    if not py.exists() or os.environ.get("FRAG_REEXEC") == "1" or _in_private_venv():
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
    import venv

    print(f"Creating {VENV} and installing {HERE / 'requirements.txt'} ...")
    venv.EnvBuilder(with_pip=True, clear=False).create(VENV)
    py = str(_venv_python())
    subprocess.check_call([py, "-m", "pip", "install", "-q", "--disable-pip-version-check",
                           "-r", str(HERE / "requirements.txt")])
    print("Done. frag.py will use this environment automatically from now on.")
    return 0


# --------------------------------------------------------------------------


def cmd_doctor(args) -> int:
    if args.install and not _deps_ok():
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

    overrides = {
        "max_block_lines": args.max_block_lines, "max_md_lines": args.max_md_lines,
        "small_lines": args.small_lines, "all_langs": True if args.all_langs else None,
        "langs": [s.strip() for s in args.langs.split(",") if s.strip()] if args.langs else None,
        "annotate": False if args.no_annotate else None,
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
    print(f"frag: {result['files']} files -> {result['fragments']} fragments "
          f"({result['blocks']} code blocks) in {shown_out}/")
    if result["source_files_annotated"]:
        verb = "would add/update" if args.dry_run else "added/updated"
        print(f"  {verb} frag: markers in {len(result['source_files_annotated'])} source files")
    print(f"  {pre} {len(result['md_written'])} markdown files, "
          f"{'would delete' if args.dry_run else 'deleted'} {len(result['md_deleted'])}")
    print(f"  new fragments: {result['new']} · stale: {result['stale']} · reviews reset by code changes: "
          f"{result['reset_reviews']}")
    for rel in result["annotation_partial"]:
        print(f"  note: {rel}: markers only at unit level (inner markers failed verification)")
    for rel in result["annotation_failed"]:
        print(f"  WARNING: {rel}: markers not written (the file would not parse the same afterwards)")
    if result["skipped"]:
        print(f"  skipped {len(result['skipped'])}: " + "; ".join(result["skipped"][:5])
              + (" ..." if len(result["skipped"]) > 5 else ""))
    if not args.dry_run:
        print(f"next: python3 {_short(Path(__file__).resolve())} todo -o {shown_out}")
    return 0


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
            tags.append("STALE")
        print(f"{out.name}/{it['md']}" + (f"  [{', '.join(tags)}]" if tags else ""))
        if it["missing"]:
            print(f"    fill: {', '.join(it['missing'])}")
        if it["blocks"]:
            blocks = ", ".join(f"{b['id']} ({'+'.join(b['missing'])})" for b in it["blocks"])
            print(f"    blocks: {blocks}")
    frags = sum(1 for i in items if i["type"] == "fragment")
    readmes = len(items) - frags
    more = f" (showing {len(shown)})" if len(shown) < len(items) else ""
    print(f"\n{frags} fragments and {readmes} READMEs still need writing{more}.")
    return 0


def cmd_validate(args) -> int:
    from fraglib.checks import validate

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
    print(f"\nchecked {rep.fragments} fragments and {rep.readmes} READMEs: {n_err} errors, {n_warn} warnings")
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


def cmd_strip(args) -> int:
    from fraglib.pipeline import load_config, strip_markers

    cfg = None
    if not args.paths:
        out = _out_dir(args)
        cfg = load_config(out)
    changed = strip_markers(cfg, args.paths, dry_run=args.dry_run)
    verb = "would strip" if args.dry_run else "stripped"
    for path in changed:
        print(f"{verb} {os.path.relpath(path)}")
    print(f"{verb} markers from {len(changed)} files")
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
    f.add_argument("--no-annotate", action="store_true", help="do not write frag: markers into the source")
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

    fi = sub.add_parser("find", help="locate a hash in fragments and source")
    fi.add_argument("id", help="the 8-character hash, with or without 'frag:'")
    fi.add_argument("-o", "--out")
    fi.add_argument("--json", action="store_true")
    fi.set_defaults(fn=cmd_find)

    st = sub.add_parser("strip", help="remove frag: markers from source files")
    st.add_argument("paths", nargs="*", help="files or folders (default: everything tracked)")
    st.add_argument("-o", "--out")
    st.add_argument("--dry-run", action="store_true")
    st.set_defaults(fn=cmd_strip)
    return p


def main(argv: list[str] | None = None) -> int:
    if not _deps_ok():
        _reexec_in_venv()
    args = build_parser().parse_args(argv)
    if args.cmd != "doctor" and not _deps_ok():
        from fraglib.parsing import INSTALL_HINT

        print(INSTALL_HINT, file=sys.stderr)
        return 3
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

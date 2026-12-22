#!/usr/bin/env python3
"""frag_batch.py: let cheap agents fill many fragment pages in few tool calls.

  plan    split the unwritten pages into batches of whole source files
  export  write one batch as a compact worksheet (code + ids, nothing else)
  check   lint an answer file without writing anything
  apply   lint an answer file and write it into the pages (all or nothing per page)

An agent reads one worksheet and writes one answer file, instead of opening and
editing every page. Answer format (plain text, so LaTeX needs no escaping):

  @@page <page id>
  summary: one line, plain text
  category: definition, lemma
  code_health: 8
  risk: low
  exceptions: first item ;; second item        (empty = nothing to report)
  side_effects:
  security_notes:
  tested_by:
  suggestions:
  @@description
  markdown with $LaTeX$
  @@block <block id>
  one intro line
  @@notes
  markdown with $LaTeX$

The review fields (reviewed_by_human, reviewer ...) cannot be set from here.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fraglib.checks import RISKS  # noqa: E402
from fraglib.mdfile import has_todo, parse_doc  # noqa: E402
from fraglib.yamlish import FrontMatter, split_document  # noqa: E402

LISTS = ["exceptions", "side_effects", "security_notes", "tested_by", "suggestions"]
FIELDS = ["summary", "category", "code_health", "risk", *LISTS]
MATH_RE = re.compile(r"\$\$(.+?)\$\$|\$(?!\$)((?:[^$\n]|\n(?!\n))+?)\$", re.S)
CODE_RE = re.compile(r"(`+)(.+?)\1", re.S)
NAME_RE = re.compile(r"[^\W\d][\w'!?₀-₉]*(?:\.[^\W\d][\w'!?₀-₉]*)*")
LINE_RE = re.compile(r"\bL(\d+)(?:[–-]L?(\d+))?\b")


# ------------------------------------------------------------------ reading


def pages(out: Path) -> list[dict]:
    """Every fragment page, in source order."""
    found = []
    for path in sorted(out.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        if "<!-- frag:readme" in text or "<!-- frag:" not in text:
            continue
        doc = parse_doc(text)
        first, _, last = str(doc.fm.get("lines")).partition("-")
        found.append({"path": path, "doc": doc, "id": doc.fm.get("id"), "source": doc.fm.get("source"),
                      "first": int(first), "last": int(last or first),
                      "todo": has_todo(doc.description) or any(has_todo(b.notes) for b in doc.blocks.values())})
    return sorted(found, key=lambda p: (p["source"], p["first"]))


def plan(args) -> int:
    todo: dict[str, list[dict]] = {}
    for p in pages(args.out):
        if p["todo"] and any(p["source"].startswith(prefix) for prefix in args.prefix or [""]):
            todo.setdefault(p["source"], []).append(p)
    batches: list[dict] = []
    for source, ps in sorted(todo.items()):
        cur, size = [], 0
        for p in ps:  # a file bigger than one batch is cut between pages
            n = sum(len(b.code or "") for b in p["doc"].blocks.values()) + 200
            if cur and size + n > args.size:
                batches.append({"size": size, "ids": cur, "sources": [source]})
                cur, size = [], 0
            cur.append(p["id"])
            size += n
        last = batches[-1] if batches else None
        if last and last["size"] + size <= args.size and last["sources"][-1] != source:
            last["ids"] += cur
            last["size"] += size
            last["sources"].append(source)
        elif cur:
            batches.append({"size": size, "ids": cur, "sources": [source]})
    args.work.mkdir(parents=True, exist_ok=True)
    (args.work / "plan.json").write_text(json.dumps(batches, indent=1), encoding="utf-8")
    for i, b in enumerate(batches):
        print(f"{i:4} {b['size'] // 1000:4}k chars {len(b['ids']):4} pages  {', '.join(b['sources'][:3])}"
              + (" ..." if len(b["sources"]) > 3 else ""))
    return 0


def export(args) -> int:
    batches = json.loads((args.work / "plan.json").read_text(encoding="utf-8"))
    by_id = {p["id"]: p for p in pages(args.out)}
    for n in args.batch:
        out, source = [], None
        for pid in batches[n]["ids"]:
            p = by_id[pid]
            if p["source"] != source:
                source = p["source"]
                out.append(f"######## FILE {source}")
            out.append(f"==== PAGE {pid} · {p['doc'].fm.get('kind')} · L{p['first']}-{p['last']}")
            for bid, b in p["doc"].blocks.items():
                a, z = b.lines or (0, 0)
                out += [f"-- BLOCK {bid} · L{a}-{z}", b.code or ""]
        path = args.work / f"batch-{n:04d}.txt"
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        print(path)
    return 0


# ------------------------------------------------------------------ answers


def parse_answers(text: str) -> tuple[list[dict], list[str]]:
    answers, errors = [], []
    page = block = None
    target: list[str] | None = None
    for n, line in enumerate(text.split("\n"), 1):
        m = re.match(r"^@@(page|description|block|notes)\b[ \t]*([0-9a-f]{8})?[ \t]*$", line)
        if m:
            kind, ident = m.groups()
            if kind == "page":
                page = {"id": ident, "fields": {}, "description": [], "blocks": {}}
                answers.append(page)
                target = None
            elif page is None:
                errors.append(f"line {n}: @@{kind} before any @@page")
            elif kind == "description":
                target = page["description"]
            elif kind == "block":
                block = page["blocks"][ident] = {"intro": [], "notes": []}
                target = block["intro"]
            elif block is not None:
                target = block["notes"]
            continue
        if line.startswith("@@"):
            errors.append(f"line {n}: cannot read {line[:40]!r}")
        elif target is not None:
            target.append(line)
        elif page is not None and line.strip():
            key, sep, value = line.partition(":")
            if not sep or key.strip() not in FIELDS:
                errors.append(f"line {n}: unknown field {line[:40]!r}")
            else:
                page["fields"][key.strip()] = value.strip()
    for a in answers:
        a["description"] = "\n".join(a["description"]).strip()
        for b in a["blocks"].values():
            b["intro"], b["notes"] = ("\n".join(b[k]).strip() for k in ("intro", "notes"))
    return answers, errors


def _outside_code(text: str, fn) -> str:
    out, pos = [], 0
    for m in CODE_RE.finditer(text):
        out += [fn(text[pos:m.start()]), m.group()]
        pos = m.end()
    return "".join(out) + fn(text[pos:])


def tidy_math(text: str) -> str:
    """Rewrite the LaTeX that GitHub's markdown would mangle before MathJax sees it."""
    def one(m):
        body = m.group(1) or m.group(2)
        body = body.replace(r"\{", r"\lbrace ").replace(r"\}", r"\rbrace ")
        body = re.sub(r"(?<!\\)<", r"\\lt ", body)
        body = re.sub(r"(?<!\\)>", r"\\gt ", body)
        body = re.sub(r"(?<!\\)\*", r"\\ast ", body)
        return f"$${body}$$" if m.group(1) else f"${body.strip()}$"
    text = _outside_code(text, lambda t: MATH_RE.sub(one, t))
    # A display formula on its own line needs blank lines around it to render everywhere.
    return re.sub(r"\n*^(\$\$[^$]+\$\$)[ \t]*$\n*", r"\n\n\1\n\n", text, flags=re.M).strip()


def formulas(text: str) -> tuple[list[str], bool]:
    """The formulas, and whether a stray ``$`` is left over."""
    plain = CODE_RE.sub(" ", text)
    found = [m.group(1) or m.group(2) for m in MATH_RE.finditer(plain)]
    return found, "$" in MATH_RE.sub(" ", plain).replace(r"\$", "")


def katex_errors(work: Path, items: list[str]) -> dict[int, str]:
    if not items:
        return {}
    script = ("const k=require('katex');let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const o={};"
              "JSON.parse(s).forEach((f,i)=>{try{k.renderToString(f,{strict:'ignore'})}"
              "catch(e){o[i]=String(e.message).slice(0,160)}});console.log(JSON.stringify(o))})")
    r = subprocess.run([shutil.which("node") or "node", "-e", script], input=json.dumps(items),
                       capture_output=True, text=True, cwd=work)
    if r.returncode:
        raise SystemExit(f"KaTeX is needed: run `npm install katex` in {work}\n{r.stderr[:300]}")
    return {int(k): v for k, v in json.loads(r.stdout).items()}


def lint(args, answers: list[dict], by_id: dict[str, dict]) -> dict[str, list[str]]:
    names_file = args.work / "names.txt"
    if not names_file.exists():
        root = args.out.parent
        words: set[str] = set()
        for p in root.rglob("*.lean"):
            if p.is_dir():  # a page folder is named after its source file
                continue
            words.update(w for name in NAME_RE.findall(p.read_text(encoding="utf-8")) for w in name.split("."))
        names_file.write_text("\n".join(sorted(words)), encoding="utf-8")
    known = set(names_file.read_text(encoding="utf-8").split("\n"))
    problems: dict[str, list[str]] = {}
    maths: list[tuple[str, str, str]] = []
    for a in answers:
        errs = problems.setdefault(a["id"], [])
        p = by_id.get(a["id"])
        if p is None:
            errs.append("no such page id")
            continue
        f = a["fields"]
        errs += [f"field `{k}` is missing" for k in FIELDS if k not in f]
        if not f.get("summary") or len(f.get("summary", "")) > 160:
            errs.append("summary must be 1-160 characters")
        if "$" in f.get("summary", ""):
            errs.append("summary must be plain text (Unicode, no $)")
        if not re.fullmatch(r"10|[1-9]", f.get("code_health", "")):
            errs.append("code_health must be 1-10")
        if f.get("risk") not in RISKS:
            errs.append("risk must be low, medium or high")
        if not f.get("category"):
            errs.append("category is empty")
        want, got = list(p["doc"].blocks), list(a["blocks"])
        if set(want) != set(got):
            errs.append(f"blocks missing: {sorted(set(want) - set(got))} unknown: {sorted(set(got) - set(want))}")
        texts = [("description", a["description"])]
        for bid, b in a["blocks"].items():
            texts += [(f"{bid} intro", b["intro"]), (f"{bid} notes", b["notes"])]
        texts += [(k, f.get(k, "")) for k in LISTS]
        for where, text in texts:
            if where not in LISTS and not text:
                errs.append(f"{where} is empty")
            if "TODO" in text or "<!--" in text or re.search(r"(?m)^#{1,6} ", text):
                errs.append(f"{where}: no TODO, headings or HTML comments")
            found, stray = formulas(tidy_math(text))
            if stray:
                errs.append(f"{where}: unbalanced $")
            maths += [(a["id"], where, m) for m in found]
            for m in LINE_RE.finditer(text):
                for v in (m.group(1), m.group(2)):
                    if v and not p["first"] <= int(v) <= p["last"]:
                        errs.append(f"{where}: L{v} is outside this page (L{p['first']}-{p['last']})")
            for _, code in CODE_RE.findall(text):
                bad = [w for name in NAME_RE.findall(code) for w in name.split(".") if w not in known]
                if bad:
                    errs.append(f"{where}: `{code[:60]}` names something not in the source: {bad[:3]}")
    for i, msg in katex_errors(args.work, [m for _, _, m in maths]).items():
        pid, where, formula = maths[i]
        problems[pid].append(f"{where}: LaTeX ${formula[:80]}$: {msg}")
    return problems


def write_page(p: dict, a: dict) -> None:
    path = p["path"]
    text = path.read_text(encoding="utf-8")
    fm_text, body = split_document(text)
    fm = FrontMatter.parse(fm_text)
    f = a["fields"]
    fm.set("summary", f["summary"])
    fm.set("category", [c.strip() for c in f["category"].split(",") if c.strip()])
    fm.set("code_health", int(f["code_health"]))
    fm.set("risk", f["risk"])
    for key in LISTS:
        fm.set(key, [tidy_math(v.strip()) for v in f[key].split(";;") if v.strip()])

    def region(s: str, name: str, value: str) -> str:
        start, end = f"<!-- frag:{name} -->\n", f"\n<!-- /frag:{name} -->"
        i = s.index(start) + len(start)
        return s[:i] + tidy_math(value) + s[s.index(end, i):]

    head, *parts = re.split(r'(?m)^(?=<a id="frag-[0-9a-f]{8}"></a>$)', body)
    head = region(head, "description", a["description"])
    done = []
    for part in parts:
        b = a["blocks"][part[len('<a id="frag-'):][:8]]
        done.append(region(region(part, "intro", b["intro"]), "notes", b["notes"]))
    path.write_text("---\n" + fm.text() + "\n---\n" + head + "".join(done), encoding="utf-8")


def answers_cmd(args) -> int:
    by_id = {p["id"]: p for p in pages(args.out)}
    bad = total = 0
    for file in args.answers:
        answers, errors = parse_answers(file.read_text(encoding="utf-8"))
        problems = lint(args, answers, by_id)
        for e in errors:
            print(f"{file.name}: {e}")
        for pid, errs in problems.items():
            for e in errs:
                print(f"{file.name}: page {pid}: {e}")
        m = re.search(r"(\d{4})", file.name)
        if m:
            batch = json.loads((args.work / "plan.json").read_text(encoding="utf-8"))[int(m.group(1))]
            missing = [i for i in batch["ids"] if i not in problems]
            if missing:
                print(f"{file.name}: {len(missing)} pages not answered: {' '.join(missing)}")
            bad += len(missing)
        bad += len(errors) + sum(bool(e) for e in problems.values())
        total += len(answers)
        if args.cmd == "apply" and not errors:
            for a in answers:
                if not problems[a["id"]]:
                    write_page(by_id[a["id"]], a)
    print(f"{total} pages, {bad} with problems" + ("" if bad else ": OK"))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("plan", plan), ("export", export), ("check", answers_cmd), ("apply", answers_cmd)):
        s = sub.add_parser(name)
        s.add_argument("-o", "--out", type=Path, required=True, help="the fragments folder")
        s.add_argument("-w", "--work", type=Path, required=True, help="scratch folder for batches and answers")
        if name == "plan":
            s.add_argument("--size", type=int, default=60_000, help="characters of code per batch")
            s.add_argument("prefix", nargs="*", help="only sources that start with one of these")
        elif name == "export":
            s.add_argument("batch", type=int, nargs="+")
        else:
            s.add_argument("answers", type=Path, nargs="+")
        s.set_defaults(fn=fn)
    args = ap.parse_args()
    args.out, args.work = args.out.resolve(), args.work.resolve()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

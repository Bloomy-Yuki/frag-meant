# Reviewing Lean 4 proofs

Read this together with [review-guide.md](review-guide.md). The page format is the same, but
the questions are different.

## What the reviewer needs from you

If the project builds without `sorry` or extra axioms, Lean's kernel has checked every proof
step. Don't spend the reviewer's time on whether a tactic is valid. What Lean cannot check:

1. **Does the statement say what is claimed?** Compare the headline theorem with the paper or
   announcement, quantifier by quantifier.
2. **Do the definitions mean what their names say?** A theorem about `IsSmooth` is only as
   good as the project's `IsSmooth`.
3. **What is assumed?** Axioms, `sorry`, extra hypotheses, `native_decide`.
4. **What is the idea?** For a human reader: the strategy, and which lemma carries the weight.

## Order of work

1. Find the headline theorems: the project README, `formalization.yaml`, the
   `theorem_names` in comparator configs, or a final `#print axioms`.
2. Read each headline **statement** block and follow its `uses` links to every project
   definition, then the definitions those use. Write these pages first and most carefully.
   This is usually a small part of the project.
3. Then the lemmas the headline **proof** uses, one level at a time.
4. Everything else last. For a very large project, agree with the user where to stop.

## Finding what is assumed

Check the whole source, not only the page you are on:

```bash
grep -rnE '\b(sorry|admit|native_decide|implemented_by|extern|unsafe)\b|^axiom|skipKernelTC' --include='*.lean' .
```

- `sorry` in a comparator challenge file is expected: it is the statement to be proved.
- `native_decide` trusts the Lean compiler as well as the kernel.
- The usual axioms are `propext`, `Classical.choice` and `Quot.sound`. Anything else needs an
  explanation. `#print axioms name` is the authoritative list, but it needs a working build.
  Never report its result, or that the project compiles, unless you ran it.

Building a Lean project runs code from that project. Ask the user before you build one.

## Traps in statements and definitions

- **Vacuous**: hypotheses that contradict each other, or an empty type, make anything provable.
  Is there an example that satisfies all of them?
- **Totalised functions**: `x / 0 = 0`, `Nat` subtraction stops at 0, `Real.sqrt` and
  `Real.log` of negative numbers, `deriv` of a non-differentiable function is 0, `∫` of a
  non-integrable function is 0, `sSup` of an unbounded set of reals is 0, `tsum` of a
  non-summable family is 0.
- **Quantifiers**: order of `∀` and `∃`, a constant that may depend on `n`, "for all large n"
  against "for all n", `<` against `≤`.
- **Assumptions out of sight**: `variable` lines far above the theorem, instance arguments,
  fields of a structure or class that hold the hard part as data.
- **Types and coercions**: `ℕ` / `ℤ` / `ℝ` casts, division in `ℕ`, the norm on `Fin n → ℝ`
  (sup norm, not Euclidean).
- **Redefinitions**: local notation or a project definition that reuses a Mathlib name.
- **Weaker than advertised**: a special case, an extra hypothesis, or a conditional result.

## The fields

| Field | For Lean |
|---|---|
| `summary` | The mathematical content in words: "Every admissible 40-tuple has infinitely many translates with two primes." |
| `category` | `main-result`, `definition`, `lemma`, `axiom`, `notation`, `computation` |
| `code_health` | Definitions and statements: does it faithfully say what it should? Proofs: can a person follow it? A statement that is probably not what is claimed scores 3 or lower; an unexplained `sorry` or `axiom` 2 or lower. A valid but unreadable proof scores 5-6. |
| `risk` | `high`: headline statements, the definitions they rest on, every axiom, `sorry` or `native_decide`. `medium`: key lemmas, definitions used only in proofs. `low`: routine lemmas that the kernel checks. |
| `exceptions` | What could make the result wrong or empty: the traps above, with the line |
| `side_effects` | Global effects: instances, `@[simp]`, notation, `set_option`. Otherwise `[]` |
| `security_notes` | Trust: `native_decide`, `implemented_by`, metaprogramming that adds declarations. Otherwise `[]` |
| `tested_by` | Sanity checks: `example`s, equivalence lemmas with a Mathlib notion, a comparator config |
| `suggestions` | "Prove `IsFoo ↔ Mathlib.Foo`", "Show the hypotheses are satisfiable" |

## The prose

- **Statement and definition blocks**: restate it in ordinary mathematics (LaTeX in `$...$` is
  fine), name each hypothesis, and say how it compares with the source ("Theorem 1.2 in the
  paper; here with `0 < ε` made explicit"). Use **Says** / **Does not say** instead of
  **Can do** / **Limits**.
- **Proof blocks**: the idea in two to four sentences and the lemma that does the work. Say what
  a part achieves ("reduces to the case of finite support"). Never go tactic by tactic.
- **Machine-found proofs** are often opaque: long `simp` / `nlinarith` calls with odd hints. Say
  so if you can't find the idea. Don't make up an explanation.

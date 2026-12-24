Prove a theorem in Lean 4.37, without Mathlib.

The module `Task` contains:

```lean
/-- A fee in basis points, rounded up to a whole unit. -/
def fee (amount bps : Nat) : Nat := (amount * bps + 9999) / 10000

/-- A fee of at most 100% never exceeds the amount, never undercharges,
and overcharges by less than one unit. -/
def Goal : Prop := ∀ amount bps, bps ≤ 10000 →
  fee amount bps ≤ amount ∧
  amount * bps ≤ fee amount bps * 10000 ∧
  fee amount bps * 10000 < amount * bps + 10000
```

Write `/app/Submission.lean`. It must start with `import Task` and prove `theorem solution : Goal`. You may also `import Std`, and add helper definitions and theorems of your own.

The proof is checked by Lean's kernel. It may use only the standard axioms `propext`, `Classical.choice` and `Quot.sound`, so `sorry`, new axioms and `native_decide` don't count.

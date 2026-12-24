Prove a theorem in Lean 4.37, without Mathlib.

The module `Task` contains:

```lean
/-- The sum of a list. -/
def total : List Nat → Nat
  | [] => 0
  | x :: xs => x + total xs

/-- Joining two lists adds their sums. -/
def Goal : Prop := ∀ xs ys, total (xs ++ ys) = total xs + total ys
```

Write `/app/Submission.lean`. It must start with `import Task` and prove `theorem solution : Goal`. You may also `import Std`, and add helper definitions and theorems of your own.

The proof is checked by Lean's kernel. It may use only the standard axioms `propext`, `Classical.choice` and `Quot.sound`, so `sorry`, new axioms and `native_decide` don't count.

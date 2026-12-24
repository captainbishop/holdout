Prove a theorem in Lean 4.37, without Mathlib.

The module `Task` contains:

```lean
def place (x : Nat) : List Nat → List Nat
  | [] => [x]
  | y :: ys => if x ≤ y then x :: y :: ys else y :: place x ys

def sort : List Nat → List Nat
  | [] => []
  | x :: xs => place x (sort xs)

/-- The output is in order and holds exactly the input's elements. -/
def Goal : Prop := ∀ xs, (sort xs).Pairwise (· ≤ ·) ∧ (sort xs).Perm xs
```

Write `/app/Submission.lean`. It must start with `import Task` and prove `theorem solution : Goal`. You may also `import Std`, and add helper definitions and theorems of your own.

The proof is checked by Lean's kernel. It may use only the standard axioms `propext`, `Classical.choice` and `Quot.sound`, so `sorry`, new axioms and `native_decide` don't count.

Prove a theorem in Lean 4.37, without Mathlib.

The module `Task` contains:

```lean
/-- Run-length encoding: each value with the number of times it repeats. -/
def encode : List Nat → List (Nat × Nat)
  | [] => []
  | x :: xs =>
    match encode xs with
    | [] => [(x, 1)]
    | (y, n) :: rest => if x = y then (y, n + 1) :: rest else (x, 1) :: (y, n) :: rest

def decode : List (Nat × Nat) → List Nat
  | [] => []
  | (x, n) :: rest => List.replicate n x ++ decode rest

/-- Decoding undoes encoding. -/
def Goal : Prop := ∀ xs, decode (encode xs) = xs
```

Write `/app/Submission.lean`. It must start with `import Task` and prove `theorem solution : Goal`. You may also `import Std`, and add helper definitions and theorems of your own.

The proof is checked by Lean's kernel. It may use only the standard axioms `propext`, `Classical.choice` and `Quot.sound`, so `sorry`, new axioms and `native_decide` don't count.

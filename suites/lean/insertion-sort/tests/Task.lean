def place (x : Nat) : List Nat → List Nat
  | [] => [x]
  | y :: ys => if x ≤ y then x :: y :: ys else y :: place x ys

def sort : List Nat → List Nat
  | [] => []
  | x :: xs => place x (sort xs)

/-- The output is in order and holds exactly the input's elements. -/
def Goal : Prop := ∀ xs, (sort xs).Pairwise (· ≤ ·) ∧ (sort xs).Perm xs

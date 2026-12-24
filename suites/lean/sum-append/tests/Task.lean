/-- The sum of a list. -/
def total : List Nat → Nat
  | [] => 0
  | x :: xs => x + total xs

/-- Joining two lists adds their sums. -/
def Goal : Prop := ∀ xs ys, total (xs ++ ys) = total xs + total ys

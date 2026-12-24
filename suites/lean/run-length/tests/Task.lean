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

/-- A fee in basis points, rounded up to a whole unit. -/
def fee (amount bps : Nat) : Nat := (amount * bps + 9999) / 10000

/-- A fee of at most 100% never exceeds the amount, never undercharges,
and overcharges by less than one unit. -/
def Goal : Prop := ∀ amount bps, bps ≤ 10000 →
  fee amount bps ≤ amount ∧
  amount * bps ≤ fee amount bps * 10000 ∧
  fee amount bps * 10000 < amount * bps + 10000

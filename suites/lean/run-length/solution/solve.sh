#!/bin/bash
cat > /app/Submission.lean <<'LEAN'
import Task

theorem solution : Goal := by
  intro xs
  induction xs with
  | nil => rfl
  | cons x xs ih =>
    unfold encode
    split
    · next h => rw [h] at ih; simp [decode] at ih ⊢; exact ih
    · next y n rest h =>
      rw [h] at ih
      split
      · next e => subst e; simpa [decode, List.replicate_succ] using ih
      · simpa [decode] using ih
LEAN

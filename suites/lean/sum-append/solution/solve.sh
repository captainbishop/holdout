#!/bin/bash
cat > /app/Submission.lean <<'LEAN'
import Task

theorem solution : Goal := by
  intro xs ys
  induction xs with
  | nil => simp [total]
  | cons x xs ih => simp [total, ih, Nat.add_assoc]
LEAN

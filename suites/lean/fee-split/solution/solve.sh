#!/bin/bash
cat > /app/Submission.lean <<'LEAN'
import Task

theorem solution : Goal := by
  intro amount bps h
  have := Nat.mul_le_mul_left amount h
  unfold fee
  omega
LEAN

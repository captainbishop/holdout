#!/bin/bash
cat > /app/Submission.lean <<'LEAN'
import Task

theorem place_perm (x : Nat) (xs : List Nat) : (place x xs).Perm (x :: xs) := by
  induction xs with
  | nil => exact .refl _
  | cons y ys ih =>
    unfold place
    split
    · exact .refl _
    · exact (ih.cons y).trans (.swap x y ys)

theorem place_sorted (x : Nat) (xs : List Nat) (h : xs.Pairwise (· ≤ ·)) : (place x xs).Pairwise (· ≤ ·) := by
  induction xs with
  | nil => simp [place]
  | cons y ys ih =>
    have ⟨hy, hys⟩ := List.pairwise_cons.mp h
    unfold place
    split
    · next hxy =>
      refine List.pairwise_cons.mpr ⟨fun z hz => ?_, h⟩
      rcases List.mem_cons.mp hz with rfl | hz
      · exact hxy
      · exact Nat.le_trans hxy (hy z hz)
    · next hxy =>
      refine List.pairwise_cons.mpr ⟨fun z hz => ?_, ih hys⟩
      rcases List.mem_cons.mp ((place_perm x ys).mem_iff.mp hz) with rfl | hz
      · omega
      · exact hy z hz

theorem solution : Goal := by
  intro xs
  induction xs with
  | nil => simp [sort]
  | cons x xs ih => exact ⟨place_sorted x _ ih.1, (place_perm x _).trans (ih.2.cons x)⟩
LEAN

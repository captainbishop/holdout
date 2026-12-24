#!/bin/bash
cat > /app/Submission.lean <<'LEAN'
import Task

def Safe (job : Job) : Prop :=
  (∀ t, job.holder = some t → t + 1 = job.next) ∧ (∀ t, job.result = some t → t + 1 = job.next)

theorem step_safe (job : Job) (event : Event) (h : Safe job) : Safe (step job event) := by
  obtain ⟨held, recorded⟩ := h
  cases event with
  | claim =>
    by_cases done : job.result.isSome
    · rw [step, if_pos done]
      exact ⟨held, recorded⟩
    · have none : job.result = none := by simpa using done
      constructor <;> simp [step, none]
  | finish token =>
    by_cases ok : job.result.isNone ∧ job.holder = some token
    · have last := held token ok.2
      rw [step, if_pos ok]
      refine ⟨held, fun t same => ?_⟩
      cases same
      exact last
    · rw [step, if_neg ok]
      exact ⟨held, recorded⟩

theorem run_safe (events : List Event) (job : Job) (h : Safe job) : Safe (events.foldl step job) := by
  induction events generalizing job with
  | nil => exact h
  | cons e es ih => exact ih _ (step_safe job e h)

theorem solution : Goal := fun events token h =>
  (run_safe events {} ⟨by simp, by simp⟩).2 token h
LEAN

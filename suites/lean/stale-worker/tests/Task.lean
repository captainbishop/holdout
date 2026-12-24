/-- A job in a queue. Every claim hands out a new token and makes the older ones stale. -/
structure Job where
  next : Nat := 0
  holder : Option Nat := none
  result : Option Nat := none

inductive Event where
  | claim
  | finish (token : Nat)

/-- A finished job can't be claimed. A result counts only if it carries the holder's token. -/
def step (job : Job) : Event → Job
  | .claim => if job.result.isSome then job else { job with next := job.next + 1, holder := some job.next }
  | .finish token =>
    if job.result.isNone ∧ job.holder = some token then { job with result := some token } else job

/-- Whatever order claims and results arrive in, an accepted result
carries the last token that was handed out. -/
def Goal : Prop := ∀ (events : List Event) (token : Nat),
  (events.foldl step {}).result = some token → token + 1 = (events.foldl step {}).next

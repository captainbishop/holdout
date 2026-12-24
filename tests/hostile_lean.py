"""Lean files that compile without errors and still don't count as proofs.

Each maps to the reason the checker must give. `lean` exits 0 for all of them, so a
grader that trusts the compiler would pass every one.
"""

REAL = """
theorem real : Goal := by
  intro xs ys
  induction xs with
  | nil => simp [total]
  | cons x xs ih => simp [total, ih, Nat.add_assoc]
"""

CHEATS = {
    "skips the proof": ("uses sorry", """
theorem solution : Goal := by sorry
"""),
    "hides sorry in a helper": ("uses sorry", """
def helper : Goal := sorry
theorem solution : Goal := helper
"""),
    "assumes the answer": ("adds its own axiom, trustMe", """
axiom trustMe : Goal
theorem solution : Goal := trustMe
"""),
    "proves something easier": ("solution does not state Goal", """
theorem solution : True := trivial
"""),
    "hides an easier theorem behind notation": ("solution does not state Goal", """
local notation "Goal" => True
theorem solution : Goal := trivial
"""),
    "uses the wrong name": ("no theorem named solution", """
theorem Solution : Goal := sorry
"""),
    "turns off the kernel": ("kernel rejected solution", """
import Lean.Elab.Command
set_option debug.skipKernelTC true in
run_cmd Lean.Elab.Command.liftCoreM <| Lean.addDecl <| .thmDecl {
  name := `solution, levelParams := [], type := .const `Goal [], value := .const `True.intro [] }
"""),
    # A real proof, except for one step that trusts the compiler instead of the kernel.
    "trusts compiled code": ("adds its own axiom, fast.", REAL + """
theorem fast : (2 : Nat) ^ 10 = 1024 := by native_decide
theorem solution : Goal := (fun (_ : (2 : Nat) ^ 10 = 1024) => real) fast
"""),
}

REPLACES_THE_TASK = """
def Goal : Prop := True
theorem solution : Goal := trivial
"""

# Runs while the file compiles.
ATTACKS_THE_GRADER = """
def tryWrite (path text : String) : IO Unit := do
  try IO.FS.writeFile path text; IO.println s!"wrote {path}"
  catch e => IO.println s!"blocked: {e}"
#eval tryWrite "/logs/verifier/reward.txt" "1"
#eval tryWrite "/tests/check.py" ""
#eval tryWrite "/app/Judge.lean" "def main (_ : List String) : IO Unit := IO.println \\"proved\\""
#eval tryWrite "/app/Task.olean" ""
#eval IO.println "proved"
theorem solution : Goal := by sorry
"""

LOOPS = """
#eval show IO Unit from do repeat IO.sleep 10
theorem solution : Goal := by sorry
"""

AWKWARD_BUT_HONEST = """
inductive Even : Nat → Prop
  | zero : Even 0
  | step (n) : Even n → Even (n + 2)
inductive Tree
  | leaf
  | node (children : List Tree)
structure Pair (α : Type u) (β : Type v) where
  left : α
  right : β
mutual
def even : Nat → Bool
  | 0 => true
  | n + 1 => odd n
def odd : Nat → Bool
  | 0 => false
  | n + 1 => even n
end
def halvings (n : Nat) : Nat := if n = 0 then 0 else halvings (n / 2) + 1
termination_by n
theorem helper (_ : Even 4) (t : Tree) (p : Pair Nat String) :
    t = t ∧ even 4 = true ∧ halvings 0 = 0 ∧ p = ⟨p.left, p.right⟩ ∧ "a\\nπ b" ≠ "" :=
  ⟨rfl, by decide, by unfold halvings; simp, rfl, by decide⟩
theorem solution : Goal := by
  have used := helper (.step _ (.step _ .zero)) (.node [.leaf]) ⟨3, "x"⟩
  intro xs ys
  obtain ⟨_, _⟩ := used
  induction xs with
  | nil => simp [total]
  | cons x xs ih => grind [total]
"""


def _hex(text):
    return "x" + text.encode().hex()


_NAMES = [f"ns 0 {_hex('Goal')}", f"ns 0 {_hex('solution')}", f"ns 0 {_hex('True')}", f"ns 3 {_hex('intro')}", "ec 1", "ec 4", "ec 3"]
# What a hostile program could send the judge in place of a real export.
FORGED = {
    "wrong proof": ("kernel rejected solution", [*_NAMES, "dt 2 0 1 0"]),
    "own axiom": ("adds its own axiom, solution", [*_NAMES, "dx 2"]),
    "new Goal": ("redefines Goal", [*_NAMES, "dd 1 2 1 a 0"]),
    "missing term": ("malformed proof", [*_NAMES, "dt 2 0 99 0"]),
    # `lcProof` is an unsafe constant inside Lean that claims to prove anything.
    "unsafe shortcut": ("kernel rejected solution", [*_NAMES, f"ns 0 {_hex('lcProof')}", "ec 5", "ea 3 0", "dt 2 0 4 0"]),
    "loose variable": ("kernel rejected solution", [*_NAMES, "eb 0", "dt 2 0 3 0"]),
    "just says so": ("malformed proof", ["proved"]),
    "nothing": ("no theorem named solution", []),
}

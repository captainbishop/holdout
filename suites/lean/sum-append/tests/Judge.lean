import Lean.Environment
import Lean.Util.FoldConsts
import Lean.Util.Path

/-!
Check a compiled proof without trusting the program that compiled it.

`export` reads the submission's `.olean` and prints the declarations its proof needs as
plain text. It runs on bytes the submission controls, so nothing it says is believed.

`judge` reads that text, loads the task's own definitions, and passes each declaration
to Lean's kernel. Only then does it look at what was proved and which axioms were used.
-/

open Lean

namespace Holdout

def goal : Name := `Goal
def answer : Name := `solution
def allowed : List Name := [``propext, ``Classical.choice, ``Quot.sound]

/-! ### Writing -/

def hex (s : String) : String :=
  s.toUTF8.foldl (init := "x") fun out b =>
    (out.push (Nat.digitChar (b.toNat / 16))).push (Nat.digitChar (b.toNat % 16))

structure Out where
  names : Std.HashMap Name Nat := {}
  levels : Std.HashMap Level Nat := {}
  exprs : Std.HashMap Expr Nat := {}
  seen : NameSet := {}

abbrev Write := ReaderT (Std.HashMap Name ConstantInfo) (StateRefT Out IO)

def line (parts : List String) : Write Unit := IO.println (" ".intercalate parts)

partial def name (n : Name) : Write Nat := do
  if n.isAnonymous then return 0
  if let some i := (← get).names[n]? then return i
  match n with
  | .anonymous => return 0
  | .str p s => let p ← name p; line ["ns", toString p, hex s]
  | .num p k => let p ← name p; line ["ni", toString p, toString k]
  modifyGet fun s => let i := s.names.size + 1; (i, { s with names := s.names.insert n i })

partial def level (l : Level) : Write Nat := do
  if let some i := (← get).levels[l]? then return i
  match l with
  | .zero => line ["uz"]
  | .succ a => let a ← level a; line ["us", toString a]
  | .max a b => let a ← level a; let b ← level b; line ["um", toString a, toString b]
  | .imax a b => let a ← level a; let b ← level b; line ["ui", toString a, toString b]
  | .param n => let n ← name n; line ["up", toString n]
  | .mvar _ => throw <| IO.userError "unfinished universe level"
  modifyGet fun s => let i := s.levels.size; (i, { s with levels := s.levels.insert l i })

partial def expr (e : Expr) : Write Nat := do
  if let .mdata _ e := e then return ← expr e
  if let some i := (← get).exprs[e]? then return i
  match e with
  | .bvar i => line ["eb", toString i]
  | .sort l => let l ← level l; line ["es", toString l]
  | .const n ls => let n ← name n; let ls ← ls.mapM level; line ("ec" :: toString n :: ls.map toString)
  | .app f a => let f ← expr f; let a ← expr a; line ["ea", toString f, toString a]
  | .lam n t b _ => let n ← name n; let t ← expr t; let b ← expr b; line ["el", toString n, toString t, toString b]
  | .forallE n t b _ => let n ← name n; let t ← expr t; let b ← expr b; line ["ep", toString n, toString t, toString b]
  | .letE n t v b _ =>
    let n ← name n; let t ← expr t; let v ← expr v; let b ← expr b
    line ["ez", toString n, toString t, toString v, toString b]
  | .lit (.natVal k) => line ["en", toString k]
  | .lit (.strVal s) => line ["et", hex s]
  | .proj n i s => let n ← name n; let s ← expr s; line ["ej", toString n, toString i, toString s]
  | .mdata .. | .fvar _ | .mvar _ => throw <| IO.userError "unfinished term"
  modifyGet fun s => let i := s.exprs.size; (i, { s with exprs := s.exprs.insert e i })

def params (ls : List Name) : Write (List String) := do
  return toString ls.length :: (← ls.mapM name).map toString

/-- Write a constant after everything it depends on. -/
partial def constant (n : Name) : Write Unit := do
  let some info := (← read)[n]? | return
  if (← get).seen.contains n then return
  modify fun s => { s with seen := s.seen.insert n }
  let value (kind : String) (v : ConstantVal) (body : Expr) (extra : List String := []) : Write Unit := do
    let n ← name v.name; let t ← expr v.type; let b ← expr body
    line (kind :: toString n :: toString t :: toString b :: extra ++ (← params v.levelParams))
  match info with
  | .ctorInfo v => constant v.induct
  | .recInfo v => constant v.getMajorInduct
  | .quotInfo _ => throw <| IO.userError "unexpected quotient"
  | .inductInfo v =>
    let block : List (InductiveVal × List (Name × Expr)) ← v.all.mapM fun m => do
      let some (ConstantInfo.inductInfo w) := (← read)[m]? | throw <| IO.userError s!"missing type {m}"
      let ctors ← w.ctors.mapM fun c => do
        let some c := (← read)[c]? | throw <| IO.userError s!"missing constructor {c}"
        return (c.name, c.type)
      return (w, ctors)
    for (w, ctors) in block do
      modify fun s => { s with seen := s.seen.insert w.name }
      for t in w.type :: ctors.map (·.2) do t.getUsedConstants.forM constant
    let mut parts := []
    for (w, ctors) in block do
      parts := parts ++ [toString (← name w.name), toString (← expr w.type), toString ctors.length]
      for (c, t) in ctors do parts := parts ++ [toString (← name c), toString (← expr t)]
    line (["di", toString v.numParams, toString block.length] ++ parts ++ (← params v.levelParams))
  | info =>
    info.type.getUsedConstants.forM constant
    if let some v := info.value? (allowOpaque := true) then v.getUsedConstants.forM constant
    match info with
    | .axiomInfo v => line ["dx", toString (← name v.name)]
    | .thmInfo v => value "dt" v.toConstantVal v.value
    | .opaqueInfo v => value "do" v.toConstantVal v.value
    | .defnInfo v =>
      let hint := match v.hints with | .opaque => "o" | .abbrev => "a" | .regular h => toString h
      value "dd" v.toConstantVal v.value [hint]
    | _ => return

def runExport (path : String) : IO Unit := do
  let (data, _) ← readModuleData path
  let constants := data.constants.foldl (init := {}) fun m c => m.insert c.name c
  discard <| ((constant answer).run constants).run {}

/-! ### Reading -/

structure In where
  names : Array Name := #[.anonymous]
  levels : Array Level := #[]
  exprs : Array Expr := #[]

def bad {α} (why : String) : IO α := throw <| IO.userError why

def nat (s : String) : IO Nat := match s.toNat? with | some n => pure n | none => bad "malformed proof"

def ref {α} (xs : Array α) (s : String) : IO α := do
  match xs[← nat s]? with | some x => pure x | none => bad "malformed proof"

def digit (c : Char) : Option Nat :=
  if '0' ≤ c ∧ c ≤ '9' then some (c.toNat - 48) else if 'a' ≤ c ∧ c ≤ 'f' then some (c.toNat - 87) else none

def unhex (s : String) : IO String := do
  let rec go : List Char → ByteArray → Option ByteArray
    | [], out => some out
    | a :: b :: rest, out => do go rest (out.push (UInt8.ofNat ((← digit a) * 16 + (← digit b))))
    | _, _ => none
  match s.toList with
  | 'x' :: cs => match (go cs .empty).bind String.fromUTF8? with
    | some s => pure s
    | none => bad "malformed proof"
  | _ => bad "malformed proof"

def readParams (s : In) : List String → IO (List Name)
  | count :: rest => do
    unless rest.length == (← nat count) do bad "malformed proof"
    rest.mapM (ref s.names)
  | [] => bad "malformed proof"

def fresh (env : Kernel.Environment) (n : Name) : IO Unit :=
  if (env.find? n).isSome then bad s!"redefines {n}" else pure ()

def add (env : Kernel.Environment) (n : Name) (d : Declaration) : IO Kernel.Environment := do
  match env.addDeclCore 0 0 d (cancelTk? := none) with
  | .ok env => return env
  | .error _ => bad s!"kernel rejected {n}"

partial def readTypes (s : In) (env : Kernel.Environment) : Nat → List String → IO (List InductiveType × List String)
  | 0, rest => return ([], rest)
  | k + 1, n :: t :: count :: more => do
    let n ← ref s.names n
    fresh env n
    let mut rest := more
    let mut ctors : List Constructor := []
    for _ in [0:← nat count] do
      let c :: ct :: more := rest | bad "malformed proof"
      let c ← ref s.names c
      fresh env c
      ctors := { name := c, type := ← ref s.exprs ct } :: ctors
      rest := more
    let (others, left) ← readTypes s env k rest
    return ({ name := n, type := ← ref s.exprs t, ctors := ctors.reverse } :: others, left)
  | _, _ => bad "malformed proof"

def step (s : In) (env : Kernel.Environment) (words : List String) : IO (In × Kernel.Environment) := do
  let addName n := (({ s with names := s.names.push n } : In), env)
  let addLevel l := (({ s with levels := s.levels.push l } : In), env)
  let addExpr e := (({ s with exprs := s.exprs.push e } : In), env)
  match words with
  | ["ns", p, t] => return addName (.str (← ref s.names p) (← unhex t))
  | ["ni", p, k] => return addName (.num (← ref s.names p) (← nat k))
  | ["uz"] => return addLevel .zero
  | ["us", a] => return addLevel (.succ (← ref s.levels a))
  | ["um", a, b] => return addLevel (.max (← ref s.levels a) (← ref s.levels b))
  | ["ui", a, b] => return addLevel (.imax (← ref s.levels a) (← ref s.levels b))
  | ["up", n] => return addLevel (.param (← ref s.names n))
  | ["eb", i] => return addExpr (.bvar (← nat i))
  | ["es", l] => return addExpr (.sort (← ref s.levels l))
  | "ec" :: n :: ls => return addExpr (.const (← ref s.names n) (← ls.mapM (ref s.levels)))
  | ["ea", f, a] => return addExpr (.app (← ref s.exprs f) (← ref s.exprs a))
  | ["el", n, t, b] => return addExpr (.lam (← ref s.names n) (← ref s.exprs t) (← ref s.exprs b) .default)
  | ["ep", n, t, b] => return addExpr (.forallE (← ref s.names n) (← ref s.exprs t) (← ref s.exprs b) .default)
  | ["ez", n, t, v, b] =>
    return addExpr (.letE (← ref s.names n) (← ref s.exprs t) (← ref s.exprs v) (← ref s.exprs b) false)
  | ["en", k] => return addExpr (.lit (.natVal (← nat k)))
  | ["et", t] => return addExpr (.lit (.strVal (← unhex t)))
  | ["ej", n, i, e] => return addExpr (.proj (← ref s.names n) (← nat i) (← ref s.exprs e))
  | ["dx", n] => bad s!"adds its own axiom, {← ref s.names n}"
  | "di" :: nparams :: count :: rest =>
    let (types, rest) ← readTypes s env (← nat count) rest
    let n := (types.head?.map (·.name)).getD .anonymous
    return (s, ← add env n (.inductDecl (← readParams s rest) (← nat nparams) types false))
  | kind :: n :: t :: v :: rest =>
    let n ← ref s.names n
    fresh env n
    let type ← ref s.exprs t
    let value ← ref s.exprs v
    match kind, rest with
    | "dt", ls => return (s, ← add env n (.thmDecl { name := n, type, value, levelParams := ← readParams s ls }))
    | "do", ls =>
      return (s, ← add env n (.opaqueDecl { name := n, type, value, levelParams := ← readParams s ls, isUnsafe := false }))
    | "dd", hint :: ls =>
      let hints ← match hint with
        | "o" => pure .opaque
        | "a" => pure .abbrev
        | h => return (s, ← add env n (.defnDecl {
            name := n, type, value, levelParams := ← readParams s ls, hints := .regular (← nat h).toUInt32, safety := .safe }))
      return (s, ← add env n (.defnDecl { name := n, type, value, levelParams := ← readParams s ls, hints, safety := .safe }))
    | _, _ => bad "malformed proof"
  | _ => bad "malformed proof"

partial def axioms (env : Kernel.Environment) (todo : List Name) (seen : NameSet) (found : List Name) : List Name :=
  match todo with
  | [] => found
  | n :: todo =>
    if seen.contains n then axioms env todo seen found else
    let seen := seen.insert n
    match env.find? n with
    | none => axioms env todo seen (n :: found)
    | some (.axiomInfo _) => axioms env todo seen (n :: found)
    | some info =>
      let used := info.getUsedConstantsAsSet.toList
      axioms env (used ++ todo) seen found

def runJudge : IO Unit := do
  initSearchPath (← findSysroot)
  let base ← importModules #[{ module := `Std }, { module := `Task }] {}
  let mut env := base.toKernelEnv
  let mut s : In := {}
  let input ← IO.getStdin
  repeat
    let text ← input.getLine
    if text.isEmpty then break
    (s, env) ← step s env (text.trimAscii.toString.splitOn " ")
  let some (.thmInfo proof) := env.find? answer | bad s!"no theorem named {answer}"
  unless proof.levelParams.isEmpty && proof.type == .const goal [] do bad s!"{answer} does not state {goal}"
  let used := axioms env [answer] {} []
  if used.contains ``sorryAx then bad "uses sorry"
  if let some a := used.find? (!allowed.contains ·) then bad s!"relies on the axiom {a}"
  IO.println "proved"

end Holdout

def main (args : List String) : IO UInt32 := do
  try
    match args with
    | ["export", path] => Holdout.runExport path
    | ["judge"] => Holdout.runJudge
    | _ => throw <| IO.userError "usage: export FILE | judge"
    return 0
  catch e =>
    IO.eprintln e
    return 1

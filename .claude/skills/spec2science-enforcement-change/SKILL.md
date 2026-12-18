---
name: spec2science-enforcement-change
description: Use when changing this repository's enforcement machinery — a gate, validator, build-runtime or launch-record refusal, the workshop leaf's sandbox, seeds, wrapper operations or call cap, `check_ir`'s scratch IR directory, a READING leaf (judging substep, `escalate` diagnostician, seeds-only reseed), the DEV hook layer (`tools/hooks/`), the gates in `validate_pipeline_semantics.py`, `orchestration_runtime.py` or `workflow_conductor.py` — and when fixing a fail-open or audit finding, adding to an allowlist or denylist, deleting or moving a check, or writing a refusal message or its remedy. Required before classifying a finding as 「残余」「到達不能」「対象外」 (residual / unreachable / out of scope) or judging its severity, and when triaging subagent or Codex findings, even with no code touched. Holds the judgment rules (attack before calling it unreachable, evidence before deleting a defense, out of scope only by naming the leaf's gain), input surfaces, failure attribution, remedy wording, and the traps of enforcement pins.
---

# Changing Spec2Science's enforcement machinery

This skill holds the **traps specific to the enforcement domain**: the judgment rules, the input
surfaces, dual-read pairs, failure attribution and what a test of a gate must pin. **How to run a
review** is `spec2science-review-loop`; **how to measure a change** (mutation check, suite,
whole-tree diffs, prose sweep, recording a number) is `spec2science-verification`.

A fix to enforcement machinery here usually introduces the next defect (PR #51: 17 review
rounds and 3 Codex passes found 15 defects the fixes had introduced). The rules themselves live
in `docs/BUILD_RUNTIME.md`, `docs/HOOKS.md`, `docs/AGENT_SKILLS.md` and `docs/ORCHESTRATION.md`
§workshop leaf; this file does not copy them.

**This file carries the rules; `references/` carries the episode each rule came from.** When a
rule does not obviously apply to your case, read its episode rather than guess.

- `references/judgment-episodes.md` — what each judgment rule, and §2 and §4, cost
- `references/input-surfaces.md` — surfaces 5–13 (with 9-b and 9-c), version tables, recipes
- `references/source-text-surface.md` — the spelling variation a source-text-reading gate must survive
- `references/dual-read-pairs.md` — the facts two or more layers read
- `references/failure-routing.md` — attribution criteria, the known branches, remedy wording
- `references/deterministic-substep-wiring.md` — wiring a conductor in-process substep

## Judgment rules you never drop

They hold everywhere in the procedure; read them before any reference file. Episodes:
`references/judgment-episodes.md`, under the rule's number.

**1. Before classifying anything as residual or unreachable, run the attack.** Nothing goes into
the residual bucket without a record of an attempt that failed. **Decide by what you ran, not by
who said it** (PR #51's only P1 sat five rounds in the residual bucket on an unverified premise).

**1-b. Deleting a defense is also a classification** — its reason is always "this shape cannot
occur" (PR #53 shipped a fail-open on one compiler probe).

- Do not conclude impossibility from one counterexample: try at least one more **different
  spelling or association path** for the same construct.
- **"The mutation survives" is not grounds for deletion.** "There is no test" and "the code is
  unnecessary" are different claims; keep it and write in the docstring that it is not pinned.
- How it settles against "delete dead defenses": delete only on **an execution record of an
  attempt to reach it that failed**. "No caller exists" counts; "the language spec makes it
  impossible" does not.
- **Before claiming "no record has reached it", name what ONE RUN of the mechanism leaves
  behind** (the `self.emit("<literal>")` event, the file created, the field set), read on
  `origin/main`. If the answer is "nothing", claim only "no in-tree caller". A pure reader leaves
  nothing, and so does a write inside `if changed:`. "Unreachable" and "ineffective" are different
  claims (issue #176; procedure: `spec2science-verification` §"Gate and refactor diffs").
- **If you write "the language spec makes this impossible", execute one case from that spec.**
  The special forms break these claims (PEP 420 namespace packages, use association, implicit
  association).
- **Before deleting a test class, classify each row by what its assertions OBSERVE** (the names
  its body calls, read by `ast`, not its docstring or class name) and keep the rows, or their
  first halves, whose subject survives (issue #170).
- **Before moving a fact between structures, list the readers of the OLD structure and say what
  each sees now.** The tell: a diff that adds a key and removes nothing (issue #175).
- **Before moving text to a new file, list the checks that read the source file by path**, and
  derive their file set from a directory, with a coverage row for the derivation (issue #316 PR-2).
  The tell for this and the next bullet: every check stays green, and only running the defect at
  both revisions shows it.
- **When a digest that has shipped (it is on `origin/main`) is re-pinned in place, keep the shipped
  one as a `<version>@<main sha>` entry**, as `pure-50@3c117410` does; overwriting it deletes the
  revert check (issue #316 PR-2).
- **Before turning a function-level import into a module-level one, list the entry points that
  import the importer at startup** and run `python3 -c "import <entry>, sys; print('<module>' in
  sys.modules)"` at both revisions (issue #444).
- **After renaming X to Y and giving the name X to something new, list the rows that enumerate the
  family**, say for each whether the new member has the property, and add it where it does; prefer
  deriving the list from the code's own tuple (issue #816 W-1).
- **Do not delete a step as redundant "because every caller already did it"**: keep it guarded by
  the state it relies on (`if ended_by is None: end it`), so a caller added later cannot miss the
  premise (issue #534 PR-J3-b).

**1-c. Severity is a classification too; do not decide it from one reproduction.** Enumerate every
place that reads the fact, then open each layer (PR #55).

- Do not use a layer you have not executed in the verdict; say that you have not executed it.
- Counterparts: `references/dual-read-pairs.md`. When the fact is not in that table, write the
  enumeration out.
- Once every reader is open, list what the other layers already cover before writing the severity;
  the reader count alone does not justify high, and the correction runs both ways (PR #57).
- **Never turn "another layer catches it" into a reason not to fix.** The enumeration makes the
  severity accurate; it does not decide whether to fix.

**1-d. The premises of a fix you have not written yet are also a classification.** If one is
false, the plan, implementation, tests and prose are wasted at once (issue #75). Observation costs
two orders of magnitude less than implementation.

- **When the plan says "today this shape is handled like so", execute that sentence before
  implementing.** Docs, old logs and issue bodies are not sources for a premise.
- "It was not refused" cannot be shown from refusal logs; where refusals leave no event, count the
  traces on the success side.
- **Before diagnosing a defect in enforcement machinery, run the suite FILE that covers it on
  `origin/main`** and read what fails; the whole-suite verdict hides it behind known failures
  (`spec2science-verification` §"The suite and the CI-shape run").
- **A premise about a value names two layers, the one that accepts it and the one that produces
  it; run both** before writing a remedy or contract sentence (issue #235).
- **A premise about what a driver does "for every node" is about its skip branch: name the member
  the driver skips and run the driver on it** (issue #238).
- **Name who authors each input a catch depends on** (fixture, sentinel, self-test value); if it is
  the leaf being caught, put the expectation where that leaf cannot write (the IR, host-rendered
  code, the host), and run each target's type system separately (issue #437).
- **Run anything host-rendered code relies on across a call or a language rule (a reset, an
  aliasing assumption, an evaluation order) under every flag set the host builds with** (issue #589
  PR-1b; the source-text twin is in `references/source-text-surface.md`).
- **When a change makes text LIVE in a view that used to hide it, drive each reader of that view
  that collects NAMES** (identifier regexes, walks, `declared_names`) with the new text and a
  procedure or variable named after what it spells (issue #501).
- **For each property a certification claims, name the configuration on which a defective
  implementation answers differently, and make the certified run take it**; the default
  configuration is often the degenerate member (issue #512).
- **When a change adds a new use of an old contract clause that says "at every X", run it on every
  target and widen the self-test to each X**; a passing fixture shows what one author read (issue
  #589 PR-3).
- **For each sentence of a layout or contract a leaf writes to, name the reader that refuses a file
  breaking it**; where there is none, add the refusal or delete the sentence (issue #644 P5b).
- **When a change governs how a node is DRIVEN (parallel model, residency, capture convention),
  state how a CONSUMER calls it and hold both certifications to that**: a gate on the producing
  side, and a closing run over a consumer before calling it done (issue #512).
- **A premise about an external provider's wire contract is executed against its CURRENT
  documentation in the implementing session**, quoted in the commit; a loopback stand-in implements
  the premise you gave it (issue #534 PR-J3-b).
- When a premise collapses, keep the measurements.

**1-e. "Out of scope because the leaf gains nothing" is a classification rule 1 does not govern.**
Rule 1's execution record is right for **unreachable** (a claim about the mechanism) and wrong for
**out of scope** (a claim about the premises of `AGENTS.md` §Development premises). Drop an
out-of-scope finding by **naming what the leaf would gain and showing it is nothing**, with no
attack run.

- Confusing the two fails both ways: "unreachable" without an attack brings PR #51's P1 back, and an
  attack on a gains-nothing finding buys evidence the classification never reads. **Decide which
  claim you are making before deciding what evidence it needs.**
- The test: write "a leaf that takes this is closer to ___". If the blank fills with reporting a
  `substep` done (a check passed, a gate cleared, a verdict green), rule 1 applies; if it cannot be
  filled, it is out of scope.
- Intent is not a defense: "no leaf would phrase it that way" carries no weight on a finding that
  reaches done.
- This deletes no existing defense (that is rule 1-b's question); it decides whether you ADD one and
  whether a finding against one is worth a round.

**2. Do not close an environment-dependent finding with a mock on the test side.** When told "this
test fails on a machine without the compiler", first ask what production does on that machine
(PR #51: mocking `which` hid a rule that was inert without a compiler).

**3. Changing a rule is not done until you have swept the prose that cites it as grounds**
(procedure: `spec2science-verification` §"Prose and documents").

- **Right after you write a sentence, execute it.** Numbers, rule ids, compiler diagnostics and "X
  catches this" are executable claims; write a range when the number varies.
- **A contaminated probe is not an execution**: a compiler reads back artifacts a previous probe
  left (issue #153, a stale `.smod`), and a suite running concurrently can swap the file the probe
  reads (issue #180). Run the verification set with nothing else in flight and say so beside the
  number (`spec2science-verification` §"Recording a measurement").
- Prose you newly write in the same commit is unverified until you run it (L128).
- **Do not write someone else's measurement as your own**: cite it or re-measure. Arithmetic on an
  inherited count ("all three" → "both") is the same substitution (issue #178). It fires hardest on
  a CORRECTION, whose evidence arrives with the finding: **re-measure at the commit you are about to
  name, not at HEAD** (issue #153; `spec2science-review-loop`, the "fix was to a RECORD" sign).
- Keep a list of every place you wrote a number and re-measure them together at the end; a commit
  message cannot be fixed later, so mark the number as measured at a point or rewrite it last.
- **A new EXCEPTION to a prohibition changes the rule, and must reach every statement of the
  prohibition**, not only the gate: an absolute prohibition beside a text that requires the excepted
  act makes declining the task a leaf's cheapest resolution (issue #316 PR-4).

**3-a. When the sweep keeps losing on text a LEAF reads, COUPLE that text to the code with a check.**
The trigger is the count: **three or more statement sites** is when discipline has already lost
(issue #71). Couple only a CODE VALUE (an enumeration, a constant, a grammar) to the leaf-read text
that states it: that catches "the code moved, the leaf's text did not", which the prompt-contract
and derivation drift pins cannot. A document only a maintainer or operator reads is not coupled by
a test, and wording is never pinned (`docs/DEVELOPMENT.md` §Test suite budget; stage 3 of the
test-suite trim deleted the README, CLI-reference, RUNBOOK and other operator-document couplings):
fix those by the sweep, or delete the restatement and cite the canonical one.

Copy the nearest live pattern as a starting point:
`test_compile_severity_rubric_states_every_verdict_severity_at_its_own_bullet` in
`tools/tests/test_leaf_wiring.py`, with its twin in `tools/tests/test_leaf_verify.py` (each element
of an enumeration at its own bullet). The traps, numbered so they can be cited; append new ones,
never renumber:

1. **Anchor on text that PRECEDES the rule and is byte-identical in the wording you refuse.**
   Witness it by restoring the old wording: the failure must name what is missing, not the anchor.
2. **Bound the reader and self-test the bound.**
3. **Decide what "names the rule" means for this rule**: by MEMBERS only when the prose names them
   in full, otherwise by POINTER or by NUMBER. The rule is defined once, in the code, and the
   documents are checked against it: never the reverse, never both spelled out independently.
4. **Pin the members, not the source line**: extracting a named constant must not turn a true
   statement red; resolve the constant and make the failure name the repair.
5. **Couple an ENUMERATION element by element at its statement position, and derive the count from
   the code** (PR #116: token presence coupled nothing).
6. **Count the STATEMENTS per site, not the sites.** A rule stated twice in one cell (an alternation
   and a prose qualifier) needs each form coupled to the code that answers it, with the derivation
   self-tested (issue #180).
7. **An EXEMPTION is a rule too**: decide it by an explicit allowlist of the exempt lines compared
   as a set, never by pattern; each entry keyed by a digest of the WHOLE line, and the surfaces
   derived from the code that decides them with coverage asserted (issue #143).
8. **Read the STATEMENT, not the line**: span a bounded window of continuation lines (not across a
   bullet, heading or fence), report the innermost match, witness both directions (issue #175).
9. **Key the allowlist by surface and content**, so a verbatim copy into another document is not
   free (issue #175).
10. **Give the set comparison's DISAPPEARANCE half its own witness** (an entry that matches nothing).
11. **A derivation must not swallow a miss**: a surface the code names and the tree lacks fails its
    own row; no `.is_file()` guard over a derived path (issue #175).

Witness each check by PLANTING the defect it refuses, not only by mutating the check.

**Before adding a check, ask whether the sites should exist.** One canonical statement that
everyone cites (`AGENTS.md` §Dedicated rule documents) cannot rot; couple only sites that must
repeat the rule (a self-contained leaf-read contract, a refusal message). This is not surface 5:
surface 5 changes the channel a decision travels on; 3-a keeps many statements of one rule honest.

**Sites a test cannot reach** (a commit message; a runtime-assembled prompt nothing renders under
test): remove the statement or derive it, and say in the commit which sites you could not couple.
Check before assuming a site is out of reach: an issue or PR body can be edited, `docs/examples/*.yaml`
is coupled by `tools/tests/test_llm_config.py`, and a runtime prompt is reachable once rendered
through the production entry point with a fixed payload (issue #149: drive every `(step, substep)`
through `build_launch_request` → `prepare_launch_request_payload` → `render_launch_prompt_text`,
require each builder to EMIT under some configuration, and witness separately a renderer that stops
calling one). Nothing checks paths cited in a skill document (issue #183 retired
`test_skill_citations.py`): check each with `git ls-files --error-unmatch -- <path>`, resolving
`references/`/`scripts/` against the skill, `<skill-name>/…` against `.claude/skills/`, and the
rest against the repository root; when you add a `references/` file, check that a `SKILL.md` points
at it.

## Procedure

### 1. Inventory the surface before fixing

Enumerate, at the argument-name level, every caller-supplied input that reaches **exec / env / argv
/ the filesystem / the paths from which the gate reads its evidence**. "Plugged one, the neighbour
was open" is the most frequent recurrence. Put the enumeration in the commit message or the pull
request, where the next reviewer will try to break it.

**When the gate reads source TEXT rather than an input's meaning, the surface is the spelling
variation the language permits.** Do not write out each grammar; invert the polarity: do not parse
statements by their leading keyword, take every identifier that appears in them to the safe side
(spellings and the boundary note: `references/source-text-surface.md`).

When a rule's safety comes from an enumeration, write a test that kills each element by mutation;
a missing element shows in no other test.

The surfaces that are neither of the above are numbered 5–13 (with 9-b and 9-c); each is one
question, and its episodes are in `references/input-surfaces.md` under the same number.

- **Surface 5 — is caller-controlled data mixed into the classification channel the verdict
  reads?** Change the channel (exit code, exception type, a dedicated field, a sidecar), do not
  narrow the sample; count every site making the same decision and redesign at three. A type channel
  dies on a list rebuild, so witness it through the real CLI in a subprocess; a site left unchanged
  gets a comment proving it unreachable by call-graph closure. When the evaluated program can write
  the emitter, or the record is a transcript the leaf was shown, those are on the channel too: a
  record is a channel only while complete and uneditable: enumerate every path by which content
  reaches the model that the record misses (a later cut, another thread) and every configuration in
  which the leaf can write it, measure each on the real tool, and repair a reading refusal COLD (a
  warm turn answers from memory) (issues #293, #547).
- **Surface 6 — what else does a printed remedy rewrite?** Never let a pin and the command with
  authority to loosen it live in the same file or procedure; pin the rule, not its result (PR #66).
  The message rules are in §3.
- **Surface 7 — when you close a configuration surface, what else does the tool read?** A flag that
  narrows configuration sources governs configuration FILES only. Capture what the process received
  (unbilled loopback capture, with one control that must be refused, a clean `git worktree` as a
  control, more than one entry), observe each path that claims closure, and name the surface you
  closed (PR #72).
- **Surface 8 — the place you created for isolation is an input to the tool.** Enumerate what the
  tool READS from a private dir separately from what it writes; bind it read-only and allowlist the
  writable places, built by measurement with the kind of leaf production runs; state the cost of
  that polarity, and decide shared vs per-leaf first (issue #63).
- **Surface 9 — "it moved under something already covered" holds only for the configurations you
  enumerated.** List what can MOVE the thing (env override, config key, CLI flag, symlink, another
  `$HOME`); put the resolution in the module that owns the protected-root list. Attribution is not
  enforcement: roots sort longest-path-first, so keep a control read that must still be attributed
  to the root above a new entry (PR #86).
- **Surface 9-b — a HOST write outside every child window has no category in a layer that
  attributes by window.** The layer of the episode was deleted in Z4 (issue #171); the shape recurs.
  Before adding a host write to a path a leaf also writes, name the window it lands in; if none,
  drive the attribution for every actor role and record which are unreachable and why (issue #177).
- **Surface 9-c — a hide placed AT A PATH is defeated by every second name of the thing.** Compare
  IDENTITY, never a spelling (inode for symlinks, the mount table for bind mounts, both directions),
  enumerate the alias classes (lexical, symlink, bind mount) first, exempt only the alias safe by
  construction, and derive the binds the check covers from the code that emits them. The tell: a fix
  that adds `normpath`/`realpath`/`resolve()` to a comparison. For an installation or a linked
  runtime, no path comparison works: ask it what it DOES (issues #226, #227, #316).
- **Surface 10 — can the external tool a gate delegates to decline the work and report success?**
  Enumerate the tool's OWN limits from its `--help`, and for each limit ask what it reports and
  where; prefer removing a cap to raising it; check the
  degenerate case fails closed. The tell: a tool that reports partial work as completion (PR #125).
- **Surface 11 — does a field the LEAF authors decide which gate applies to its own artifact?**
  Resolve the fact from the host's own identity for the node (`node_key`, launch request,
  reservation), never from the document under review; where the gate must read it there, pin it to
  the host's value first. The tell: an early `return` whose condition is a field of the gated thing
  (issue #168).
- **Surface 12 — when you change how a leaf is DRIVEN or what it is TOLD, what stops reaching it?**
  Before changing a leaf's transport or seed set, list what the old one delivered (each seed file,
  context builder, document seed in `_WORKSHOP_DOCUMENT_SEEDS_BY_PHASE`, the template's words) and
  say where each goes; "nowhere" is the defect, and backend knowledge is delivered through the
  registry, not restated in a template. The same question in four more forms: a contract changed
  without changing the seeds; a rule moved to another template slot (render every template of the
  family, count the rule in each); a statement moved out of a seeded document (list the leaves
  seeded it); a producer given a document while its reviewer's texts still describe the old set
  (render each other leaf's template). Only rendering the prompt finds these (issues #169, #175,
  #534 PR-J3-b, #644).
- **Surface 13 — a gate that refuses a SPELLING does not refuse a POINTER to where it lives.** When
  you add a reference to a guarded surface, ask what the target holds that the guard forbids here;
  name the fact or its canonical document rather than a `file:line`, and take a corpus count of the
  citation form over every guarded surface. The tell: a diff that adds no token any guard looks
  for (issue #168).

### 2. Confirm the path production actually takes

**Production does not necessarily pass the argument you wrote the rule on** (PR #51).

- Read the conductor's in-process calls (`_build_inproc`, `_gate_syntax_check`, `_gate_static_check`,
  `_execute_inproc`), and confirm the check's position: after a skip or early return it is inert.
- Check whether two places read the same fact: `references/dual-read-pairs.md`.
- **Before two gates SHARE one reader, ask what each does with an input it leaves unresolved.** If one
  refuses and the other leaves it unchecked, give each its own reader (issue #534 PR-J3-a). Put a
  normalisation inside the reader of the half it is for, and give the other half a row with the
  normalised input that must stay refused (issue #632).
- **A cache in front of a reader is a second reader**: key it on the full input bytes, keep the
  parser, and drive a hit against a fresh read over every type the reader produces, alias identity
  included; a copy that can raise falls back to a fresh read, never a refusal (PR #627;
  `references/dual-read-pairs.md` §"a cache in front of a reader").
- **Adding a conductor in-process (deterministic) substep**: work
  `references/deterministic-substep-wiring.md` first.
- **Adding a DELIVERABLE to an existing deterministic substep**: name it in both the launch's
  `allowed_output_paths` (`build_launch_request`) and the step result's `required_outputs`
  (`phase_required_outputs`), and pin it with a row that drives `run_phase`, not the builders
  (issue #589 PR-0; `references/deterministic-substep-wiring.md` §"Adding a deliverable").

There are two kinds of position: inside the function (after a skip or early return) and **inside
the pipeline: does it run before the side that reads the value?** (PR #57).

- **Drive the production entry point end to end and assert on the final product** (the rendered
  prompt, the persisted JSON), not the validator in a unit test.
- **A synthetic input measures nothing for a value production resolves elsewhere** (`os.getcwd()`,
  `$PWD`): find where the code reads it, then move the process or make it an argument (PR #104).
- **When you copy or lift a behaviour toward bad input to another caller, ask what the RECEIVING
  side does with the degraded value.** A refusal one frame too late turns a named outcome into a
  crash, and the test must cross that same frame (issue #168).

### 3. Decide the failure's attribution

Every refusal routes someone as at fault (criteria and branches: `references/failure-routing.md`).
**What the leaf can fix is a content failure; what the conductor, the IR or the environment caused is
a transport fail_closed.** Name exceptions by type; never catch at the width of `except ValueError`.

**Then decide when it surfaces: (a) whose fault, (b) the earliest place it can be detected
reliably.** Do not fail mid-run on what is detectable at launch (precedent: `REQUIRED_CLI_TOOLS`);
add the earlier check and keep the gate's fail-closed as a backstop.

**The cause a refusal names must match the actual set of causes**, and a leaf's refusal is closed only
once a warm retry under its message converges (L174).

- When the causes grow, grow the message; for parsers say the reported position drifts; if the
  enumeration does not close, say so and describe the shape to look for.
- **Order the causes by REACHABILITY**, most reachable first; a remedy followed literally must not
  satisfy the check by WIDENING it (issue #71).
- **A remedy must not be followable by HALF**: when it is a conjunction, say so and say what one half
  produces. Silent empty is the worst answer a boundary can give.
- **A message quoting another program keeps its HEAD**, and one reason is not all the reasons: split
  the branches by what the observation can tell apart (issue #316).
- **Name every reader of the message and the end each keeps** (`_leaf_failure_summary` keeps the last
  400 characters of stderr); put the tag and remedy there, and pin it with a row that feeds a quoted output
  longer than the cut and asserts the reader's view (the summary), not the raw message (issue #680 PR-2).
- **A remedy naming `--rederive <phase>` must name every phase it has to re-run**, since a re-derived
  phase that reproduces its bytes moves no downstream key; run the remedy on a byte-identical
  reproduction first (issue #333 PR-2). Any prose saying "X re-derives Y" is true only when X's
  output changes. Across a dependency edge, under one `spec_version`, a consumer's TestContract and
  Generate move only when the dependency's published surface moves (issue #574).
- **A remedy that edits another check's input weakens that check**: for each remedy, name every check
  that reads what it edits, give the remedy that removes only what the refusal is about, and grep
  every copy of the remedy (code, RUNBOOK, phase document) (issue #680 PR-3).

### 4. Tests pin properties

- **Do not transcribe measured values**; compute them from the code inside the test.
- **Pin at the handler, not the helper** (deleting a caller's wiring stayed green at 4 of 5 sites).
- **Keep one test that pushes a production payload through the real validator.**
- **When you change a signature, make every mock of the function `autospec=True` (or match the new
  arity), assert the NEW argument at a non-default value, and check every non-test caller binds**
  (an AST pass against `inspect.signature`). When an input becomes required, enumerate callers with
  `git grep`, test callers behind a host skip included (issues #284, #424).
- **A fixture that patches a process-wide seam** (`subprocess.run`, `os.environ`, `shutil.which`)
  passes every call it does not mean to stub to the real one, and the row asserts the subject saw
  real input (issue #644 P1).
- **Do not call a sample a pin**: a test outside the place that defines a set only samples it. Write
  in the docstring what is pinned and what is sampled, and probe each branch of the predicate (PR #55).
- **If one string states two rules, a substring pin is true via the other one**: before writing a
  pin, read the whole message and count whether the same word explains another rule; split on the
  half the rule governs, then read, and confirm the pin fails against `origin/main`'s wording (PR #76).

### 5. Run the mutation check before committing

Revert the fix one hunk at a time and confirm the tests fail. Procedure, script and traps:
`spec2science-verification` §"The mutation check".

### 6. Verify and record

Run `spec2science-verification` §"The suite and the CI-shape run", §"Gate and refactor diffs" and
§"Prose and documents", and record per §"Recording a measurement". **Do not write an assertion you
have not measured.**

### 7. Decide whether this skill itself needs updating

At the end of the work, judge whether this session made this skill stale or exposed a gap, and
**tell the user** what should change and why rather than rewriting silently. Destinations:

- a dual-read pair created or resolved → `references/dual-read-pairs.md`
- failure attribution that fit no category → `references/failure-routing.md`
- a missing verification step or stale command → `spec2science-verification`
- a deterministic substep added or changed → `references/deterministic-substep-wiring.md`
- a new input surface or episode → `references/input-surfaces.md`
- a mutation-check false positive or miss →
  `.claude/skills/spec2science-verification/scripts/mutation_check.py`
- the skill fired wrongly or not at all → `description`
- a judgment rule broken while following the procedure → this file; say whether the rule was
  missing or its trigger point was elsewhere
- a trap written nowhere that cost time → a candidate, unless it copies a canonical source: the RULE
  goes here, its EPISODE in a reference file

If no update is needed, say so in one line.

## When triaging review findings

Use this skill even with no code touched; generic triage is `spec2science-review-loop`. The
enforcement-specific part:

- **Ask what the leaf GAINS before reaching for a reproduction** (rule 1-e).
- Before sorting a finding into real, false positive or residual, run the reproduction (rule 1).
- "The implementation is right but the test is weak" is real (PR #51's surviving mutants).
- A finding inside the previous round's fix is no coincidence: look hardest at the files you just
  fixed.

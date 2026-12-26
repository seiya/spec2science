---
name: spec2science-review-loop
description: Use when implementation in this repository reaches a pause and review begins, when running subagent or Codex review rounds, when fixing findings and moving to the next round, when deciding whether to stop, and when writing the PR's disclosure. Required reading for 「レビューして」「レビュー回して」「指摘を直して」「codex review」「この PR merge していい？」「まだ見るべきところある？」 and immediately after finishing the implementation of an audit finding or an issue. The subject is **review of changes you made**; do not use it for reading existing spec, docs, or implementation to judge whether they are sound (review without a change). Measuring a change before claiming it (mutation check, suite, CI-shape run, diffs, recording numbers) is `spec2science-verification`; the traps of changing enforcement machinery are `spec2science-enforcement-change`.
---

# The review convergence loop

This skill holds **how to run a review of your own change**: commit granularity, round structure,
what to tell reviewers, model choice, triage, and when to stop. Two siblings own the rest and are
not repeated here: `spec2science-verification` (measuring the change: mutation check, suite,
CI-shape run, diffs, prose sweeps, recording a measurement) and `spec2science-enforcement-change`
(start it too when the change touches a gate, validator, hook or refusal; it owns judgment rules
1–4 and the domain traps).

PR #51 converged after 17 subagent rounds plus 3 Codex passes, and 15 of its defects had been
introduced by the fixes themselves; the rules below were derived backwards from that.

**This file carries the rules; `references/` carries the episode behind each.** When a rule does not
obviously apply, read its episode instead of guessing. Labels such as `L128` or `TODO:269` name
episodes by a `TODO.md` line that no longer exists (`references/round-conduct.md` §"Episode labels"
resolves them).

- `references/round-conduct.md` — commits, staging, launch prompts, process hygiene, reviewer claims
- `references/codex-episodes.md` — Codex launch mechanics, stalls, filter drops
- `references/sonnet-delegation.md` — the delegation experiment log
- `references/class-descent-log.md` — per-loop stopping histories, the gain cut, the budget
- `references/signs-episodes.md` — the case behind each mid-loop sign

## Review target and commit granularity

- **The target is `git diff origin/main...HEAD`**: most findings sit inside the previous round's
  fix, so showing only the last commit misses them. `git status --porcelain` is empty at hand-over.
- **One commit per finding**, its gist in the message, so the next round can aim at what you just
  fixed. Fold only when splitting is unnatural, for an experiment or an expected revert — say why.
- **Read `git show --stat` before writing the message and name every file**: a file the message
  omits is a file the round does not attack (issue #142).
- **One file edited for two findings: stage a partial patch with `git apply --cached`
  (`spec2science-verification/references/procedures.md` §"Tidying tangled commit history"), or
  commit in the order it was edited** — interactive staging is unavailable (issue #169; nothing
  detects the swap).
- **A commit that changes what a suite row compares against (a `spec` signature, a contract
  version, a pinned document) carries the row's fixture change**, or run the suite per commit, so no
  commit is red for a bisect (→ `references/round-conduct.md` §"A commit red on the row it moved").
- **Do not rewrite pushed or built-on history to tidy it**; say in a later commit which work is
  where, and cite only SHAs that resolve in a clone.
- **After a hand-resolved cherry-pick, read `git diff --cached` against the message, continue
  with `git -c core.editor=true cherry-pick --continue`, and if the message no longer matches the
  resolved diff amend it with `git commit --amend --only -F <msgfile>` (the full message, trailers
  included) before the next pick**; before the push, read every picked message for claims about
  code another group touched (→ `references/round-conduct.md` §"Hand-resolved cherry-picks keep the agent's message").
- **A clean pick keeps measurements of the agent's branch.** Brief implementing agents to write a
  suite figure as "on `<branch>` at `<sha>`", cite own commits by subject, cite the record not a
  scratch file; at integration fix any count, green/red claim, hash or scratch path with
  `git commit --amend --only` before the next pick (→ `references/round-conduct.md` §"Clean picks keep the agent's measurements").
- **`--amend` for a message-only fix needs an empty index or `--only`** (PR #58). An unpushed
  mistake may be squashed; say so.
- **Staged PRs: close each stage (implement → review → fix → merge) before starting the next**;
  recovering from interleaving costs more than keeping the order (L174).

## Before you hand it over (round 0)

1. **Pass the mutation check** (`spec2science-verification` §"The mutation check").
2. **Generate measured values from the artifact, never type them**, as records naming their commit
   (`spec2science-verification` §"Recording a measurement").
3. **Run the verification set** (`spec2science-verification` §"The suite and the CI-shape run",
   §"Gate and refactor diffs", §"Prose and documents") — **and the whole suite again after every
   later commit, a comment-only one included**.
4. **List the surfaces you touched** in the commit message or PR, scripts, harnesses and fixture
   generators the branch commits included; that is where reviewers attack from.

## A billed run while the loop is open

A billed run reads the checkout at every substep, so a fix committed mid-run reaches the rest of it.

- **Before committing, ask whether the live run has still to read the fix for an unfinished node**
  (a gate, renderer, template or fragment a leaf is handed). If so: `TaskStop`, check `ps` for leaf
  and launcher children, commit, relaunch with `--with-deps` (a re-pin or a producer-template edit
  with its `leaf-N` bump moves no key; a reader-template bump re-derives that phase). If not, let it
  run.
- **Record per certified node the orchestration id and launch HEAD**, and before publishing re-run
  the final HEAD's deterministic gates over the certified sources unbilled
  (→ `references/round-conduct.md` §"A billed run during the loop").

## Running a round

**One round = two reviewers in parallel**: security-bypass, and correctness + regression +
doc-truth. **One budgeted round puts both on the disclosure axis** (see "Stopping conditions"); it
runs no security agent, so it neither advances nor resets the two-clean-security-rounds count.

### What every launch prompt says

- **The target is `git diff origin/main...HEAD`. "HEAD may advance while you run. Re-verify each
  finding against the current HEAD before reporting, and state which revision you measured on."**
  Do not edit until both reports are in; if you do, tell the next round when.
- **"Do not modify the checkout; mutate in a worktree at an absolute path under your own scratch
  directory, and `git worktree remove` it."** Not a `git archive` export: rows that call `git` fail
  there and every mutant reads killed (→ `references/round-conduct.md` §"Rows that need a checkout").
- **"Own scratch subdirectory with your PID in its name; never reuse, overwrite or delete anything
  else."**
- **"A hand mutation mutates, runs and restores in ONE Bash call, with `cmp` against the backup;
  never `git checkout -- <file>`"** (→ `references/round-conduct.md` §"A reviewer's restore landed in the primary checkout").
- **"`grep` may be `ugrep --ignore-files` (`type grep`); enumerate files with `find` / `os.walk`."**
- **"Report only what you ran, with reproduction steps and file:line. State explicitly if you
  found nothing."**
- **"Build your own mutants that delete one mechanism at a time; mutate the SUBJECT, not the
  test."** Ask for the mutation behind any vacuity claim (issue #149).
- **Hand over the axis, never your mutation list or named excluded findings** — those break
  independence or form an exclusion list.
- **Naming a fixture builder: "`copy.deepcopy` what it returns before editing it."**
- **Checking machinery: "construct legitimate work this check wrongly refuses"** — is the pin on
  the rule, or on the result the rule produced?
- **The premises** (`AGENTS.md` §"Development premises" is canonical): "A single-operator research
  workflow platform. Defended: a `leaf shortcut` — an `LLM` leaf is not malicious and takes
  shortcuts, so anything getting it closer to reporting its task DONE without earning it (a loosened
  assertion, a hardcoded expected value, a check recorded as run, a gate edited rather than
  satisfied, a past artifact read as input) is in scope at full severity — and the defects my own
  changes introduce. Out of scope: a hole getting the leaf no closer to done (the operator's
  credentials, an escape from both roots, another orchestration, anything outliving the run), a path
  only the operator reaches, a construct occurring zero times in the real corpus. A finding asking
  for more checking names its leaf gain or breakage; a check that defends nothing is a wanted
  finding."
- **Every finding carries a gain sentence** ("a leaf taking this gets ⟨what⟩ toward done") **and a
  workflow route**, the latter handed over verbatim:

  > "Report a finding only when you can name the route by which it shows up in a real `workflow`
  > run: **which `phase` / `step` / `substep` reaches the code, what input reaches it** (a shape
  > that exists in this tree's `spec` and generated artifacts, not one you invented), **and what
  > comes out wrong** — a wrong `verdict`, a broken artifact contract, a false record, a lost
  > `--resume`, or a `leaf shortcut` that lets a leaf report its task done without earning it.
  > **State the route with the finding, in one sentence.** If you cannot establish the route, do
  > not report it as a finding and do not drop it either: list it under a separate heading
  > `route not established`, one line each."

  Inside the route: a test that would not notice the defect, text a leaf or operator acts on, a
  false record about the branch. The route limits what is REPORTED, not where the reviewer looks;
  when a round comes back small, ask what it ran.
- **Read `route not established` yourself every round** — input to your reproduction, never
  carried forward (PR #98).
- **Frame an axis by the property the record must have, not by the adversary**; retry a
  safety-classifier stop with a reworded brief (→ `references/round-conduct.md` §"A reviewer stopped by the safety classifier").
- **Round 1: "run every command and mechanism claim the prose asserts; report outputs that differ
  from the sentence."**

### Over-refusal

**It is the author's default error direction; probe it in every round through the last.** For each
check, construct correct work that violates it; build probes from the project's next TODO / plan
item; after two rewrites that still over-refuse, the rule is not an invariant — change its shape.
**A floor FILLS rather than refuses**: supply an omitted value the layer knows, refuse only a
disagreement, and name the legitimate input a refusal rejects before writing it
(→ `references/round-conduct.md` §"Over-refusal: the five countermeasures").

### Processes and shared resources

Hand these over as named mechanisms; the prose rule alone was broken four times
(→ `references/round-conduct.md` §"Process and shared-resource discipline").

- **No `run_in_background`, `sleep`, `until`, `while … done` polling, `pgrep` loops or `&`; foreground
  commands with a bounded `timeout` (`mutation_check.py` excepted, below); never the whole suite in one command; no unscoped `pkill`;
  delete what you create in `/tmp`. "If a sweep would not fit, shrink it and say what you cut."**
  A reviewer mutates by hand, or runs `mutation_check.py` only over a narrow `--range` /
  `--test-cmd` (never an outer `timeout` or `| tail`), chosen so its worst case — baseline plus
  hunks × the per-test-run `--timeout` / `--jobs` — fits the tool's foreground limit;
  output to a file, the script's own exit code read, `git worktree list` afterwards; never a
  whole-suite script sweep — that is the author's round 0.
- **The DEV hook refuses any command containing a sleep-based wait**
  (`tools/hooks/dev_session_hygiene.py`), an edit included: a blocking fixture uses
  `exec /usr/bin/tail -f /dev/null`, a long edit goes through Write.
- **A wait never names what it waits for in its command line**: use the completion notification, a
  PID, or a split string; evaluate its exit condition once by hand first.
- **End each round with `ListAgents`, `ps`, `git status --porcelain`, `git worktree list`.** It is a
  reconciliation: keep the PID of every wait you start and match the list (a backgrounded wait
  returns immediately, so launching one is not waiting); look for `sleep` / `until` / `pgrep`
  leftovers in `ps`; confirm nothing doing real work is alive, then select orphans by process name,
  `kill` by PID, never `pkill -f`. An agent `ListAgents` shows running that never returns → suspect
  its child processes. `isolation: "worktree"` agents leave a
  worktree under `.claude/worktrees/`: remove it before the next suite run.
- **A reviewer "waiting on its own job" has no report: read the job's output
  (`ls -l /proc/<pid>/fd/1`)**; if nothing was measured, kill it and have the reviewer report now.
- **An unknown HEAD is concurrency**: identify the commit and check it against your scope.
- **Reviewers that cannot launch make the round neither clean nor spent** (check the transcript for
  tool calls; a classifier stop hands back reads and no command). Retry once, then
  delegate the axis as a checklist or run it yourself, and say which; an author-run axis advances no
  stopping condition (→ `references/round-conduct.md` §"When the round's reviewers cannot launch at all").

### Mutating mid-loop

Hand mutations after round 0 follow round 0's discipline (`spec2science-verification` §"The mutation
check"): **never `git checkout -- <file>` or `git stash`** (lost work; a stash on a clean tree pops
someone else's) — `cp` to scratch or a worktree, compare revisions with `git show <rev>:<path>`;
**run the baseline before trusting green**; **before writing "witnessed", name what else the
mutation would redden** — if that includes a vacuous assertion, it is not a witness (issue #180)
(→ `references/round-conduct.md` §"Mid-round mutation").

### Reading the reports

- **Reproduce a finding before classifying it** (real / false positive / residual / out of scope);
  the reviewer's route is a claim. "Implementation right, test weak" is real
  (`spec2science-enforcement-change` rules 1, 1-b own residuals).
- **"Only X caught it"** → was the other guards' file inside the reviewer's test command? (PR #66)
- **An absence claim needs a named enumerator** (`find` / `os.walk`; not `grep`, not reading).
- **A positive "verified" is worth its run**: a verdict from structure ("X runs before Y") is a
  reading; re-run the ones your change rests on (→ `references/round-conduct.md` §"A positive claim by reading").
- **Two reports from one agent: diff them; each finding the later omits is open** (issue #177).
- **A notification is not a stop**: act once the report is stable, then `TaskStop` the agent and
  remove its worktree and scratch yourself (→ `references/round-conduct.md` §"An agent that notifies twice").

## Delegation and model choice

| model | review-loop work |
|---|---|
| `fable` | the security / fail-open axis, designing a fix whose shape is in doubt, root cause after a failed first attempt — costly, only there |
| `opus` | an ordinary review round (correctness / doc-truth, disclosure), planned fixes, triage records |
| `sonnet` | an enumerated checklist of verifiable work: the mechanical-recomputation axis, named tests run and reported, a known log summarised |
| `haiku` | plain search: symbol definitions and uses, file lists |

- **Measured: sonnet ⊂ opus with real misses** (14 data points; PR #72 gave both the same
  checklist), at roughly equal cost — so it adds a parallel axis to free a slot, never replaces one.
- **Delegable (a run settles it)**: re-measuring every number in the diff; back-checking "recorded
  in X" / "pinned by Y" by deleting what the test is ABOUT (deleting the test proves nothing, except
  for a census row like `AgentRoleFailClosedTests::test_this_class_census_is_accurate`); which new
  failure class has a test; call-site counts; prose vs implementation.
- **Not delegable**: open-ended "find bugs", and hypothesis → mutate → run layers (gate semantics,
  parsers, offset arithmetic).
- **Brief it as a checklist with the same ground rules as a reviewer, and have it report claims it
  cannot locate** — refusing a false premise is its most reproducible yield (7 of 14).
- **Results hold per axis only**; keep logging real/total, time and overlap, and drop the axis if it
  stops paying (→ `references/sonnet-delegation.md`).

## Exclusion lists (the most important section)

An exclusion list propagates your own errors: PR #51's only P1 survived five rounds inside one.

- **At most three rounds of exclusions; from round four, at least one reviewer gets none** ("no
  history — attack from scratch").
- **Never list anything you classified as residual or unreachable.**
- **Your published residue list is read as complete**: re-verify every entry each round, both ways
  (PR #98).

## When to bring in Codex (budget: once per branch by default)

- **One launch per branch, two at most, in round 2**: round 1 is the coarse layer, and round 3 must
  review the fixes Codex causes.
- **Skip it** for added checking machinery (it always finds one more construct), a prose diff, or a
  HEAD with unfixed findings — use a blank-slate subagent.
- **Call the companion script directly with `run_in_background`; never `timeout` it
  (`--background` does not detach); check the base first** (→ `references/codex-episodes.md`
  §"Launching").
- **Run native `review` first**; `adversarial-review` stalls more.
- **Before calling a stall, check you did not kill it**; the same phase for 15+ minutes with no new
  commands is a stall — cancel, and read `status` and the launcher's stdout up to it.
- **A stall or filter drop is not clean.** Decide a third launch by remaining doubt; if none, write
  in the PR that Codex could not serve as a signal. Filter drop: engineering phrasing, explicit
  files, counterexamples not attack — one retry.
- **Use it as one independent pass on what subagents miss** (dependencies, preflight, execution
  policy, conventions, inputs you did not build), not as a convergence signal; it reads only
  `AGENTS.md`, so do not over-brief it (→ `references/codex-episodes.md` §"Where Codex sees what subagents do not").

## Fix or out of scope (cut by this repository's purpose)

Keep a fourth class, **real but out of scope**: one line of justification, never carried forward,
never on unverified reachability. `AGENTS.md` §"Development premises" is canonical.

**The question is "does doing it get the leaf closer to reporting its task DONE?"**, both ways
(→ `references/class-descent-log.md` §"The gain cut"): a `leaf shortcut` (`docs/GLOSSARY.md` §12) is
in scope however spelled; what buys the leaf nothing is out of scope however real, by naming the gain
and showing it is nothing (`spec2science-enforcement-change` rule 1-e).

**Fix**: a wrong verdict (a gate or validator fail-open, a correct artifact failed); a broken
artifact contract; false evidence (recorded as run but not, a message / PR / doc disagreeing with
the artifact); lost reproducibility; a `leaf shortcut`; a hole hit with ordinary spelling.

**Do not fix**: what a leaf gains nothing from (gain before mechanism; a PAST ARTIFACT read is on the
other side, `docs/workflow/WORKFLOW_CORE.md`); operator-only paths; zero-occurrence constructs (one
`grep`; the gain test overrides it); generalization with no second caller; optimization that is not
the bottleneck; style (but a description a reader relies on is evidence); rough edges this PR does
not touch (→ `TODO.md`); **a sibling with "the same gap" your measurement does not cover** — say in
the PR it is deliberate (PR #100).

- **Adding a refusal: read the neighbouring guards' remedy texts** — one may steer the refused party
  onto your open route (PR #98).
- **A finding without a route is `route not established`**: reproduce or declare scope.
- **In doubt, fix only if both are yes**: "does one run produce a wrong certification or false
  record?" and "does a leaf get closer to done?" Write the dropped count and breakdown in the PR body.

## Stopping conditions

**Round 0 plus THREE is the default; FIVE is the cap** — none of the conditions below bounds cost.
Three because round 3 reviews the fixes Codex's round-2 findings caused; a fix to existing machinery
or a loop without Codex may close sooner, never for a deadline. Every round counts, disclosure and
census included; Codex rides inside a round.

- **The cap ends the search, not the repair**: an in-scope finding on the table is fixed first, and
  that fix is not a new round.
- **Past the cap rounds still find defects; the cap is a cost decision** (→ `references/class-descent-log.md` §"The budget"). Do not
  call it convergence: name the unmet condition in the PR and to the user.
- **The remainder is a PR-body disclosure, not an issue** (an issue is for decided work).
- **The cap with something in scope open is a signal about the change**: split, narrow, or hand it
  over with what a strong claim needs. A sixth round is the user's call, asked with the count, the
  last round's findings and the plan.

**Conditions**: (1) **class descent plus a bounded remainder** — descent read as "hole in the
design → in my fix → in the witnesses", not a count (issue #63); (2) **a round whose findings are
all out of scope**; (3) **only unmeasured prose about untouched code remains** → delete the claim
(issue #40 / PR #41); (4) superior, never yet reached: **the security axis finds nothing new two
rounds running** (disclosure rounds skipped) — run assuming you will not reach it; do not add rounds
waiting for it. **"Codex is clean" is never a condition** (PR #67,
issue #153).

**Bounded remainder** = a no-exclusion reviewer finds zero functional defects **and** a sweep the
reviewer built is fully killed. For **added** checking machinery the sweep cannot see a missing
mechanism: require **zero functional defects from a blank-slate review two rounds running**; still
run the sweep, but read it as a list of "unpinned but correct behaviour".

**"Only prose remains" is wrong whenever someone executes the prose**: text a leaf or operator ACTS
ON (refusals, remedies, the leaf-read contract, a runbook step — tell: an imperative or a refusal
condition) has the action's severity; text a maintainer reads to decide is bounded remainder; text
only a maintainer reads (`TODO.md`, `references/`, a skill, a commit body) is fixed in the noticing
commit and never earns, advances or resets a round.

**The disclosure round** (one budgeted round, before deciding to stop): "verify every claim in the
commit messages at HEAD" and "read it as the next maintainer: what would mislead you, can the
deletion's measurement be re-taken from what is written, **what CHECK went with what was deleted**,
what does a LEAF see, what does an OPERATOR see, would you merge". First-category items there mean
the record has not converged.

- **"What CHECK went with what was deleted" is the only backward-looking instrument.** Give the old
  revision and ask for **a check that still runs and now covers less** — red on `origin/main`, green
  at HEAD — by deletion (PR #125), a fact relocated out of what a comparison reads (issue #175), a
  fixture whose dirt now answers a row (PR #242), or an append shifting a shared fixture's slices
  (issue #589 PR-0: select by key) (→ `references/class-descent-log.md`).
- **"What does a LEAF see" = render the prompt for each leaf handed changed text**
  (`build_launch_request` → `prepare_launch_request_payload` → `render_launch_prompt_text`) and read
  it as that leaf; nothing owed when no leaf-handed text changed (issue #168).

**Checking machinery: run a witness census once**, with a dedicated reviewer:

> Enumerate **every decision** in the checking machinery (predicates, constants, each table entry,
> each regex branch, globs, exclusions, file-format assumptions, every assertion added), and
> classify each **by execution** as **witnessed** (a constructed input witnesses it) /
> **corpus-dependent** (green only because today's tree happens to contain no violation) /
> **vacuous** (already observing nothing). Classification by reading is not allowed. For the
> unwitnessed ones, construct a violating input yourself and report whether the suite notices.

Keep "killed only by the token ratchet" as a fourth class; close a vacuous one by marking if need
be; aim over-refusal at the instrument; claim vacuity only by construction; re-run the census the
round after using it, keeping surviving conclusions; witness a computation that replaced an
enumeration on a synthetic tree (cf. `test_backend_boundary.py::ScannedSetTests`)
(→ `references/class-descent-log.md` §"Census practical notes").

- **Recurrence: split inherited decisions from the last fix's** — inherited worse → shape (stop);
  concentrated in the fix → habit (write witnesses).
- **All findings zero-occurrence constructs → a scope declaration remains**; one `grep` per class.
- **Check `ListAgents` before judging a round finished.**
- **End with one judgment**: "is any finding left that would change code, tests, or a description a
  reader relies on?" If only preferences remain, recommend stopping. Put the class transitions and
  the defects your fixes introduced in the PR body.

## Signs to catch mid-loop

Sign → criterion; cases in `references/signs-episodes.md`.

**Where findings come from**

- **A finding inside last round's fix** → focus the next round on the fixed files (for a move, from
  round 1).
- **The fix was to a RECORD, so you verified it by reading** → the new sentence passes the check the old failed, and its
  pin observes what it describes (PR #146); a correction of a reviewer's figure is re-measured at the
  commit it names, and a wrong correction is recorded, not deleted (issue #153).
- **Prose a LEAF reads, corrected for one reader** → render every receiving leaf's prompt and ask the
  gain question as each; a scope summary outside its definition is deleted (issue #168).
- **A summary replaced by a mechanism** → for each added pointer, name what its target holds that the
  surface forbids (`spec2science-enforcement-change` surface 13) (issue #168).

**Prose that keeps coming out wrong**

- **Same string rewritten three times** → sweep (`spec2science-verification` §"Prose and
  documents"); many sites for one rule is rule 3-a's coupling problem.
- **A sentence summarises a measurement** → delete it; state the figures and the comparison — a
  summary of a spread is a claim with no witness (PR #100).
- **Sweep the FACT, not the spelling**: the number and what it counts (PR #125).
- **A corrected quantifier** → delete it; state the mechanism (issue #178).
- **A RANGE or SET replaced across documents** → read every hit for what else it asserts; keep the
  reason in one place (issue #644 P4b-2).
- **A comment restating the assertion beside it** → delete the comment (PR #125).
- **A sentence on WHY A TOOL BEHAVES** → name the run or differential it reads, or drive it; keep the
  "because" with its observation (issue #183).
- **A coined term in a document** → grep the canonical vocabulary; tools say what they observed
  (PR #100).
- **Prose enumerating code entities** → delete it and cite the code; a check only for leaf-read
  text (rule 3-a).

**Checks that changed coverage**

- **NARROWS a check** → the old check's defect at `origin/main` and HEAD; red-then-green is the
  finding (PR #125).
- **WIDENS a predicate** → re-run earlier rounds' named witness mutations (PR #282).
- **REMOVED from the default run, then witnessed** → inject the dropped input into the default
  suite; inject, do not read the corpus (PR #187).
- **SELECTS a subset** → "if I never think about X, what happens, and would I notice?"; refusal
  surfaces drop by default (`spec2science-enforcement-change` surface 8), silent ones keep, or
  refuse until decided; ask at the second round (issue #181).

**The rule's shape**

- **A fix changed the rule's shape** (incl. inverting a default) → split the rest off, or ask.
- **Five rounds without descent** → change the design.
- **A rebuilt instrument behaves the same** → no third; declare scope (a bug in the second is fixed).
- **The same family appeared two rounds running** → change shape now, so later additions are protected (PR #53).
- **The pin was broken in a different shape every time** → no single definition: if the test can
  only produce rejection samples, not claim set identity, move the definition to one place.
- **A fixed mechanism eaten with the fix** → granularity too fine (PR #53).
- **One mechanism broken 3+ rounds, one shape** → ask a weaker question; equal diffs mean the
  complexity bought nothing; split-or-ask (PR #98).
- **"Environment-dependent"** → what does production do? (`spec2science-enforcement-change` rule 2)

**Tests and fixtures**

- **Tests named for a replaced mechanism** → annotate what they pin; keep them.
- **An extracted shared predicate** → pin each call site.
- **One of several mirrors fixed** → grep "mirrors", "cannot disagree", "same decision".
- **A mirror test reconstructs the real thing** → extract it, call it from both.
- **A probe contains the implemented value** (`"cmake"` ⊃ `"make"`) → assert the probe's property.
- **An assertion searches a TOOL'S OUTPUT** → parse the structured form, add the negative control
  (PR #116; surface 5).
- **A class appended at a file's end** → compare `python3 -m tools.tests.<module>`'s `Ran` with
  `pytest --co -q` (issue #269).
- **A prose pin** → run it on the document saying the opposite; derive its literal from code
  (PR #116).
- **A family's conclusion reported** → name a member that could fail; check the accepting party
  takes the spelling; check members against each other. A loop asserting what every curated member
  must have is a future-guard, exempt (PR #98).
- **`pass` cases hold one value of an input** → compare with consumers' values per §5.1 scalar and
  extent; sweep every node; a constant the spec fixes is excepted (issue #589 PR-3).
- **A seeded mutant declared unobservable** → run the domain member where it differs (PR #629).
- **A test dropped as a REPEAT** → list every parameter each row passes; seed a defect only the
  dropped row catches; rename merged rows (PR #627).
- **A subagent's seeded-defect bench** → read each patch against its declaration; for each departure
  add a row of the declared class or disclose it in the mutant's title and the PR (issue #632 P2).
- **A version bump read by scripts outside the suite** → grep `tools/tests/data/` and operator
  scripts; run each or say so (issue #632 P2).
- **Credit for a test that moved on an absent capture** → credit a must-catch row only when the run
  wrote the record for every case the test targets, counted over the cases the evaluator LOADS (a
  NaN or an extent off its declaration is refused at load and still counts as a catch); judge a
  must-not-catch row by any movement; before keying on `reason` / `case`, read where the evaluator
  writes it (issue #632 P4, issue #788).
- **Two runs of the kernel compared** → build the commuting defect; add an outside anchor and state
  its resolution (issue #632 P4).
- **A process made to die with its starter** → signal in the fork and exit windows (issue #632 P5).
- **A row signalling its own process** → `signal.pthread_kill(threading.get_ident(), …)`; a suite
  stalled on an idle machine → list each worker's children first (issue #632 P5).
- **Each round a new writer passes a harness suite** → refuse at the host by layout where it can;
  predicate what each case commits; say the suite samples (issue #644 P5b).
- **A bounded state model says every run stops** → its own bound shows an endless relaunch as a
  stop: look separately for a launch that no counter in the code limits (issue #914).

## Finally

Judge whether this skill, `spec2science-verification`, or memory needs updating. If the loop showed
a procedure missing, a false positive, or a rule that failed to fire, **tell the user** rather than
rewriting silently; if no update is needed, say so in one line.

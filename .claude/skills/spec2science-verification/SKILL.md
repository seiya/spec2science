---
name: spec2science-verification
description: >-
  Use before handing a change in this repository to review (round 0) and before committing a
  fix: run the mutation check, the whole suite and the CI-shape run, and read what they say. Use
  whenever you are about to write a measured number, a count, a "green" / "identical" / "never
  reached" claim or a causal claim into a commit message, a PR body, a document or TODO.md. Use
  when running scripts/mutation_check.py or scripts/ci_shape_suite.py or a handwritten mutation
  sweep, when changing a gate and needing a whole-tree verdict diff, when a refactor extracts a
  helper, when comparing ruff against origin/main, when editing a doc with a size ceiling, when
  driving the build-runtime library end to end, when capturing what an LLM CLI sends, when
  establishing that a mechanism was never reached, when sweeping prose after changing a rule, and
  when the token ratchet trips. Triggers: 「テスト回して」「mutation check」「CI と同じ形で」
  「測って」「数字を書く前に」「本当に通る？」.
---

# Verifying a change in Spec2Science

Measure before you claim. **Do not write an assertion into a commit, a PR, a document or
`TODO.md` that you have not measured**, and measure it in a form that a reader can re-run.
These are an operator's dev-session commands: `AGENTS.md` §Build-runtime execution rules governs
what a WORKFLOW does, not running `pytest`, `ruff` or a compiler probe by hand here.

How the review loop uses this skill (round 0, and after every fix commit) is
`spec2science-review-loop`; the enforcement-domain traps are `spec2science-enforcement-change`.

References:
- `references/mutation-testing.md` — the episode behind each mutation-check rule, and the
  "spinning in neutral" family
- `references/measurement-records.md` — why a measured number rots once per round
- `references/procedures.md` — every procedure below with its full command block and episodes
- `scripts/mutation_check.py`, `scripts/ci_shape_suite.py`; their tests are `scripts/tests/`
  (`pytest tools/tests` does not collect them:
  `python3 -m pytest .claude/skills/spec2science-verification/scripts/tests -q -p no:randomly`)

## The mutation check

Pass it before review and before committing a fix: revert the fix one hunk at a time and confirm
the tests FAIL. **Keep a sweep to minutes**: `--witness-cmd` names the regression tests,
`--test-cmd` only the files that cover the touched code (never `tools/tests` whole, never the
`e2e` tier except as a witness for a hunk only it sees), `--jobs` as many as the host allows.
Python hunks whose AST does not change (comments, docstrings) are not run; a hunk there for a
test that reads source text (the token ratchet, a digest over source) is checked by hand. A sweep that needs
most of an hour is a sign the covering tests are too slow — fix those (`docs/DEVELOPMENT.md`
§Test suite budget). A round spent on a reviewer telling you the tests are weak is waste (PR #51: the
survivors among 42 mutants were learned only from a later round).

```bash
# right after a fix commit (the default); --range origin/main...HEAD for the whole branch
python3 .claude/skills/spec2science-verification/scripts/mutation_check.py \
  --range HEAD~1..HEAD --paths <sources you touched> \
  --witness-cmd "python3 -m pytest tools/tests/<file>::<class>::<regression test> -q -p no:randomly -x" \
  --test-cmd "python3 -m pytest tools/tests/<file> -q -p no:randomly -x" \
  > <scratch>/mc.txt 2>&1; echo rc=$?
```

### Flags and verdicts

- **`--witness-cmd`**: for a fix with known regression tests, their node ids. It runs on the
  unmodified commit, then on each mutant; a failed test body or subtest with a nonzero exit is a
  kill (also through a wrapper such as `make check` that passes pytest's exit code on). A failure in
  a fixture, a call hook outside the test body, or a unittest setup / teardown / cleanup is
  inconclusive. If the witness passes or its node is missing on a mutant, the broader `--test-cmd`
  runs on the unmodified commit and that mutant. Omit it when there is no known regression test.
  It is much faster than the file-level check (→ references/mutation-testing.md §"A witness is
  faster than the file-level check").
- **`--test-runner`**: `auto` (default) reads pytest reports and uses a direct
  `python -m unittest` command's exit status; a failing opaque wrapper with no pytest report is
  inconclusive. `pytest` requires the report on the baseline too. `command` lets the outer exit
  status decide, including a wrapper whose own checks launch pytest.
- Each baseline and mutant uses a fresh worktree checkout (`--workdir`, default
  `~/.cache/mutation-check`); the runner stops the command's process group on completion,
  timeout, Ctrl+C and SIGTERM. A detached child can keep its old working directory.
- **`--jobs`**: hunks run in parallel worktrees, `min(cores - 2, 4)` by default, never more than
  the hunk count; pass as many jobs as the host allows. **Re-run serially (`--jobs 1`, and no `-n` in
  either test command) any kill that only a parallel run reported before you bank it**, surprising
  or not.
- **Pass `-x` only with a `--test-cmd` whose baseline is green.** **Never put a `TMPDIR=` prefix in
  either test command** — each job has its own temp root, a prefix collapses them, and failures that
  belong to no hunk are scored `killed` (the script refuses it at more than one job, exit 2).
  **Never give a test command both `-x` and `-n`**: `-x` stops workers mid-test and a restoring
  `finally` is skipped. `-n` inside a job also multiplies with `--jobs`.
- **Run the un-mutated baseline first**; a red baseline exits 2. `--skip-baseline` removes the
  check — write down why.
- **Exit codes**: 0 = clean, or the only survivors are prose-only, or nothing was left to check —
  **so read the hunk count**. 1 = an unannotated survivor, an inconclusive or skipped hunk, or a
  change with no revertible hunk. 2 = the run cannot be trusted (red baseline, baseline
  `--timeout`, unresolvable range, `--repo` that is not one, `TMPDIR=` with several jobs).
- **Never wrap the script in `timeout` or pipe it into `tail`, author or reviewer: redirect its
  output to a file and read the exit code the script returned.** The author's whole-suite sweep
  runs for many minutes, so run it in the background. A reviewer runs the script only over a
  narrow `--range` / `--test-cmd` whose worst case fits the foreground limit (`--timeout` bounds
  each test run, not the sweep; `spec2science-review-loop` §"Processes and shared resources"). **After any interrupted run, `git worktree list` before the next one**
  (→ references/mutation-testing.md §"A foreground bound killed a sweep").

### Reading the result

- **A red baseline is the HARNESS's fault before the suite's.** The per-job temp root and the
  `--workdir` location are inputs to the suite; the harness's scratch paths must not be paths the
  suite asserts about. The BASELINE RED message names both levers; try them before touching a test.
- **Then read a red baseline as a finding about the tests.** The baseline is serial, day-to-day runs
  use `-n`, and `-n` hides an order dependence. **A test that pops a submodule from `sys.modules`
  must also patch the parent package's attribute** (`patch.dict` restores the dict, not the
  attribute). **Conversely, import a module that does `from pkg.mod import f` before patching
  `pkg.mod.f`**, or it binds the fake for the process. Bisect a serial-only red by pairing each
  earlier file with the red row (→ references/mutation-testing.md §"A serial baseline found an order dependence", §"The reverse
  binding leak").
- **A documentation-only diff reports every hunk SURVIVED, and that is a measurement**: give the
  mechanically checkable claims a check, declare the rest prose in the commit message with the
  count. Do not write a check that parses prose to decide what a claim is.
- **A hunk INCONCLUSIVE → add `--continue-on-collection-errors` INSIDE `--test-cmd` and drop
  `-x`**; a mutant that breaks collection reads green to a `FAILED`-line scorer (PR #68). Given to
  the script it is an argparse error (exit 2). Put both facts in a reviewer's instructions too.
- **A move / rename / extract change: hunk mutation answers almost nothing** — build
  mechanism-level mutants over every mechanism in the files you touched (PR #68).
- **Past 50 lines, a hunk hides its decisions** — re-target each judgment individually.
- **Survivors** mean no pin, or a neighbour killing it: fix them or write down why not. Test-file
  hunks are excluded by default (`--include-tests` keeps them); nothing else is excluded on a
  guess about `#`. Prose-only hunks are not run and are annotated
  (`[prose-only (comment/docstring) — expected]`) by AST comparison, Python files only, and never a hunk that also carries a code move — a missing
  annotation is not evidence of code. One half of a code move is expected to survive; read the pair
  together, and for a move between Python modules pass `--continue-on-collection-errors` first.
- **A wrong `--range` base reads green** (exit 0, "no hunks in range"): `origin/main..HEAD` after
  a merge, your commits replayed after a rebase, `--paths` matching nothing, an all-test-file
  round. A change with no revertible hunk (pure rename, binary, mode change, empty new file) is
  listed and exits 1.
- **The worktree is the range's END COMMIT: commit the tests before the sweep.** An uncommitted pin
  reads SURVIVED; when a survivor surprises you, hand-revert that hunk against your working tree
  before believing it.
- **Hand-revert a KILL that surprises you too** — the verdict you keep is the one you can reproduce
  by hand. The tell is a kill on a hunk you cannot name a behaviour for, sharpest on half of a code
  motion. **Re-run with `--jobs 1` first**: parallel jobs collide on literal `/tmp` paths in
  fixtures (PR #282). A hand revert that is not reproducibly red is a flake finding: run the suite
  concurrently to name the test, fix it with a bounded settle (never a longer fixed wait), and
  confirm its mutant is still red (issue #405). A kill caused by reverting a hunk that defines a
  name another hunk calls (`NameError`) is a DEPENDENCY kill and pins nothing. Report an
  unreproducible kill as such, not toward "every hunk is pinned".
- **A mechanism that lives inside a test file**: "nothing to check" is not applicable, not a pass,
  and `--include-tests` does not rescue it. Build mutants that kill each decision one at a time.
- **Name the survivors individually in the commit message** — "four survivors confirmed
  equivalent or unreachable" cannot be checked; an accepted survivor is a classification under
  `spec2science-enforcement-change` rule 1-b.

### Handwritten sweeps and hand mutations

- **Prefer the script; do not handwrite a harness** (PR #53's `str.replace` rewrote every
  occurrence at once and hid two fail-opens). If you must:
  - hit occurrences one at a time; **assert the patch applied AND changed behaviour**; report a
    not-applied patch as its own category, out of the denominator;
  - **a mutant that breaks the IMPORT is a failed run, not a kill** — label syntax / import errors
    as their own outcome and read the failing test's NAME for any kill you cannot attribute;
  - **collect failing ids from `FAILED`, `SUBFAILED` and `ERROR` lines, or from `--junitxml`** — a
    `subTest` failure prints `SUBFAILED`; the same holds for any comparison of failure sets;
  - **write a mutant list out each round, do not PATCH it**, re-point a reused list, and **read
    the run's own output, not only its artifact**;
  - one hunk can bundle a pinned and an unpinned change — go to line granularity when one rule
    lives in N places;
  - **run a single-file sweep with `PYTHONDONTWRITEBYTECODE=1` and `-p no:cacheprovider`** — any
    script that rewrites a Python file and runs a test reading it within one second (a digest
    re-pin included) can reuse a stale `.pyc`.
- **Run and read the baseline of a handwritten sweep too — its COUNT, not its colour.** A stale
  worktree, a sweep killed mid-run (its `finally` skipped), a suite already failing under `-x`, and
  **zsh not word-splitting an unquoted `$var`** (zero tests collected, `no tests ran`) all read as
  kills. `197 passed` and `no tests ran` are both non-red. If the baseline is not green, deselect
  the failures or drop `-x`.
- **Compute and write a derived value (digest, count, size) inside one Python process**, never
  through a shell variable (→ references/measurement-records.md §"A re-pin through a shell
  variable").
- **A fixture writes only inside its own `TemporaryDirectory`**: keep an escaping path inside it
  (traverse back in) and assert the landing path resolves under it.
- **A hand mutation is mutate, run and restore in ONE Bash call, with a `cmp` against the backup
  after the restore**; say so in a reviewer's launch prompt.
- **Never revert a mutation with `git checkout -- <file>`**: it deletes uncommitted work, and on an
  untracked file it is a silent no-op. Use a worktree or a `cp` backup, and never `cp` out of a
  worktree you mutated without checking it is clean. `--keep` leaves worktrees registered;
  `git worktree remove <path>` unregisters one (`prune` does not while the directory exists).
  **Do not use `git stash`** to set up a comparison: on a clean tree it is a silent no-op and the
  later `pop` takes someone else's entry.

### Tests spinning in neutral

Mutation checking cannot see a test that passes for another reason. Countermeasures (episodes:
references/mutation-testing.md §"Tests spinning in neutral" and the sections after it):

- **Run one mutation that deletes a whole mechanism** (pass-through `return`, constant condition).
- **Your own mutation list carries your blind spots** — reviewers build their own; do not hand
  yours over.
- **Doubt once why a test passed**: until every other path in the fixture that could produce the
  expected outcome is removed, it does not pin its name.
- **A negative assertion is green when the detector breaks — self-test the detector.**
- **When a mutant dies, read why**: a kill from a setup error is worth as much as green.
- **A scripted driver that repeats its last result turns a lost budget into a HANG**; give every
  scripted driver a launch bound past its script that RAISES (`MAX_SPAWNS_PAST_SCRIPT`). Trigger:
  `procs[min(i, len(procs) - 1)]` in a retry-loop fixture.
- **A witness for an ABSENCE assertion mutates the WRITER**; ask whether the mutation would also
  redden an assertion about something the unit cannot produce.
- **When you rewrite a test, diff what the old version observed.**
- **A test that reproduces the wiring does not observe it** — grep the body for the functions the
  docstring claims to drive.
- **A row NAMED for a path ASSERTS it took that path**; trigger: a helper default standing in for
  the thing the row is about.
- **A CLASS docstring goes stale by ADDITION** — re-read it when you append a row.
- **A test can pass because of the suite's own environment** (a `conftest.py` redirect): run the new
  classes under pytest and under `env -u <VAR> python3 -m unittest <dotted.path>` and diff (the
  conftest-guard witnesses fail under plain unittest by design). Fix it by building the relationship
  in the fixture. For a relationship with the HOST, vary every property the assertions name.
- **A mechanism that guards the HARNESS is witnessed from a subprocess outside the runner.**
- **A rule whose answer on this tree is "nothing"** is driven from a module on synthetic input where
  the answer is not nothing, in both directions.
- **When a comment JUSTIFIES a rule, mutate the property the justification names.**
- **Kill enumerations one element at a time** (regex alternatives, keyword tables).
- **Probes generated FROM a constant give set identity, not a family that can distinguish
  anything** (`spec2science-review-loop`'s "A family's conclusion reported" sign carries the checks).
- **One test per occurrence of a rule**; the sharpest trigger is a TWIN — list the pair and your
  witnesses for each.
- **A guard that tests a TYPE needs a family that STRADDLES the type test, asserted in the test
  body** (loop the members through `iter()`, require both a `TypeError` and a success).
- **A property asserted on a COMPLETE fixture is invisible** — one row per input that REMOVES it and
  requires the failure to name it, plus a set-identity row against the contract table.
- **A witness built at flags where the defect does not show pins nothing**; for a fix whose reason
  names an optimisation, compiler or flag, build under every flag set the host uses and leave the
  wrong answer available.
- **A THRESHOLD (cap, clip, `[:n]`, `MAX_`) needs a fixture on its far side, asserted in the test
  body** (`assertGreater(len(probe), 110)`).
- **Check a hand-built fixture's construct against the real corpus** before writing the witness.
- **`copy.deepcopy` what a fixture BUILDER returns before editing it**, and say so in a reviewer
  prompt that names a builder.
- **For stateful code, match the fixture to the state's lifetime**, and include one level of
  syntactic nesting.

## The suite and the CI-shape run

```bash
python3 -m pytest tools/tests -q -p no:randomly -n <workers> > <scratch>/suite.txt 2>&1; echo rc=$?; tail -1 <scratch>/suite.txt
```

- **The default suite excludes the `e2e` tier** (`docs/DEVELOPMENT.md` §Test suite budget). Add
  `--e2e -m e2e` once before handing over a change to the conductor, the orchestration runtime,
  the leaf launch, or harness / driver rendering, and label its pull request `e2e`.
- **Keep the default suite inside its budget** (about 5 minutes at `-n 4`): read
  `--durations=20` when you add tests, and move or rewrite a new test that takes seconds.
- **Run the WHOLE suite after every commit of the loop, a comment-only one included.** Prose has
  readers besides the file you touched: a derivation transformation tuple
  (`tools/tests/test_derivation_transformation_drift.py`) and the prompt-contract pins
  (`tools/tests/test_leaf_prompt_contract_drift.py`) move on any byte, and the backend-boundary token
  ratchet counts tokens in comments (→ references/measurement-records.md §"Episodes moved from
  SKILL.md").
- **A re-pin script makes both drift files green by construction.** After the last re-pin read
  `git diff origin/main...HEAD -U0` on the two pin files: every line is an ADDITION, except a shipped
  version re-pinned on purpose, whose old digest reappears as a `<version>@<main sha>` entry
  (→ references/measurement-records.md §"A re-pin script and the audit it needs").
- **Never gate on a pipeline**: `pytest … | tail -1 && git commit` commits on `tail`'s 0. Redirect
  to a file, read `$?`, then read the file (`setopt pipefail` works but is invisible in the
  command).
- **Read the SKIP count, not only the failures.** The report check
  (`python3 -m tools.tests.skip_probes <report>`) accepts only the probe skips
  `tools/tests/skip_probes.py` `DEPENDENCIES` names, and only where the tool is absent; with every
  `DEPENDENCIES` tool installed the expected count is 0. Run `-rs`; put a skipped row's tool on PATH or name it in the record as
  unrun — a branch touching a path a skipped row covers is not verified by a green summary.
- **A row behind a host tool uses `skip_probes.skip_unless_installed`**, never a bare `skipUnless`
  (issue #589 PR-1b: 37 rows CI refused).
- **Before the push, run the CI-shape suite**:
  `python3 .claude/skills/spec2science-verification/scripts/ci_shape_suite.py [--jobs N] [--e2e] [--keep]`
  from the checkout root. It hides the `DEPENDENCIES` executables, empties `HOME`, refuses a report
  whose test count differs from a pristine collection or carries a failure / error, and runs the
  report check; exit 0 means all of that held, 2 means setup failed. It runs 24 workers (`--jobs 4`
  is CI's, `--jobs 0` serial); every other host difference is inherited, so green means "green
  without those dependencies and that home", not "green in CI". Prefer it to a hand-built PATH.
- **Read a CI result from a fresh `gh pr view --json statusCheckRollup`**; `gh run watch
  --exit-status` returned 0 on a failed run (gh 2.4.0).
- **Before you diagnose a defect, run the FILE covering the mechanism on `origin/main`** in a
  worktree and read the failure NAMES: failures your branch turns green are evidence for the
  diagnosis (say so), failures it does not touch are the baseline to name.
- **Compare the DELTA against `origin/main`, not absolute values; measure in a `git worktree`,
  never a `git archive` export** (rows that call `git` fail outside a checkout).
- **The count rots: re-measure before handing anything over, and put the baseline in the reviewer
  prose** — a stale count is taken for the baseline and hides a real failure.
- **A scratch root must not be a path the suite asserts about** (never point `TMPDIR` at a guarded
  path), and **never run two suites at once in one checkout**: they share literal `/tmp` paths.
- **Start a suite in the foreground or with the tool's background option, never with a shell `&`**:
  the child ignores SIGINT, and two rows of `test_run_configuration.py` fail whatever the change.
- **A timing-budget row failing alone is not evidence of a defect** — compare against `origin/main`.
- After any `-n` run, `git status --porcelain`.

## Gate and refactor diffs

- **Whenever you change a gate, diff its verdicts over the real corpus before and after** — the
  single most effective check here. Run the SAME scanner on both sides: feed it on stdin into a
  fresh `mktemp -d` worktree of the base (`git worktree add … || exit 1`, a `trap` that removes it).
  Report which violation in which file moved, at subroutine granularity, not counts; record the
  harness, because absolute numbers depend on it. Measure the fail-closed direction the same way.
  A reused worktree path or `git stash` gives an empty diff silently
  (→ references/procedures.md §Whole-tree diff).
- **When a refactor extracts a helper, diff the functions by AST** (`ast.unparse` per function,
  docstrings stripped) against the commit BEFORE the refactor; run it over the test file too. A
  green suite proves nothing for an extraction (PR #107). It says what changed; mutation still says
  whether anything notices (→ references/procedures.md §Extraction diff).
- **ruff: compare per file against an `origin/main` worktree, both sides guarded for an absent
  file** (ruff reports `E902` + `Found 1 error.` for a missing path). Retake the baseline when the
  file set grows. `tail -1` is a summary, not a verdict. **Assert a filter you write selected rows
  on at least one side**, ask for `--output-format concise`, and get a NUMBER from
  `ruff check --statistics`, never a counter of your own (→ references/procedures.md §ruff).
- **Before you DELETE a mechanism as never reached, name the trace one run leaves** (the `emit()`
  literal at the call site, the file, the field); where it leaves none, the claim is "no in-tree
  caller". Read whole command lines in hook logs, resolve who called it, state each artifact's
  coverage window, and enumerate with `find` / `os.walk`, not `grep` (shadowed by `ugrep
  --ignore-files` in an agent session; `type grep`). This is the evidence half of
  `spec2science-enforcement-change` rule 1-b (→ references/procedures.md §Establishing that a mechanism was never reached).
- **Tidying tangled history without `rebase -i`** (unpushed history only; never rewrite pushed or
  built-on history — `spec2science-review-loop` §"Review target and commit granularity"): safety ref and tree fingerprint first,
  `git reset --mixed origin/main`, stage per item (re-read `@@` lines before each partial patch),
  and require `git diff backup-pre-tidy HEAD` empty; run the suite on every new commit
  (→ references/procedures.md §Tidying tangled commit history).

## Prose and documents

- **After changing a rule, sweep the prose that cites it as grounds** — docstrings, comments,
  emitted messages (`violations.append` / `raise`), phase docs, skills, `TODO.md`. **Run two or
  three match expressions built from different words of the rule, and stop when they agree**; say
  which expressions you ran (→ references/procedures.md §Sweeping the prose).
- **Re-measure a value you wrote as grounds after the change.**
- **Doc size ceilings**: check the doc is in `ChildContextDocSizeTests._CEILINGS`
  (`tools/tests/test_orchestration_runtime.py`) before relying on
  `pytest … -k child_context_docs`. Cut redundancy rather than raise a ceiling. A shortening change
  cannot fail a maximum, so print the headroom from the table with the snippet; do not read a list
  from a document (→ references/procedures.md §Doc size ceilings).
- **The backend-boundary token ratchet** reads whole files, comments included
  (`python3 -m tools.tests.test_backend_boundary --check-baseline`). A neutral-role citation →
  `--write-baseline` and say so; a genuine addition → withdraw it; never rename an identifier to get
  under the counter. Pin what the rule MEANS, not a run's file list. A ratchet failure is a false
  kill in a mutation sweep: deselect `TokenRatchetTests` when mutants delete identifiers
  (→ references/procedures.md §The backend-boundary token ratchet).
- **Resolve every test name you write against `grep -n "def test_"`, and every cited path with
  `git ls-files --error-unmatch`**, before committing it.
- **When a document is GENERATED, correct the generator**, regenerate and diff; an empty diff
  proves the edit lives where the next render reads it.
- **A corrected sentence must pass the check the wrong one failed** — resolve the new key, compute
  the new count, drive the named function.

## Recording a measurement

- **Do not type measured values by hand; generate them from the artifact you measured**, run and
  diffed. Leave no path where a human transcribes; "re-measure at the end" fails once a review loop
  starts, because every fix commit moves the end.
- **Write every measurement as a HISTORICAL RECORD naming the commit** ("at `7c6d187`: 17 hunks,
  10 killed …"), and **name the checkout** it ran in.
- **A REBASE invalidates the figures and SHAs in rebased messages**: re-measure after the final
  rebase, or write the figure as measured at a named pre-rebase SHA.
- **State the PROPERTY the count stands for beside it** ("every behavioural hunk is pinned").
- **A count needs its unit and method**: diff context width, command, exclusions — or write the
  property instead and check it. Saying a number "was right when written" stops nothing.
- **One write per edit, verified by re-reading the file after the write; never an assertion for
  edit N+1 between edit N and its write.** The trigger is MORE THAN ONE EDIT IN ONE SCRIPT, prose
  included.
- **Verify a substitution RAN**: assert no `{PLACEHOLDER}` survives before you commit.
- **Read a failure out of a sectioned log as `(header, error)` pairs** produced by one loop; quote
  from the pairs, never from the scroll.
- **Before DERIVING a threshold, enumerate the comparable runs and state the population**; with a
  population of one, call it a bound, not a requirement.
- **A published instrument and its number are one record**: republish both when either changes,
  or stamp the instrument "run at `<sha>`".
- **Check every SHA you type resolves** (`git cat-file -e` on each commit-length hex token) before
  publishing.
- **Re-measure at the commit you NAME, not at HEAD**; for per-commit figures, one worktree per
  revision. **Never write a reviewer's measurement, or an agent branch's suite count, as your own**
  without re-running it; record a wrong correction as wrong rather than deleting it.
- **Run the verification set with nothing else in flight and say so beside the number**; treat an
  implausibly large finding as a suspected bad measurement first. A row that writes a checked-in
  path and restores it in a `finally` is invisible to `git status` and visible to every concurrent
  reader — patch the path the code resolves instead.
- **One environment per row, every figure taken after the last edit**: a compiler probe (`.mod` /
  `.smod`), a build cache or `ruff`'s cache is state beside the input — one fresh directory per
  shape, and no cleanup between two numbers of one row.
- **Read `git show --stat` before believing a commit holds what you staged**; give worktree paths
  absolutely (`git -C <repo> worktree add <rel>` lands inside the checkout).
- **An instrument you commit needs a machine-readable PASS / FAIL, its own test, and an error that
  fails whatever the row expected.**
- The episodes behind each rule: references/measurement-records.md and
  references/procedures.md §"Verification steps that silently do not run".

## Other procedures

- **End to end through the build-runtime library**: import the entry point from the checkout root
  (`from tools.build_runtime import tool_run_syntax_check`); a refusal is a `ValueError`. A direct
  call is unconfined — pass the `render_host_run_sandbox_prefix` head to reproduce what a production
  build can reach (→ references/procedures.md §End to end).
- **What an LLM CLI actually sends (unbilled)**: point `ANTHROPIC_BASE_URL` at a local capture
  server and read the request; always mix in a control, match the leaf kind to production, pass
  `--debug-file`, keep cwd and `CLAUDE_CONFIG_DIR` in scratch, and **launch the CLI by hand, never
  through the conductor** (it strips `ANTHROPIC_BASE_URL` and would bill the real API)
  (→ references/procedures.md §What an LLM CLI actually does).
- **A CPU-time budget is a machine fact**: justify a speed bound by a BRACKET with both ends
  measured (above every observed figure, below the smallest regression caught), pin that a
  calibrator RESPONDS to a larger workload, and make the failure message say what a unit is
  (→ references/procedures.md §A CPU-time budget is still a machine fact).
- **Maintaining this skill**: when a verification step was missing, a command went stale, or the
  mutation check gave a false result, tell the user; put the rule here and the episode in
  `references/`.

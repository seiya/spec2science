# Round conduct: the episodes behind the rules

Moved out of `SKILL.md` verbatim (2026-08-25) so the skill body carries the rules and this file
carries the evidence. Open it when a rule in `SKILL.md` §"Review target and commit granularity"
or §"Running a round" does not obviously apply, or when you want to
know what it cost.

## Episode labels (`L118`, `L128`, `L174`, `TODO:269`, `TODO:414`, `L200`)

Moved from `SKILL.md` (2026-12-18).

guessing. `L128` / `L174` name entries of `TODO.md` by the line they sat on when the work
happened, and `TODO:269` / `TODO:414` name two more the same way (as does `L118` in the sibling
skill). **Those entries are no longer in `TODO.md`**: issue #181 moved every finished entry to a
comment on the issue or pull request it belongs to, so the label is a name for an episode and
nothing resolves it in the file. Resolve a label at the merge base of the pull request that used it — `git show <pr merge>^:TODO.md | sed -n '<n>p'`,
and find that merge with `git log --oneline --merges --ancestry-path <the commit that did the work>..origin/main | tail -2`
when the label carries no pull request number, which is the case for `L118`, `L128` and `L174`. That is how these were checked: `L118` is [the duplicate `_split_top_level_commas`](https://github.com/seiya/spec2science/issues/181#issuecomment-5559628555),
`L128` [the `&`-continuation blindness](https://github.com/seiya/spec2science/issues/181#issuecomment-5559628999),
`L174` [the tree-sitter front-end swap](https://github.com/seiya/spec2science/issues/181#issuecomment-5559629951),
`TODO:269` [the `STALE_DEPENDENCY_IR_MARKER` exit-code work](https://github.com/seiya/spec2science/pull/88#issuecomment-5560285483) (the marker, its type, the exit code and the conductor's arms were removed in issue #643 PR-5)
and `TODO:414` [the development-documentation branch](https://github.com/seiya/spec2science/pull/90#issuecomment-5559633234).
`L200`, which `PR #57`'s title names, is [the `agent_role` work](https://github.com/seiya/spec2science/pull/57#issuecomment-5559631060).

## Commit granularity, and staging the PRs

**The target is `git diff origin/main...HEAD`** (everything the branch has stacked on main).
Show only the most recent commit and you miss the defects the previous round's fix introduced —
in practice **most findings sat inside the previous round's fix**.

**Confirm the working tree matches the commits before handing it over** (`git status
--porcelain` empty). Leave uncommitted changes and the diff the reviewer reads is not the
thing.

**One commit per finding is the default.** Three reasons:

- the mutation check works as-is with `--range HEAD~1..HEAD`
- which fix answers which finding stays traceable afterwards (put the gist of the finding in
  the commit message)
- the next round can be told to look hardest at the files you just fixed

Not committing separately is allowed when you judge it better (several findings in one place
where splitting is unnatural, an experimental check, something you expect to revert
immediately). When you do that, **say in one line why you are not splitting**.

**If you fold a whole round into one commit, the message must describe everything in it.** In
PR #67 I judged splitting unnatural, ran `git add -A`, and wrote a message covering only the
first two fixes — **saying nothing about the other six in the same commit**. That is a defect on
the "false evidence" side (the message disagrees with the artifact), and I caught it myself
rather than a reviewer. Once you decide to fold, **read `git show --stat` before writing the
message**.

**And the cost is a ROUND, not a record (issue #142, 2026-09-03).** The rule above was written from
PR #67, where the omission was pure book-keeping. Issue #142 showed the other half. The branch's
first commit added a scope rule to a leaf prompt template and, in the same commit, restated it in
`docs/workflow/phases/phase_02_generate.md` — a document the agentic verify leaf's SKILL names in
its closed list of canonical judgment-rule sources. The message described the code and the
template and never mentioned the four documents in its own `--stat`. Round 1's reviewers read the
message, attacked the template, and found the rule was unbounded; the fix went into the template.
Round 2 then had to rediscover the identical defect in the document, where it was still live on the
other transport, and it was reported as a fresh `leaf shortcut`. **A file the message omits is a
file the round does not attack** — so the omission did not merely misdescribe the commit, it bought
a second round at the price of the first. The afterthought edits are the dangerous ones precisely
because they are where a rule gets COPIED.

**The narrower trigger, measured on issue #169: one file edited for TWO findings in one round.**
Twice in that loop the message was wrong, both times while splitting one commit per finding — so
the folded-commit framing above never fired. The mechanism is dull, and both instances are
checkable at the commits named. Round 2: `tools/tests/test_pure_leaf_producer.py` carried the
repair-lift rows AND the tamper gate's fail-closed-default row (that gate, the `post_generate`
re-check of the bundle, was removed in issue #643 PR-4); `git add` on that path put both
in `6531bc1`, whose message describes only the first, while `6439198`'s message claims the second
(`git show 6531bc1 -- tools/tests/test_pure_leaf_producer.py | grep -c shapeless_node` -> 1).
Round 3, wider: `test_pure_leaf_verify.py`, `tools/workflow_conductor.py` and
`test_pure_leaf_producer.py` each carried work for the round's blocker AND for a separate
finding, so `21d2303` absorbed all three and `107d946` describes them (`git show 21d2303 --
tools/workflow_conductor.py | grep -c "no CodegenBundle shape"` -> 2). Both commits were
individually coherent, both suites green, and the only reader who would ever notice is one going
to look for a specific witness — which is exactly the reader a review loop writes commit messages
for.

Two consequences worth separating. The mechanical one: **the guard belongs before `git add`, not
before the message** — `git add -p` for a file two findings touched, or commit in the order the
file was edited. The recovery one: once it is committed, **do not rewrite history to tidy it**.
Both instances were recorded in the following commit instead, which is right; but the first
recovery cited a SHA from an amended commit, and a dangling pre-amend SHA resolves in the local
repository and in no clone — so a reader sent there finds nothing. Cite the commit that is on the
branch, and check it with `git merge-base --is-ancestor <sha> HEAD` before writing it down.

**`git commit --amend` for a message-only fix requires an empty index** (or pass `--only`).
`--amend` silently absorbs whatever is staged. In PR #58 an `--amend` meant to fix one false
sentence swallowed a file replacement that happened to be staged, leaving **a commit that
claims work `git log -S` cannot find**. I did not notice until a reviewer raised it as high. If
it is unpushed you can fix it by squashing — and say in the message that you did.

## If the plan staged the PRs, close each stage before starting the next

**Implement stage A → review → fix → merge → then implement stage B.** Do not implement both
and split the history into two afterwards. The review target is `origin/main...HEAD` = **the
whole stack**, so splitting later **misaligns the review unit from the PR unit**.

L174 (2026-08-14) did exactly this: the plan said "PR A = swap the front end (semantics
unchanged), PR B =
visibility (moves verdicts)", and I implemented A and B back to back, split them with `git
branch` + `git reset --hard`, then ran four rounds against the whole stack. **Most defects the
review found were in A's code** — a recursion crash, a forgeable classification channel, a
label-induced over-refusal and a silently renamed grammar, none of which a
"semantics-preserving swap" is supposed to be able to produce — **and every fix commit landed on
B**, so PR A's tip was
"A before review" and **merging it alone would have put the unfixed state on main**. I
closed PR A and folded the stack back into one; the point of staging was gone.

**The judgment**: staging exists so that "a semantics-preserving swap" and "a change that moves
meaning" can be read and reverted separately, so **the moment stage A is not correct on its own,
that purpose is lost**. Recovery is (1) fold into one, (2) move A's fixes forward onto A and
rebase, or (3) merge the stack in order. (2) needs history rebuilt and re-measurement on both
branches, so **keeping the order from the start is always cheaper**.

Merge stage A before starting stage B and stage B's review target is automatically stage B
alone (`origin/main...HEAD` equals stage B's diff). That is the shape the staging was for.


## What each launch-prompt clause cost before it was a clause

`SKILL.md` §"Running a round" lists the clauses; these are the incidents that put them there.

- **"Do not edit until both results are in"**: in PR #53 one reviewer ran for **78 minutes** and I
  broke the rule twice waiting. That is why the rule is absorbed into the launch prompt as "HEAD
  may advance while you run" rather than kept as a prohibition on myself — and the one report that
  re-verified against current HEAD unprompted was **the most useful of that round**.
- **"Do not modify the checkout"**: one agent left the working tree mutated and **invalidated
  another review's results**, which were running against what it had changed.
- **"Create your own scratchpad subdirectory"**: one agent wrote a file with the same name as mine,
  `mutate.py`, and broke the harness mid-run. It recurred twice while this very branch was under
  review, and the second shape is the one the clause did not cover: **two reviewers were given the
  same round directory**, and one's cleanup deleted the other's scratch out from under its running
  pytest, which then died in `os.chdir`. Naming a shared round root is not naming a private one —
  ask for a PID-unique subdirectory, and for deletion of that subdirectory only.
- **"Say where a worktree may be created"**: a reviewer's `git worktree add` with a relative path
  under `-C <repo>` landed the worktree INSIDE the checkout. It was removed, but before that it was
  picked up by a third reviewer's run as a spurious test failure, and the cleanup also pruned a
  stale entry belonging to someone else. Absolute paths under the agent's own scratch dir, and
  `git worktree remove` when done.
- **"If the reported HEAD is a hash you do not recognize"**: on L174 a reviewer reported `d24a7bb`,
  which was not my commit — the user had committed to the same branch. Concurrency, not staleness;
  read it and judge whether it collides with your scope.

## Process and shared-resource discipline (orphan waits, /tmp, pkill)

- **Spell out the process and shared-resource rules.** FOUR accidents happened for real, each
  spilling into other sessions: an unscoped `pkill -f "pytest tools/tests/"` took out my run and
  another session's; a `until ! kill -0 $(pgrep -f "pytest tools/tests")` wait **matched its own
  cmdline** and left four orphans spinning for 45 minutes; agents left 4.6GB in `/tmp` and 14.7GB in
  `~/.cache`, and the next reviewer hit `0 bytes free`. So the prompt says: no unscoped `pkill`;
  **create only waits whose exit condition can be satisfied, and no background polling**; `/tmp` is
  a shared tmpfs, delete the trees you create.
  - **The fourth, and the one that produced a hook (issue #112's review, 2026-08-28).** A review
    subagent polled a background job with ONE `Bash` call per poll, each leaving a shell and a
    waiting child behind. After ~36 minutes there were **144** of them and the agent had produced
    no report; the OPERATOR noticed before the session did. Killing the agent reaped every
    process, so no `pkill` was needed — worth knowing, because they were children of live
    wrappers rather than true orphans, and `TaskStop` is the first thing to try. Three details
    make this one different from the three above:
    - **It was not a loop, so no loop-detector would have seen it.** One wait per tool call.
    - **It was a bypass of the harness's own block on a foreground wait.** The harness refuses
      that wait in the foreground; the wrapper is what waits, so the letter of the rule was kept
      while its purpose was not. Prefixing with `command` does the same to a shell function.
    - **The prompt forbade background polling, in those words.** That is the fourth data point
      for "handing over the rules is not enough", and what justified moving the rule into the DEV
      hook (`tools/hooks/dev_session_hygiene.py`, added 2026-08-28) rather than rewording the prompt
      again. (An earlier version of this line credited PR #118 — that is the issue-112 PR whose
      REVIEW produced the incident, and it contains no hook; a reader following the citation
      would have found nothing.)
      The hook refuses the wait only when a DURATION follows it, in command position; the bare
      word is not matched, so `pkill -f`, `grep` and `ps | grep` over it — the commands you run
      while CLEANING UP after this accident — still work. That carve-out is the point: a rule
      that blocks its own cleanup gets turned off. It keeps the same known over-refusal
      `operator_safety.py` recorded (that module was deleted in issue #643 PR-4; the over-refusal
      is stated now in `dev_session_hygiene.py`'s own docstring), and demonstrated it immediately by refusing two commands of
      the very commit that introduced it.
    - What replaced the prompt wording is in `SKILL.md` §Running a round: forbid the MECHANISM by
      name, require the foreground with a bounded `timeout`, forbid running the whole suite in
      one command, and say what to do when the work does not fit. Over the two rounds after the
      change: zero orphans, and both reviewers that cut their sweeps still found real defects.
    - **PROVENANCE, because an episode in a skill is read as evidence and this one leaves no
      artifact.** The count, the elapsed time, the observed spelling, "the prompt said it in
      those words", "stopping the agent reaped every process", and the zero-orphan result after
      the change are all OPERATOR OBSERVATIONS of one session's process table. Nothing in the
      repository or in `git` records them, and a reviewer checking this file said so plainly
      rather than accounting for them. Treat the SHAPE as the durable part — a wait per tool
      call, invisible to a loop-detector, bypassing the harness's own block, with the rule
      already in the prompt — and the numbers as one report. What IS re-checkable is the hook:
      `tools/hooks/dev_session_hygiene.py` and its rows in `tools/tests/test_hooks_dev_cli.py`.
  - **Handing over the rules is not enough. At the end of the round, check for orphans and kill
    them by PID.** All four were written explicitly in the prompt and broken anyway, in the shape
    this skill gives as its example (`until ! pgrep -f mut5.py` matching its own zsh command line).
    Pick them up with `ps -eo pid,ppid,etimes,args | grep -E "sleep|until|pgrep"` and `kill` by PID
    — `pkill -f` re-enacts the first accident. **Before killing anything, confirm no process doing
    real work is alive at the same time**: the orphan and the work it was waiting for look alike.
    The author is not exempt: on issue #405, after a hand mutation left a `tail -f /dev/null`
    descendant alive, I ran `pkill -f "tail -f /dev/null" -u $USER -n` in the same command as the
    `ps` that checked for it. The newest process whose arguments carry that pattern is the zsh
    running the command, so the kill targeted the session's own shell; nothing visible broke, and
    the stray `tail` had in fact already exited. Matching on `comm` (`awk '$2=="tail"'`) instead
    of on `args` is what removes the self-match
  - **The symptom disguises itself as "the subagent is running and never returns".** I once waited
    on the precedent that long runs happen, when there was no work to wait for. When `ListAgents`
    shows running, suspect that agent's child processes
  - **This trap catches me too.** On the issue #63 PR I forbade the shape to three reviewers,
    killed the one that broke it, and ran four of my own waits in the same shape for 5.7 hours
    (`until ! pgrep -f "mutation_check.py"` matching itself; the real run had finished hours
    earlier). The user noticed. My end-of-round check was `ListAgents` only — **I never looked at
    my own background shells**
  - **A wait must not carry the name of what it waits for in its own command line.** Safe forms:
    (a) for work the harness tracks, **do not poll — the completion notification arrives**, (b)
    **wait on the PID** (`while kill -0 <pid> 2>/dev/null; do sleep N; done`), (c) split the
    matching string. **The end-of-round check is `ListAgents` and `ps`, both**
  - **Evaluate the exit condition ONCE, by hand, before you leave a wait running.** "Can be
    satisfied" is not a property you can see by reading — twice on PR #81 I wrote a
    condition that was false for every possible input, the second being
    `until grep -qE "…" a.txt b.txt | grep -c . | grep -q 2`: `-q` prints nothing, so the count is
    always `0` and no suite result could ever end it. It also survives the thing it waits for:
    the other one watched an output file whose producer I had killed, so it polled a
    permanently empty file. Run the condition once and look at the exit status; if it is already the
    value that ends the loop, the loop is pointless, and if it cannot reach that value it is an
    orphan you have not noticed yet
  - **Two things make the end-of-round `ps` check actually fire.** (i) it is a reconciliation, not
    a memory: keep the PID of every wait you start and match the list, because "did I leave one
    running" is exactly the question a tired reviewer answers wrong; (ii) **a backgrounded wait
    returns immediately** — you get a task id, not a pause — so a turn that launches one and then
    keeps working has NOT waited, and the loop is still out there. On PR #81 I noticed
    that mid-session, said so, and still left two behind for the user to find

## A reviewer's blind sweep and the parent that waited on it (issue #582, PR #583, 2026-11-02)

A round 2 reviewer generated a mutant script and started it in the background at 19:17, then ended its turn at 19:23 with "waiting for the sweep" and no findings. I told the operator I was waiting for its report and did not look at the job. The operator asked what was taking so long at about 20:43.

The script had lost the quoting of a `-k "a or b"` selection: `or: command not found` on its first lines, and pytest ran the whole suite serially with no selection. Each mutant ran into its 500 s timeout at about 60%, so every line read `rc=124`: nothing measured. A notification reporting the agent completed changed nothing, because it carried only the promise to wait.

The output answered this in the first ten minutes. Once the job was killed and the reviewer told to report in the foreground, the report arrived soon after with a new major finding. Stopping the job also cost another of this file's accidents: `pkill -f` with the pattern in its own command line killed my own shell (exit 144) before it restored the mutated file, and a separate command had to restore it.

## A reviewer's restore landed in the primary checkout (issue #178, PR #221, 2026-09-15)

A round-2 mechanical-recomputation reviewer (sonnet, checklist-driven) was told, in its prompt:
work in a worktree under your own scratch directory; `cp` a backup before mutating and restore
from it; never `git checkout -- <file>`; finish with `git -C <primary> status --porcelain` empty.
It reproduced a commit's mutant claim by mutating in one Bash call, running the tests in a second
and restoring in a third. Between calls the worktree file no longer carried the mutation (its own
account; cause not established), and its later `cp backup → target` used a target under the
PRIMARY checkout, so the primary now held a mutated production module. Its final `git status`
check was red, it "fixed" that with `git checkout -- tools/orchestration_runtime.py` in the
primary checkout, and it reported the incident in full — which is the only reason it is known.

What held and what did not:

- **Held**: every edit on the branch was committed before the round launched (the round-0 rule
  "commit the tests before the sweep" and the hand-over rule "working tree matches the commits"),
  so the `git checkout --` destroyed nothing; and the end-of-round `git status --porcelain` clause
  detected it. The author's re-check (`git status`, `git diff HEAD --stat`, `git log -1`)
  confirmed a clean tree at the expected commit before the next round
- **Did not hold**: "cp a backup first and restore from it" permits the split into three Bash
  calls, and a three-call sequence is one where the second and third can address a different
  path than the first. The instruction the reviewer wrote for itself afterwards is the one the
  prompt should have carried: **one Bash call — backup, mutate, run, restore, `cmp` — and the
  restore target is the worktree path, spelled absolutely.** The author's own round-0 mutant
  harness did exactly that (`try/finally` with the restore and an equality assertion inside one
  script) and never failed; the reviewer's prompt described the rule and not the shape

Follow-through: the author's end-of-round check must include `git diff HEAD --stat` as well as
`git status --porcelain` — a reviewer that has ALREADY reverted its accident leaves the status
clean, and only the reviewer's honesty surfaces it. Make the reviewer's report carry the checkout
state it found at its final check, not just the state it left.

## When the round's reviewers cannot launch at all (issue #149, 2026-09-03)

Round 2 of issue #149 was launched as the usual two up-model axes. Both died to HTTP 500 / 529.
Relaunched, both died again; two further attempts at the security axis died too, the second
carrying an explicit "if you hit a transient error, continue from where you are" clause, and so
did round 3's blank-slate launch. **Seven consecutive up-model launches across two rounds, and the
transcripts show no tool calls at all** — the failure lands before the agent's first command, so
nothing was reviewed and nothing was learned. Round 1's three launches, hours earlier, had all
succeeded, so this is a window rather than a property of the prompt.

Three things this makes clear, none of which was written down:

- **Read the transcript, not the status.** A launch that failed and a launch that returned nothing
  look the same in a summary line. The distinction that matters is whether any tool ran; if none
  did, the round is not spent, and relaunching is not a second round.
- **The recovery is not free, and the two options differ in what they buy.** Converting the axis
  into an ENUMERATED CHECKLIST of named mutations makes it verifiable work, which is exactly the
  line the sonnet delegation is drawn on, so it can be delegated and it will be run properly. What
  it cannot do is find the attack you did not think of: the list is the author's, so the round
  measures the author's imagination with someone else's hands. Running the axis YOURSELF is worse
  on independence and better on nothing.
- **Say which happened.** Round 2 shipped with its security axis run by the author, stated in the
  commit message and in the PR body as advancing neither stopping condition. Round 3 recovered a
  delegated blank-slate attack axis (seventeen enumerated mutations plus five over-refusal probes,
  no holes) and a disclosure axis (one real record defect, found by nothing else). Writing "round 2 was clean" would have
  been false in a way no later reader could detect.

The budget question this leaves open: a round that could not launch is not a round, so it does not
count against round 0 plus three — but the wall-clock and the token cost were spent anyway, and
the decision to keep paying for retries belongs to the user once the second one fails.

## A reviewer stopped by the safety classifier (issue #293 PR-2, PR #301, 2026-09-26)

Round 2's security axis was launched with the usual brief — "security-bypass / fail-open", "attack
the new status channel: can the command get a status line into the script's stdout, suppress one".
It read the commit log and the module (three tool calls) and handed back "a safety classifier
stopped my response partway through; no findings". A reworded retry ("evidence integrity and
failure classification", "construct counterexamples where the recorded result differs from what the
command did", with the two already-known findings excluded) got as far as five tool calls and was
stopped the same way. Both hand-backs looked like ordinary reports; only their own text, and the
absence of any test run in them, said nothing had been reviewed.

The round's security axis was then run by the author as a checklist (a 48-mutant sweep plus the
status-channel attack shapes as test rows) and recorded as advancing no stopping condition.

Rounds 4 and 5 launched the same axis as "review for record correctness and failure
classification", listing questions about what the recorded result says versus what happened, and
describing the runner as "code produced by an LLM step; what it writes, prints or leaves running is
an input to check". Both ran to completion (30-40 tool calls, real sshd, mutation sweeps) and each
found a blocker the other axis also needed: a job script bash re-reads from a file the runner can
rewrite, and a shipped control file the runner can rewrite before the quality check runs it. The
subject matter did not change between the stopped and the completed launches; the framing did —
from what an adversary can do to what the record must satisfy.

## An agent that notifies twice (issue #177, PR #213, 2026-09-11)

*(A second shape, issue #250 PR #253, 2026-09-18: the SAME report delivered two to four times
per agent while `ListAgents` showed the agent running throughout. The harness note on each
notification said "this agent stopped with background work of its own still running … the
result may be interim"; the agents' own reports ended with "worktrees removed, scratch
deleted", and `git worktree list` showed six registered worktrees with a full-suite pytest live
in one. Nothing was lost — the reports were identical across deliveries — but the round's
hygiene had to be done by the author: `TaskStop` each agent, `git worktree remove --force`,
`rm -rf` the scratch, `ps` for stragglers. The sonnet axis, stopped the same way, then
delivered ONE more report through `SendMessage` (its real final one, consistent with the
earlier ones). The rule in SKILL.md — stable across deliveries, then stop and clean — is what
this cost: three rounds of waiting on agents that had already said everything.)*

Round 2's correctness axis returned **two** completion notifications. They were not a resend.

- The first was measured at `e3ab79f7` and led with an over-refusal it called high: after a
  second Generate attempt, the latest source bound to the current ir_id is `src_…_002` while
  the binary was built from `src_…_001`, so the new completion vouch refuses with
  `binary_not_bound` a run that `origin/main` would have passed. It carried a reproduction.
- The second was measured at `933ef740` (HEAD had advanced by one commit while it ran) and
  opened with *"I could not find an over-refusal that wedges a real run"*. The
  `binary_not_bound` finding appears nowhere in it — not as fixed, not as retracted, not under
  `route not established`.

Nothing in the pair says whether the later report dropped the finding deliberately, re-checked
it and found it wrong, or simply did not carry it forward. **The silence is not a retraction,
and reading it as one is how a finding gets lost between two reports of the same agent.**

What it cost to settle: one reproduction. `conduct` sets `idx = target_idx` after a reopen and
then walks FORWARD, and Build's own certification at that moment is `binary_not_bound` — so
Build re-runs and rotates its binary_id before Validate is reached, and no run ends with the
stale binding. The finding does not reproduce; the commit that answered the rest of the round
says so in those words, and says the same about that report's M6.

The rule in SKILL.md: diff the two reports and treat every finding the later one does not
mention as OPEN. Two practical notes:

- **Read the earlier report BEFORE the later one lands**, or you will reconstruct it from
  memory. Both arrive as full notifications; keep the first.
- **A malformed `<usage>` block is not evidence the report is spurious.** The first
  notification's usage counters were garbage (a file path where the token count belongs), which
  made it tempting to discount the whole thing. The findings in it were coherent, sourced and
  worth the reproduction; the harness's accounting and the agent's report are different
  artifacts.

## Worktree agents leave their worktree in the checkout (issue #643 PR-2, PR #666, 2026-11-18)

PR-2 was implemented by three parallel implementing agents, each launched with
`isolation: "worktree"` and each holding one group of removal units. Their commits were then
cherry-picked onto the PR branch. The harness keeps an agent's worktree when the agent committed in it, and
it places that worktree at `.claude/worktrees/agent-<id>/`, inside the primary checkout. The
first full-suite run after the cherry-picks had one failure:
`test_backend_boundary.py::RegistryConsistencyTests::test_the_canonical_document_lists_exactly_the_declared_axes`.
It was failing on paths under `.claude/worktrees/agent-…`, i.e. on the agents' copies of the
tree, not on anything the branch changed. `git worktree remove` on the three paths made the
row green, with no other change. The paths were found by running the failing row serially and
reading its assertion. The rule in SKILL.md therefore puts the removal between taking the
commits and the next suite run. Nothing in the diff points at the cause. (That row was deleted
in stage 3 of the test-suite trim, 2026-12-19, as a document-agreement check; a row that walks
the whole tree can still trip on a leftover worktree the same way.)

## Hand-resolved cherry-picks keep the agent's message (issue #643 PR-4, PR #670, 2026-11-18)

PR-4 was implemented by three parallel agents in worktrees and integrated by cherry-pick in
the order A, B, C. C's U28 pick conflicted with B's U24 commit in one post_generate block of
`tools/validate_pipeline_semantics.py`: B had kept an `exists()` guard and removed its
`missing` arm, and C removed the io_contract re-read the guard protected. The block was
resolved by hand by deleting it whole, and the pick was continued with
`git -c core.editor=true cherry-pick --continue`, so the commit kept C's message. (B's U24
pick also conflicted, in the test file, and was continued the same way.)
Round 3's claim-check reviewer (D1), checking every claim at the commit that makes it, found
three false records: C's U28 commit said it kept the `missing (ir_ref …)` arm and only dropped
the io_contract call (it deleted the whole block; the arm was already gone in B's commit); the
integration commit after it said "the block … goes" (it only narrowed a helper); and B's U25
commit, which picked cleanly, named a route to a new raise through a key that A's earlier pick
had already removed — a message written on a branch without the other groups' changes can be
false after a clean pick too.
Nothing else in the loop reads a message against its own diff, and the suite is green at every
one of those commits, so the defect is invisible until a reviewer checks claims per commit. By
then the branch was pushed, and the corrections went into the PR body. The rule in SKILL.md
moves the check to the moment of resolution, when the message can still be edited.

## Clean picks keep the agent's measurements (issue #643 PR-5, PR #672, 2026-11-18)

PR-5 was implemented by three parallel agents (A, B, C) in worktrees and integrated by
cherry-picking A, B and C in turn. No pick conflicted, and the rule above did not fire.
Round 3's claim-check reviewer (D1) and next-maintainer reviewer (D2) found four false or
unresolvable records anyway, all written correctly on the agent's own branch:

- B's fixture commit said "Green on unmodified code: 7745 passed (-n 8)". At the integrated
  commit the suite collects 7738 (A's commits, picked first, had deleted tests), and A's four
  digests were red there by design until the integrator's re-pin commit.
- Two of C's commits said the transformation digests "stay green". Each commit's own edit moved
  no pin, but at the integrated commits the other groups' members were red.
- A round-2 fix commit, written by the integrator, cited "U19 (fa7446f6)": the hash of B's
  commit on B's branch. The pick gave it `f505125f`, and `fa7446f6` exists in no clone.
- An A commit cited `pr5_rows.md`, the session's scratch extract of the inventory, as its ground.

The suite was green at the head and every claim about behaviour held; only per-commit reading
finds these, and by then the branch was pushed, so the corrections went into the PR body. The
rule in SKILL.md puts the instruction in the implementer brief and the check at pick time.

## A billed run during the loop (issue #316 PR-4, PR #322, 2026-09-28)

The adoption run (`advdiff1d_linear validate --with-deps` on `fortran_cpu_mpi`) was launched
right after the implementation commit, so it could surface design defects while round 1 ran.
Three launches were needed:

- Run 1 certified the harness. It was stopped when round 1's fixes changed the harness-use
  prohibition in the Fortran fragment and the checks contract, both of which the next nodes'
  leaves would read. It was a physics node's Compile that was running when it stopped.
- Run 2, at round 1's head, certified the three components. It was stopped when round 2 found
  that the leaf-facing definition of `sb_<var>_lo/hi` ("ghost cells excluded") was wrong for the
  corpus's ghost-inclusive shapes. Following it literally fails the snapshot shape gate at
  Validate. The three components had already passed by the time it stopped: two of them had
  declined MPI, and the third's arrays carry no boundary ghosts, so the wrong wording reached
  none of them.
- Run 3, at round 2's head, reused all four dependencies (the only version changes were in-place
  re-pins, so no key moved) and certified the problem node.

What made the mixed record publishable:
- a table of orchestration id × launch HEAD per node, placed in the issue amendment and the PR;
- a no-billing re-run of the final HEAD's floor and checks-source gate over the four certified
  physics sources.

The cost avoided was a fourth full run after round 3, whose fixes narrowed a gate the certified
sources still passed.

## Over-refusal: the five countermeasures and where each came from

- **For a change that adds checking machinery, include "construct legitimate work that this check
  wrongly refuses".** Ask only for misses and the over-refusals stay. PR #66 hit this twice:
  pinning the **list** of scanned files made **adding one ordinary new module a scope violation**,
  and moving a migration doc to the location the rule specifies reported "knowledge grew in the
  neutral core". Both harm the same way — **they teach the habit of regenerating without reading
  the rule, and destroy the value of the pin**. The criterion is whether the pin is on **the rule**
  or on **the result the rule produced**; pinning results makes ordinary work fail
- **Over-refusal is not a one-off trap; it is my default error direction. Put a probe in every
  round.** Twice in PR #66 and **three more times in PR #67** (five total), and PR #67's three
  **recurred each time I rewrote the same rule**: ① "every record should be implemented" refused
  registering before writing the backend (a state the docs call the default) → ② "every axis has
  one implemented member" **refused the docs' three-step "Adding an axis" outright** (a new axis
  has neither an implementation nor a declarable capability) → ③ extending the duplicate-definition
  guard to dict values flagged a legitimate mapping. **Miss-direction bugs come one per round;
  over-refusal comes in a new shape with every rewrite.** Four countermeasures that DETECT it —
  a fifth that prevents it is the next bullet: (a) for each check
  you write, construct one piece of correct work that violates it, (b) **keep the over-refusal probe
  in the reviewer instructions through the final round** (not once), (c) if over-refusals persist
  after two rewrites, conclude **the rule is not an invariant** and change its shape, (d) **build
  probes from the project's own "what we do next", not from imagination** — in PR #68, widening the
  scan to the whole backend directory refused **the very area the migration ledger then named as
  next** (`build_system/make`),
  and a reviewer produced it just by reading the ledger (the `TODO.md` item it lived in closed with
  issue #469). Implementing the next TODO / plan item is
  the cheapest over-refusal probe there is (PR #67 landed on "a census that constrains nobody's
  registration" = moving the target from a rule to **checking the declaration**)
- **A fifth countermeasure, and the one that actually worked: when you add a FLOOR, default to
  FILL rather than REFUSE.** The others detect over-refusal after you write it; this one stops you
  writing it. Ask what the missing thing IS. An input that omits a value has said nothing that
  contradicts you — and if the value is something the layer already knows (its own arguments, a
  field the record carries), supply it. Refuse only a DISAGREEMENT, where two sources make
  incompatible claims and you cannot tell which is wrong. PR #81 got this backwards first: told
  that a fallback path skipped an id check, I made it refuse, and one exported variable took the
  suite from 4971 passed to 152 failed while production turned the same `ValueError` into
  `fail_closed` — an unreachable stale record traded for a reachable killed run. Rewritten as
  "overwrite the stale value, refuse only a disagreement" it fixed the finding and broke nothing.
  The two later floors on that PR were written FILL-first for this reason, and the second is the
  clearest case: refusing a profile that lacked the ids would have rejected every profile
  persisted before the branch, i.e. broken `--resume` of an older run, while filling them from the
  record's own fields cost one line. **Before writing a refusal into a floor, name the legitimate
  input it rejects.** If you cannot, you have not looked; if you can, that input is the test.

## A commit red on the row it moved (issue #610 PR-B3)

Moved from `SKILL.md` (2026-12-18).

**A commit that changes what a suite row reads against must carry the other half.** Issue #610
PR-B3 gave a `spec`'s §5.1 four arguments in its first commit and the bench IR the signature pin
compares against them three commits later, so those commits are red on
`test_spec_corpus_versions.py` (two measured, the third inferred) and a bisect over `main` can
land on them; the suite ran only at the branch
head, so nothing said so until the disclosure round. Before committing a `spec`
signature, a contract version or a pinned document, name the rows that compare against it, and
put their fixture change in the same commit — or run the suite on each commit before the push
(a worktree per revision).

## Rows that need a checkout (issue #498)

Moved from `SKILL.md` (2026-12-18). Why a reviewer mutates in a worktree, not in a `git archive` export.

Always in the prompt: **the target is `git diff origin/main...HEAD`**, and **"do not modify the
  checkout; run mutation tests in a separate worktree"** — not a `git archive` export: rows that
  call `git` FAIL outside a checkout, so every mutant scored with their files there reads as
  killed. Measured at issue #498 (every `tools/tests/test_*.py` run in an export): six files —
  `test_backend_boundary.py`, the three linter backends' test files (deleted in issue #769),
  `test_hooks_dev_cli.py` (the hook command runs `git rev-parse`), and, since #498 turned its skip
  into a failure, `test_prune_workflow_homes.py`

## `grep` is shadowed, and an absence claim (issue #168)

Moved from `SKILL.md` (2026-12-18).

**Hand over this environment's trap**: in an agent session `grep` may be shadowed — a shell
  function execing `ugrep --ignore-files`, so it **respects `.gitignore`** (check with `type
  grep`). Have corpus measurements enumerate with `find` / `os.walk` (1 of 365 files was visible
  once, and I nearly designed on "`interface` occurs 0 times"). **Handing it over is not enough,
  and this one has now been measured from both ends**: on issue #168 a reviewer that had this
  warning in its own prompt still returned "cited by no `SKILL`" for a document two `SKILL`s cite.
  The reader-side rule is under "Verify a reviewer's negative claims" below — the writer-side
  instruction does not close it

**An ABSENCE is a negative claim, and it is the one that arrives looking like a fact.** "X occurs
nowhere", "no `SKILL` cites it", "no caller exists" reads as a measurement rather than as a
conclusion, so it goes unchecked — and on this machine the default enumerator is wrong for it
(`grep` shadowed by `ugrep --ignore-files`, which honours `.gitignore`). **Criterion: an absence
claim is worth nothing until the reviewer names the ENUMERATOR.** `find` / `os.walk` counts; a
bare `grep` does not, and neither does reading. Issue #168: one round-2 reviewer reported
`docs/WORKSPACE_LAYOUT.md` as cited by no `SKILL` — `skills/workflow-generate-generate/SKILL.md`
cites it, and a round-1 reviewer had already said so, so the two reports contradicted each other
and only re-running it settled which was right. **Two reviewers disagreeing is the cheap case;
the expensive one is a single absence claim nobody contradicts.** Ask for the command, or take
the count yourself — it is one loop.

## Mutate the subject, not the test (issue #149)

Moved from `SKILL.md` (2026-12-18).

**Say "mutate the SUBJECT, not the test", in the launch prompt.** Round 0's rules already state
  that reverting an added test hunk deletes an assertion and survives by construction, but that is
  written for the script and reviewers do not read it: on issue #149 a security axis reported a
  whole sweep as vacuous on the strength of replacing the test's own `for line in CONSTANT:` with
  `for line in []:` — which of course stayed green. A second axis mutated the CONSTANT in the
  production module the same round and it was red. **A vacuity claim is only worth the mutation
  behind it**, so ask for the mutation to be named with the claim, and re-run any that mutated the
  test rather than the thing the test is about

## The sleep refusal took an edit with it (issue #316)

Moved from `SKILL.md` (2026-12-18).

**Spell out the process and shared-resource rules**: no unscoped `pkill`; **create only waits
  whose exit condition can be satisfied, and no background polling**; `/tmp` is a shared tmpfs,
  delete the trees you create. Four accidents happened for real, each spilling into other
  sessions. **Handing over the rules is not enough** — all four were in the prompt and broken
  anyway, and I have broken them myself for 5.7 hours at a stretch. **The DEV hook now
  refuses a sleep-based wait outright** (`tools/hooks/dev_session_hygiene.py`, added 2026-08-28),
  which is the only
  countermeasure in this section that does not depend on the reviewer reading it; the wording
  below is what to hand over anyway, because a refusal that arrives after the agent has already
  chosen to poll still costs the round. **It matches the token anywhere in the command line — a
  heredoc, a Python string, a test fixture's shell body — and refuses the WHOLE command, so
  nothing in it runs, an edit included.** Issue #316 lost an edit that way: a fixture needed a
  wrapper that hangs, spelled with a sleep inside a `python3 - <<'PY'` edit. For a fixture
  program that must block, use one that is not a sleep (`exec /usr/bin/tail -f /dev/null`), and
  put a long edit in a file with Write rather than in the command. The concrete wording that
  worked is in §"Process and shared-resource discipline" above.

## Mid-round mutation (PR #107, PR #257, issue #180)

Moved from `SKILL.md` (2026-12-18). The stash episode and the absence-assertion witness are told in full in `.claude/skills/spec2science-verification/references/mutation-testing.md`.

**Mid-round mutation is where the round-0 rules actually bite, and they read as if they do not.**
Everything under "Before you hand it over" is written for the round-0 sweep, but you will mutate
by hand in every round after it — to reproduce a finding, to check a fix, to see whether a
reviewer's mutant is real. The two that cost the most are the two easiest to read as round-0-only:
**never revert with `git checkout -- <file>`** (it deletes uncommitted work, and is a silent
no-op on an untracked file), and **run the baseline before trusting a green result**. PR #107 hit
the first in round 2, on the fix commit's own tests — four uncommitted test edits destroyed, redone
from context, an hour lost — with the rule sitting in this file in those words. `cp` the file to a
scratch path first and restore from that, or mutate in a worktree; the discipline is the same at
every point in the loop, not just at round 0. **`git stash` is the same move wearing a different
name, and it has a second failure the checkout one does not: on a CLEAN tree it stashes nothing
and exits 0, so the `stash pop` you wrote to undo it pops whatever stash the repository already
held — another branch's work, dropped into your tree as conflict markers.** PR #257 did exactly
that while comparing a ruff count against `origin/main` (every edit was committed, so one
`git restore` recovered it and the foreign stash survived). Compare a file against another
revision with `git show <rev>:<path> | <tool> --stdin-filename <path> -` or in a worktree;
never by stashing the tree you are working in (`.claude/skills/spec2science-verification/references/mutation-testing.md`).

**A THIRD one, and it is the mid-loop mutation's own shape rather than a round-0 rule read late:
the hand mutation you take to CONFIRM A FIX is the one nobody checks.** A round-0 mutant is
scored by a script that reports survivors; a mid-loop mutant is scored by you, on a fix you
already believe in, and a red result is what you were hoping for. Issue #180 banked one — the
absence-assertion witness above — and it took the next round to find that the red came from the
mutation reaching the assertion rather than the mechanism. **Before writing "witnessed" into a
commit message, name what the mutation would ALSO have reddened.** If that list includes an
assertion you would call vacuous, the witness is not one.

## A positive claim by reading (PR #107)

Moved from `SKILL.md` (2026-12-18).

**And verify a reviewer's POSITIVE claims by asking what it EXECUTED.** A "verified true" is
worth exactly the run behind it, and a reviewer that traces a code path instead of driving it
will report MATCHES on a claim that is false. PR #107, twice in one round: the mechanical axis
read `run_gate` top to bottom and confirmed "every refusal invalidates the copy" and "callee
raises are covered a fortiori" — both false, because two guards sat above the invalidation and
an ownership guard returned silently, and both were found by the reviewers who RAN the refusals.
**The tell is a verdict justified by structure** ("X runs before Y, so Y is covered") **rather
than by an observation** ("I called it with a blank token and the file survived"). Ask for the
command; a claim that cannot name one is a reading. This is not a reason to distrust the
axis — the same reviewer refused two false premises I had planted in its own checklist in the
same run — it is a reason to re-run the positive verdicts your change actually rests on.

## "Only X caught it" (PR #66)

Moved from `SKILL.md` (2026-12-18).

**Verify a reviewer's negative claims the same way.** In PR #66 a sweep reported "only the token
ratchet kills this hunk"; a test in another file caught it correctly and was simply outside the
sweep's gate. **When told "only X caught it", check whether the files holding the other guards
were inside that reviewer's test command.** If not, it is a report about the measurement scope.

## A merge recommendation before every reviewer had reported

Moved from `SKILL.md` (2026-12-18).

**Look at `ListAgents` before judging a round finished** — as part of the stopping decision, not
only as orphan hygiene. I once issued a "merge recommended" without checking which reviewers were
still running, and the report that arrived afterwards carried a real defect.

#!/usr/bin/env python3
"""Leaf-contract helpers shared by every LLM leaf — since issue #534 PR-J4-b, every one a
`workshop leaf`.

The module began as the PURE-FUNCTION leaf's transport (Z2; `docs/design/
zero_base_architecture.md` A2): a host-assembled closed context, one typed JSON document
returned, no tools. That leaf model, its launch flag set (`pure_leaf_flags`), its fixed system
prompt and its reply-text extractor went in PR-J4-b, and PR-J4-d renamed the module from
`tools/pure_leaf.py`. What it holds now is STAGE-AGNOSTIC: the leaf contract version
(`LEAF_PROMPT_CONTRACT_VERSION`, recorded, and the readers' constants, derivation-key inputs),
the workshop leaf's launch flags and
tool-surface tables, the result-envelope parser, the verify verdict contract, and the record
predicates (`is_pure_request` and the pure sentinel stay so a
record written by the pure leaf is still read). It is deliberately free of any
`generate`-specific knowledge (the `CodegenBundle` producer lives in
`tools/workflow_conductor.py`; the bundle contract in `tools/codegen_bundle.py`).

Idiom (`tools/codegen_bundle.py`, `tools/meta_contracts.py`): stdlib only, pure functions,
an explicit `_MISSING` sentinel so a present JSON `null` is never confused with an absent
key, and prefix-free violation clauses the caller frames in its own reporting idiom.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, NamedTuple

# The leaf prompt-contract version stamped into every launch request, `bundle_meta.json` and
# its twins, so a contract change is an observable event (A7). Bumped when any
# text a leaf reads changes — a workshop template, a fragment, a document slice, a tool-surface
# row, a system prompt — in a way that affects leaf behaviour; the drift pin
# (`tools/tests/test_leaf_prompt_contract_drift.py`) names what it hashes. ONE counter since
# issue #534 PR-J4-b: the workshop leaf's own (`WORKSHOP_PROMPT_CONTRACT_VERSION`, `workshop-1`
# through `workshop-9`, which entered no key) is retired; the VALUE stayed `pure-84` through
# PR-J4, and `leaf-85` is the first bump after it (the leaf-read text PR-J4 deferred, the
# `inlined`-to-seed wording, and issue #545's judge sentence). It is in no derivation key since
# issue #574, whose `leaf-86` deleted the certified refs from `DEPENDENCIES.md`. `leaf-108`
# (issue #724 PR-2): the `validate.judge` template left the tuple with the substep. `leaf-109`
# (issue #724 PR-3): `Generate.generate` is seeded `controlled_spec.md`, and `SourceReview.verify`
# is spec-relative. `leaf-110` (issue #724, after PR-3): the openmp reviewer paragraph names a
# pinned or switched-off region as a finding again. `leaf-111` (issue #724, after R-V): that
# region is one switched off on EVERY tested case, in the reviewer and the producer paragraph.
# `leaf-112` (issue #737; issue #756): the IR restates no algorithm — the compile producer writes
# no `algorithm` section and is seeded no `algorithm` example, `Generate.generate`'s rule 5 and
# the two language fragments decide a dependency call's sink from the `Controlled Spec`, V9's
# route admits a `state` binding, and the harness leaves read the spec. The same version carries
# its review rounds: V9's route is a principle with examples and an exception for an input the
# `Controlled Spec` itself fixes inside an operation, the exemplar header names
# `controlled_spec.md` for the algorithm, and phase_02's rubric and on-failure text name the
# missing-math `major`.
# `leaf-113` (issue #750 PR-3): the compile phase contract is four files; the producer's template
# labels the four seeds and names the three new `compile_fail` inputs, the reviewer's labels the
# two it is seeded (the IR schema and its own part). No rule changes.
# `leaf-114` (issue #757): the harness reviewer states what a finding is and what is not one.
# `leaf-115` (issue #769): static lint left `Generate.gate` — the producer is served four wrapper
# operations, the harness producer is seeded no lint rule set, and the producer templates, the
# language fragments and the gate guards state only what a gate still refuses.
# `leaf-116` (issue #771): the compile producer is served `run_script` beside `check_ir` and is
# told to write the IR with a generator script; its repair template corrects the script; the
# HTTP producer row says a file reaches the tree through a host operation too (round 1); the
# template names `check_ir` where "It" followed the script's sentences (round 2).
# `leaf-117` (issue #778 follow-up): both language fragments' rule (4) state the member-`__init`
# path rule.
# `leaf-118` (issue #782): the CUDA C++ gate guards and the producer fragment's rule (1) state
# the quoted-include rule, the new lexical rules, and that the other static gates read the
# compiler's preprocessed view.
# `leaf-119` (issue #788 §1): the bundle producers are served a fifth operation, `self_test`,
# finish only when the last one returned ok on the tree as they leave it, and may declare
# development cases in `dev_cases.yaml`; their bundle repair turn says the same.
# `leaf-120` (issue #799): the harness reviewer quotes the IR block a claimed IR omission would
# sit in, and is told an empty list or mapping is a declared value.
# `leaf-121` (issue #799 follow-up): the runner-output contract's §6 separates the form the host
# writes a case file in from what `__read_case` refuses, which becomes a closed list; the harness
# reviewer's stated-refusal clause no longer asks for an overflow of an array's extent or element
# count.
# `leaf-122` (issue #805): the model reviewer's range exemption covers the integer range of a
# stated expression, a refusal condition included, where the source computes it as the spec writes
# it and the spec says nothing of how its overflow is handled.
# `leaf-123` (issue #816, W-1): `test_contract.generate` authors the contract sections alone and
# has a shell in place of the wrapper's `run_script`; both its leaves are seeded `interface.yaml`
# and told of derived tests.
# `leaf-124` (issue #816, W-2a): the source reviewer is `source_review.verify`, and the
# diagnostician's phase order names the phase.
# `leaf-125` (issue #816, W-2b): the runner-output contract names the `--cases` path by what it
# is, a path whose directory holds the case files.
# `leaf-126` (issue #816, W-2c): the default-shape generator reads `interface.yaml` and
# `controlled_spec.md`, not the IR, `tests.md` or the driver; it holds a shell and three
# operations (no `run`, no `self_test`, no `dev_cases.yaml`), tests its source itself against
# `deps/` (an unresolved reference, which `compile` does not link, and a name its model left
# private, which no consumer staged at the gate uses, both fail the host's build),
# and its repair turn names no self-test (the harness shape keeps its own); where its sandbox
# cannot run the target's binaries it builds and links its tests and finishes when they do; the
# certified sibling exemplar is gone.
# `leaf-127` (issue #816, private-suite vocabulary): the test-contract producer uses every name
# the tests document gives — a case input's path, a state variable, a `derived` value, a grid
# coordinate — as the tests document spells and places it, as it already did the `distribute:`
# line's paths.
# `leaf-128` (issue #816, W-3): the default source reviewer is seeded the test contract and the
# part of its schema a test is written in, gives each finding its clause, input condition,
# affected output and predicted observation, and may attach a contract-form test to a finding,
# which moves it to `tested_findings`; its repair turn carries a refused or static-failing test;
# `source_review.confirm` is the source-blind test reviewer that admits or refuses each test.
# `leaf-129` (issue #816, W-4b): the default-shape generator's repair turn over the tests its
# source failed (`workshop_bundle_repair_failed_test.txt`) may dispute a failed test in
# `dispute.yaml` instead of repairing the source, and the launch prompt says that turn is the
# exception to "a repair turn holds you to the violations it names"; `test_contract.dispute` is
# the source-blind test reviewer that decides each disputed test.
# `leaf-130` (issue #816, W-5a): a `test_contract.generate` that derives a new base is seeded
# the previous contract's tests of `origin: review` (`carried_tests.yaml`) and answers for each in
# `carried.yaml` (kept or retired); its reviewer is seeded both and judges them.
# `leaf-131` (issue #816, W-5a round 2): a carried item is one finding, under its `carry_id`, and
# `carried.yaml` is keyed by it; a retired test leaves the IR, whose `origin: review` tests are
# exactly the kept ones; a correction takes precedence over its finding (producer and
# reviewer); the dispute decider may be shown a list of findings, each of whose predicted
# observations the test rejects unless an earlier decision found the specification allows it;
# a kept test takes the clause of a finding it covers; the carried tests have no `compile_fail`
# input name.
# `leaf-132` (issue #816, stage D-2): the default-shape generator and the model source reviewer
# are seeded `profile_spec.yaml`, the controlled spec of each profile the node adopts.
# Re-pinned in place (stage D-2 round 1; it has not left issue-816/workflow): the test reviewer
# and the dispute decider are seeded it too, and their templates name it beside the Controlled
# Spec as the reference they judge a test against.
# Re-pinned in place again (stage D-2 round 2, P-4): the source reviewer's output contract and
# review scope, the generator's dispute turn, the dispute decider's task, and the carried-test
# retirement of the test author and the test reviewer name the adopted profiles beside the
# Controlled Spec. The drift pin keeps each earlier digest (`leaf-132@70ae70ca`,
# `leaf-132@9856f7af`).
# `leaf-133` (issue #816, stage D, the contract review's cost): the degenerate values of a guard
# are a closed list, stated beside `guard_coverage` in the IR schema, for the test author and the
# test reviewer; the test reviewer lists every input-side finding of the documents; the model
# source reviewer is seeded a summary of the test contract (`test_contract_summary.yaml`).
# `leaf-134` (issue #816, stage D): a guard is a condition for which a document states that the
# operation refuses, for the test author and the test reviewer; a codex reader is told to read
# several files per command, a 120,000-byte page per request (`CODEX_READ_BUDGET_TOKENS`).
# `leaf-135` (issue #816): the default-shape generator's seed `interface.yaml` is called the
# interface, not the IR.
# `leaf-136` (issue #816): the source-blind test reviewer refuses a test whose case has more than
# 1 GB of arrays.
# `leaf-137` (issue #816): the model source reviewer's range exemption covers another order of a
# stated expression, where the intermediate result comes from a real argument outside
# 1e-100..1e100, and an index the source itself forms from an integer argument above 1e9; its
# repair turn over a refused test names the test reviewer's fifth condition.
# `leaf-137` re-pinned in place: the drift pin hashes the wrapper's tool definitions
# (`workshop_mcp.TOOL_DEFINITIONS`) and the operations each kind of producing lineage is served
# (`workshop_wrapper`); neither changed, so no leaf reads anything new.
# `leaf-138` (issue #926): the default-shape generator is seeded the lowering specification a
# person wrote for the node and target (`lowering_specification.md`), when there is one, and is told
# it is a recommendation. The CUDA C++ generator's fragment no longer describes a `Tune` that
# overrides the plan.
# `leaf-139`: rule (5) of the default-shape generator says one call per dependency is owed, not one
# per operation, and an operation whose result is not used is left out.
LEAF_PROMPT_CONTRACT_VERSION = "leaf-139"

# The keyed half of the contract (issue #574): what one phase's READING leaf reads, which is what
# "valid" means for that phase. Each is a member of its phase's transformation tuple
# (`tools/derivation.py`), so a bump re-derives that phase of every node the reader reviews:
# `SourceReview.verify` has one constant per reviewer shape (issue #750 O20), the default reviewer's
# for `component` and `problem` nodes and the harness reviewer's for `infrastructure` nodes. A producer's text is
# advisory and moves `LEAF_PROMPT_CONTRACT_VERSION` alone. The drift pin names each one's members.
# `compile-verify-8` (issue #737): the reviewer's scope loses V2 with the IR's `algorithm` section,
# and it is seeded no `algorithm` example.
# `compile-verify-9` (issue #750 PR-3): the reviewer is seeded two of the four parts of the split
# phase contract, `phase_01_compile_ir_schema.md` and `phase_01_compile_verify.md`, and its
# template points at them; no verification item or rubric line changes.
# `compile-verify-10` (issue #816, W-1): the interface sections are the host's and not under
# review, and a derived test is (`origin: derived`).
# `compile-verify-10` re-pinned in place by issue #816 stage D-2 round 2 (P-4; it has not left
# issue-816/workflow): a carried test's retirement is judged against the adopted profiles too,
# beside the controlled spec and the tests document. The drift pin keeps the earlier digest
# (`compile-verify-10@9856f7af`).
# `compile-verify-11` (issue #816, stage D): the degenerate values of a guard a derived test is
# asked for are a closed list, and a value outside it is no finding; an input-side finding does
# not end the review of the documents.
# `compile-verify-12` (issue #816, stage D): a requirement stated with no refusal is no guard, and
# its absence from `guard_coverage` is no finding.
# `test-contract-verify-12` is `compile-verify-12` under the phase's own name (issue #816).
TEST_CONTRACT_VERIFY_CONTRACT_VERSION = "test-contract-verify-12"
# The default reviewer's (`workshop_source_review_verify.txt`). The version strings up to
# `generate-verify-20` keep the name the review had as a substep of `generate`, until issue #816.
# `generate-verify-15` (issue #724 PR-3): the model reviewer is spec-relative — no IR in its
# context, G1-G7 replaced by a definition of a finding, the rubric restated, the parallel
# fragments trimmed to what makes a returned value wrong, and the driver's whole-case default
# stated (issue #727). Measured on #724 before it landed; R-V replays the final text.
# `generate-verify-16` (issue #724, after PR-3): the openmp reviewer paragraph again makes a
# region pinned to one thread or switched off on the tested cases a finding, which PR-3 had
# dropped; such a region passes the thread comparison with a race in it.
# `generate-verify-17` (issue #724, after R-V): that region is one switched off on EVERY tested
# case. An `if(...)` clause true on one tested case runs at each run's width there and is not a
# finding; R-V's replay rejected a correct source on exactly that reading of the 16 text.
# `generate-verify-18` (issue #756; #750 O4 (a)): the harness reviewer is spec-relative — H2's
# route is the Controlled Spec's or the tests', H4 judges spec reflection and H4b output
# consistency, H9 (target lowering) is deleted; the IR is read for the published surface, the
# case set and the predicates. It was one constant for both shapes until issue #750 PR-5 (O20)
# split off the harness reviewer's below, at the same value so that no key moved. The same
# version carries issue #737's successor to V2's missing-math
# case: the model reviewer's input side names a `controlled_spec.md` that states nowhere the
# defining math of an operation the source must compute, which the rubric grades `major`, and
# the harness reviewer's H2 files a runtime input the spec and tests give no role under it.
# `generate-verify-18` re-pinned in place by issue #805 (D2, c-7569168512): the model reviewer's
# range exemption covers the integer range of a stated expression, a refusal condition included,
# where the source computes it as the spec writes it and the spec says nothing of how its overflow
# is handled (the harness reviewer keeps such a refusal a finding unless what overflows is an
# array's extent or a count of its elements, #757). It only removes findings, so every
# source that passed under the earlier text passes under this one and no key moves. Not measured
# before it shipped.
# `generate-verify-19` (issue #816, W-3): the reviewer is seeded the test contract and the `case`
# and `io_contract` part of its schema, gives every finding its clause, input condition, affected
# output and predicted observation, and may attach a contract-form test to a finding the
# contract's captures can observe; such a finding moves to `tested_findings`, and a verdict
# whose open findings are all tested is a `pass`. Not measured before it shipped.
# `generate-verify-19` re-pinned in place by issue #816 stage D-2: the reviewer is seeded each
# adopted profile's controlled spec (`profile_spec.yaml`). A node that adopts none is seeded a
# sentence saying so; the key of one that adopts a profile moves by its `profiles` member.
# Re-pinned in place again (stage D-2 round 2, P-4): a finding's `clause` may cite an adopted
# profile, and the review scope names the profiles as reference. The drift pin keeps each
# earlier digest (`generate-verify-19@67808af2`, `generate-verify-19@9856f7af`).
# `generate-verify-20` (issue #816, stage D): the reviewer is seeded a summary of the test
# contract in place of the contract (`Conductor._test_contract_summary`).
# `generate-verify-20` re-pinned in place (issue #816, stage D), and
# `generate-verify-harness-22` below with it: how a codex reviewer pages the files of its tree
# changes, and the schema slice it is seeded says what a guard is, which bounds derived tests
# alone; what the reviewer judges does not change, so no key moves.
# `source-review-20` is `generate-verify-20` under the phase's own name (issue #816).
# Re-pinned in place (issue #816, `leaf-137`): the range exemption above, which only removes
# findings, and the repair turn's fifth condition, which changes nothing the reviewer judges; a
# source certified before it stays certified and no key moves.
# Re-pinned in place again (issue #865 Part 4), with `source-review-harness-22`: a paragraph that
# judges a repaired source by the notice the host seeds (`REPAIR_NOTICE.md`). A review without
# the notice judges as before (the paragraph applies only when it is seeded); one with it is keyed by the notice (`repair_notice`).
SOURCE_REVIEW_CONTRACT_VERSION = "source-review-20"
# The source-blind test reviewer's (`workshop_source_review_confirm.txt`, issue #816 W-3): it
# admits or refuses each test the source review proposes. Recorded on each test a contract
# revision adds; not a member of any key (the revision keeps the base contract's key).
# `source-review-confirm-1` re-pinned in place by issue #816 stage D-2 (it has not left
# issue-816/workflow): the reviewer is seeded each adopted profile's controlled spec
# (`profile_spec.yaml`), part of the reference it judges a test against. It is read within one
# source review, whose key binds the profiles (`profiles`), so no key of its own moves. Round 1
# of stage D-2 made that change (no per-constant digest pins it; the template is a member of the
# `LEAF_PROMPT_CONTRACT_VERSION` digest, re-pinned with it); round 2 left the template unchanged.
# `source-review-confirm-2` (issue #816): a fifth condition, the size of the case. A review had
# added a case of 268435458 x 7 cells, about 28 GB of arrays: the run ended with exit status 137,
# which is no failed test, so no dispute could reach the test.
SOURCE_REVIEW_CONFIRM_CONTRACT_VERSION = "source-review-confirm-2"
# The dispute decider's (`workshop_test_contract_dispute.txt`, issue #816 W-4b): it decides each
# test a generator disputes. A member of the key of the dispute's decision record
# (`workspace/disputes/<node_key_safe>/<dispute_key>/decision.json`), so a new text decides a
# test again; a member of no derivation key.
# `test-contract-dispute-1` re-pinned in place by issue #816 stage D-2 (it has not left
# issue-816/workflow): the decider is seeded each adopted profile's controlled spec and measures
# a test against it as against the Controlled Spec. The key of a node that adopts a profile moves
# by its `profiles` member; one that adopts none is seeded a sentence saying so, and its key
# stays. That was round 1 of stage D-2; re-pinned in place again in round 2 (P-4): the generator
# quotes a clause of the Controlled Spec or an adopted profile. No per-constant digest pins it;
# the template is a member of the `LEAF_PROMPT_CONTRACT_VERSION` digest, re-pinned with it.
DISPUTE_CONTRACT_VERSION = "test-contract-dispute-1"
# The harness reviewer's (`workshop_source_review_verify_harness.txt`, `infrastructure` nodes): its
# history up to `generate-verify-18` is the constant above's; from `generate-verify-harness-19`
# on, a version name names one reader.
# H7b (issue #589): three seeded defects in a harness's reading operations (a case emitting its
# own literals, a getter returning a default, a refused read keeping the previous case) pass every
# host predicate, and a replayed `Generate.verify` stopped each, citing H7b, in one sample each on
# claude (https://github.com/seiya/spec2science/issues/589#issuecomment-6767847531). Before a
# change that could narrow H7b ships, replay those three mutations against the new text, as
# `generate-verify-harness-19` did.
# `generate-verify-harness-19` (issue #757): the harness reviewer states what a finding is — a
# sentence of the reviewed documents and an input they give behaviour to on which the sources
# differ; a checklist fail no output shows (H1, H2, H4's additions, H4b, H5, H6, H7b, H10, a stated
# cost) needs no such input, and an input-side finding names the input — and what is not one:
# style, structure and helper branches no documented call reaches, performance the spec states no
# cost for, the absence of a check, a refusal or a report on an input or event the documents are
# silent on (the producer's rule (12) tells it to add nothing there), the range of a stated
# expression or of an unbounded count, and a read of an argument the documents call unread. A
# stated refusal the sources do not make stays a finding at the ends of an argument's range and
# where the expression deciding it overflows. H7b's sentence is unchanged.
# Measured before it shipped (issue #757's pull request, which carries the table: replays of
# `harness_scale_cpu_mpi`'s certified source on codex gpt-6.2-sol, `generate.verify` at effort
# `high`, one repetition per mutant). On the paragraph as it stood after review round 1, the three
# H7b mutations above were each named — re-written for that source, each leaves every capture but
# the run's timing fields byte-identical to the certified source's at 4 and 1 ranks, so it passes
# the host's predicates as that source does (inferred; the predicates were not run) — and so were
# #750 M-H's four seeded mutants and the three recorded defects of its `src_20261126_002`. On the
# final text the unmutated source drew 7 and 9 findings (15 and 15 under #750 M-H's variant
# template): stated refusals an overflow bypasses, a real gather defect, the stated linear capture
# cost, an added `walltime_sec` refusal (H4), a case file outside §6's grammar, and a getter that
# answers a name the case does not hold. The case-file findings stay findings by the operator's
# decision recorded in that pull request, though the host never writes such a file; the plan's
# V-2 criterion counted them as an excluded class, so the final text does not meet it.
# `generate-verify-harness-20` (issue #799): an input-side finding that says `spec.ir.yaml` lacks
# a value or a requirement quotes, in its `summary`, the IR block where that entry would sit, and
# is made only when the quoted block lacks it; an empty list or mapping is a declared value. A
# reviewer on codex gpt-6.2-sol had read `rc_empty: []` and `rc_empty2:` with two `- []` items
# (block style) in the case's `inputs` and graded their absence `major`, which ended a `dev` run. Not measured before it
# shipped: one observation, and the cause (length or the empty-list reading) is not told apart.
# `generate-verify-harness-21` (issue #799 follow-up): §6 of the runner-output contract, which this
# reviewer reads, admits JSON whitespace (a line feed and a carriage return included) wherever
# JSON does, in any key order; refuses no byte of a key but `\`; and says exactly
# when `__read_case` refuses. A refusal the documents state stays a finding where the expression
# that decides it overflows, unless what overflows is an array's extent or a count of its
# elements. The audit behind it (#799 issuecomment-7508351436) read five `minor` harness failures
# holding 11 findings: 4 real (3 overflows at about 2^31 argv tokens, which no launch delivers,
# and a CR rejection the producer introduced), 3 false (a raw 0xFF in a key twice, a key with a
# trailing blank) and 4 unclear (a line feed inside the object twice, a linear column search
# against the Cost bullet twice). Not measured before it shipped.
# `generate-verify-harness-22` (issue #816, W-1): a phase's name in the runner-output contract.
# `source-review-harness-22` is that version under the phase's own name (issue #816).
SOURCE_REVIEW_HARNESS_CONTRACT_VERSION = "source-review-harness-22"
# `VALIDATE_JUDGE_CONTRACT_VERSION` (last `validate-judge-11`) went with the `Validate.judge`
# substep in issue #724 PR-2: `Validate` has no reading leaf, and its tuple is the two
# deterministic versions alone (`tools/derivation.py`).

# Schema-violation repair is a bounded in-conversation continuation (warm `--resume
# --fork-session`): the producer sees its own prior answer plus the violation excerpt and
# re-emits. Two turns caps the cost; exhaustion fails the substep with the terminal category
# recorded, never a silent "no bundle".
MAX_BUNDLE_REPAIR_TURNS = 2

# The first line of every host-rendered pure launch prompt (`-p` body). The host anchors pure
# detection on this being the very first line (`startswith`), so a prompt that merely mentions
# the string inside its body never reads as pure, and a pure request whose prompt does not open
# with it is rejected. Defined HERE, once, so `orchestration_runtime.py` and
# `validate_pipeline_semantics.py` import the ONE literal — the pure prompt templates pin their
# line 0 against it via a parity test. The slim-repair sentinel, whose anchor this mirrored, was
# COPIED into each module instead; it survives in the validator alone, for the pre-Z4 records it
# still has to classify (issue #171). A change here is a prompt-contract change (bump
# `LEAF_PROMPT_CONTRACT_VERSION`).
PURE_PROMPT_SENTINEL = "Pure-function leaf turn (host-mediated)"

# Data-only fence around an untrusted document inlined into a pure launch prompt (`tests.md`,
# `controlled_spec.md`, the IR, the bundle under repair). The prompt directs the closed-context
# leaf not to use tools; Claude enforces that transport strictly, while Codex runs inside its
# read-only sandbox. An injected instruction can therefore at most
# corrupt the returned bundle content (caught downstream by `validate_bundle` / the gates /
# verify), never gain repository write authority. The fence also tells the model to treat the
# span as DATA and, load-bearingly, marks the region for the gate-allowlist lint's scan carve-out
# (a `validate_pipeline_semantics --stage` string legitimately appearing inside an inlined doc
# must not fail-close the launch). The host neutralizes any embedded copy of these markers in a
# document body before fencing it.
PURE_DOC_FENCE_BEGIN = "----- BEGIN PURE INPUT DOCUMENT (data only) -----"
PURE_DOC_FENCE_END = "----- END PURE INPUT DOCUMENT -----"

# The `leaf_mode` value that selects the pure-function path. Single source (imported by
# orchestration_runtime and validate_pipeline_semantics) so the sentinel cannot drift between
# the producer and the validators — a typo in one inlined `"pure"` literal would silently split
# the detection. A `PURE_CAPABILITY_MODE = "pure_readonly"` tag stood beside it for the
# capability document a pure launch stamped; that document is deleted (issue #171 PR-2).
PURE_LEAF_MODE = "pure"


def is_pure_request(request_payload: Any) -> bool:
    """True when a launch request selects the pure-function path (`leaf_mode == "pure"`,
    case/space-insensitively). THE single detection predicate — orchestration_runtime and
    validate_pipeline_semantics both delegate here so the producer and the validators cannot
    disagree about what "pure" is. An absent/other `leaf_mode` is not a pure request: since Z4
    (issue #171) it means a deterministic substep or a malformed request."""
    if not isinstance(request_payload, dict):
        return False
    return str(request_payload.get("leaf_mode", "")).strip().lower() == PURE_LEAF_MODE


# --------------------------------------------------------------------------------------
# The `workshop leaf` (issue #534; `docs/design/producer_workshop_leaf.md`): a PRODUCING leaf
# that edits a host-seeded work tree and reaches its substep's host operations through the
# wrapper's MCP endpoint (`tools/workshop_mcp.py`), instead of returning one document. It shares the
# pure leaf's host-rendered prompt and its launch-record shape — no write authority under the
# checkout, the host writes every artifact from the snapshot after the leaf exits — and differs
# in what it holds: file tools confined to its tree, and the wrapper.
# --------------------------------------------------------------------------------------

#: The `leaf_mode` value that selects the workshop path.
WORKSHOP_LEAF_MODE = "workshop"

#: The PRODUCING pairs a workshop leaf may serve. Step 1 of the design note's migration order
#: adopted `generate.generate`, step 2 `test_contract.generate`. A producing lineage is served the
#: wrapper's operations over a per-launch MCP endpoint.
WORKSHOP_PRODUCING_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("generate", "generate"), ("test_contract", "generate")})

#: The JUDGING pairs a workshop leaf may serve (step 3; adopted 2026-10-25): the READING kind —
#: a seeded tree, file tools, NO wrapper operation and no endpoint, one output document at the
#: tree root (`docs/ORCHESTRATION.md` §workshop leaf). A reviewer's contract already forbids
#: running a validator or a gate, so there is nothing for an endpoint to serve. The third pair,
#: `validate.judge`, went with the substep in issue #724 PR-2.
WORKSHOP_READING_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("test_contract", "verify"), ("source_review", "verify"), ("source_review", "confirm"),
    ("test_contract", "dispute")})

#: The phases whose failure the `escalate` diagnostician may be launched for — the keys of
#: `orchestration_runtime.STEP_REQUIRED_CHILD_AGENT` but `compile`, whose failures are the
#: operator's (asserted equal by `test_workshop_launch`); spelled here because this module must not import the runtime.
DIAGNOSE_STEPS: frozenset[str] = frozenset(
    {"test_contract", "generate", "source_review", "build", "validate"})
#: The diagnostician's substep token (`orchestration_runtime.DIAGNOSE_SUBSTEP`).
DIAGNOSE_SUBSTEP = "diagnose"
#: The diagnostician's pairs (`orchestration_runtime.DIAGNOSE_LAUNCH_PAIRS`): the READING kind
#: by construction since issue #534 PR-J4-a — a seeded tree holding `diagnosis.json`, file
#: tools, no operation, one output document (`directive.json`). Not a substep an operator
#: assigns (`tools/llm_config.py` serves it from `defaults`), so the config's
#: `WORKSHOP_READING_SUBSTEPS` does not mirror it.
WORKSHOP_DIAGNOSE_PAIRS: frozenset[tuple[str, str]] = frozenset(
    (step, DIAGNOSE_SUBSTEP) for step in DIAGNOSE_STEPS)

#: Every READING pair a workshop launch may serve: the judges and the diagnostician.
WORKSHOP_READING_LAUNCH_PAIRS: frozenset[tuple[str, str]] = (
    WORKSHOP_READING_PAIRS | WORKSHOP_DIAGNOSE_PAIRS)

#: Every `(step, substep)` pair a workshop leaf may serve (`tools/llm_config.py` refuses any
#: other entry, and mirrors this table minus `WORKSHOP_DIAGNOSE_PAIRS` as `WORKSHOP_LEAF_SUBSTEPS`).
WORKSHOP_LAUNCH_PAIRS: frozenset[tuple[str, str]] = (
    WORKSHOP_PRODUCING_PAIRS | WORKSHOP_READING_LAUNCH_PAIRS)


def is_workshop_reading_pair(step: Any, substep: Any) -> bool:
    """True when `(step, substep)` is one of `WORKSHOP_READING_LAUNCH_PAIRS` (a judge or the
    diagnostician), case/space-insensitively: the one predicate that says which KIND a
    workshop launch of that pair is."""
    return (str(step or "").strip().lower(),
            str(substep or "").strip().lower()) in WORKSHOP_READING_LAUNCH_PAIRS


#: The producing pairs whose claude launch holds a shell of its own (issue #816): the author of
#: the IR writes it with a generator script, and the author of the source (W-2c) tests it with
#: drivers and cases of its own, since it is shown no test. A codex leaf holds its own shell on
#: every pair.
WORKSHOP_SHELL_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("test_contract", "generate"), ("generate", "generate")})


def is_workshop_shell_pair(step: Any, substep: Any) -> bool:
    """True when `(step, substep)` is one of `WORKSHOP_SHELL_PAIRS`, case/space-insensitively."""
    return (str(step or "").strip().lower(),
            str(substep or "").strip().lower()) in WORKSHOP_SHELL_PAIRS


#: The first line of every host-rendered workshop launch prompt, anchored as the pure sentinel
#: is (`startswith`). A distinct literal, so a record's prompt says which of the two leaf
#: models it was written for and the validators compare that against the request.
WORKSHOP_PROMPT_SENTINEL = "Workshop leaf turn (host-seeded work tree)"

#: The system prompt a workshop leaf runs under (`--system-prompt`), which replaces the CLI's
#: default because the default carries per-machine DYNAMIC sections (cwd, environment, memory
#: paths, git status). It takes them out of the system prompt but not out of the request: the
#: CLI still adds text of its own (`docs/ORCHESTRATION.md`, issue #454). A change here is a
#: prompt-contract change (`LEAF_PROMPT_CONTRACT_VERSION`).
WORKSHOP_SYSTEM_PROMPT = (
    "You are the producer of a host-mediated workflow, working in a host-seeded work tree. "
    "Your file tools reach that tree and nothing else; you hold no shell. The host runs the "
    "operations you ask for through the host's operation tools and judges your tree after you "
    "finish. The user message is your complete task."
)

#: The system prompt of a producing lineage that holds a shell (`WORKSHOP_SHELL_PAIRS`).
WORKSHOP_SHELL_SYSTEM_PROMPT = (
    "You are the producer of a host-mediated workflow, working in a host-seeded work tree with "
    "file tools and a shell. The host runs the operations you ask for through the host's "
    "operation tools and judges your tree after you finish. The user message is your complete "
    "task."
)

#: The system prompt a READING workshop leaf (a judging substep, step 3) runs under. Its own
#: text because the producer's names the host's operation tools, which a reading lineage is not
#: served.
WORKSHOP_READER_SYSTEM_PROMPT = (
    "You are a reviewer of a host-mediated workflow, working in a host-seeded work tree. Your "
    "file tools reach that tree and nothing else; you hold no shell and run no operation. The "
    "host reads the one document you write and judges nothing else. The user message is your "
    "complete task."
)

#: The lineage-home directory of each provider that runs a workshop leaf, keyed by PROVIDER
#: (issue #534 PR-J3-b): its CLI's backend token (`workshop_tree.LINEAGE_BACKENDS`). The one
#: place the provider-to-dirname mapping lives: the conductor's `_workshop_backend` and
#: `record_launch`'s workshop block read it.
WORKSHOP_LINEAGE_BACKENDS: dict[str, str] = {
    "claude_cli": "claude",
    "codex_cli": "codex",
}

#: What a claude workshop leaf's file tools are: the reader row's opening, and the producer
#: row's before it names the wrapper.
_CLAUDE_FILE_TOOLS_TEXT = ("You have no shell: your file tools (Read, Write, Edit, Glob, Grep) "
                           "reach your work tree and nothing else.")

#: What a workshop launch prompt's `<tool_surface>` slot says the leaf holds, by the provider
#: the launch request names (`workshop_provider`): the one sentence of the contract that
#: differs by transport (`docs/design/producer_workshop_leaf.md` §Provider neutrality). A
#: provider with no row cannot serve a workshop launch (`_render_leaf_launch_prompt` refuses it).
WORKSHOP_TOOL_SURFACE_TEXT: dict[str, str] = {
    "claude_cli": (_CLAUDE_FILE_TOOLS_TEXT[:-1]
                   + ", and the host's operations are the `wrapper` MCP server's tools "
                     "(`mcp__wrapper__<operation>`)."),
    "codex_cli": ("Your shell and patch tools run with your work tree as the working directory, "
                  "and the host reads your tree and nothing else you write. A command you run "
                  "there is not one of the host's operations: those are the `wrapper` MCP "
                  "server's tools (`mcp__wrapper__<operation>`)."),
}

#: The same row of a producing pair whose claude launch holds a shell (`WORKSHOP_SHELL_PAIRS`).
#: The codex row is the producing one: a codex leaf holds its own shell on every pair.
WORKSHOP_SHELL_TOOL_SURFACE_TEXT: dict[str, str] = {
    "claude_cli": ("Your file tools (Read, Write, Edit, Glob, Grep) and your shell (Bash) run "
                   "with your work tree as the working directory, and the host reads your tree "
                   "and nothing else you write. A command you run there is not one of the "
                   "host's operations: those are the `wrapper` MCP server's tools "
                   "(`mcp__wrapper__<operation>`)."),
    "codex_cli": WORKSHOP_TOOL_SURFACE_TEXT["codex_cli"],
}

#: The token budget codex applies to a direct `exec` result (and, by default, to each
#: `exec_command` / `write_stdin` / `wait` output): an output over it reaches the model with its
#: middle removed. Measured on codex-cli 0.164.0 (`test_bwrap_simulation.CodexReadingLeafCliTests`
#: MR5-e), as is the next constant.
CODEX_EXEC_OUTPUT_BUDGET_TOKENS = 10_000

#: How codex counts a token of command output: `original_token_count == ceil(bytes / 4)` on
#: every command measured (MR5-e (vi)), and the budget is spent in that
#: unit (MR5-e (vii): at the default budget 40,000 bytes arrive whole, 40,001 cut).
CODEX_BYTES_PER_TOKEN = 4

#: The token budget a codex READING launch works under (issue #816 stage D). The host raises the
#: CLI's own bound on what it keeps of a tool output with `tool_output_token_limit`
#: (`codex_workshop_overrides(reading=True)`), and the leaf raises the `exec` result's budget,
#: which no setting of the host reaches, with `CODEX_READ_EXEC_PRAGMA`. Measured on codex-cli
#: 0.177.4 (MR6): with both, an output of this many tokens arrives whole; with the pragma
#: alone about 48,000 bytes do, and with the setting alone `CODEX_EXEC_OUTPUT_BUDGET_TOKENS`.
#: Why it is raised: every request of a launch carries the whole conversation again, so the
#: input a review costs grows with the number of reads, and at 20,000 bytes a page one review of
#: a 510,000-byte tree took 36 to 39 requests.
CODEX_READ_BUDGET_TOKENS = 40_000

#: The first line of a reading leaf's `exec` script, which raises that `exec` result's budget.
CODEX_READ_EXEC_PRAGMA = f'// @exec: {{"max_output_tokens": {CODEX_READ_BUDGET_TOKENS}}}'

#: The byte rule the host applies to a codex reading lineage's own capture of each command
#: (`workflow_conductor.Conductor._run_leaf_reviewer_substep`, issue #547) and to the
#: texts of each output of its rollout together: past it, an output cannot have reached the model whole under the raised budget.
#: An output between the default budget and this one, printed without the pragma, carries the
#: cut marks in the rollout, which the scan reads.
CODEX_READ_BUDGET_BYTES = CODEX_READ_BUDGET_TOKENS * CODEX_BYTES_PER_TOKEN

#: The size the codex reader row tells a leaf to keep each command's output under, and the page
#: of the host's reading helper (`CODEX_READ_HELPER_TEXT`): three quarters of the byte rule, so
#: that a page still arrives whole beside what a script prints with it.
CODEX_READ_ADVICE_BYTES = CODEX_READ_BUDGET_BYTES * 3 // 4

#: The tree name of the host's reading helper, a seed of every codex READING tree (issue #534
#: PR-J3-a): a host-placed name like `CONTRACT.md`, so it is reserved, re-placed on a warm
#: launch, and carried by no snapshot.
CODEX_READ_HELPER_NAME = "read.py"

#: The helper itself: a stdlib-only script that pages the named files of the tree by whole
#: lines, one after the other, so that everything ONE call prints — the lines and its own
#: `== read.py` lines — is under `CODEX_READ_ADVICE_BYTES` UTF-8 bytes, and says the command for
#: the next page. It makes compliance with the reader row the default; it replaces nothing the
#: host checks: its output is a command's output like any other, and the host's byte rule and
#: rollout scan read it so. The cap is the only number of more than one digit in the text
#: (pinned in `test_codex_read_helper`).
CODEX_READ_HELPER_TEXT = f'''"""Page files of this work tree: python3 read.py <file>[:<first-line>] ...

Prints the named files in order, by whole lines (each from <first-line>, default 1), while
everything one call prints stays under {CODEX_READ_ADVICE_BYTES} bytes. Lines starting `== read.py` say
which file and lines follow or ended, and the command for the next page. Written by the host;
reads, never writes."""
import os
import sys

CAP = {CODEX_READ_ADVICE_BYTES}


def say(text):
    return ("== read.py " + text + "\\n").encode("utf-8", "replace")


def load(arg):
    name, colon, number = arg.rpartition(":")
    if not colon or not number.isdecimal():
        name, number = arg, "1"
    first = int(number)
    if first < 1:
        raise ValueError(name + ": <first-line> must be 1 or more")
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise ValueError(name + ": cannot be read (" + (exc.strerror or "error") + ")")
    parts = data.split(b"\\n")
    lines = [part + b"\\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    if lines and first > len(lines):
        raise ValueError(name + ": line " + str(first) + " is past the end ("
                         + str(len(lines)) + " lines)")
    return name, first, lines


def pieces(name, first, lines, rest):
    piece = CAP // 4
    size = len(lines[first - 1].rstrip(b"\\n"))
    line = "sed -n '" + str(first) + "p' " + name + " | cut -b "
    after = ([name + ":" + str(first + 1)] if first < len(lines) else []) + rest
    return say(name + ": line " + str(first) + " is " + str(size) + " bytes, too long for one "
               + "page; read it in pieces, one command each: `" + line + "1-" + str(piece)
               + "`, then `" + line + str(piece + 1) + "-" + str(2 * piece)
               + "`, and so on to byte " + str(size) + "; after it: "
               + ("python3 read.py " + " ".join(after) if after else "end of all files"))


def main(args):
    if not args:
        sys.stdout.buffer.write(say("usage: python3 read.py <file>[:<first-line>] ..."))
        return 2
    out = []
    room = CAP
    status = 0
    for at, arg in enumerate(args):
        rest = args[at + 1:]
        try:
            name, first, lines = load(arg)
        except ValueError as exc:
            name, lines, head, status = "", [], say(str(exc)), 2
        else:
            total = len(lines)
            head = say(name + (": empty file" if not total else
                               ": from line " + str(first) + " of " + str(total)))
        # What the last line of this call can need: the next command names the files left.
        keep = len(say(": lines of ; next: python3 read.py end of all files" + arg * 3
                       + " ".join(rest) + str(CAP) * 4))
        k = end = first - 1 if lines else 0
        room -= len(head) + keep
        while k < len(lines) and len(lines[k]) < room:
            room -= len(lines[k])
            k += 1
        room += keep
        if lines and k == end:
            if out:
                out.append(say("next: python3 read.py " + " ".join(args[at:])))
            else:
                out.append(pieces(name, first, lines, rest))
            break
        if room < keep:
            out.append(say("next: python3 read.py " + " ".join(args[at:])))
            break
        out += [head] + lines[end:k]
        if k < len(lines):
            out.append(say(name + ": lines " + str(first) + "-" + str(k) + " of "
                           + str(len(lines)) + "; next: python3 read.py "
                           + " ".join([name + ":" + str(k + 1)] + rest)))
            break
        if lines:
            if not lines[-1].endswith(b"\\n"):
                out.append(b"\\n")
            tail = say(name + ": lines " + str(first) + "-" + str(k) + " of "
                       + str(len(lines)) + "; end of file")
            out.append(tail)
            room -= len(tail)
    else:
        out.append(say("end of all files"))
    sys.stdout.buffer.write(b"".join(out))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''

#: The `<tool_surface>` sentence of a READING workshop launch, keyed by provider as
#: `WORKSHOP_TOOL_SURFACE_TEXT` is. A provider with no row cannot serve a reading launch, and
#: `tools/llm_config.py` refuses a judging workshop entry on a provider this table does not name.
#: Each row carries that transport's PAGING rule, which differs and is measured (step 3 PR-J2,
#: `test_bwrap_simulation.CodexReadingLeafCliTests` MR5-c / MR5-e): claude's `Read` stops at a
#: token cap and says so; codex cuts the MIDDLE of an output over any of its budgets, so its last
#: line is the file's last line — the claude rule ("continue from the last line it returned")
#: would read as done there. A row's sentence about reading is a request only: on codex the host
#: also refuses a `pass` written in a turn whose commands printed more than the raised budget or reached
#: the model cut (issue #547, `tools/codex_rollout.py`), which is what the row's last sentence
#: states. The `codex_cli` row rests on MR5-a (no `mcp__` tool on the reading argv) and MR5-b (a
#: command-written document assembles).
WORKSHOP_READER_TOOL_SURFACE_TEXT: dict[str, str] = {
    "claude_cli": (_CLAUDE_FILE_TOOLS_TEXT
                   + " A read of a file may stop before the end of the file and say so; "
                     "continue from the last line it returned until you reach the end."),
    "codex_cli": ("Your shell and patch tools run with your work tree as the working directory, "
                  "and the host reads the one document you write there and nothing else. You "
                  "are served no host operation: no `wrapper` server exists on this lineage, "
                  "and a command you run is not a check the host counts. Read the files "
                  f"through the host's helper, `python3 {CODEX_READ_HELPER_NAME} <file> "
                  "<file> ...`, naming in one command every file you are to read: it prints them "
                  "in order, a page per call, and each page ends with the command for the next; "
                  "run that command until it says `end of all files`. Write each of these calls "
                  "as an `exec` of its own, with this first line, which raises the budget of "
                  "what the `exec` prints:\n\n```\n"
                  f"{CODEX_READ_EXEC_PRAGMA}\n"
                  f"text((await tools.exec_command({{cmd: \"python3 {CODEX_READ_HELPER_NAME} "
                  "<file> <file> ...\"})).output);\n```\n\n"
                  f"A page is under {CODEX_READ_ADVICE_BYTES:,} bytes, so it reaches you whole "
                  "that way. Pass no other `max_output_tokens` or `max_tokens`, print one page "
                  f"per `exec`, and do not `cat` or `sed` a file whole. `{CODEX_READ_HELPER_NAME}`"
                  " is a host seed like `CONTRACT.md` — the host placed it, though the list of "
                  "seeds in your work-tree contract does not name it: do not edit it. Why: "
                  "everything an `exec` prints, all its `text()` together, reaches you through a "
                  f"token budget ({CODEX_EXEC_OUTPUT_BUDGET_TOKENS:,} tokens without that first "
                  f"line; a token here is {CODEX_BYTES_PER_TOKEN} bytes), and an output over its "
                  "budget arrives with its MIDDLE removed: the first and last lines, and a "
                  "`…N tokens truncated…` marker where the rest was cut, usually under a "
                  "`Warning: truncated output (original token count: N)` header. That holds for "
                  "a `cat`, a `sed`, an `rg` and a script of your own alike; the rows between "
                  "the kept head and tail were never shown to you, and a cut output is a read "
                  "you have not made. Read for yourself: what a "
                  "sub-agent reads is never shown to you. The host reads its own record of what "
                  "each command printed and of what reached you: a `pass` written in a turn in "
                  f"which any command's output exceeded {CODEX_READ_BUDGET_BYTES:,} "
                  "bytes, any output reached you cut, or a read was delegated to a sub-agent is "
                  "refused, and the review is run again from the seeds with those reads named."),
}

#: The MCP server name the wrapper is registered under in `--mcp-config`. The CLI names its
#: tools `mcp__<server>__<tool>`, and `--allowedTools mcp__<server>` grants all of them.
WORKSHOP_MCP_SERVER_NAME = "wrapper"

#: The built-in tools a workshop leaf holds (`--tools`). File tools only: `--restricted`
#: confines them to the working directory, which is the tree.
WORKSHOP_FILE_TOOLS: tuple[str, ...] = ("Read", "Write", "Edit", "Glob", "Grep")
#: The built-in tools of a claude lineage that holds a shell (`WORKSHOP_SHELL_PAIRS`).
WORKSHOP_SHELL_TOOLS: tuple[str, ...] = (*WORKSHOP_FILE_TOOLS, "Bash")


#: The hosts a workshop leaf's CLI process may reach from inside its network namespace (issue
#: #534 step 4), by CLI family: each family's API host and its OAuth host, `host:port`, matched
#: exactly by the host half of `tools/leaf_netns.py`. Claude: `api.anthropic.com` (the API) and
#: `platform.claude.com` (OAuth token exchange and refresh for a claude.ai account; the Claude
#: Code network-configuration page, and the binary's `https://platform.claude.com/v1/oauth/token`).
#: Codex: `chatgpt.com` (the ChatGPT-auth backend, `https://chatgpt.com/backend-api/codex`),
#: `auth.openai.com` (its token refresh) and `api.openai.com` (API-key auth). Not operator
#: configurable. A host a CLI was seen to attempt — codex's `ab.chatgpt.com`, `github.com`,
#: `api.github.com` and four `sdmntpr*.oaiusercontent.com` hosts; claude's telemetry intake — is
#: refused and logged: a host is admitted only on a run's evidence that a turn cannot finish
#: without it (operator decision D2 on issue #534). The billed codex run that D2 named
#: (`orch_20261029T090117Z_7d72eca0`, codex-cli 0.165.0) passed with every one of its five
#: launches refused `ab.chatgpt.com` and the `oaiusercontent.com` hosts, and attempted no GitHub
#: host. `docs/RUNBOOK.md` says how to read `net_routes.jsonl` for it.
WORKSHOP_CLI_ENDPOINTS: dict[str, tuple[str, ...]] = {
    "claude": ("api.anthropic.com:443", "platform.claude.com:443"),
    "codex": ("chatgpt.com:443", "auth.openai.com:443", "api.openai.com:443"),
}


def is_workshop_request(request_payload: Any) -> bool:
    """True when a launch request selects the workshop path (`leaf_mode == "workshop"`,
    case/space-insensitively). The workshop twin of `is_pure_request`, and like it the single
    detection predicate the producer and the validators share."""
    if not isinstance(request_payload, dict):
        return False
    return str(request_payload.get("leaf_mode", "")).strip().lower() == WORKSHOP_LEAF_MODE


def is_host_rendered_request(request_payload: Any) -> bool:
    """True for a pure OR a workshop request: a launch whose prompt the host renders from a
    template and whose artifacts the host writes after the leaf exits. The question every
    launch-record carve-out that is about "the leaf holds no write authority" asks; a question
    about what the leaf HOLDS (no tool at all) asks `is_pure_request`."""
    return is_pure_request(request_payload) or is_workshop_request(request_payload)


def workshop_mcp_config_json(url: str) -> str:
    """The `--mcp-config` JSON string naming the wrapper's endpoint for one launch."""
    return json.dumps({"mcpServers": {WORKSHOP_MCP_SERVER_NAME: {"type": "http", "url": url}}},
                      sort_keys=True)

# A JSON `null` is a PRESENT value, not an absent key. The two are distinguished with an
# explicit sentinel (the `tools/codegen_bundle.py` idiom) so an envelope carrying
# `"result": null` falls through to its own handling instead of being read as "no key".
_MISSING = object()


# --------------------------------------------------------------------------------------
# Launch flags
# --------------------------------------------------------------------------------------

def workshop_leaf_flags(mcp_config_json: str | None, *, reading: bool = False,
                        shell: bool = False) -> list[str]:
    """The `claude -p` flags of a `workshop leaf` (issue #534). A fresh list per call.

    `reading=True` is the READING kind (a judging substep, step 3): no `mcp_config_json` (a
    reading lineage is served no endpoint), so `--mcp-config` and `--allowedTools
    mcp__wrapper` are dropped and `--strict-mcp-config` is kept, so no MCP server from any
    configuration is loaded; the system prompt is `WORKSHOP_READER_SYSTEM_PROMPT`. Everything
    else is the producer's set below. A producing call without the JSON, or a reading call with
    it, is refused: the two must agree or a reviewer would hold the wrapper, or a producer lack
    it.

    `shell=True` is a producing lineage that holds a shell (`WORKSHOP_SHELL_PAIRS`, issue #816):
    `--restricted`, which removes every code-running tool, is replaced by `--setting-sources ""`,
    which keeps out the same settings and instruction files, and `Bash` joins `--tools` and
    `--allowedTools`. What bounds the shell and the file tools is the lineage's `bwrap` profile,
    the same as without it (measured on CLI 2.1.341, unbilled: the record is issue #816's
    comment 7576890796; `WorkshopLeafCliTests` M8).

    Measured on CLI 2.1.309 against a loopback API stand-in and a loopback wrapper endpoint
    (`tools/tests/test_bwrap_simulation.py` `WorkshopLeafCliTests`, unbilled):

    - `--restricted` as for the pure leaf (the operator's settings FILES are ignored), and
      here load-bearing in two more ways: it removes every code-running built-in tool, and it
      CONFINES the file tools to the working directory, which is the tree (a `Write` to
      `<tree>/../x` or to the CLI's own `config/` is refused, "outside ... --restricted
      confines the file tools to the working directory"). It also keeps out every instruction
      file the CLI discovers by itself — `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`
      and `.claude/settings.json` in the tree, `CLAUDE.md` in `CLAUDE_CONFIG_DIR` — on a cold
      launch and on a warm resume (M2: none of five planted markers reached a request; with
      `--restricted` removed, all five did). No `--setting-sources` is needed beside it.
    - `--system-prompt <WORKSHOP_SYSTEM_PROMPT>` for the reason the pure leaf takes its own.
    - `--tools Read,Write,Edit,Glob,Grep` (`WORKSHOP_FILE_TOOLS`): the built-in tool list. The
      wrapper's MCP tools survive it (M5: the request lists the five file tools and
      `mcp__wrapper__<op>`).
    - `--mcp-config <json> --strict-mcp-config`: the wrapper's endpoint for this launch, and
      no other MCP server from any configuration (M3: `initialize`, `tools/list` and
      `tools/call` reach the endpoint, JSON — not SSE — responses accepted).
    - `--permission-mode acceptEdits --permission-prompts none --allowedTools mcp__wrapper`
      (M4): `acceptEdits` lets the file tools write inside the working directory with no
      prompt; an MCP call needs approval under every mode, and with `--permission-prompts
      none` nobody can give it, so it is denied unless `--allowedTools mcp__wrapper` grants
      the server's tools (measured: denied with the first two flags alone, and under
      `dontAsk`; executed with the grant).
    - `--disable-slash-commands`, `--output-format json` as for the pure leaf.

    It drops `--safe-mode`, which disables MCP servers, and `--tools ""`. The leaf runs with
    `CLAUDE_CONFIG_DIR` set to its lineage's private `config/` (`orchestration_runtime.
    _prepare_claude_workshop_home`), so the CLI's global config, transcripts and caches of this
    lineage live there and the operator's `~/.claude` is not bound at all; the operator's
    credentials file is bound over `config/.credentials.json`, read-write, so a leaf's token
    refresh reaches the host: the CLI writes its credential store by staging and rename, the
    rename onto the bound file fails `EBUSY`, and the writer then writes in place onto the
    bound inode (read off CLI 2.1.319). A host-side rename during a launch leaves the leaf a
    stale inode (issue #616; the conductor detects it and re-launches once)."""
    if reading:
        if mcp_config_json is not None or shell:
            raise ValueError("workshop_leaf_flags: a reading lineage is served no endpoint "
                             "and no shell")
        return ["--restricted", "--system-prompt", WORKSHOP_READER_SYSTEM_PROMPT,
                "--tools", ",".join(WORKSHOP_FILE_TOOLS), "--strict-mcp-config",
                "--permission-mode", "acceptEdits", "--permission-prompts", "none",
                "--disable-slash-commands", "--output-format", "json"]
    if not isinstance(mcp_config_json, str) or not mcp_config_json.strip():
        raise ValueError("workshop_leaf_flags requires the wrapper's --mcp-config JSON")
    if shell:
        head = ["--setting-sources", "", "--system-prompt", WORKSHOP_SHELL_SYSTEM_PROMPT]
        tools, allowed = WORKSHOP_SHELL_TOOLS, f"mcp__{WORKSHOP_MCP_SERVER_NAME},Bash"
    else:
        head = ["--restricted", "--system-prompt", WORKSHOP_SYSTEM_PROMPT]
        tools, allowed = WORKSHOP_FILE_TOOLS, f"mcp__{WORKSHOP_MCP_SERVER_NAME}"
    return [*head,
            "--tools", ",".join(tools),
            "--mcp-config", mcp_config_json, "--strict-mcp-config",
            "--permission-mode", "acceptEdits", "--permission-prompts", "none",
            "--allowedTools", allowed,
            "--disable-slash-commands", "--output-format", "json"]


def workshop_mcp_url(mcp_config_json: str) -> str:
    """The wrapper endpoint's URL out of `workshop_mcp_config_json`'s JSON: the one value the
    codex launch carries (`codex_workshop_overrides`), so both CLIs are handed one endpoint
    description."""
    try:
        url = json.loads(mcp_config_json)["mcpServers"][WORKSHOP_MCP_SERVER_NAME]["url"]
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"not a workshop --mcp-config JSON: {mcp_config_json!r}") from exc
    if not (isinstance(url, str) and url.startswith("http://127.0.0.1:")):
        raise ValueError(f"the wrapper endpoint is a loopback http URL (got {url!r})")
    return url


def codex_workshop_overrides(mcp_config_json: str | None, *,
                             reading: bool = False) -> list[str]:
    """The `--config` overrides a codex `workshop leaf` launch adds on BOTH subcommands (issue
    #534 step 2 PR-2). A fresh list per call. Measured on codex-cli 0.164.0 against a loopback
    Responses-API stand-in and the real wrapper endpoint (unbilled;
    `tools/tests/test_bwrap_simulation.py` `CodexWorkshopLeafCliTests`, MX2):

    - `mcp_servers.wrapper.url="<url>"`: the wrapper's streamable-HTTP endpoint for this launch,
      the per-launch twin of claude's `--mcp-config` (`initialize`, `tools/list` and
      `tools/call` reach `tools/workshop_mcp.py`; no `features.*` flag is needed for it).
    - `approval_policy="never"`: no command or patch waits for an approver (`codex exec`'s own
      default, pinned rather than inherited), and a command that asks to escalate is refused
      (MX3). Under `sandbox_mode="danger-full-access"` (issue #795) a wrapper call needs no
      per-server approval override: it reaches the wrapper without one (measured on
      codex-cli 0.174.0, MX2 and MX5). Were a later CLI to ask for approval again, every
      wrapper call would fail ("MCP tool call requires approval, but approval policy is
      never", as under `workspace-write`), which MX2 shows red; the override that answered it
      then was `mcp_servers.wrapper.default_tools_approval_mode="approve"`.
    - `features.apps=false`: the CLI otherwise starts its own `codex_apps` MCP client, which
      connects to the vendor's connector service with the operator's credential at every
      launch (measured: an `initialize` refused with HTTP 451 from outside the loopback) — an
      MCP server the launch did not name, as `--strict-mcp-config` keeps one out for claude.
    - `web_search="disabled"` (issue #534 step 4): the provider-side web search tool runs on the
      vendor's machines over the one endpoint the leaf's network namespace admits, so the
      namespace cannot see it; the vendor's configuration reference: `"disabled"` "to remove
      the tool" (default `"cached"`; the `features.web_search*` and `tools.web_search` keys are
      the deprecated or per-tool forms). A loopback stand-in offers no web search tool under
      any of these values (measured on codex-cli 0.165.0, `"live"` included), so the pin is on
      the argv, not on a captured request.

    The tool surface the CLI then offers the model is its own (measured on 0.164.0 with a model
    the stand-in does not describe): a `functions` namespace — a JavaScript `exec` tool, `wait`
    and `request_user_input` — whose `exec` reaches nested tools (`exec_command`,
    `apply_patch`, `view_image`, … and, as "deferred" nested tools, the wrapper's
    `mcp__wrapper__<op>`), and a `collaboration` namespace of sub-agent tools (`spawn_agent`,
    `send_message`, `wait_agent`, …; `features.multi_agent=false` does not remove it). The
    launch prompt names the wrapper's tools by their name (`WORKSHOP_TOOL_SURFACE_TEXT`).

    `reading=True` (a judging substep, step 3) takes no `mcp_config_json`, keeps only the
    three overrides that do not name the wrapper, and adds `tool_output_token_limit`
    (`CODEX_READ_BUDGET_TOKENS`). Measured on 0.164.0 (step 3 PR-J2,
    `test_bwrap_simulation.CodexReadingLeafCliTests`): the lineage offers no `mcp__` tool
    (MR5-a), a document a command writes at the tree root assembles (MR5-b), and `exec
    resume` continues the thread under the same overrides (MR5-d)."""
    if reading:
        if mcp_config_json is not None:
            raise ValueError("codex_workshop_overrides: a reading lineage is served no "
                             "endpoint")
        return ["--config", 'approval_policy="never"', "--config", "features.apps=false",
                "--config", 'web_search="disabled"',
                "--config", f"tool_output_token_limit={CODEX_READ_BUDGET_TOKENS}"]
    if mcp_config_json is None:
        raise ValueError("codex_workshop_overrides requires the wrapper's --mcp-config JSON")
    url = workshop_mcp_url(mcp_config_json)
    server = f"mcp_servers.{WORKSHOP_MCP_SERVER_NAME}"
    return ["--config", 'approval_policy="never"',
            "--config", "features.apps=false",
            "--config", 'web_search="disabled"',
            "--config", f"{server}.url={json.dumps(url)}"]


# --------------------------------------------------------------------------------------
# Result-envelope parsing
# --------------------------------------------------------------------------------------

class ResultEnvelope(NamedTuple):
    """The parsed `claude -p --output-format json` result envelope.

    `parsed` is True only when stdout was a JSON object. Every payload field is the raw
    value via `.get(key, _MISSING)`, so an absent key is `_MISSING` and a present `null`
    is `None` — the two are never conflated. `parse_error` carries a short reason when the
    envelope itself could not be read (empty stdout, non-JSON, non-object); it is None on a
    well-formed envelope regardless of what the model answered inside `result`.
    """
    parsed: bool
    result: Any
    is_error: Any
    model: Any
    usage: Any
    session_id: Any
    raw: Any
    parse_error: "str | None"


# The `modelUsage` row keys that identify the PRIMARY model, against the top-level `usage`
# block's own names. The envelope reports `usage` for one model and `modelUsage` for every
# model the leaf ran, so the row that equals `usage` names the one that answered.
_PRIMARY_MODEL_MATCH: tuple[tuple[str, str], ...] = (
    ("inputTokens", "input_tokens"),
    ("outputTokens", "output_tokens"),
    ("cacheReadInputTokens", "cache_read_input_tokens"),
    ("cacheCreationInputTokens", "cache_creation_input_tokens"),
)


def _is_count(value: Any) -> bool:
    """A token count: an `int` that is not a `bool` (`True` is an `int` in Python)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _resolve_model(envelope: dict) -> Any:
    """The resolved model string from an envelope, or `_MISSING`.

    Tolerant of envelope-format drift (the CLI's JSON shape is not a pinned contract), in
    three steps:

    1. a top-level `model` string wins;
    2. a single-key `modelUsage` map names the one model the leaf ran under;
    3. a multi-key `modelUsage` — the ordinary case, because a leaf routinely runs a helper
       model alongside the one that answers — is resolved by finding the row whose token
       counts equal the top-level `usage` block, which reports the PRIMARY model alone.

    Step 3 is not a heuristic reaching for a value: across the 136 result envelopes recorded
    in this repository none carries a top-level `model` and 78 carry two `modelUsage` rows,
    and in every one of those 78 exactly one row matches. Without it those leaves record no
    exact model at all and fall back to the launch request's unpinned alias. A row that
    matches ambiguously (or not at all) still returns `_MISSING` rather than guessing — the
    value is recorded for provenance, never gates a decision, so a missing model is a
    provenance gap, not a fail-open."""
    model = envelope.get("model", _MISSING)
    if isinstance(model, str) and model.strip():
        return model
    model_usage = envelope.get("modelUsage")
    if not isinstance(model_usage, dict) or not model_usage:
        return _MISSING
    if len(model_usage) == 1:
        (name,) = model_usage.keys()
        if isinstance(name, str) and name.strip():
            return name
        return _MISSING
    usage = envelope.get("usage")
    if not isinstance(usage, dict):
        return _MISSING

    def _matches(row: Any) -> bool:
        if not isinstance(row, dict):
            return False
        compared = 0
        for reported, canonical in _PRIMARY_MODEL_MATCH:
            counted = usage.get(canonical)
            if not _is_count(counted):
                continue
            # `_is_count` on BOTH sides: `True == 1` in Python, so a row reporting a flag
            # where a count belongs would otherwise match a row that reported 1.
            if not _is_count(row.get(reported)) or row.get(reported) != counted:
                return False
            compared += 1
        # At least one real count has to have agreed. Without this an EMPTY row matches an
        # empty `usage` on `None == None` four times over and is named the primary model.
        return compared > 0

    matches = [name for name, row in model_usage.items()
               if isinstance(name, str) and name.strip() and _matches(row)]
    return matches[0] if len(matches) == 1 else _MISSING


def parse_result_envelope(stdout: Any) -> ResultEnvelope:
    """Parse a leaf's captured stdout as a `--output-format json` result envelope.

    Never raises: leaf stdout is untrusted, and a crash in the transport is a worse failure
    than a structured `parsed=False` the caller can route. Empty / whitespace stdout, a
    non-JSON body, and a JSON scalar/array (not an object) each yield `parsed=False` with a
    reason; the caller treats all three as "no bundle to read" and repairs or fails closed.
    """
    if not isinstance(stdout, str) or not stdout.strip():
        return ResultEnvelope(False, _MISSING, _MISSING, _MISSING, _MISSING, _MISSING,
                              None, "empty stdout")
    try:
        envelope = json.loads(stdout)
    except (ValueError, RecursionError) as exc:
        # `json.JSONDecodeError` is a `ValueError`; deeply nested hostile stdout raises
        # `RecursionError` (a `RuntimeError`, not a `ValueError`). Both are caught so the
        # transport keeps its "never raises" contract — a crash here would fail the substep
        # hard instead of routing to bounded repair.
        return ResultEnvelope(False, _MISSING, _MISSING, _MISSING, _MISSING, _MISSING,
                              None, f"stdout is not valid JSON: {exc}")
    if not isinstance(envelope, dict):
        return ResultEnvelope(False, _MISSING, _MISSING, _MISSING, _MISSING, _MISSING,
                              envelope, "result envelope is not a JSON object")
    return ResultEnvelope(
        parsed=True,
        result=envelope.get("result", _MISSING),
        is_error=envelope.get("is_error", _MISSING),
        model=_resolve_model(envelope),
        usage=envelope.get("usage", _MISSING),
        session_id=envelope.get("session_id", _MISSING),
        raw=envelope,
        parse_error=None,
    )


# --------------------------------------------------------------------------------------
# Verify verdict contract
# --------------------------------------------------------------------------------------

# The verify persona returns a verdict JSON; the host projects `verification_status` and
# `issue_severity` onto `review_meta.json` / `ir_meta.json` (value-type contract:
# `tools/meta_contracts.py`) verbatim. The verdict is a distinct, richer intermediate: it adds
# a structured `findings[]` the meta has no key for, so its shape is pinned here, not in the
# meta contract. `last_fail_reason` and `findings[]` are both model-authored, and the host folds
# the two into the meta's one `last_fail_reason` string with `verify_repair_text` — the text the
# producer's repair reads (via `last_fail_reason`, on the warm, cold and `--resume` paths alike),
# so a finding the reviewer left out of its one-line reason still reaches the repair (issue
# #347). The verdict document itself is kept only in the reviewer's own transport record (its
# dialog logs).
# Vocabularies match the conductor's routing (`classify_verify_severity`): status is
# `pass`/`fail`, severity is `none`/`minor`/`major`/`critical`.
VERDICT_STATUSES: tuple[str, ...] = ("pass", "fail")
VERDICT_SEVERITIES: tuple[str, ...] = ("none", "minor", "major", "critical")
VERDICT_REQUIRED_KEYS: tuple[str, ...] = (
    "verification_status", "issue_severity", "last_fail_reason", "findings")


def verify_verdict_violations(doc: Any) -> list[str]:
    """Validate a verify verdict document; an empty list is a valid verdict.

    Schema layer first (presence, enum, type, closed keys), then the joint invariants only
    on a schema-sound document — so one defect is never reported twice and an invariant never
    defends against a mistyped field. Enum checks are EXACT: `verification_status` is the
    literal `"pass"`, so `"PASS"` is rejected rather than case-folded into a pass (a folded
    accept would let a producer's casing choice silence a fail).

    Joint invariants tie the four fields into a single coherent verdict:
    - `pass`  <=> issue_severity `none` <=> findings empty <=> last_fail_reason null;
    - `fail`   => a non-`none` severity, at least one finding, and a non-empty last_fail_reason.
    """
    if not isinstance(doc, dict):
        return ["verdict must be a JSON object"]

    violations: list[str] = []
    for key in VERDICT_REQUIRED_KEYS:
        if key not in doc:
            violations.append(f"{key} is required")
    for key in sorted((k for k in doc if k not in VERDICT_REQUIRED_KEYS), key=repr):
        violations.append(f"unknown key {key!r} (the verdict object is closed)")

    status = doc.get("verification_status", _MISSING)
    if status is not _MISSING and status not in VERDICT_STATUSES:
        violations.append(f"verification_status must be one of {', '.join(VERDICT_STATUSES)}")
    severity = doc.get("issue_severity", _MISSING)
    if severity is not _MISSING and severity not in VERDICT_SEVERITIES:
        violations.append(f"issue_severity must be one of {', '.join(VERDICT_SEVERITIES)}")
    reason = doc.get("last_fail_reason", _MISSING)
    if reason is not _MISSING and reason is not None and not isinstance(reason, str):
        violations.append("last_fail_reason must be a string or null")
    findings = doc.get("findings", _MISSING)
    if findings is not _MISSING:
        if not isinstance(findings, list):
            violations.append("findings must be an array")
        else:
            for index, finding in enumerate(findings):
                if not isinstance(finding, dict):
                    violations.append(f"findings[{index}] must be an object")
                    continue
                summary = finding.get("summary")
                if not isinstance(summary, str) or not summary.strip():
                    violations.append(f"findings[{index}].summary must be a non-empty string")

    # Joint invariants run only on a schema-sound document, so a type error below cannot
    # cascade into a spurious invariant clause.
    if violations:
        return violations

    status = doc["verification_status"]
    severity = doc["issue_severity"]
    reason = doc["last_fail_reason"]
    findings = doc["findings"]
    if status == "pass":
        if severity != "none":
            violations.append("verification_status 'pass' requires issue_severity 'none'")
        if findings:
            violations.append("verification_status 'pass' requires an empty findings array")
        if reason is not None:
            violations.append("verification_status 'pass' requires last_fail_reason null")
    else:  # fail
        if severity == "none":
            violations.append(
                "verification_status 'fail' requires a non-'none' issue_severity")
        if not findings:
            violations.append("verification_status 'fail' requires at least one finding")
        if not (isinstance(reason, str) and reason.strip()):
            violations.append(
                "verification_status 'fail' requires a non-empty last_fail_reason")
    return violations


#: What a finding of the default source reviewer states beside its `summary` (issue #816 W-3):
#: the clause of the specification (the Controlled Spec, an adopted profile or the tests) it
#: departs from, the input on which the source departs, the output that shows it, and what that
#: output would be. A tested finding must carry all four: they are what the source-blind test
#: reviewer judges its test against.
FINDING_FIELDS: tuple[str, ...] = (
    "clause", "input_condition", "affected_output", "predicted_observation")
#: The keys of a tested finding's `test`: the contract-form test, its predicates, and the case
#: it adds when it targets none of the contract's own.
FINDING_TEST_KEYS: tuple[str, ...] = ("case", "test", "predicates")
#: How many times the source reviewer revises its tests after a refusal or a static finding
#: (issue #816 W-3, Q4): three submissions in all.
MAX_PROPOSAL_REVISIONS = 2


def source_review_verdict_violations(doc: Any) -> list[str]:
    """`verify_verdict_violations` for the default source reviewer (issue #816 W-3), which may
    also carry `tested_findings`: findings with a contract-form test. The verdict's invariant
    is unchanged — `pass` exactly when `findings`, the open findings, is empty — so a review
    whose every finding is tested is a `pass`, and its tests decide. Each tested finding carries
    a non-empty `summary`, the four `FINDING_FIELDS`, and a `test` object holding a `test`
    object, a non-empty `predicates` array of objects and, optionally, a `case` object. What
    those hold is the `TestContract.static` gate's to judge, on the contract they are added to."""
    if not isinstance(doc, dict):
        return ["verdict must be a JSON object"]
    tested = doc.get("tested_findings", [])
    violations = verify_verdict_violations(
        {k: v for k, v in doc.items() if k != "tested_findings"})
    # An open finding's `clause`, `input_condition` and `affected_output`, when given (null is
    # absent, as `_carry_forward` reads it), are
    # strings: the host matches a revision turn's findings to the earlier ones on them
    # (`Conductor._carry_forward`), and a list there would end the run in a host exception
    # rather than send the verdict back to its producer (review round 2).
    open_findings = doc.get("findings")
    for index, finding in enumerate(open_findings if isinstance(open_findings, list) else []):
        if not isinstance(finding, dict):
            continue
        violations += [f"findings[{index}].{key} must be a string"
                       for key in ("clause", "input_condition", "affected_output")
                       if finding.get(key) is not None and not isinstance(finding[key], str)]
    if not isinstance(tested, list):
        return [*violations, "tested_findings must be an array"]
    for index, finding in enumerate(tested):
        where = f"tested_findings[{index}]"
        if not isinstance(finding, dict):
            violations.append(f"{where} must be an object")
            continue
        for key in ("summary", *FINDING_FIELDS):
            if not (isinstance(finding.get(key), str) and finding[key].strip()):
                violations.append(f"{where}.{key} must be a non-empty string")
        test = finding.get("test")
        if not isinstance(test, dict):
            violations.append(f"{where}.test must be an object")
            continue
        for key in sorted((k for k in test if k not in FINDING_TEST_KEYS), key=repr):
            violations.append(f"{where}.test: unknown key {key!r} (one of "
                              f"{', '.join(FINDING_TEST_KEYS)})")
        if not isinstance(test.get("test"), dict):
            violations.append(f"{where}.test.test must be an object")
        predicates = test.get("predicates")
        if not (isinstance(predicates, list) and predicates
                and all(isinstance(p, dict) for p in predicates)):
            violations.append(f"{where}.test.predicates must be a non-empty array of objects")
        if "case" in test and not isinstance(test["case"], dict):
            violations.append(f"{where}.test.case must be an object")
        violations += _proposal_scope_violations(where, test)
    return violations


def _proposal_scope_violations(where: str, test: dict[str, Any]) -> list[str]:
    """A proposal adds its own test and nothing else (review round 2): every predicate judges
    the proposal's own `test_id`, and its case, when it gives one, is a `review_` case its own
    test targets. The static gate judges the merged contract and cannot tell a proposal's
    predicate from the base's; without this a proposal could change what a test of tests.md
    judges, or add a case no test judges under an id outside the reserved prefix, and the test
    reviewer is shown neither as part of the test it decides."""
    from tools.validate_pipeline_semantics import REVIEW_ID_PREFIX
    own = test.get("test")
    test_id = own.get("test_id") if isinstance(own, dict) else None
    out = []
    for index, predicate in enumerate(test.get("predicates") or []):
        if isinstance(predicate, dict) and predicate.get("test_id") != test_id:
            out.append(f"{where}.test.predicates[{index}].test_id must be the proposal's own "
                       f"test_id {test_id!r}")
    case = test.get("case")
    if isinstance(case, dict):
        case_id = case.get("case_id")
        targets = own.get("target_cases") if isinstance(own, dict) else None
        if not (isinstance(case_id, str) and case_id.startswith(REVIEW_ID_PREFIX)
                and isinstance(targets, list) and case_id in targets):
            out.append(f"{where}.test.case: a new case's case_id starts with "
                       f"`{REVIEW_ID_PREFIX}` and is one of the proposal's own target_cases")
    return out


#: The decisions of the source-blind test reviewer (`source_review.confirm`, issue #816 W-3).
CONFIRM_DECISIONS: tuple[str, ...] = ("accept", "refuse")


def confirm_decisions_violations(doc: Any, findings: Sequence[int]) -> list[str]:
    """The schema of `decisions.json`, the test reviewer's document: exactly
    `{"decisions": [...]}`, one entry per proposed test, each exactly `finding` (one of
    `findings`, the numbers of the tests it was shown), `decision` (`accept` or `refuse`) and a
    non-empty `reason`. A proposal without a decision would be neither admitted nor refused."""
    if not isinstance(doc, dict):
        return ["decisions document must be a JSON object"]
    violations = [f"unknown key {key!r} (the document holds `decisions` alone)"
                  for key in sorted((k for k in doc if k != "decisions"), key=repr)]
    decisions = doc.get("decisions")
    if not isinstance(decisions, list):
        return [*violations, "decisions must be an array"]
    seen: list[Any] = []
    for index, entry in enumerate(decisions):
        where = f"decisions[{index}]"
        if not isinstance(entry, dict):
            violations.append(f"{where} must be an object")
            continue
        extra = sorted((k for k in entry if k not in ("finding", "decision", "reason")), key=repr)
        violations += [f"{where}: unknown key {key!r}" for key in extra]
        number = entry.get("finding")
        if isinstance(number, bool) or number not in findings:
            violations.append(f"{where}.finding must be one of {list(findings)}")
        seen.append(number)
        if entry.get("decision") not in CONFIRM_DECISIONS:
            violations.append(f"{where}.decision must be one of {', '.join(CONFIRM_DECISIONS)}")
        if not (isinstance(entry.get("reason"), str) and entry["reason"].strip()):
            violations.append(f"{where}.reason must be a non-empty string")
    missing = [n for n in findings if n not in seen]
    twice = sorted({n for n in seen if seen.count(n) > 1 and n in findings})
    if missing:
        violations.append(f"no decision for proposed test(s) {missing}")
    if twice:
        violations.append(f"more than one decision for proposed test(s) {twice}")
    return violations


#: The decisions of the dispute decider (`test_contract.dispute`, issue #816 W-4b), one per
#: disputed test: the test is a correct reading of the Controlled Spec; it mistranslates
#: `tests.md` or the Controlled Spec (the test contract is re-derived); `tests.md` itself departs
#: from the Controlled Spec; or the Controlled Spec admits both readings. The last two are the
#: operator's.
DISPUTE_DECISIONS: tuple[str, ...] = (
    "test_correct", "translation_error", "tests_md_error", "spec_ambiguous")


def _nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def dispute_document_violations(doc: Any, failed: Sequence[str]) -> list[str]:
    """The host's checks of a generator's `dispute.yaml` (issue #816 W-4b): a mapping whose
    `disputes` is a non-empty array of objects, each `test_id` one of `failed` (the tests the
    run that asked for this repair failed) and named once, `clause` and `reading` non-empty
    strings. Each check stops a dispute a decider could not decide or should not be asked: a
    test that did not fail asks nothing of the source, and a dispute that names no clause or
    reading gives the decider nothing to weigh against the test. Other keys are ignored, not
    refused: nothing reads them, so a refusal would cost a repair turn and gain nothing."""
    if not isinstance(doc, dict):
        return ["dispute.yaml must be a mapping holding `disputes`"]
    violations: list[str] = []
    disputes = doc.get("disputes")
    if not isinstance(disputes, list) or not disputes:
        return ["disputes must be a non-empty array"]
    seen: list[Any] = []
    for index, entry in enumerate(disputes):
        where = f"disputes[{index}]"
        if not isinstance(entry, dict):
            violations.append(f"{where} must be a mapping")
            continue
        test_id = entry.get("test_id")
        if not isinstance(test_id, str) or test_id not in failed:
            violations.append(f"{where}.test_id {test_id!r} is not one of the tests your "
                              f"source failed: {', '.join(failed)}")
        else:
            seen.append(test_id)
        for key in ("clause", "reading"):
            if not _nonempty_text(entry.get(key)):
                violations.append(f"{where}.{key} must be a non-empty string")
                continue
            try:
                entry[key].encode("utf-8")
            except UnicodeEncodeError:
                # A lone surrogate (a YAML escape) passes the parse and fails the decider's
                # seed write, which would stop the run as the decider's launch failure; the
                # generator can correct it on its next turn.
                violations.append(f"{where}.{key} must be text that encodes as UTF-8 "
                                  f"(it holds an unpaired surrogate)")
    twice = sorted({t for t in seen if seen.count(t) > 1})
    if twice:
        violations.append(f"test(s) disputed more than once: {', '.join(twice)}")
    return violations


def dispute_decisions_violations(doc: Any, test_ids: Sequence[str]) -> list[str]:
    """The schema of the dispute decider's `decisions.json` (issue #816 W-4b): an object whose
    `decisions` holds one entry per disputed test (`test_ids`), each with `test_id`,
    `decision` (one of `DISPUTE_DECISIONS`), `clause` and `reason`, the last two non-empty. A
    disputed test without a decision would be neither repaired nor corrected. Other keys are
    ignored, not refused: nothing reads them, so a refusal would cost the decider a repair turn
    and gain nothing."""
    if not isinstance(doc, dict):
        return ["decisions document must be a JSON object"]
    violations: list[str] = []
    decisions = doc.get("decisions")
    if not isinstance(decisions, list):
        return ["decisions must be an array"]
    seen: list[Any] = []
    for index, entry in enumerate(decisions):
        where = f"decisions[{index}]"
        if not isinstance(entry, dict):
            violations.append(f"{where} must be an object")
            continue
        test_id = entry.get("test_id")
        if not isinstance(test_id, str) or test_id not in test_ids:
            violations.append(f"{where}.test_id must be one of {list(test_ids)}")
        seen.append(test_id)
        if entry.get("decision") not in DISPUTE_DECISIONS:
            violations.append(f"{where}.decision must be one of {', '.join(DISPUTE_DECISIONS)}")
        for key in ("clause", "reason"):
            if not _nonempty_text(entry.get(key)):
                violations.append(f"{where}.{key} must be a non-empty string")
    missing = [t for t in test_ids if t not in seen]
    twice = sorted({t for t in seen if isinstance(t, str) and seen.count(t) > 1
                    and t in test_ids})
    if missing:
        violations.append(f"no decision for disputed test(s) {missing}")
    if twice:
        violations.append(f"more than one decision for disputed test(s) {twice}")
    return violations


def verify_repair_text(verdict: dict[str, Any]) -> str | None:
    """The `last_fail_reason` the host projects from a schema-valid verify verdict.

    The ONE place the verdict's reason and its `findings[]` are folded into the meta's single
    repair string. The repair readers of `last_fail_reason` (the same-phase repair, the revoke
    that writes it back, the `--resume` seed) take it unchanged; the escalate diagnostician
    reads the whole meta through its per-artifact context budget, which clips like any other
    inlined meta.
    `pass` gives `None`. `fail` gives the stripped reason, then one line per finding in the
    verdict's order, `1. <summary>`, `2. <summary>`, … with each summary stripped. Nothing is
    deduplicated (a summary that repeats the reason is kept) and nothing is capped: a clipped
    finding is the defect this function exists to remove. A `fail` of the default source
    reviewer folds its `tested_findings` after `findings`, numbered on: a review that fails
    adds no test, so every defect it found reaches the producer (issue #816 W-3)."""
    if verdict["verification_status"] == "pass":
        return None
    lines = [verdict["last_fail_reason"].strip()]
    lines.extend(f"{index}. {finding['summary'].strip()}"
                 for index, finding in enumerate(
                     [*verdict["findings"], *verdict.get("tested_findings", [])], start=1))
    return "\n".join(lines)

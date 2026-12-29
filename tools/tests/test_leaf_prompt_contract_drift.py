"""Drift guard for the leaf prompt contract (TODO Item 5).

Written for the pure leaf; since issue #534 PR-J4-b it pins the one leaf model, the `workshop
leaf`, and its tuple is the UNION of the pure pin's surviving members and the workshop pin's
(`test_workshop_producer._WORKSHOP_CONTRACT_DIGESTS`, a frozen history literal now). The leaf's
behavioral contract is whatever the launch templates + the fixed ABI constants say, and a change to any of them is a behavior change that MUST be observable through
`LEAF_PROMPT_CONTRACT_VERSION` (so `bundle_meta.json` / the launch record stamp the new contract).
Nothing else enforces that coupling — a one-character template edit with no version bump, or a bump
with a stale template, both ship silently.

This test pins a sha256 over the COUPLED contract tuple against the CURRENT version, keeping every
historical pin. The assertions catch three drift directions:
  * an edit to any pinned surface WITHOUT bumping the version -> digest mismatch;
  * a version bump whose PINNED entry was not recomputed -> KeyError / digest mismatch;
  * an EMPTY version bump, or a silent REVERT to a prior contract (a new version whose contract
    tuple equals an earlier version's, so its digest matches) -> duplicate-digest failure. This
    enforces the no-empty-version-bump policy and reverse-drift detection: a genuine, non-reverting
    bump changes the contract tuple and therefore the digest, so every pinned version's digest must
    be unique. History runs from `pure-6` (the pre-guard baseline, seeded below) forward; pins are
    frozen literals (NOT recomputed from the current tuple, which has since moved) and exist only to
    reject a later version that duplicates one of them.

The pin set is deliberately NARROW (a churn magnet if widened): the launch template files and the
fragment files composed into them, the two workshop system prompts (the `--system-prompt`
strings), the leaf-read tables that sit in code (the `<tool_surface>` rows, the cut-read
and schema-repair scope paragraphs, the repair prompt's document fence, the verdict-repair slots, the codex reading helper,
the wrapper's tool definitions),
and — since issue #143 — the `#### Severity of a finding` slice of
`docs/workflow/phases/phase_02_source_review.md`, which the reviewer is seeded verbatim. (The checks-ABI
constants and the §1-4 slice of the checks-module contract were members until issue #589 deleted
the module.) That slice is a DOCUMENT, which the bar above
would normally exclude; it qualifies because the section stopped being a document the leaf
reads and became a document the host pastes into the leaf's prompt, which is the same category as
the template bytes. It is hashed as its SLICE, so the rest of its file stays outside the pin:
editing the rest of that document costs no bump. Every member
is a STABLE, behavior-defining input (not a churny one); do NOT grow it beyond that bar. A third
document slice needs the same argument made for it — that the host pastes it into a leaf prompt
and that the leaf's decision depends on it — not this precedent alone.

DELIBERATELY NOT PINNED, and this is a REFUSAL rather than an omission: the documents the Z1
test_contract pair inlines IN FULL (`docs/workflow/phases/phase_01_test_contract.md`, which issue #750 PR-3
split into four parts — the producer is seeded all four, the reviewer
`phase_01_test_contract_ir_schema.md` and `phase_01_test_contract_verify.md`; they are pinned under
`TEST_CONTRACT_INLINED_DOCUMENTS_VERSION` by `test_derivation_transformation_drift.py`; the two
`docs/examples/spec_ir_algorithm*` files were members until issue #737 deleted them with the IR
`algorithm` section, and `spec/schema/ir/impl_defaults.schema.json` the fourth until R4-a PR-3,
issue #284, deleted it with the `impl_defaults` section). They meet
the "host pastes it into the leaf's prompt" half of the bar above and fail the "stable" half:
`phase_01_test_contract.md` has taken 61 commits over 30 distinct days all-time, 43 of them over 16
days in the seven weeks to 2026-09-07 — measured at `04a7b75` with
`git log --oneline -- docs/workflow/phases/phase_01_test_contract.md | wc -l` and the same log with
`--date=short --format=%ad | sort -u | wc -l`, the second run again with
`--since=2026-07-19 --until=2026-09-08`. (An earlier version of this sentence said 59 commits
over 12 days. That figure was carried in from the planning session rather than re-measured here,
and no counting of this file's history reproduces it; the argument it supports is unaffected,
but a refusal's own justification has to be checkable.) So hashing it would bump
`LEAF_PROMPT_CONTRACT_VERSION` on most edits to it — and a bump
had a side effect that reached work this pin has nothing to do with: the certified sibling
exemplar's selector stopped offering every sibling exemplar certified at an earlier version, so
editing a phase document would have broken the generate side's exemplar selection. (Until issue
#643 a bump also refused a `--resume` across it, in the launch-record audit; the exemplar went in
issue #816 W-2c.) Those documents are treated as the leaf's INPUT DATA — the same
category as `controlled_spec.md` and `tests.md`, which are inlined and unpinned for the same
reason — not as its contract. The known cost is stated rather than argued away: an edit to the
phase document DOES change what a test_contract leaf is told, and this pin will not see it.

The narrower alternative was raised and declined at PR time: `#### Severity of a finding` (in
`phase_01_test_contract.md` then, in `phase_01_test_contract_verify.md` since issue #750 PR-3) sits
under the same anchors `_source_review_severity_rubric_section`
matches in `phase_02_source_review.md`, so that ONE subsection could be sliced and hashed the way the
source_review rubric is (issue #143's precedent — the reviewer's `issue_severity` decides routing).
The operator chose the whole-document, unhashed disposition for PR-1 (issue #168). If a review
round reverses that, the reversal costs exactly one version bump.

Every pinned member is either a production constant IMPORTED from its authority
(the system prompts, the tool-surface tables), a document read through the path production reads it
by, or the template file bytes themselves — never a test-local COPY of a production value, which
would drift silently from its source and pin nothing.

DELIBERATELY OUT OF SCOPE — host-side acceptance-gate / backstop IMPLEMENTATIONS (e.g.
`validate_pipeline_semantics._validate_diagnostics_contract_output`, the post_execute backstop for
the diagnostics contract that the producer prompt's clause (A) is written against).
`LEAF_PROMPT_CONTRACT_VERSION` tracks the leaf's INPUT contract (the prompt templates, the
system prompts, the tool surface — see `leaf_contract.py`), NOT host-side checks that
run AFTER the leaf returns. Hashing such a gate's source into this tuple would (a) force a spurious
version bump on every transparent gate change — a refactor, a comment, or a false-positive FIX —
making the very churn magnet this pin set is scoped to avoid, and (b) miscategorize a host-side
change as a leaf-input-contract change. The gate's behavior is instead guarded by its own
behavioral tests, and a gate change is captured for A/B comparability by the run's recorded repo
revision (`preflight` / `orchestration_meta.json#invocation`), not by this version. The prose the
gate and prompt share IS pinned — as the template bytes.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tools.codegen_bundle as cb
import tools.orchestration_runtime as ort
import tools.workflow_conductor as wc
import tools.workshop_mcp as workshop_mcp
import tools.workshop_wrapper as workshop_wrapper
from tools.backends import registry as _registry
from tools import leaf_contract
from tools.leaf_contract import LEAF_PROMPT_CONTRACT_VERSION

#: The leaf's launch templates — since issue #724 PR-2 the ten `workshop_*.txt` files, the one
#: leaf model's (the ten `pure_*.txt` files this tuple hashed through `pure-84` are deleted, and
#: `workshop_validate_judge.txt` went with `validate.judge` at `leaf-108`).
#: Derived as well as listed: `test_the_template_list_is_every_launch_template` compares this
#: tuple with the directory, so a template added without joining the pin is a red row.
_TEMPLATE_FILES = (
    "workshop_bundle_repair.txt",
    "workshop_bundle_repair_harness.txt",
    "workshop_test_contract_generate.txt",
    "workshop_test_contract_verify.txt",
    "workshop_escalate_diagnose.txt",
    "workshop_generate_generate.txt",
    "workshop_generate_generate_harness.txt",
    "workshop_source_review_verify.txt",
    "workshop_source_review_verify_harness.txt",
    "workshop_source_review_confirm.txt",
    "workshop_test_contract_dispute.txt",
    "workshop_bundle_repair_failed_test.txt",
    "workshop_ir_repair.txt",
    "workshop_verdict_repair.txt",
)

# sha256 of the canonical serialization of the coupled tuple, keyed by contract version. When an
# INTENTIONAL contract change bumps `LEAF_PROMPT_CONTRACT_VERSION`, KEEP the existing entries and
# ADD the new (version -> digest) entry with the value this test prints on failure. A bump with no
# matching entry, an edit with no bump, or a new version whose digest duplicates an earlier one (an
# empty bump OR a silent revert to a prior contract) all fail here. Never delete or edit a
# historical entry — they backstop those checks.
#
# `pure-6` is the pre-guard BASELINE: it predates this guard (the guard was introduced at pure-7), so
# it never had a live pin; its digest is the pure-6 template bytes (origin/main) hashed under the
# pure-6/pure-7 tuple schema. Only pure_generate_generate.txt differs between pure-6 and pure-7;
# every other pinned member is identical across the two.
#
# NOTE — the contract-tuple SCHEMA changed at pure-8: `check_id_width` was dropped from
# `_contract_tuple` when the runner-driven per-id checks ABI removed the pinned check-id width
# (`CHECK_ID_WIDTH` no longer exists). The pure-6 / pure-7 digests below are FROZEN
# literals computed under the OLD (wider) schema; they are NOT recomputed from the current tuple and
# serve ONLY the uniqueness / no-empty-bump check (`test_no_empty_version_bump`). Because they were
# hashed under a schema the current `_digest()` no longer produces, they can never collide with a
# current-schema digest — so they do NOT detect a future REVERT of the template to the pre-pure-8
# (pure-6/pure-7) contract. Revert detection holds only among versions sharing the CURRENT schema
# (pure-8 onward); the empty-bump guard across all pinned versions is unaffected. Only the CURRENT
# version's pin (whichever `LEAF_PROMPT_CONTRACT_VERSION` names, below) is a live equality
# target for `_digest()` — naming a specific version here just goes stale on every bump.
PINNED: dict[str, str] = {
    "pure-6": "b614072bcaad7ffe61f48d54256305b89982457d2ef6c3b5126e09598e5e7067",
    "pure-7": "14c7db85579eeb5f0dd21af2a7321edfcc9bcd647bcb735f511e0d3f80aa2eda",
    "pure-8": "1b1a9575930504226c6d6acebf7cf3ee4b64247e4146f978ee84bbe505b1e4c2",
    "pure-9": "273f38bdbf82569ed5f7ebb7a4ce9896c6b386297f1e25ccbd74923b4f38c70a",
    "pure-10": "ba2da518724e26df35bae96bd69a462f96bfb9509b8785b6355ebf51e7e8cc4b",
    "pure-11": "cec79c570b3de442677ab90d18f2064bf32e8e113d9200b862dbf6a89254b8f8",
    # pure-12: generate lint+syntax+static merged into the single `Generate.gate` substep — the
    # pure templates renamed the checker-gate anchors (Generate.lint/syntax/static ->
    # Generate.gate's lint/syntax/static check). Checker terminology preserved; substep name only.
    "pure-12": "35239881cab2c79d1f59a52985d21c8cdc330c05c1b2a1f7106ac436b107d11c",
    # pure-13: rule (6) split into (6a) infrastructure neutral-token lowering (trigger corrected
    # — a component public_api no longer implies infrastructure) + (6b) component published-surface
    # pin (operation entrypoints / model subroutines == IR public_api.published_operations).
    "pure-13": "d656ccd45489006020ad09c52abb0b42ed826cd149230fd4c13804cab6344dc5",
    # pure-14: pure prompts and their line-0 sentinel now describe the Codex read-only,
    # structured-output approximation accurately instead of promising tool-free isolation.
    "pure-14": "f15dc94b346844b2523bd38ed6a374abc8073114c103a080db2c6f90e8a6bb87",
    # pure-15: rule (1) states the C131 pair symmetrically — a `public ::` list without the bare
    # `private` fails the lint gate, just as the bare `private` without the list fails the syntax
    # gate. Only the private-alone direction was stated before (issue #12 item 5).
    "pure-15": "2b1c56474c820653bd59681e23a631c2104aea9547569e530f2705b9699a217d",
    # pure-16: new rule (7) states the impl_defaults reflection obligation the producer was
    # punished by but never told (issue #22) — the `abstract` / `backend_overrides` knobs bind, read
    # by MEANING because their spelling varies per node, with the deterministic zero-`!$omp` floor
    # named (scoped to its real trigger) plus the `-fopenmp` and directive-continuation traps. The
    # two headers are reworded to match (rules are no longer all deterministic gates; the Target
    # profile is an obligation, not data). The VERIFY template moves in the same bump: it is the
    # only text the pure reviewer reads, so leaving its G6 unamended would have reproduced issue
    # #22's asymmetry on the reviewer side — it now scopes the floor's guarantee instead of
    # assuming a directive always exists.
    "pure-16": "ad11bb930dad02cf74d16e01e79e37804e05683b7e7281281eec41964cc5f018",
    # pure-17: rule (3) states the THIRD promoted syntax-gate class, `-Werror=ampersand` (issue
    # #25) — a continued character literal must resume with a leading `&`. gfortran accepts a
    # resume line without one as an extension, and that shape put a counted-`do` spelling written
    # inside a string at a physical line start, where the fail_closed OpenMP presence floor
    # counted it and falsely rejected the node. The producer is now told the rule it is judged
    # by, which is the same asymmetry correction pure-16 made for impl_defaults.
    "pure-17": "67de1716fdaa1c5a461015b869bf63e168a31136ea28ce246935678f74a176ec",
    # pure-18: rule (1) names the source of the lint rule set the `Generate.gate` applies. The
    # gate no longer inherits the installed linter's default set — it imposes the set declared in
    # `tools/backends/linter/fortitude/lint.py` (issue #111) — so a producer told "the linter's
    # defaults" was being pointed at something that is no longer what judges it.
    "pure-18": "95ba494864fe7d3042d30434e84fe2adcda80b5f76a190f9a2f08ef50e864e84",
    # pure-19: the `! allow(C003)` workaround is GONE from rule (2) — the lint gate now runs
    # with allow comments disabled and C003 is not in its declared set, so the directive the
    # template used to mandate on every module is itself a finding (FORT005). A producer
    # following pure-18 would now fail the gate it was written to pass.
    "pure-19": "4feebc64731231031adf911097f23e1e3870b1a35e77ccc98f0a1cd810c09079",
    # pure-20: rule (2) no longer promises the producer that an allow directive will be
    # REPORTED. Measured: `FORT005` fires only for a code outside the declared set; a declared
    # code earns `FORT002` on clean source and nothing at all on source that violates it — the
    # case a producer would actually be in. Promising a diagnostic that does not arrive is the
    # oscillation this rule exists to prevent, so the text states the finding fires anyway.
    "pure-20": "0e9b74e2daebbbf24cb14d936bf1b6b356a15e92a1de6a4909fad61900a0a8e5",
    # pure-21: rule (2) names the FLAG (`--ignore-allow-comments`) rather than describing it.
    # The flag literal is what couples the four leaf-read statements of this rule to the code
    # that imposes it: a rename now breaks both together. Measured before it: reversing the
    # prohibition into its opposite in the three agentic sites passed 1294 tests.
    "pure-21": "ce130490f66843a4adae34584710e4de5dba079706f5f5d5e6f0a7789f5cb272",
    # pure-22: rule (1) stated the S001 boundary as a version-independent fact ("fires at exactly
    # 100"). Measured: the comparison is `>=` on 0.8.x and `>` on 0.9.x, both inside the supported
    # range, so the sentence was false on half of it. The instruction ("under 100") was already
    # correct everywhere; what changed is that a producer checking the claim against its own host
    # no longer finds the checklist wrong.
    "pure-22": "771d0659d2341bb372d1dde2c7afd71b2a25d4383ce900ed94c20c828826e94d",
    # pure-23: the project rename (issue #127; `docs/GLOSSARY.md` §13 is canonical for the
    # name and for what it was called before) reached the opening sentence of both pure
    # templates (the "producer of the … workflow" clause names the project). No rule, gate, or ABI constant moved. The bump is here because
    # `orchestration_runtime._resolve_exemplar_source` gates prior-art exemplars on this
    # version, and a bundle produced under the old text must not be silently treated as
    # having been produced under the new one; re-pinning in place would have been the
    # reverse-drift hole this file exists to close.
    "pure-23": "6c9d1ced2855e79f709e06122856885c93d9b50670973e8a81d5230ed1a9ec2d",
    # pure-24: the verify template gained a FIFTH data-fenced document,
    # `<checks_module_contract_document>` (§1-4 of docs/workflow/CHECKS_MODULE_CONTRACT.md,
    # sliced host-side), and its scope paragraph now makes that document the authority for what
    # the runner does with each checks-module callback's result (issue #142). A verdict issued
    # under pure-23 was reached WITHOUT the document that defines the ABI it was judging — the
    # observed failure was a `major` against a `case_setup(case_id, ok)` written exactly as the
    # contract specifies — so the two vintages must stay distinguishable. Known side effect (as
    # for every bump), TWO of them: `_resolve_exemplar_source` gates prior-art exemplars on this
    # version, so every sibling exemplar certified at pure-23 or earlier stops being offered
    # (advisory only — the producer takes the ABI from the rendered runner, not from an exemplar);
    # and `validate_pipeline_semantics._validate_orchestration_hierarchy` hard-fails a persisted
    # pure launch row whose `prompt_contract_version` is not the current one, so an orchestration
    # whose `generate` ran under pure-23 cannot be `--resume`d across this bump. Both are inherent
    # to bumping and neither is new; they are named because a bump is where an operator meets them.
    "pure-24": "4ae194a27f650d2edc45ed1d7fc3a77cf1a15a7f5481b058963d13ed2745c751",
    # pure-25: the verify template gained a SIXTH data-fenced document,
    # `<severity_rubric_document>` (the `#### Severity of a finding` subsection of
    # docs/workflow/phases/phase_02_generate.md §2-2, sliced host-side), and its checklist now
    # hands the choice of `issue_severity` to that rubric instead of to the leaf ("fail with the
    # severity the defect warrants" — the wording it replaces) (issue #143). A verdict issued
    # under pure-24 chose the value with no rule to choose it by, and in `dev` the two upper
    # values terminalize the run, so the two vintages must stay distinguishable. The same two
    # known side effects as pure-24 apply, unchanged: `_resolve_exemplar_source` stops offering
    # exemplars certified at pure-24 or earlier, and an orchestration whose `generate` ran under
    # pure-24 cannot be `--resume`d across this bump
    # (`validate_pipeline_semantics._validate_orchestration_hierarchy`).
    "pure-25": "b929666c3119e3e18cd2500e7d1b5691457990f41fa181f0beead402cd364d56",
    # pure-26: the rubric's drop bullet was strictly WIDER than the two statements of the same
    # rule it joins — "the host-rendered runner **or the harness** … with **a value the bundle
    # returns**", against "the runner … with the RESULT a checks-module callback returns" in both
    # the verify template and phase_02 §Generate-executor. A G5 dataflow finding justified by
    # what the harness does with a model-produced value was therefore droppable under the rubric
    # and not under the template, on a document (`CHECKS_MODULE_CONTRACT.md` §2) titled
    # "Semantics the harness relies on". The bullet now names the template's class in the
    # template's words, and a check derives that class FROM the template. The same edit
    # generalizes the `minor` / `critical` subjects from "the bundle" to "the sources under
    # review", because the AGENTIC verify leaf reviews a node whose runner it authored and no
    # bullet's subject named it. A verdict issued under pure-25 was reached against a wider drop
    # class, so the vintages stay distinguishable. Side effects as for every bump, unchanged.
    "pure-26": "f1e92b91e76df84c71b224e873c91246beec63efc894f75f85248db4afabd569",
    # pure-27: the checklist and the rubric disagreed about what the PURE reviewer may fault.
    # The checklist said "verify only the code-vs-IR semantics below" and G1-G7 are all
    # code-subject, while the rubric's `major` requires the subject to be an INPUT — and nothing
    # else in the 217-line prompt mentioned `ir_inconsistency` or told the reviewer it may
    # attribute a defect to the IR at all. The only escape was the rubric's own tie-break, which
    # steers an unsettled subject to `minor`, so `major` was close to unreachable for this
    # persona: an IR that cannot satisfy a checklist item looped the producer to
    # `MAX_ATTEMPTS_PER_PHASE` instead of stopping with a name the operator can act on. (The
    # AGENTIC reviewer never had this: `phase_02` §On-failure behavior states
    # `ir_inconsistency` directly and its SKILL tells it to catch a requirement the
    # `spec.ir.yaml` translation dropped or distorted (SKILL.md:18) — the literal itself
    # occurs 0 times in that SKILL, on this branch and on `origin/main`, and an earlier
    # version of this note said it was there — the issue #22 asymmetry again, roles swapped.) The checklist now says the
    # input-side finding is the reviewer's to make; the `major` bullet's enumeration becomes the
    # cases the question usually takes rather than a closed list, which left a `tests.md`-only
    # defect the IR faithfully reproduces with no value at all.
    "pure-27": "14b882c6af0edf1e8d0e525f43c3bd29dbcb079616f7d73e2809114d892d2ecf",
    # pure-28: `pure-27`'s checklist clause was NARROWER than the rubric bullet it routes to. It
    # licensed one input-side finding — "the IR itself omits or distorts what `controlled_spec.md`
    # or `tests.md` requires" — while the rubric's `major` also covers a faithful IR reproducing a
    # `controlled_spec.md`/`tests.md` CONTRADICTION, which is not an omission or a distortion.
    # Read as an exhaustive permission ("One kind of finding …"), it left the reviewer with a
    # template-authorized route to `pass` on a spec-level contradiction — the zero-work verdict.
    # `pure-27` opened the rubric side of exactly this case and did not open the checklist side.
    "pure-28": "779836ad22d646196b037be001c90ad0a724e2db24ed90814f998de5b4cfe742",
    # pure-29: the SECOND tie-break ordered a verdict the rubric's own `major` bullet forbids.
    # It fires when the unsettled question is about the SOURCES (the `minor`/`critical`
    # boundary), and `pure-27` had made `major` mean "the subject is an INPUT", requiring
    # `last_fail_reason` to name one — so the rubric ordered `major` in exactly the case where
    # the reviewer has no input to name, and `docs/RUNBOOK.md` §3-1 (added by this branch) then
    # tells the operator that such a verdict is a leaf defect. Both sentences were pinned
    # literally, so the contradiction was pinned rather than caught. The tie-break now reads
    # `minor`, which is the same side the first tie-break takes and the side the cost asymmetry
    # argues for: an under-grade spends one repair round, an over-grade ends the `dev` run.
    "pure-29": "fe832b26c532f3aef26bb485e012dcd889e9ec9b45fa25b3be3bd031c0d887e4",
    # pure-30: the checklist stopped RE-ENUMERATING the rubric's `major` cases and defers to it.
    # `pure-27` named one of the four, `pure-28` two — each written to fix the previous one, each
    # read as the exhaustive permission its wording implies ("One kind of finding …"), and each
    # leaving the reviewer a template-authorized `pass` on the cases it omitted. `pure-28`'s
    # blind spot was the sharpest: the same commit added a §3-1 arm BECAUSE the rubric's third
    # case is "`spec.ir.yaml` contradicts the checks-module contract", and did not add that case
    # to the clause it was widening for that reason. Keeping two lists in step is the twin the
    # rubric exists to avoid (`docs/DEVELOPMENT.md` §Design Policy), and the rubric is inlined
    # three paragraphs below the checklist, so the clause now grants the permission and points.
    "pure-30": "7039408f93b3be3e3fa7d075081cea0eae8c95740fdc9f25e55448a359376c82",
    # pure-31 (issue #153 PR-2): a `component` node's IR now carries `public_api.signatures` and
    # `public_api.module_parameters`, so rule (6a)'s neutral-token lowering applies to it and rule
    # (6b) says the NAMES are not the whole surface — the signatures pin each argument's name,
    # order, type, rank and `intent`, compared against the emitted source by the `Generate.gate`
    # static check. Rule (1) consequently splits the `dp` binding by IR shape: a node whose
    # `module_parameters` declares the name must bind it with the parameter DECLARATION
    # (`integer, parameter :: dp = real64`), because that is what the gate value-pins, and the
    # `use`-rename that every physics node used until now declares no parameter and FAILS; a node
    # with no module parameters keeps the rename form. The reason a component gained the keys at
    # all is that an ABI derived post-hoc republished six different argument lists for one
    # `spec_version`.
    # `pure-31` is still the same contract change and has not shipped; round 1 added the `dims`
    # lowering rule to it, which is part of the same "a component's IR now carries signatures"
    # change rather than a second one. Round 1 measured what its absence cost: a leaf following rule
    # 6b's enumerated fields exactly, and rendering rank as assumed-shape (which is what
    # `docs/CONTROLLED_SPEC.md` named as the Fortran binding), earns 3 refusals on the flux
    # component — `dims` is load-bearing in 5 of the 6 new §5.1 blocks and was documented nowhere a
    # leaf or a spec author reads.
    # Round 2 folds in one more sentence for the same reason, and it is the same rule again: rule
    # (1) now says the pinned name must be declared EXACTLY ONCE, a second declaration inside a
    # contained procedure included. That closed a measured fail-open — a module-level binding to a
    # narrower kind with the pinned text shadowed in a procedure passed a presence check while
    # publishing single precision — and a leaf judged by uniqueness but never told about it would
    # have spent an attempt on a refusal its instructions did not state.
    # Round 4 folds in one more, same contract change, same rule: the published HEADER is compared
    # as emitted, so a procedure prefix the signature does not carry is a drift. Measured as an
    # over-refusal with a MISROUTING message — it blamed argument drift for a source whose arguments
    # were all correct — and the construct occurs in the corpus today, so a generator writes it
    # unprompted. The six specs already said so; a leaf does not read specs.
    "pure-31": "404fed5ddc0077954b8b38e5294a7fd3a56d22064f87430824b2ad4db27dc37f",
    # pure-32 (issue #168, Z1): the pure transport gained TWO templates — `pure_compile_generate`
    # (the IR producer: one JSON document `{ir, last_fail_reason}`) and `pure_compile_verify`
    # (the IR reviewer, returning the same verdict document the generate reviewer returns) — so
    # `compile.generate` and `compile.verify` now run as pure leaves instead of agentic CLI
    # sessions. Nothing in the four previously pinned members moved; the digest changes because
    # `_TEMPLATE_FILES` grew by two. The usual two side effects apply and are not new: exemplars
    # certified at pure-31 or earlier stop being offered, and an orchestration whose `generate`
    # ran under pure-31 cannot be `--resume`d across this bump.
    "pure-32": "a8872df07ad2c2e9fed855f335e17d99e143c01f668b2d515cda40d739c72441",
    # pure-33 (issue #168, round 3): the IR producer's output contract now STATES two host
    # refusals it did not. Round 3's disclosure axis rendered the real prompt and compared it
    # against `_leaf_ir_document_violations`: the `ir.meta.spec_kind`-equals-the-node's-kind
    # clause and the serialize/parse round trip were both enforced and undisclosed, so a leaf
    # met them as a repair turn out of a budget of two, and the round-trip finding named no
    # path to act on. A refusal the leaf is never told about is a turn it cannot converge on.
    "pure-33": "1bc1346d5919215eb7abfc28aa25534645ed876101716da15f8e1c15396915ab",
    # pure-34 (issue #168, round 5): the reviewer template said the phase contract's verify
    # section "states them as a numbered list, and that list is the whole of your scope". The
    # inlined document states that scope FOUR ways — the verify section (V1-V5, V8), a
    # §substep-structure summary naming three of them, a §fixed/knob sentence assigning V6/V7,
    # and this template — so a sentence meant to bound the reviewer instead made the document's
    # own disagreement load-bearing, and the NARROWEST reading drops V2. Measured by the round-5
    # security axis: stripping every `algorithm.steps[].description` from a real certified IR
    # still PASSES `--stage compile`, so V2 at `compile.verify` is the only thing between a
    # de-mathed IR and a `Generate` leaf that cannot read `controlled_spec.md`. The template now
    # refuses every narrower reading BY NAME, including its own sentence.
    "pure-34": "6625f0468c2ac988c31d3cfab38d1a1565933f213d9d7427bb4024cb29a9dd79",
    # pure-35 (issue #169, PR-1): the escalate diagnostician moved onto the pure transport, so
    # `pure_escalate_diagnose.txt` joins the coupled tuple. Its persona, its directive schema
    # and its decision criteria used to live half in `workflow_conductor` constants and half in
    # `skills/workflow-escalate/SKILL.md` (read host-side, hashed by nothing); the template is
    # now the single source and this guard is what makes an edit to it an observable event.
    # The digest below is what three review rounds settled on, after corrections to text a leaf
    # ACTS on: the null-`target_phase` rule (`_parse_directive` REFUSES a null target under
    # `action="reopen"` and discards the whole directive, where the template had said only
    # that null means the current phase), and the untrusted-data instruction its sibling
    # `pure_bundle_repair.txt` carries — the inlined `diagnosis_document` quotes artifact
    # content VERBATIM, some of it written by the agents whose work failed, one of which has an
    # interest in the rollback the diagnostician picks. The provenance is MIXED, not
    # agent-only: `_gather_failure_context` also inlines host-written gate metas, and an
    # earlier version of this comment (and of the template) said the artifacts were all
    # agent-written, which would tell the leaf its firmest evidence is adversarial. pure-35 was
    # introduced by this branch and has never been recorded by a run, so re-pinning it is not
    # editing a historical entry.
    "pure-35": "fa5612cce3f15740f8c5f37a182e2fecd435863ec727e58a6111825dd0fb8a49",
    # pure-36 (issue #169, PR-2): `validate.judge` moved onto the pure transport, so
    # `pure_validate_judge.txt` joins the coupled tuple — and with it the §1 + §3 slice of
    # `RUNNER_OUTPUT_CONTRACT.md`, which is inlined into that prompt verbatim. The judge is the
    # leaf that used to hold tools, and what it used them for was to walk `raw/` with scripts it
    # wrote per run; its template now tells it that the host-computed excerpt is its whole view
    # of that evidence, which is a contract change in the strongest sense — the same leaf, asked
    # the same question, reasoning from a different input. pure-36 was introduced by this branch
    # and has never been recorded by a run — which is also why its digest is RE-PINNED rather
    # than superseded by a `pure-37`: a review round measured the `notes` cap this template
    # states to the leaf (4,000 chars) against the population it has to serve and found it
    # already below a recorded review's real `notes` field (4,272; the corpus runs to 9,773),
    # so the cap moved to 12,000 in the template and in the validator. Re-pinning an entry no
    # run has ever recorded is not editing a historical entry; `pure-37` stays free for PR-3.
    # Re-pinned a second time, in review round 2: the template told the judge that an
    # `all_zero` array is "the shape an unwritten one takes" and therefore a fabrication to
    # fail on. Measured against the corpus, that is false and live — `run_20260802_001`, which
    # the agentic judge certified `pass`, carries 20 all-zero arrays, every one a flat bed or a
    # zero transverse momentum. A compliant judge following that sentence would have failed
    # sound runs, which the billed A/B would have surfaced as a spurious regression.
    # Re-pinned a third time, in review round 3, and the reason is the mirror of round 2's.
    # Round 2 removed the clause calling an all-zero array a fabrication; the DISCLOSURE axis
    # rendered the prompt and read it as the judge, and found the clause beside it doing the
    # same damage: "a metric the excerpt cannot support" is a fail, while round 1 had measured
    # that 16 of 17 metrics on the reference node cannot be supported at any value. A compliant
    # judge had to fail every run in the corpus. The checklist now distinguishes CONTRADICTED
    # (a finding) from not-corroborated (expected, and never a finding), states the asymmetry
    # and the 1-of-17 figure so the leaf knows its window is deliberately narrow, and restores
    # `nan_count` / `inf_count` / `ragged` / `shape` as defects on their own — round 2's own
    # correction had swept them into the all-zero carve-out, where nothing else in the workflow
    # would have caught them. The inlined `RUNNER_OUTPUT_CONTRACT.md` slice moved too: §3
    # promised the judge a "per-test recomputation" it no longer performs.
    # Re-pinned a fourth time, in review round 4, which rendered the prompt on two real nodes
    # and read it as the judge. Three defects, all of them in text the leaf acts on:
    #   * the slot-name instruction was FALSE — the labels read "**Tests (…):**", so ten of the
    #     eleven `<document_key>` names appeared ZERO times in the rendered prompt and the leaf
    #     had to guess them from one example. `evidence_refs` exists only inside `findings`, so
    #     the guess is only ever made on a FAIL: the cost fell entirely on the correct-but-
    #     expensive verdict. Every label now opens with its literal key.
    #   * checklist (c) said "a missing declared variable is a fail". The excerpt's benign
    #     `declared_variables_absent` (per-snapshot; non-empty on THREE cases of a
    #     `pass`-certified node) matches that prose better than the intended
    #     `coverage.missing_required_variables` does. Both are now named, and the neighbouring
    #     keys that are not findings are named as not-findings.
    #   * (b) ordered a `shape` vs `shape_expr` comparison that is not evaluable: `nx_face`
    #     occurs nine times in the prompt and never with a value. Scoped to RANK, with an
    #     explicit instruction not to infer a binding.
    # The inlined `RUNNER_OUTPUT_CONTRACT.md` §3 clause moved again: round 3's fix had removed
    # the only sentence telling the runner-authoring leaf that the VALUES are consumed, while
    # `post_execute` checks key presence only — a shortcut this branch opened and now closes.
    # Re-pinned a fifth time, by round 4's blank-slate axis: checklist (c) told the judge that
    # a non-empty `coverage.missing` / `missing_required_variables` is its own `attribution=code`
    # finding, while `--stage post_execute` refuses ALL THREE coverage conditions before a judge
    # is launched — through the very function this branch moved into the excerpt module. The
    # clause claimed a role the gate owns, in the same paragraph where (f) tells the leaf the
    # gates are the authority for what they check. It now says these are gate-owned, that a
    # non-empty one means the run reached the judge in a state the gate should have refused, and
    # that it is an `attribution=evidence` integrity signal rather than the judge's contribution.
    "pure-36": "b90892edf00f9fcef3320d8b17ed29f053bcd64b00606fa774f07c77842137dc",
    # pure-37 (issue #169, PR-3): the second GENERATE bundle SHAPE. `_TEMPLATE_FILES` grew by two
    # — `pure_generate_generate_harness.txt` / `pure_generate_verify_harness.txt`, the producer
    # and reviewer an `infrastructure` self-test now runs as a pure leaf, where before it was the
    # last live fall-through to the agentic loop. The two side effects are the usual ones and are
    # not new: an exemplar certified at pure-36 or earlier stops being offered, and an
    # orchestration whose `generate` ran under pure-36 cannot be `--resume`d across this bump.
    # The coupled tuple also gained a member: the WHOLE `RUNNER_OUTPUT_CONTRACT.md`, which those
    # two templates inline (the §1+§3 slice the judge sees stays its own member). Re-pinned once
    # inside the same version, by round 1: the producer template was missing the model MODULE
    # name obligation (only the FILE name was stated, and the host only checked the file name),
    # and its `state_bindings` line invited a binding this shape can never satisfy. Re-pinned a
    # THIRD time, by round 2: the reviewer template's checklist preamble sat in separate `\n\n`
    # blocks, so `PURE_REPAIR_STATIC_PARAGRAPH_PREFIXES`' lift carried the header and none of
    # H1-H10 into a cold repair; the paragraphs are folded into one and two producer-side
    # prefixes were added beside them. And a FOURTH time, by round 3, which rendered the prompt
    # and looked for the deterministic gate's rule set: making this leaf pure had cut the only
    # carrier it had (a force-read `CHECKS_MODULE_CONTRACT.md` §5, which a pure leaf does not
    # read), so §5 is now inlined and joins the tuple as its own member. A FIFTH time, by round
    # 4, which measured what that inline actually covers: §5 states three of the seven rule codes
    # the leaf lost, so the rule that pointed at it claimed a completeness it does not have, and
    # the escape hatch beside it did not cover a §5 clause naming procedures of the §1-§4 ABI
    # that this shape has no file for. A SIXTH and last time, closing that gap at the operator's
    # decision: the linter backend now renders its declared rule set for a leaf
    # (`lint.lint_rules_document`), the host inlines it, and it joins the tuple — so adding a
    # code to `RULE_CODES` is a leaf-contract change rather than a silent widening. A SEVENTH
    # and final time, by round 5: with two inlined rule sets the precedence sentence's "this
    # list" no longer had one antecedent, and the reading that made the prose section govern the
    # lint set would have dropped exactly the four codes the previous re-pin delivered. The
    # precedence is now stated by NAME in all three directions. The m3c template's own version
    # string moved with it — it still said 1.0.0, so the two producer templates were telling
    # their leaves two versions of one contract.
    "pure-37": "5ad32d360a1522cae8abedab657d9e15977d9dca357bb029f210b48f7ea88c9f",
    # issue #175: compile.generate rule 3 now sources `direct_deps` from the graph
    # document (a `profile` entry in deps.yaml is not a node), rule 9 pins
    # `profile_selection`, and the profile-document heading says the selected component
    # set is already resolved.
    "pure-38": "3d0d113a217a555a254a9dfaea45053209c2b5d12933fbf8ecc012addf62417d",
    # issue #175 Part B: the generate pair loses every `profile` clause that named a
    # `profile` NODE (the cardinality ladder rung, the module-parameter and `public_api`
    # carve-outs, the OpenMP floor's exemption) — a `profile` is host-resolved at Compile
    # and can be neither a dependency node nor an optimization-unit member. Two rules are
    # UNCHANGED from `pure-38` and must not be read out of this entry as deletions. (Unchanged
    # ON THE PINNED SURFACE, which is what this entry can speak for: the prose statements of the
    # first rule that live OUTSIDE the contract tuple — the glossary entry and the two generate
    # SKILLs — did change their worked example, twice.) The inert dependency-call rule: an
    # earlier revision of this branch deleted it, and review measured that three deterministic
    # gates force a leaf into exactly the shape it describes, so it was restored. G2/H2's runtime-input minimum, including the
    # `profile`/`component` selection result: three successive revisions tried to except a
    # two-key `inputs.profile_selection` from it, each on a premise measurement then
    # falsified — the last of them by a certified `pass` bundle
    # (`shallow_water2d_checks.f90`) that reads exactly those two keys as a per-case guard.
    # The exception was abandoned rather than rewritten a fourth time; a `profile_selection`
    # a runner ignores is a `fail` here, as it was before issue #175.
    "pure-39": "6a73aa8bc9f2bc56c18d08d4160e335cecc38f2401e696cb11f343256cdb2a26",
    # issue #209: `pure_bundle_repair.txt` line 0 said "Your prior reply in this resumed session",
    # which was false on every COLD repair turn — the codex lineage-home-missing fallback (a
    # home-rotation fallback until issue #245) and the
    # usage-wait retry already reached it, and issue #209 makes it the FIRST turn of an outer
    # `reuse` reopen on a provider without warm resume. The line now names the repair without
    # claiming a resumed session, and holds for warm, cold-with-prior-document and
    # cold-without-one alike. Nothing else on the pinned surface moved.
    "pure-40": "e8b555541fec980f75b023dcbe231cde96381c7f3bccc7e6c6e03621a81d8eba",
    # issue #209 round 4: `pure_bundle_repair.txt` is the ONE repair template for all three pure
    # personas, and the producer is the only one whose repair is about content. For the
    # `generate.verify` reviewer and the `validate.judge` judge every repairable class is a
    # document-SHAPE violation, and the joint invariant coupling the decision to the findings makes
    # the cheapest correction of `decision 'fail' requires at least one finding` a flip to
    # `"pass"` — accepted by the host, and a wrong certification. Measured on `origin/main` too,
    # so the template now states that a conclusion the document already carries is not repaired by
    # being reversed. Nothing else on the pinned surface moved.
    "pure-41": "92b95726a9116fa537a1a9d820668bb82b76299fda9a5671aa2078d3eb72989e",
    # issue #209 round 5: `pure-41`'s paragraph was ONE sentence for all three personas, and a
    # round-4 reviewer measured it making two reviewer routes WORSE than silence. It named
    # `severity` immutable, while the correct repair of `fail` + `issue_severity: "none"` is
    # exactly to change the severity; and its topic sentence ("Correct the document, not your
    # conclusion") forbade the one correct repair of a `pass` carrying findings, which is
    # `pass -> fail`, leaving "delete the findings" as the only permitted path. The paragraph is
    # now a `<repair_scope>` SLOT, rendered only for `PURE_VERDICT_PAIRS`, and states the
    # invariant in both directions: either half may be the one to change, and what is forbidden
    # is the dishonest edit rather than a particular field.
    "pure-42": "602fa500871274d19ea2704e6a6083530f15b576b4f155d6d0afd6361b047c80",
    # issue #171 (Z4) round 3: `docs/workflow/RUNNER_OUTPUT_CONTRACT.md` — inlined WHOLE into the
    # `harness` producer's prompt and sliced into the judge's — cited the deleted
    # `generate-generate` SKILL. A round-3 disclosure review found it: the fourth inlined surface
    # still naming a transport this branch removed, and the one three hand-sweeps missed because
    # each grepped a different spelling. The citation is deleted, so the leaf's prompt changed by
    # one clause and the version moves with it. Nothing else in the pinned surface moved — the
    # other round-3 document edits are outside it (`phase_01_compile.md` is excluded by design,
    # and the `phase_02_generate.md` lines are outside the severity-rubric slice).
    "pure-43": "3d863920debf1e3e1767e1a6a952c88a64e80ff6e5450b20a9192307094a79f5",
    # issue #255 (Z6 PR-1): snapshot capture moves off the generated checks getters. The checks
    # ABI is five names (`CHECKS_PUBLIC_NAMES` loses `get_scalar` / `get_r1..r4`), the
    # `generate.generate` template's output contract requires `state_bindings` in the
    # host-rendered convention (`sb_<var> => <var>`, bundle 1.2.0, `state_registration@1`) and
    # its ABI / (C) / (E) paragraphs describe the bound state; the `generate.verify` G5 item
    # judges the bound variables instead of getters; `CHECKS_MODULE_CONTRACT.md` §1-4 gains
    # §1-b and loses the getter signatures; `RUNNER_OUTPUT_CONTRACT.md` §3 names the
    # `initial/<case_id>.json` capture; the `harness` producer template's schema version and
    # bindings bullet move with it. Re-pinned in round 1 before shipping (the version is new
    # on this branch): the judge template names the `initial` key of the excerpt, the harness
    # template no longer says "getter", and the producer template says the compile gate holds
    # `algorithm.state_variables` ⊆ snapshot variables.
    "pure-44": "dbe78f6f396e964c4dc9fb48d95efe95ad692e4ce25c494af55d793cadb1e78a",
    # issue #255 (Z6 PR-2): the `compile.generate` template's rule (7) tells the producer to author
    # `io_contract.primary_predicates` — the host-evaluated corroborant of each test, in the closed
    # grammar the inlined phase contract states — and the `compile.verify` template names the
    # grammar/name-resolution gate as already run and states what fidelity the reviewer judges on a
    # primary predicate. Nothing else on the pinned surface moved (the phase contract's own text is
    # `compile-docs-3`, pinned by `test_derivation_transformation_drift.py`).
    "pure-45": "1e41a376718bc738503681648eb08f3849f543c54448f4e5e64b356295555c76",
    # issue #255 (Z6 PR-3): the `compile.generate` template's rule (7) says every secondary
    # condition carries a `quantity` and the coverage gate refuses an uncovered one, that a
    # run-wide metric and its end-state primary share a name, and how a harness self-test's
    # corroborants are written (no `initial/`, the declared sentinels as list inputs); the
    # `compile.verify` template's fidelity item gains the window / vacuity clauses; the
    # `validate.judge` template's checklist (a)/(b) reads `basis.primary[]` as the host's
    # corroboration record and says a value difference is not a finding; the `harness` producer
    # template's rule (5) says the sentinels a case emits are its declared inputs. (The phase
    # contract's own text is `compile-docs-4`, pinned by `test_derivation_transformation_drift.py`.)
    # Re-pinned in round 1 (new on this branch): rule (7) states the scope rule of the coverage gate.
    # Re-pinned in round 2: rule (7) states it over the cases a corroborant reads.
    # Re-pinned in round 3 (disclosure): the verify template says the gate compares names AND
    # cases read.
    "pure-46": "6f4b83cab5180201a6d9310ed6af643ea695eea44c9d98bce3c134db73c9c5b0",
    # pure-47 (issue #261): the `generate.generate` template's no-metrics stub sentence says
    # `reason_na` is declared exactly as the rendered runner's ABI comment states and that a
    # deterministic gate refuses a `reason_na` without that attribute, on every node — the m3c producer
    # is shown no section of the checks-module contract, so the runner (a backend render,
    # `render-3`) carries the declaration and the template only points at it (of the tree's 34
    # no-metrics stubs 30 carried a fixed-length form and 4 the pinned one; every one of the 32
    # called `metric_compute`s the pinned one — round-1 census, `os.walk`). The
    # contract's §5 gains the same bullet; that slice reaches the `harness` producer only.
    "pure-47": "f20af89bc0c32dbed7b720cb2921099d48606e8761ea91d9f644a4d03f5c6961",
    # pure-48 (issue #266 PR-2): the `generate.generate` template's rule (6a) says how a
    # `spec.type: procedure` argument and the `public_api.interfaces` prototypes lower (a dummy
    # procedure with no intent; one abstract-interface block of prototypes, each carrying the two
    # scope statements, none defined) and rule (1) names C002 for a prototype body; the `harness`
    # producer's rule (1) carries the same rule in its shorter form; the `compile.generate`
    # template's rule (8) says the prototypes are transcribed into `public_api.interfaces` and
    # pinned. Every other pinned surface is unchanged.
    # Re-pinned in round 1: the harness rule (1) states the ORDER of the two scope statements
    # (the compiler refuses the implicit-typing statement before the host-association one).
    "pure-48": "0f9715ba7082b9f4f58407c80595138c0d8e6e0e07e45598512c3d526c230ba0",
    # pure-49 (issue #284, R4-a PR-3): the IR is target-free. `compile.generate` authors no
    # `impl_defaults` (output contract, rule (3) — the graph and `direct_deps` hold no harness —
    # and the knob / toolchain rules deleted, the rest renumbered) and is shown neither the
    # `impl_defaults` schema nor the admissible-toolchain document; `compile.verify` loses the
    # toolchain-admissibility check. The `generate.generate` rule (7) and the `harness`
    # producer's rule (10) become TARGET LOWERING: the profile binds, and the producer declares
    # its parallelization in `target_lowering_plan.parallelization.model` (the OpenMP floor reads
    # that claim). G6 / H9 hold the source to the profile and that plan, and both verify
    # templates gain a `<target_profile>` block. `RUNNER_OUTPUT_CONTRACT.md` and the
    # checks-module contract's audience line drop the deps.yaml-harness wording (both trimmed
    # under their ceilings); phase_02's rubric example follows G6.
    # Re-pinned before merge (pure-49 was never released): both producer templates name the
    # plan's closed optional keys; "the plan's other keys" cost the first adoption run a
    # harness Generate attempt to `unknown key 'layout'` / `'tiling'`.
    # Re-pinned in round 1: the OpenMP floor applies unless the plan EXPLICITLY declines
    # OpenMP (an absent model is the target's backend), in rule (7) and in G6's scope sentence;
    # and both producer templates say `fusion` fuses optimization-unit members, never loops.
    # Re-pinned in round 2: G6's scope sentence no longer lists "no model at all" among the
    # plans the floor skips, and says a declared `none` is the producer's claim the floor trusts.
    # Re-pinned in round 3: G6 also fails a stated reason the loops contradict, and H9 drops the
    # knob layer's "read the plan by MEANING rather than by key name". (Unmerged, not unused:
    # the adoption run's Generate outputs were certified under an earlier pure-49 digest; a
    # re-pin moves no derivation key, and none of them fails the floor at HEAD.)
    "pure-49": "c365b94e438dbe75a43a0a096993166f263e8a9f55ccc8f0747c7b9302b2142f",
    # pure-50 (issue #289, R4-b PR-2): the generate templates' Fortran rules move into language
    # fragments the host composes by the request's `pure_language` (composed for `fortran` the
    # two templates are byte-identical to pure-49's), and the checks-module contract splits
    # into a language-neutral §1-§4 and a language binding: Compile is shown the neutral
    # sections only, the `generate.verify` reviewer the neutral sections followed by the
    # binding's (its template's label says so), and the `harness` producer's gate guards are
    # the binding's §5. The runner-output contract's Fortran descriptor rules move to a binding
    # inlined after it in the `harness` prompts. Known side effects, as for every bump:
    # `_resolve_exemplar_source` stops offering exemplars certified at pure-49 or earlier, and
    # an orchestration whose `generate` ran under pure-49 cannot be `--resume`d across it.
    # `pure-50` has not shipped; round 1 of its review renumbered the Fortran binding so its
    # §1-§4 correspond section for section to the neutral contract's (the bound state is §1-b,
    # and §2 spells the neutral §2's values), which is part of the same contract change.
    # Re-pinned in place for the R4-b PR-4 preconditions (issue #289), after pure-50 shipped:
    # three Fortran spellings left in the NEUTRAL `pure_generate_verify.txt` (the gate-checked
    # classes' `intent(out)`, G4's `associate` binding, G7's `call` / slice clause) became
    # language markers whose Fortran fragments carry the same words. The prompt a leaf
    # receives, composed for `fortran`, is byte-identical to the one this version shipped
    # (measured: `_compose_language_fragments` over origin/main 3c117410's template and over
    # this one are equal), so the CONTRACT is unchanged and a bump — which stops
    # `_resolve_exemplar_source` offering every pure-50 exemplar and refuses `--resume` across
    # it — would cost the corpus for no change in what any leaf reads.
    # Re-pinned in place again in that change's round 2, on the same ground: the `harness`
    # producer template's abstract-interface / host-association / implicit-typing sentence
    # became `{{language:interface_prototypes}}` (a new Fortran fragment file carries it), and
    # the composed prompt is again byte-identical — measured for all 12 launch templates.
    # Re-pinned in place a third time by R4-b PR-4 (issue #289), on the same ground: the
    # `harness` producer template's "nothing else may `use` it" became
    # `{{language:runner_import}}` (the Fortran fragment carries "`use`"), and every
    # `pure_*.txt` composed for `fortran` is byte-identical to origin/main 94faa816's (measured
    # by composing each through `_compose_language_fragments` in both trees). Re-pinned again in
    # the same PR when the second language joined the tuple: its fragment file, and — the tuple's
    # per-language members now being derived from the registry rather than naming the Fortran
    # modules — its lint rule set, gate guards, checks-ABI slices and runner-output binding.
    # The Fortran entries of those members are the same bytes as before, and the composed
    # Fortran prompts are unchanged (measured again, as above), so no leaf that has ever run
    # reads anything different; the `cuda_cpp` entries are read by no run yet. Round 3 of that
    # PR's review re-pinned it once more for the `cuda_cpp` checks-ABI §5 alone (the header,
    # reserved-identifier and line-splice rules), and again in the same round for three more
    # `cuda_cpp`-only texts (§5's top-level-source rule, the verify fragment's reading of H5's
    # "declared bounds", the runner-output binding's non-finite item), on the same ground.
    # Re-pinned in place by R4-b PR-6 (issue #289): the `cuda_cpp` physics fragments
    # (`generate_generate.txt`, `generate_verify.txt`), the `cuda_cpp` checks-ABI binding's
    # §1-§4, and the checks-ABI names / status width becoming per-language members (the second
    # runner renderer). Every prompt a run has composed under `pure-50` is byte-identical to
    # origin/main 4f81d082's, measured by composing in both trees: every `pure_*.txt` for
    # `fortran` with the Fortran binding slices, runner-output binding and lint rule set, and
    # the two `harness` templates for `cuda_cpp` (the certified `harness_cpp_gpu` producer's)
    # with its §5 gate guards, runner-output binding and lint rule set. The binding's §1-§4 reach
    # only a `cuda_cpp` physics reviewer, and no `cuda_cpp` physics prompt had been composed.
    # (A round-1 review found §5 changed by one sentence in an earlier version of this entry's
    # commit, which this claim would then not have held for; the sentence was reverted.)
    
    # Re-pinned again in rounds 2 and 3 of its review, each time for `cuda_cpp` physics inputs
    # only: the physics fragments (rule 1 (b), rule 4, rule 6a) and the `cuda_cpp` binding's
    # §1-§4 (its §4, the I/O rule), which reach only a `cuda_cpp` physics producer and reviewer.
    # The same two compositions were re-measured byte-identical each time. (Round 4 of the
    # review found the first versions of these two lines naming rule 1 — changed in round 1 —
    # and omitting §4.) Round 5 moved them again — rules 4, 6a and (b) of `generate_generate.txt`
    # and §4 of the `cuda_cpp` binding (`extern "C"`) — and the same two compositions were
    # re-measured byte-identical to origin/main 4f81d082.
    "pure-50": "587e7856ddb8e0cce0719a6f7e99b648c4e06d3f4139918aca5054b32edfd974",
    # ...and the digest `pure-50` SHIPPED with (origin/main 3c117410), kept as a history entry
    # of its own so the in-place re-pins above do not cost this file its revert check: a later
    # version whose tuple returns to these bytes collides here (`test_no_empty_version_bump`),
    # exactly as it would have with the entry unedited. Round 3 of that change's review
    # measured the loss without it (restoring main's templates under a new version passed).
    "pure-50@3c117410": "25f1d92a66cb004d69e3283680c00ec04dc2f2d0849bd1e84280122380451671",
    # pure-51 (issue #307 PR-1): the `cuda_cpp` physics fragments forbid a host fallback — the
    # producer's `target_lowering_floor` says a failed CUDA call is a failure of the operation
    # and that `Validate.execute` traces the run on the device (every kernel the sources define
    # must execute), and `generate.verify`'s G6 scope fails a fallback whatever the plan. A
    # bump, not an in-place re-pin: unlike the pure-50 re-pins, a prompt that has been composed
    # (R4-b PR-6's billed `cuda_cpp` run) now reads differently. Composed for `fortran`, every
    # `pure_*.txt` is byte-identical to origin/main 6f5582ba's (measured by composing each
    # through `_compose_language_fragments` in both trees); for `cuda_cpp`, exactly
    # `pure_generate_generate.txt` and `pure_generate_verify.txt` differ. The bump's usual side
    # effects apply to every language: `_resolve_exemplar_source` stops offering pure-50
    # exemplars, a `generate` run under pure-50 cannot be `--resume`d across it, and — the
    # version being a member of the compile, generate and validate transformation tuples
    # (`tools/derivation.py` `transformation_tuple`) — every node's Compile, Generate and
    # Validate keys move, the Fortran nodes' included.
    "pure-51": "7c422cfc53f5a8477c7fca0e56b215828d9d1e0ff04cc5bc07cc24c717317deb",
    # pure-52 (issue #307 PR-3): the `cuda_cpp` fragments say what the device-trace gate cannot
    # see — the presence floor asks only that a kernel exist, so `generate.verify`'s G6 scope now
    # fails a parallelizable loop the plan names that runs on the host (beside a stub kernel, or
    # behind a branch the cases never leave), and a plan that drops such a loop without saying
    # why; the producer's `target_lowering_floor` says each launch must do its loop's work and
    # that a kernel the trace never saw is launched where the cases reach it with a valid launch
    # configuration, and removed only when its work is not needed, never moved to a host loop.
    # Composed for `fortran`, every `pure_*.txt` is byte-identical to origin/main 696886c5's
    # (measured by composing each through `_compose_language_fragments` in both trees); for
    # `cuda_cpp`, exactly `pure_generate_generate.txt` and `pure_generate_verify.txt` differ. The
    # bump's usual side effects apply to every language, as pure-51's comment above states.
    # Re-pinned within PR-3's review (round 4, before any record carried pure-52): G6 fails a loop
    # the plan PUTS ON THE DEVICE that runs on the host, and holds a loop the plan keeps on the
    # host like a declared `none` (a reason about the loop itself) — round 3's wording also
    # failed a loop a plan named on the host WITH a reason (the real advdiff1d_linear plan's
    # ghost copy), and exempted only a loop dropped from the plan; the producer is told what
    # such a reason is.
    # Re-pinned in place by R4-c PR-2 (issue #316), on the pure-50 re-pins' ground: the OpenMP
    # presence-floor text moved VERBATIM out of the Fortran fragments (`target_lowering_floor`,
    # `checklist_g6_floor_scope`, both now empty) into `backends/parallel/openmp/`, composed by a
    # new `{{parallel:<name>}}` marker placed right after each language marker. Every one of the
    # 12 launch templates, composed for the two checked-in targets (`fortran` + `openmp`,
    # `cuda_cpp` + `cuda`), is byte-identical to origin/main b37ce9a6's (measured by composing
    # each in both trees). Two templates (`pure_generate_generate.txt`, `pure_generate_verify.txt`)
    # compose differently for pairs no target profile names: `fortran` + `none` and `fortran` +
    # `mpi` now omit the OpenMP paragraph the Fortran fragment used to carry, and `cuda_cpp` +
    # `openmp` now carries it (its sentences are conditioned on a `fortran` language).
    "pure-52": "81d1b0d712a5872f2c0a336a9ccef7a59cf3d62bdaf1c258f64db0a4a3ea0ffd",
    # ...and the digest `pure-52` SHIPPED with (origin/main b37ce9a6), kept as a history entry on
    # `pure-50@3c117410`'s ground: a later version whose tuple returns to these bytes collides here
    # (`test_no_empty_version_bump`). Without it, reverting R4-c PR-2's move under a new version
    # passed (measured in that PR's review, round 3).
    "pure-52@b37ce9a6": "ad84c159f4559465873d335593e9145237b88e7c0e6db78dc03d1010ba3f14c7",
    # pure-53 (issue #316, R4-c PR-4): the `mpi` parallel backend declares `prompt_fragments`,
    # so a `fortran` + `mpi` producer is told the MPI floor (the harness is the only way to the
    # runtime, the partition variables, the halo exchange, the reductions) and its reviewer the
    # floor's scope — where both were composed to nothing until now; and the neutral producer
    # template no longer tells every producer that the harness manifest backs no residency but
    # `host` (false for the `fortran_cpu_mpi` manifest). The Fortran runner a distributed
    # harness renders (its ABI comment is part of what the producer reads) is new with it.
    "pure-53": "cd73094b849774ec8b44fc1614568c6db05cd5f1a50963251fc859b6c9cd45b9",
    # pure-54 (issue #346): G2/H2 name the RUNTIME case inputs and ask that the code follow the
    # route the IR gives each one (Compile V9), and the Generate severity rubric's `major`
    # example becomes "a runtime case input the IR routes nowhere"; the PROVENANCE inputs
    # (`profile_selection`, `test_profile_id`, `test_profile_version`) leave the code-side
    # obligation. This REVERSES the pure-39 stance above (operator decision, 2026-09-30) on three
    # grounds: the certified profile bundle that read the two keys proved possibility, not
    # obligation; #346 measured the cost of the obligation — two providers, three reviews, two
    # verdicts on one IR shape, two terminal CPU runs; and the pointer is pinned
    # deterministically at Compile (`_validate_profile_selection`, when the sidecar's `profiles`
    # is non-empty) and the test-profile pair is recorded by the host (issue #346 PR-2).
    # The compile producer gains rule (8) (author a route per runtime input) and the compile
    # reviewer's backstop count becomes three. G3/H3 count a runtime input whose value differs
    # across cases as a case-dependent difference; a null member (`boundary: {kind: none}`) asks
    # the code for nothing unless the IR gives that aspect content for the case; G2/H2 carry
    # V9's list of route forms, since this reviewer is not shown phase_01. A runtime input is a
    # value the node's algorithm takes, whether or not a predicate also reads it (review round 2
    # replaced a JUDGMENT key class that over-refused the harness round-trip sentinels).
    "pure-54": "f6e4a87d9d32c61de34f9bb5620364dff922cb7c3fb8743152a99099a36bf37f",
    # pure-55 (issue #358): the compile producer's rule (7) no longer licenses a `tests.md`
    # meaning of `profile_selection` under `profiles: []` — no case of such a node declares the
    # field (the phase contract's schema block states it once). A compile leaf reading it
    # authors no `profile_selection` on a harness where a pure-54 leaf did (seven shapes of the key
    # across the 27 harness IRs with `verification_status: pass` in the primary checkout's
    # `workspace/ir/`, counted at 88a7953b), which is why the key moves.
    "pure-55": "1c57e6105f642be2b56efc0bff1ea4b2d1b631425cc343bbd02c464c14bd8ca4",
    # pure-56 (issue #365): §2 of the inlined runner-output contract says one `perf.json` per run
    # and `walltime_sec` = the case executions, final before `write_perf` (pure-55 said "whole
    # execution" and "per single case execution"); rule (6) and H7 of the harness templates say
    # "once per run" where pure-55 said "per case". A harness leaf reading it writes one perf
    # record where a leaf under the old wording could write two (measured: cpp_gpu
    # `src_20260930_003`, authored at pure-54 — pure-55 left this wording unchanged), which is why
    # the key moves.
    "pure-56": "11684187b2b38605acc4efc27e9e7c6eae2638182189f8f18a34be7e9fe12091",
    # pure-57 (issue #315): §4 of the inlined runner-output contract names the one spelling of a
    # non-finite real (`NaN` / `Infinity` / `-Infinity`, by branching on the value; never `null`,
    # never a stop), both language bindings give the idiom, the checks contract says a computed
    # non-finite metric is not N/A, and rule (7) / H8 of the harness templates cite §4. Under
    # the wording pure-56 left unchanged a harness leaf wrote `null`, a throw, or the raw `%.16e`
    # token (the three spellings measured on sources authored at pure-54 / pure-55), which is
    # why the key moves.
    "pure-57": "9228f94ec8eb23d97268bbe10b6fdec4dc150f105305747878bd5d3463cf3ca8",
    # pure-58 (issue #315 follow-up): §4 scopes "never stops the program" to SERIALIZING a
    # non-finite value — a writer may still stop on an input that violates its own stated
    # precondition (a non-positive `walltime_sec`) — and both bindings say "in the emitter". Under
    # pure-57 a codex verify leaf graded a `write_perf` `error stop` on `walltime_sec <= 0` as an
    # H8 violation (orch_20261001T041151Z_658f30c5, the #315 MPI closing run), which is why the
    # key moves.
    "pure-58": "9e69c3b83903ab836b4d6338d6ded8710c2412e88e5e027db6377c8468df3d91",
    # pure-59 (issue #368): §3 of the inlined runner-output contract says which directories the
    # host pre-creates in a run directory — `raw/state_snapshots/` for every runner, its
    # `initial/` only for a host-rendered one — so a harness leaf may write a strict case
    # fan-out check. Under pure-58 the host also pre-created `initial/` for a hand-authored
    # runner, and a strict check refused it (cpp_gpu `src_20261001_003`,
    # orch_20261001T041151Z_c0ec0466), which is why the key moves.
    "pure-59": "b2ada46cdae8723a31399be467c7914d30d889924ff87efffccd83695dd2d610",
    # pure-60 (issue #314): the inlined checks contract's §1 `case_run` row and §4, both
    # bindings' CHECKS_ABI, and rule (F) of both language fragments say `case_run` reaches the
    # model's published operation and a leaf source gives that name to nothing of its own. A pure-59 leaf was
    # never told, and probe g18 (a checks source computing the state inline) passed the gate,
    # which is why the key moves.
    "pure-60": "220b63a073fd6e2dec9facb42fe47006ce0932e18caa02026ee158ecaf7868b4",
    # pure-61 (issue #380, PR-1): the `cuda_cpp` header declares a pointwise operation of a
    # `component` `__host__ __device__` (render-7). Rule (6a) of the producer fragment says to
    # define it with that pair, device-legal and launching nothing, and that such a node's plan
    # declares `"model": "none"` (its component loop would otherwise meet the presence floor);
    # the reviewer's G6 item reads that as the binding, and its dependency_call_consistency item
    # lets a kernel call such a dependency; §5 of the CUDA C++ checks-ABI binding says the same.
    # The lint and syntax argvs a leaf is shown (rules (1) and (3), the lint rule set, §5)
    # carry `-rdc=true`, and §5 no longer calls a kernel over the shared-memory limit a lint
    # failure (under relocatable device code the device link refuses it). Measured by diffing
    # this tuple against origin/main 977c2051's: the two `cuda_cpp` fragment files,
    # `checks_contract_gate_guards_section/cuda_cpp` and `lint_rules_document/cuda_cpp` moved,
    # and no other member, so every prompt composed for Fortran is unchanged. A pure-60 leaf
    # was told "a HOST function: no `__device__`", which the pin now refuses for the two
    # shallow-water flux components, and a pointwise operation was a host function its
    # consumer could reach only from a host loop, which is why the key moves. (Re-pinned in
    # place within PR-1's review before it shipped — round 1: the `none` plan, G6, the argvs;
    # round 2: a pointwise body is compiled for the host too (its helpers, `#pragma unroll`),
    # and G6 states the pointwise criterion instead of pointing at a header it does not see.)
    "pure-61": "c170f3260ade703c93b6ba18a7bb533b3647301baf222bf92945d6ebc889d5b3",
    # pure-62 (issue #380, PR-2): the `cuda_cpp` producer's `target_lowering_floor` replaces the
    # per-call round trip with a recommended DEFAULT — a device buffer allocated once at
    # namespace scope and reused, one copy each way per call with intermediates kept on the
    # device, one launch over the whole range calling a `__host__ __device__` dependency inside
    # it — which a plan that states another shape in `accelerator_mapping` overrides; the
    # reviewer's G6 item holds the source to the plan's stated shape and to the default only
    # where the plan is silent; §3 of the CUDA C++ checks-ABI binding says the runner's `finish`
    # releases the kept buffers. Measured by diffing this tuple against origin/main 7e9c2232's:
    # the two `cuda_cpp` fragment files and `checks_abi_binding_sections/cuda_cpp` moved, and no
    # other member, so every prompt composed for Fortran is unchanged. Measured, not assumed:
    # every `cpp_gpu` component source authored at pure-60 allocates and frees device memory on
    # every call and copies its whole input in and output out per call — the fragment told it to
    # ("every buffer freed on every path"; issue #380's table over the shallow-water components'
    # `_model.cu`) — and the channel problem's step allocated 15 buffers per step, so its
    # five-day case could not finish inside the site's 10-minute bound
    # (orch_20261002T004426Z_a1463874), which is why the key moves. (Re-pinned in place within
    # PR-2's review before it shipped — round 1: rule (4) states that a `nullptr` reset is not
    # an input; G6 counts the copies a host callee's arguments need as part of the default and
    # exempts the default's capacity branch from G4; growth frees the smaller buffer. Round 2:
    # the default hands a kept buffer to its kernels and helpers as an argument, and rule (4)
    # says a namespace-scope name read inside a function is not followed — round 1's statement
    # of a namespace-scope reach was reverted with the reach, operator decision. Round 3: a
    # callback whose signature an interface fixes reads a kept buffer by name; a pointwise
    # dependency called from a host loop is a loop kept on the host, under the existing rule.)
    "pure-62": "e44337abda0468544dc0a04bf46096fecae477a25eaed04efeea309be1171189",
    # pure-63 (issue #384): the `cuda_cpp` producer's `file_modules_meaning` says a file lists
    # the namespaces whose DEFINITIONS it provides, each by exactly one file, and that a
    # `problem` node's `<spec_id>_model` namespace — which the checks source reopens only to
    # declare the operation — belongs to the model file alone; rule (6a) says that reopening
    # adds nothing to the checks file's `modules`. Measured by diffing this tuple against
    # origin/main b27b4529's: `language_fragments/language/cuda_cpp/generate_generate.txt`
    # moved and no other member, so every prompt composed for Fortran is unchanged. Measured,
    # not assumed: the first `cpp_gpu` bundle of `problem/shallow_water2d_channel@0.2.1`
    # listed `shallow_water2d_channel_model` in both files and was refused by
    # `validate_bundle`, costing one of the two repair turns
    # (orch_20261002T140410Z_20f43acc), which is why the key moves.
    "pure-63": "750a658ac2c1043827ed0262afa0b3b389acba122d0483fcafcf5defdcf1444b",
    # pure-64 (issue #389): the two neutral generate templates say a `helper` /
    # `internal_module` file is not reachable from the model — a consuming node is staged the
    # `<spec_id>_model` file alone, so the model compiles alone against the dependency closure,
    # which the gate's new model-alone probe checks. Measured by diffing this tuple against
    # origin/main 83de39fd's: `pure_generate_generate.txt` and
    # `pure_generate_generate_harness.txt` moved and no other member — no language fragment.
    # Witness: orch_20261003T010742Z_62b48625 certified a harness source whose model `use`s
    # its `internal_module`, and the dependent orch_20261003T013455Z_93800b16 ended fail_closed
    # (`leaf_exit=1`) at a gate whose leaf could fix nothing.
    "pure-64": "3209d995cf217c78967fe4fe429a72903a8a1711cede7a8e62b625f4fe0ff407",
    # pure-65 (issue #391): the `Output contract (verify verdict)` paragraph the three verify
    # templates share says a `fail` lists EVERY defect the review found, one `findings` entry
    # each, whether its subject is the artifact under review or an input; that
    # `last_fail_reason` states the corrections as a whole; and that `issue_severity` is the
    # value first in the order `major`, `critical`, `minor` among those the findings earn (a
    # `major` input defect survives the cold re-run a `critical` calls for). And
    # `RUNNER_OUTPUT_CONTRACT.md` names the Diagnostics contract section of `tests.md` by name
    # (§5) instead of the stale `§3`.
    # Measured by diffing this tuple against origin/main 05ee5541's: the three verify templates,
    # `runner_output_contract_document` and `runner_output_contract_sections` moved and no
    # other member. Witness: orch_20261003T044645Z_7cdf7aa7 (codex,
    # `infrastructure/harness_fortran_cpu@0.7.0`) failed generate.verify on attempts 2-4 with
    # one finding each — three defects that issue #391 reports were all present in attempt 2
    # — and ended `generate exceeded 3`.
    "pure-65": "53acee8bb3f6845d851e93f887ad72a245aa7a76f35db08ddaf949c8a2421957",
    # pure-66 (issues #399, #400): `CHECKS_MODULE_CONTRACT.md` §1 says the runner reads `ok`
    # from neither callback, so no value of `ok` is a finding, and both bindings and both
    # producer fragments' clause (C) drop every sentence that gave a value of `ok` a meaning
    # (#399); G6 and rule (7) say the checks module is measurement code whose loop lowering is
    # never a finding and needs no plan entry, and the CUDA fragments scope their host-loop
    # sentences to the model source (#400). Measured by diffing this tuple against origin/main
    # 39a324cb's: `pure_generate_verify.txt`, `pure_generate_generate.txt`, the two `cuda_cpp`
    # fragments, the `fortran` generate fragment, `checks_contract_abi_sections` and both
    # `checks_abi_binding_sections` moved and no other member. Witnesses: verify `9584fbf8`
    # (orch_20261004T005822Z_ad2580df), `97ecd3cd` (orch_20261004T033948Z_aa04589e) and
    # `82d5071e` (orch_20261004T053000Z_77ee7ba6) failed a guard case's `ok=true`; `9584fbf8`,
    # `97ecd3cd` and `4cec9676` (orch_20261004T005821Z_d87fb2fb) failed serial / host loops of
    # the checks module.
    "pure-66": "1530294f3ed428dc6753d09a7eda334f0c6812a676ca4cdcca1069d7d6c2fce6",
    # pure-67 (issue #415): both generate templates say the leaf does not author the build
    # control file, and state the order the host writes into it — the model first, every
    # private role after it, a unit-shared file before the member's own within a role — and
    # what `compile_after` may and may not order; the Fortran binding's §5 and both Fortran
    # generate fragments say a §5.1 module parameter has one binding in the model file (a
    # further module there spells the kind under a name of its own).
    # Measured by diffing this tuple against origin/main d0c5e7ae's: `pure_generate_generate.txt`,
    # `pure_generate_generate_harness.txt`, both `fortran` generate fragments and the
    # `fortran` `checks_contract_gate_guards_section` moved and no other member. Witness:
    # orch_20261005T053107Z_cb3247f1 (codex, `harness_fortran_cpu_mpi`) — a private file that
    # imports the model was refused against the host's own control file, and the leaf's repair
    # (the module moved into the model file) was refused for importing `dp`.
    "pure-67": "5f860e7c20d192c2a76cc45deeeadb593d505a7de5ccb7b3ee9809dfe9fa3bf6",
    # pure-68 (issue #417): both generate templates gained the "IR is the whole behavior"
    # obligation — m3c rule (8), harness rule (12) — and each rules header names the reviewer as
    # its holder. An input rejection, validation, early termination or call the IR and the
    # inlined contracts do not state is an addition, and an IR-restricted operation is not
    # widened to every case. Not additions: what another rule of that prompt requires, and
    # reporting a failure the runtime itself returns (m3c: I/O, allocation, device-call status;
    # harness: I/O, allocation, argument-retrieval status) ONLY where that report changes no
    # answer for an input the IR accepts. A validation stop the IR omits (an argument range or
    # count check) stays an addition by intent. Measured by diffing this tuple against
    # origin/main a4d290a0's: `pure_generate_generate.txt` and
    # `pure_generate_generate_harness.txt` moved and no other member. Re-pinned in place during
    # the review loop (not shipped). Witnesses: orch_20261005T093823Z_2a477319 (codex,
    # `harness_fortran_cpu_mpi`, fail_closed — extra `parse_cases` rejections and a duplicate-id
    # termination present from attempt 1) and orch_20261005T093823Z_19c47ceb (codex,
    # `harness_fortran_cpu` — `check_performance` called unconditionally where the IR restricts
    # it to one case).
    "pure-68": "ae5a76f956625dddb12890c30af121e1f7089b72c6f65a6c9a12382d3970f5cc",
    # pure-69 (issue #424 PR-2): the generate verifier's scope sentence names "the host-authored
    # build control file" where it spelled one build system's basename (`src/Makefile`); the
    # leaf is told the same scope without being told which build system the target uses.
    # Measured by diffing this tuple against origin/main 2e04c2c3's:
    # `pure_generate_verify.txt` moved and no other member.
    "pure-69": "78817eb8d6767bdabb91ac99cfa3b13127bc6df741452a81e59847a8d46ade83",
    # pure-70 (issue #424 PR-3): the exemplar gate-drift note each language appends to the
    # exemplar block joins the tuple (`exemplar_gate_drift_note`) — it is leaf-read text authored
    # in the language backend, so an edit to it used to reach the leaf with the version unmoved —
    # and the Fortran note drops its pointer to `docs/backends/language/<language>/CHECKS_ABI.md`,
    # a path a pure leaf cannot read; the gate and the idiom it states are unchanged.
    "pure-70": "08fc6af40cefadf3d5acc552381ff20e98d0593e70fff01006389728b5c54274",
    # pure-71 (issue #442): the Fortran binding's §5 gains a last bullet — no derived type that
    # contains itself through allocatable components, directly (array or scalar) or through
    # another type; the GNU Fortran release the `fortran` targets build with double-frees the
    # direct form when a populated node is copied or appended and never finishes compiling the
    # indirect one, and no gate reads for either. Represent a tree as a flat array of nodes holding integer
    # child indices. The harness producer is the only leaf that receives §5. Re-pinned in place
    # during the review loop (not shipped). Measured by diffing
    # this tuple against origin/main 8a6bc0e1's: the `fortran`
    # `checks_contract_gate_guards_section` moved and no other member. Witness:
    # orch_20261007T141634Z_85026fe2 (codex, `harness_fortran_cpu_mpi`, `fortran_cpu_mpi`,
    # `validate.execute` rc=134 on every rank, in the self-test's JSON parser).
    "pure-71": "7cc1230e5f4a290e5d9b938d15408abac499d5f7dc932144a9fdff943cfc89d8",
    # pure-72 (issue #469 PR-5): `RUNNER_OUTPUT_CONTRACT.md` §5's relative-output-path bullet
    # cites the build system's control-file document (`CONTROL_FILE.md` §2) where it cited "the
    # Makefile contract in `phase_02_generate.md`", a section that moved to the `make` backend in
    # issue #289. The file is digested whole, so this one line moves the tuple; the runner
    # contract is unchanged. The same PR's edit to `phase_02_generate.md` G4 (the unused-dummy
    # binding no longer spelled in Fortran) is outside the hashed severity-rubric slice and moved
    # nothing (measured: the drift test passed with that edit alone).
    "pure-72": "8b15cdb49fa364a7d874ad86a2207cd0ab0d85007285a7bc71c35cc1b6b1c4c3",
    # pure-73 (issue #477): the Fortran binding's §5 gains a last bullet — a structure
    # constructor is not given a deferred-length character component of any object; the GNU
    # Fortran release the `fortran` targets build with gives that component an empty value in the
    # new object, and no gate reads for it. Copy it through a local variable, an expression or
    # per-component assignment. The harness producer is the only leaf that receives §5. Measured
    # by diffing this tuple against origin/main b05b4ee2's: the `fortran`
    # `checks_contract_gate_guards_section` moved and no other member. Witness:
    # orch_20261013T082603Z_14368a80 (codex, `harness_fortran_cpu`, `fortran_cpu`,
    # `validate.execute` post-execute refusal, `checks` = `{"": …}`). Re-pinned in place during
    # the review loop (not shipped): the remedy names an integer-variable subscript, since a
    # subscript calling `size`, `min` or `max` faults or empties the component on that release,
    # and the copy goes through a DEFERRED-length local (a fixed-length one under `trim` comes
    # out NUL-padded at -O2).
    "pure-73": "6c178e923c1aec4c11666792c03483061e28148f04cdfeb6fb3729e27e9e3e80",
    # pure-74 (issue #483): `pure_compile_generate.txt` rule (5) gains four authoring
    # obligations on `primary_predicates` the gate cannot see — (a) a `quantity` names the same
    # thing on condition and corroborant, (b) a corroborant some state can fail, (c) every
    # threshold, `op` and scope carried over unchanged, (d) the expression is the definition as
    # written and its state reads are in `required_raw_variables` — and its closing sentence
    # says a read only inside a term constant by form is no read (the gate now refuses it).
    # Measured by diffing this tuple against origin/main 146861b1's: the
    # `pure_compile_generate.txt` template moved and no other member. Re-pinned in round 1 before
    # shipping: (b)'s CFL example is a stability bound (`le`) over only the initial-state speed,
    # and an `xfail` guard's exceedance over the initial state is not it. Round 2: (a) a guard
    # that leaves no state fact takes the §5 statement, (d) excludes the time variable, and the
    # closing sentence names the negated-add form, spelled the same.
    "pure-74": "9ccb55b18ffcb6cc85e0eb2f69727a597508defc420fb72cdc332cf0a71e8047",
    # pure-75 (issue #486): the consumer's dependency surface now carries each component
    # dependency's `public_api` `signatures` / `interfaces` / `module_parameters`. The
    # `pure_compile_verify.txt` heading of `<dependency_surface_document>` says so and points the
    # reviewer at the phase contract's V4c-iii (a local procedure passed to a procedure-typed
    # argument states its arguments by the listed prototype), and `pure_compile_generate.txt`
    # rule (4) says the catalog carries the ABI. Measured by diffing this tuple against
    # origin/main e96ce253's: those two templates moved and no other member. No gate changed, so
    # no IR is newly refused. Witness: issue #486 (codex `compile.generate` declared
    # `Compile fail` in 3 of 8 rolls on `problem/shallow_water2d_channel@0.2.3` for the
    # prototype it was never shown). Re-pinned in round 3 before shipping: the reviewer's
    # scope sentence counts four items with no deterministic backstop (V4c-iii added).
    "pure-75": "0864c29cc21a8ec3b5ee7f9edee58498adbc477dc3d19769252ae2d413060b66",
    # pure-76 (issue #510): a cold-fallback repair re-states the launch prompt's whole body
    # (`_leaf_launch_body`) instead of lifting named paragraphs by prefix and re-inlining
    # `pure_context` under bare keys, so every label paragraph and the persona sentence reach a
    # cold repair. Members moved: `templates["pure_bundle_repair.txt"]` (line 1 gains "You have
    # no gate or repository write authority."; the five slots `<output_contract>` …
    # `<pure_context>` become `<prior_document>` `<launch_body>`) and `repair_static_prefixes`
    # is gone with the enumeration it pinned. The eight launch templates did not change. No gate
    # changed, so no IR or bundle is newly refused. Side effects as before: an exemplar
    # certified at pure-75 or earlier stops being offered, and an orchestration whose
    # `generate` ran under pure-75 cannot be `--resume`d across this bump.
    "pure-76": "f977f2c14da9b20bcc4880ee82dbe356ae212db6dbb284401f65bedbeeb8b478",
    # pure-77 (issue #512): the process grid the host imposes. Members moved: the `mpi`
    # fragments (`parallel/mpi/generate_generate.txt` §target_lowering_floor: the grid queries,
    # the partition / halo exchange along a grid dimension, the eight partition variables per
    # bound array, the corner exchange order, the replication threshold per dimension,
    # `distributed_state@2`; `generate_verify.txt` §checklist_g6_floor_scope: the same held to
    # the kernel) and `pure_generate_generate.txt` (its capability example names
    # `distributed_state@2` as the manifest lists it). The gates that moved with them are the
    # `mpi` presence floor (`sb_<var>_axis1` / `_axis2`) and the checks-source gate's required
    # metadata. Side effects as before: an exemplar certified at pure-76 or earlier stops being
    # offered, and an orchestration whose `generate` ran under pure-76 cannot be `--resume`d
    # across this bump.
    "pure-77": "af6350bf9f141f8ff4b2a019d41a36ba1a86a2505da0121f0b2ac811728c7738",
    # pure-78 (issue #512, PR-4a closing run): a component's published operations are called by
    # consumers on their own rank's block, so the distribution of a component's cases lives in
    # its checks module and its model names no harness operation; a problem drives its
    # components on its block. Members moved: the `mpi` fragments
    # (`generate_generate.txt` §target_lowering_floor, `generate_verify.txt`
    # §checklist_g6_floor_scope). The gate that moved with them is the `mpi` presence floor
    # (a component model naming a harness operation is refused).
    "pure-78": "a0d57d208ea8c2bcecb186b96617927fcf75ce5ec1fa24d30afc418590f3e904",
    # pure-79 (issue #512 PR-4b): the `mpi` producer and reviewer fragments state the replicate
    # threshold as `p_d * m_d`, `m_d` the larger of `ng` and the smallest block extent the
    # operations a case calls on a block accept — at `ng` alone a component whose operation
    # refuses a one-cell block failed its guard under the grid (4, 1) the sweep runs, and
    # deadlocked under (3, 1). Members moved: `generate_generate.txt` §target_lowering_floor,
    # `generate_verify.txt` §checklist_g6_floor_scope. Re-pinned in place (unshipped) by round 3:
    # the `mpi` fragments say the sweep's runs start fewer than `execution.ranks` processes, and
    # the `openmp` fragments (§target_lowering_floor, §checklist_g6_floor_scope) say a region's
    # team is never pinned to one thread or switched off on the test cases (round 4 corrected the
    # rationale: each run's thread limit caps `num_threads(k)`, so only k = 1 or `if` defeats it).
    "pure-79": "e2b9d6485c50322732b833372485f7a69ecc90cbbadae3bac3daa845c2aec521",
    # pure-80 (issue #512 PR-4c): the CUDA C++ producer and reviewer fragments state the launch
    # configuration the host imposes — every kernel launches with `spec2science::launch_block_size`
    # threads per block (the host-rendered header declares it, the host-rendered runner sets it
    # from the harness's `__block_size`), its grid, shared memory and grid-stride loops follow
    # from it, and a literal or device-chosen block size is a G6 finding — because the host now
    # runs the binary once more per block size of `execution.sweep.block_size`. Members moved:
    # `cuda_cpp/generate_generate.txt` §target_lowering_floor, `cuda_cpp/generate_verify.txt`
    # §checklist_g6_floor_scope. Re-pinned in place (unshipped) by round 1: the producer
    # fragment's repair sentence and its plan-override sentence no longer leave the threads per
    # block to the leaf or its plan, and the admitted sizes are named as such. Round 2: both
    # fragments say the `Generate.gate` floor refuses a launching source that never names
    # `spec2science::launch_block_size` and a source that writes it; the inlined
    # `docs/workflow/RUNNER_OUTPUT_CONTRACT.md` lists `parallelism.block_size`. Round 3: the
    # producer's launch paragraph is scoped to component / problem nodes and compares captured
    # state only where the IR's cross-target predicates do.
    "pure-80": "22eaae8f1d9f3fe821ebd80a34b9c66d8feefd6c19f8126d436b7ff590120b53",
    # pure-81 (issue #526 PR-1): the `compile.generate` producer's envelope is `{ir,
    # compile_fail}`. A declaration is an object naming the input at fault (one of the inlined
    # documents, or the published-operations catalog), its section and what is wrong there; a
    # declaration naming no such input is a document violation and comes back as a repair turn,
    # because a section the leaf could not finish writing is not a defect of an input. Member
    # moved: `pure_compile_generate.txt` (output contract). Re-pinned in place (unshipped) by
    # round 1: a `compile_fail` beside a non-null `ir` is refused too, and the template says so;
    # the enumeration says its names follow the order of the inlined documents.
    "pure-81": "a88a0ac34ec5541ddd430d7fb633dd2bc6dceb24aee3bb24f8c543dd9f6c5c1b",
    # pure-82 (issue #526 PR-2): `compile.generate` runs as the IR CORE plus one `verification`
    # part per test the tests document declares, and the host assembles the IR. Members moved:
    # `pure_compile_generate.txt` (the output contract leaves the three per-test lists out of
    # `io_contract`; rule (5) is the diagnostics contract and the instruction to declare every
    # case and state variable the parts read) and the new
    # `pure_compile_generate_verification.txt` (one test's three lists against the inlined
    # core, the old rule (5) obligations, and a `compile_fail` whose inputs exclude the core).
    # Re-pinned in place (unshipped) by round 1: both templates gain a "Repair turns on the
    # whole IR" paragraph saying which findings of a gate on the assembled IR are each turn's,
    # and the part's names the host's locator note. Round 2: the paragraphs name the reviewer
    # and the later phases as sources of whole-IR findings too, and the core's lists a metric.
    "pure-82": "9977b4093fff55fbb7e818acb18cb9aaaabeb0a3ef0d45c3b4708b75315b3be0",
    # pure-83 (issue #526 follow-up): a `verification` part authors a GROUP of consecutive
    # tests, bounded by `_VERIFICATION_PART_BUDGET_BYTES` of their tests.md definitions, and is
    # shown the sections of `phase_01_compile.md` that `_VERIFICATION_PHASE_CONTRACT_HEADINGS`
    # names instead of the whole document — the closing runs measured every part re-sending
    # 65-100k input tokens, and a fresh codex session reused nothing beyond the CLI's own prefix
    # (685 of 697 fresh codex launches that month). Members moved:
    # `pure_compile_generate_verification.txt` (a group of tests, `verification_tests_document`,
    # the excerpt's label) and the two new members naming the selection and the bound.
    # Re-pinned in place (unshipped) by round 1: probe members pin the slicer and the grouping
    # rule on fixed inputs, and the slicer reads 4-backtick and tilde fences. Round 2: the size
    # measure's output is pinned too and the grouping probe gains fixed sizes on which each
    # clause of the rule decides a split (round 1's probe let four rule changes through), and a
    # fence closes only on a bare run indented at most three spaces. Round 3: the excerpt adds
    # the On-failure and Acceptance-of-retry sections, which govern a part's own declaration.
    # The probes add an indented fence with a longer closer, an indented heading, a headings
    # tuple out of document order, and a repeated, indented test-id declaration.
    "pure-83": "6d8dd4fa706b58a04509d4cd0833551e5484a01dc0d5588c113ac895b70ef4b1",
    # pure-84 (issue #532): the verification template says a case input a primary predicate
    # names resolves in every case the predicate is evaluated in (the one case under
    # `case: X`, the named case under `at('<case>')`) — it said "in every target case", and
    # on that reading a codex leaf declared `compile_fail` for a test whose cases declare
    # different profile inputs. Member moved: `pure_compile_generate_verification.txt`.
    # Shipped at origin/main 9c5e5902 (PR #556, issue #534 PR-J4-a, which touched no pure
    # member), and re-keyed here so the revert check still holds it (rule 1-b of
    # `.claude/skills/spec2science-enforcement-change`, the `pure-50@3c117410` precedent).
    "pure-84@9c5e5902": "22008342688579a1a2496bb9d3bc9e2ad3d94fb2145509e20b57431f1e9f2351",
    # pure-84, RE-PINNED IN PLACE (issue #534 PR-J4-b, operator decision: the VALUE is kept, so
    # no derivation key moves): the pure path is deleted, and the tuple becomes the UNION of the
    # pure pin's members that survive and the workshop pin's (`test_workshop_producer`'s
    # `_workshop_digest`, `workshop-1` .. `workshop-9`, kept there as a frozen history literal).
    # Members moved: the ten pure templates out and the eleven workshop templates in;
    # `PURE_SYSTEM_PROMPT` out and both workshop system prompts in; the two tool-surface
    # tables, the cut-read scope paragraph, the schema-repair scope paragraph and the document
    # fence, the verdict-repair slot tables, the codex reading helper and the HTTP file-tool
    # declarations in; the four `compile_verification_*` members
    # out with the part split they pinned (the workshop `compile.generate` leaf is seeded the
    # whole phase contract document, whose text neither pin hashed).
    "pure-84": "5968beec76c7f51167626f671926df56e49c6fddc7af161fa785c5580cab8f91",
    # leaf-85 (the first bump after issue #534 PR-J4-b; the deferred leaf-read text of its
    # PR-J4 plan, TODO.md's two prompt items, and issue #545): every "inlined" document label
    # and clause of the eleven workshop templates and the language fragments now names the
    # SEED file of the work tree; the two Fortran fragments name a dependency call by the
    # local name of a `use …, only: <local> => <dep>__<op>` rename as the gate reads it
    # (PR-J3-a); the three "no second look" sentences and the judge's limit (f) are scoped to
    # the launch turn and to the run's artifacts (issue #510's round-2 residue), and the
    # judge's raw-array sentence states which rank / finiteness checks the `post_execute` gate
    # and the primary-predicate evaluation already make and which arrays nothing checks
    # (issue #545). Members moved: the templates, the fragments, and (through
    # `runner_output_contract_document` and `runner_output_binding_document`) the audience
    # notes of `RUNNER_OUTPUT_CONTRACT.md` and the two `RUNNER_OUTPUT.md` bindings, each now
    # naming the seed file instead of an inlined prompt (the two `CHECKS_ABI.md` audience notes changed too, but the slices this tuple
    # hashes, §1-4 and §5, leave the header note out, so they move no digest).
    "leaf-85": "707b342d0a05166bcf1fd41f667325bb3c8e2436d90b247df3e47f0069e79d4b",
    # leaf-86 (issue #574): `DEPENDENCIES.md` loses the certified refs of each dependency, and its
    # fixed text joins the tuple as `dependency_facts_render`. The first version in no key.
    "leaf-86": "c8fcb173cdb1d18a1d32e9991ad6673de285b747d88aaad8d37280a395fbec6e",
    # leaf-87 (issue #582): the judging half of the checks module is retired.
    "leaf-87": "4343ff9199f3c20535a83b857f5e7a35785862cf1887832bd0205782f5383923",
    # leaf-88 (the issue's PR-3): the runner-output contract and the Validate document say a
    # shape-valid value is zeros of the declared extents, never an empty array.
    "leaf-88": "9f5c0041fe0b3e74229d0c267744fb2c780083440b9e89d79fd6206fa11811b6",
    # leaf-89 (issue #589, PR-1a): the compile templates author `drive`, `initial_state` and
    # `derived`, and the compile producer no longer receives the checks-module contract.
    "leaf-89": "23c0d873b195ef3d0b64fbeb24156a2ebe417e3b104a0c1b5bd0c83240baed2e",
    # leaf-90 (issue #589, PR-2): the runner-output contract gains §6, the case file, and §5 points
    # at it; the harness producer template says a case reads it through the published operations,
    # and the harness verify template's H7b holds it to them.
    "leaf-90": "e0200270a7e2532fc142ea13217ef5a43d64bc2e1ebf95897941e798c1a90843",
    # leaf-91 (issue #589, PR-1b): the host renders the driver and the checks module is deleted.
    # Measured against origin/main a55f7390. Members gone with what they read:
    # `checks_public_names` (`CHECKS_PUBLIC_NAMES`), `checks_contract_abi_sections`
    # (`CHECKS_MODULE_CONTRACT.md`), `checks_abi_binding_sections` (`CHECKS_ABI.md`, the `checks_abi`
    # capability). `checks_contract_gate_guards_section` is `gate_guards_section`, over each
    # language's `GENERATE_RULES.md`. Members moved: the compile, generate and harness producer
    # templates, the generate and harness verify templates, the judge template, the six
    # generate fragments, the runner-output contract (whole and §1+§3) and the severity rubric.
    "leaf-91": "e0a0d4dc0837e80a4bbb4e9f652c930a4983790b47a545ff44a276989ac2f63f",
    # leaf-92 (issue #602): the judge template states the zero-extent row. Moved: that template alone.
    "leaf-92": "1e48fd1c71971b7fd7c7c3b77e2c85a480862cbc07964f92dfcf65987336f371",
    # leaf-93 (issue #610, PR-B1): the compile producer template names `drive.distribute`, which
    # transcribes the tests document's `distribute:` line. Moved: that template alone.
    "leaf-93": "4b6083a6d08bdf8f6e6f9cccff6c961d11ea5995c74fa531f675023a503b5767",
    # leaf-94 (issue #610, PR-B2): the `mpi` producer and reviewer fragments state the
    # distributed driver (what it does, what reaches an operation, what is the kernel's).
    # Moved: those two fragments alone.
    "leaf-94": "653bc46d21c10c79e4a528f578588dbb8f1290265f35a83e71072c7ae9c8ac2a",
    # leaf-95 (issue #619, the rename to Spec2Science): the first line of each of the eight
    # `workshop_*.txt` templates that named the project (the three `*_repair.txt` never did) names "the Spec2Science workflow" (the former name before),
    # and the `cuda_cpp` fragments name the namespace `spec2science::`. Moved: those eight
    # templates and the three `cuda_cpp` fragments. Re-pinned in place once before it shipped
    # (K5 of the same PR): the host-rendered `gate_guards_section` and `dependency_facts_render`
    # name the CUDA C++ namespace the header now declares, `spec2science::`.
    # Re-pinned in place again before it shipped (K6 of the same PR): the runner-output contract links
    # issues at `github.com/seiya/spec2science`. Again in review round 1: two `cuda_cpp` reviewer
    # fragments read "a `spec2science::View`" (the substitution had left "an").
    "leaf-95": "ace7ba72d063b767308ae0fe4223111ab99abdd0efa402555ca16064d9e263bc",
    # leaf-96 (the system tier's Part 1, a `problem` that composes `problem`s): the compile
    # producer template's rule (3) names a `problems:` member as a direct dependency, the compile
    # reviewer template's surface heading names `component` or `problem`, and the
    # `compile.generate` dependency-surface catalog names both kinds and drops the clause that a
    # `problem` node omits `public_api`. New member: `dependency_surface_render` (advisory),
    # which renders that catalog. Re-pinned in place before it shipped (review round 2 of the
    # same PR, cor-L2): the Fortran producer fragment's dependency-USE gate clause names "a
    # `component` or `problem` dependency".
    "leaf-96": "787a2189733beed68bdcd36d9db9c32f8fc71cc3f2e6599add219b19342ee6c7",
    # leaf-97 (issue #632, system tier Part 2 P1): the workshop `run` operation's `case_ids`
    # default is every case that is not a continuation; the generate producer is told a case may
    # start part-way from a committed state in a process of its own; the runner-output contract
    # states the host-owned `restart.step` key and the driver's restart point.
    "leaf-97": "1fe417e1764e33c6aa120ff025d3013c02b6980c8f8ed9844f0dc720519c2221",
    # leaf-98 (issue #632 P3, review round 1): each language's generate producer fragment, rule
    # (4), states the member-`__init` placement gate; the generate verify template's G4 states
    # the private-state rule a composite and its members keep. Re-pinned in place before it
    # shipped (review round 2: the producer template states the private-state rule, G4 exempts
    # storage kept only for reuse, the Fortran fragment's `use` and `!$` clause).
    "leaf-98": "1aaadcc256f0eef57948967780e84af0cb28debe21d6641ba099bfc993fe8de1",
    # leaf-99: the external-library wording of the generate and compile templates and fragments (issue #644 P1).
    "leaf-99": "eeca1f9e837ec78e2adca277bfcf735c99f9b6cdd8818dc5dd078b4cc5845d95",
    # leaf-100 (issue #644 P4a): the harness templates, the judge template and the runner-output
    # contract state the capture interface; the Fortran runner-output binding gains the
    # trailing-blank rule; a new member, `capture_layout_document`, is the output format's
    # capture layout seeded after the contract in the harness trees.
    "leaf-100": "a3ba868a7e70a224f818081f96379b635347c3b6dff190ddd8072158ff1a7924",
    # leaf-101 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "leaf-101": "427472531112e820c4a4b507a573e41f7872ec75fa16f98e37a22866bbc8be37",
    # leaf-102 (issue #644 P4b, the harness side): the capture-group case of the harness suites, the evidence entries and `restart_point.*` on an `infrastructure` IR, the `zero_extent` line, and §1 to §4 and §6 of the controlled spec seeded to the harness producer.
    # leaf-102 re-pinned in place by issue #644 P5a: the slice gains the netcdf output format's
    # records (no target selects it), and no json-target node's bytes move.
    "leaf-102@ed14bd25": "0c82f01b3d93606f93982fa8206ed7b8e64ca397ffed7b53ccf99c4e682cc63d",
    # leaf-102 re-pinned in place by issue #644 P5b: two members of this tuple moved — the `netcdf`
    # `CAPTURE_LAYOUT.md` (the store's refusals stated) and `RUNNER_OUTPUT_CONTRACT.md` §3 (no
    # longer says `capture_open` writes nothing); no node of this host's workspace is certified
    # at this version (66d77304's selection, 2026-11-16).
    # The digest `leaf-102` shipped with at 66d77304:
    "leaf-102@66d77304": "1e1ed2d2a0ba7a8edb9ff0eeb10f20bb3ba40b76289e29de7b9e8fe6721d672c",
    "leaf-102": "d3d04e10aae747c7504be1869be9382a04c71a691495ed941de67e3e1acd54ab",
    # leaf-103 (issue #643 PR-3): `DEPENDENCIES.md` loses the signature-drift WARNING (OR1-89,
    # the canary that compared a dependency IR's signature pin with its certified source).
    "leaf-103": "93a44709f0cda2557be538346c28a2a0363522e137522bb1e9b51db713dcad9e",
    # leaf-104 (issue #643 PR-6): `workshop_compile_generate.txt` stops telling the Compile
    # producer a `source` key on a snapshot-schema variable is refused (U36, PE-207: the refusal
    # went).
    # leaf-104 re-pinned in place by issue #700 PR-1: the whole tuple gains the two lead files a
    # combination target's parallel fragments are composed under
    # (`tools/prompt_templates/parallel_combination/`); no checked-in profile names a combination,
    # so the composed prompt of every existing target is byte-identical.
    # The digest `leaf-104` shipped with at 8d4419a9:
    "leaf-104@8d4419a9": "8b1117cc2cf26eab407115d10fb81b87f9845f41ac4e363343de2bb45e6d1e3f",
    "leaf-104": "dc37a78cc288064b40507f2cbc2a33090d7d06ca8576b40c201d437a0da7147c",
    # leaf-105 (issue #700 PR-2): the `mpi` producer fragment states that each harness operation
    # is called from serial code, outside every threaded region (the harness's `0.6.0` asks the
    # runtime for the level under which only the initializing thread calls it).
    "leaf-105": "0a28922c7a46cfdb51de2d7ff110f803dbb6035801fe72c683e079c1fff1627c",
    # leaf-106 (issue #713 F-1): the `mpi` producer fragment states the halo exchange of rank 1
    # to 3: a rank-3 array with one axis that is not partitioned, at whatever position (as in
    # `(ka, ia, ja)`), is exchanged whole, one call per grid dimension, and a rank-4 array one
    # slice of an unpartitioned axis at a time over it.
    "leaf-106": "a37ea64a4c430163900d558591573c80ebb116773492838b648baf4356c504e6",
    # leaf-107 (issue #716 F-1, decision O7): the `mpi` producer fragment no longer says the
    # static check refuses a `problem` with no halo-exchange call by the harness name.
    "leaf-107": "2ac7c239eb29560035955e0f002380f6a39cb2c08c6f7bdf33dcf9509ecd6fa4",
    # leaf-108 (issue #724 PR-2): `validate.judge` is deleted, and with it its template and the
    # §3 slice of the runner-output contract it was inlined (`runner_output_contract_sections`).
    "leaf-108": "f9cf2aaf770c7dbee0eb65b738a1327a3b05ff33d53a157e3dcd8e92a1a8a0ec",
    # leaf-109 (issue #724 PR-3): the `Generate.generate` producer is seeded `controlled_spec.md`
    # and takes the algorithm from it; the model `Generate.verify` reviewer is spec-relative (no
    # IR seeded; G1 to G7 replaced by the definition of a finding; the language fragments'
    # `checklist_g5`, `checklist_g6_floor_scope` and `dependency_call_consistency` deleted; the
    # parallel marker renamed `review_target_scope`, its fragments state what makes a returned
    # value wrong); the generate rubric rewritten; the `ir_inconsistency` route deleted; both
    # base templates state what the driver hands a call (issue #727).
    "leaf-109": "8bf2d1bdfbf5aa1a60f9cc8220181a676bb4536b3a1c860b8027129af2f29951",
    # leaf-110 (issue #724, after PR-3): the openmp reviewer paragraph names a region pinned to
    # one thread or switched off on the tested cases as a finding again.
    "leaf-110": "4522a5e204bf9a35244b0cd33b1b8d6333ee5ef262d645ad56dae1b01e6a4385",
    # leaf-111 (issue #724, after R-V): that region is one switched off on EVERY tested case, in
    # the openmp reviewer and producer paragraphs; a clause true on one tested case is not it.
    "leaf-111": "5b9690f7af4c9d3df24c8586e93cd4628cd5ea2375ff3d710cac074a423b2eee",
    # leaf-112 (issue #737; issue #756): the IR restates no algorithm — the compile producer
    # writes no `algorithm` section and is seeded no `algorithm` example; `Generate.generate`'s
    # rule 5 and the two language fragments decide a dependency call's sink from the
    # `Controlled Spec`; V9's route admits a `state` binding; the harness leaves read the spec.
    "leaf-112": "b42c52376708ed06d27fa0185096829e081da41947b604048f29a605597303c4",
    # leaf-113 (issue #750 PR-3): the compile phase contract is four files; the producer's
    # template labels the four seeds and names their three new `compile_fail` inputs, the
    # reviewer's labels the two it is seeded (the IR schema and its own part). No rule changes.
    "leaf-113": "962988b4d2e897532f36404c069f2fbd569cd6dd4544c48d11956e79b331a22e",
    # leaf-114 (issue #757): the harness reviewer states what a finding is and what is not one.
    "leaf-114": "ce5950072fad3871b398894a4730a4069210bb8376a9b968a1d77bf722dbd941",
    # leaf-115 (issue #769): static lint left `Generate.gate` — four wrapper operations, no lint
    # rule set seed, producer text states only what a gate still refuses.
    "leaf-115": "668104496bc92fa93a6d578102ea486d3f752bbddd2a0bd3ea580f1dcfdda515",
    # leaf-116 (issue #771): the compile producer is served `run_script` beside `check_ir` and
    # told to write the IR with a generator script; its repair template corrects the script;
    # the HTTP producer row says a file reaches the tree through a host operation too; the
    # template names `check_ir` where "It" now followed the script's sentences.
    "leaf-116": "ad19bb64f6f1ebb84eab6479a89fd5e27a3bf8601502162b865b93db58773950",
    # leaf-117 (issue #778 follow-up): both language fragments' rule (4) state the
    # member-`__init` path rule.
    "leaf-117": "4eb16f53beecc0599983b7a3777abf57690757c4b47b9388f01c3c4e8cc41983",
    # leaf-118 (issue #782): the CUDA C++ gate guards and the producer's fragment rule (1) state the
    # quoted-include rule, the new lexical rules (no `#` line in a raw string, no byte-order mark
    # or NUL, no trigraph),
    # and that the other static gates read the compiler's preprocessed view.
    "leaf-118": "735060eaf215c313a7aa55d210c0cccb948705c00fa28e19241c165004851b59",
    # leaf-119 (issue #788 §1): the bundle producers are served a fifth operation, `self_test`,
    # finish only when the last one returned ok on the tree as they leave it, and may declare
    # development cases in `dev_cases.yaml`; their bundle repair turn says the same.
    "leaf-119": "e861f53111929eef2a1208144b9182d686d325b654d15f707e5aeebd50bc9497",
    # leaf-120 (issue #799): the harness reviewer quotes the IR block a claimed IR omission
    # would sit in, and is told an empty list or mapping is a declared value.
    "leaf-120": "0762aa0d87eafb29163f932e19554bcdf874d394b8d136df2e27535ff47c578c",
    # leaf-121 (issue #799 follow-up): §6 of the runner-output contract separates the host's form of
    # a case file from what `__read_case` refuses (a closed list); the harness reviewer's
    # stated-refusal clause excludes an overflow of an array's extent or element count.
    "leaf-121": "a15358e6732c73202474eaea28a025e5a2fc54dd2141f8664943e23cd0b92b8f",
    # leaf-122 (issue #805): the model reviewer's range exemption covers the integer range of a
    # stated expression, a refusal condition included, where the source computes it as the spec
    # writes it and the spec says nothing of how its overflow is handled.
    # leaf-122 re-pinned in place by issue #816: the HTTP providers' tool-surface rows and file-tool
    # declarations left with them. No text a claude or codex leaf reads changed, so neither this
    # version nor a reader one moves (the same holds for the reader pins below). The digest it
    # shipped with at 61b1391c:
    "leaf-122@61b1391c": "066cfabae616c97b70f89e9ecbb0993139404fafd4f5face045e033b25ec0116",
    "leaf-122": "29644f14dd5dbbc5a9bf19d13ae77472e9cacfed5ff7b3bf3d9258779add4a67",
    # leaf-123 (issue #816, W-1): `test_contract.generate` authors the contract sections alone and
    # has a shell in place of `run_script`; both its leaves are seeded `interface.yaml` and told
    # of derived tests.
    "leaf-123": "34fe8235fb7b19dbd6daecbf97bab3328a2520b5e910a5959dc5f9a7c3c3d5b6",
    # leaf-124 (issue #816, W-2a): the reviewer's substep and its document are named by their new
    # names (`source_review.verify`, `phase_02_source_review.md`), and the diagnostician's phase order names `source_review`.
    "leaf-124": "2f8de87e173463064691202bb75b46d334fb0ef49a7dee80041e2242f1af0003",
    # leaf-125 (issue #816, W-2b): the runner-output contract names the `--cases` path by what it
    # is, a path whose directory holds the case files.
    "leaf-125": "2e0d6c9fbf7af8ad56c1d72ab487b10789735ac5c30ba95d02a6ad40747bc38a",
    # leaf-126 (issue #816, W-2c): the default-shape generator is blind to the test contract —
    # seeded `interface.yaml`, a shell, three operations and `deps/`, no exemplar, no self-test,
    # and a repair turn of its own shape. Re-pinned in place during the review loop (not
    # shipped): the producer is told that `compile` links nothing, so an unresolved reference
    # fails the host's build, and to link a program of its own to find one (round 1, R1-3);
    # each language's `deps/` fragment points at the control file the host built `deps/` with
    # and gives no command of its own, and the producer whose sandbox cannot run the target's
    # binaries is asked to build and link alone (round 2, Cluster 2); the Fortran rule (1) says a
    # name left private fails the host's build, not the gate, which stages no consumer, and the
    # producer that may not run its tests finishes when they build and link (round 4).
    "leaf-126": "301cd91bc1bd08a1e8e1bd4c590b8f9552f6f1caa9b5e271e50cca7686b640f7",
    # leaf-127 (issue #816, private-suite vocabulary): the test-contract producer uses every name
    # the tests document gives (a case input's path, a state variable, a `derived` value, a grid
    # coordinate) as it spells and places it, as it already did the `distribute:` line's paths.
    "leaf-127": "93755f2ebf8529ddd07fc5ecce20b14b4a36a03f69d3cb6dc6ab69686cab0658",
    # leaf-128 (issue #816, W-3): the default source reviewer may give a finding a contract-form
    # test (`tested_findings`), reads the contract and the schema's case-and-test part, and is
    # turned back over a refused test; the source-blind test reviewer (`source_review.confirm`)
    # and its template are new.
    "leaf-128": "213078214bd6dfbb7ad7efd7b4b7854b6f1ff7ebfa66019562a86877c44bde09",
    # leaf-129 (issue #816, W-4b): the default generator's repair over the tests its source
    # failed may dispute a test (`workshop_bundle_repair_failed_test.txt`, `dispute.yaml`), and
    # the source-blind dispute decider (`test_contract.dispute`) and its template are new.
    "leaf-129": "66d40e49b667c1978c0115242d05ac885548d42d89633b18d209ad1d7cb4740b",
    # leaf-130 (issue #816, W-5a): a new base carries a source review's tests forward. The test
    # contract's producer and reviewer are told `carried_tests.yaml` when it is in their tree;
    # the producer answers each in `carried.yaml` (rule (11)), and the reviewer judges the
    # answer (V10).
    "leaf-130": "99cbca157ad9d7e85b163d73075658a02d13af0844c71d6cf5ff9c22a2f9ced8",
    # leaf-131 (issue #816, W-5a round 2): a carried item is one finding, under its `carry_id`,
    # and the producer's `carried.yaml` is keyed by it. Re-pinned in place in later rounds of
    # W-5a, before any merge: a retired test leaves the IR, whose `origin: review` tests are
    # exactly the kept ones; a correction takes precedence over its finding (producer and
    # reviewer); the dispute decider may be shown a list of findings; a kept test takes the
    # clause of a finding it covers; the carried tests have no `compile_fail` input name.
    "leaf-131": "1ca36bb3d361f5453ead0ff077434502ad2936d5c32a5dab8f047b15e223b228",
    # leaf-132 (issue #816, stage D-2): the default-shape generator and the model source reviewer
    # are seeded `profile_spec.yaml`, the controlled spec of each profile the node adopts.
    # leaf-132 re-pinned in place (stage D-2 round 1; the version has not left the
    # issue-816/workflow branch): the test reviewer and the dispute decider are seeded
    # `profile_spec.yaml` too, and their templates name the adopted profiles beside the
    # Controlled Spec as the reference. The digest at 70ae70ca:
    "leaf-132@70ae70ca": "36edd94b5af7946ae1dd476850ee90c18394de6f1fb49f13c7f46cd5fa19bebb",
    # leaf-132 re-pinned in place again (stage D-2 round 2, P-4): the source reviewer's output
    # contract and review scope, the generator's dispute turn, the dispute decider's task, and
    # the carried-test retirement of the test author and the test reviewer name the adopted
    # profiles beside the Controlled Spec, as round 1 made them their reference. The digest at
    # 9856f7af:
    "leaf-132@9856f7af": "c85fc60d8aae79e47ea3e526a2a3826b13bce2a3655b425ff42190cf6f48ba7c",
    "leaf-132": "6071473f9ddd1182356a62560e2ceb190d11b6d6d4361b7ca8d4c5a72f5d4a4d",
    # leaf-133 (issue #816, stage D): the closed list of a guard's degenerate values, the test
    # reviewer's input-side findings, the source reviewer's contract summary.
    "leaf-133": "2a44ab161a3f1594ba216a1c4576379d114aea774e1b3d5e87e1b818cbaf9fb9",
    # leaf-134 (issue #816, stage D): a guard is a condition with a stated refusal; a codex
    # reader reads several files per command at the raised budget.
    "leaf-134": "1c6b33bfe905a4874622c5ee41c6d271013d7cd1b96c8b8f330b1ca4c55b2d66",
    # leaf-135 (issue #816): the default-shape generator's `interface.yaml` is called the
    # interface, not the IR.
    "leaf-135": "47471acacb5a465f02d0959abb721adbfae53647da5404e2a043f5ce41f311a6",
    # leaf-136 (issue #816): the source-blind test reviewer refuses a test whose case has more
    # than 1 GB of arrays.
    "leaf-136": "eb3f73ff67a29bde823397c0ac7c13845c6c907d2a1bdbf918d935bfaf96b75f",
    # leaf-137 (issue #816): the model source reviewer's range exemption covers another order of a
    # stated expression and an index the source itself forms; its repair turn over a refused test
    # names the test reviewer's fifth condition.
    "leaf-137@aa67e12a": "a617628594c54b383805f69761a80991d33ecb498e41fcadc54c48fde5094e21",
    # leaf-137 re-pinned in place: the tuple gained `wrapper_tool_definitions`, the tools the
    # wrapper's `tools/list` answers each kind of producing lineage. Their text did not
    # change, so a leaf reads what it read at aa67e12a and the version stamped on a record still
    # names it; the digest above is the one before the member joined.
    "leaf-137@d9317457": "2272d7cca7dea0b5cc783417f0f922371f1dc0344d432e1503d4aaaf90c52492",
    # leaf-137 re-pinned in place again (issue #865 Part 4): the two source reviewers judge a
    # repair by the notice the host seeds beside it (`REPAIR_NOTICE.md`). A review with no
    # notice — every one recorded before it — reads as before, and a review with one has the
    # notice's digest in its key (`repair_notice`), so no key moves. The digest above is the
    # one before, last live at d9317457.
    "leaf-137": "92ef35a6ba75224f07f52a7503d7de1a02b0affa38492033e5273d2de3c23811",
    # leaf-138 (issue #926): the default-shape generator's template names the lowering
    # specification it is seeded when a person wrote one, and the CUDA C++ generator's fragment
    # drops its sentence on the optimization flow. Moved: those two.
    "leaf-138": "3a99e331d84cfcfa13acec45c0937454efb9c1b218d46277b2d0cf105d5ca0ec",
    # leaf-139: rule (5) of the default-shape generator's template states the call the gate
    # requires, one per dependency. Moved: that template.
    "leaf-139": "d30225948cdb1d04f00130a9b3a54810c12dcf3713a0a047b1195a18e0c402c8",
}

# sha256 of each phase's reader subset (`_reader_tuples`), by reader contract version; the same
# rules as `PINNED` hold. A bump re-derives that phase of every node, so what moves here is what
# "valid" means for that phase.
PINNED_READER: dict[str, str] = {
    "compile-verify-1": "584d9da4ce298797da0bdc8923b042b9cc0a17e22bbd9a5d4bfe510b39e1b4f1",
    "compile-verify-2": "fc767692fbcd05d9c620296e60405834ffdbb96ccc3c5fbe303e78d2d4e3850b",
    # compile-verify-3 (issue #589, PR-1a): V3 (iv) judges each `initial_state` / `derived`
    # entry and the history stride against tests.md.
    "compile-verify-3": "a17e90f9f3a50e55da26f365e3a6d59d33dd928b9d1fc13aca8d7903159c80e3",
    # compile-verify-4 (issue #619): the reviewer template names the Spec2Science workflow.
    "compile-verify-4": "dae8e1d336a363d721549da1489b647ae03f08d78d61667e4cdc35b9757b0364",
    # compile-verify-5 (the system tier's Part 1): the reviewer template's surface heading names
    # the dependencies a node calls, `component` or `problem`. Moved: that template alone.
    "compile-verify-5": "2654c5b6a2cc5023c2bc42d4ac7d2e6322628d9ce3340b0b78e29d313f732d89",
    # compile-verify-6: compile.verify is told the dependency surface's `libraries` list (issue #644 P1).
    "compile-verify-6": "c00dc2185d9f3563fe7759b740fd972c1487c3b15744c2a3b8833d444ccc75b6",
    # compile-verify-7 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "compile-verify-7": "347b7ce0c2980232253b29eea414f39820d28c6c0da203b28b82c30e607c3307",
    # compile-verify-8 (issue #737): the two `algorithm` example seeds out of the reviewer's
    # tree, "Four" -> "Three" items without a deterministic backstop.
    "compile-verify-8": "f694a896432b4060b0d70b49ebb3fd86e9a3e98cade0b5a64141fdf62d0b4bf0",
    # compile-verify-9 (issue #750 PR-3): `workshop_compile_verify.txt` points at the two parts of
    # the split phase contract the reviewer is seeded, `phase_01_compile_verify.md` and
    # `phase_01_compile_ir_schema.md`, and says the gates' checks are in a part it is not seeded.
    "compile-verify-9@61b1391c": "821d47d73a75adb229ac867418ca7f320ea521b74dac709fd3a4c4805292c9f5",
    "compile-verify-9": "273d0da0321325cd71e058ccaefd1776287dcb87184097f0a362e498a862ff41",
    # compile-verify-10 (issue #816, W-1): the interface sections are the host's, and a derived
    # test is under review.
    # compile-verify-10 re-pinned in place by issue #816 (W-5a), not bumped (the plan's decision,
    # issue #816 c-7693696969): the reviewer's template and part gain V10 and two seeds, which
    # apply only to a base that carries a source review's tests forward. No certified contract has
    # such a seed, so what `valid` means for every contract certified before this change does not
    # move, and a bump would re-derive every node's test contract for nothing (later rounds of
    # W-5a: one carried item per finding, under its `carry_id`; the IR holds no other review
    # test; a correction takes precedence over its finding). The digest at a5a3ac8d:
    "compile-verify-10@a5a3ac8d": "7abc229299d52ee4898b261fd65879e7ed78c7c38220607a80ba137b49fd9d49",
    # compile-verify-10 re-pinned in place by issue #816 stage D-2 round 2 (P-4; the version has
    # not left the issue-816/workflow branch): a retirement is judged against the adopted
    # profiles too, beside the controlled spec and the tests document. The digest at 9856f7af:
    "compile-verify-10@9856f7af": "68a546cda840199b4c50f66023f1bdd26d376c518e7faf14ec6cc42c90da1f88",
    "compile-verify-10": "9a9f2cd6629bed59d89a4c4517822b3b9879619d372c8e94bc8fc807b1222383",
    # compile-verify-11 (issue #816, stage D): a degenerate value outside the closed list is no
    # finding; an input-side finding does not end the review of the documents.
    "compile-verify-11": "42ac1813e82a32f43c24d5088252ab590e80458a29d87cc611c19a4bee5036ac",
    # compile-verify-12 (issue #816, stage D): a requirement with no stated refusal is no guard.
    # Named test-contract-verify-12 since issue #816 (no text moved, never shipped).
    "test-contract-verify-12": "3f69c59b5a8978ed572714d64d6b0b756c67f39469eed949542f82f052733fad",
    "generate-verify-1": "48190ff8b540fcc765fad7447a4f546ac653261910c151a0380e2c1740a83280",
    "generate-verify-2": "ac0a5c8a0e62b17c393ccd5ee5021610943de917ea60d1499ecd940f10a9ef8f",
    "generate-verify-3": "7ae4f9a1a905697bab1a7f24b4537f1b7327efb5f5277beef721965c35dfba19",
    # generate-verify-4 (issue #589, PR-2): the seeded runner-output contract gains §6, the case file
    # and what its reading operations refuse; H7b holds a case to them.
    "generate-verify-4": "76058855cc0ac2fcfc8e391152a1e260b29da15c84f7248a783089b8a814b537",
    # generate-verify-5 (issue #589, PR-1b): a reviewer reads a model and a rendered driver, with no
    # checks module. Gone: `checks_contract_abi_sections`, `checks_abi_binding_sections`,
    # `checks_public_names`. Moved: both verify templates, the three verify fragments, the severity
    # rubric and the runner-output contract. The gate guards are a producer's, and no reader is
    # seeded them. compile-verify-3 stands: its reader digest did not move on this PR.
    "generate-verify-5": "4b1510fa3754ac74f5fca40a90a400b0495c2244921cae1df49da3883bb2a68a",
    # generate-verify-6 (issue #610, PR-B2): the `mpi` reviewer fragment judges a kernel under the
    # distributed driver. Moved: that fragment alone.
    "generate-verify-6": "2f77c144dbf55ae8796b5a610e21a1429f0403ae16a7d4897db13e48c79a12c6",
    # generate-verify-7 (issue #619): both verify templates name the Spec2Science workflow, and
    # the two `cuda_cpp` reviewer fragments name the namespace `spec2science::`. Re-pinned in place
    # once before it shipped (K5): `dependency_facts_render` names `spec2science::`.
    # Re-pinned in place again (K6): the runner-output contract's issue links. Again in review
    # round 1: the article before `spec2science::View` in the two `cuda_cpp` reviewer fragments.
    "generate-verify-7": "180b0bf2f57d54f8d54466db66a9cb0b0a6ea949a675e8c5c4af126668efc481",
    # generate-verify-8 (issue #632): the runner-output contract the reviewer is seeded states the
    # `restart.step` key and the driver's restart point.
    "generate-verify-8": "f1b3bde0abd70cba406b0664a55d15f1febd8a7144ef9b7b20a96a99a6e7d9f4",
    # generate-verify-9 (issue #632 P3): G4 of the verify template fails a model whose state
    # outside the schema depends on an earlier call, an earlier case, or step 0. Re-pinned in place
    # before it shipped (review round 2: storage kept only for reuse is not such state).
    "generate-verify-9": "46680740182d49d32081253a0516da8d488f8d885199a86255c0600e68986e61",
    # generate-verify-10: the external-library wording of the verify templates and the `## External libraries` block (issue #644 P1).
    "generate-verify-10": "a9ee0f99c193bab76be0e414d3650692bca96c054297bd23e7f668148f992f24",
    "validate-judge-1": "c7b6763cfe867af4459f55a00daeefd55c94bca24cfab63f0b060f6627fa0817",
    "validate-judge-2": "425bf0c573d74cd9a32f1812789c9a77aacb3e2f7d11c9a08a22b461b59cf886",
    "validate-judge-3": "de6921595156313f0f5f71153de79a8b6a13fcc323fa0f2cecdc4a88d6936d3e",
    # validate-judge-4 (issue #589, PR-1b): the judge template and §1+§3 of the runner-output
    # contract follow the driver; `checks_public_names` is gone with the module.
    "validate-judge-4": "67e52883deef5f306c1128e6f9276171f8c11b6599bfee39b99a5ce1cef1cf63",
    # validate-judge-5 (issue #602): the rank rule and the gate sentence state the zero-extent row.
    "validate-judge-5": "809aa51ea05643a0525adbc1cedf9f3f60cd04dd63126dbae1cfe7a22397ade6",
    # validate-judge-6 (issue #619): the judge template names the Spec2Science workflow.
    # Re-pinned in place once before it shipped (K5): `dependency_facts_render` names
    # `spec2science::`.
    # Re-pinned in place again (K6): the issue links in §1+§3 of the runner-output contract.
    "validate-judge-6": "7dc2fe5e397f6cd92b88f6e4a70b27f51ffa8a921775f301c9bc3ed656b9ffc0",
    # validate-judge-7 (issue #632): §1+§3 of the runner-output contract state the steps a
    # process ran and the driver's restart point.
    "validate-judge-7": "d15e1b969fb6b3ddbf5062fc9938ac6ab95907b12b58a736090eb59334cf4c7b",
    # validate-judge-8: the judge reads the `## External libraries` block of DEPENDENCIES.md (issue #644 P1).
    "validate-judge-8": "bda4693f18f623c24da88bf8a8b2101c0cfe50524cfc1713b9ef909732c059c3",
    # generate-verify-11 (issue #644 P4a): the runner-output contract's capture section, the
    # harness reviewer's rules, the Fortran binding and the new `capture_layout_document` member.
    "generate-verify-11": "6ac8c9e4c2e6f360541b8d9e6ac3218807da61c1ef55aec7dcab25546564f279",
    # generate-verify-12 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "generate-verify-12": "2e1252450f3d491db31cd552e3c46b7ecfbd4346234b5fb96dd4b317c8ff6e23",
    # generate-verify-13 (issue #644 P4b, the harness side): the capture-group case of the harness suites, the evidence entries and `restart_point.*` on an `infrastructure` IR, the `zero_extent` line, and §1 to §4 and §6 of the controlled spec seeded to the harness producer.
    # generate-verify-13 re-pinned in place by issue #644 P5a: the slice gains the netcdf output format's
    # records (no target selects it), and no json-target node's bytes move.
    "generate-verify-13@ed14bd25": "f9b04309fb8caabf2961d946a9ed4525ee9a983563212ca6d42ccaf2a1f3c1f6",
    # generate-verify-13 re-pinned in place by issue #644 P5b: two members of this tuple moved — the `netcdf`
    # `CAPTURE_LAYOUT.md` (the store's refusals stated) and `RUNNER_OUTPUT_CONTRACT.md` §3 (no
    # longer says `capture_open` writes nothing); no node of this host's workspace is certified
    # at this version (66d77304's selection, 2026-11-16).
    # The digest `generate-verify-13` shipped with at 66d77304:
    "generate-verify-13@66d77304": "41866eabfa416adfeb181089a9ae30aee87d7f24a1fe2d33c8cc2310a377a7b1",
    # generate-verify-13 re-pinned in place by issue #643 PR-3 (operator decision 2026-11-18), behaviour-
    # preserving: the dependency-facts render loses the signature-drift WARNING (OR1-89). The
    # canary never fired in 1027 recorded orchestrations (`docs/design/check_inventory_643/
    # verify/ver_f2.md`, OR1-89), so no judgment certified at this version read the removed text.
    # The digest `generate-verify-13` shipped with at 03643f31:
    "generate-verify-13@03643f31": "b89bd69867dee9b1eb9226940bda45544ecfda28af7b8344273b8484809fbbd7",
    # generate-verify-13 re-pinned in place by issue #700 PR-1 (operator decision O13,
    # 2026-11-20): the reviewer's lead file for a combination target joins the Generate reader's
    # fragments; no checked-in profile names a combination, so the composed reviewer prompt of
    # every target that holds a certified Generate is byte-identical.
    # The digest `generate-verify-13` shipped with at 8d4419a9:
    "generate-verify-13@8d4419a9": "642a136dcaba042b1dfae6b2e526759861f878a18d95afab9b8ca9397240ae1d",
    "generate-verify-13": "486d45c3e79ad4c34cf00f59d8f607b1361379bffabf792abbe868800e482800",
    # generate-verify-14 (issue #716 F-1, decision O7): the `mpi` reviewer fragment no longer
    # lists a `problem` with no halo-exchange call among what the static check settled.
    "generate-verify-14": "daedb8e713458b558a194aa4a458d6838a96c8df817da1f066276da153f1d294",
    # generate-verify-15 (issue #724 PR-3, decisions O3 and O16): the model reviewer judges the
    # source against `controlled_spec.md` and `tests.md`, not the IR; its checklist, its parallel
    # fragments (`review_target_scope`) and the generate rubric are rewritten.
    "generate-verify-15": "4754824298000c0e21543ebb62e30e1816cfe36c25c1b5a4c7cdd549d10bfa55",
    # generate-verify-16 (issue #724, after PR-3): the same openmp sentence, which PR-3 had
    # dropped (it disclosed the omission on PR #733).
    "generate-verify-16": "b26d7f82a80e14f19128e9e82664d05c95064b8f355e01fd5d17ce1a13ce5335",
    # generate-verify-17 (issue #724, after R-V): the openmp sentence names a region switched off on
    # EVERY tested case; R-V saw the 16 text reject a correct source whose `if` clause was true on
    # the large grids.
    "generate-verify-17": "aaa2b462d8285c93c073c235677d1476cc83622dcec05eb4b560c8d8613dac80",
    # generate-verify-18 (issue #756; #750 O4 (a)): the harness reviewer judges code against
    # the spec — H2's route, H4 spec reflection, H4b output consistency; H9 deleted.
    # generate-verify-18 split by issue #750 PR-5 (O20) into one reader per reviewer shape, at
    # the same version so that no derivation key moved; no text a reviewer reads changed. The
    # digest it shipped with at 5ea8e52a, over the union of both reviewers' members, kept for the
    # uniqueness check:
    "generate-verify-18@5ea8e52a": "f6ad3bf2d0e5dc538c538469032d813cc8c4878fd624eea484fedac93b9b7c00",
    # the default reviewer's members (`component`, `problem`), and the harness reviewer's
    # (`infrastructure`), whose keys carry the `harness:` prefix (`_pin_key`):
    # generate-verify-18 re-pinned in place by issue #769 under the operator decision OQ-4 (a)
    # (c-7431171413): the reviewer is told the gate unions the syntax /
    # static checkers (lint left it); on `cuda_cpp` the classes it must not re-check name what the
    # static check refuses instead of the warnings lint held (OQ-5 (a)), and on Fortran the
    # instruction that follows is unchanged. The digest it shipped with at 13af67c8:
    "generate-verify-18@13af67c8": "9eb4e1caf0c905b43968b57b186fbf1c654014e9ff10a241c4b63361905cdb42",
    # generate-verify-18 re-pinned in place again by issue #805 under the operator decision D2
    # (c-7569168512): the model reviewer's range exemption covers the integer range of a stated
    # expression, a refusal condition included, where the source computes it as the spec writes it
    # and the spec says nothing of how its overflow is handled. It only removes findings, so no
    # key moves. The
    # digest it shipped with, last live at 1eb9a1c3:
    "generate-verify-18@1eb9a1c3": "e7e33401d5102ee1235a24014cd785bfb19a130aec1d4f69c4bbc1baf687a665",
    "generate-verify-18@61b1391c": "d48796cf460b39db79336b66f6efa7e171b17f3501691f73383ba456b8d71cf3",
    # generate-verify-18 re-pinned in place by issue #816 (W-2a): the reviewer's substep and its
    # document are
    # named by their new names (`source_review.verify`, `phase_02_source_review.md`); what it is told
    # to do is the same.
    # The digest at 6518d36b:
    "generate-verify-18@6518d36b": "c480f332db4398542257525e2fe707a84408a93e64be82d946c7321c5551f238",
    "generate-verify-18": "8800549feb402746d1eab834aad65e9db1199f2e16ae19dbeadca0372f29f0ac",
    # generate-verify-19 (issue #816, W-3): the default source reviewer's findings name four
    # fields and may carry a contract-form test; it reads `spec.ir.yaml` and the IR schema's
    # case-and-test part; its turn over a refused test (`proposal_repair`).
    # generate-verify-19 re-pinned in place by issue #816 stage D-2: the reviewer is seeded
    # `profile_spec.yaml`, each adopted profile's controlled spec, part of the reference it
    # judges against. A node that adopts none is seeded a sentence saying so, and the key of a
    # node that adopts one moves by its `profiles` member; the version has not left the
    # issue-816/workflow branch. The digest at 67808af2:
    "generate-verify-19@67808af2": "a11738cab19b1c080626a9562c0d39b7ba99eaea37c6662ee9355632c9c8daa5",
    # generate-verify-19 re-pinned in place again (stage D-2 round 2, P-4): a finding's `clause`
    # may cite an adopted profile, and the review scope names the profiles as reference; the
    # phase contract's definition of a finding says so too. The digest at 9856f7af:
    "generate-verify-19@9856f7af": "361d7976ed1b3cb872e29da52dc3bdb00c1b8827333e79901585ede163f95363",
    "generate-verify-19": "d920e99f430bd5de625201704380e8568cc587f1f1f78dee6525376c4ae028dc",
    # generate-verify-20 (issue #816, stage D): the reviewer is seeded a summary of the contract.
    # generate-verify-20 re-pinned in place (issue #816, stage D): the codex reader row and the
    # reading helper page several files per command; what the reviewer judges is the same. The
    # digest at 85d5af59:
    "generate-verify-20@85d5af59": "1afa8a95f2b75a80a0ccaf9786dccf5f5b26f4caa29d18c07d4a36bd4d9e1648",
    # Named source-review-20 since issue #816 (no text moved, never shipped).
    # source-review-20 re-pinned in place (issue #816, leaf-137): the range exemption covers
    # another order of a stated expression, where the intermediate result comes from a real argument
    # outside 1e-100..1e100, and an index the source itself forms from an integer argument above
    # 1e9. That only removes findings; the repair turn over a refused test also names the test
    # reviewer's fifth condition, which changes nothing the reviewer judges. No key moves. The digest it shipped with, last live at 192be848:
    "source-review-20@192be848": "7cbffdfba3b6ce0da1ee8ab703281ab5b3f360b46451b767b9de784f2eacbaf4",
    "source-review-20@d9317457": "bb65f6810742f40ea9ca5a23b7a15a7ea533499947224d9374e8c6adf48e5a2d",
    # source-review-20 re-pinned in place again (issue #865 Part 4, with leaf-137): the repair
    # paragraph, read only where the tree holds `REPAIR_NOTICE.md`, which the review's key binds
    # (`repair_notice`). The digest above is the one before, last live at d9317457.
    "source-review-20": "c7063e7f4e32892171af862d5f079054f22f35c3527dfd365ab0ea0a284339a2",
    "harness:generate-verify-18": "a58c2255f1339522a7d9c9cdd63a3607aa577d65abb562c52fbb2c87acde86f6",
    # generate-verify-harness-19 (issue #757): the harness reviewer's definition of a finding,
    # bounded where the producer's rule (12) tells it to add nothing.
    # harness:generate-verify-harness-19 re-pinned in place by issue #769: the reviewer is told
    # the gate unions the syntax / static checkers (lint left it; OQ-4 (a), c-7431171413), and
    # the classes it must not re-check become a language marker. Fortran renders the old words
    # byte for byte; on `cuda_cpp` "unused arguments, or output-argument dataflow" (held only by
    # the deleted lint, the second by no gate) becomes what its static check refuses — an
    # instruction change approved for an in-place re-pin by the operator in issue #769's review
    # round 2 (no `cuda_cpp` harness certified in the sample). The digest it shipped with at
    # 13af67c8:
    "harness:generate-verify-harness-19@13af67c8": "e32da5bbd296dc34b363f5a8405867a0942142ff0532dc2a42a937f9498ff091",
    "harness:generate-verify-harness-19": "16d3464eb863eb6331a41b62aa570a0ca5490342c3584a12b9f0cb19d8f0c61c",
    # generate-verify-harness-20 (issue #799): an input-side finding that the IR lacks an entry
    # quotes the IR block it would sit in; an empty list or mapping is a declared value.
    "harness:generate-verify-harness-20": "f6931b2c9e35a5a4f40539a6c3cc5efdb15ec9518ee3a51ce83365a793087cbe",
    # generate-verify-harness-21 (issue #799 follow-up): §6's case-file grammar admits JSON
    # whitespace wherever JSON does, in any key order, refuses no byte of a key
    # but `\`, and says exactly when `__read_case` refuses; an overflow of an array's extent or
    # element count is no stated-refusal finding.
    "harness:generate-verify-harness-21@61b1391c": "8caed7104022cdd9e0a2273cdcfdf0abc573ccc61570f8f12347afe6b6208763",
    "harness:generate-verify-harness-21": "1de16de0d8f53f7976faa7092b1781b436f00f12189e9314cfaeb8bc5091c513",
    # generate-verify-harness-22 (issue #816, W-1): a phase's name in the runner-output contract.
    # harness:generate-verify-harness-22 re-pinned in place by issue #816 (W-2a): the reviewer's
    # substep and its document are
    # named by their new names (`source_review.verify`, `phase_02_source_review.md`); what it is told
    # to do is the same.
    # The digest at 6518d36b:
    "harness:generate-verify-harness-22@6518d36b": "519b508ef08d8d946d8964ef519e77a3f1ae22ef5f676c7af24acb8e8340bb4d",
    # ... and by issue #816 (W-2b): the same contract names the `--cases` path by what it is. The
    # reader the reviewer judges behaves the same. The digest at f7576d7b:
    "harness:generate-verify-harness-22@f7576d7b": "be97ca00b219cf22f0e3e82aa4af49f94cbdd2a274fc1239f4e3974ddf00bb09",
    # ... and by issue #816 (stage D), with generate-verify-20. The digest at 85d5af59:
    "harness:generate-verify-harness-22@85d5af59": "3b641df4827de64f9127d597d4166301f4e582460ba1341c97b39c9e0737f7a0",
    # Named source-review-harness-22 since issue #816 (no text moved, never shipped).
    "harness:source-review-harness-22@d9317457": "d2b76551cf2ca7584f4a33152aeaf817275641811542e4258c670437aa09edde",
    # ... and re-pinned in place by issue #865 Part 4, with source-review-20: the repair
    # paragraph. The digest above is the one before, last live at d9317457.
    "harness:source-review-harness-22": "251da1493ac0bcca1a3400754248a56217b1446be1a2e63c5d0bf8417aa76dbe",
    # validate-judge-9 (issue #644 P4a): the runner-output contract's §3 slice (the capture
    # groups and operations) and the judge template's wording of a case's series.
    "validate-judge-9": "8cd65f44cb987a2c1501c14c94ca4606941c1f6df245f2ccd0fffb4512808517",
    # validate-judge-10 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "validate-judge-10": "41f5396a6940c16dd8f8c21bd205f3878460db126cc0296149e86473b95e2996",
    # validate-judge-11 (issue #644 P4b, the harness side): the capture-group case of the harness suites, the evidence entries and `restart_point.*` on an `infrastructure` IR, the `zero_extent` line, and §1 to §4 and §6 of the controlled spec seeded to the harness producer.
    # validate-judge-11 re-pinned in place by issue #644 P5b: `RUNNER_OUTPUT_CONTRACT.md` §3, a member of this
    # tuple, no longer says `capture_open` writes nothing; no node of this host's workspace is
    # certified at this version (66d77304's selection, 2026-11-16).
    # The digest `validate-judge-11` shipped with at 66d77304:
    "validate-judge-11@66d77304": "1c26307a9240b000ec273f875c2c10c7579bbc3df6c3c55d28fa418b54025f7a",
    # validate-judge-11 re-pinned in place by issue #643 PR-3 (operator decision 2026-11-18), behaviour-
    # preserving: the dependency-facts render loses the signature-drift WARNING (OR1-89). The
    # canary never fired in 1027 recorded orchestrations (`docs/design/check_inventory_643/
    # verify/ver_f2.md`, OR1-89), so no judgment certified at this version read the removed text.
    # The digest `validate-judge-11` shipped with at 03643f31:
    "validate-judge-11@03643f31": "d18893adaec0cf760b8207e71364d79a5b372afd1c5fcd88bec9af601f475ee1",
    "validate-judge-11": "d7f7da4b9db26a1d4c8982769f04fe14e6dcd758079e8a630d09e188278b0ee3",
    # The `validate-judge-*` entries are history since issue #724 PR-2 deleted `validate.judge`
    # and its constant: no reader set names them, and they stay for the uniqueness check.
}
_READER_CONSTANTS = {"test_contract": "TEST_CONTRACT_VERIFY_CONTRACT_VERSION",
                     "source_review": "SOURCE_REVIEW_CONTRACT_VERSION",
                     "source_review.harness": "SOURCE_REVIEW_HARNESS_CONTRACT_VERSION"}


def _pin_key(reader: str, version: str) -> str:
    """`reader`'s `version` as a `PINNED_READER` key: the harness reviewer's constant started at
    the default one's value (issue #750 O20), so its entries carry a `harness:` prefix."""
    return f"harness:{version}" if reader == "source_review.harness" else version


def _contract_tuple(tpl_dir: Path | None = None) -> dict[str, object]:
    tpl_dir = tpl_dir or Path(ort.__file__).resolve().parent / "prompt_templates"
    return {
        "templates": {
            name: (tpl_dir / name).read_text(encoding="utf-8") for name in _TEMPLATE_FILES
        },
        # The language fragment files the neutral templates are composed with (issue #289, R4-b
        # PR-2): the text that replaces a template's `{{language:<name>}}` marker is template
        # bytes a leaf reads, moved, so it is pinned exactly as the template files are. Every
        # file under the directory, keyed by its path below it, so a new language's fragments
        # join the pin by existing (the `project_pure_prompt_gate_drift_guard_gap` class issue
        # #289's R4-b plan closed,
        # https://github.com/seiya/spec2science/issues/289#issuecomment-5824025920).
        # The lead a combination's members' parallel fragments are composed under (issue #700)
        # joins by the same rule, keyed by its path below the template directory: it is neutral
        # text outside `backends/`, and its file names attribute it to a reader as a member's do.
        "language_fragments": {
            **{str(path.relative_to(tpl_dir / "backends")): path.read_text(encoding="utf-8")
               for path in sorted((tpl_dir / "backends").rglob("*.txt"))},
            **{str(path.relative_to(tpl_dir)): path.read_text(encoding="utf-8")
               for path in sorted((tpl_dir / "parallel_combination").glob("*.txt"))},
        },
        # The two system prompts a workshop leaf runs under (`--system-prompt` on claude),
        # by kind.
        "system_prompts": {"producing": leaf_contract.WORKSHOP_SYSTEM_PROMPT,
                           "producing_shell": leaf_contract.WORKSHOP_SHELL_SYSTEM_PROMPT,
                           "reading": leaf_contract.WORKSHOP_READER_SYSTEM_PROMPT},
        # The `<tool_surface>` rows, per provider and kind: the one sentence of a launch prompt
        # that differs by transport.
        "tool_surface_text": {"producing": leaf_contract.WORKSHOP_TOOL_SURFACE_TEXT,
                              "producing_shell":
                                  leaf_contract.WORKSHOP_SHELL_TOOL_SURFACE_TEXT,
                              "reading": leaf_contract.WORKSHOP_READER_TOOL_SURFACE_TEXT},
        # A cut-read repair turn's `<repair_scope>` paragraph and the verdict repair's
        # instruction-slot tables: reading-leaf contract text that lives in the runtime.
        "cut_read_scope_paragraph": ort.WORKSHOP_CUT_READ_SCOPE_PARAGRAPH,
        # The default generator's `<run_unavailable>` sentence and its `<own_tests_done>` pair
        # (issue #816 W-2c).
        "run_unavailable_sentence": [ort.WORKSHOP_RUN_UNAVAILABLE_SENTENCE,
                                     *ort.WORKSHOP_OWN_TESTS_DONE],
        # A schema-repair turn's `<repair_scope>` paragraph (the one that forbids repairing a
        # verdict's substance) and the data-only fence the repair prompt puts around a quoted
        # document: rendered into every reading leaf's repair turn.
        "repair_scope_paragraph": ort.PURE_REPAIR_SCOPE_PARAGRAPH,
        "doc_fence": [leaf_contract.PURE_DOC_FENCE_BEGIN, leaf_contract.PURE_DOC_FENCE_END],
        "verdict_repair_slots": [ort.WORKSHOP_VERDICT_REPAIR_SHAPE_SLOTS,
                                 ort.WORKSHOP_VERDICT_REPAIR_CUT_READ_SLOTS],
        # The default source reviewer's turn over the tests it proposed (issue #816 W-3): its
        # `<repair_scope>` paragraph and its instruction slot.
        "proposal_repair": [ort.WORKSHOP_PROPOSAL_SCOPE_PARAGRAPH,
                            ort.WORKSHOP_VERDICT_REPAIR_PROPOSAL_SLOTS],
        # The definitions table and the op set of each kind of producing lineage, in order, from
        # which the wrapper's `tools/list` answers that lineage on either provider: which
        # operations the leaf holds, and each one's name, description and input schema, which it
        # reads to decide what to call and with what. The conductor names each op set
        # (`test_workshop_producer`, `test_leaf_producer`); the handler that serves them is code,
        # outside this pin as every renderer is.
        "wrapper_tool_definitions": {
            kind: [workshop_mcp.TOOL_DEFINITIONS[op] for op in ops]
            for kind, ops in (("harness", workshop_wrapper.WRAPPER_OPS),
                              ("source", workshop_wrapper.SOURCE_OPS),
                              ("ir", workshop_wrapper.IR_OPS))},
        # The codex reading helper, a seed every codex reading tree carries and the leaf runs.
        "codex_read_helper": [leaf_contract.CODEX_READ_HELPER_NAME,
                              leaf_contract.CODEX_READ_HELPER_TEXT],
        # The severity-rubric SLICE of phase_02_source_review.md (issue #143): since `pure-25` the
        # `#### Severity of a finding` subsection is
        # inlined verbatim into the reviewer's prompt and is the sole rule for the
        # `issue_severity` a verdict carries, so it is a leaf INPUT, not a document the leaf
        # reads. Hashing the slice keeps G1-G7 and the phase's retry policy out of the tuple —
        # editing a checklist item is not a spurious bump — and makes
        # `_source_review_severity_rubric_section`'s own anchors part of the contract.
        "source_review_severity_rubric_section": wc._source_review_severity_rubric_section(
            (Path(wc.__file__).resolve().parents[1]
             / "docs" / "workflow" / "phases" / "phase_02_source_review.md").read_text(
                encoding="utf-8")),
        # The WHOLE of the runner-output contract, because since `pure-37` the `harness` bundle
        # shape's two `generate` prompts inline all of it (issue #169): a leaf that AUTHORS the
        # program reads every section. (A §3 slice of it, `runner_output_contract_sections`, was
        # the member `validate.judge` was inlined, and went with that substep at `leaf-108`,
        # issue #724 PR-2.)
        #
        # This is the one document treated as a leaf CONTRACT rather than as leaf INPUT DATA
        # (the disposition `phase_01_test_contract.md` and `controlled_spec.md` take above), and the
        # churn measurement is why: 11 commits over 8 distinct days all-time, 3 since
        # 2026-07-19 — measured at `ed36c77` with
        # `git log --oneline -- docs/workflow/RUNNER_OUTPUT_CONTRACT.md | wc -l`, the same log
        # with `--date=short --format=%ad | sort -u | wc -l`, and again with `--since=2026-07-19`.
        # A document that stable does not make the bump a churn magnet, and it additionally
        # carries a size ceiling (`test_orchestration_runtime.ChildContextDocSizeTests`), so it
        # is edited deliberately. (The known cost was the usual pair — a bump stopped the
        # certified sibling exemplar offering earlier-version exemplars and refused `--resume`
        # across it; neither remains, since issue #643 and issue #816 W-2c.)
        "runner_output_contract_document": (
            Path(wc.__file__).resolve().parents[1]
            / "docs" / "workflow" / "RUNNER_OUTPUT_CONTRACT.md").read_text(encoding="utf-8"),
        # PER LANGUAGE, derived from the registry (issue #289, R4-b PR-4): every language that
        # declares `prompt_fragments` (the capability a launch of that language composes its
        # prompts with) contributes its entry to this member and the ones below, so a `cuda_cpp`
        # leaf's gate guards and runner-output binding cannot change with the digest unmoved.
        #
        # The `Legality and gate guards` SLICE of the language's generate rules, which the
        # `harness` producer is seeded (`gate_guards.md`), read as production reads it
        # (`Conductor._generate_rules_text`, then `_gate_guards_section`): so a rewired read, a moved
        # anchor and an edited section each move the digest, and the rest of the document, which
        # no leaf is given, does not. It was §5 of each language's `CHECKS_ABI.md` until issue #589.
        # WHAT THIS DOES NOT PIN: the slicer's REFUSALS, which today's document cannot show.
        # `test_leaf_producer.PureHarnessShapeTests` drives them on synthetic text.
        "gate_guards_section": {
            language: wc._gate_guards_section(_generate_rules_text(language))
            for language in _prompt_languages()
        },
        # (The exemplar gate-drift note each language appended to the exemplar block was a
        # member from issue #424 until the certified sibling exemplar went in issue #816 W-2c.)
        # The runner-output binding, inlined after the whole runner-output contract in
        # the `harness` shape's two prompts on the same ground as that document.
        "runner_output_binding_document": {
            language: _registry.capability_module(
                "language", language, "prompt_fragments").runner_output_document()
            for language in _prompt_languages()
        },
        # ... and the capture layout of each declared output format, seeded after both (issue
        # #644 P4a): where a harness model's capture operations put each record.
        "capture_layout_document": {
            fmt: _registry.capability_module(
                "output_format", fmt, "capture_store").capture_layout_document()
            for fmt in _registry.backend_ids("output_format")
        },
        # The fixed text of `DEPENDENCIES.md` as a generate leaf reads it, per language
        # that reads a dependency's interface (issue #574): rendered over a payload whose every
        # varying field is this tuple's constant, so only the renderer's words can move it.
        "dependency_facts_render": {
            language: [ort._build_dependency_facts(_dependency_facts_payload(language, detailed))
                       for detailed in (True, False)]
            for language in _prompt_languages()
        },
        # The fixed text of the `test_contract.generate` dependency-surface catalog (the system tier's
        # Part 1): the producer reads it in its `DEPENDENCIES.md` seed, rendered by
        # `_build_dependency_surface_facts` over a payload whose every varying field is this
        # tuple's constant, one entry per form the renderer has (resolved with names and an ABI
        # block, resolved with no name, unresolved). Until leaf-96 no member rendered it, so its
        # words could change with no version moving.
        "dependency_surface_render": ort._build_dependency_facts(_dependency_surface_payload()),
        # The `## External libraries` block of `DEPENDENCIES.md` (issue #644), rendered over a
        # constant declaration: only the renderer's words can move it.
        "external_library_facts_render": _external_library_facts_render(),
    }


def _external_library_facts_render() -> str:
    from tools.external_library import LibraryDeclaration, facts_text
    return facts_text([LibraryDeclaration(
        library_id="lib_a", language="lang", modules=("mod_a",), procedures=("proc_a",),
        link=("a",), sha256="0" * 64)])


def _dependency_surface_payload() -> dict[str, object]:
    """A `test_contract.generate` payload driving each entry form `_build_dependency_surface_facts` has."""
    return {"step": "test_contract", "substep": "generate", "dependency_surface": [
        {"node_key": "component/dep@0.1.0", "published_operations": ["dep__op"],
         "source": "interface", "public_api": {
             "module_parameters": [{"name": "dp", "value": "float64"}],
             "signatures": [{"symbol": "dep__op", "signature": {
                 "kind": "subroutine", "name": "dep__op", "args": []}}]}},
        {"node_key": "problem/member@0.1.0", "published_operations": [],
         "source": "interface", "public_api": {}},
        {"node_key": "component/gone@0.1.0", "published_operations": [], "source": "unresolved"},
    ]}


def _dependency_facts_payload(language: str, detailed: bool) -> dict[str, object]:
    """One payload per header the renderer has: `detailed` drives every kind of argument line, a
    procedure argument, a resolved rank and an unresolved one, and the other drives the header for
    an operation with no argument facts."""
    operation: dict[str, object] = {
        "operation": "dep__op", "interface": "dep__op(x)",
        "procedure_interfaces": {"dep_rhs": ["dep_rhs(u)"]},
    }
    if detailed:
        operation["arguments"] = [
            {"name": "x", "type": "real", "intent": "in", "rank": 1},
            {"name": "y", "type": "real"},
            {"name": "f", "type": "procedure", "procedure_interface": "dep_rhs"},
        ]
    return {"step": "source_review", "substep": "verify", "resolved_dependencies": [{
        "node_key": "component/dep@0.1.0", "interface_language": language,
        "declared_operations_unresolved": ["dep__gone"],
        "published_operations": [operation],
    }]}


# The keyed half of the contract (issue #574). A member is in reader R's digest when R reads it; a
# reader is a phase's READING leaf, and `Generate.verify` is two, one per reviewer shape (issue #750
# O20: `generate` reviews `component` and `problem` nodes, `generate.harness` `infrastructure`
# ones). A member a producer reads too is keyed here and read there, and a member only a producer
# reads is advisory. A name is a top-level member of `_contract_tuple`, or
# `<member>/<key>` for the four members one digest cannot treat whole. Every name of the tuple is in
# exactly one of the reader sets or `ADVISORY_MEMBERS`, so a new member is refused until someone
# decides (`test_every_reader_member_is_a_member_of_the_whole_tuple`).
_EVERY_READER: frozenset[str] = frozenset({
    "templates/workshop_verdict_repair.txt",
    "system_prompts/reading",
    "tool_surface_text/reading",
    "cut_read_scope_paragraph",
    "repair_scope_paragraph",
    "doc_fence",
    "verdict_repair_slots",
    "codex_read_helper",
})
_FRAGMENT_READER = {"source_review_verify.txt": "source_review",
                    "source_review_verify_harness.txt": "source_review.harness"}
# What both `SourceReview.verify` reviewers read: the severity rubric (both context builders) and the
# `DEPENDENCIES.md` seed (`_run_leaf_reviewer_substep`, every reviewer).
_EVERY_SOURCE_REVIEWER: frozenset[str] = frozenset({
    "source_review_severity_rubric_section",
    "dependency_facts_render",
    "external_library_facts_render",
})
READER_MEMBERS: dict[str, frozenset[str]] = {
    "test_contract": _EVERY_READER | {"templates/workshop_test_contract_verify.txt"},
    "source_review": _EVERY_READER | _EVERY_SOURCE_REVIEWER | {
        "templates/workshop_source_review_verify.txt",
        "proposal_repair",
    },
    # The runner-output contract and its two per-language slices are seeded to the harness
    # reviewer alone (`PURE_CONTEXT_REQUIRED_KEYS_BY_SHAPE[("source_review", "verify", "harness")]`).
    "source_review.harness": _EVERY_READER | _EVERY_SOURCE_REVIEWER | {
        "templates/workshop_source_review_verify_harness.txt",
        "runner_output_contract_document",
        "runner_output_binding_document",
        "capture_layout_document",
    },
}
ADVISORY_MEMBERS: frozenset[str] = frozenset({
    # The test reviewer reads its template, but its contract is a record on each test a
    # contract revision adds and a member of no key (issue #816 W-3, Q2).
    "templates/workshop_source_review_confirm.txt",
    # The dispute decider's decision is a record keyed by its own `_dispute_key`, which names
    # `DISPUTE_CONTRACT_VERSION`, and a member of no phase key (issue #816 W-4b); the repair
    # turn that offers the dispute is a repair template, as the other two are.
    "templates/workshop_test_contract_dispute.txt",
    "templates/workshop_bundle_repair_failed_test.txt",
    "templates/workshop_bundle_repair.txt",
    "templates/workshop_bundle_repair_harness.txt",
    "templates/workshop_test_contract_generate.txt",
    "templates/workshop_escalate_diagnose.txt",
    "templates/workshop_generate_generate.txt",
    "templates/workshop_generate_generate_harness.txt",
    "templates/workshop_ir_repair.txt",
    "system_prompts/producing",
    "system_prompts/producing_shell",
    "tool_surface_text/producing",
    "tool_surface_text/producing_shell",
    "gate_guards_section",
    "dependency_surface_render",
    "run_unavailable_sentence",
    # A reading lineage is served no wrapper, so only a producer reads the operations' text.
    "wrapper_tool_definitions",
})
_MEMBERS_READ_BY_KEY = ("templates", "system_prompts", "tool_surface_text")


def _member_names(whole: dict[str, object]) -> set[str]:
    """Every name `_reader_tuples` can select, fragments aside (`_FRAGMENT_READER` attributes them)."""
    names: set[str] = set()
    for member, value in whole.items():
        if member == "language_fragments":
            continue
        if member in _MEMBERS_READ_BY_KEY:
            assert isinstance(value, dict)
            names.update(f"{member}/{key}" for key in value)
        else:
            names.add(member)
    return names


def _reader_tuples(tpl_dir: Path | None = None) -> dict[str, dict[str, object]]:
    whole = _contract_tuple(tpl_dir)
    fragments = whole["language_fragments"]
    assert isinstance(fragments, dict)
    out: dict[str, dict[str, object]] = {}
    for reader, names in READER_MEMBERS.items():
        selected: dict[str, object] = {}
        for name in sorted(names):
            member, _, key = name.partition("/")
            value = whole[member]
            selected[name] = value[key] if key else value  # type: ignore[index]
        selected["language_fragments"] = {
            path: text for path, text in fragments.items()
            if _FRAGMENT_READER.get(Path(path).name) == reader}
        out[reader] = selected
    return out


def _reader_digest(reader: str, tpl_dir: Path | None = None) -> str:
    payload = json.dumps(_reader_tuples(tpl_dir)[reader], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _prompt_languages() -> list[str]:
    """Every language a pure `generate` prompt can be composed for: those declaring
    `prompt_fragments`, sorted."""
    return [language for language in _registry.implemented_backend_ids("language")
            if _registry.provides("language", language, "prompt_fragments")]


def _generate_rules_text(language: str) -> str:
    """`language`'s generate rules, by the conductor's own read of them for a target of it."""
    conductor = SimpleNamespace(target=SimpleNamespace(toolchain={"language": language}))
    return wc.Conductor._generate_rules_text(conductor)  # type: ignore[arg-type]


def _with_a_gate_guard(document: str) -> str:
    """`document` with one more line inside its `Legality and gate guards` section."""
    edited, count = re.subn(r"^(## (?:\d+\.\s+)?Legality and gate guards\s*)$",
                            r"\1\n\n- one more", document, flags=re.MULTILINE)
    assert count == 1, "no gate-guards heading to edit"
    return edited


def _digest(tpl_dir: Path | None = None) -> str:
    payload = json.dumps(_contract_tuple(tpl_dir), sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class PurePromptContractDriftTests(unittest.TestCase):
    def test_current_version_is_pinned_and_matches(self) -> None:
        computed = _digest()
        resolution = (
            f"\n\nRecomputed digest: {computed}\n"
            "Resolve ONE of two ways:\n"
            f"  (1) INTENTIONAL contract change: bump LEAF_PROMPT_CONTRACT_VERSION (tools/leaf_contract.py), "
            "KEEP the existing PINNED entries, and add PINNED['<new-version>'] = '" + computed
            + "' here (its digest must differ from every existing pin — else it is an empty bump).\n"
            "  (2) UNINTENTIONAL drift: revert the edit to the pinned surface "
            f"({len(_TEMPLATE_FILES)} workshop_*.txt templates, a fragment file under "
            "prompt_templates/backends/, the two workshop system prompts, a <tool_surface> row, "
            "the cut-read or schema-repair scope paragraph, the document fence, the "
            "verdict-repair slots, the codex reading helper, the wrapper's tool definitions or the "
            "operations each lineage is served (tools/workshop_mcp.py, tools/workshop_wrapper.py), "
            "the language backends' gate-guard section, "
            "runner-output binding, or an inlined document slice — "
            "phase_02_source_review.md's severity rubric, "
            "the whole of RUNNER_OUTPUT_CONTRACT.md, or the fixed text of "
            "DEPENDENCIES.md).\n"
            "A member only a producer reads needs this bump alone, and it moves no derivation key. "
            "A member a reader reads needs its phase's reader constant too "
            "(`test_each_reader_version_is_pinned_and_matches` says which)."
        )
        self.assertIn(
            LEAF_PROMPT_CONTRACT_VERSION, PINNED,
            f"LEAF_PROMPT_CONTRACT_VERSION={LEAF_PROMPT_CONTRACT_VERSION!r} has no PINNED entry."
            + resolution,
        )
        self.assertEqual(
            computed, PINNED[LEAF_PROMPT_CONTRACT_VERSION],
            f"pure prompt contract digest for {LEAF_PROMPT_CONTRACT_VERSION!r} does not match the pin."
            + resolution,
        )

    def test_each_reader_version_is_pinned_and_matches(self) -> None:
        for reader, constant in _READER_CONSTANTS.items():
            with self.subTest(reader=reader):
                version = getattr(leaf_contract, constant)
                self.assertEqual(
                    _reader_digest(reader), PINNED_READER.get(_pin_key(reader, version)),
                    f"{constant}={version!r} does not match its pin. What the `{reader}` reader "
                    f"reads moved, which re-derives that phase of every node it reviews: bump "
                    f"{constant} (tools/leaf_contract.py), KEEP the entries of PINNED_READER and "
                    f"add PINNED_READER[{_pin_key(reader, '<new-version>')!r}] = "
                    f"'{_reader_digest(reader)}', or revert the edit. A member only a producer "
                    "reads belongs in ADVISORY_MEMBERS.")

    def test_every_reader_member_is_a_member_of_the_whole_tuple(self) -> None:
        """Set identity both ways: every name of the tuple is classified exactly once as advisory
        or as some reader's, and no classification names something the tuple lacks."""
        names = _member_names(_contract_tuple())
        readers = frozenset().union(*READER_MEMBERS.values())
        self.assertEqual(names, set(readers | ADVISORY_MEMBERS))
        self.assertEqual(readers & ADVISORY_MEMBERS, frozenset())
        self.assertEqual({path.rsplit("/", 1)[-1] for path in _contract_tuple()["language_fragments"]},  # type: ignore[union-attr]
                         {*_FRAGMENT_READER, "generate_generate.txt",
                          "generate_generate_harness.txt"})
        self.assertEqual(set(READER_MEMBERS), set(_READER_CONSTANTS))
        self.assertEqual(set(_FRAGMENT_READER.values()) - set(READER_MEMBERS), set())

    def test_the_reader_tables_follow_the_launch_tables(self) -> None:
        """A template attributed to a reader is one a reading pair launches on, read off the same
        naming the launch uses, so a reader's template cannot be classified advisory."""
        # The test reviewer keys nothing (issue #816 W-3, Q2), nor does the dispute decider
        # (W-4b): their templates are advisory.
        for step, substep in leaf_contract.WORKSHOP_READING_PAIRS - {
                ("source_review", "confirm"), ("test_contract", "dispute")}:
            with self.subTest(step=step, substep=substep):
                self.assertIn(f"templates/workshop_{step}_{substep}.txt", READER_MEMBERS[step])
        # the harness reviewer's template, read off the runtime's template table (issue #750 O20)
        harness = ort._PROMPT_TEMPLATE_FILES["workshop source_review.verify.harness"]
        self.assertEqual({r for r, names in READER_MEMBERS.items()
                          if f"templates/{harness}" in names}, {"source_review.harness"})
        for step, substep in leaf_contract.WORKSHOP_PRODUCING_PAIRS:
            with self.subTest(step=step, substep=substep):
                self.assertIn(f"templates/workshop_{step}_{substep}.txt", ADVISORY_MEMBERS)

    def _edited_templates(self, tmp: str, relative: str) -> Path:
        source = Path(ort.__file__).resolve().parent / "prompt_templates"
        copy = Path(tmp) / "prompt_templates"
        shutil.copytree(source, copy)
        path = copy / relative
        path.write_text(path.read_text(encoding="utf-8") + "\nedited\n", encoding="utf-8")
        return copy

    def test_a_producer_only_edit_moves_no_reader_digest(self) -> None:
        """Done-when 3 at the pin: the whole digest moves, so a `leaf-N` is owed, and no reader
        digest does, so no certification is lost. A reader's own template is the control."""
        readers = {reader: _reader_digest(reader) for reader in READER_MEMBERS}
        for relative in ("workshop_test_contract_generate.txt", "workshop_generate_generate.txt",
                         "workshop_escalate_diagnose.txt", "workshop_bundle_repair.txt",
                         "workshop_ir_repair.txt",
                         "backends/language/fortran/generate_generate.txt",
                         "backends/parallel/mpi/generate_generate.txt",
                         "parallel_combination/generate_generate.txt"):
            with self.subTest(relative), tempfile.TemporaryDirectory() as tmp:
                edited = self._edited_templates(tmp, relative)
                self.assertNotEqual(_digest(edited), _digest())
                self.assertEqual(
                    readers, {phase: _reader_digest(phase, edited) for phase in readers})
        # The one non-template member only a producer reads that moved here with issue #589.
        whole = _digest()
        with mock.patch.object(wc, "_gate_guards_section", return_value="other"):
            self.assertNotEqual(whole, _digest())
            self.assertEqual(readers, {phase: _reader_digest(phase) for phase in readers})
        # Each reviewer's own text moves its reader alone (issue #750 O20).
        for relative, reader in (
                ("workshop_test_contract_verify.txt", "test_contract"),
                ("workshop_source_review_verify.txt", "source_review"),
                ("backends/language/fortran/source_review_verify.txt", "source_review"),
                ("parallel_combination/source_review_verify.txt", "source_review"),
                ("workshop_source_review_verify_harness.txt", "source_review.harness"),
                ("backends/language/fortran/source_review_verify_harness.txt", "source_review.harness")):
            with self.subTest(relative), tempfile.TemporaryDirectory() as tmp:
                edited = self._edited_templates(tmp, relative)
                self.assertEqual(
                    {reader}, {p for p in readers if readers[p] != _reader_digest(p, edited)})

    def test_a_shared_member_edit_moves_the_reader_digest_of_every_phase_that_reads_it(self) -> None:
        """Each row is a member more than one kind reads, moved at its authority."""
        readers = {reader: _reader_digest(reader) for reader in READER_MEMBERS}

        def moved() -> set[str]:
            return {p for p in readers if readers[p] != _reader_digest(p)}

        with tempfile.TemporaryDirectory() as tmp:
            edited = self._edited_templates(tmp, "workshop_verdict_repair.txt")
            self.assertEqual(set(readers),
                             {p for p in readers if readers[p] != _reader_digest(p, edited)})
        with mock.patch.object(leaf_contract, "PURE_DOC_FENCE_BEGIN", "<<other>>"):
            self.assertEqual(moved(), set(readers))
        with mock.patch.object(wc, "_source_review_severity_rubric_section",
                               return_value="other"):
            self.assertEqual(moved(), {"source_review", "source_review.harness"})
        with mock.patch.object(ort, "_published_operations_lines", return_value=["other"]):
            self.assertEqual(moved(), {"source_review", "source_review.harness"})

    def test_the_dependency_facts_member_renders_the_fixed_text_it_pins(self) -> None:
        """The member is what it claims only if its payloads drive each branch of the renderer:
        a backend function's own words move the digest, each witnessed by replacing it."""
        for language, texts in _contract_tuple()["dependency_facts_render"].items():  # type: ignore[union-attr]
            with self.subTest(language=language):
                self.assertEqual(len(texts), 2)
                for fixed in ("WARNING — the IR-declared operation", "prototype `dep_rhs`"):
                    self.assertIn(fixed, texts[0])
                self.assertNotEqual(texts[0], texts[1])
                module = _registry.capability_module("language", language, "signatures")

                def header(*, detailed: bool, procedure_argument: bool,
                           _real=module.dependency_operations_header) -> str:
                    real = _real(detailed=detailed, procedure_argument=procedure_argument)
                    return real + f"|{detailed}|{procedure_argument}"

                with mock.patch.object(module, "dependency_operations_header", header):
                    moved = _contract_tuple()["dependency_facts_render"][language]  # type: ignore[index]
                self.assertIn("|True|", moved[0])
                self.assertIn("|False|False", moved[1])
        fortran = _contract_tuple()["dependency_facts_render"]["fortran"]  # type: ignore[index]
        self.assertIn("marked as a PROCEDURE argument", fortran[0])
        self.assertIn("a PROCEDURE argument: pass", fortran[0])
        self.assertIn("rank/shape not resolved", fortran[0])

    def test_every_prompt_language_s_leaf_inputs_are_in_the_digest(self) -> None:
        """The per-language members are derived from the registry, so the SECOND language's leaf
        inputs move the digest too (issue #289, R4-b PR-4) — each witnessed by changing it."""
        self.assertIn("cuda_cpp", _prompt_languages())
        base = _digest()
        from unittest import mock
        prompts = _registry.capability_module("language", "cuda_cpp", "prompt_fragments")
        for label, target, attribute, value in (
                ("gate guards", prompts, "generate_rules_document",
                 lambda: _with_a_gate_guard(prompts.GENERATE_RULES_DOCUMENT.read_text(
                     encoding="utf-8"))),
                ("runner-output binding", prompts, "runner_output_document", lambda: "changed")):
            with self.subTest(label=label), mock.patch.object(target, attribute, value):
                self.assertNotEqual(base, _digest())

    def test_the_template_list_is_every_launch_template(self) -> None:
        """`_TEMPLATE_FILES` is the set of launch templates the runtime registers, so a template
        added to `_PROMPT_TEMPLATE_FILES` without joining the pin is red here."""
        self.assertEqual(sorted(_TEMPLATE_FILES), sorted(set(ort._PROMPT_TEMPLATE_FILES.values())))

    def test_each_member_class_of_the_union_moves_the_digest(self) -> None:
        """Issue #534 PR-J4-b's union: each class of leaf-read text — a template (the escalate
        diagnostician's), a fragment file, a document slice, a tool-surface row, a system
        prompt, the codex reading helper and a
        gate-guards section — is witnessed by changing it and watching the digest move."""
        from unittest import mock
        base = _digest()
        tpl_dir = Path(ort.__file__).resolve().parent / "prompt_templates"
        real_read = Path.read_text

        def _patched(path_suffix: str):
            def read_text(self, *a, **kw):  # type: ignore[no-untyped-def]
                text = real_read(self, *a, **kw)
                return text + "\nchanged\n" if str(self).endswith(path_suffix) else text
            return read_text

        fortran = _registry.capability_module("language", "fortran", "prompt_fragments")
        for label, patcher in (
                ("escalate template", mock.patch.object(
                    Path, "read_text", _patched("workshop_escalate_diagnose.txt"))),
                ("fragment file", mock.patch.object(
                    Path, "read_text",
                    _patched(str(next((tpl_dir / "backends").rglob("*.txt"))
                                 .relative_to(tpl_dir))))),
                ("document slice", mock.patch.object(
                    wc, "_source_review_severity_rubric_section", lambda text: "changed")),
                ("reader tool-surface row", mock.patch.dict(
                    leaf_contract.WORKSHOP_READER_TOOL_SURFACE_TEXT, {"claude_cli": "changed"})),
                ("producer tool-surface row", mock.patch.dict(
                    leaf_contract.WORKSHOP_TOOL_SURFACE_TEXT, {"codex_cli": "changed"})),
                ("reader system prompt", mock.patch.object(
                    leaf_contract, "WORKSHOP_READER_SYSTEM_PROMPT", "changed")),
                ("codex reading helper", mock.patch.object(
                    leaf_contract, "CODEX_READ_HELPER_TEXT", "changed")),
                ("cut-read paragraph", mock.patch.object(
                    ort, "WORKSHOP_CUT_READ_SCOPE_PARAGRAPH", "changed")),
                ("schema-repair scope paragraph", mock.patch.object(
                    ort, "PURE_REPAIR_SCOPE_PARAGRAPH", "changed")),
                ("document fence", mock.patch.object(
                    leaf_contract, "PURE_DOC_FENCE_END", "changed")),
                ("gate guards", mock.patch.object(
                    fortran, "generate_rules_document",
                    lambda: _with_a_gate_guard(fortran.GENERATE_RULES_DOCUMENT.read_text(
                        encoding="utf-8"))))):
            with self.subTest(member=label), patcher:
                self.assertNotEqual(base, _digest(), label)

    def test_no_empty_version_bump(self) -> None:
        # WHAT THIS PROTECTS AFTER issue #534 PR-J4-b, stated as its limit: a revert among the
        # versions pinned under the CURRENT (union) tuple — `leaf-86` returning to `leaf-85`'s
        # bytes. Every `pure-NN` entry up to `pure-84@9c5e5902` was hashed over a tuple the union
        # can never reproduce (its templates are deleted), so those entries are inert: they are
        # the record that those digests shipped, not a live check.
        # Every pinned version's digest must be UNIQUE. A genuine contract bump changes the tuple and
        # therefore the digest; a new version whose digest equals an earlier one is an EMPTY version
        # bump (unchanged contract), which the no-empty-version-bump policy rejects. Without this,
        # bumping the version literal and copying the failure message's recomputed (unchanged) digest
        # into a new PINNED entry would pass — the reverse-drift hole.
        by_digest: dict[str, list[str]] = {}
        for version, digest in {**PINNED, **PINNED_READER}.items():
            by_digest.setdefault(digest, []).append(version)
        collisions = {d: vs for d, vs in by_digest.items() if len(vs) > 1}
        self.assertEqual(
            collisions, {},
            "empty version bump detected — these versions share an identical contract digest, so "
            f"their contract tuple is unchanged: {collisions}. A version bump must change the "
            "contract (templates / system prompts / coupled ABI constants); do not add a new "
            "version whose digest duplicates an earlier one.",
        )


class TemplateGateParityTests(unittest.TestCase):
    """The `workshop_generate_generate.txt` sentences S1-S3 distil constants that live in
    `codegen_bundle.py`. If a constant moves and the prompt does not, the leaf is told to
    emit a value the gate no longer accepts — the exact E2E#7 failure mode. These assert the
    template's distilled surface still agrees with the gate's live constants.

    The pin members are IMPORTED production constants and the template file bytes only
    (per the drift-guard scoping above); this class adds no test-local copy of a gate value.
    """

    @staticmethod
    def _generate_template_bytes() -> str:
        tpl_dir = Path(ort.__file__).resolve().parent / "prompt_templates"
        return (tpl_dir / "workshop_generate_generate.txt").read_text(encoding="utf-8")

    def test_template_names_every_state_residency(self) -> None:
        template = self._generate_template_bytes()
        for residency in cb.STATE_RESIDENCIES:
            self.assertIn(
                residency, template,
                f"state_residency {residency!r} (cb.STATE_RESIDENCIES) is not named in "
                "workshop_generate_generate.txt — S2 has drifted from the gate enum.")

    def test_template_capability_tokens_are_the_framework_generations(self) -> None:
        # Every `<name>@<version>` token the prompt shows as an example must be a generation
        # the framework derives for some target (`codegen_bundle`'s token constants, issue
        # #690); otherwise the prompt points the leaf at a capability the gate rejects as
        # unavailable.
        template = self._generate_template_bytes()
        provided = {cb.SYNC_SINGLE_CASE_TOKEN, cb.DISTRIBUTED_STATE_TOKEN}
        tokens = set(re.findall(r"[a-z][a-z0-9_]*@[0-9]+", template))
        self.assertTrue(tokens)
        self.assertEqual(
            tokens - provided, set(),
            "workshop_generate_generate.txt names capability tokens the framework does not "
            f"derive: {sorted(tokens - provided)} (derived: {sorted(provided)}).")


if __name__ == "__main__":
    unittest.main()

# Agent Skills Mapping

This document defines the reference conventions for the `skills` used in the project.

> **No workflow leaf reads a `SKILL`.** Every LLM substep of the core workflow — the four LLM
> substeps, the test reviewer `SourceReview.confirm`, the dispute decider `TestContract.dispute` and the `escalate` diagnostician — runs as a `workshop leaf`
> ([issue #534](https://github.com/seiya/spec2science/issues/534) PR-J4-b; `docs/ORCHESTRATION.md`
> §workshop leaf): it reads its contract from the prompt the host renders
> (`tools/prompt_templates/workshop_*.txt`) and the `seed` files the host places in its
> `work tree`, and no `SKILL` is among them. (From Z4, [issue #171](https://github.com/seiya/spec2science/issues/171),
> until PR-J4-b the default was a `pure-function leaf`, which held no tools and received its whole
> contract inlined in a `pure_*.txt` prompt.) The five core phase `SKILL`s are deleted with the
> agentic leaf that read them. What is left under `skills/` is the procedures an OPERATOR runs — the
> optional `Tune` / `Promote` flows, the audits, the spec input check, the timing audit, the two `Spec`-phase aids (spec from code, spec interface draft) — plus the
> reserved `Tune` / `Promote` surface. This document maps those, and records where each core
> phase's contract went.

## Purpose
- Use the same phase definitions on `Codex` / `Gemini` / `Claude Code`.

## Scope
- The conductor (`tools/workflow_conductor.py`) that drives the whole `workflow`
- The core workflow phases `Compile` / `TestContract` / `Generate` / `SourceReview` / `Build` / `Validate`
- The launch template each core phase's leaf is rendered from, and the `skills/<skill_name>/SKILL.md` of each operator flow
- The SKILL of the optional flows `Tune` / `Promote` is handled separately from the core workflow.
- OUT OF SCOPE: the skills under `.claude/skills/`. Those are dev-only procedures for an operator's
  interactive session (how to review a change, how to change enforcement machinery); no phase maps to
  them, and no leaf can load them — a `workshop leaf` runs with an empty tmpfs at the checkout
  path, a private config home and `--restricted` (`CLAUDE.md`).

## Requirements
- An OPERATOR running one of the flows below identifies the target phase, then reads the corresponding `SKILL.md`. A workflow leaf does not: the host renders its contract into its prompt.
- A `generate -> verify -> regenerate` pair (the two substeps of `TestContract`, or `Generate` and `SourceReview`) has two contracts, one for `generate` and one for `verify`, applied separately — two launch templates for a core phase, two `SKILL`s for an operator flow.
- The workflow common invariants (the ban on referencing past artifacts, the `dummy` prohibition, verification-contract derivation, the `workspace/` root constraint, the `quality check` judgment axis) use `docs/workflow/WORKFLOW_CORE.md` as the canonical source. The detailed contract of each `phase` uses the files under `docs/workflow/phases/` as the canonical source. The entry point to the specification is `docs/WORKFLOW.md`.
- The execution contract of the conductor and the leaves it launches uses `ORCHESTRATION.md` as the canonical source.
- There is no common child-agent contract document any more. `docs/AGENT_CONTRACT.md` was the single common leaf must-read and is deleted with the agentic leaf: everything it carried that was about holding a tool (capability_token usage, read/write permission guards, the `Write` / `Edit` procedure, tmp-area rules, the no-inline-write constraints) had no subject for the pure leaf that replaced it, which held none (a `workshop leaf`'s tools are bounded by placement and the host-served wrapper instead), and the two parts that were not — the leaf-actionable workflow invariants and the `<stage>_meta.json` key rules — are `docs/workflow/WORKFLOW_CORE.md` §"Workflow common invariants" and §"Stage meta keys", where the host applies them.
- The runner program-output contract (`perf.json` / `raw/` composition + the JSON serialization rules) is canonical in `docs/workflow/RUNNER_OUTPUT_CONTRACT.md`; a language's JSON writer rules are its binding, `docs/backends/language/<language>/RUNNER_OUTPUT.md`. It reaches the `Generate` and `SourceReview` leaves of an `infrastructure` harness self-test — the only node kind that authors its own runner — SEEDED WHOLE, followed by the target language's runner-output binding (issue #289), as `runner_output_contract_document` of the `harness` bundle shape's producer and reviewer templates (issue #169). There is no force-read set on any path: the residual agentic runner-authoring `Generate` leaf it was kept for is deleted with the transport (Z4, issue #171). **M3d node-aware:** it is **not** injected for an *M3c physics* `Generate` leaf — that leaf authors only the model (its runner is the host-rendered driver over the certified harness), so it has no runner-side contract: its launch template states what the driver does with its operations. It supersedes the runner-output prose previously duplicated in `phase_02_generate.md` / `phase_04_validate.md` / `PERFORMANCE_DIAGNOSTICS.md`; new runner-output rules go there, and those docs reference it.
- The legality and gate-guard rules (the idioms the deterministic `Generate.gate` syntax and static checks enforce, such as the binding of an intentionally-unused dummy argument) are the `Legality and gate guards` section of the target language's `docs/backends/language/<language>/GENERATE_RULES.md`, and they bind **every leaf-authored source of that language, of any node**. A producer on the `harness` shape receives the section as `gate_guards_document`, because a leaf force-reads nothing and would otherwise be held to that rule set with no document stating it (issue #169); the default-shape producer is told the same rules by the language's prompt fragments. Since `pure-25` the `SourceReview.verify` reviewer also receives `docs/workflow/phases/phase_02_source_review.md` §2-2's severity rubric seeded as `severity_rubric_document`, which is the sole rule for the `issue_severity` its verdict carries (issue #143).
- **Where a leaf-actionable rule goes now that nothing is force-read** (the minimization this supersedes: `docs/design/leaf_must_read_restructure.md`). A rule reaches a leaf only by being in its launch template, or in a document the host SEEDS for it — a `seed` file of its `work tree`, under the document key the template names — and `Conductor._build_leaf_*_context` is the list of the documents seeded from the context (the host also seeds the node's own files and a few host-written notes beside them), and `docs/workflow/LAUNCH_PROMPT_REFERENCE.md` describes the shapes. So: put a one-substep rule in that substep's `workshop_*.txt` template; a rule binding both `TestContract` leaves in `phase_01_test_contract_ir_schema.md` or `phase_01_test_contract_verify.md`, the two parts of the phase contract both are seeded whole; a `TestContract.generate`-only rule in `phase_01_test_contract.md` §1-1; a `TestContract.static` gate's description in `phase_01_test_contract_gates.md` (seeded to the producer only); a runner-output rule in `RUNNER_OUTPUT_CONTRACT.md` (seeded whole for the `harness` shape); the behaviour of a harness's published operation or of its self-test in §1 to §4 and §6 of that harness's `controlled_spec.md` (seeded to its `harness` producer and whole to its reviewer); a legality / gate idiom binding every leaf-authored source of a language in its `GENERATE_RULES.md` §Legality and gate guards; a generate authoring or review rule of a language in its prompt fragments, `tools/prompt_templates/backends/language/<language>/`; a runner JSON writer rule in `docs/backends/language/<language>/RUNNER_OUTPUT.md`; an obligation on what a `component` or `problem` source computes in that node's `controlled_spec.md`, because its producer reads neither `tests.md` nor the IR ([issue #816](https://github.com/seiya/spec2science/issues/816) W-2c). A rule written anywhere else reaches no leaf at all, silently — which is the failure mode this bullet exists to prevent, unchanged in kind from when the list was a must-read set.
- The overall policy and `spec` management requirements (`spec_kind` / registry / official-version placement / naming rules) use `SPEC.md` as the canonical source.
- `Build` and `Validate.execute` are non-LLM steps the **conductor runs in-process** (no leaf agent, no `SKILL.md`); their contract is `docs/workflow/phases/phase_03_build.md` / `phase_04_validate.md`. They go through the build-runtime library (`compile_project` / `run_program` / `run_quality_checks`; `docs/BUILD_RUNTIME.md`) and apply the `Build-runtime execution rules` of `AGENTS.md`.
- Each phase must not drop the required outputs defined in its file under `docs/workflow/phases/` (e.g. `interface_meta.json`, `ir_meta.json`, `source_meta.json`, `review_meta.json`, `binary_meta.json`, `verdict.json`, `validate_meta.json`).
- Write into `SKILL.md` the execution procedure and the procedures specific to that `SKILL`, and do not duplicate the `phase`'s I/O contract / artifact format / numerical canonical requirements in a form that contradicts `docs/workflow/WORKFLOW_CORE.md` or `docs/workflow/phases/phase_*.md`.
- There is no leaf hook layer. A `workshop leaf`'s tool calls are bounded by placement and by the host-served wrapper rather than by a hook (`docs/ORCHESTRATION.md` §workshop leaf); `tools/hooks/` holds the operator's DEV entrypoint alone (`docs/HOOKS.md` is canonical).

## Responsibility-decision flow
1. Judge whether the rule to add/change directly affects the validity of a workflow artifact.
2. When it directly affects validity, write it into `docs/workflow/WORKFLOW_CORE.md` or the relevant `docs/workflow/phases/phase_*.md`.
3. When it defines an overall policy such as `spec` registry / naming / placement / promotion, rather than a workflow common norm, write it into `SPEC.md`.
4. When the rule is a detail of the execution method such as the tool-call procedure, input-collection order, regeneration procedure, or on-failure operations, write it into the corresponding `SKILL.md`.
5. Agent-specific execution conveniences (e.g. prompt order, log-organization procedure) are limited to `SKILL.md`, and are not mixed into `docs/workflow/WORKFLOW_CORE.md` or `docs/workflow/phases/`.
6. When the decision is hard, use as the decision axis whether the impact of a rule violation extends to the destruction of auditability / reproducibility / judgment consistency. When it destroys, choose the contract documents under `docs/workflow/`; when it does not, choose `SKILL.md`.

## phase-to-contract correspondence table (core workflow)
Every row is host-side: a `workshop leaf` reading one template and its `seed` files, or a deterministic substep the conductor runs in-process. No row
names a `SKILL`.

- `Compile`: conductor in-process (deterministic; `docs/workflow/phases/phase_01_compile.md`)
- `TestContract generate`: a producing `workshop leaf` authoring the contract sections of the IR, rendered from `tools/prompt_templates/workshop_test_contract_generate.txt` with the four files of the phase contract (`phase_01_test_contract.md`, `_ir_schema.md`, `_gates.md`, `_verify.md`) and the node's `spec` documents as `seed` files (`_build_leaf_test_contract_context`), its repair turns from `workshop_ir_repair.txt` (`docs/ORCHESTRATION.md` §workshop leaf). Until [issue #534](https://github.com/seiya/spec2science/issues/534) PR-J4-b a `pure-function leaf` authored the IR core and then the verification entries per group of `tests.md` tests (issue #526).
- `TestContract static`: conductor in-process (deterministic `validate_pipeline_semantics --stage test_contract`, see `docs/workflow/phases/phase_01_test_contract_gates.md`)
- `TestContract verify`: a reading `workshop leaf` rendered from `tools/prompt_templates/workshop_test_contract_verify.txt` (`_build_leaf_test_contract_verify_context`)
- `Generate generate`: a producing `workshop leaf` rendered from `tools/prompt_templates/workshop_generate_generate.txt` on the `m3c` bundle shape, `workshop_generate_generate_harness.txt` on the `harness` shape, its repair turns from `workshop_bundle_repair.txt` and `workshop_bundle_repair_harness.txt` respectively, and on the `m3c` shape a turn over the tests its source failed from `workshop_bundle_repair_failed_test.txt`
- `Generate gate`: conductor in-process (deterministic syntax check `run_syntax_check` compiler front-end gate — the target language's mandatory syntax-only stage, for `fortran` [GENERATE_RULES.md](backends/language/fortran/GENERATE_RULES.md) §2 — and static check `validate_pipeline_semantics --stage post_generate` — the static check runs only when the syntax check passes; see `docs/workflow/phases/phase_02_generate.md`)
- `SourceReview verify`: a reading `workshop leaf` rendered from `tools/prompt_templates/workshop_source_review_verify.txt` / `workshop_source_review_verify_harness.txt`, per bundle shape
- `SourceReview confirm`: a reading `workshop leaf` rendered from `tools/prompt_templates/workshop_source_review_confirm.txt`, launched from inside `SourceReview verify` when a finding carries a test (`docs/workflow/phases/phase_02_source_review.md` §Tests a review proposes)
- `TestContract dispute`: a reading `workshop leaf` rendered from `tools/prompt_templates/workshop_test_contract_dispute.txt`, launched from inside `Generate generate` when a repair turn over the tests its source failed disputes a test (`docs/workflow/phases/phase_02_generate.md` §The dispute of a failed test)
- `Build`: conductor in-process (see `docs/workflow/phases/phase_03_build.md`)
- `Validate execute`: conductor in-process (see `docs/workflow/phases/phase_04_validate.md`)
- `Validate private_verify`: conductor in-process (see `docs/workflow/phases/phase_04_validate.md`)
- `Validate post_judge`: conductor in-process (see `docs/workflow/phases/phase_04_validate.md`)
- `Escalate diagnose`: a reading `workshop leaf` rendered from `tools/prompt_templates/workshop_escalate_diagnose.txt` (since issue #534 PR-J4-a)
- Repair turns: `tools/prompt_templates/workshop_ir_repair.txt` on `TestContract.generate`, `workshop_bundle_repair.txt` (`m3c`), `workshop_bundle_repair_failed_test.txt` (`m3c`, a turn over the tests its source failed) and `workshop_bundle_repair_harness.txt` (`harness`) on `Generate.generate`, and `workshop_verdict_repair.txt` on the judging substeps, `SourceReview confirm` and `TestContract dispute` (`pure_bundle_repair.txt` was the pure leaf's, deleted in PR-J4-b)

## phase-to-Skill correspondence table (optional flows)
- `Tune generate`: `skills/workflow-tune-generate/SKILL.md` (the export to an external tuner, and the draft of the lowering specification from its result)
- `Tune verify`: `skills/workflow-tune-verify/SKILL.md` (the check of the tuner's result, and of the regenerated source)
- `Promote`: `skills/workflow-promote/SKILL.md`

## Auxiliary Skills
- `Workflow audit`: `skills/workflow-audit/SKILL.md` (backend-neutral; runs `tools/audit_orchestration.py` over the in-repo records of one orchestration)
- `Spec input check`: `skills/spec-input-check/SKILL.md` (pre-`TestContract` advisory check of `controlled_spec.md` / `deps.yaml` / `tests.md`; proposal only, does not modify the spec)
- `Spec from code`: `skills/spec-from-code/SKILL.md` (the conversion flow of the `Spec` phase: an operator drafts a node's `spec` files and its `oracle` from existing code; outside orchestration, issue #680)
- `Spec interface draft`: `skills/spec-interface-draft/SKILL.md` (an operator aid of the `Spec` phase: drafts the published surface (§5's published `operation_id` list and §5.1) of a `component` or `problem` from the rest of its `spec` and its direct dependencies, or assesses it after a change, into the working tree for the operator to review and commit; outside orchestration, issue #816)
- `Workflow timing & token audit`: `skills/workflow-timing-audit/SKILL.md` (Claude Code-only post-run diagnostic; breaks an orchestration down into per-leaf elapsed time and output tokens via `phase_state_log.jsonl` + the per-leaf session transcripts, collapsing the transcript multiple-counting traps; across runs, `scripts/attempt_cost_report.py` splits leaf cost into first launches and retries per `step.substep` over a chosen node set, the granularity the SKILL's §"Comparing cost across runs" requires for a cost comparison (it reads provider-neutral `agent_runs.jsonl` rows; only its warm-resume correction is specific to the claude CLI envelope); read-only, does not modify any artifact)
- `Workflow escalate (failure diagnostician)`: **no `SKILL`**. The one-shot escalate LLM the conductor consults when the deterministic decision tables cannot classify a phase failure — it emits a routing directive deciding rollback distance, severity `minor|major|critical`, and reuse-vs-discard of existing artifacts. Its persona, directive schema and decision criteria are the static body of its launch template — `tools/prompt_templates/workshop_escalate_diagnose.txt` since issue #534 PR-J4-a, when it became a reading `workshop leaf`, the pure `pure_escalate_diagnose.txt` before it (deleted with the pure path in PR-J4-b) — which is the canonical source and is hashed by the prompt-contract drift guards. There was a `skills/workflow-escalate/SKILL.md`, read host-side and rendered into the prompt; issue #169 moved the diagnostician onto the pure transport, where the template is what a leaf receives, and deleted the `SKILL` rather than leave a twin of the same text.

## Operations Rules
1. When handling multiple phases in one piece of work, switch the corresponding `SKILL` per phase.
2. When `verify` fails, go back to the `generate` that produced the artifact, and re-verify after regeneration.
3. Record the loop state and the failure reason in the metadata of the relevant phase.
4. When the `SKILL` definition is changed, update this correspondence table in the same change.
5. When changing a workflow contract, first update `docs/workflow/WORKFLOW_CORE.md` or the relevant `docs/workflow/phases/phase_*.md`, and update `SKILL.md` following that change.
6. Write a change to the workflow common norms into `docs/workflow/WORKFLOW_CORE.md`, a change to each `phase`'s detailed contract into `docs/workflow/phases/`, a change to the hierarchical execution contract into `ORCHESTRATION.md`, and a change to the phase procedure into the corresponding `SKILL.md`.
7. Do not restate the rule body in `AGENT_SKILLS.md`; write the reference target and the responsibility decision.

## Decision Criteria
- The `SKILL` path used in the target phase can be explained.
- The generated artifacts and judgment artifacts match the contract of the corresponding `SKILL`.
- The phase choice for the same input is consistent across agents.
- The reference target for the workflow common norms, the hierarchical execution contract, and the phase procedure is uniquely determined.
- The same rule is not duplicated/restated across `docs/workflow/WORKFLOW_CORE.md` or `docs/workflow/phases/`, `ORCHESTRATION.md`, and `SKILL.md`.

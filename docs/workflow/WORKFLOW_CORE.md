# Overall workflow common contract: Spec -> Compile -> TestContract -> Generate -> SourceReview -> Build -> Validate

This document defines the workflow's phase sequence, inter-phase input/output contract, and workflow common norms. For terms, refer to `GLOSSARY.md`.

## Purpose
- Define the workflow as the 7 phases `Spec -> Compile -> TestContract -> Generate -> SourceReview -> Build -> Validate`.
- The phase boundary is cut by **the hierarchy of observable primary producers**. Each phase produces exactly one kind of primary artifact.
- The execution order between `node` is determined from the `spec` dependency declarations, and within each `node` execution proceeds in the order `Compile -> TestContract -> Generate -> SourceReview -> Build -> Validate`.
- Uniquely define each phase's `execution input`, `verification input`, and `output`.
- Limit the parallel execution of independent `node` to cases with an explicit instruction (`tools/run_workflow.py --jobs N`, N > 1; rule 36); by default execute sequentially.

## Scope
- Workflow execution in `spec`-origin mode and `resolved`-origin mode
- `Compile` / `TestContract` / `Generate` / `SourceReview` / `Build` / `Validate`
- Per-`node` workflow, dependency `DAG` expansion, artifacts under `workspace/`

## Document responsibility
- This document (`WORKFLOW_CORE.md`) defines, as the canonical source, the workflow common invariants, phase sequence, per-`phase` I/O contract list, artifact layout rules, and completion criteria. The detailed contract of each `phase` uses the files under [phases/](phases/) as the canonical source.
- `ORCHESTRATION.md` defines the workflow's orchestration conventions — how the conductor launches each leaf and records it — as the canonical source.
- `SPEC.md` defines the overall policy, `spec` management requirements, and registry requirements as the canonical source.
- The core phases have no `SKILL.md`: a leaf reads none, and its whole contract is the launch prompt the host renders (`docs/AGENT_SKILLS.md`). The retry procedure and on-failure operations of each phase are canonical in its file under [phases/](phases/) and in `ORCHESTRATION.md`.
- The optional flows are not included in the core workflow. `docs/TUNING_WORKFLOW.md` is canonical for `Tune`. The contract of `Promote` is reserved and not yet designed; `docs/design/simplification_program.md` §Premise statements records that both are required.

## term rules
- `phase` refers to the logical unit that composes the workflow, including `Spec` / `Compile` / `TestContract` / `Generate` / `SourceReview` / `Build` / `Validate`.
- `step` is treated as the orchestration-level execution unit corresponding to one phase.
- `substep` refers to a lower execution unit decomposed from a `step`.
  - `Compile` is a single deterministic step the conductor runs in-process (no leaf, no substep): it composes the node's `interface.yaml` from the spec (`phases/phase_01_compile.md`).
  - `TestContract` has the 3 substeps `generate`, `static`, and `verify` — `static` is a deterministic conductor-run substep (no leaf) between `generate` and `verify` that runs `validate_pipeline_semantics --stage test_contract`; a `static` finding warm-resumes `generate`, so the LLM `verify` is reached only on a deterministically-clean IR and is a pure spec-cross-reference semantic pass. A repair turn of `Generate.generate` that disputes a failed test launches the test reviewer `TestContract.dispute` from inside `Generate`.
  - `Generate` has the 2 substeps `generate` and `gate` — `gate` is a deterministic conductor-run substep (no leaf) after `generate` that runs two checks: a syntax check (the build-runtime `run_syntax_check` compiler front-end gate, the target language's mandatory syntax-only stage) and a static check (`validate_pipeline_semantics --stage post_generate`, run only when the syntax check passes); a syntax or static finding in the node's own source warm-resumes `generate` (a syntax finding the staged dependency closure causes instead fails closed — the leaf cannot write it), so `SourceReview` is reached only on a deterministically-clean source.
  - `SourceReview` has the 1 substep `verify`, an LLM leaf that reviews the certified source against `controlled_spec.md` and `tests.md`; a finding that carries a test launches the test reviewer `SourceReview.confirm` from inside it (`phases/phase_02_source_review.md`).
  - `Validate` has the 3 substeps `execute` / `private_verify` / `post_judge`, all deterministic and conductor-run; no LLM leaf runs in the phase ([issue #724](https://github.com/seiya/spec2science/issues/724) deleted the LLM `judge` substep and the `pre_judge` substep; [issue #788](https://github.com/seiya/spec2science/issues/788) §2 added `private_verify`, which scores the certified source on the node's private verification suite when it declares one, `phases/phase_04_validate.md` §4-3). The dependency-DAG readiness check runs in the conductor before any substep (a not-yet-built+validated `dependency_graph.json` sidecar's `all_nodes` closure fails the phase `fail_closed` before `execute` runs, `validate_pre_judge_dag_incomplete`), and the `post_judge` substep runs the `--stage pre_judge` validator after `execute` and `private_verify` pass — answering its two dedicated exit codes (3 `static_frontend_unavailable`, 6 `device_kernels_absent`; 4, a stale certified IR, went in issue #643 PR-5, and 5, a host-authored file, in issue #816 W-6) as `fail_closed` BEFORE classifying any violation — and records the verdict + a severity `disposition` in `post_judge_meta.json`. (Naming: `pre_judge` is the validator STAGE, "before pass-certification", which the `post_judge` substep runs; no substep carries that name. `phases/phase_04_validate.md` §substep structure lists every name kept from the deleted judge.) An orchestration-record/DAG **integrity** violation, or one in a host-authored run-node artifact, is a non-physics integrity blocker terminalized `fail_closed`; an **unknown** violation routes to the unified escalate LLM in prod (fail_closed in dev) — G5.
  - `Build` is a single step that has no standard substep.
- `stage` is used only as existing field names such as `generated_by_stage` and `<stage>_meta.json`. It must not be used as a synonym for `phase` or `step` in the body text.

## Workflow overview
### phase sequence
0. `Spec` (manual): create `controlled_spec.md`, `tests.md`, and `deps.yaml`, and optionally the node's `oracle` (`docs/SPEC.md` requirement 17). From existing code they may be drafted by the conversion flow, an operator `SKILL` outside orchestration (`skills/spec-from-code`); the published surface (§5's published `operation_id` list and §5.1) may be drafted from the rest of the `spec` by another (`skills/spec-interface-draft`).
1. `Compile`: compose the node's **interface** (`interface.yaml`: identity, dependencies and their operations, published surface) from the `spec` and the resolved dependencies. No `LLM`.
2. `TestContract`: derive the cases, the drive and the I/O contract from the natural-language specification; the host merges them with the interface into a **single structural IR** (`spec.ir.yaml`).
3. `Generate`: take the `Controlled Spec` and the node's interface as input and generate the source of `model` and `runner` (the producer reads neither the test contract nor `tests.md`, except on an `infrastructure` node, whose self-test runs the IR's cases; [issue #816](https://github.com/seiya/spec2science/issues/816) W-2c). (On an M3c physics node — a non-`infrastructure` node whose target toolchain the host renders a runner for; the runner is glue over the target's harness — the leaf authors `model` alone (the file name is the language's `bundle_facts`; for `fortran`, [BUNDLE_BINDING.md](../backends/language/fortran/BUNDLE_BINDING.md) §1) and the `runner` is host-rendered by the conductor as the node's driver; see phase_02 §2-1.)
4. `SourceReview`: review the generated source against the `Controlled Spec` and `tests.md`; a finding the test contract's captures can show may carry a test, which joins the contract as a `contract revision`.
5. `Build`: deterministically turn the generated source into a binary with a standard build tool.
6. `Validate`: run the binary, evaluate the IR's predicates over the captures, and finalize the `verdict`.

### primary deliverable
| phase | primary deliverable | nature |
|-------|---------------------|------|
| Spec | `controlled_spec.md` / `tests.md` / `deps.yaml` | natural language (manual) |
| Compile | `interface.yaml` | structured (deterministic) |
| TestContract | `spec.ir.yaml` | structured (LLM) |
| Generate | code under `source/<source_id>/` | source (LLM) |
| SourceReview | `review/<review_id>/source_review.json` | judgment (LLM) |
| Build | `binary/<binary_id>/bin/` | binary (deterministic) |
| Validate | `verdict.json` / `aggregate_verdict.json` | judgment (execution, deterministic) |

## Workflow common invariants
1. Forbid `dummy` output for the purpose of passing `tests` or advancing the workflow.
2. Generate `perf.json` and the captures only as the execution result of the target `runner`. Forbid hand-writing, fixed-value embedding, and external post-editing.
3. `verdict.json` and `aggregate_verdict.json` must be derived from `tests.md` and the execution artifacts of the same `run_id`.
4. When a phase input is insufficient, stop the relevant phase with `fail`, and forbid guessed completion.
5. On a phase failure, an artifact file must not be artificially generated for the purpose of satisfying a downstream phase's start condition.
6. Without an explicit specification, forbid referencing the content of existing workflow output (past `interface_id` / `ir_id` / `pipeline_id` / `source_id` / `binary_id` / `run_id`). The one exception is an artifact this `node` has `certified` (`docs/GLOSSARY.md`): the host adopts it, hands its ids to the phases that follow, and does not re-derive it. Whether it is adopted is the host's decision (`check-phase-certified`) and never a leaf's. A second, explicit exception: the review of a repair a record asked for is seeded the failures recorded along its repair chain and the diff from the source each was recorded on to the repair, all composed by the host (`repair_notice.md`, `docs/workflow/phases/phase_02_source_review.md` §The review of a repair).
7. Even when past artifacts exist under `workspace/`, forbid viewing their content and referencing them as input.
8. Workflow execution uses, as input, only the repository-managed `spec` canonical source and the preceding artifacts generated in the relevant trial.
9. Do not extract and complete a requirement, judgment rule, or input/output contract not defined in `docs/`, `spec/`, or the relevant trial's artifacts from the implementation under `tools/`, verification scripts, test code, or validator code.
10. Workflow execution must execute each LLM phase (`TestContract` / `Generate` / `SourceReview`) with the `LLM`. `Compile` is a deterministic process the conductor runs in its own process, and so is `Validate` (no LLM substep since [issue #724](https://github.com/seiya/spec2science/issues/724)). `Build` is a deterministic process and is executed by the conductor's in-process call to the build-runtime library's `compile_project` (`docs/BUILD_RUNTIME.md`).
11. For workflow execution, a script that proxies multiple phases at once must not be newly generated or executed. Phase execution allows only the conductor launching each leaf (`docs/ORCHESTRATION.md`).
12. The storage root for workflow artifacts allows only `workspace/`. If `workspace/` does not exist, create it directly under the Project root (`docs/GLOSSARY.md` §14).
13. During workflow execution, the artifacts under `workspace/ir` and `workspace/pipelines` of the target `DAG` must not be deleted.
14. `quality check` uses the comparison of each execution shape's host verdict over its own captures as the canonical source, and must not finalize pass/fail by `stdout` diff alone.
15. The artifact reference paths of `lineage.json` and `trial_meta.json` must be recorded relative to `workspace/`.
16. `trial_meta.json` records `generated_by_stage`, `source_source_id`, `source_binary_id`, `source_command_ref`, and `source_artifact_hash` (`run_id` is canonically encoded by the `runs/<run_id>/` directory path itself where the trial_meta is placed, and a separate `source_run_id` field is not recorded — because it is self-referential / circular). Each entry of `source_command_ref` declares a `tool_name` (`run_program` or `run_quality_checks`) and names the build-runtime `command_log` record of that tool; the `run_program` entry is the binary's run. `source_source_id` names the certified `Generate` output the run was built from, and `source_binary_id` the `<pipeline>/binary/<source_binary_id>/bin/` whose executable `run_program` ran. The conductor writes the file (`Conductor._execute_inproc`), so these hold by construction: no gate re-checks them since [issue #643](https://github.com/seiya/spec2science/issues/643) PR-4. The `post_execute` validator still reads the file for what it judges: `source_source_id`, which scopes the source checks (a missing or path-like one, or one naming no `source/<id>/src/`, fails the run), and, on a target whose parallel backend traces the device, `kernel_trace`, which must name the trace summary and a successful `run_program` record of the summary command in the node's command log. Whether the `run_quality_checks` re-run exited 0 is the conductor's decision (`Conductor._author_quality_check`); no gate reads that entry since [issue #674](https://github.com/seiya/spec2science/issues/674). A dependency's `source_binary_id` is read where the closure check asks whether that dependency's own pipeline was validated, and the file's presence is what marks a run directory as an execution to check.
17. Across different `pipeline_id`, the artifact body must not be reused by changing only the `id`-family metadata. When detected, treat it as `copy_based_artifact_reuse` and mark it `invalid`.
18. A violation of these norms is a workflow specification violation, and marks the relevant `pipeline` `invalid`.
19. All phases of the core workflow must not write outside of `workspace/`. The exception for the optional flow (`Promote`) is reserved by the `promote` branch of the output-path check `_allowed_output_paths_for_launch` in `tools/orchestration_runtime.py` and is defined with that flow when it is designed (`docs/design/simplification_program.md` §Premise statements).
20. Rule 19 is held by the launch shape, not detected after the fact: a `workshop leaf` writes only its `work tree`, which lies outside the checkout and is not an artifact, and a CLI leaf's sandbox binds nothing under the checkout but its own two scratch roots under `workspace/` (`docs/ORCHESTRATION.md` §workshop leaf); and the host writes every artifact, from the tree's `snapshot`. No phase captures a write baseline and no diff is taken (`docs/ORCHESTRATION.md` §baseline diff contract on re-submission; the repository-wide baseline went with issue #445).
21. (Retired with rule 20's diff, issue #445; the number is kept so later rules keep theirs.)
22. When `python` execution is used in the workflow path, a setting in which `__pycache__` is not generated outside of `workspace/` is required. Use `PYTHONDONTWRITEBYTECODE=1` or a `PYTHONPYCACHEPREFIX` under `workspace/` (`tools/run_workflow.py` redirects the host's own cache to `workspace/.pycache`).
23. (Retired with rule 20's diff, issue #445.)
24. (Retired with rule 20's diff, issue #445.)
25. The workflow's hierarchical execution contract, and the requirements of `preflight`, `agent_runs.jsonl`, `agent_graph.json`, and `step_result.json` must be applied using `ORCHESTRATION.md` as the canonical source.
26. The canonical entrypoint for starting the workflow is `python3 tools/run_workflow.py <spec_ref> <until_phase> --target <target_id> [--llm-config <path>]`. `<until_phase>` specifies one of `compile` / `test_contract` / `generate` / `source_review` / `build` / `validate`; `--target` names the target profile (`spec/targets/<target_id>.yaml`), required while more than one is declared; `--llm-config` selects the LLM of each phase / `substep` from a configuration file (default `./llm.yaml`, created by copying a sample from `docs/examples/`), and a `codex_cli` entry additionally requires an explicit `model:`. The configuration file is the only thing that says what a leaf launches.
27. When `preflight` is `fail`, the conductor must not launch a leaf. The workflow must stop with `fail`.
28. `preflight.json` must not be manually edited or post-edited to make it `pass`.
29. Just before launching a leaf, confirm its launchability on its backend's required capability checks, re-running the execution platform's live check unless one succeeded within the preflight TTL (canonical: `docs/ORCHESTRATION.md` §preflight and launch control; the TTL is §Operations Rules item 37).
30. The phase artifacts of `workspace/ir/` and `workspace/pipelines/` are authored by the conductor's own process, inside a recorded phase (`docs/ORCHESTRATION.md` §phase artifact authorship). Until Z4 ([issue #171](https://github.com/seiya/spec2science/issues/171)) the author was the child leaf, bounded by a capability's `write_roots`; a leaf holds no write authority over an artifact now (a `workshop leaf` writes its `work tree` alone, rule 20).
31. The requirement definition for the output format, input/output contract, and judgment conditions must reference only `controlled_spec.md`, `tests.md`, `deps.yaml`, `spec.ir.yaml`, and `docs/` canonical-source documents.
32. The verification python scripts, quality-check implementations, and verify implementations under `tools/` are treated as input dedicated to validity confirmation, and must not be referenced as input for the requirement definition or output-format definition.
33. When a requirement definition is insufficient, forbid back-deriving completion from the verification implementation, and stop the relevant phase with `fail`.
34. The preset-compatible quality path needed for `quality check` execution must be established by the official output of `Generate` and the build tree of `Build` alone. Forbid the operation of having a downstream phase additionally generate test source, harness, auxiliary scripts, or a temporary build control file under `workspace/` to establish it.
35. The `quality check` execution method must be consistent with the target profile's `toolchain.language` and `toolchain.build_system`. With `toolchain.build_system=make` and a compiled `toolchain.language` (its language backend declares `COMPILED`, `registry.is_compiled_language`), use `make_test` or `make_check`, and forbid substitution by `pytest`.
36. Even for `node` that are independent in terms of dependencies, the workflow must execute sequentially unless an explicit parallel-execution instruction exists. The one such instruction is `tools/run_workflow.py --with-deps --jobs N` with N > 1 ([issue #250](https://github.com/seiya/spec2science/issues/250) Z5 PR-3): the driver then runs up to N dependency `node` whose own dependencies are all ready at once, each as a child driver process with one orchestration per `node` as before, and the target after every member; the default `--jobs 1` is the sequential execution this rule requires. `docs/ORCHESTRATION.md` rule 28 carries the failure policy and the member semantics.

## Common conventions
### `LLM`-using phases
- Apply the "Handling of the `LLM` (overall principles)" of `SPEC.md` to all phases that use the `LLM`.
- An `LLM`-using phase produces each phase's `<stage>_meta.json` (`ir_meta.json` for `TestContract`, `source_meta.json` for `Generate`, `review_meta.json` for `SourceReview`, `validate_meta.json` for `Validate`) as a required output.
- The common required keys of `<stage>_meta.json` are `attempt_count`, `verification_status`, `last_fail_reason`, `debug_mode`, and `context_isolated`.
- The value types are fixed: `attempt_count` is an integer, `verification_status` is a non-empty string, `last_fail_reason` is a **single plain string or `null`** (never an object or an array — fold multiple findings into one string; for a `verify substep` the host folds the verdict's reason and every `findings[].summary`), and `debug_mode` / `context_isolated` are booleans. For `ir_meta.json` / `source_meta.json`, which the host authors from a leaf's returned document, this is gate-enforced: a type violation fails the phase. `validate_meta.json` is host-authored (`Validate` derived artifacts) and is not leaf-writable.
- When `context_isolated=false`, `constraint_reason` is required (a non-empty string).
- `ir_meta.json` requires only the common keys above.
- `source_meta.json` requires the common keys above.
- `review_meta.json` requires the common keys above and `source_id`.
- `validate_meta.json` requires the common keys above; its `attempt_count` is `1`, because a run node directory belongs to one attempt of the phase.
- With `debug_mode=false`, do not save failed-attempt artifacts. When saved with `debug_mode=true`, record the saved count and storage location in metadata.
- The execution mode at workflow start is specified by `--mode` of `tools/run_workflow.py`, with a default of `dev`.
- A `verify substep` finding is **not tolerated** — it sets `verification_status=fail` regardless of severity, and the conductor routes by `issue_severity`: `minor` → a **warm (reuse) repair** (re-run the producer of the artifact under review — `TestContract.generate`, or `Generate.generate` for a `SourceReview` finding — resuming its session, to fix the reported findings; a `SourceReview` finding reaches `Generate` through the review's own record, read at `Generate`'s turn, and revokes nothing — `phases/phase_02_source_review.md` §On-failure behavior); `major` / `critical` → `dev`: `fail_closed` (fast operator feedback) / `prod`: `escalate` (the diagnostician decides reuse/restart/reopen/fail_closed; which findings the repair carries is still chosen by the verify failure, never by the directive's wording — `docs/ORCHESTRATION.md` states when they reach the producer). A `minor` finding is never left unaddressed (no "continue/pass with a minor note"). A `SourceReview.verify` finding that carries a test is not left unaddressed either: the review passes only when the source-blind test reviewer `SourceReview.confirm` admits every such test, and the source is then held to the tests in `Validate` through the `contract revision` that holds them; tests still refused after the reviewer's revisions make the review a `fail` `minor` (`phases/phase_02_source_review.md` §Tests a review proposes). Which value a finding takes is defined by the phase contract (`TestContract.verify`: `docs/workflow/phases/phase_01_test_contract_verify.md` §1-2 §Severity of a finding; `SourceReview.verify`: `docs/workflow/phases/phase_02_source_review.md` §2-2 §Severity of a finding).
- When the workflow `fail` in `dev` mode, it must generate `workspace/orchestrations/<orchestration_id>/failure_analysis.json` and record the failure reason, the related `agent_run`, the related `step_result`, and an auxiliary log summary.

### Agent hierarchical execution
- Apply `ORCHESTRATION.md` for the workflow's hierarchical execution contract, parent-child relationships, launch order, stop conditions, and execution-record format.
- This document, as the canonical source for the phase contract the conductor passes to each leaf, defines each phase's `execution input`, `verification input`, and `output`.

### artifact layout rules
#### Root structure
The storage location for workflow artifacts uses `workspace/` as the canonical source, and requires the following structure.

```text
workspace/
  orchestrations/
    <orchestration_id>/
      orchestration_meta.json
      preflight.json
      phase_state.json
      phase_state_log.jsonl
      agent_graph.json
      agent_runs.jsonl
      launches/                          # excerpt; the full inventory is docs/WORKSPACE_LAYOUT.md
        <agent_run_id>.request.input.json
        <agent_run_id>.request.json
        <agent_run_id>.response.json
        <agent_run_id>.prompt.txt
        <agent_run_id>.reply.txt
        <agent_run_id>.agent_run.input.json
      agents/
        <agent_run_id>/
          dialogs/
            agent.result.json
            agent.summary.txt
      violations/
      steps/
        <node_key_safe>/
          <step>/
            <agent_run_id>/
              step_result.json
  interface/
    <node_key_safe>/
      <interface_id>/
        interface.yaml
        dependency_graph.json
        dependency_surface.json
        interface_meta.json
  ir/
    <node_key_safe>/
      <ir_id>/
        spec.ir.yaml
        ir_meta.json
  pipelines/
    <node_key_safe>/
      <pipeline_id>/
        lineage.json
        source/
          <source_id>/
            src/
            source_meta.json
            attempts/  # optional: only when debug_mode=true
        review/
          <review_id>/
            source_review.json
            review_meta.json
            verdict_meta.json
            confirm_meta.json  # only when a finding carried a test
        binary/
          <binary_id>/
            bin/
            binary_meta.json
        runs/
          <run_id>/
            <node_key_safe>/
              perf.json
              quality_check.json
              raw/
                state_snapshots/
                  # the directories of the target's output format (json shown; docs/backends/output_format/json/CAPTURE_LAYOUT.md)
                  initial/          # a host-rendered runner's capture before the first call, per case
                  history/          # a host-rendered runner's samples on a loop node (the variables due at each step)
                  restart_point/    # a host-rendered runner's restart points on a loop node
                  series/           # every case's series: per-step extrema on a loop node, no row elsewhere
              verdict.json
              aggregate_verdict.json
              summary.json
              trial_meta.json
              validate_meta.json
              stdout.log
              stderr.log
  index/
    ir_index.json
    pipeline_index.json
```

#### `ID` and invariants

##### `node_key` format
- `node_key` is of the form `<spec_kind>/<spec_id>@<spec_version>`.
  - `spec_kind`: the value of the `spec_kind` field of `deps.yaml` (e.g. `component`, `problem`, `infrastructure`; never `profile` — a `profile` is host-resolved and is not a `node`, issue #175)
  - `spec_id`: the value of the `spec_id` field of `deps.yaml`
  - `spec_version`: the value of the `spec_version` field of `controlled_spec.md`
- `node_key_safe` is the storage notation of `node_key`, of the form `<spec_kind>__<spec_id>__<spec_version>`.
  - Regex: `^[a-z][a-z0-9_]*__[a-z0-9][a-z0-9_]*__[0-9][0-9A-Za-z._-]*$`

##### `ID` naming rules
- `orchestration_id` is the `ID` that identifies one entire workflow.
- `interface_id` is the `ID` that identifies the `interface.yaml` per `node`. Same format and regex as `ir_id`.
- `ir_id` is the `ID` that identifies the `spec.ir.yaml` per `node`.
  - Format: `<slug>_<YYYYMMDD>_<seq3>`
  - `slug` is a short readable token derived from `spec_id` (hyphen-separated, alphanumeric).
  - Regex: `^[a-z0-9]+(?:-[a-z0-9]+)*_[0-9]{8}_[0-9]{3}$`
- `pipeline_id` is the `ID` that identifies one `Generate -> SourceReview -> Build -> Validate` series per `node`. Same format and regex as `ir_id`.
- `source_id` / `review_id` / `binary_id` / `run_id` are per-trial `ID` of each stage, with a recommended form of `<prefix>_<date>_<seq3>`. `prefix` uses `src` / `rev` / `bin` / `run`.
- The workflow runs independently each time, and must newly issue `interface_id` / `ir_id` / `pipeline_id` / `source_id` / `review_id` / `binary_id` / `run_id` each time.
- `agent_run_id` is the per-execution `ID` of a `step agent` / `substep agent` / `orchestration agent`, and `step` / `substep` require recording `parent_agent_run_id`.
- The `step` / `substep` roles of `agent_runs.jsonl` require recording `agent_backend`, `agent_model`, `context_id`, and `context_isolated`.
- The terminal-status rows (`pass` / `fail` / `blocked` / `timeout` / `cancel`) of `agent_runs.jsonl` require recording `finished_at`.
- The `context_id` of the `step` / `substep` roles must be unique within the `orchestration_id`.
- The judgment unit of `Validate` is `node_key`. When multiple `node_key` are handled under a `run_id`, per-`node_key` artifact separation is required.
- The `spec.ir.yaml` under an `ir_id` is `immutable`, and on update a new `ir_id` is issued.
- Under a `pipeline_id` is `append-only`, and overwriting an existing `run_id` is forbidden.

#### Origin modes
- `spec`-origin mode: resolve the dependency `DAG` from the `spec`, issue a new `interface_id` and `ir_id` per `node`, and start the `pipeline`.
- `ir`-origin mode: specify an existing `ir_id` and execute only from `Generate` onward.
- `lineage.json` requires recording `spec_ref`, `ir_ref`, each stage `id`, `dependency_ref`, `node_key`, and `direct_dependency_status`.
- The stage ids — `pipeline_id`, `source_id`, `binary_id`, `run_id` — must be recorded as **top-level keys** of `lineage.json` (not nested under a sub-object), and so must `review_ref`, the path of the review directory: a run may adopt a review of another pipeline. `pipeline_id` must be present and match the `<pipeline_id>` directory name (`<slug>_<YYYYMMDD>_<seq3>`) already at `Generate` time; the remaining stage ids are filled in as their phases run. The conductor writes `lineage.json` host-side at the start of each pipeline phase (`workflow_conductor._write_lineage`) from ids it holds; no gate re-checks its schema ([issue #643](https://github.com/seiya/spec2science/issues/643)).

#### Re-execution rules
- `Generate` may be run multiple times with the same `ir_id`. Each trial is a different `source_id`.
- `SourceReview` may be run multiple times with the same `source_id`. Each trial is a different `review_id`.
- `Build` may be run multiple times with the same `source_id`. Each trial is a different `binary_id`.
- `Validate` may be run multiple times with the same `binary_id`. Each trial is a different `run_id`: a Validate retry runs `execute`, `private_verify` and `post_judge` again under a new `run_id`, and does not overwrite the existing `runs/<run_id>/` directory. Because a second trial under the same `run_id` would overwrite `verdict.json` / `aggregate_verdict.json` / `summary.json` and lose the previous judgment basis, reusing the same `run_id` is forbidden. As a survival condition of the judgment basis, the `<pipeline_ref>/source/<source_source_id>/` directory that `trial_meta.json.source_source_id` points to and the `<pipeline_ref>/binary/<source_binary_id>/` directory that `trial_meta.json.source_binary_id` points to must not be deleted as long as a `run_id` that holds the relevant `trial_meta.json` exists (a dangling provenance chain leaves the run's evidence without the source and build that produced it).
- The start condition for `Build` is that the target `source_id`'s `source_meta.json` and the review of that source (`review_meta.json`) have `verification_status=pass`.
- A `Generate` with `debug_mode=false` must not generate `attempts/`.
- The `Validate` input is always the artifacts under the same `run_id`, and mixing with other `run_id` is forbidden.
- On each phase `fail`, forbid the after-the-fact generation of files for the purpose of satisfying a downstream phase's start condition.
- The re-submission strategy (`repair_strategy=reuse` / `restart`) and recording requirements for a phase that has `substep` are applied using `ORCHESTRATION.md` as the canonical source.

#### Reference rules
- When referencing a `step` / `substep` execution from the `orchestration`, use `orchestration_id + agent_run_id`, and do not track it by full-text search of the log body alone.
- The `step` completion judgment uses `workspace/orchestrations/<orchestration_id>/steps/<node_key_safe>/<step>/<agent_run_id>/step_result.json` as the canonical source.
- When referencing an `ir` from a `pipeline`, use `node_key_safe + ir_id`, and forbid a direct relative-file-path reference.
- The reproduction of `Validate` must be possible with `lineage.json` and `trial_meta.json` alone.
- `trial_meta.json` requires recording `runner_command`, `process_trace_ref`, and `raw_artifact_refs`.
- `index/ir_index.json` and `index/pipeline_index.json` are search-only, and must not be used as the canonical source for judgment logic.
- `aggregate_verdict.json` is always consistent with the `dependency` section of `spec.ir.yaml`, and forbids omission of the dependency set.

#### Dependency workflow coverage check
- The `all_nodes` set of the `dependency_graph.json` sidecar and the `node_key_safe` set of `workspace/ir/*/<ir_id>/` must match one-to-one.
- The `all_nodes` set of the `dependency_graph.json` sidecar and the `node_key` set of `workspace/pipelines/*/<target_id>/<pipeline_id>/lineage.json` must match one-to-one.
- When the code hash of `source/<source_id>/src/` generated under different `node_key` matches, except for a file explicitly stated as a common library, it must be marked `copy_based_artifact_reuse` and `invalid`.
- Before the completion declaration of a workflow execution, the `workspace/ir` / `workspace/pipelines` artifacts of the target dependency `DAG` must not be deleted.

## Per-phase input/output contract list
In this section, the input of each phase is described separately as `execution input` and `verification input`. When the two roles overlap, the same artifact may be listed in both.

### 0. Spec (manual)
- execution input: the requirements, physics requirements, and dependency-selection policy given outside the workflow
- verification input: none
- output: `spec/<spec_kind>/<domain>/<family>/<spec_id>/controlled_spec.md`, `spec/<spec_kind>/<domain>/<family>/<spec_id>/tests.md` (every `spec_kind` but `profile`), `spec/<spec_kind>/<domain>/<family>/<spec_id>/deps.yaml`, and optionally `spec/<spec_kind>/<domain>/<family>/<spec_id>/oracle/` (`docs/SPEC.md` requirement 17)

### 1-a. Compile
- execution input: `controlled_spec.md`, `deps.yaml`, `spec/registry/spec_catalog.yaml`, the `controlled_spec.md` of each direct dependency
- verification input: the same
- output: `interface.yaml`, `dependency_graph.json`, `dependency_surface.json`, `interface_meta.json`

### 1-b. TestContract
- execution input: `controlled_spec.md`, the `controlled_spec.md` of each adopted `profile`, `tests.md`, `deps.yaml`, `interface.yaml`, and the tests a source review added to the node's previous certified contract, when there are any (`phase_01_test_contract.md` §1-1)
- verification input: `controlled_spec.md`, the `controlled_spec.md` of each adopted `profile`, `tests.md`, `deps.yaml`, `interface.yaml`, the generated `spec.ir.yaml`
- output: `spec.ir.yaml`, `ir_meta.json`, and `carried_tests.yaml` and `carried.yaml` when tests a source review added are carried forward (`phase_01_test_contract.md` §1-1)

### 2-a. Generate
- execution input: `controlled_spec.md` (the algorithm) and `interface.yaml` (the calling interface); optionally the node's lowering specification for the target (`docs/TUNING_WORKFLOW.md` §5); on an `infrastructure` node also `spec.ir.yaml` (the cases and the I/O contract its self-test runs) and `tests.md`
- output: `source/<source_id>/src/`, `source_meta.json`, `gate_meta.json` (the single conductor-authored `Generate.gate` deliverable; see next bullets)
- The `TestContract.generate` / `TestContract.verify` leaves are `workshop leaf`s on EVERY node ([issue #534](https://github.com/seiya/spec2science/issues/534) PR-J4-b; `pure-function leaf`s from [issue #168](https://github.com/seiya/spec2science/issues/168) until then, whose producer was one call for the IR core and one per group of tests from [issue #526](https://github.com/seiya/spec2science/issues/526)): the host seeds this phase's `spec` documents and the phase contract into the leaf's `work tree` — the producer all four of its files, the reviewer two, `phase_01_test_contract_ir_schema.md` and `phase_01_test_contract_verify.md` (issue #750 PR-3) (no target: the IR is target-free since R4-a PR-3, issue #284). `TestContract.generate` writes the IR's `case` / `drive` / `io_contract` sections, or its `compile_fail.json` declaration, into its tree; the host assembles the `{ir, compile_fail}` document from the tree's `snapshot` and validates and writes it as `spec.ir.yaml` / `ir_meta.json`. `TestContract.verify` is a reading `workshop leaf` that writes its verify verdict as `verdict.json` in its tree, which the host checks and projects onto `ir_meta.json` (`docs/ORCHESTRATION.md` §workshop leaf). The per-attempt records are `test_contract_generate_meta.json` / `test_contract_verify_meta.json` beside them. There is no node-shape condition on this pair; the deterministic `TestContract.static` gate is unchanged and is still the only semantic gate of the phase. Canonical: `phases/phase_01_test_contract.md`.
- The `Generate.generate` / `SourceReview.verify` leaves run under the `pure` `generate-executor` — the only executor since `M-F` (legacy generate execution removed; `docs/GLOSSARY.md`). The value is recorded (always `pure`) in `orchestration_meta.json#invocation.generate_executor`, and a resume of a non-`pure` record is rejected fail-closed (`generate_executor_legacy_removed`). On any node with a `CodegenBundle` shape — `m3c`, or `harness` since issue #169 — `Generate.generate` is a `workshop leaf` whose `CodegenBundle` the host assembles from its tree's `snapshot` and then validates (`validate_bundle`) and writes (`docs/ORCHESTRATION.md` §workshop leaf), and `SourceReview.verify` is a reading `workshop leaf` writing a verify verdict as `verdict.json` in its tree, which the host projects onto `review_meta.json` (both `pure-function leaf`s, returning the bundle or the verdict as one document, until [issue #534](https://github.com/seiya/spec2science/issues/534) PR-J4-b); the source directory additionally holds `codegen_bundle.json` and `bundle_meta.json`. `pure` names the executor, not the leaf model. A residual node the producer cannot express (one with no `CodegenBundle` shape; the catalog holds none) fails closed (`node_has_no_bundle_shape`); until Z4 (issue #171) it ran the shared **agentic** leaves, which wrote the source and re-authored `source_meta.json` directly. The deterministic `Generate.gate` substep (its syntax / static checks) and the authoring rules below are identical either way. The default-shape producer is blind to the test contract and to `tests.md`: it tests its source with drivers and cases of its own, in its own shell, and the host runs no case before Build; the `harness` producer keeps the IR, `tests.md` and its self-test ([issue #816](https://github.com/seiya/spec2science/issues/816) W-2c). Canonical: `phases/phase_02_generate.md`, `phases/phase_02_source_review.md`.
- Before `Generate` completes, the conductor's deterministic `Generate.gate` substep runs two checkers in-process and writes ONE `source/<source_id>/gate_meta.json` (the freshness-gated deliverable, with a `checkers` object holding `syntax` / `static` sub-sections, a `failure_categories` list in canonical order `syntax_error` → static-family, and a composed `failure_excerpt`). The syntax check always runs: the build-runtime `run_syntax_check` compiler front-end gate (the target language's mandatory syntax-only stage, `bundle_facts.MANDATORY_SYNTAX_COMPILER`, with its `syntax_promotions`, over the node + staged dependency-closure sources; a language that declares no syntax stage is a transport `fail_closed`; optional `SPEC2SCIENCE_SYNTAX_COMPILERS` target-compiler stages are recorded `skipped` when their binary is not installed or their adapter reads another language); its `checkers.syntax` section records per-stage `compiler` / `status` / `command_id` / `command_log_ref`. The static check runs **only when the syntax check passes** (`validate_pipeline_semantics --stage post_generate` — the purely-static gates the verify leaf used to own); when skipped its section records `status="skipped"` / `skipped_reason="syntax_failed"`. A gate content failure (a compiler finding in the node's own source, or a static violation) warm-resumes `generate` with route reason `gate_<cat1>+<cat2>+...`; a failing syntax stage the deterministic attribution runs trace to an unviable invocation (a `toolchain.standard` the compiler driver rejects) or to the staged dependency closure raises a transport `fail_closed` naming what to fix (no `gate_meta.json` written), since the leaf authors neither. Otherwise the conductor writes `source_meta.json`, `Generate` completes, and `SourceReview.verify` runs as a pure LLM semantic pass that launches no validator gate. The leaf does not run `run_syntax_check` or these validators.
- With a build system whose control file carries the quality-check presets and a compiled `toolchain.language` (its language backend declares `COMPILED`, `registry.is_compiled_language`), the control file `Build` writes must define the test target the preset runs, so `Validate.execute` runs using only the `preset` of `run_quality_checks`. The target, and the recipe that satisfies it, are the build system's: for `make`, [CONTROL_FILE.md](../backends/build_system/make/CONTROL_FILE.md) §2.

### 2-b. SourceReview
- verification input: `controlled_spec.md`, `tests.md`, the target profile, `source/<source_id>/codegen_bundle.json`, the published operations of the direct dependencies, `spec.ir.yaml` (the model reviewer a summary of it); the model reviewer also the `case` and `io_contract` part of the IR schema, to write a test for a finding; the harness reviewer also the runner-output contract
- output: `review/<review_id>/source_review.json`, `review_meta.json`, `verdict_meta.json`, and `confirm_meta.json` when a finding carried a test; a `contract revision` of the test contract when the review's tests are admitted
- `Build` and `Validate` are certified only over a source whose review passed. A review is selected by its derivation key alone, from any pipeline of the node's target.

### 3. Build
- execution input: `source/<source_id>/src/`, `source/<source_id>/codegen_bundle.json`, `spec.ir.yaml` (the driver is rendered from it), the target profile (`spec/targets/<target_id>.yaml`)
- verification input: `spec.ir.yaml`, `source_meta.json`, `review_meta.json`
- output: `binary/<binary_id>/src/` (the build tree: the certified sources, with the driver and the control file the host writes), `binary/<binary_id>/bin/`, `binary_meta.json`, the `command_id` and `command_log_ref` of `compile_project`

### 4. Validate
- execution input: `binary/<binary_id>/bin/`, `spec.ir.yaml`, `tests.md`
- verification input: `spec.ir.yaml`, `source/<source_id>/`, the `raw/` / `perf.json` / `quality_check.json` under the same `run_id`, and the node's private verification suite `<spec_ref>/verification/` when it declares one (`private_verify`)
- output: `perf.json`, `quality_check.json`, `raw/`, `stdout.log`, `stderr.log`, `verdict.json`, `private_verify.json`, `aggregate_verdict.json`, `summary.json`, `trial_meta.json`, `validate_meta.json`, `post_judge_meta.json`, the `command_id` and `command_log_ref` of `run_program`
- `Validate` has the `execute`, `private_verify` and `post_judge` substeps. The dependency-DAG readiness check runs before any substep; the `execute` substep calls the build-runtime library's `run_program` in-process to generate execution evidence and authors the per-test `verdict.json` from the IR's predicates over the captures; the deterministic `private_verify` substep scores the certified source on the node's private verification suite when it declares one (`private_verify.json`); the deterministic `post_judge` substep derives the aggregate artifacts, runs the `--stage pre_judge` gate and classifies violation severity.

## Phase details (reference)

In this section, `TestContract` / `Generate` / `SourceReview` / `Validate` are described as phases that have substeps, and `Compile` and `Build` are each described as a single step.

The contract details per phase use the files under [phases/](phases/) as the canonical source.

| phase | file | substep |
|-------|----------|---------|
| 0 Spec (manual) | [phases/phase_00_spec.md](phases/phase_00_spec.md) | - |
| 1-a Compile | [phases/phase_01_compile.md](phases/phase_01_compile.md) | - |
| 1-b TestContract | [phases/phase_01_test_contract.md](phases/phase_01_test_contract.md), with its parts [the IR schema](phases/phase_01_test_contract_ir_schema.md), [the gates](phases/phase_01_test_contract_gates.md) and [the reviewer's part](phases/phase_01_test_contract_verify.md) | generate / static / verify |
| 2-a Generate | [phases/phase_02_generate.md](phases/phase_02_generate.md) | generate / gate |
| 2-b SourceReview | [phases/phase_02_source_review.md](phases/phase_02_source_review.md) | verify |
| 3 Build | [phases/phase_03_build.md](phases/phase_03_build.md) | - |
| 4 Validate | [phases/phase_04_validate.md](phases/phase_04_validate.md) | execute / private_verify / post_judge |

## Agent reference scope

- `skill_must_read_refs` is declared EMPTY on every launch. It was the forced-reading list a child `step agent` / `substep agent` was assembled for (`build_skill_must_read_refs`, deleted), and the field survives only as the explicit empty a leaf's launch request declares, which the launch validator checks.
- A leaf reads no repository document. Every LLM substep, the `escalate` diagnostician included, is a `workshop leaf` ([issue #534](https://github.com/seiya/spec2science/issues/534) PR-J4-b), which reads the documents that substep needs as `seed` files the host placed in its `work tree`, and nothing outside that tree (`docs/ORCHESTRATION.md` §workshop leaf). (From Z4, [issue #171](https://github.com/seiya/spec2science/issues/171), until PR-J4-b the default was a `pure-function leaf`, whose launch prompt inlined those documents.) `docs/AGENT_CONTRACT.md` was the single common leaf must-read and is deleted with the transport that delivered it — the leaf-actionable invariants it carried are the subset of this document's §"Workflow common invariants", and the `<stage>_meta.json` key rules are §"Stage meta keys" above. **This document (`WORKFLOW_CORE.md`) and `docs/ORCHESTRATION.md` are orchestration/operator canonical**, as they were.
- No phase doc is force-read either. `phase_01_test_contract.md` was the one exception — `phase_01`'s IR schema, force-read by a test_contract leaf — and it now reaches the test_contract leaves the way every other document does: handed by the host as `seed` files of the leaf's tree, whole. Since issue #750 PR-3 it is one of the four files of the phase contract; the producer is seeded all four (`phase_contract_document`, `ir_schema_document`, `test_contract_gates_document`, `test_contract_verify_contract_document`), the reviewer the schema and its own part (`Conductor._build_leaf_test_contract_context` / `_build_leaf_test_contract_verify_context`).

## Completion criteria
- The workflow completion condition is that `orchestration_meta.json`, `agent_graph.json`, and `agent_runs.jsonl` exist under the target workflow's `orchestration_id`.
- The workflow completion condition is that, for the `all_nodes` set of the `dependency_graph.json` sidecar, `workspace/interface/<node_key_safe>/<interface_id>/`, `workspace/ir/<node_key_safe>/<ir_id>/` and `workspace/pipelines/<node_key_safe>/<target_id>/<pipeline_id>/` exist, and the `node_key` and `dependency_ref` of `lineage.json` match.
- The workflow completion declaration is permitted only when the `dependency workflow` coverage check, the `trial_meta` integrity check, and the non-detection of `copy_based_artifact_reuse` are simultaneously satisfied.
- The workflow completion declaration is permitted only when, simultaneously, there is no embedding of a dependency `node` implementation in the `src/` of an upper `node`.
- The conductor runs `python3 tools/validate_pipeline_semantics.py` once per gate, each time with an explicit `--stage` (`ORCHESTRATION.md`). `CI` runs the test suite and does not run the validators.

## Reference documents
- `ORCHESTRATION.md`
- `PERFORMANCE_DIAGNOSTICS.md`
- `SPEC.md`

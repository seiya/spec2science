# Overall workflow: Spec -> Compile -> TestContract -> Generate -> SourceReview -> Build -> Validate

The ultimate goal of the `workflow` is to generate executable code (`model` + `runner`) from the natural-language `Controlled Spec`, and to confirm via the execution result that it satisfies the behavior required by `tests`. For this goal, this workflow consists of the manual `Spec` and six phases after it, and each phase, as an **observable primary producer**, produces exactly one kind of primary artifact.

The contract body of the workflow is split and placed under `docs/workflow/`. This file is its entry point. For terms, refer to `GLOSSARY.md`.

## Phase order and primary artifacts

| # | phase | role | primary artifact |
|---|-------|------|----------|
| 0 | Spec | manual writing of the natural-language specification | `controlled_spec.md` / `tests.md` / `deps.yaml` |
| 1-a | Compile | specification → interface (deterministic) | `interface.yaml` |
| 1-b | TestContract | natural-language specification → structured IR | `spec.ir.yaml` |
| 2-a | Generate | Controlled Spec + interface → source code (the IR and `tests.md` on an `infrastructure` node only) | `source/<source_id>/` |
| 2-b | SourceReview | source → review verdict against `controlled_spec.md` and `tests.md` | `review/<review_id>/source_review.json` |
| 3 | Build | source → binary (deterministic) | `binary/<binary_id>/bin/` |
| 4 | Validate | execution + pass/fail judgment | `verdict.json` / `aggregate_verdict.json` |

The phase boundary is cut by **"the hierarchy of observable primary artifacts"**. The feedback direction on failure (e.g. Build failure → Generate re-run) is not a criterion for the phase boundary.

## Optional flows

Optimization (`Tune`) and promotion (`Promote`) are removed from the required path of the core workflow and treated as independent optional flows. The core workflow does not mix structural IR and implementation discretion; `Tune` has an external tuner explore the latter (`docs/TUNING_WORKFLOW.md`, [issue #926](https://github.com/seiya/spec2science/issues/926)). Both are required flows of the product. The design of `Promote` is not yet scheduled; its reserved contract, and the decision to keep it until it is designed, are recorded in `docs/design/simplification_program.md` §Premise statements.

## Common part (canonical source)

- [workflow/WORKFLOW_CORE.md](workflow/WORKFLOW_CORE.md): phase sequence, workflow common invariants, the per-`phase` I/O contract list, artifact layout rules, completion criteria, agent reference scope

## Phase contract details (canonical source)

- [workflow/phases/phase_00_spec.md](workflow/phases/phase_00_spec.md): 0 Spec (manual)
- [workflow/phases/phase_01_compile.md](workflow/phases/phase_01_compile.md): 1-a Compile
- [workflow/phases/phase_01_test_contract.md](workflow/phases/phase_01_test_contract.md): 1-b TestContract
  - [workflow/phases/phase_01_test_contract_ir_schema.md](workflow/phases/phase_01_test_contract_ir_schema.md): the `spec.ir.yaml` schema
  - [workflow/phases/phase_01_test_contract_gates.md](workflow/phases/phase_01_test_contract_gates.md): the `TestContract.static` gates
  - [workflow/phases/phase_01_test_contract_verify.md](workflow/phases/phase_01_test_contract_verify.md): `TestContract.verify` and the severity rubric
- [workflow/phases/phase_02_generate.md](workflow/phases/phase_02_generate.md): 2-a Generate
- [workflow/phases/phase_02_source_review.md](workflow/phases/phase_02_source_review.md): 2-b SourceReview
- [workflow/phases/phase_03_build.md](workflow/phases/phase_03_build.md): 3 Build
- [workflow/phases/phase_04_validate.md](workflow/phases/phase_04_validate.md): 4 Validate

## Cross-cutting conventions (canonical source)

- [ORCHESTRATION.md](ORCHESTRATION.md): agent hierarchical execution contract
- [SPEC.md](SPEC.md): overall policy, `spec` management requirements, registry requirements

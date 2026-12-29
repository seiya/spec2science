---
name: workflow-tune-generate
description: Use this when tuning a certified node for speed with an external LLM tuner (the optional flow `Tune`) — writing the tuner's configuration, exporting the package with `tools/tune.py export`, handing it over, and drafting the lowering specification from the source that came back. The check of that source is `workflow-tune-verify`.
---

# Workflow Tune Generate

## Purpose
Prepare a certified node for an external tuner, and turn what the tuner returns into a lowering specification. `docs/TUNING_WORKFLOW.md` is canonical for the flow; this file is the procedure of its steps 1, 2 and 4.

## Requirements
- The node is certified for the target at the local site. The tool refuses otherwise.
- Only the lowering of the node's own source is varied (`docs/TUNING_WORKFLOW.md` §The override-allowed boundary).
- The tuner runs where §6 of that document says.

## Operations Rules
1. Write `<spec_ref>/tuning/<target_id>.yaml` (§2 of that document). Take the names of the extents and inputs from the node's certified `spec.ir.yaml`, and the ranges of `compare.vary` from the inputs' admissible range in `controlled_spec.md`.
2. In the Project root, run `python3 ../tools/tune.py export <spec_ref> --target <target_id> --config <spec_ref>/tuning/<target_id>.yaml --out <new directory>` (the path to `tools/` is the framework's). When it refuses because the certified source does not finish a case, narrow the ranges of `compare.vary`. When the set it names draws nothing (`s0`, `bench`), the case cannot take that extent: change the extents of `bench.inputs`, and for `s0` the node is not covered (§4 Limits of that document).
3. In `<out>/BaseCode/`, run `python3 run.py test` and `python3 run.py bench` once before the hand-over. The source to change is still the certified one, so the comparison reports no disagreement and the speedup is 1 within the machine's noise.
4. Fill the last section of `<out>/requirement_definition.md` and hand `<out>` to whoever runs the tuner.
5. Check the returned source with `workflow-tune-verify`. Continue only when its status is `agree`.
6. Draft `<spec_ref>/tuning/<target_id>.md` (§5 of that document) from the certified source, the returned source and the tuner's log. State each change of layout, the part of the computation it applies to, and its measured effect. Leave out a change without a measured effect, and a form that `gate_findings` names.
7. Give the draft to the operator to edit and commit.

`Generate` does not read that file yet (`docs/TUNING_WORKFLOW.md` §Position); the regeneration waits for it.

## Decision Criteria
- The package's own `test` agrees on the unchanged source.
- Every statement of the draft is about lowering: none changes a result beyond the contract's cross-target tolerance.

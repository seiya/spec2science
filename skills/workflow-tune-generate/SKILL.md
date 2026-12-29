---
name: workflow-tune-generate
description: Use this when tuning a certified node for speed with an external LLM tuner (the optional flow `Tune`) — writing the tuner's configuration, exporting the package with `tools/tune.py export`, handing it over, drafting the lowering specification from the source that came back, and regenerating the node from it. The check of that source is `workflow-tune-verify`.
---

# Workflow Tune Generate

## Purpose
Prepare a certified node for an external tuner, and turn what the tuner returns into a lowering specification. `docs/TUNING_WORKFLOW.md` is canonical for the flow; this file is the procedure of its steps 1, 2, 4 and 5.

## Requirements
- The node is certified for the target at the local site. The tool refuses otherwise.
- Only the lowering of the node's own source is varied (`docs/TUNING_WORKFLOW.md` §The override-allowed boundary).
- The tuner runs where §6 of that document says.

## Operations Rules
1. Write `<spec_ref>/tuning/<target_id>.yaml` (§2 of that document). Take the names of the extents and inputs from the node's certified `spec.ir.yaml`, and the ranges of `compare.vary` from the inputs' admissible range in `controlled_spec.md`: every input the kernel's result depends on, not the positions of the initial state alone.
2. In the Project root, run `python3 ../tools/tune.py export <spec_ref> --target <target_id> --config <spec_ref>/tuning/<target_id>.yaml --out <new directory>` (the path to `tools/` is the framework's). When it refuses because the certified source does not finish a case, narrow the ranges of `compare.vary`. When the set it names draws nothing (`s0`, `bench`), the case cannot take that extent: change the extents of `bench.inputs`, and for `s0` the node is not covered (§4 Limits of that document).
3. In `<out>/BaseCode/`, run `python3 run.py test` and `python3 run.py bench` once before the hand-over. The source to change is still the certified one, so the comparison reports no disagreement and the speedup is 1 within the machine's noise.
4. Fill the last section of `<out>/requirement_definition.md` and hand `<out>` to whoever runs the tuner.
5. Check the returned source with `workflow-tune-verify`. Continue only when its status is `agree`.
6. Draft the lowering specification (§5 of that document), in a file outside the `spec` tree, from the certified source, the returned source and the tuner's log. State each change of layout, the part of the computation it applies to, and the effect the tuner's log gives for it, marked as the tuner's figure (`check` times the source as a whole; for the effect of one change by the host, run it on a source with that change alone). Leave out a form that `gate_findings` names.
7. Give the draft to the operator to edit and commit as `<spec_ref>/tuning/<target_id>.md`. Finish every `check` first: from then until step 8 has certified the node, `tools/tune.py` refuses it. Do not write or edit the file while a run of the node is live.
8. The operator regenerates the node: `python3 ../tools/run_workflow.py <spec_ref> validate --target <target_id>` in the Project root. The new text re-derives `Generate`, and what follows it when the bundle changes. Then go on with the closing check of `workflow-tune-verify`.

## Decision Criteria
- The package's own `test` agrees on the unchanged source.
- Every statement of the draft is about lowering: none changes a result beyond the contract's cross-target tolerance.

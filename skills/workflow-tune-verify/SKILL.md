---
name: workflow-tune-verify
description: Use this when checking a source an external tuner returned for a certified node, or the source `Generate` wrote from a lowering specification (the optional flow `Tune`) — running `tools/tune.py check`, reading its record, and deciding whether the flow goes on, repeats or stops.
---

# Workflow Tune Verify

## Purpose
Decide what a tuned source is worth from the host's own comparison and timing. `docs/TUNING_WORKFLOW.md` is canonical for the flow; this file is the procedure of its steps 3 and 6.

## Requirements
- Nothing the tuner reports is used as a result.
- The check runs on a machine with free cores: the record's `load_average` says whether the times can be read.

## Operations Rules
1. In the Project root, run `python3 ../tools/tune.py check <spec_ref> --target <target_id> --config <spec_ref>/tuning/<target_id>.yaml --variant <returned source>` (the path to `tools/` is the framework's).
2. Read the record it names (`docs/TUNING_WORKFLOW.md` §4):
   - `failed`: the source does not build or a run stopped. `error` holds the output. A stop in the bounds-checked build is an access outside an array.
   - `disagree`: each entry of `comparison.disagree` names the binary, the set and the case; `inputs` of the record holds the extents and the drawn inputs that set ran the case with. Of the cases that fail one criterion in one set, the first alone is named. An entry of `timing.disagree` names the timing case. Return the case with those inputs to the tuner: the check's sets are not the exported package's, although their names are the same. The source is not used further.
   - `agree`: read `timing` and `gate_findings`, and go on with step 4 of the flow (`workflow-tune-generate`).
3. For the closing check, the regenerated source is the certified one. Compare its time with the returned source's by running the same command with the returned source as `--variant`: a speedup above 1 is the shortfall of the regeneration. The same command with the source certified before (the file in `BaseCode/certified/` of the first export) gives the inverse of the gain.
4. When a shortfall remains, name the statements of the lowering specification the regenerated source did not follow, finish the checks of this round, edit the text, and repeat the regeneration, three rounds in all at most.
5. Record on the issue that tracks the tuning: the two times, the seeds, the record's path, and the shortfall that remains.

## Decision Criteria
- A decision to go on rests on a record whose `status` is `agree`.
- Speed decides whether to repeat, and never whether a source is certified.

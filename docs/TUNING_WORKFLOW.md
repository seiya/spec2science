# Tune: performance tuning with an external tuner (optional flow)

## Position
`Tune` is an **optional flow** separated from the core workflow (`Spec → Compile → TestContract → Generate → SourceReview → Build → Validate`). It starts from a node certified for one target and ends with the same node certified for the same target from a faster source. The search for the faster source is an external `LLM` tuner's; the host hands the tuner a package, judges what it returns, and certifies nothing outside the core workflow. The first tuner is [VibeCodeHPC](https://github.com/Katagiri-Hoshino-Lab/VibeCodeHPC). The minimal form is tracked in [issue #926](https://github.com/seiya/spec2science/issues/926).

State: steps 1, 3 and 6 of §1 are `tools/tune.py`, step 4 is a person's work with an `LLM` of their choice, and step 5 is the core workflow, whose `Generate` reads the lowering specification (§5). The flow has not been run: no external tuner has worked on a package, and no source has been generated from a lowering specification, so whether a generator given the text reaches the returned source's speed is not known.

## The override-allowed boundary (must read)

| fixed | what a tuner varies |
|---|---|
| `controlled_spec.md`: the equations, the discretization, the number of steps, the public interface (§5.1) | the lowering of the node's own source: loop structure and order, which parts run in parallel, blocking, fusion, vectorization, the layout and lifetime of work arrays, and the mapping of the work onto a device (what the plan's `accelerator_mapping` states) |
| `spec.ir.yaml` (every section) | |
| the target profile: `hardware.*` / `toolchain.*` / `parallel.backend` / `execution.*` / `harness`, and with it the compiler flags | |
| the sources of the node's dependencies | |

A change of algorithm belongs in `controlled_spec.md`. A build for other hardware or another compiler is another target profile and a run of the core workflow for it (`--target <target_id>`).

`execution.block_size`, the threads per block the host imposes on a run's kernel launches ([issue #512](https://github.com/seiya/spec2science/issues/512)), is the one field of the target profile a later form of `Tune` may override, and inlining across translation units is the one build option; the minimal form varies neither. A variant run with another block size is compared across every block size the profile names.

Performance is a recommendation at every step: it is recorded, and it is never a gate.

## 1. Flow

1. **Export** (host, no `LLM`). `tools/tune.py export` writes the package of §3 for one certified node and target.
2. **Tuning** (outside the workflow, the tuner's own cost). The tuner returns the one changed source file and a log of its changes.
3. **Check** (host, no `LLM`). `tools/tune.py check` compares the returned source with the certified one and times both (§4). Nothing the tuner reports is used as a result. A source that disagrees is not used further.
4. **Lowering specification.** An `LLM` drafts the text of §5 from the certified source, the returned source and the log. A person edits and commits it.
5. **Regeneration.** The core workflow, run for the node and target as usual, generates the node anew with that text as a recommendation, and certifies it as it certifies any source. A new or edited text moves the node's `generate` key, so no `--rederive` is needed. From the moment the file is written until that run has certified the node, the node is not certified for the target, and `tools/tune.py` refuses it. Removing the file brings back the source certified without it.
6. **Closing check** (host). The regenerated source is the certified one, and step 3 is run on two sources against it: the returned source, whose speedup is then what the regeneration did not reach, and the source certified before, whose speedup is the inverse of what the regeneration gained. When the regenerated source is slower than the returned one, it stays certified, the text is edited, and steps 5 and 6 are repeated, three rounds in all at most; the shortfall that remains is recorded.

The returned source is never imported as a `Generate` output: the next `Generate` of the node would lose it, and no specification would stand behind the certified code.

The operator's procedures are `skills/workflow-tune-generate` (steps 1, 2, 4 and 5) and `skills/workflow-tune-verify` (steps 3 and 6).

## 2. Configuration
`<spec_ref>/tuning/<target_id>.yaml`, written by a person and passed as `--config`, states which inputs the comparison varies and which case is timed. The module docstring of `tools/tune.py` is canonical for its keys. No phase reads it and no `derivation key` holds it. The configuration of `shallow_water2d_rusanov_p0_ssprk2` in the sample Project is the example.

- `compare.vary` names every input whose value changes what the kernel does beyond its size, physical constants and amplitudes included, over its admissible range. A source that hard-codes an input this list leaves out agrees, as does one that is wrong only at values it does not reach. A comparison at the contract's values alone misses a defect that shows only where, for example, a flow meets the topography ([issue #900](https://github.com/seiya/spec2science/issues/900)).
- `compare.set` shortens the runs and turns off the captures no predicate reads.
- `bench` is one configuration, long enough that its time repeats. Its case has no direction in which the state is uniform, because a source that branches on that is faster on that case alone. Its extents are larger than those compared and are no multiple of a block, because a path taken only on a large grid is judged there alone.

## 3. The package and the comparison
The package is `requirement_definition.md` and `BaseCode/`. `BaseCode/src/` holds the source to change, with the driver and the build control file `Build` wrote. The certified source, the dependencies' certified sources, the case files and the judging program are beside it, so the package runs without this repository. `python3 run.py test` compares, `python3 run.py bench` times.

- **Judgment.** The contract's own cross-target predicates, with the captures of the certified source as the comparand. An output no such predicate names is not compared. No threshold is introduced.
- **Cases.** The cases those predicates compare, one per physical setting, continuation cases excluded, at 32 consecutive extents in each direction, from 8 on. Every remainder by every factor up to 32 therefore occurs, and the comparison does not need the source's block size. The cases of one process go in pairs of the same extents, and the extents change from pair to pair: a work array kept between calls meets another size, and one filled once per size meets other inputs.
- **Inputs.** The first extents run the contract's own values, which hold the exact zeros and the points where a kernel branches. The others draw the inputs of `compare.vary`.
- **Execution shapes.** The processes take the certified shape of the target profile and those of its `execution.sweep` in turn, so a loop divided for one number of threads meets another.
- **Result.** A case in which the kernel reports failure through its result argument is a disagreement.
- **Bounds.** The source is also built with the target compiler's bounds checks and compared on the same cases.
- **Timing.** The two sources run in turn, and the median of the times the harness records is compared. The captures of each timed run are judged too: a source that stops early has no speed.

An export is refused when the certified kernel itself refuses one of the cases: two sources that both stop at once agree about nothing.

## 4. The check
`check` reads one file of the tuner's, the source. It writes a package of its own from the certified output, with drawn inputs that are not in the exported package, at the exported package's extents and at 32 larger ones chosen at random, and runs the comparison and the timing there. `--seed` repeats the cases of an earlier check.

The record is `<pipeline_ref>/tune/<trial_id>/tune_meta.json`, beside a copy of the source. Its `status` is `agree`, `disagree`, or `failed` for a source that does not build or run. `gate_findings` lists what the static half of `Generate.gate` reports on the source. It decides nothing about the source, and it is read before step 4: a form the gate refuses cannot be regenerated, so the lowering specification does not ask for it. `SourceReview` does not read the returned source; it reviews the regenerated one.

Limits:
- A defect common to both sources is not seen, nor is one in a refused input, at an extent below 8, in a remainder by a factor above 32, in an input `compare.vary` does not name, in an output no cross-target predicate names, in elements both sources leave unwritten, at a time after the end `compare.set` gives, in a call that does not start from the case's initial time (continuation cases are not compared), or a race that agrees on every run.
- A path taken only at extents above those compared (at most 87) is judged at the timing case alone: its extents, inputs and thread count.
- A node with fewer than three compared settings runs one size per process.
- A source that does not end is stopped by the operator, and leaves no record.
- One process at the local site; no external library in the closure; one source file per node.
- A node is covered when each compared case can take any extent. It is not when its interface fixes the extents, when a case gives an array as literal values, or when another input must follow the extent (`nx_total = nx + 2 ng`). Most `component` nodes of the sample Project are of the last two kinds; the sources of such a dependency stay fixed when a `problem` that calls it is tuned.

## 5. The lowering specification
`<spec_ref>/tuning/<target_id>.md`, one per node and target. It states how the computation is laid out: loop structure, which serial parts to thread, blocking, fusion, layout and lifetime of work arrays, with the effect the tuner measured for each, marked as the tuner's figure: the host times the source as a whole. It does not state the algorithm, expected values or test cases, and it contains no source text to copy.

It is a recommendation to the generator. When the file exists, the host seeds it to `Generate.generate` of that node and target as `lowering_specification.md`, and its digest is a member of the `generate` key (`lowering_specification`). A node or target without one has neither, so its key does not move. The generator is told to follow it in place of its own lowering defaults, and to leave out a statement that would break the `Controlled Spec`, the interface or another obligation of its prompt, or change a result by more than rounding. Which loops run in parallel or on the device is the text's to recommend. No check asks whether the source followed it: step 6 measures the outcome. `SourceReview` is not given the text and judges the source as it judges any. The generator of an `infrastructure` node is given none.

## 6. Running the tuner
A tuner may start its agents with their permission checks off; VibeCodeHPC does. It runs in an account or a container that sees the exported package alone and holds no credential to a billed machine. `check` runs the returned source as the operator's user, unconfined.

## 7. Implementation choices
An implementation choice is a variant of one node version on one target that a run can request: the layout of its public arguments (structure of arrays or array of structures) or its call granularity (one column per call or one volume per call). The core workflow has none; a node version has one implementation per target, and a column call and a volume call are two `spec_id`s. Such a choice changes §5.1 of the `Controlled Spec`, so it lies outside the override-allowed boundary above; a layout internal to the implementation is inside it. `Tune`'s design decides whether to widen the boundary, and owns the choice and its coordinates: the choice in the derivation keys, readiness and repair per choice, agreement among the implementations of one target, and retirement of a choice. `docs/design/physical_problem_and_methods.md` states the requirements, and its §Decision criteria rows on SoA and AoS variants and on column and volume calls are `Tune`'s acceptance ([issue #865](https://github.com/seiya/spec2science/issues/865) Part 4).

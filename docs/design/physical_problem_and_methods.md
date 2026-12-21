# One physical problem with several numerical methods

Status: **proposed; Parts 1 to 4 implemented and accepted** ([issue #865](https://github.com/seiya/spec2science/issues/865)). The specification split is implemented: a physics revision in the catalog, a `method` node that pins it, the two test profiles, the seeds and the keys (`docs/SPEC.md` requirement 19), and the selection of a method for an experiment by the configuration tool at the local site (`docs/RUNBOOK.md` §3-2), which records the physics pin and asks no cross-target readiness. The sample carries the first split, physics `shallow_water2d` revision 1 with an `SSPRK2` and an `RK4` method, both certified on one target. Part 2 adds the method's step rules (`docs/CONTROLLED_SPEC.md` §6), which `Compile` checks, the host's step plan (`tools/input_resolution.py`), the observation times of the shared profile, the TestContract gate that holds each case of a method with step rules to its plan, and the configuration tool's run of such a method by the plan, with an optional explicit step. Part 3 adds coupled models: a physics revision's roles in the catalog (`roles:`) and a member's role in the assembly's `deps.yaml` (`role:`), checked on every run; the exchanges of a model (`docs/CONTROLLED_SPEC.md` §6 Exchanges), whose intervals in seconds the step plan makes whole numbers of steps; and the configuration tool's check that a run switches one role and keeps every exchange (`--switch-from`, `docs/RUNBOOK.md` §3-2). The sample carries physics `shallow_water2d_coriolis` revision 1 with two assemblies that hold a Coriolis tendency over an exchange interval, one per method of `shallow_water2d` revision 1 as the role `dynamics`, both certified on one target. Part 4 adds the repair notice: a source written to repair a review's `fail`, a failed test or a disagreement in value with the serial reference is reviewed with that failure and its diff from the failed source, both in its review key, and a disagreement in value is carried by its run's record as a failed test is, instead of being revoked (§Failures and repair requests). Part 4 builds nothing else. Implementation choices behind one node version belong to `Tune` ([`docs/TUNING_WORKFLOW.md`](../TUNING_WORKFLOW.md#7-implementation-choices)). A public mapping per target, cross-target readiness at launch, stored disagreement, retirement, and an oracle or calibration binding are not built, because no leaf gains anything toward a verdict from them; each section states what is done instead. Parallel production (Part 5) is unimplemented; the issue holds the Parts and their order.

## Scope

Split the [Controlled Spec of a problem](../CONTROLLED_SPEC.md#required-sections-of-a-problem-spec) into one immutable `physics.md` and one method specification per numerical method. The method specification is the `controlled_spec.md` of the method's own directory (`method.md` below names it), so every reader of a node's files reads a method as it reads any `problem`. Use the [target profile and lowering plan](../IMPL_PLAN_SPEC.md) for hardware choices. This lets a driver choose among methods of the same process at execution time ([SCALE migration R2](scale_migration.md)).

Prepare and certify a separate executable for each supported combination of method, target and implementation choices. At the start of each fresh run, the [configuration tool](../../tools/run_configuration.py) selects an existing executable. Switching requires no workflow invocation, generation or build. The selection stays fixed through integration and restart.

For example, keep the atmospheric problem, forcing and cloud process fixed.

| Dynamics | Target | Cloud interface |
|---|---|---|
| Finite volume, horizontally and vertically explicit (HEVE) | A | One column per call |
| Finite volume, horizontally explicit and vertically implicit (HEVI) | A | One column per call |
| The same HEVI method | B | One volume per call |

On target A, the driver can switch time integrators between runs. The HEVI builds on A and B share a numerical specification and test contract. Other choices include horizontally and vertically implicit (HIVI) integration and discontinuous Galerkin (DG) spatial discretization. Each method specifies both space and time discretization.

## Ownership

| Question | Authoritative input |
|---|---|
| What physical problem is being solved? | `physics.md` defines equations, assumptions, fields and units, domain, physical parameters, admissible initial and boundary data, observables and member physics revisions. |
| How is it solved? | `method.md` defines the supported inputs, discrete state and grid, initialization, boundary treatment, operators, integration, coupling, stability and stopping rules, failure behavior and output sampling. |
| How is it implemented? | The target and requested implementation choices determine the public mapping to arguments and calls. The producer records remaining internal choices in the lowering plan. |
| What must it demonstrate? | The shared `tests.md` defines physical experiments and comparisons. Each method's `tests.md` maps them to cases, resolutions and acceptance thresholds and adds tests of its scheme. |

In [linear advection–diffusion](../../sample/spec/problem/dynamics/advection_diffusion/advdiff1d_linear/controlled_spec.md), periodicity and the meaning of concentration belong to the physics. Cell centers and one layer of ghost cells belong to the method. For an iterative solver, put the stopping tolerance in the method and the acceptable error against a reference in [tests](../TESTS.md#purpose).

A physics revision is the physical problem identifier and the content of `physics.md`. Each revision number names one such document. Retain the document while referenced. The host supplies the same contents to every reader and hashes the bytes it supplies into each key whose reader is supplied them; no stored hash is compared, because an edit under the same revision moves those keys and the resolver no longer selects a certification of those phases made before it. Physics has no build of its own.

Each method is a versioned [`problem` node](../SPEC.md). Its `deps.yaml` pins the physics revision and lists numerical dependencies. A `profile` can still select components. Rebinding physics requires a new method version. Adding a method leaves existing certifications intact. Test profiles evolve independently. Every contract lookup, including at launch, uses the current shared profile for the pinned revision and the current method profile.

### Selecting a coupled model

A coupled model is itself a `problem`. The assembly's physics revision pins one physics revision per role, such as dynamics or clouds: its catalog entry's `roles:` holds the binding the host checks, and its `physics.md` states it in prose ([`docs/SPEC.md`](../SPEC.md) requirement 19). Its `deps.yaml` binds each role to exactly one compatible method and version. Give each combination of member methods and coupling rules its own `spec_id`. At preparation and launch, verify the exact set of roles and each required physics revision. A process built directly from components, such as [Coriolis rotation](../../sample/spec/problem/dynamics/shallow_water/shallow_water2d_rotating/deps.yaml), takes its physics and numerical prescription from the assembly.

The assembly's `method.md` specifies the exchange grid, quantities, participants, order, sampling and transfer rules, times and how long each tendency applies. As implemented, its §6 declares each exchange ([`docs/CONTROLLED_SPEC.md`](../CONTROLLED_SPEC.md) §6 Exchanges): the host reads an identifier and the argument that holds the interval in seconds, and compares the other keys as written. Each integrator defines how its stages use these values. For example, a finite volume method can supply a cell mean directly. A DG method can compute it by averaging the polynomial over the same cell. Substituting a center value can change condensation.

A run can request just a change of dynamics. The driver selects among prepared assemblies with the same experiment, physics revisions, target and resolved exchange rules. As implemented, the operator names the other assembly as a method and the earlier run (`--switch-from`), and the configuration tool refuses the run unless exactly one role is bound to another method and the physics revision, the experiment, the other direct dependencies, the exchanges and their intervals in seconds are the earlier run's; no configuration names roles and lets the tool choose the assembly, because naming the assembly states the same choice. Preserve each other process's method, grid, settings and any explicitly requested implementation. This includes the integrator and substeps of directly composed processes. Dynamics grids and internal stages may vary if the same exchanges occur. Compare the resolved schedules in physical time. A six-second interval takes six one-second steps or three two-second steps. If the operator instead fixes the interval at six steps, two-second steps give a twelve-second interval.

Only a certified assembly can supply the coupled update. If none matches, report the combination as unavailable. Changing the coupling requires an explicit choice for a fresh run.

## What an interface fixes

The logical interface of a `problem` or `component` defines an operation for all targets. Its public mapping binds the operation to [concrete arguments](../CONTROLLED_SPEC.md#required-sections-of-a-component-spec), storage and calls on one target.

| Fixed across targets for a method | Chosen per implementation |
|---|---|
| Field meaning, units, precision requirements, logical axes, extents, placement and access modes | Argument grouping, ranks, strides, padding, structure of arrays (SoA) or array of structures (AoS) |
| Update domain, neighbor values, stage dependencies, effects, guards and failure semantics | Procedure signatures, storage locations, shared views, traversal and synchronization |

As implemented, one public mapping serves every target. §5.1 of the [`Controlled Spec`](../CONTROLLED_SPEC.md#required-sections-of-a-component-spec) fixes the procedures and their arguments, and a new `spec_version` carries any change of them. Of the right-hand column, layout, traversal and synchronization are the producer's choices in its [lowering plan](../IMPL_PLAN_SPEC.md); argument grouping, ranks and procedure signatures are those of §5.1. A mapping per target is not built. It needs a layer that binds the IR's `drive` to logical fields rather than to the dummy names of §5.1, no node of the corpus needs one, and a leaf gains nothing toward a verdict from its absence.

### Column and volume calls

For independent atmospheric columns, the caller can loop horizontally and pass one-dimensional profiles, or the callee can traverse a three-dimensional volume. Either can use SoA or AoS. Preserve vertical dependencies, time levels and observable calls. For example, [Runge–Kutta](../../sample/spec/component/dynamics/shallow_water/dynamics_shallow_water_time_update_2d_rk4/controlled_spec.md) requires four ordered calls to `rhs` with the full stage states per successful step. Repeating those calls per column changes the operation.

Compare performance on the same target and workload over a complete update, including data conversions, transfers and synchronization. Launch requires no benchmark.

As implemented, a column call and a volume call are two operations with their own `spec_id`s, because their calls differ. Offering both, or SoA and AoS, as choices behind one node version, and the performance comparison above, belong to [`Tune`](../TUNING_WORKFLOW.md#7-implementation-choices).

### One logical update

The public mapping assigns responsibility for guards, combining failures and committing state. The test driver and production callers use the same protocol.

1. Invoke the implementation's domain guard even when no column would run. The operation defines empty-domain behavior and how to resolve rounding-sensitive decisions.
2. Consume only valid outputs. Independent columns can proceed locally. A stage that requires whole-domain success must wait until all participating ranks agree that every required call succeeded. Otherwise one rank can wait indefinitely for another in a collective call.
3. Apply [commit semantics](../workflow/phases/phase_01_test_contract_ir_schema.md) once per logical update. Commit state, time, step count and due exchange, output and restart records together on success. On refusal report the flag and retain the last committed state and schedule positions. Outside a time loop expose exactly the outputs defined on refusal.

As implemented, the driver the host renders for a `problem` or `component` node holds the commit. On a `drive` with `loop` it calls the step through work copies, commits on a true result and ends on the last committed state on a false one; without `loop` it makes one call on the state itself, so the outputs a refusal leaves are the kernel's ([`RUNNER_OUTPUT_CONTRACT.md`](../workflow/RUNNER_OUTPUT_CONTRACT.md#3-raw-primary-evidence), What the driver captures). On a target whose parallel backend declares a launcher, it combines the flag over the ranks after each call, so no rank makes the next call after one rank's refusal ([`GENERATE_RULES.md`](../backends/parallel/mpi/GENERATE_RULES.md)). A collective call inside one call is the kernel's: a kernel that waits in a collective another rank skipped after its refusal fails the run at its timeout. An empty domain (an extent of `0`) is admitted only on a case that only `xfail` tests target ([`docs/TESTS.md`](../TESTS.md#coverage-rules-per-spec_kind)).

## Generation and reuse

Extend the [existing derivation keys](../../tools/orchestration_runtime.py) as follows for each method. `Compile` and `TestContract` are reusable across targets and layouts. Implementation choices enter at `Generate`. Components retain their own specifications and tests.

| Stage | Inputs and decision |
|---|---|
| `Compile` | Read the method's specification and the `deps.yaml` binding. Publish logical operations in [`interface.yaml`](../workflow/phases/phase_01_compile.md). Check the form of the method's structured step rules (the `Step rules` subsection of `controlled_spec.md` §6, [`docs/CONTROLLED_SPEC.md`](../CONTROLLED_SPEC.md)) and refuse a malformed one; the rules are not copied into `interface.yaml`, and their readers take them from `controlled_spec.md`, whose bytes are in every later key. |
| `TestContract` | Bind `drive` and captures to logical fields. Use both test profiles, resolved rules and available applicability decisions. Include the inputs for decisions that depend on initialization. Produce one target-independent contract per method. |
| `Generate` and `SourceReview` | Bind the node's public mapping, direct dependencies' mappings and requested implementation choices throughout the dependency graph. Review also uses both profiles and final applicability decisions. |
| `Build` | Include the driver hash, public mappings and selected `Generate` output hashes of the node and all linked implementations. |
| `Validate` | Bind the build, binary, driver, mappings, contract, resolved rules and decisions including expected refusals. Record the key in `trial_meta.json` for passes and failures. |

From `TestContract` through `SourceReview`, include the contents of both specifications in the key, and from `Compile` each direct dependency's logical interface. `Compile` reads the method's files alone; the pin is part of its `deps.yaml`. Member bindings include role, method and version. A unit change can invalidate callers even when argument shapes agree. A dependency source change alone can leave caller generation reusable while requiring a new build and validation.

Before `Generate` lookup, the host resolves one implementation per `spec_id` across the [build](../../tools/workflow_conductor.py). As implemented, the dependency graph resolves one version per `spec_id` and refuses constraints with no common version, the build refuses two closure nodes with one `spec_id`, and no requested implementation choice exists: the keys carry no choice coordinate, and that coordinate belongs to [`Tune`](../TUNING_WORKFLOW.md#7-implementation-choices). Supply the requested choices and mappings to producers and reviewers, and the mappings to callers and drivers. External interfaces may stay fixed. Key mappings by content and distinguish requested private layouts even with the same mapping. The model generator receives neither test profile nor the full contract.

[SourceReview](../workflow/phases/phase_02_source_review.md#the-model-reviewer-a-spec-relative-review) checks requested choices, mappings, calls and update semantics. Callers may adapt storage and loops. Two roles do not share a member: the role check refuses a member bound to two roles. Code two role members share below them shares the [private state](../CONTROLLED_SPEC.md#required-sections-of-a-problem-spec) a `problem` may keep, the values its `__init` sets per case: each caller's `__init` calls it with its own arguments, and the later call's values stand for both, as for any two callers of one node today; no state that depends on an earlier `__step` crosses a call. Identifying each use by its sequence of roles is not built: no model of the corpus binds two roles, Part 3 adds no sharing, and a leaf gains nothing toward a verdict from its absence. A model whose two role members share a node below them must keep that node's `__init` values the same for both, or not share it.

## Runtime selection

The operator specifies a physics revision, experiment, method or role choice, and target. As implemented, a role choice is the method that names the assembly. The experiment fixes the domain, physical parameters, initial and boundary data, forcing, time interval and requested observables and times. Select the requested implementation or the configured default for that method and target. Check [readiness](#certification-and-reuse) before launch. Report an unavailable choice without changing any explicit setting. As implemented, the [configuration tool](../../tools/run_configuration.py) selects the node's certified `Validate` output on the target, a selection that requires each direct dependency's current `Validate` in turn, and refuses a target whose binary starts under a launcher. It does not ask the node's own cross-target agreement, because it launches no leaf: a `disagree` ends every workflow run that asks the agreement, which is the operator's notice, and a `pending` agreement does not stop the node's own run either. The workflow asks cross-target agreement where a dependency is used.

### Keeping the experiment fixed

For test applicability, validation and production, the host uses one input resolution procedure based on the method's step rules. Its step plan is [`tools/input_resolution.py`](../../tools/input_resolution.py); the TestContract gate holds every case of a method with step rules to it ([`docs/TESTS.md`](../TESTS.md#description-format)), and the [configuration tool](../../tools/run_configuration.py) runs each configuration of such a method by it, refusing an explicit step the plan refuses before anything runs. Resolve grid, initialization, step plan, exchanges and observations together. Honor explicit settings. Where choices remain, the method must specify how to find a feasible combination or establish that none exists. A failed default alone cannot establish incompatibility.

Use the [fixed-step driver](../workflow/phases/phase_01_test_contract_ir_schema.md). By the end of initialization, require the prescribed step size and count and a schedule covering every observation and exchange. Check both plan values even when several plans reach the same times. The method defines reproducible rounding at stability boundaries, each process's initial call and interval, and any permitted overrides.

Resolve decimal times and subdivisions as exact ratios. Assign events to steps before rounding: every event lands on a step, and no observation is interpolated. Interpolation is not provided while no method requires it; a method that requires it extends the step rules with an interpolation rule, and for an observation at $t$ in $[t_i,t_{i+1}]$ that rule computes $(t-t_i)/(t_{i+1}-t_i)$ before rounding the position. Distinct requests can share a stored time. Use the method's time calculation and rounding for all records, including checkpoints.

Record the selected build, physics and method revisions, choices by role, resolved inputs and schedules. In `Validate` and production, the host compares them with actual execution.

- An exchange is a call inside the one binary of the assembly, which the producer writes; the host neither routes it nor matches its identifiers, participants, times and order to the schedule at run time. The assembly's tests judge transfer, timing and holding (§Numerical evidence), and the configuration tool records each exchange's interval and step count. A run-time trace of exchanges would need a rendered exchange layer and a call record, and a wrong schedule is a defect those tests see, not a route a leaf takes to weaken what judges it. Reading a held tendency makes no exchange. Recomputing it does.
- For each observation check the observable, exact request, recorded time, actual source steps and any interpolation position. Completion requires every observation across retained segments and the planned cumulative step count and end time. A new [production run](../RUNBOOK.md) confers no certification on the experiment.

### Parallel execution

For production, use the build's [site](../ORCHESTRATION.md), launch environment, launcher and [certified execution shape](../../tools/target_profile.py). Omit the device trace used in certification. Verify rank count and process grid before partitioning. Check observed threads per rank and block size where specified. Record site and shape before accepting results or checkpoints. A validation sweep cannot substitute another shape.

Apply the [distribution rule](../../tools/runner_ir.py) to resolved inputs on each shape. Check local extents against all halo exchanges on the selected implementation, including those of member methods. An exchange requiring three cells per neighbor cannot use blocks of three and two, even with a minimum block size of two. Slicing a margin from a global array has no such constraint. If a split is infeasible, use full replication where supported.

Derive ownership and replicas per field from the partition. On a $2 \times 2$ process grid a field split along one axis has two copies of each block. Offer a distribution only if a representative run on the selected build and execution shape agrees with the serial reference. It must split and replicate the same axes. Cell counts may differ.

### Restart

Keep the [continuation checks](../../tools/run_configuration.py), using the method's scheduled checkpoint time. Confirm the source run has stopped at its site, including batch completion. Require the same `ir_ref`, certified implementation choices, binary, site, shape, distribution and step plan before applying any defaults.

Save state, held tendencies and validity, exchange and observation positions and the committed records through the cut. Save or reconstruct interpolation samples and partial sums. Check exchanges through the cut and exclude later records. An exchange due at the start of the following step can share the checkpoint time.

Verify replica equality before saving a shared value. Preserve distinct state separately. Extend the [start check](../../tools/primary_evidence.py) to compare each rank's restored values, time and step with its checkpoint and combine results across ranks. Require a successful check before accepting any further checkpoint, including after interruption.

A held tendency is state the step writes, so a restart point holds it and the continuation reads the value saved through the interval. For an exchange interval in seconds, the [restart test's restriction on multiples of call intervals](../TESTS.md#description-format) reads the step count the case's plan resolves it to. Choose restart points that expose a schedule reset for each less frequent process and exercise each held tendency before replacement. A process called every step imposes no restriction. Use separate cases if needed. Keep the other placement rules. With the same binary and shape, reproduce relevant reductions and compare the final state exactly with an uninterrupted run. Also check observations spanning the cut.

## Verification

### Shared and method-specific tests

The shared profile identifies each physical behavior, experiment, comparison, conditions of applicability and relations between cases in host-readable form. The host resolves the comparison as a whole before `TestContract` lookup wherever possible. Retain cases that depend on initialization. During verification the host evaluates the independent projection supplied by `TestContract.generate`, checks admissibility and any resulting step plan, and publishes final decisions.

| Condition | Required evidence |
|---|---|
| A complete set is feasible | Require all cases, mappings and bounds. Check resolved physical inputs, transformations, observables and times against the shared experiment. Correct an invalid mapping if another works. |
| An individual request is unsupported | Include the request, expected reason and a supported control in the contract. Exercise the production input resolution with the candidate build. Check both rejection and control acceptance. |
| Requests are individually feasible but no combination meets the relations | Record the incompatible relation. Keep individual requests valid. For example, grids of $64$ and $128$ cells cannot supply three levels at a ratio of two. |

As implemented, the shared profile is prose but for the observation times of its experiments ([`docs/TESTS.md`](../TESTS.md#shared-test-profile)): a method maps each experiment it runs to its cases (`experiment_cases:`), the step plan of a mapped case lands on the experiment's times, and the TestContract gate holds the case to that plan. The rest of this section is not built and not planned, because a leaf gains nothing toward a verdict from its absence: the operator writes both profiles, so a coverage check would compare one operator input with another; a static refusal is the step plan's deterministic computation; an initialization-dependent refusal is an `xfail` guard test's; and the host renders the driver. The solver's stopping rule and the symmetry pairs of a method that fixes a resolution, below, are rules for the author of a `tests.md` ([`docs/TESTS.md`](../TESTS.md#symmetry-pairs)), checked by no gate.

Keep standalone comparisons on supported cases. A conditional comparison may be inapplicable with a recorded reason. Missing rules, an infeasible unconditional comparison or an untested physical behavior in the claimed scope block certification. The host checks [coverage](../../tools/validate_pipeline_semantics.py) against both profiles. [TestContract.verify](../workflow/phases/phase_01_test_contract_verify.md) reviews the scientific interpretation.

Reject static incompatibilities before launch. For initialization-dependent requests, require the prescribed refusal and zero steps for an inadmissible projection. If only the resulting schedule fails, require successful initialization and rejection before advancing. A missing certificate cannot satisfy a refusal test. Exercise reachable [operation guards](../TESTS.md#coverage-rules-per-spec_kind) separately, including through production callers.

### Numerical evidence

The [host](../../tools/primary_evidence.py) evaluates independent references against captured fields in logical coordinates. Check initial projections, the prescribed discrete update and physical accuracy separately. On restart check recomputed quantities as well as restored state. On refusal judge only defined outputs and flags.

- Choose comparisons that detect omission of each claimed physical behavior. In [periodic advection](../../sample/spec/problem/dynamics/advection_diffusion/advdiff1d_linear/tests.md), the field after one transit can match a solution without transport. Test the unchanged initial projection and, where computable, independent discrete solutions with the process omitted or transport reversed. Use the actual inputs, grid, steps, observations and acceptance rules, including both sides of an error band. Review independent evidence where these alternatives cannot be computed.
- Check the solver's stopping rule. Justify deviations beyond round-off using residual sensitivity and error propagation. Across permitted outcomes, the prescribed scheme must satisfy every comparison and each altered result must fail at least one. Joint bounds can establish this without enumerating reduction orders.
- Apply [symmetry pairs](../TESTS.md#symmetry-pairs) within the method's supported range. Where the full discrete experiment preserves a symmetry, require agreement to round-off subject to justified solver bounds. Otherwise identify the cause and use calibrated [refinement](../TESTS.md#refinement-judgment). If the method fixes resolution in the affected direction, require independent discrete references and physical error bounds for both cases. This establishes no convergence order and cannot replace mandatory refinement. Standalone component rules remain unchanged.
- Test the whole assembly with cases sensitive to wrong transfers, timing and holding intervals. Internal behavior a member's suite covers is the member's: the assembly's `Generate` and later phases require each direct dependency's current `Validate`, so a member whose suite changed holds the assembly until the member is certified again. Naming the member's tests in the assembly profile and keying them in the assembly's `TestContract` is not built: the operator writes both suites, and a leaf gains nothing toward a verdict from the absence of that record. Retain all applicable shared comparisons.

### Reference computations

Bind an [oracle](../workflow/phases/phase_03_build.md) independently to its declared interface. Include its binding and driver in its build key. Use matching inputs, initialization, grid, step plan and captures even if the drivers differ.

For [private verification](../workflow/phases/phase_04_validate.md), calibrate before `Generate` using the candidate mapping, private driver and compatible controls. Include that mapping, driver hash and toolchain identity in calibration and `Validate` keys. Calibration also binds control mappings, adapters and their own dependencies. Require current calibration for scoring and reuse. Rebuild the candidate from its production build inputs, including the dependency sources whose hashes enter `Validate`.

As implemented, nothing further is bound. The oracle adapter and the private suite are the operator's inputs, and a leaf writes a driver only for an `infrastructure` node. Calibration runs before `Generate`, and scoring uses the current calibration. A leaf gains nothing toward a verdict from a binding of the operator's inputs.

### Certification and reuse

Use one readiness check for dependency use, launch and restart. Apply it recursively to the selected node and the exact implementations in its build record, including the harness. Require current selections, successful review and validation under the current contract, no outstanding failures and agreement among implementations.

Extend [cross-target comparison](../TESTS.md#cross-target-judgment) to all pairs of implementations of the same node version and contract, including pairs on one target. Compare their latest eligible runs in logical coordinates at the prescribed times, including interpolated observations and final states. Apply the method's bounds. Different methods have separate contracts.

Identify a configured implementation across rebuilds by node version, target and requested choices.

- If a configured implementation has evidence for an earlier contract but none for the current one, agreement is [pending](../GLOSSARY.md#1-artifacts). Validation may continue. A new choice with no previous evidence creates no such obligation.
- A [disagreement](../RUNBOOK.md#certifying-one-node-on-several-targets-cross-target-predicates) blocks the node on all targets. Retain the pair, runs, case, quantity, rule and difference across rebuilds, revocations and test edits. Require a demonstrated correction and agreement on the original comparison unless the operator documents invalid evidence.
- Only the operator can retire a choice from comparison. Retirement prevents launch and restart. Restoring a choice restores its history.

As implemented, readiness is the selection of each phase and the cross-target agreement the workflow asks where a dependency is used; the configuration tool's launch asks the selection alone (§Runtime selection). With no implementation choice, every implementation of a node version on one target is the same configured implementation, so agreement on one target compares nothing. A disagreement is kept as no state of its own: each run that asks the agreement recomputes it from the latest eligible runs: the node's own run ends `fail` (`cross_target_disagreement`, with a `cross_target/` record), and a consumer's stops with `dependency_not_ready`; it reaches no leaf. The operator re-derives the variant judged wrong (`--rederive generate`, [`docs/RUNBOOK.md`](../RUNBOOK.md#certifying-one-node-on-several-targets-cross-target-predicates)), and its new run becomes the comparand. Retirement is the operator's removal of the target profile; no leaf reads a retirement.

### Failures and repair requests

Reuse [review](../workflow/phases/phase_02_source_review.md#on-failure-behavior) and [execution records](../workflow/phases/phase_04_validate.md#decision-criteria-for-retry-on-failure). An earlier pass cannot override an outstanding failure.

- For choices invisible to numerical tests, retrieve findings by node version, target and requested choices before constructing the review key. Keep them in the review inputs and key on reuse. Request repair only for an unresolved finding against the selected submission. Send a replacement awaiting review to `SourceReview` even after interruption. The reviewer must identify the correction for that output hash under those inputs. The original failed output stays blocked unless the reviewer explains why the finding was mistaken.
- At `Generate`, request execution repair only for an eligible failure matching the reconstructed `Validate` key. A passing retry under that key cannot clear a failure. For any replacement of the same configured implementation, even without `repair_of`, demonstrate the fix and repeat the failed check under the affected conditions. The operator may invalidate evidence with a recorded reason.
- Retain discrepancies with the serial reference in state or per-test verdicts. Include confirmed implementation failures such as crashes. Preserve the shape and condition from `quality_check.json` or, on early exit, `trial_meta.json` and its command log. Environment and calibration errors neither establish nor clear implementation defects.
- Limit public repair feedback to failed cases and comparisons. Include the notice in the corrected node's review and key. Verify the correction in the affected source or driver and route incorrect tests through [dispute](../workflow/phases/phase_02_generate.md). Keep `private_suite_fail` and `oracle_disagreement` terminal and private. The operator records the diagnosis and correction. Repeat the check without disclosing it to leaves.

As implemented, the record carries the repair, and the repaired source's review receives a notice.

- A review's `fail`, a failed test and a disagreement in value with the serial reference are each carried by the record of the selected source ([`phase_04_validate.md`](../workflow/phases/phase_04_validate.md) §A disagreement in value). The repair chain counts them, and nothing is revoked.
- When `Generate`'s gate passes a repair a record asked for, the host writes `repair_notice.md` beside the source. It holds every failure recorded along the repair chain, each with the bundle's diff from the source it was recorded on. The review is seeded the notice and keyed by it ([The review of a repair](../workflow/phases/phase_02_source_review.md#the-review-of-a-repair)). A comment-only change or the same bytes therefore makes a new review, and the reviewer fails a repair whose diff names no change of computation that acts on the failure. `Validate` runs every execution shape again on every run.
- Not built: findings stored by requested choice (no choice exists), a stored discrepancy beyond its record, and an operator's diagnosis record (`revoke-artifact` invalidates evidence).
- Out of scope as a hole of its own: two consecutive `Validate` failures with no verdict reopen `TestContract`, and the repaired source runs again (the node's third `Validate`), which a race that does not recur can pass. The reopened `TestContract` leaf's done is its own contract passing, which that run does not advance. What the generator gains from a lucky pass is the residual below.
- In scope, accepted for its cost: a race that shows as a crash or a timeout (`runtime_error`, or a `quality_check_mismatch` that is no disagreement in value). Its repair has no notice, or, when the source was itself a demanded repair, a notice that does not name that failure, so a comment-only resubmission passes when the next run passes by chance. A notice there would leave a correct source unable to name a fix after an environment timeout, and it would end at the repair budget.

## Decision criteria

| Exercise | Expected result |
|---|---|
| Run HEVE, HEVI, then HEVE on the same physical inputs. | Each run reaches its certified executable without regeneration. A case with distinct discrete predictions detects a driver stuck on one method. |
| Bind a new HEVI version to a new physics revision. | The original HEVE remains available. The new HEVI cannot serve the old revision, including through an assembly. |
| Change dynamics to DG while retaining cloud cell means and a six-second interval. | A certified assembly preserving those exchanges qualifies. Center sampling or a twelve-second interval prevents a dynamics-only switch. |
| Prepare SoA and AoS variants behind the same public mapping. Revoke only the AoS result after a build failure. | SoA remains selectable. An AoS request cannot reuse an older result under the revoked key or fall back to SoA. |
| Test column and volume calls with an empty domain and a refusal after a successful column. | Both exercise the domain guard, report the prescribed flag and retain the same committed state. All ranks skip a dependent collective on refusal. |
| Request an observation at three seconds with one- or two-second steps, default two, and no interpolation. | Choose one second when open. Reject an explicit two-second step. |
| Resume at three seconds with a nonzero tendency held from zero to six. | Use the saved value through the interval. A missing copy on one rank fails the start check. |
| A volume traversal disagrees with the serial reference only on a parallel sweep. Regenerate with a comment change. | A passing retry cannot qualify the replacement. Review must establish the correction and validation must repeat the affected comparison. |

The fourth row and the column and volume half of the fifth are [`Tune`](../TUNING_WORKFLOW.md#7-implementation-choices)'s acceptance. The rest of the fifth row holds for the host-rendered driver across calls: no rank makes the next call after a refusal, and a collective inside one call is the kernel's (§One logical update).

## Extensions

A method may vary internal substeps within a fixed driver step while preserving all exchanges and observations. The following extensions are outside the initial design.

### Optional single executable

A host-generated dispatch table could select among isolated assemblies before state allocation. Bind the table and all linked inputs to the build. Reject unknown paths. Certify each path against the actual entry point and only its declared dependencies. Keep separate failure and agreement histories per executable configuration and path. Regenerating code isolated to another path leaves the unchanged binary usable. A changed binary requires fresh evidence for each offered path.

### Adaptive time stepping

Require a rule that reaches every requested event, check each proposed step before commitment and record actual times. Restore the time, step selection state and pending events on restart. Allow a dynamics-only switch only when it preserves the exchange schedule.

# Evidence-based redesign: from a `spec` and its verification set to code optimized per target

Status: **proposed**, in part adopted. Recorded 2026-11-26. [Issue #724](https://github.com/seiya/spec2science/issues/724), closed 2026-11-27 (PRs #731 to #735, pin `4cbeb701`), implemented the part §Decision Criteria assigns to it: the generator reads `controlled_spec.md`, `Generate.verify` reviews the source against it (stage C), and `Validate.judge` is deleted (§Relation, A4). [Issue #737](https://github.com/seiya/spec2science/issues/737), closed 2026-12-03 (PR #758), took the `algorithm` section out of the IR (§Relation, A5; stage A's rule that no document restates the algorithm). The other decisions on this design were taken on 2026-12-02 and 2026-12-03 and are recorded on [issue #750](https://github.com/seiya/spec2science/issues/750) with the measurement behind each. Not adopted: stage A's extraction without an `LLM` (a leaf still writes the cases and predicates in the form the evaluator reads, and `Compile.verify` is kept; decisions O1, O2 and O6 of that issue, and O24, not adopted at its [G1 record](https://github.com/seiya/spec2science/issues/750#issuecomment-7362928152)) and stage B (O6, O7, O8; [issue #755](https://github.com/seiya/spec2science/issues/755)). Deferred: stage D, to be designed with `Tune` (O16). Phase 2 of issue #750 was accepted at its [G2 record](https://github.com/seiya/spec2science/issues/750#issuecomment-7406755316) on 2026-12-04. §Decision Criteria states per row what is measured. It states the design the measurements of the R8 A-1 experiment support when the existing implementation is set aside, and names what those measurements do not cover. [Issue #724](https://github.com/seiya/spec2science/issues/724) carries the part of the same evidence that is already decided (three changes inside the existing phases); this note does not change that decision.

## Purpose

Define the pipeline that turns a human-authored `controlled_spec.md` and `tests.md` into certified code optimized for each target profile, using only what was measured, and state for every element the measurement it rests on or that it rests on none.

## Scope

- In scope: the stages between the human-authored inputs and a certified artifact per target, which role an `LLM` holds in each, what judges each output, and where a finding is routed.
- Out of scope: the runtime substrate, the leaf sandbox, the configuration of providers, and the `Tune` / `Promote` flows.
- This note is a second reference point beside `zero_base_architecture.md`; §Relation states where the two agree and differ. It supersedes no section of that note.

## Evidence

The measurements are from the R8 A-1 experiment and its three follow-ups: framework `49dd82c9`, two tasks (a Kessler warm-rain column with its saturation dependency; `shallow_water2d` with its three components), one CPU target, an independent evaluator per task with public and held-out cases that no leaf reads. The experiment's repository is local and is not part of this repository. Where a figure is posted, the row cites the comment; the other rows are recorded here for the first time. The ids in parentheses are the experiment's own.

| # | finding | measurement |
|---|---|---|
| E1 | A general coding agent given the `spec` closure writes correct code. Every judged delivery was correct: 44 of 44 against an independent evaluator or the original model code, a three-dimensional dynamical core included (3 of 3 agree with the original to 1.8e-13). | (R8, F3, D4, D5, D6) |
| E2 | A restatement of the algorithm between the `spec` and the generator is not needed, and reviewing against it rejects correct code. Without the IR: 4 of 4 runs pass every level and the evaluator. With an IR whose `algorithm` section was made wrong: the source follows the `spec` in 3 of 3. The IR-relative review rejected 21 of 25 correct independent sources, and a deterministic level did the same once: `post_execute` refused a correct source for a guard branch the IR does not have, which the evaluator passed. | #724 body; [comment](https://github.com/seiya/spec2science/issues/724#issuecomment-7155932379) (M1, M13, F1, the unbilled placement of F1) |
| E3 | The deterministic levels detect what the authored cases exercise and nothing else. 84 of 86 effective one-site mutants detected; a defect on an input that no case of `tests.md` exercises was in the source of 3 of 5 baseline `shallow_water2d` runs and passed every level in each. | #724 body; [comment](https://github.com/seiya/spec2science/issues/724#issuecomment-7176910105) (D2, R8) |
| E4 | Tests derived from the `spec` by a leaf that reads no implementation match the existing test contract. Four derived suites: no false failure on 100 suite and correct-delivery pairs; every mutant the deterministic levels detect is detected, and one more; under half the cost of `Compile`. With one generic instruction on degenerate inputs the suites also detect the defect of E3 in 3 of 3 deliveries. | (M2, M3, M8) |
| E5 | A review relative to the `spec` holds a class no test holds. It names 21 of 21 injected defects, among them the 2 that escape every deterministic level, and the natural defect of E3 in 3 of 3 deliveries on two model families. In end-to-end runs it stopped that defect in 2 of 2 first sources that carried it. Without its paragraph on degenerate inputs it named the defect in 0 of 3. | #724 body; [codex comment](https://github.com/seiya/spec2science/issues/724#issuecomment-7162102847) (D3, M7, M8, M10, M15, M16) |
| E6 | What judges can itself be wrong. A certified IR predicate carried a `bind` its expression does not read; the bind failed to evaluate and a correct source was refused. Of the defects the baseline's `LLM` reviews found, all 3 were in the harness. | [issue #725](https://github.com/seiya/spec2science/issues/725) (M11, M12, D1) |
| E7 | A defect of the `spec` that is an ambiguity or a missing test is not found downstream: `Compile` passed its gate in 4 of 4 runs over 2 such `spec` documents and named neither defect. A contradiction is found: `Compile.generate` stopped before generation on a `tests.md` still calibrated for a scheme §5 no longer names. One reviewer finding, a periodic wrap for a ghost width larger than the extent, recurred in 3 of 5 runs because the `spec` neither refuses nor defines that input. | (D4, WP5, M11, M16) |
| E8 | A generator that reads the `spec` still writes the defect of E3: 2 of 5 first sources of the `problem` node. The review of E5 is what stopped it. A general agent given the same `spec` closure wrote that defect in 0 of 18 deliveries, and the existing pipeline's generator in 3 of 5 at the pin and 2 of 3 on a defective `spec`. | (M16, R8, D4) |
| E9 | `Validate.judge` named no real defect in the baseline's certified runs, and 9 end-to-end runs without it certified no wrong source. | #724 body (D1, M11, M15, M16) |
| E10 | A misreading made in `Compile` did not reach a certified source in 6 runs at the pin and 6 with the generator reading the `spec`. `Compile.verify` named the injected misreading in 5 of 5 replays. Where the IR's predicates were wrong, the run stopped at `Validate.execute` after `Generate` and `Build`. | [comment](https://github.com/seiya/spec2science/issues/724#issuecomment-7158980537) (M13, M14) |
| E11 | Cost. Per trial, the existing pipeline cost a median of $23.83 (Kessler) and $28.29 (`shallow_water2d`) against $1.88 and $3.24 for a general agent, at about ten times the wall time. Certifying the dynamical core's closure took about 135 M input tokens; a general agent's delivery of it cost $4.85 to $5.52. The `codex` leaves record tokens and no cost in USD, so the two provider families are not compared in USD. | (R8, D6) |

Not measured: optimization for a target. No measurement of the experiment concerns performance, the quality of a lowering, a distributed-memory target or an accelerator. Stage D below is derived from E1, E3 and E6 by argument.

## Design Policy

1. The `spec` is the only statement of the algorithm. No stage restates it for another stage to read (E2).
2. What judges is independent of what generates. The generator does not read the tests that certify it.
3. Correctness is established once per `spec` version, on a reference implementation. A target variant is certified by agreement with the reference and by measured performance.
4. An `LLM` judgment is used only for what no test can observe, and it is stated relative to the `spec` (E5, E9).
5. Every finding has a destination: the code, the tests, or the `spec` (E6, E7).

## Terms of this note

These terms are local to this note and are not entries of `docs/GLOSSARY.md` until the design is adopted.

- **reference implementation**: the generated source of a node written for portability and legibility, with no target-specific optimization.
- **development suite** and **certification suite**: two test derivations of one node, made independently from the same inputs. The generator reads the first and never the second.
- **target variant**: the generated source of a node for one target profile, derived from the reference implementation.

## Pipeline

```
controlled_spec.md + tests.md (human-authored)
   |
   +- A. contract extraction (deterministic)     interface; the cases of tests.md
   |
   +- B. test derivation (LLM, twice, independent)
   |      development suite    -> read by the generator
   |      certification suite  -> never read by a generator
   |
   +- C. reference implementation (LLM)
   |      judged by: both suites, the oracle where declared,
   |                 a bounds-checked build, the spec-relative review
   |
   +- D. target variant, per target profile (LLM)
   |      judged by: agreement with the reference, the certification suite,
   |                 thread and rank sweeps, measured performance
   |
   +- E. certification record (content-addressed, per node and target)
```

### A. Contract extraction

- The calling interface is taken from the machine-readable interface block of the `spec` by the host. No `LLM` takes part.
- The cases of `tests.md` are taken as they are authored.
- A node's boundary is wider than its interface block: a general agent's module imported a constant from another node's module that the existing pipeline's version of that node does not export, so the two could not be exchanged node by node (the unbilled placement of F1). Exchanging a reference implementation or a variant per node assumes that the interface block states every import; nothing checks this, and until it is decided an exchange is made per closure, as the experiment made it.
- No document restating the algorithm is produced (E2).
- Stage A holds no `LLM`, so the one stop of E7 before generation, made by `Compile.generate` on a contradiction between `tests.md` and the `spec`, has no counterpart in this pipeline. A general agent reported the same contradiction after generation in 3 of 3 runs (F2), so stage C reaches it after generation. A check before generation is undefined; until one is decided, a contradiction is found by stage C after generation.

### B. Test derivation

- A leaf that reads the `spec` and `tests.md`, and no implementation, writes the tests.
- Every case of `tests.md` is present in each suite; the host checks this by case id.
- For every guard the `spec` states, each suite holds refusal cases at every operation the guard can reach, the top-level one included, with degenerate values of each argument the guard concerns: zero and negative extents, counts and step sizes, the smallest valid value and the largest invalid value (E3, E4). The host evaluates every derived quantity `tests.md` defines on every case and fails on a degenerate value, with three exemptions for refusal-only cases: a time step that is not positive, a zero extent, and a derived quantity that is undefined at the case's inputs, which the host evaluates as `1` ([issue #726](https://github.com/seiya/spec2science/issues/726)).
- A tolerance is derived from the `spec`, not calibrated from observed values. On the Kessler column a band calibrated from the observed maximum, and the factor `tests.md` states, would both have admitted known threshold variants; a one-sided bound derived from the stated convergence criterion refuses the looser ones and admits the tighter ones (the Kessler held-out evaluator).
- No level checks that a suite judges every quantity a case concerns. In the existing pipeline the deterministic check inside `Compile.generate` found a continuation case with no equality predicate (D1); stage B checks case ids only.
- Two suites are derived independently. A disagreement between them on one source is a finding about the tests or about an ambiguity of the `spec`, not a refusal of the source (E6).
- A case records its origin. A failure on a case authored in `tests.md` is a refusal. A failure on a derived case alone goes to adjudication.
- The detecting power of a suite is measured by host-made mutants of the reference implementation.
- The form of a derived test is a declarative predicate that the host evaluates over state the host captured, as the current test contract is. The suites of E4 were free executable code; whether the declarative form keeps their detection is not measured.

### C. Reference implementation

- The generator reads the `spec`, the interface, the development suite, and has build and run operations.
- Four things judge the source: both suites; the oracle where the node declares one (on the Kessler task the existing deterministic levels detected 33 of 35 effective mutants with it and 31 without, M2); a bounds-checked build (it aborted on an out-of-range halo read, D2); the spec-relative review with its paragraph on degenerate inputs.
- The experiment's reviewer built and ran the source itself (M8). The spec-relative `Generate.verify` holds no run operation, and it named the degenerate-input defect in 3 of 3 deliveries and both escaping mutants, with 0 of 4 correct sources rejected (M10). The reviewer holds no build or run operation (decision O13 of [issue #750](https://github.com/seiya/spec2science/issues/750)).
- A defect class the node's own tests cannot see is judged by the oracle alone: with one filter term removed, the dynamical core passed its own suite and the oracle refused it at a ratio of 8.7e8 (D6). For a node with no oracle, what judges such a class is undefined; until it is decided, such a class is uncovered there, and a `spec` that documents one names it.
- A form gate (the current `Generate.gate`: static lint, syntax-only compile, layout, directive presence) refuses on form only. It detected 0 of 103 effective mutants and refused every correct general-agent source, 14 of 14 (R8, the unbilled placement of F1, D6 step 0). Given the IR, the lowering plan and the gate's form rules, a general agent passed it on every node in 4 of 4 runs; whether the IR and the lowering plan suffice without the stated form rules is not measured (D5). Its lint is to be deleted (decision O14 of [issue #750](https://github.com/seiya/spec2science/issues/750), from the measurement M-C in that issue's [G1 record](https://github.com/seiya/spec2science/issues/750#issuecomment-7362928152)); its preconditions, its rules against a `leaf shortcut` and its parallel presence floor are kept, and its other form rules are not decided. The lint is not deleted yet (`TODO.md`); until it is, the gate runs as today, and its rules are part of the generator's contract.
- A review finding takes one of two routes. A disagreement between the source and what the `spec` states is repaired by regeneration, within a bounded number of attempts. A statement that the `spec` neither refuses nor defines an input is recorded against the `spec` and does not stop the run (E7). The same finding recurs on every run until the `spec` changes; for an array with ghost cells, the clauses that leave no such input are an authoring rule, `docs/CONTROLLED_SPEC.md` §Ghost-extended arrays ([issue #730](https://github.com/seiya/spec2science/issues/730)), which each `spec` states in its own text.

### D. Target variant

- The generator reads the reference implementation and the target profile.
- The judgment is deterministic:
  - agreement with the reference implementation on the cases of `tests.md` and on host-generated inputs drawn from the valid domain the `spec` states;
  - the certification suite;
  - runs at several thread and rank counts;
  - measured performance against the reference implementation.
- No `LLM` reviews a lowering plan. In the baseline that review was the most frequent ground for rejecting correct code: 10 of the 21 rejections of correct independent sources cited only the lowering-plan criterion G6 (F1), and the pinned review on a second model family rejected 12 of 12 correct rows with 23 of its 35 findings against the lowering plan (M15). Without that review nothing judges the honesty of a declared serial model, directive coverage, a host fallback or the block size on a device target; the decision that admitted this states that no wrong value follows from any of them ([issue #724 plan](https://github.com/seiya/spec2science/issues/724#issuecomment-7166336441)). The floor that held a lowering plan to the IR's `algorithm` section was deleted with that section ([issue #737](https://github.com/seiya/spec2science/issues/737)); the presence floors of `Generate.gate` stay, and what holds a `Tune` variant's source is designed with `Tune` (decision O5 of [issue #750](https://github.com/seiya/spec2science/issues/750)): the comparison with the certified source, not a reading of its plan (`docs/TUNING_WORKFLOW.md`).
- The cost of adding a target is a generation and deterministic checks; the judgment of correctness is not repeated.

### E. Certification record

- Certification stays content-addressed per node and target, and the derivation key decides what is re-derived after a change. This mechanism decided correctly in the experiment and is kept: after a scheme change, the five unchanged dependencies were reused without a leaf launch and only the changed nodes were derived (WP5).

### Roles and isolation

- Four `LLM` roles exist: test derivation (two instances), reference generation, spec-relative review, target-variant generation. Each is defined by a prompt and a work tree, on every declared provider.
- A generator can neither read the certification suite nor write a file that judges it. This closes the `leaf shortcut` of fitting a source to the cases that certify it.
- The harness is certified infrastructure selected by the target profile, as today. The 3 real defects the baseline's reviews found were all in the harness (E6). Since PR #758 ([issue #756](https://github.com/seiya/spec2science/issues/756)) the harness's producer and reviewer read the harness's own `spec` and the runner output contract, not a restatement in the IR (decision O4 of [issue #750](https://github.com/seiya/spec2science/issues/750); the measurement is on issue #756). What judges the harness beyond its own certification is undefined; until it is decided, the harness is judged by its certification alone.

## Relation to `zero_base_architecture.md`

| `zero_base_architecture.md` | this note |
|---|---|
| A1, content-addressed derivation | kept (stage E) |
| A4, the verdict is computed by the host from evidence and predicates | kept. The predicates are derived twice and one derivation is withheld from the generator |
| A4, the `LLM` judge as an advisory reviewer | removed (E9). The one `LLM` review is the spec-relative review of the source |
| A5, the semantic IR carries the algorithm structure as a generation input | removed (E2). The interface and the cases remain |
| A5, the target lowering plan is validated | recorded only; not reviewed |
| A4, `cross_target` variants validate each other | narrowed: one variant is the reference, certified before the others, and agreement is also tested on host-generated inputs |
| A6, the harness as certified infrastructure | kept |

## Decision Criteria

Adoption of a stage requires the measurement named for it. The third column is the state on 2026-12-04; [issue #750](https://github.com/seiya/spec2science/issues/750) holds the decisions and the figures.

| stage | measurement required before adoption | state |
|---|---|---|
| B | derived tests in the declarative form, inside the pipeline and per node: no false failure on correct sources, detection not below the current test contract, the adjudication of a disagreement between two suites, the connection to an oracle and to the runner format and bounds-checked build of `Validate.execute` | not run; declined (decisions O6 to O8 of issue #750; [issue #755](https://github.com/seiya/spec2science/issues/755)) |
| B | the cost of the mutant measurement and the level at which a suite is accepted | not run; declined with the row above |
| C | none beyond issue #724, which measures the generator and the review inside the existing phases | landed (issue #724) |
| D | agreement tolerances over long integrations and on nodes other than the Kessler column, whose four operations were measured against the original at five optimization settings and against an independent implementation: the correct implementations reached at most 0.050 of the band, every variant the band detected exceeded it, and a fixed relative bound of 1e-12 failed a correct implementation near saturation; a distributed-memory target; an accelerator target; that measured performance separates a good variant from a poor one | not run. Deferred, to be designed with `Tune` (O16). Not available: an accelerator target certified on the capture interface; not built: MPI with a device backend, long integrations (`TODO.md`) |
| all | a second model family for every role; a task count above two; the cost and wall time per certified node against the existing pipeline (E11), two suites included: one run of the channel `problem` node's `Validate.execute` took 1,771 to 2,352 s (D6 step 0) | measured for the stages adopted by the acceptance runs of issue #750 at `499b284d` (gate G2, [record](https://github.com/seiya/spec2science/issues/750#issuecomment-7406755316)). R-X, under `codex_cli` on `gpt-6.2-sol`, certified the closures of two SCALE composites on both targets with both harnesses, 72 rows, every oracle and cross-target comparison agreeing, in 328.31 M leaf input tokens (`Compile` 162.19 M, `Generate` 166.11 M), against a prediction of 208 to 264 M: G2's criterion of 270 M is not met, and R-X completed under a ceiling the operator raised to 330 M at its stops. Its stages took 651 min, each from its first start to its last finish with its stops; 17.5 h from the first stage's start to the last stage's end, with the check-ins between stages. Paired node by node with the record of the existing pipeline at `4cbeb701`, the `Compile` of the 35 node versions took 158.35 M over every round against the record's 131.81 M for its latest passing round and 229.24 M for every round, and `compile.verify`'s first round 0.67 of the record's latest passing round; the record is `gpt-6.1-sol` on 34 of the 35 nodes' `Compile`, so the ratio carries a model change as well as the contract's. `Generate` took 2.13 M a physics row against a predicted 1.26 M. R-A, under `claude_cli` (a second model family, decision O12), certified the sample's `shallow_water2d` closure, 5 rows, for USD 19.43, the evaluator's verdict `pass`. A second suite is not measured: stage B is declined |

## Not verified

- The paragraph on degenerate inputs was written after the defect of E3 was known. It shows that the class is closed, not that an unknown class is anticipated.
- No means of finding an ambiguity or a missing test in the `spec` before generation was found (E7). The general agent was not asked to review the `spec` while `Compile` was (D4), so the result bounds the roles as run and not a role assigned to review the `spec`. The design routes such findings back; it does not detect them earlier.
- The strictness of the spec-relative review differs between model families: it rejected 0 of 12 correct rows on one and 4 of 12 on the other. Each of the 4 rejections carries at least one substantiated finding about an input no test exercises; 2 of the 8 findings are unsubstantiated.
- Counts are small: one to five per cell, two tasks, one CPU target.
- Every `spec` of the two tasks was matured through runs of the existing pipeline, and the two SCALE nodes were authored by an agent. A run on an immature `spec` was planned and not made (F4).
- The evaluators, the mutants, the independent implementations and the scientific review were all written by one `LLM` family, with no human review. The mutants were designed against the existing pipeline's code and tests, and each mutant was run on its own node only.
- "Correct" means correct against the independent evaluator. The derived suites flagged 3 mutants that the evaluator judges equivalent to the original; each deviates from a stated requirement the evaluator does not check (M2).
- Build, `Validate.execute` (predicates and oracle) and `post_judge` refused no source the existing pipeline generated, in any trial (D1). The detecting power of the deterministic levels is measured on injected mutants only (D2, M2).
- What makes the existing pipeline's generator write the defect of E3 more often than a general agent (E8) is not measured.
- Inside a producing leaf only the wrapper's tool calls are recorded; a correction the leaf made between two calls is not observable (D1).
- Stage D compares a variant with the reference on host-generated inputs drawn from the valid domain the `spec` states. No `spec` format states that domain in a form the host reads.

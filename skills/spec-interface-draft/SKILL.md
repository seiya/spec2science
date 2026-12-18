---
name: spec-interface-draft
description: Use this to draft the published surface of a `component` or `problem` node — the published `operation_id` list of §5 of its `controlled_spec.md` and its §5.1 — from the rest of the `spec` and its direct dependencies, or to assess an existing surface after the `spec` or a dependency changed. An operator runs it, alone or with an interactive coding agent, outside orchestration. The draft is written into the working tree; the operator reviews the diff and commits it. It is not a workflow phase, and §5.1 stays required for certification.
---

# Spec Interface Draft

## Purpose
Produce a draft of the published surface of one `node` for its operator to review: which operations a caller invokes separately, their names, and for each the order, names, types, precision, ranks, extents and `intent` of its arguments. The rest of the `spec` is the authority on what the node computes; the draft adds nothing to it.

This flow belongs to the `Spec` phase (`docs/workflow/phases/phase_00_spec.md`): no phase of the workflow runs it and no leaf reads it. `Compile` reads §5 and §5.1 of a node and requires both complete; a node whose surface this flow drafted is certified on the surface its operator committed, exactly as a node whose surface was written by hand. The person who commits the draft is its author. The workflow does not design a surface itself: that design was not adopted (`docs/design/three_phase_workflow.md` §Delegated ABI: not adopted).

## Scope
- The flow writes two parts of the target `controlled_spec.md`, together **the draft**: the sentence of §5 that lists the published `operation_id`s, and §5.1 — the signature block and the prose before it, which states for each array argument which element is which (the signature block carries no lower bound, so element 1 is the first, and it has no field for this).
- `component` and `problem`. §5 of a `problem` is its integration algorithm, which is the operator's input: the flow changes no other part of it. The published names, the `__step` / `__init` form and the rules on members are those of §5 "Integration algorithm" and item 4 of `docs/CONTROLLED_SPEC.md` §Required sections of a `problem spec`.
- Out of scope: editing any other part of `controlled_spec.md` (the update rules and compatibility policy of §5, and §0 `spec_version`, included), `tests.md`, `deps.yaml`, the catalog, verification code (private-suite controls, `oracle adapter`), and the `profile` and `infrastructure` kinds.

## Canonical sources
This skill restates none of the formats. Each rule is owned by:
- `docs/CONTROLLED_SPEC.md` — §5 and the §5.1 signature block (its form is under §Required sections of an `infrastructure spec`, "5.1 Canonical interface block", which the `component` and `problem` shapes apply), the update rules and compatibility policy §5 states, the `problem` rules on `__step`, `__init` and members, and what a refusal is (§Basic policy).
- `docs/SPEC.md` — the placement of a `spec` (§Operations Rules: `spec/<spec_kind>/<domain>/<family>/<spec_id>/`), the naming rules and the shortest identifier limit a declared language backend sets (requirement 4), and the spec input check that follows any change of a `spec`.
- `docs/workflow/phases/phase_01_test_contract_ir_schema.md` — the driver calls each operation and reads its logical result (the drive's `result`).
- `docs/BACKEND_BOUNDARY.md` — the draft is target-free: it holds no file extension, keyword, statement grammar or other spelling of a target language.

When a rule below and a canonical source disagree, the canonical source wins.

## Input
- The target `controlled_spec.md`, and its `deps.yaml`.
- The mode, chosen by the operator:
  - `design` — §5.1 is missing or incomplete.
  - `assess` — §5 and §5.1 are complete, and the `spec` or a dependency changed since they were written. The operator states what changed.
- The whole `controlled_spec.md` of each direct dependency, its §5.1 included. The direct dependencies are the `component`s and `problem`s `deps.yaml` declares, each `profile` it adopts, and each `component` such a `profile` selects. Locate each in the Project with `find <Project root>/spec -type d -name <spec_id>`; the catalog is not needed.
- Nothing else. Do not read `tests.md` of any node, generated source, `workspace/`, an earlier draft, or a run record: the surface serves the computations the `spec` states, not the cases written for an earlier surface or a precedent.

## Procedure
1. **Read the target `spec` whole, then each direct dependency whole.** §3 of a `component` (or §5 of a `problem` and the `component`s it calls) states the computations. The refusals are the invalid inputs the `spec` treats as an error: §4 of a `component`; on a `problem`, wherever its `spec` states them (§5, §6, §7).
2. **Collect the pins.** A pin is any operation, operation name, argument or signature the `spec` already states, in any section: §5 and §5.1, and also a §2 or §3 that names an operation or lists its arguments (`docs/CONTROLLED_SPEC.md` has §3 state its equations per published operation). Every pin stays as stated.
3. **Decide the surface** (`design`), or decide whether the existing surface still serves the `spec` (`assess`):
   - Callers are the node's consumers, as far as the `spec` states what they need; the flow reads no consumer. Split the computations into operations so that a caller can obtain each computation it may need and supply every input that computation requires, and so that no operation requires an input its computations do not use — except an input a refusal concerns for that operation, and, on a `problem`, the time step and the time, which `docs/CONTROLLED_SPEC.md` requires as `in` arguments of `__step` whether or not the step reads them. A runtime input that only the host's time loop or initial state uses (an end time, a step rule, a restart interval, the initial condition) is not an argument of `__step`.
   - Every operation has exactly one logical `out` argument, its validity result, true when its inputs are valid: the driver reads it on every call, so an operation subject to no refusal has one too. An operation subject to a refusal receives every input that refusal concerns. When the `spec` does not say which operations a refusal applies to under the split chosen, say so in the answer.
   - The surface holds no case, no expected value, no criterion, no algorithm and no restatement of a requirement: a reader of an operation reads the whole `spec`.
   - Real arguments take their precision from a module parameter whose value is `float64`, unless the `spec` states another precision.
   - Design this node's own surface only. A dependency's surface is given: do not restate it, and do not decide which of its operations this node calls; the generator chooses that.
   - Every published name and argument name stays within the shortest identifier limit of `docs/SPEC.md` requirement 4, and follows the naming rules and the `<spec_id>__` prefix of the canonical sources.
   - On a `problem`, whether `__init` is published follows the rule of `docs/CONTROLLED_SPEC.md` (a discrete initial state that is no closed form over the inputs, or a member that publishes `__init`). Decide it from the initial conditions the `spec` states (§3, §6), without reading `tests.md`. When the `spec` does not settle it, stop and ask the operator before writing the draft.
4. **Assessment (`assess`).** Given what changed, decide whether the existing operations still let a caller supply every input the `spec` now requires and obtain every result it promises. If they do, the answer is `retain` and the surface is unchanged. If they do not, the answer is `revise`: name each requirement the old surface cannot serve, and change the surface keeping every existing operation, name and argument where possible. A removal, a rename or an incompatible change is a breaking change: state it as one, since it needs a new `spec_version` and the migration of every caller under the compatibility policy §5 states.
5. **Contradictions (either mode).** When the `spec` requires what a pin cannot serve (an input a computation or refusal of the operation needs that the pin cannot receive, or a result it must return that the pin cannot return), or contradicts the `spec` of a dependency (for example, it restates a dependency's formula differently), the answer is `contradiction`: name the clause of each side and what conflicts, and do not write the draft. The operator resolves a contradiction in the `spec`.
6. **Write the draft** into the target `controlled_spec.md` in the working tree, for `design` and `revise`; for `retain` and `contradiction`, write nothing. Do not commit.
7. **Check the draft** from the framework root, without cost, with the absolute path of the target `controlled_spec.md`:

   ```
   PYTHONDONTWRITEBYTECODE=1 python3 -c 'from pathlib import Path; from tools.validate_pipeline_semantics import published_surface_violations as v; print(v(Path("<absolute path of controlled_spec.md>"), kind="<component|problem>", spec_id="<spec_id>"))'
   ```

   Repair the draft until it prints `[]`. A path that does not resolve, or a wrong `spec_id`, prints "§5 parsed 0 published operation_ids" exactly as a missing list does: on that message, check both before editing the draft. The check reads §5 against §5.1 and renders the signature block in every language a backend declares; it refuses a reserved word of a declared language and does not measure a name's length. It does not read a `problem`'s names: the workflow refuses a missing `__step` at `TestContract`, and the member rules at spec input — on a composite when it is launched, and on a member when a composite adopts it — so an extra operation on a `problem` that is no member passes every check of the node itself. On a `problem`, read the draft against those rules of `docs/CONTROLLED_SPEC.md` by hand.

## Output
- The draft in the working tree (step 6), and an answer to the operator:
  - `decision`: `design`, `retain`, `revise` or `contradiction`;
  - the reason: which computations each operation serves, and how the refusals are made; for `retain` / `revise`, why the old surface does or does not serve the current `spec`;
  - for `revise`, each requirement the old surface cannot serve (clause and the input or result), whether the change is breaking, and every sentence outside the draft that the change makes stale (its section, and what it states);
  - for `contradiction`, each clause in conflict and what conflicts;
  - each refusal whose operation the `spec` leaves open (step 3), and a §5 that states no update rules or compatibility policy;
  - the output of the check of step 7.

## Operations Rules
- Run the flow on a tree whose other edits to the target are committed, so that `git diff` shows the draft alone. The operator reviews that diff before committing. Points the draft is weakest on: an argument no computation uses, the split of computations into operations (which differs between families of nodes), and the element mapping of each array.
- The operator corrects every sentence the answer lists as stale, writes a missing compatibility policy, and commits a breaking `revise` only with the new `spec_version` and the migration of its callers in the same change. The flow changes none of these.
- After the surface is committed, the operator writes or updates `tests.md`, the private-suite controls and the `oracle adapter` against it, runs the spec input check (`skills/spec-input-check`, required by `docs/SPEC.md` §Operations Rules), and registers a new `spec` in the catalog before certifying it.

## Decision Criteria
- The check of step 7 prints `[]`, and on a `problem` the draft follows the `__step` / `__init` and member rules.
- Every pin is unchanged, or the answer is `contradiction`.
- `git diff` of the target shows the draft alone.
- Every operation has one logical validity result, and every refusal can be reported by an operation that receives its inputs.

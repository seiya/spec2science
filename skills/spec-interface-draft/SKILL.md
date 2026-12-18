---
name: spec-interface-draft
description: Use this to draft the published surface of a `component` or `problem` node — the published-surface paragraph of §5 of its `controlled_spec.md` and its §5.1 signature block — from the rest of the `spec` and its direct dependencies, or to assess an existing surface after the `spec` or a dependency changed. An operator runs it, alone or with an interactive coding agent, outside orchestration. The draft is written into the working tree; the operator reviews the diff and commits it. It is not a workflow phase, and §5.1 stays required for certification.
---

# Spec Interface Draft

## Purpose
Produce a draft of the published surface of one `node` for its operator to review: which operations a caller invokes separately, their names, and for each the order, names, types, precision, ranks, extents and `intent` of its arguments. The rest of the `spec` is the authority on what the node computes; the draft adds nothing to it.

This flow belongs to the `Spec` phase (`docs/workflow/phases/phase_00_spec.md`): no phase of the workflow runs it and no leaf reads it. `Compile` reads §5 and §5.1 of a node and requires both complete; a node whose surface this flow drafted is certified on the surface its operator committed, exactly as a node whose surface was written by hand. The person who commits the draft is its author. The workflow does not design a surface itself: that design was not adopted (`docs/design/three_phase_workflow.md` §Delegated ABI: not adopted).

## Scope
- `component`: the published-surface paragraph of §5 (the published `operation_id` list) and §5.1.
- `problem`: §5 of a `problem` is its integration algorithm, which is the operator's input. The flow writes the published-surface paragraph of §5 and §5.1, and changes no other part of §5. The published names, the `__step` / `__init` form and the rules on members are those of §5 "Integration algorithm" and item 4 of `docs/CONTROLLED_SPEC.md` §Required sections of a `problem spec`.
- Out of scope: editing any other part of `controlled_spec.md` (§0 `spec_version` included), `tests.md`, `deps.yaml`, the catalog, verification code (private-suite controls, `oracle adapter`), and the `profile` and `infrastructure` kinds. Text elsewhere in the `spec` that names a published operation or argument (a signature restated in §2, an index-origin paragraph, an operation named in §3 or in a `problem`'s algorithm) is reported to the operator when the draft makes it stale (Output), not edited.

## Canonical sources
This skill restates none of the formats. Each rule is owned by:
- `docs/CONTROLLED_SPEC.md` — §5 and the §5.1 signature block (its form is under §Required sections of an `infrastructure spec`, "5.1 Canonical interface block", which the `component` and `problem` shapes apply), the update rules and compatibility policy §5 states, and the `problem` rules on `__step`, `__init` and members.
- `docs/SPEC.md` — the placement of a `spec` (§Operations Rules: `spec/<spec_kind>/<domain>/<family>/<spec_id>/`), the naming rules, and the spec input check that follows any change of a `spec`.
- `docs/workflow/CODEGEN_BUNDLE_CONTRACT.md` — the bound on an identifier's length and its grammar, which are the language backends' (`IDENTIFIER_MAX`, `IDENTIFIER_PATTERN`).
- `docs/BACKEND_BOUNDARY.md` — the draft is target-free: it holds no file extension, keyword, statement grammar or other spelling of a target language.

When a rule below and a canonical source disagree, the canonical source wins.

## Input
- The target `controlled_spec.md`, and its `deps.yaml`.
- The mode, chosen by the operator:
  - `design` — §5.1 is missing or incomplete. An operation and a signature §5 / §5.1 already state are **pins**.
  - `assess` — §5 and §5.1 are complete, and the `spec` or a dependency changed since they were written. The operator states what changed.
- The whole `controlled_spec.md` of each direct dependency, its §5.1 included. The direct dependencies are the `component`s and `problem`s `deps.yaml` declares, each `profile` it adopts, and each `component` such a `profile` selects. Locate each at `spec/<spec_kind>/<domain>/<family>/<spec_id>/` of the Project (`find spec -type d -name <spec_id>`); the catalog is not needed. When a dependency's `spec_version` there is outside the constraint the target declares for it, say so in the answer.
- Nothing else. Do not read `tests.md` of any node, generated source, `workspace/`, an earlier draft, or a run record: a surface shaped by the tests or by a precedent is the intermediary the draft must not be.

## Procedure
1. **Read the target `spec` whole, then each direct dependency whole.** §3 of a `component` (or §5 of a `problem` and the `component`s it calls) states the computations. The refusals are the invalid inputs the `spec` treats as an error (`docs/CONTROLLED_SPEC.md` §Basic policy): §4 of a `component`; on a `problem`, wherever its `spec` states them (§5, §6, §7). Below, "the refusals" means these.
2. **Decide the surface** (`design`), or decide whether the existing surface still serves the `spec` (`assess`):
   - Callers are the node's consumers: other nodes and drivers. Split the computations into operations so that a caller can obtain each computation it may need and supply every input that computation requires, and so that no operation requires an input its computations do not use — except an input a refusal concerns for that operation.
   - Every refusal is expressible: an operation subject to a refusal receives every input that refusal concerns and reports it through its logical validity result, an `out` argument that is true when the inputs are valid. An operation has one validity result for all its refusals (a `problem`'s `__step` has exactly one logical `out`, `docs/CONTROLLED_SPEC.md`).
   - For every array argument, its `meaning` states which element is which (for example, "element 1 is the left end face", "element k is cell k - 1 - ng"): the signature block carries no lower bound, so element 1 is the first.
   - The surface holds no case, no expected value, no criterion, no algorithm and no restatement of a requirement: a reader of an operation reads the whole `spec`.
   - Real arguments take their precision from a module parameter whose value is `float64`, unless the `spec` states another precision.
   - Design this node's own surface only. A dependency's surface is given: do not restate it, and do not decide which of its operations this node calls; the generator chooses that.
   - Names, their length bound, reserved words and the `<spec_id>__` prefix follow the canonical sources. The check of step 7 refuses a reserved word of a declared language and does not measure a name's length.
   - On a `problem`, whether `__init` is published follows the rule of `docs/CONTROLLED_SPEC.md` (a discrete initial state that is no closed form over the inputs, or a member that publishes `__init`). Decide it from the initial conditions the `spec` states (§3 runtime inputs, §6 runtime input contract), without reading `tests.md`; when the `spec` does not settle it, say so in the answer.
3. **Pins (`design`).** Every pinned name stays, with exactly its pinned signature. If a pinned signature cannot serve the `spec` — it cannot receive an input a computation or refusal of that operation needs, or cannot return a result it must return — do not design around it: the answer is `contradiction`.
4. **Assessment (`assess`).** Given what changed, decide whether the existing operations still let a caller supply every input the `spec` now requires and obtain every result it promises. If they do, the answer is `retain` and the surface is unchanged. If they do not, the answer is `revise`: name each requirement the old surface cannot serve, and change the surface keeping every existing operation, name and argument where possible. A removal, a rename or an incompatible change is a breaking change: state it as one, since it needs a new `spec_version` and the migration of every caller under the compatibility policy §5 states. The flow does not change `spec_version`; the operator does, with the migration.
5. **Contradictions (either mode).** When the `spec` contradicts a pin, or contradicts the `spec` of a dependency (for example, it restates a dependency's formula differently), the answer is `contradiction`: name the clause of each side and what conflicts, and do not write a surface. The operator resolves a contradiction in the `spec`.
6. **Write the draft** into the target `controlled_spec.md` in the working tree: for `design` and `revise`, the published-surface paragraph of §5 and §5.1; for `retain` and `contradiction`, nothing. Do not commit.
7. **Check the draft** from the framework root, without cost:

   ```
   PYTHONDONTWRITEBYTECODE=1 python3 -c 'from pathlib import Path; from tools.validate_pipeline_semantics import published_surface_violations as v; print(v(Path("<controlled_spec.md>"), kind="<component|problem>", spec_id="<spec_id>"))'
   ```

   Repair the draft until it prints `[]`. This check reads §5 against §5.1 and renders the signature block in every language a backend declares. It does not read a `problem`'s names: the workflow refuses a missing `__step` at `TestContract`, and the member rules at spec input only when the node is a member of a composite, so an extra operation on a `problem` passes every check of the node itself. On a `problem`, read the draft against those rules of `docs/CONTROLLED_SPEC.md` by hand.

## Output
- The draft in the working tree (step 6), and an answer to the operator:
  - `decision`: `design`, `retain`, `revise` or `contradiction`;
  - the reason: which callers need which operations separately, and how the refusals are made; for `retain` / `revise`, why the old surface does or does not serve the current `spec`;
  - for `revise`, each requirement the old surface cannot serve (clause and the input or result), and whether the change is breaking;
  - for `contradiction`, each clause in conflict and what conflicts;
  - for every operation, the `meaning` of each argument (step 2), unless the §5.1 block itself carries it;
  - every sentence outside the published-surface paragraph of §5 and §5.1 that the draft makes stale (its section, and what it states), and, for a breaking `revise`, that `spec_version` is still the old one;
  - the output of the check of step 7.

## Operations Rules
- The operator reviews the draft with `git diff` before committing it. Points the draft is weakest on: an argument no computation uses, the split of computations into operations (which differs between families of nodes), and the element mapping of each array.
- After the surface is committed, the operator writes or updates `tests.md`, the private-suite controls and the `oracle adapter` against it, runs the spec input check (`skills/spec-input-check`, required by `docs/SPEC.md` §Operations Rules), and registers a new `spec` in the catalog before certifying it.
- The operator corrects the stale sentences the answer lists before committing. A `revise` that is breaking is committed only with the new `spec_version` and the migration of its callers in the same change.

## Decision Criteria
- The check of step 7 prints `[]`, and on a `problem` the draft follows the `__step` / `__init` and member rules.
- Every pin is unchanged, or the answer is `contradiction`.
- The flow changed nothing but the published-surface paragraph of §5 and §5.1 (`git diff`), and its answer lists every stale sentence elsewhere.
- Every refusal can be reported by an operation that receives its inputs.

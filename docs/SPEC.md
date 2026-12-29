# Overall specification: a document-driven framework that generates procedure groups and a runner for weather/climate computation

## Final goal
Using the `Controlled Spec` and `tests` as the canonical source, generate, at operable quality, the procedure groups (`model`) that implement the computation task defined by each `spec` on hardware such as `CPU` / `GPU`, and the `runner` responsible for input/output, execution, and judgment coordination.

## Scope
### In scope
- Input: the natural-language-centric `Controlled Spec` (physics / algorithm definition) and `tests` (verification input / judgment profile)
- Output: execution code (`model` + `runner`) and judgment artifacts (`perf.json` / `verdict.json` / `aggregate_verdict.json` / `summary.json`)
- Operation: iterative operation of the core workflow `Spec -> Compile -> TestContract -> Generate -> SourceReview -> Build -> Validate`. As optional flows, `Tune` (implementation-discretion variant exploration) and `Promote` (promotion to the official version) are handled via separate paths.
- Hardware: includes `CPU` / `GPU` (`Phase 0` is `CPU` reference, extending to `GPU` afterward)
- The canonical source format for the `Controlled Spec` and `tests` is `Markdown`, and items that can be uniquely defined in natural language are described in prose.

### Out of scope (at this time)
- Guaranteeing bitwise agreement
- Fully automatic discovery of scientific validity (the validity definition is provided by a human)

## Invariant principles
1. The document is the canonical source. The `Controlled Spec` and `tests` must be interpretable standalone by a domain researcher and deterministically convertible into judgment input.
2. Validity assurance is done at the exit. Accept the non-reproducibility of the `LLM` as a premise, and guarantee final quality by a judgment based on the execution result.
3. Separate the `model` responsible for physics computation from the `runner` responsible for input/output and judgment coordination.

## Anti-fraud principles (overall specification)
1. Forbid generating `dummy` output for the purpose of passing `tests` or advancing the workflow.
2. When a phase input is insufficient, stop the relevant phase with `fail`, and forbid guessed completion or placeholder completion.
3. On a phase failure, an artifact must not be artificially generated for the purpose of satisfying the start condition of a downstream phase.
4. Without an explicit specification, forbid referencing the content of past workflow output (past `ir_id` / `pipeline_id` / `source_id` / `binary_id` / `run_id`).
5. A violation of these principles is a specification violation, and invalidates the relevant workflow execution.

## Operational principles (Spec-First)
1. Change a physics specification by updating the `Controlled Spec` first, then reflecting it into the implementation.
2. Reflect changes to experiment conditions / judgment conditions by updating `tests`.
3. Do not change a physics specification by directly modifying only the implementation.
4. Do not proceed with a provisional implementation for an unjudgeable or ambiguous specification; send it back to `Spec` and resolve it.

## Handling of the LLM (overall principles)
- The `LLM` is interchangeable regardless of model type.
- An `LLM`-using stage iterates `generate -> verify -> regenerate`, and finalizes the artifact only after verification passes.
- The `verifier` must be executed in a context independent of the `generator` (a separate session or a separate agent).
- In-stage `verify` aims to confirm structural / contract / traceability consistency, and does not substitute for the final assurance of physical validity.
- An `LLM`-using stage produces `<stage>_meta.json` (`ir_meta.json` for `TestContract`, `source_meta.json` for `Generate`, `review_meta.json` for `SourceReview`, `validate_meta.json` for `Validate`) as a required output.
- The required items of the metadata are `attempt_count`, `verification_status`, `last_fail_reason`, `context_isolated`, and `debug_mode`. When `context_isolated=false`, `constraint_reason` is required.
- The default for `debug_mode` is `false`. Only when `debug_mode=true` is saving failed-attempt artifacts permitted, recording `retained_failed_attempts` and the storage location.

## Architecture policy
- The core workflow generates a **single structural IR (`spec.ir.yaml`)** in the `TestContract` phase. The stages from `Generate` onward treat the IR as the canonical source for the calling interface, the cases and the I/O contract; the generator of a `component` or `problem` is shown its interface part alone (`interface.yaml`). `Generate` and `SourceReview` alone also read `controlled_spec.md`: `Generate.generate` takes the algorithm from it, and the model `SourceReview.verify` reviewer judges the source against it ([issue #724](https://github.com/seiya/spec2science/issues/724); `docs/workflow/phases/phase_02_generate.md`, `docs/workflow/phases/phase_02_source_review.md`).
- `spec.ir.yaml` integrates and holds the following 3 sections (plus `public_api` on a `component` or `infrastructure` node). It names no implementation target: the toolchain, hardware, parallel backend and harness are the target profile's (`docs/IMPL_PLAN_SPEC.md`), and a TestContract reply that carries an `impl_defaults` section is refused by the host (until R4-a PR-3, issue #284, the IR carried one):
  - `case`: the determined values of runtime input (with `sweep` already expanded).
  - `io_contract`: the verification contract. It holds `raw_requirements.required_evidence` / `tests` / `predicates`.
  - `dependency`: the LLM-authored `node_key` + `direct_deps[]` only (the directly-read edge). The derived closure/topo graph (`all_nodes` / `transitive_deps` / `topo_level`) is conductor-authored to the `<ir_ref>/dependency_graph.json` sidecar, not the IR.
- The physics algorithm (A) is determined by the `Controlled Spec`, which `Generate` reads; the IR restates no algorithm (issue #737). Case dependence is held by the `case` section.
- **Implementation discretion (B) is held outside the IR**: the target profile (`spec/targets/<target_id>.yaml`) fixes the target, and the CodegenBundle's `target_lowering_plan`, authored by `Generate`, fixes how the computation is lowered onto it (`docs/IMPL_PLAN_SPEC.md`). In the core workflow both are fixed values. Exploring implementation discretion is the responsibility of the optional flow `Tune`, which treats `spec.ir.yaml` and the target profile as invariant (`docs/TUNING_WORKFLOW.md`). Its result is a person's recommendation to `Generate`, `tuning/<target_id>.md` in the node's directory, which `Generate` reads when it exists (§5 there).
- Whether `raw` primary evidence is required is managed in `io_contract.raw_requirements.required_evidence` of `spec.ir.yaml`, and a fixed computation style or fixed evidence composition must not be uniformly required.
- By holding the physics algorithm (A) in the target-free IR and implementation discretion (B) in the target profile and the lowering plan, both physics reproducibility and Tune exploration are achieved.

## Large-scale spec operation design
### Purpose
- While maintaining per-problem `spec`, make reusable physics operations the canonical source per `component`.
- Manage only interchangeable units as `spec`, and prevent over-division.
- Maintain identifier / dependency / artifact traceability even as the generation targets increase.

### Scope
- The `spec` kinds (`problem` / `component` / `profile` / `infrastructure`) and their dependency hierarchy
- The naming rules for `spec` / `component` / `operation`
- Inter-`spec` dependency declaration and registry consistency
- The placement rules for official-version artifacts (`releases/`)

### Requirements
1. A `spec` requires `spec_kind`, and the value allows only `problem` / `component` / `profile` / `infrastructure`. (`infrastructure` is the R1 harness kind: a per-`(language, hardware)` target node that the workflow generates + certifies to supply the shared runner plumbing every physics node's runner is built against — humans author only its `controlled_spec.md` / `tests.md` / `deps.yaml`, like any other `spec`.)
2. A `spec` requires the following hierarchy.

```text
spec/
  registry/
    spec_catalog.yaml
  libraries/
    <library_id>.yaml
  physics/
    <domain>/
      <family>/
        <physics_id>/
          r<N>/
            physics.md
            tests.md
  problem/
    <domain>/
      <family>/
        <spec_id>/
          controlled_spec.md
          tests.md
          deps.yaml
  component/
    <domain>/
      <family>/
        <spec_id>/
          controlled_spec.md
          tests.md
          deps.yaml
  profile/
    <domain>/
      <family>/
        <spec_id>/
          controlled_spec.md
          deps.yaml
  infrastructure/
    <domain>/
      <family>/
        <spec_id>/
          controlled_spec.md
          tests.md
          deps.yaml
releases/
  registry/
    component_catalog.yaml
  <spec_kind>/
    <domain>/
      <family>/
        <spec_id>/
          <target_id>/
            <release_id>/
```

   Both trees sit under the Project root (`docs/GLOSSARY.md` §14): a Project root holds `spec/component/`, `spec/infrastructure/`, `spec/libraries/`, `spec/physics/` (when it declares a physics revision, requirement 19), `spec/problem/`, `spec/profile/`, `spec/registry/`, `spec/targets/` and `releases/`. `spec/schema/` is a framework directory, read from the framework root, and a Project needs no copy of it. The State of a run — `workspace/`, `llm.yaml` and `sites.yaml` — also sits under the Project root and is not tracked: a Project's `.gitignore` lists all three. No tool creates a Project.

3. Make the definitions of `domain` and `family` match the "`spec` classification vocabulary" in `GLOSSARY.md`.
4. `spec_id` must be unique within the repository, and requires the form `^[a-z][a-z0-9_]{2,63}$` and a length of **at most 55 characters**. The 55-character bound keeps the identifiers derived from it (`<spec_id>_model` / `<spec_id>_runner`) within the shortest identifier limit a declared language backend sets (`bundle_facts.IDENTIFIER_MAX`; the `fortran` value and its source are [BUNDLE_BINDING.md](backends/language/fortran/BUNDLE_BINDING.md) §2), less the room its role suffixes take: each language backend states that bound as `bundle_facts.SPEC_ID_MAX`, and the gate (`tools/spec_input_gates.py` `max_spec_id_len`) takes the minimum over the declared languages (55 today, the `fortran` backend's). It is checked at **spec-input**, before any phase runs, for the target `spec` and for every member of a `--with-deps` dependency closure alike — a `profile` is out of scope, because nothing is generated from its `spec_id`; an over-length `spec_id` is an error there and is resolved only by a rename (re-authoring the `IR` or the source cannot resolve it). The bound is asked of every declared language rather than of the run's target, because a `spec_id` names the node for every target it may be built for (and the conductor's per-node gate has no target to ask); a backend with a smaller `SPEC_ID_MAX` lowers it, and it does not enter the name grammar above.
5. `tests.md` allows placing only 1 file per `spec`. A `profile spec` carries NONE: nothing is generated or executed for it, so there is nothing for a test to be about (issue #175).
6. `component_id` requires the form `^[a-z][a-z0-9_]{2,63}$`, and the recommended form is `<domain>_<family>_<operator>_<dim>d_<scheme>`. A `component spec`'s `component_id` is its `spec_id`, so the 55-character bound of requirement 4 applies to it as well.
7. `operation_id` requires the form `<component_id>__<action>`.
8. The published names of the generated code require compatibility management, and a change that breaks `major` compatibility is separated into a different name.
9. Every `spec` declares its dependencies in `deps.yaml`, and direct path references (relative `import`) are forbidden. **No `spec` declares an `infrastructure` (R1 harness) dependency**, whatever its `spec_kind`: `deps.yaml` has no `infrastructure:` section. The harness is an attribute of the target profile (`spec/targets/<target_id>.yaml` `harness`), and the host adds the target's harness as a direct dependency of every non-`infrastructure` `node` built for that target (`docs/GLOSSARY.md` §1 `infrastructure spec`); an `infrastructure spec` authors its own self-test runner. Like the `spec_id` bound of requirement 4, this is checked at **spec-input**, before any phase runs, for the target `spec` and for every member of a `--with-deps` dependency closure alike; a declaration is refused there as `infrastructure_dependency_declared_in_deps` and is resolved only by editing `deps.yaml`. A `profile` reaches neither capture point — it is refused as a target and expanded away before it is visited as a closure member — so a declaration inside it is refused where the expansion happens instead, at the `Compile` start of every adopting `spec` (`profile_declares_infrastructure`). Until R4-a PR-3 (issue #284) the rule was the reverse: every `spec` that builds declared exactly one `infrastructure` dependency. The `dependencies` block holds the required keys `components` and `profiles` and the optional keys `problems`, `libraries` (requirement 16) and `physics` (requirement 19). A `problems:` entry is admitted only on a `problem spec`, the kind read from `spec/registry/spec_catalog.yaml` (`problem_dependency_on_non_problem`), and only for a member whose own §5.1 procedure names are exactly `<member>__step`, or `<member>__step` and `<member>__init` (`problem_dependency_surface_not_step_or_init`), and a member that publishes `__init` only on a `spec` whose own §5.1 publishes `__init` (`problem_dependency_init_not_published`); all three are checked at **spec-input** for the target `spec` and for every member of a `--with-deps` dependency closure, the two member rules for the target `spec` additionally at launch, before any preflight, and a `problems:` entry inside a `profile` is refused as `profile_declares_problem` at the `Compile` start of every adopting `spec`, and on a `--with-deps` run already at launch, as the `reason_code` of `dependency_closure_unresolved`.
10. A `problem spec` must have a direct `component` or `problem` set — `component`s declared in its own `deps.yaml` or selected by a `profile` it adopts, `problem`s declared under `problems:`, or any combination. A `component` has exactly ONE source: one an adopted `profile` selects is not declared again by the adopting `spec`, and declaring it twice is refused at closure resolution.
11. Unregistered dependencies, unimplemented dependencies, and compatibility-violating dependencies are not allowed.
12. `releases/registry/component_catalog.yaml` holds the per-`component` responsibility, the published `operation`, compatibility information, and implementation state.
13. Each `tests.md` must define at least 1 `L0` test. (A `profile spec` has no `tests.md` — requirement 5.)
14. Official-version artifacts must not be placed under `spec`. The storage location requires `releases/<spec_kind>/<domain>/<family>/<spec_id>/<target_id>/<release_id>/`: a release is of one `node` built for one `target profile` (issue #284).
15. The granularity decision requires the following criteria.
- Replaceability: make only a boundary where there is a decision to replace it independently into a `component spec`.
- Contract independence: divide only a unit whose input/output contract, preconditions, and failure conditions can be described standalone.
- Verification independence: divide only a unit for which an independent pass/fail condition can be defined in `tests.md`.
- Internal-only functions: forbid making internal `helper` groups that are not externally published into an independent `spec`.
16. A `spec` whose sources reach an `external library` (`docs/GLOSSARY.md`) declares it in `deps.yaml` under `dependencies.libraries`, as a list of `{library_id: <id>}` entries, each id once. The entry names no `node` and adds no member to the dependency closure. Every id names a declaration `spec/libraries/<library_id>.yaml`, written by a person, of the closed shape below; a missing or malformed declaration and a malformed `libraries` list are refused as `library_declaration_invalid` before any phase runs, on every run (a TestContract-only one included), for every `spec` of the closure. Where an operator has a library installed is site data (`docs/ORCHESTRATION.md` §Execution sites), never part of the declaration.

    ```yaml
    library_version: 1
    library_id: <library_id>     # equal to the file's name
    language: <language>         # a declared `language` value: the language whose sources may reference the library
    modules: [<module>, ...]     # the modules a declaring source may use; may be empty
    procedures: [<name>, ...]    # the external procedures a declaring source may call; may be empty
    link: [<link name>, ...]     # the link names, in link order; at least one
    ```

    Each list holds distinct non-empty strings, and no other key is admitted (`tools/external_library.py` `load_declaration`). A `libraries:` key inside a `profile spec` is refused as `profile_declares_libraries` at the Compile start of every adopting `spec`: a profile selects components only. The symbol checks of `Build` read the exports of the files the link names resolve to, and of nothing those files load: list a library the declared one loads in turn under `link:` too when a node must neither call nor replace it. The host passes the link names on as opaque tokens; what they mean to a linker is the target compiler's (`docs/BACKEND_BOUNDARY.md`).

17. A `node` may declare an `oracle` (`docs/GLOSSARY.md`): existing code its generated variant is compared with (issue #680). The declaration sits in the `node`'s own directory, beside its three files, as `oracle/oracle.yaml`, with the `oracle adapter` — the person-written source that publishes the `node`'s §5.1 surface and calls the existing code — beside it under any name; a `node` with no `oracle/` directory declares none. It is read before any phase runs (`docs/RUNBOOK.md` §0-1, "Refused at startup — external libraries"): by a run of the `node` that reaches `Build`, and, for a `node` that is a member of another's closure, by every run of that other `node` that goes past `TestContract`, since its members are driven to `Validate`. A TestContract-only run, and a run of the `node` itself that stops at `Generate`, do not read it. Such a run reads its `language` first, and a declaration of another language than the target's is not read further. A malformed declaration is refused there as `oracle_declaration_invalid`: one whose `language` cannot be read (no `oracle.yaml` in the directory, a document that does not parse, no string `language`) on a target of any language, and any other defect on a target of its language.

    ```yaml
    oracle_version: 1
    language: <language>          # the language of the targets the oracle applies to
    source: <file name>           # the adapter, in the oracle/ directory
    origin: "<repository, revision, files>"   # optional free text
    builds:
      - id: <build id>            # [a-z0-9_]+, unique
        libraries: [<library_id>, ...]   # external libraries of the same language (requirement 16); may be empty
        cases: [<case_id>, ...]   # optional; at most one build omits it and takes every other compared case
    ```

    No other key is admitted (`tools/oracle.py` `load`), and a library of another language than the oracle's is refused. `Build` builds each build of a declaration that applies (`docs/workflow/phases/phase_03_build.md`); a build links its `libraries` beside the closure's (requirement 16). `Validate.execute` runs it on the compared cases of a run whose own tests pass and compares it with the run (`docs/workflow/phases/phase_04_validate.md` §4-1). The compared cases are the cases the IR's cross-target predicates compare a comparand in that are not continuation cases (the `restart` line of `docs/TESTS.md` §Description format; the oracle runs no second pass, and the run's restart test holds each continuation equal to its base, [issue #709](https://github.com/seiya/spec2science/issues/709)); each goes to the build that names it, else to the one build that names none, and a named case the IR does not hold, a case named twice, and a compared case no build takes are refused (`tools/oracle.py` `case_plan`). Every compared case is compared: the declaration has no member that takes a case out of the comparison, and a build that names a continuation case is given nothing. The adapter is compiled under the target's flags and conforms to the target's `toolchain.standard`; no gate reads it, because no leaf writes it. An oracle is built and run at the `local` `execution site` only, and a run that reaches `Build` on a target mapped to a remote site is refused as `oracle_at_remote_site` whatever the oracle links.

18. A `node` may declare a `private verification suite` (`docs/GLOSSARY.md`; [issue #788](https://github.com/seiya/spec2science/issues/788) §2): cases, tests and predicates in the format of the IR, with reference values the predicates read and the candidate never sees, and control sources — whole bundles as a leaf would author them, of which, per language, exactly one fails no private test and each other names the private tests it must fail. On a `node` whose runner the leaf writes (an `infrastructure` harness), whose runner dispatches on the public case ids and would run none of the suite's, the suite also declares a driver per language: the runner every scoring of the `node` builds in place of the bundle's, which reads the suite's cases through the `node`'s published interface; on any other `node` the host renders the runner from the run IR and the suite declares none. The declaration sits in the `node`'s own directory, beside its three files, as `verification/suite.yaml`, with the control sources beside it; the module docstring of `tools/private_suite.py` is canonical for its keys and the checks it is held to. A suite is checked against the contract of the run that scores it, which the `TestContract` leaf writes anew on every run and in which it chooses every name `tests.md` leaves open. So every name a suite shares with that contract is one `tests.md` fixes: each state variable the suite reads or supplies in `initial_state`, each step-series name and grid coordinate it reads, each case input and `derived` value the contract reads in its `drive` or in its coordinates' extents (the suite's cases supply them), and each public case id the suite's `drive_as` names. A name only the suite reads (an input its own `derived` values read, a `reference` value, an input its own driver reads) is the suite's own and needs no entry in `tests.md`. The operator writes a shared name into `tests.md` before a suite uses it. A `node` declares a suite when its `verification/` directory exists, whatever it holds: a broken or empty declaration is a declared one that does not load, never an absent one. A declared suite binds the `node`'s `Validate` derivation key by its digest (`docs/ORCHESTRATION.md` 13d), so any edit, a tolerance included, re-validates the `node` and every `node` above it, and it is scored by `Validate.private_verify` (`docs/workflow/phases/phase_04_validate.md` §4-3). For a `node` that declares a suite, a run that reaches `Validate` refuses, at startup, a target on which the scoring cannot run confined and then a declaration that does not load (`docs/RUNBOOK.md` §0-1, "Refused at startup — `private_suite_unconfined`, `private_suite_invalid`"), and checks and calibrates the suite right after `TestContract`, before `Generate` is billed. A suite is scored only where the scoring runs confined: at the `local` `execution site` for a class that names no device, and at a remote site that declares `confine` in `sites.yaml` ([issue #921](https://github.com/seiya/spec2science/issues/921); `docs/ORCHESTRATION.md` §Execution sites). On any other target the node's `Validate` is held (`private_suite_unconfined`), so the node certifies on no such target, and neither does a node that depends on it there.

19. A `physics revision` (`docs/GLOSSARY.md`; [issue #865](https://github.com/seiya/spec2science/issues/865), `docs/design/physical_problem_and_methods.md`) states one physical problem apart from any method of solving it: `spec/physics/<domain>/<family>/<physics_id>/r<N>/physics.md` (the equations and assumptions, fields and units, domain, physical parameters, admissible initial and boundary data, and observables, under the unnumbered headings of `docs/CONTROLLED_SPEC.md` §Physics revision) and, beside it, a shared `tests.md` (the experiments and comparisons every method of the revision shares, in prose but for one block of the experiments' observation times, `docs/TESTS.md` §Shared test profile). A revision is not a `node`: nothing is generated, built or run for it. It is listed in the catalog's top-level `physics:` list, one entry `{physics_id, revision, physics_path, tests_path}` per revision, with a positive integer `revision` and the two paths repo-relative; the catalog records no hash of either file. The entry of a coupled problem also carries `roles: {<role>: {physics_id: <id>, revision: <N>}, ...}`, which binds each role of the problem (dynamics, a physical process) to the physics revision its method solves (`physics.md` states the same in prose; the host reads the roles from the catalog alone). A revision's `physics.md` is not edited once a method is certified against it: a changed physical problem is a new revision. An edit under the same revision is not refused, and it moves the keys of the phases of every method of the revision whose leaves are seeded the edited file (below; a default-shape `Generate` is seeded `physics.md` and not the shared `tests.md`), so none of those phases' certifications made before it is selected again.

    A `problem spec` whose `deps.yaml` carries `dependencies.physics: {physics_id: <id>, revision: <N>}` is a `method` of that revision. Its directory keeps its three files: `controlled_spec.md` holds §0 to §10 with §1 to §3 stating the discrete side only (the grid, the placement of variables, the treatment of boundaries) and nothing the physics revision states; `tests.md` is the method's own test profile, the only one whose lines the host reads (of the shared one it reads the observation-time block alone), and maps each experiment of the shared profile it realises to its cases (`experiment_cases:`, `docs/TESTS.md` §Description format). The pin names no `node` and adds no member to the dependency closure. A pin that is malformed, or names no catalog entry, more than one, or one whose files are not files under the Project root, is refused as `physics_pin_invalid` before any phase runs, on every run, for every `spec` of the closure (on `--with-deps` as `dependency_closure_unresolved` with `reason_code` `physics_pin_invalid`). A method of a coupled problem binds each role to a `problems:` member with `role: <role>` on the member's entry, and the same refusal, at the same points, takes a binding that, once any member carries `role:`, is not one member per role of the revision's `roles:` (a role bound twice, a member bound to two roles, a declared role left unbound, a role bound and not declared), a binding on a `spec` whose revision declares no `roles:` or that pins none, and a bound member that is not a method of the revision its role names: so a member rebound to a new revision, which its `version_constraint` alone would admit, does not serve the old one; `tools/run_configuration.py` checks the binding of the method it runs before it selects the method's certification (`docs/RUNBOOK.md` §3-2). A member without `role:` is not checked, and a `spec` none of whose members carries `role:` is not checked against `roles:` at all. `roles:` reaches no derivation key: it is checked on every run, and no leaf reads the catalog. The leaves of `TestContract`, `Generate` and `SourceReview` are seeded the revision in front of the method's own file: `physics.md` before `controlled_spec.md`, the shared `tests.md` before the method's (`tools/physics.py`); so the keys of those phases hold the hash of the files' bytes (`docs/ORCHESTRATION.md` 13d), and `Compile`, `Build` and `Validate`, which read neither, do not. A `spec` without the key is not a method and none of this applies to it.

### Design Policy
- A `problem spec` defines the integration scenario and guarantees the consistency of multiple `component`. A `problem spec` may compose other `problem`s: its `__step` calls each member's `__step` and its own direct `component`s, with call intervals and a process switched at run time as `in` arguments. This is the first form of the assembled model's driver.
- A `component spec` defines the reusable physics-operation contract and guarantees interchangeability and `API` stability.
- A `profile spec` defines the `component` selection rules and parameter constraints and manages operational differences. The selection is resolved at `Compile`, by the host, for the `node` that adopts the profile; a runtime selection among schemes belongs to the driver of the assembled model, itself a `spec`-driven `node`. A composing `problem` switches a process on and off at run time; selection among schemes of one role at run time is not yet defined. A `profile` is not a certified code `node` (`docs/design/simplification_program.md` §Premise statements, issue #175): no `phase` runs on one, no dependency closure schedules one, and running the workflow with a `profile` as its target is refused at launch.
- An operation shared across `spec` is managed independently as a `component`.

### Operations Rules
- When a `spec` is newly created, and whenever any of its three input files (`controlled_spec.md` / `deps.yaml` / `tests.md`) is updated, run the `spec-input-check` skill (`skills/spec-input-check/SKILL.md`) against it before the workflow is started. The check is read-only and advisory: it reports findings and never modifies the `spec`. A published surface (§5's `operation_id` list and §5.1) drafted by the `spec-interface-draft` skill (`skills/spec-interface-draft/SKILL.md`) is committed by the operator and checked the same way.
- The check is a pre-`TestContract` step that sits **outside** the phase sequence. It is not a `phase`, `tools/workflow_conductor.py` does not launch it, and it forms no part of any `step agent` / `substep agent` contract. The `spec` author runs it.
- Updating a `spec` also requires running the check against every `spec` that declares it as a dependency. A rename or a contract change is applied in lockstep across the dependent's `deps.yaml` and the prose of its `controlled_spec.md`, and a half-applied change is a contradiction that only the dependent's own check surfaces.
- When adding a new `spec`, registration into `spec/registry/spec_catalog.yaml` is required.
- The required items of `spec_catalog.yaml` are `spec_kind`, `domain`, `family`, `spec_id`, `spec_version`, `status`, `controlled_spec_path`, and `tests_path` — the last on every kind but `profile`, which has no `tests.md` (requirement 5).
- When the reuse boundary of a `problem spec` is changed, update `releases/registry/component_catalog.yaml` at the same time.
- While the implementation state of a `component` is `spec_defined_not_implemented`, set the depending `problem spec` to `status=draft`.
- `workspace/` is a working area for trial artifacts and must not be used as the canonical source for official-version artifacts.
- On promotion, add `official_releases` to the target `spec_id` of `spec_catalog.yaml`, recording `release_id`, `target_id`, `source_pipeline_id`, `source_source_id`, `source_binary_id`, `source_run_id`, `artifact_root`, `promoted_at`, and `status`. Promote is an optional flow separated from the core workflow.
- `official_releases` allows only 1 entry with `status=active` per `target_id` of each `spec_id`.
- The placement of a `spec` is canonically `spec/<spec_kind>/<domain>/<family>/<spec_id>/...`.

### Decision Criteria
- A `spec` whose input check reports a `blocker` must not be handed to the workflow. A `blocker` is resolved by re-authoring the `spec`; no `phase` can repair it. A `spec` that is structurally complete, registered, and free of ambiguity can still declare a test that cannot reach its `expected_outcome` — a swept case parameter that no rule reads, or a judged quantity no captured state enters — so a clean structural review is not a substitute for running the check.
- `CI` must `pass` the format verification of `spec_kind` / `spec_id` / `component_id` / `operation_id`.
- `CI` must `pass` the existence verification of each `spec`'s `tests.md` and the `L0`-test existence verification, over every `spec_kind` but `profile` (requirement 5: a `profile` has none, and one present there is the error).
- `CI` must `pass` the consistency verification between the `spec_ref` of `tests.md` and `controlled_spec.md`.
- For the dependency declaration of a `problem spec`, `CI` must `fail` unregistered, unimplemented, and compatibility-violating dependencies.
- `CI` must `fail` a missing required item of `spec_catalog.yaml` and `component_catalog.yaml`.
- `CI` must `fail` when the `artifact_root` of `official_releases` does not point under `releases/`.

## Success conditions (minimal)
- The structuring from the `Controlled Spec` into `spec.ir.yaml`, and further the conversion into the `model` and `runner` that implement each `spec`'s computation task, is reproducible.
- The responsibility boundary of `problem` / `component` / `profile` is maintained, and the dependency declarations are consistent with the registry.
- The artifact contract needed for physical-validity judgment and performance evaluation is reproducible in the core workflow.
- The optional flow `Tune` can explore the lowering plan (B), and can evaluate performance improvement while maintaining physical passing.

## References
- `CONTROLLED_SPEC.md`
- `TESTS.md`
- `WORKFLOW.md` (entry point) / `workflow/WORKFLOW_CORE.md` / `workflow/phases/`
- `PHYSICAL_VALIDATION.md`
- `GLOSSARY.md`

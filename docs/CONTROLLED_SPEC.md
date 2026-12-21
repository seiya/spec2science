# Requirements and format of the Controlled Spec (canonical source)

## Purpose
The `Controlled Spec` is the project's **sole physics-specification canonical source**, and must simultaneously satisfy the following.
- It can be read and understood by a domain researcher.
- It can be **deterministically** converted into the procedure groups (`model`) that implement the computation task defined by each `spec`, and the `runner` responsible for input/output, execution, and judgment coordination.
- It is **language-neutral throughout**. This is a requirement on the whole document, not on its published-surface block alone: every contract a `Controlled Spec` states — the published `operation_id` naming, the published signatures, the runner's emission format — is written in the neutral vocabulary this document defines, and the target language's spelling of it is produced downstream by the language backend. A `Controlled Spec` that names one implementation language's spellings is locked to that language and must be re-authored and re-certified to target another; `docs/BACKEND_BOUNDARY.md` cites this requirement as the one that governs `spec/`, and names the in-tree shortfall it does not yet fully meet.

## Role separation (most important)
This project divides the specification into the following 2 layers.

1. `Controlled Spec` (this document)
- The `Controlled Spec` has a `spec_kind` and is classified into the 4 kinds `problem` / `component` / `profile` / `infrastructure`.
- `problem` defines the equation system to be integrated and the runtime input contract, and references the dependent `component`, the dependent `problem` and the adopted `profile`. A `problem` that depends on `problem`s is an assembled model: its `__step` composes theirs.
- `component` defines the input/output contract of a reusable physics operation and the published `operation`.
- `profile` defines the selection rules and parameter constraints for a `component`. The selection is resolved at `Compile`, by the host, for the `node` that adopts the profile; a `profile` is not a certified code `node` (`docs/SPEC.md` §Design Policy, issue #175), so nothing is generated or executed for it.
- `infrastructure` (R1 harness) defines the shared runner plumbing (argv/case parsing, case-loop driver, the capture interface in the target's output format, the perf writer) as a certified node per `(language, hardware)` target, carrying no physics.

2. `tests` (`tests.md`)
- It describes the input conditions used in verification (initial conditions, execution conditions, case expansion) and the judgment thresholds.
- `tests` applies to `problem` / `component` / `infrastructure`. A `profile` has none: nothing runs for it, so there is nothing for a test to be about (`docs/SPEC.md` requirement 5).
- The description discipline uses `TESTS.md` as the canonical source and is defined natural-language-first.

Note:
- The execution module is not test-only. In production execution of scientific computation, the user can design the runtime input according to their purpose.
- `tests` is the document that defines, among that runtime input, the "default profile used for verification".
- Regardless of language, the output separates `model` (physics computation) and `runner` (execution / judgment coordination), with a structure in which the `runner` calls the `model`.

Boundary rules:
- Do not write the internal implementation procedure of a `component` in a `problem spec`. Define it by reference to `component_id` and `profile_id`.
- Do not write case-specific settings (`nx` sweep, `t_end`, the `case_id` group, etc.) in a `component spec`.
- Do not write the new introduction of an equation definition or conserved-quantity update expression in a `profile spec`.
- Do not write the discretization-scheme definition itself in `tests`.

## Basic policy (natural-language-first)
- The main vehicle of description is **natural language**.
- Limit structured blocks (`YAML` / `JSON` / tables) to **places that would be ambiguous with natural language alone**.
- For the `Markdown` math notation, use `$...$` for inline and `$$...$$` for block, and do not use `\(...\)` or `\[...\]`.
- Forbid completion of omissions by the `LLM` or a converter. Treat **a shortage as an error**.
- Fix the physics algorithm (A) in the `Controlled Spec`, and handle the execution algorithm (B) outside the `spec`: the target profile and the CodegenBundle's `target_lowering_plan` hold it (`docs/IMPL_PLAN_SPEC.md`).
- State a refusal of invalid input as the operation's logical result `false`, never as a stop of the program: the host-rendered driver records a `false` result and the tests judge the state it leaves ([issue #589](https://github.com/seiya/spec2science/issues/589)). A numerical-stability bound exceeded during the run (a CFL number above 1) is not a refusal: the operation performs its steps and the tests judge the state.

## Description format (fixed template)
Place **0. Meta information** at the top. The subsequent sections are fixed per `spec_kind`.

0. **Meta information (fixed at the top)**
- Required statement: state `spec_id`, `spec_version`, `status`, `spec_kind`, `domain`, and `family` at the top of the document.

### Required sections of a `problem spec`
1. **Problem definition**
- Required statement: state the target equations, conservative / non-conservative form, target variables, and physical assumptions in prose.

2. **Definition of variables and coordinates**
- Required statement: for each variable, state "name, meaning, placement, unit" in prose.
- Required statement: state the coordinate system and dimension in prose.

3. **Type definition of domain and boundary conditions**
- Required statement: state the domain type and the boundary-condition algorithm in prose.
- Required statement: state the items that are variable as runtime inputs (`runtime inputs`).
- Required statement: state that at verification time `tests` provides a partial profile of the runtime input.
- A boundary algorithm that fills ghost cells, or an operation that takes an array with ghost cells, states the clauses of §"Ghost-extended arrays" below that apply to it.

4. **Dependent `component` and adopted `profile`**
- Required statement: state the adopted `profile_id` and the `component_id` it selects, the application order, and the compatibility constraints.
- Required statement: for a `component` this `spec` declares DIRECTLY (one no adopted `profile` selects), state its compatibility constraint here as well. A `component` an adopted `profile` selects is not declared again in this `spec`'s own `deps.yaml` — it has exactly one source.
- Required statement, when this `spec` composes `problem`s (`deps.yaml` `problems:`): each member `problem_id`, its compatibility constraint, and what this `spec` takes from it. A member is admitted only when the procedure names of §5.1 of its own `Controlled Spec` are exactly `<member>__step`, or `<member>__step` and `<member>__init`; any further procedure is refused at spec-input (`problem_dependency_surface_not_step_or_init`). A `spec` whose member publishes `__init` publishes `__init` itself (`problem_dependency_init_not_published` at spec-input): its `__init` calls each such member's `__init`, its `__step` calls each member's `__step`, and a member's `__init` is named nowhere else in the model — not from `__step` or another procedure, not under a renamed import used elsewhere, not through a procedure pointer or an actual argument, not in another source file. The `Generate` gates hold that placement in the model source, and the member's `__init` result is the composite's to honour (§5).

5. **Integration algorithm**
- Required statement: state the `component` call order, data passing, and time-update order. In a `spec` that composes `problem`s, state the call order of the members and the components, and when each is called: a call interval and a process switched at run time are `in` arguments of `__step`, the interval compared against the driver's `step` (bound as an `in` integer, which holds the committed step count during the call) and the switch an `in` integer selector bound to a case input. On a node whose §6 states Exchanges, an exchange's interval is instead a rank-0 real `in` argument holding it in seconds, bound to a case input, from which `__step` takes $k = \mathrm{nint}(\mathrm{interval}/dt)$ steps; the host's step plan makes the interval a whole number of steps, so the physical interval stays the same at any admitted `dt`.
- Required statement: the published surface ([issue #589](https://github.com/seiya/spec2science/issues/589)). The published `operation_id`s are exactly `<spec_id>__step` and, when the discrete initial state is not a closed form `tests.md` can state over the inputs or a member `problem` publishes `__init` (item 4), `<spec_id>__init`, each a backtick span carrying the `<spec_id>__` prefix. `__step` advances the state by ONE step: every state array is an `inout` argument or an `in` / `out` pair, the time step `dt`, the time `t` and the runtime inputs are `in` arguments, exactly one logical `out` is its result, and it has no rank-0 real or integer `out`. `__init` computes the discrete initial state and the values derived from it (a time step, a step count) as `out` arguments, with its own logical result. The time loop is not the operation's: the host-rendered driver calls `__step` once per step from the IR's `drive` block (`docs/workflow/phases/phase_01_test_contract_ir_schema.md`). The driver also commits each logical update: it calls `__step` through work copies, keeps what a true result leaves and ends on the last committed state on a false one (`docs/workflow/RUNNER_OUTPUT_CONTRACT.md` §3); on a target whose parallel backend declares a launcher it combines the result over the ranks (`docs/backends/parallel/mpi/GENERATE_RULES.md`). `__step` commits nothing itself.
- The subsection `### 5.1` is required: the canonical interface block of `__step` and `__init`, under the rules the `infrastructure` §5.1 states below. `Compile` reads `## 5.` and `### 5.1` of a `problem` by number, as it does a `component`'s. The operator may draft the published surface and §5.1 with `skills/spec-interface-draft`.
- The model may keep private module state in two forms, neither a schema variable nor captured in any file, and the driver does not reset either between cases. (a) A field `__init` computes for `__step` to read: `__init`, called once per case, establishes every such field from the CURRENT case's inputs. (b) State `__step` sets from its own arguments at every call before reading it, such as a value a procedure passed to a dependency reads, or a flag `__step` resets and reads after the dependency call. `__init` runs in every process that runs a case, a continuation case included (`docs/TESTS.md`), so no value the model keeps outside the schema may depend on an earlier `__step` call, an earlier case, or whether the process ran the case from step 0 (storage kept only for reuse, whose contents each call writes before reading them, carries no value). A member `problem`'s private state follows the same rule, established by its `__init` as the composite's `__init` calls it.

6. **Model parameters and the runtime input contract**
- Required statement: state the fixed / variable physical constants, units, and default values.
- Required statement: enumerate the runtime input contract (initial conditions, end time, step rules, etc.).
- Optional: a subsection `### 6.<n> Step rules` (any `<n>`; the host finds it by its title, and §6 holds at most one) holding exactly one fenced YAML block, the rule the host chooses a case's time step by ([issue #865](https://github.com/seiya/spec2science/issues/865) Part 2). Its keys:
  - `intermediates` (optional): named expressions, in order, each read by a later one as `derived.<name>`.
  - exactly one of `dt_choices`, a list of positive decimal strings (the first is the default, and the list is the order of preference; an empty list admits no step, so every case is refused), and `dt_max`, an expression giving the largest admitted step.

  An expression has the grammar of the IR's `derived` entries (`docs/workflow/phases/phase_01_test_contract_ir_schema.md`) and reads `inputs.*`, a coordinate, a constant, `initial.<v>` and an earlier intermediate; a case's own `derived` entries are not visible to it. Each `inputs.<path>` it names is the path of that input in the IR's cases, so the method's `tests.md` states that path for the input (as a `distribute:` line states its paths). The step runs from the case's `drive.loop` `t_start` to its `t_end`, and it must land on `t_end` and on every event time of the case — the observation times of the experiments its `experiment_cases` line maps it to (`docs/TESTS.md` §Shared test profile) — with no interpolation; an event outside $[t_{start}, t_{end}]$ is refused. From `dt_choices` the host takes the first value that lands on every event; from `dt_max` the least step count, no fewer than $\lceil (t_{end}-t_{start})/dt_{max}\rceil$, at which every event lands, with `dt_max` evaluated in float64 and taken exactly. An explicit `dt` — a run's request, not a case's (the `dt` of a `tools/run_configuration.py` configuration, `docs/RUNBOOK.md` §3-2) — is accepted only when it is one of `dt_choices`, or at most `dt_max`, and lands on every event; it is refused otherwise and never replaced by another value. `Compile` checks the block's form and refuses a malformed one; it writes nothing of it into `interface.yaml`. `TestContract` holds every case's `n_step` to the plan with no explicit `dt` (`docs/TESTS.md` §Description format): a case that runs at another step, a time refinement or an `xfail` guard over the limit, does so through an input the rule reads (a scale on `dt_max`), so under `dt_choices` the operator cannot hold two cases of one interval and one set of events at two of its choices. The reader is `tools/step_rules.py` and the resolver `tools/input_resolution.py`.
- Optional: a subsection `### 6.<n> Exchanges` (found by its title as Step rules is; at most one) holding exactly one fenced YAML block, the exchanges of the model between the processes it couples ([issue #865](https://github.com/seiya/spec2science/issues/865) Part 3): one key `exchanges:`, a list of entries, each with
  - `id`, unique in the list;
  - `argument` (optional): the rank-0 real `in` dummy of `<spec_id>__step` (§5.1) that holds the exchange's interval in seconds. The step plan lands on it as it lands on an event time (`dt` divides it; it is no event, and may exceed the span), and a node with such an entry states Step rules. The IR binds the dummy, in every `drive.step` entry, to the case input holding the interval (`docs/TESTS.md` §Description format), and the method's `tests.md` §3 states that input's path. An entry without `argument` is exchanged at every step or has no interval;
  - any further key (what is exchanged, from and to which role, how it is sampled): values the host does not read, compared as written when a run switches one process of an assembly and keeps the rest.

  `Compile` refuses a malformed block, a repeated `id`, an `argument` that is no rank-0 real `in` dummy of `__step`, and an `argument` on a node without Step rules; it writes nothing of the block into `interface.yaml`.

7. **Prohibitions**
- Required statement: state the unsupported features, the prohibition of implicit completion, and the handling of undefined parameters in prose.

8. **Traceability**
- Required statement: state `spec_version`, the referenced literature / basis, and the correspondence rule for the determined values that fall into the `case` section of `spec.ir.yaml`, in prose.

9. **tests reference**
- Required statement: state the reference path of the corresponding `tests.md` and the `test_profile_version`.

10. **AD preparation information**
- Required statement: state the value of `ad_readiness.enabled` and, when `true`, the required information, in prose.

### A `method` of a physics revision
A `problem spec` whose `deps.yaml` pins `dependencies.physics` is a `method` of that physics revision (`docs/SPEC.md` requirement 19, [issue #865](https://github.com/seiya/spec2science/issues/865)). Its `controlled_spec.md` carries every section above, §0 to §10, and states how the method solves the problem the revision states, not the problem itself: §1 states which equations of the revision this method discretizes and in which form, §2 the discrete variables (the grid, where each variable is placed and its unit as the revision defines it), and §3 the discrete domain and how each boundary condition of the revision is applied. The equations, the fields and their units, the domain, the physical parameters, the admissible initial and boundary data and the observables are the revision's, and the method does not restate them; a method parameter that is physical (a constant the revision names) is read from the revision's value. §5, §5.1 and every other section the host reads are the method's, as for any `problem`.

### Physics revision
A physics revision's `physics.md` states one physical problem apart from any method. It opens with the meta information `physics_id`, `revision`, `status`, `domain` and `family`, and then carries these headings, unnumbered and in this order:

- **Equations and assumptions**: the equations solved and the physical assumptions, in prose.
- **Fields and units**: each field, its meaning and its unit.
- **Domain**: the domain's geometry and dimension, independent of any grid.
- **Physical parameters**: each constant, its unit and its value or admissible range.
- **Admissible initial and boundary data**: what initial and boundary data the problem admits.
- **Observables**: the quantities an experiment reports, each defined over the fields.

The host does not read these headings: it hashes the file and seeds it, whole, in front of a method's `controlled_spec.md`. A discretization, a time scheme or anything else a method chooses is not written here.

### Required sections of a `component spec`
1. **Responsibility and scope**
- Required statement: state the operation responsibility the `component` bears, the out-of-scope responsibilities, and the premise of the input state.

2. **input/output contract**
- Required statement: state the input variables, output variables, array placement, units, dimensions, and boundary handling.

3. **Operation definition**
- Required statement: state, per published `operation`, the equations, discretization, and selection rules.

4. **Failure conditions and constraints**
- Required statement: state the judgment conditions for invalid input, the error-termination conditions, and the handling of out-of-tolerance.
- An operation that takes an array with ghost cells states the clauses of §"Ghost-extended arrays" below that apply to it.

5. **Public API and compatibility**
- Required statement: state the published `operation_id` list (each a backtick span carrying the `<spec_id>__` prefix — a **language-neutral DSL identifier**, the `__` separator a DSL convention the language backend maps 1:1 to a generated symbol), the `major` / `minor` update rules, and the backward-compatibility policy.
- `Compile` composes the `IR`'s `public_api.published_operations` from this published `operation_id` list (`tools/interface_contract.py`). That list is the source of truth a consumer's `TestContract` is shown (the `dependency_surface.json` catalog, which since issue #486 also carries the §5.1 pin below — `signatures`, `interfaces` and `module_parameters` — copied from the component's certified interface) and that `_validate_component_generated_surface` pins the generated `<spec_id>__` definitions it scans against — so a component's published op name cannot drift between spec, IR, generated source, and a consumer's dependency call.
- **The subsection `### 5.1` below is required on a component too** (issue #153, 2026-09-04). The operator may draft §5's published `operation_id` list and §5.1 with `skills/spec-interface-draft`, and commits the draft as any other text of the `spec`. The rules are the ones the `infrastructure` §5.1 states, and one gate over both kinds enforces them — see §"5.1 Canonical interface block" under the `infrastructure` spec shape below and read it as normative here. Until that date a component §5 carried NAMES ONLY and `signatures` / `module_parameters` were forbidden keys, on the reasoning that the argument ABI was better derived from the certified source at `Build`. What that produced instead: the ABI a component publishes was whatever the generation happened to emit, so re-generating one `spec_version` republished a different interface: one component's source trees under a single `spec_version` carry **six distinct argument lists**, two of them produced from the same `IR`. (The exact figure is six distinct LISTS; the source trees are more numerous, and the four the certified-binary selection would pick carry four of the six.) A consumer certified against the old one is then linked against an interface that has moved, which is only discovered at a downstream node's build. A component's `spec_version` is therefore what carries an ABI change, and §5.1 is what makes the ABI a statement of the spec rather than a property of the last generation.

6. **Prohibitions**
- Required statement: state the rules that forbid automatic switching, implicit completion, and silent ignoring of out-of-spec input.

7. **Traceability**
- Required statement: state the correspondence rule for the determined values that fall into `component_catalog.yaml` and the `case` section of `spec.ir.yaml`.

8. **tests reference**
- Required statement: state the reference path of the corresponding `tests.md` and the `test_profile_version`.

9. **AD preparation information**
- Required statement: state the non-differentiable operations, gradient-excluded operations, and branching rules.

### Ghost-extended arrays
A `spec` whose operation takes an array with ghost cells states the following ([issue #730](https://github.com/seiya/spec2science/issues/730)). Each clause is that `spec`'s own text: no shared document is composed into it, so a reader of the `spec` reads every clause that binds the operation.
- **Layout.** Along an axis with interior extent `n` and ghost width `ng`, the padded extent is `n + 2*ng` and the interior is the positions `ng+1 .. ng+n`. A `spec` with another layout states it in its input/output contract.
- **Every admitted value has a defined result.** For each extent and each ghost width, the operation definition defines the result for every value the failure conditions admit. A value it does not define is stated as invalid input, or as outside a caller precondition the `spec` states, with the result there undefined (`docs/TESTS.md` §Coverage rules per `spec_kind`: a value outside a caller precondition is not asked).
- **An operation that fills ghost cells from interior cells of the same axis** (a periodic image, a mirror) states `ng > n` as invalid input on that axis: a fill of width `ng` reads `ng` interior lines.
- **An operation that only reads ghost cells its caller filled** states the smallest `ng` its stencil reads and does not refuse `ng > n`: a block of one cell with a wider ghost margin is a valid input (`docs/TESTS.md`, `min_block` of the `distribute` line).
- **A padded extent that is an argument** is invalid input when it differs from `n + 2*ng` (or from the extent of the layout the `spec` states instead). A padded extent that the `dims` of §5.1 fix cannot differ, and nothing is stated for it. A padded extent that is the size of an array argument with no `dims` (its shape taken from the caller's array) is a caller precondition: the `spec` states it in its input/output contract and states that the result for another size is undefined.
- **On violation** the operation refuses as it refuses its other invalid inputs (for an operation with a logical result, the result is false), reads no element of a field, and the `spec` states what the outputs then hold or that they are undefined.
- `tests.md` carries the guard cases of each clause (`docs/TESTS.md` §Coverage rules per `spec_kind`, guard coverage).

### Required sections of a `profile spec`
A `profile spec` has FIVE sections and no `tests.md`: nothing is generated or executed for it (issue #175).

1. **Target `component` and compatibility range**
- Required statement: state the target `component_id`, the target `operation_id`, and the applicable `major` range. This section is the prose mirror of the `profile`'s own `deps.yaml#components`.

2. **Application conditions**
- Required statement: state the application conditions and the exclusion conditions. Adoption is EXPLICIT — an adopting `spec` names this `profile` in its own `deps.yaml`, and no automatic selection exists — so this section says when adopting is correct, not how a selection is made. Nothing checks the adopting `spec` against this section: the resolver reads the `deps.yaml` files and the catalog, `TestContract.generate` is handed the `profile spec` whole as the constraints its cases honour, and no gate, verify substep or leaf instruction compares the node with the application conditions. Meeting them is the responsibility of the author of the adopting `spec`.

3. **Parameter constraints**
- Required statement: state the default values, allowed ranges, units, and derivation rules.

4. **Fallback rules**
- Required statement: state that a `component` outside the compatibility range is an error and that automatic switching to an alternative `profile` is forbidden. The host resolver enforces it and names its refusals.

5. **Traceability**
- Required statement: state that the adoption and the resolved `component` versions are recorded in the adopting `spec`'s `<ir_ref>/dependency_graph.json` (`profiles[]` and `all_nodes`), and that each case of its `IR` records `inputs.profile_selection`. That field is a `provenance input` (`docs/GLOSSARY.md`) the `TestContract` gate pins; no generated-code path is asked to read it.

### Required sections of an `infrastructure spec` (R1 harness)
A harness's `spec_id` begins `harness_`, the prefix the isolation gates over a physics source recognise a harness module by; a target profile that names a harness otherwise is refused at load (`tools/target_profile.py:HARNESS_ID_PREFIX`, issue #690). Its §5.1 publishes, under its own `<spec_id>__` names, the interface block of each capability its targets imply (`docs/workflow/CODEGEN_BUNDLE_CONTRACT.md` §What a harness owes), and may publish more. An `infrastructure spec` takes the `component spec` section shape **minus section 9 (AD preparation information)** — a harness carries no physics, so it has nothing to differentiate. The **section numbers are load-bearing**: `Compile` reads the published surface out of `## 5.` and its `### 5.1` subsection by number (`docs/workflow/phases/phase_01_test_contract_gates.md`), so a harness that renumbers its sections fails to certify. Sections 1 to 4 and section 6 are also what the harness's `Generate.generate` producer is seeded of this document, verbatim, cut at the `## 1.`, `## 5.`, `## 6.` and `## 7.` headings (`docs/workflow/phases/phase_02_generate.md` §2-1): state in them everything the model's operations and the self-test must do, and nothing the producer needs in another section.

1. **Responsibility and scope**
- Required statement: state the runner plumbing this harness provides (argv/`--cases` parsing, the case-loop driver, the capture interface, the perf writer) and the `(language, hardware)` target it serves; state explicitly that it carries no physics.

2. **input/output contract**
- Required statement: state the runner argv it parses, the `perf.json` shape it writes, and the layout of its output format under `raw/state_snapshots/` — which file holds a record of each capture group (`docs/workflow/RUNNER_OUTPUT_CONTRACT.md` §3 states what a group holds; the harness states where its format puts it) —, with the abstract serialization rules where the format is JSON (a real as a round-trip-lossless exponential token, an integer as its minimal decimal; the target-language realization — e.g. the Fortran edit descriptors — is canonical in `docs/workflow/RUNNER_OUTPUT_CONTRACT.md` §4).

3. **Operation definition**
- Required statement: state, per published `<spec_id>__*` operation, its argument roles and behavior (case-set parse, the capture operations — open, the scalar and rank-N puts, commit, close —, the perf writer), and the published derived types the operations exchange.

4. **Failure conditions and constraints**
- Required statement: state the guard behaviors (e.g. missing `--cases` aborts) and the invariants the harness enforces.

5. **Public API and compatibility**
- Required statement: state the published `operation_id` list **exhaustively** ("the published `operation_id`s are exactly: ...") and the published derived types, each as a backtick span carrying the `<spec_id>__` prefix; plus the `major` / `minor` update rules and the backward-compatibility policy. Each `<spec_id>__<operation>` `operation_id` is a **language-neutral DSL identifier** — the `__` separator is a DSL convention, not a target-language one — that the language backend maps 1:1 to a symbol in the generated source, so the published-surface identity is independent of any single language's symbol spelling. The list must include every helper operation a consuming runner calls, including one no test exercises: `Compile` composes the `IR`'s `public_api` from this list and §5.1 and fails when the two differ.
- The subsection `### 5.1` below is required. The section numbers are load-bearing — `Compile` reads the published surface out of `## 5.` and `### 5.1` by number — so a harness that renumbers its sections fails to certify.

  **5.1 Canonical interface block**
  - Required statement: the exact published surface as **one** fenced code block — a machine-readable, **language-neutral structured** signature block (a YAML mapping with `module_parameters` / `types` / `interfaces` / `procedures`) giving every published type and operation signature: for each argument, result, and derived-type component its `name`, neutral `type` (`real` / `integer` / `logical` / `string` / `derived` / `procedure`), `rank`, (for an argument) `intent`, and — for an EXPLICIT-SHAPE array argument — its `dims`, the list of bound expressions written in terms of the operation's own arguments and module parameters (`dims: ['nx']`, `dims: ['nx - 1']`, `dims: [ncomp, nx, ny]`); plus the value-pinned `module_parameters` the signatures reference. The vocabulary is neutral throughout — write a `string` `spec.len` as a **neutral token**: `deferred` (dynamic length) / `assumed` (caller-known length) / a fixed decimal width / a symbol identifier, never the Fortran `:` / `*`; write a `module_parameters` kind value as `float64` / `float32`, never the Fortran `real64` / `real32` (a Fortran expression such as `selected_real_kind(...)` has no neutral form and is rejected). `deferred` / `assumed` are reserved (case-insensitive), so a length symbol must not be named that. An operation that takes a **procedure as an argument** (an integrator taking the tendency it integrates) declares that argument as `spec: {type: procedure, interface: <name>}` — a procedure-typed argument has `rank` 0, no `dims`, and **no `intent`** (a dummy procedure carries none) — and `<name>` must be an entry of the `interfaces` list, spelled exactly as that entry's `name`: a **named procedure prototype** written in the same form as a `procedures` entry (`kind` / `name` / `args` / `result`), whose own arguments may not be procedure-typed. Every `interfaces` entry must be referenced by at least one argument (an unreferenced prototype is refused: it is a published surface nothing reads), no two names in one scope may coincide case-insensitively — the module's (module parameters, types, prototypes and procedures), each procedure's or prototype's (its own name, its arguments, and a result not named exactly as the procedure), and each type's (its components); a coincidence is a `Compile` `fail` — and a procedure-typed `spec` is admitted only on a `procedures` argument (never a result, a derived-type component, or a prototype's argument). The consuming node passes a procedure matching the prototype, and its `TestContract` is shown that prototype through the dependency surface (issue #486), so a consumer's §5 may say "matching the prototype" without repeating its argument list; the prototype itself is declared, never defined. The target language's binding of each neutral `type`, `spec.len`, kind value, name and rank is produced by the language backend's `signatures` capability (`tools/backends/language/<language>/signatures.py`, stated in `docs/backends/language/<language>/BUNDLE_BINDING.md` — §4 for `fortran`, §2 for `cuda_cpp`), not authored here — so the published-surface contract is independent of the implementation language (Spec2Science targets Fortran / C / C++ / mixed). Because `Compile` is target-free, it renders §5.1 in EVERY language whose backend declares `signatures`, so a §5.1 must lower in each of them, whatever target the node is later built for: a shape one language has no lowering for is a `Compile` `fail` for every node, reported like a malformed block. Today that means the CUDA C++ refusals as well as the first language's — a name that is a C++ keyword (`new`, `this`, `class`, `default`, `int`, …) or a CUDA execution-space specifier, a `logical` with a `kind`, and a `kind` naming an integer-valued module parameter (`docs/backends/language/cuda_cpp/BUNDLE_BINDING.md` §2). No leaf runs at `Compile`, so the fix is the spec author's.
  - `Compile` composes from this block the `IR`'s `public_api.signatures` (each `{symbol, signature}`, the same structured form), **`public_api.interfaces`** (each `{name, signature}`, one per `interfaces` entry, the entry itself; the key is omitted when §5.1 declares no prototype) **and `public_api.module_parameters`** (each `{name, base?, value}`, value included), which are the `Generate` producer's authority for the signatures, the prototypes and the module-parameter values (`Generate.generate` reads the calling interface from the node's `interface.yaml`, which carries the same `public_api`, and the algorithm from `controlled_spec.md`; see `docs/workflow/phases/phase_02_generate.md` §2-1). `Compile` checks §5 ≡ §5.1 (a prototype is not an operation §5 lists) and that §5.1 renders in every language that declares `signatures`, and the `Generate.gate` static check pins the generated model source against those signatures — and each prototype against the source's declared prototype of that name, which the source must declare and must not define. A missing `### 5.1`, a missing fence, more than one fence inside §5.1, a block that is not a valid structured mapping, or a §5 ↔ §5.1 symbol-set mismatch is a `Compile` `fail`. Declare each `module_parameters` name **once** (case-insensitively — in a case-insensitive target language `dp` and `DP` are the same parameter, so the two cannot both be declared) — a repeated name is a `Compile` `fail` (it cannot be pinned coherently: the `Generate.gate` static check renders the full un-deduped list, so a diverging duplicate like `dp = float64` and `dp = float32` would demand contradictory declarations in the generated source).

6. **Prohibitions**
- Required statement: state what the harness must NOT do (embed physics, write `verdict.json` / `aggregate_verdict.json` / `summary.json` / `trial_meta.json`, hard-code case-specific values).

7. **Traceability**
- Required statement: state the correspondence rule for the keys and values fixed into `spec.ir.yaml`.

8. **tests reference**
- Required statement: state the reference path of the corresponding `tests.md` and the `test_profile_version`.

## Usage criteria for structured blocks
### When it may be used (only when truly necessary)
- When, like a parameter list, **there are many items and they are easy to mix up**
- When, like an input/output schema, **strict match is needed for machine processing**
- When natural language would become verbose and reduce readability

### When it must not be used
- Explanatory text such as policy explanations, background explanations, and selection rationale
- A place that shows only one or two values
- A place that can be uniquely defined in prose

## Ambiguity-elimination rules
- Forbid subjective expressions such as "appropriate" or "sufficiently small".
- When there are multiple possible options, state the **selection rule** (priority or fixed value).
- Describe with units, thresholds, equations, and procedures.
- Do not fill an undefined item with an "implicit default"; send it back as a `Spec` deficiency.

## Review checklist
- The meta information (`spec_id`, `spec_version`, `status`, `spec_kind`, `domain`, `family`) is at the top of the document.
- All required sections corresponding to the `spec_kind` exist.
- The physics / algorithm definition and the test input conditions are not mixed.
- For a `problem spec`, the dependent `component`, the dependent `problem` and the adopted `profile` are stated.
- For a `problem spec`, §5 publishes `<spec_id>__step` (and `<spec_id>__init` where it is needed) and carries the `### 5.1` block.
- For a `component spec`, the published `operation` and failure conditions are stated.
- For a `profile spec`, the application conditions and exclusion conditions are stated.
- For each `spec` other than a `profile`, the `tests.md` reference is stated and can be reconciled with `spec_ref`. A `profile spec` has no `tests.md` and no tests-reference section.
- There are no undefined parameters, missing units, or missing thresholds.

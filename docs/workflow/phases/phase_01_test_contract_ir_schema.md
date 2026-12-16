# Phase 1: TestContract — the `spec.ir.yaml` schema

The IR schema of the `TestContract` phase contract (`phase_01_test_contract.md` §The parts of this contract). It is seeded to both `TestContract` leaves. The producer's obligations are `phase_01_test_contract.md` §1-1, the reviewer's checks `phase_01_test_contract_verify.md`, and the deterministic gates `phase_01_test_contract_gates.md`; where this schema names V1-V9, those are the verification items of `phase_01_test_contract_verify.md`, whose deterministic neighbours are stated in `phase_01_test_contract_gates.md`. A `spec` document that cites `docs/workflow/phases/phase_01_compile.md` for a grammar function, a gate letter or a block of the schema cites what this file states: the contract was one file of that name when it was written.

## `spec.ir.yaml` schema

`spec.ir.yaml` is a YAML mapping artifact, and requires holding the following top-level keys. `TestContract.generate` writes `schema_version`, `case`, `io_contract` and `drive`; `meta`, `dependency` and `public_api` are the node's `interface.yaml`, which `Compile` composes (`phase_01_compile.md`) and the host merges in.

```yaml
schema_version: "1.0"

meta:   # HOST-composed (interface.yaml)
  node_key: "<spec_kind>/<spec_id>@<spec_version>"
  spec_kind: "<problem|component|infrastructure>"   # never `profile`: no IR is authored for one
  spec_id: "<spec_id>"
  spec_version: "<semver>"
  source_refs:
    controlled_spec: "spec/<spec_kind>/<domain>/<family>/<spec_id>/controlled_spec.md"
    tests: "spec/<spec_kind>/<domain>/<family>/<spec_id>/tests.md"
    deps: "spec/<spec_kind>/<domain>/<family>/<spec_id>/deps.yaml"

case:
  # determined values of runtime input (with sweep already expanded). A RUNTIME input is a key or
  # member whose value the node's algorithm takes per case as controlled_spec.md / tests.md define
  # it (grid, time, initial, boundary, constants, a node-specific parameter or sentinel), whether
  # or not a predicate also reads it; each needs a route in the IR (V9, which states the exceptions). The PROVENANCE inputs
  # (profile_selection, test_profile_id, test_profile_version) point at what the case was authored
  # under and are the host's. Any other key or member (a value only the tests compare against, a
  # label, a note) asks nothing of the code.
  # With `drive`, a state extent or coordinate count may be 0 or negative (`nx: -1`) only on a case only `xfail` tests target: an axis of no element, the operation given the value as written.
  test_case_set:
    - case_id: "<case_id>"
      inputs:
        grid: {...}
        time: {...}
        initial: {...}
        boundary: {...}
        profile_selection: {profile_id: "<id>", profile_version: "<v>"}  # exactly these 2 keys,
        # copied from a dependency_graph.json `profiles[]` entry, when `profiles` is non-empty.
        # When it is empty this gate does not read the field at all, and no case declares one: a
        # node that adopts no profile (`profiles: []`, every harness) carries no
        # `profile_selection`, and its `tests.md` gives the name no other meaning. This comment is
        # the one statement of it; the TestContract.generate rule (7) and the GLOSSARY cite it.
        test_profile_id: "<test_profile_id>"
        test_profile_version: "<version>"
      initial_state:   # HOST DATA (issue #589): the content each state variable holds before
        # the first call, which the host evaluates per case (`primary_evidence.evaluate_case_inputs`;
        # `TestContract.static` refuses a non-finite value or a shape mismatch). Exactly one entry per
        # schema variable in EVERY case, except a variable `drive.init` writes, a logical state and a
        # `calls` or `record` state of a procedure binding (each starts at 0, the driver's; an entry for
        # one is refused); no key outside the schema.
        # The classes are THE CASE'S: on a list-form `drive.step` they follow from the entries that run
        # this case, so a logical state, an operation-only output or a written state of ANOTHER entry,
        # and a state this case's entries only read or do not bind, is host data here and takes its
        # entry (an array no entry of this case binds is one the driver is rendered to capture
        # unchanged, `drive` below).
        # A state an operation reads: its initial value — a number (filled to the shape), a nested
        # list of exactly the shape, or a predicate-grammar expression over `inputs.*`, the
        # coordinates and the constants (no capture, `derived`, `history`, `series`, `at`, `comparand`),
        # broadcast to the shape after dropping leading extent-1 axes. An OPERATION-ONLY output (written
        # by `step`, read by no `step` dummy, not written by `init`): its PRE-CALL CONTENT, the spec's
        # §2 `setup` value as a scalar NUMBER literal (a `-999` sentinel), never an expression.
        <var>: "<number | nested list | expression>"
      derived:         # optional, HOST DATA: named values `drive` binds (a cell size, `dt`, a step
        # count, a field such as a Coriolis profile), evaluated in mapping order: a number, or an
        # expression over `inputs.*`, the coordinates, the constants, earlier `derived.<n>`, and
        # `initial.<v>` of a variable that has an `initial_state` entry (never of one `init` writes;
        # no `final`, `history`, `series`, `at`, `comparand`). A predicate reads it as `derived.<n>`.
        <name>: "<number | expression>"
      restart:         # on the cases tests.md's `restart:` line names (issue #632; a loop `problem` has one, gate (q)): a CONTINUATION CASE of its BASE `from`, run in a process
        # of its own from the base's restart point at committed step `step` (docs/GLOSSARY.md §4). No
        # `initial_state`; `inputs` and `derived` equal the base's. Its `init` runs, then each RESTART
        # VARIABLE (a schema variable a `step` dummy writes, neither a logical result nor a call record) is
        # the restart point's and `step` / `t` continue from `step`. Its `initial.*`: restart variables, `step`,
        # `t` the restart point's; what only `init` writes `init`'s (gate (l)'s init flag holds); the step's
        # result and a call record 0. `history.*` / `series.*` cover the steps after; a call record counts this process's calls. Gates (p), (q), (r).
        from: "<base case_id>"
        step: <K>
  sweeps: {...}        # optional. when the test profile defines a sweep
  refinements: {...}   # optional. when grid refinement is defined

io_contract:
  # integrates and holds the verification contract: raw_requirements / tests / predicates
  raw_requirements:
    required_evidence:
      - artifact: "state_snapshots"  # the captures every node has (optional raw/ prefix, case-insensitive; author the canonical bare form)
        required: true|false
        schema:               # required when artifact=state_snapshots
          variables:          # THE STATE (Z6, issue #255; issue #589): each entry is a variable the driver holds per case — every state array and scalar `drive` binds (§`drive` below), each bound by at least one dummy of `drive` — captured with `t` and `step` before the first call (the `initial` record, after `drive.init`) and after the last committed call (the `final` record). A quantity the END STATE defines (an error norm, a mass, a symmetry residual, a per-case or run-wide extremum) is evaluated by the host from the captures and is never a schema variable, and a case input (nx, dx, g, ...) is in case.test_case_set[].inputs or `derived`, never a schema variable. On a node whose OWN runner writes the snapshots (the `infrastructure` harness self-test, the `harness` bundle shape) the variables are that self-test's recorded outputs — the sentinel echoes, the perf fields it re-parsed, the flags its `tests.md` §6 names — and that writer is the trust root (A6), so V3 (iv) does not apply there. Every name is a bindable identifier (`[A-Za-z][A-Za-z0-9_]*`, ≤ 60 chars, pairwise distinct case-insensitively, not `t` / `step` / `case_id`). An entry carries `name` and `shape_expr` only
            - name: "<name>"
              shape_expr: "<...>"
          time_variable: "<name>"
          time_shape_expr: "scalar"   # MUST be "scalar": the per-snapshot time index is a scalar loop counter the runner always emits as a scalar; "[1]" (or any non-scalar) is rejected at compile and fails post_execute
          coordinates:          # OPTIONAL (Z6, issue #255): the grid axes a predicate expression may name. A coordinate has a RANK: its `rank` key, an integer that must be the rank of a snapshot variable, and by default the highest rank among the snapshot variables; `axis` indexes an array of that rank: beside `[ncomp, nx, ny]` the `ny` axis of a coordinate of the default rank is 2. The host derives each coordinate as an array of the shape the captured arrays of its rank share, carrying `count` positions along `axis` (the same value on every other axis), so it pairs only with variables of its rank: beside a state that holds arrays of two ranks (`[nz, nx, ny]` fields and a `[nz, nx, ny, nq]` tracer array) declare the coordinates of each rank the fields of that rank need (`{name: xi, axis: 1, rank: 3, ...}` beside `{name: xq, axis: 1, ...}`), build a field of a rank from coordinates of that rank — in a predicate, in `initial_state` and in `derived` alike — and bring an operand of the higher rank down with `take` where two ranks meet; a rank-4 field is written over rank-4 coordinates, its tracer `q` masked by a coordinate `iq` on the tracer axis with `count` and `length` both the tracer count (`max(0, 1 - abs(iq - (q + 0.5)))` is 1 on tracer q and 0 elsewhere). Beside a stacked state write the comparison over the stacked variables, where a coordinate `c` on the component axis, with `count` and `length` both the case's component count (an `inputs.<path>`, so `count` is every case's extent and `c` is i + 1/2), masks a component (on three components `(c - 0.5) * (2.5 - c)` is 1 on component 1, 0 on components 0 and 2) and `roll(<var>, ±1, 0, 0)` brings the neighbouring component into place; `count` must equal the captured extent on that axis of an array of the coordinate's rank, and `count` / `length` are a number or an `inputs.<dotted>` path that resolves to a number in EVERY case; `placement` is `cell_center` ((i + 1/2) * length / count), the one placement the grammar derives
            - {name: x, axis: 0, count: inputs.grid.nx, length: inputs.grid.L_x, placement: cell_center}
      - artifact: "state_history"     # declared iff `drive.loop` is: each variable `drive.history` names, with `t` and `step`, every that variable's stride of committed steps; one `history` record per step at which a variable is due, holding the variables due at it; no schema of its own (the state_snapshots one)
      - artifact: "restart_points"    # declared iff `drive.loop` is: every restart variable (the `restart` key above), with `t` and `step`, every `drive.restart_points.every` committed steps, one `restart_point` record each; no schema of its own
      - artifact: "step_series"       # declared iff `drive.loop` is: one row of the case's series per committed step
      # An `infrastructure` IR (no `drive`; its own runner commits its captures) declares each of these three
      # when a `tests.md` predicate reads that group: `state_history` for `history.*`, `restart_points` for
      # `restart_point.*`, and `step_series` for `series.*` with `names` = `step` and the series names `tests.md` gives
        names: ["step", "<v>_min", "<v>_max", ...]   # EXACTLY {step} ∪ {<v>_min, <v>_max for every ARRAY schema variable} (gate (h)); the host-rendered driver folds each extremum over the committed state, a non-finite cell folding to a non-finite entry the host refuses. `t` is not a name of this list and not a grammar name: every row of the series carries its own `t`, the time its commit was given
  tests:
    # One entry per tests.md test_id (set equality, gated). Validate.execute folds the records of `predicates`
    # into verdict.json in-process: a test's status is its expected_outcome when every predicate of the test
    # that is not cross-target holds, else fail (`tools/verdict_evaluator.py`). Formalize each tests.md §6 / §7 rule.
    - test_id: "<test_id>"                 # exactly the tests.md test_ids, no more/less
      expected_outcome: "pass"             # pass | xfail: its tests.md `expected_outcome:` line (gated); certified if every predicate holds
      target_cases: ["<case_id>", ...]     # non-empty, case.test_case_set case_ids; the cases this test's judgment reads, and every case it reads
      quantities: ["<name>", ...]          # non-empty, distinct (`[a-z][a-z0-9_.]*`): EXACTLY the names of the `quantities:` line of the test's tests.md definition (gated)
      # On a `problem` or `component` node, a test added from a guard of the specification carries `origin: derived` and `clause: "<document and clause>"` beside these keys, under a
      # test_id tests.md does not declare. The set equality with tests.md is over the other entries; a case only derived tests target is absent from tests.md.
      # A test the source review proposed and the source-blind test reviewer admitted (issue #816 W-3) carries `origin: review` and `clause` the same way, and its test_id, and the
      # case_id of each case only review tests target, start with `review_`. A new base keeps such a test, carried from the node's previous contract, under the same keys
      # (issue #816 W-5a; phase_01_test_contract.md §1-1). `origin` takes no other value; a test of tests.md carries none.
  guard_coverage: ["<one line per guard, operation and guarded argument>", ...]   # optional, with derived tests: the degenerate values of the closed list below, and for each the test that exercises it or the reason no case can
    # THE DEGENERATE VALUES OF A GUARD are a closed list. It bounds this field and the tests of `origin: derived` alone: not the tests of tests.md,
    # not a test of `origin: review`, and not the inputs a source review examines. A refusal stated as several conditions joined by "or", or over any of several arguments, is one guard per condition and argument.
    # A guard is a condition on an operation's arguments or computed values for which the controlled spec, an adopted profile or tests.md states that the operation refuses (a failure result, an input called
    # invalid). A requirement they state with no refusal (`h + z_b > 0` is required) is no guard.
    # A dependency's guard one of them names, on a value the operation passes it from its own argument, is a guard of the operation on that argument.
    # For each guard, each operation the driver calls that it can be reached through and each argument it reads, every other argument being valid:
    #   - an integer argument (a count, an extent, an index): the refused value nearest to the accepted ones (`nx < 2`: nx = 1; `ke > ka`: ke = ka + 1 for ke,
    #     ka = ke - 1 for ka; n other than 3: 2 and 4), and 0 as well where the argument is itself the extent of an array dimension and the guard refuses 0
    #     (`nx < 2`: nx = 0; `ke > ka` on arrays of ka levels: ka = 0);
    #   - a real argument: for a guard on its sign, one value of each sign it refuses, and 0 as well where it refuses 0; for any other guard, one value past each bound;
    #   - an array judged cell by cell: the values above, at one cell the guard covers;
    #   - a choice among named values, integer or not: one value outside them;
    #   - a condition that reads several arrays together or a value the operation computes, or a dependency's refusal of values it computed (one
    #     condition, whatever the dependency refuses; a requirement with no refusal that keeps it from being met is no second one): one line and
    #     one case that meets it, whichever array, value, call or stage it is met at.
    # One case holds listed values of one guard alone (another guard may refuse the same value of the same argument: nx = 0 under `nx < 2` and `nx < 1`), and one
    # listed value of an array; it serves every argument of that guard whose listed value it holds (a case with
    # ke = ka + 1 serves both arguments of `ke > ka`). A test of tests.md serves as a derived one does.
    # Nothing outside the list is owed: no value farther from the accepted ones, no second cell, no cell the guard does not cover (a halo cell), no second way of
    # meeting a condition on computed values, no value the guard accepts. The reason no case can hold a listed value is one of three: the static gate refuses the case under
    # this contract's `drive`, however its `derived` and `initial_state` state it; no valid choice of the other arguments exists; or the operation, as the specification states it, fixes the value or refuses the case before the
    # guard is reached.
  spec_findings: ["<a clause that leaves an input's outcome undefined>", ...]   # optional
  predicates:
    # Z6 (issue #255), issues #582 and #589: the HOST-EVALUATED judgment of each test, and all of it. A
    # predicate is an arithmetic expression over the driver's captures — `initial.<var>` (before the first
    # call, after `drive.init`) and `final.<var>` (after the last committed call), each schema variable plus `t`
    # and `step` (the driver's time and committed step count), and on a `loop` node `history.*` / `series.*` —
    # plus the case's own `inputs.<dotted>` numbers, its `derived.<name>` values and the `coordinates` above,
    # valued by the host (`tools/primary_evidence.py`) with no generated code in the path but the captured values.
    # verdict.json records each one under `per_test[].basis.predicates[]`. The set of `quantity` over a test's
    # predicates that are not cross-target equals its `quantities` (gated, D10), and a quantity may have several
    # predicates. Every entry READS STATE, in `expr` or a `bind` that `expr` reaches: `final.<v>` of a variable a
    # `drive` entry writes (an `out` / `inout` dummy), `initial.<v>` of a
    # variable `drive.init` writes, or `history.<v>` / `series.<v>_min` / `series.<v>_max` of a variable a `drive`
    # entry writes. `final.t`, `final.step`, `initial.t`, `initial.step`, the driver's counters `history.<v>.t`,
    # `history.<v>.step` and `series.step`, a logical `out` state `<f>` of `step` or `init`
    # (a flag, `result:` or not), `initial.<v>` of a variable the host filled from
    # `initial_state`, `final.<v>` of a variable nothing writes (and its history and series), `derived.*` and
    # `inputs.*` value nothing the kernel produced, and an entry that reads only
    # them is refused — a SYNTACTIC rule, under which a read that sits only inside a term multiplied by a literal
    # zero, raised to a literal zero or subtracted from itself or added to its own negation (spelled the same) is
    # no read (`sum(final.u * 0 + 1)` is constant, issue #483). Exempt, per case over all
    # the test's targets: gate (l)'s closure (below: a `loop` node's `pass` test, the accepted ref, `quantity:
    # run.n_step`), one per test, and a FLAG PREDICATE, one per point and `<f>` per test: `expr` exactly `final.<f>`
    # or `initial.<f>` (`<f>` written in every target case at that point; `initial.` for one `init` writes),
    # `op: eq`, `value` 0 or 1, no `bind`, `quantity: <f>`. It values its cases only on an `xfail` test with `value: 0`.
    # Whether an entry's value depends on the state in any other way, and is the test's own quantity, is V3's judgment. On an `expected_outcome: xfail`
    # test the entries state, in the failure direction, what the guard leaves behind (the state did not advance,
    # `final.guard_pass == 0`), and must hold for the test to certify `xfail`; `expected_outcome`
    # is no predicate key.
    # THE ONE-CALL SCALAR PAIRING (gate (i), re-checked by evaluate_verdict): a ONE-CALL SCALAR is the scalar state a rank-0 real / integer `out` of a `step` entry is
    # bound to on a node without `loop`. Each predicate that reads `final.<s>` of one needs ANOTHER predicate
    # of the same test and quantity that reads `final.<s>` in every case the first reads it, one of the two also
    # reading `final.<a>` of an array state the same operation writes in each of those cases: a predicate never
    # pairs itself (`final.s + 1e-300 * sum(final.F)` alone is refused). The gate is syntactic: it closes that
    # sole-predicate spelling only, and whether the pair's array term carries weight (`final.s` beside
    # `final.s + 1e-300 * sum(final.F)` passes it) is TestContract.verify V3's judgment.
    # A judged quantity no captured state variable enters — one tests.md defines over the case inputs, the
    # constants and the time alone (a CFL number over a prescribed speed, a step count the inputs fix) — has no
    # faithful state-reading transcription. For such a quantity tests.md §5 STATES the definition with its state
    # term (`docs/TESTS.md` requirement 9): an expression over the captured state and
    # the declared inputs, with the state fact it rests on. The entry transcribes that statement. Where tests.md states none, the phase cannot be completed from its inputs:
    # `TestContract.generate` declares a `TestContract fail` (`phase_01_test_contract.md` §1-1) whose `compile_fail` names `tests`, §5 and the
    # quantity, and a term the leaf supplies in its place — a bound of its own, or a state read whose
    # only role is to pass the rule above — is not a transcription. "A captured state variable" in this rule is
    # a read the reads-state rule above counts. Four things are NOT such a quantity. A quantity a captured
    # state variable enters is not, however much of it the inputs fix (a CFL number over a wave speed the state
    # carries): transcribe its definition. Nor is `run.n_step`: its entry is gate (l)'s closure, exempt above,
    # and needs no §5 state term. Nor is a flag: its predicate is exempt above. And the `xfail_condition` of a guard test over the inputs (`nx < 2`,
    # `dt <= 0`) is not a judged quantity: the test judges the kernel's refusal, and its entry states the state
    # fact the guard leaves behind, as above, whether or not tests.md spells that fact out. An xfail test that judges such a
    # quantity (a CFL guard whose instability is seeded at round-off only, so the state stays bounded) takes
    # the statement too, which says so.
    # A CROSS-TARGET judgment (tests.md "The cross-target judgment is applied", issue #324) is transcribed as one
    # entry per variable it names: `expr` compares this run's `final.<var>` with
    # `comparand.final.<var>` — the same capture, in the same case, of another target's eligible run of this
    # node, which the host selects — by the tolerance and normaliser the judgment states. Its
    # `quantity` is the name tests.md gives the agreement and it is outside the `quantities` set; the --stage
    # test_contract gate requires one under every test whose tests.md definition carries that sentence and refuses
    # one under any other test. No verdict evaluates it: the host's cross-target agreement does, and a
    # disagreement stops every target.
    - test_id: "<test_id>"                 # a tests.md test_id (⊆ the tests set)
      quantity: "<name>"                   # the judgment the expression evaluates: a member of its test's `quantities`
      target_cases: ["<case_id>", ...]     # EXACTLY the target_cases of this test's `tests` entry (set equality, gated)
      per_case: true                       # EXACTLY ONE of: per_case: true (evaluate in every target case) / case: "<case_id>" (evaluate in that one case; how a cross-case reduction is read)
      bind:                                # optional named sub-expressions, evaluated in order; each may reference only the ones before it; a bind expr does not reach (directly or through a later bind) enters no value: it adds no read to `cases_read` or to the reads-state rule, while it is still parsed, name-resolved, ranked and evaluated in every case the scope evaluates, and a `comparand.` read in it still makes the entry cross-target
        dA: "(inputs.grid.L_x / inputs.grid.nx) * (inputs.grid.L_y / inputs.grid.ny)"   # spell every inputs.<path> as THIS node's cases declare it (a path that is not a number — or a rectangular numeric list — in every case its scope evaluates is refused)
        M0: "sum(initial.h) * dA"
        M1: "sum(final.h) * dA"
      expr: "abs(M1 - M0) / max(abs(M0), 1e-14)"   # must evaluate to a finite SCALAR; the normaliser is the one tests.md defines
      op: "le"                             # eq | ne | le | ge | lt | gt
      value: 1.0e-10                       # a FINITE number, OR {per_case: {<case_id>: v}} with per_case: true
  # predicate grammar (closed; `tools/primary_evidence.py` GRAMMAR_VERSION 8 — gated at --stage test_contract
  # by parse, name resolution and operand ranks; what the gate cannot see — the captured arrays' extents, a division by zero —
  # is an evaluation error at Validate.execute, recorded on that predicate, never a crash):
  #   operators   + - * / ** and unary -; numeric constants; `pi`, `e`; a tree at most 64 levels deep
  #   names       initial.<var> / final.<var> (a snapshot schema variable, `t` — the driver's time at that capture,
  #               `t_start + step * dt` on a `loop` node — or `step`, the committed step count; the case's end time as
  #               DECLARED is inputs.time.t_end or whichever input the case carries, and a reference field is evaluated
  #               at the declared value);
  #               history.<var> (the `state_history` samples of a variable `drive.history` names, stacked on a
  #               LEADING axis, rank of the variable + 1), with history.<var>.t / history.<var>.step (rank 1: the time
  #               and committed step of each of ITS samples; each sampled variable has its own, and `history.t` /
  #               `history.step` are no names); a predicate reads the history of variables of ONE stride input only
  #               (samples of two strides are of different steps), and of no variable `drive.history` omits;
  #               no predicate of a node with `drive` reads `restart_point.*` (where a restart point falls on the step
  #               of a sample or of the final capture it holds the same state, and a difference of the two judges nothing; the
  #               continuation's judgment is gate (p)'s); on an `infrastructure` IR that declares `restart_points`,
  #               restart_point.<var> (the restart points that hold the variable, stacked like history.<var>) with
  #               restart_point.t / restart_point.step (rank 1), and history.<var> of any schema variable (no stride
  #               rule: its runner decides which record holds which variable); and series.<name> (a `step_series` name, rank 1 over
  #               the committed steps 1..n — `K + 1 .. n` on a continuation case starting at step K): a `loop`
  #               node's, each loaded only when a predicate names it, either of
  #               length 0 (a stride of 0, or a first step refused); a coordinate NAMED directly beside an operand one
  #               rank above it gains a LEADING axis and broadcasts on its trailing axes, whatever that operand is: meant
  #               for a history.* operand of a variable of the coordinate's rank; beside a capture one rank above it (a
  #               rank-3 coordinate beside final.<a rank-4 variable>) the coordinate lands on the wrong axes — an extent
  #               error, or a field laid along the wrong axis where two extents happen to be equal — so a field of a
  #               rank is built from coordinates of that rank, in a predicate and in `initial_state` / `derived`;
  #               derived.<name> (the case's `derived` value, host data, a scalar or an array);
  #               inputs.<a>.<b> (a NUMERIC case input: a number, or a rectangular nested list of numbers of rank
  #               1 to 4 read as an array of that shape — a declared sentinel field a capture is compared against;
  #               a string, a boolean, a mapping, an empty or ragged list, or a list holding a non-number is rejected;
  #               resolved in every case the scope evaluates — every target case under per_case, X under case: X — so
  #               an input only some target cases declare is read under `case:` or as at('<case_id>').inputs.<a>.<b>);
  #               <coordinate name> (a `coordinates[]` axis); a `bind` name;
  #               at('<case_id>').initial.<var> / at('<case_id>').final.<var> / at('<case_id>').inputs.<a>.<b> /
  #               at('<case_id>').<coordinate name> — the same values read in another case of THIS predicate's
  #               target_cases (a cross-case reduction: the coarse case's state, inputs and coordinates); the
  #               case_id is written exactly as case.test_case_set declares it;
  #               comparand.initial.<var> / comparand.final.<var> (grammar 3) — the same capture, in the same case,
  #               of the COMPARAND: another target's eligible run of this node, selected by the host. A predicate
  #               that reads one is a CROSS-TARGET predicate: it must read this run's own state too, and the
  #               cross-target agreement evaluates it once per comparand in every case it reads
  #   functions   sum, mean, min, max (one argument reduces; two to eight are elementwise), smax, smin, ssum (reduce
  #               every axis but the leading one, identity on rank 1: per-sample extrema of a history.* operand), abs, sqrt, exp, log,
  #               log2, sin, cos, norm2 (sqrt of the sum of squares), maxabs, ceil, floor,
  #               atan2(y, x) (elementwise, in [-pi, pi]; grammar 4 — a discrete mode's phase),
  #               roll(a, s0[, s1, ...]) (one INTEGER shift per axis, rank ≤ 4; a non-integer shift is an evaluation error),
  #               transpose(a) (axes reversed) / transpose(a, i, j) (axes i and j exchanged: [ncomp, nx, ny] → [ncomp, ny, nx]
  #               by transpose(a, 1, 2)), flip(a, k) (axis k reversed; k an INTEGER, 0 the leading axis),
  #               coarsen(a, f) (block mean over f cells along every axis; f an INTEGER ≥ 1 dividing every extent) — grammar 5,
  #               take(a, k, i) (a at index i along axis k, one rank less; k and i INTEGERS, 0-based, 0 the leading axis;
  #               a negative index or one at or past the extent is an evaluation error; on history.<var> axis 0 is the
  #               sample axis, so the tracer axis of a rank-4 variable is 4; the result is a field, not a named
  #               coordinate, so it is never lifted; under per_case the index must exist in every target case:
  #               `sum(final.dens * take(final.qtrc, 3, 0))`) — grammar 8
  #               — positional arguments only; the names are exactly the keys of `FUNCTIONS` in that module
  #   refused     a subscript or slice, a comparison, `and` / `or` / `not`, a conditional, a lambda, a
  #               comprehension, a keyword argument, unary +, a string anywhere but at('...'), any other function or
  #               attribute root; a `coordinates[].name` or a `bind` name that is a grammar name (pi, e, sum, initial, ...);
  #               comparand.inputs.<path> and comparand.<coordinate name> (the comparand shares this IR, so both are
  #               this case's own), and `comparand` combined with at('<case_id>') in either order
  #   operands    a scalar pairs with anything; two arrays pair only at equal rank with every extent equal or 1 on
  #               one side (a [nx] array never pairs with a [nx, ny] one, and the 32×32 state of one case never
  #               pairs with the 64×64 state of another — a cross-case comparison reduces each case to a scalar
  #               first, or brings the two states to one shape: roll, transpose or flip the base's (a symmetry pair),
  #               or coarsen the finer of the two by the extent ratio; an operand of one rank meets one of the rank below
  #               through take). A coordinate carries the shape of the captured arrays of its rank, so a field
  #               built from one reduces over every cell; a reduction over a field with an extent-1 axis (a
  #               coordinate the host could not expand, because the captured arrays of its rank disagree
  #               on shape) is refused until the field is paired with a state array; a captured array's own extents
  #               reduce, one cell included, in the case that captured it; a state with no cell does not
  #   errors      a non-finite intermediate (a division by zero, a literal `1e400` included), an unpaired operand
  #               extent, a capture file absent / ragged / non-numeric / non-finite / of the wrong rank (an empty array the driver wrote, or of a `zero_extent:` variable, is not asked its rank), a variable the
  #               case's capture does not hold, a flip / transpose / take axis outside the rank, a take index outside the extent, or a coarsen factor that does
  #               not divide (the gate checks ranks, not these values), an `initial.<var>` of a case whose own runner commits no `initial`
  #               record (a harness self-test commits one in the cases its `tests.md` says), a non-finite
  #               history / series entry, a reduction over an EMPTY history.* or series.* operand — each is a
  #               STRUCTURAL failure of that predicate at Validate.execute (of a cross-target one: an unevaluable
  #               agreement); a comparand variable whose shape differs from this run's is a DISAGREEMENT, not structural
  # worked translations of tests.md prose (the fidelity V3 reads):
  #   positivity            expr: "min(final.h)"                                  op: ge  value: 0.05   (the END-STATE minimum)
  #   run-wide extremum     expr: "min(series.h_min)"                             op: ge  value: 0.05   (the host's fold over EVERY committed state of a `loop` node, beside the end-state predicate above)
  #   sampled CFL           expr: "max(smax(derived.dt * (abs(history.hu / history.h) + sqrt(inputs.constants.g * history.h)) / derived.dx))"  op: le  value: 1.0   (a per-sample index over the `every`-step samples, `smax` per sample, `max` over samples; the same over final.* covers the last state)
  #   zero-step closure     quantity: run.n_step  expr: "final.step - derived.n_step"   op: eq  value: 0      (gate (l) on a `loop` node; without `loop`: `final.guard_pass` eq 1 under `quantity: guard_pass`)
  #   harness sentinel      case: "l0_array_emit_pass"  expr: "maxabs(final.a2 - inputs.initial.a2)"   op: le  value: 1.0e-12   (a self-test's emitted array against the sentinel the case DECLARES, re-parsed by the host: the emitter round-trip judged from the raw file)
  #   lake at rest          expr: "maxabs(final.h - initial.h)"                   op: le  value: 1.0e-12
  #   analytic agreement    bind: {c0: "sqrt(inputs.constants.g * inputs.initial.H_0)", h_ref: "inputs.initial.H_0 + inputs.initial.eta0 * sin(2 * pi * (x - c0 * inputs.time.t_end) / inputs.grid.L_x)"}  (c0 is written before h_ref, which reads it; the reference is evaluated at the DECLARED end time, and every input path is spelled as this node's cases declare it — tests.md §5 is the formula's source, a shift or a second axis included)
  #                         expr: "norm2(final.h - h_ref) / norm2(h_ref)"          op: le  value: {per_case: {...}}
  #   convergence order     case: "<the finer case>"  bind: {xc: "at('<coarse>').x", hc: "<h_ref written over xc and at('<coarse>').inputs...>", e_c: "norm2(at('<coarse>').final.h - hc) / norm2(hc)", e_f: "<the same over final.h, x, inputs...>"}  expr: "log2(e_c / e_f)"  op: ge  value: 0.8
  #   no-state quantity     bind/expr: the tests.md §5 primary-evidence statement (`docs/TESTS.md` requirement 9) written term for term — its input term over
  #                         `inputs.<path>` / `derived.<name>`, the time step as the statement fixes it (the `derived` or input value `drive.loop.dt` binds), and ONLY
  #                         the state term the statement names; op and value are the judgment's (`gt` on an xfail guard). With no
  #                         statement there is nothing to write here: that is a `TestContract fail` (the schema block above)
  #   translation pair      case: "<shifted>"  expr: "norm2(final.h - roll(at('<base>').final.h, inputs.initial.shift_x_fraction * inputs.grid.nx, 0)) / norm2(final.h)"
  #   cross-target agreement  quantity: "cross_target_state_agreement"  per_case: true  (one entry per variable the judgment names, over its test's target cases)
  #                         expr: "maxabs(final.u - comparand.final.u) / max(maxabs(final.u), maxabs(comparand.final.u), 1.0)"  op: le  value: 1.0e-12
  #                         (the normaliser is the one tests.md states; this one is symmetric in the two variants, so which of them is the comparand does not decide the agreement)
  # cases_read: the cases a predicate reads are the cases its captured STATE reads
  #   (the state reads the rule above counts: never the driver's time or step count, nor their history.* / series.*) that ENTER ITS VALUE name — in expr, or in a
  #   bind expr reaches (directly or through another bind), outside a term constant by form (the forms the
  #   reads-state rule above prunes): a read of its own case's state reads every case the scope evaluates
  #   (every target case under `per_case: true`, X under `case: X`), and an at('<case>').final.<var> read reads
  #   that case. An at('<case>') in a bind expr never uses, or multiplied by a literal zero,
  #   reads nothing, and neither does an at('<case>').inputs.<path> normaliser, at('<case>').final.<time variable>
  #   or a coordinate of that case (none of them is that case's state), nor a `comparand.` read (another
  #   target's state).
  # predicate scope: `per_case: true` holds in EVERY target case (a {per_case: {<case_id>: v}} value map when the
  #   threshold varies per case covers every target case). `case: <case_id>` evaluates in exactly ONE target case,
  #   how a CROSS-CASE reduction is read (a convergence order at the finer case, a symmetry residual at the
  #   transformed case), reading the others through at('<case_id>').

dependency:
  # HOST-composed (interface.yaml): the directly-required set of the sidecar below, each with the
  # operations its controlled_spec §5 publishes.
  node_key: "<spec_kind>/<spec_id>@<spec_version>"
  direct_deps:
    - node_key: "<spec_kind>/<spec_id>@<spec_version>"
      kind: "<component|problem>"   # never `profile` (not a node) and never `infrastructure`: the
                                     #   runner harness is the target's, not a dependency of the node
      operations: ["<operation_id>", ...]   # every operation the dep publishes; what this node calls is a subset

public_api:
  # HOST-composed (interface.yaml) from controlled_spec §5 / §5.1, on every node: the COMPLETE
  # published surface — every operation, helper emitters/writers no test exercises included — so
  # Generate publishes all of them and the runner CALLS them.
  published_operations:
    - operation_id: "<spec_id>__<name>"   # every §5 operation_id
  published_types: ["<spec_id>__<type>", ...]   # every §5 published derived type
  module_parameters:                      # each §5.1 module_parameters entry
    - {name: dp, base: integer, value: float64}         # {name, value} (base: integer optional)
    - {name: case_id_len, base: integer, value: 64}
  interfaces:                             # only when §5.1 declares named procedure prototypes
    - name: "<prototype>"
      signature: {...}                    # the §5.1 `interfaces` entry itself
  signatures:                             # each §5.1 op AND type, one {symbol, signature}
    - symbol: "<spec_id>__<name>"
      signature:                          # structured MAPPING, NOT source text: a procedure
        kind: subroutine                  #   {kind, name, args, result?} or a type {name, components};
        name: "<spec_id>__<name>"         #   entity {name, rank?, intent?, spec:{type, kind?, len?,
        args:                             #   name?, alloc?}}. Generate renders it to the target language
          - {name: a, intent: in, spec: {type: real, kind: dp}}   #  (phase_02 §2-1).
          - {name: b, intent: in, spec: {type: string, len: case_id_len}}

drive:
  # REQUIRED on a `problem` / `component` node, REFUSED on an `infrastructure` one (issue #589). The kind
  # is the one spec/registry/spec_catalog.yaml records for `meta.spec_id`: an IR the catalog cannot answer
  # for is refused. `drive` is the contract the host-rendered
  # DRIVER of one case is rendered to: every schema variable is a
  # state the driver allocates to the extents its bound dummies' §5.1
  # `dims` give (an array no entry running the case binds: its `shape_expr`, each token resolved through
  # ANY entry's rank-0 dummy of that name, or where no entry has one the case's scalar `derived` value of that name, against
  # this case's inputs — none, or two entries that disagree, is refused) and fills from `initial_state` (a logical state, a `calls` or `record` state of a procedure binding, and every variable `init` writes
  # start at 0); it calls `init` once, captures `initial/`, calls `step` once (no `loop`) or up to `loop.n_step`
  # times, and captures the final state (a continuation case: `restart` in the `case` block). A refusal is a `false` result, never a stop: a false `init`
  # refuses the case (both captures still written); on a `loop` node a step is COMMITTED only on a true
  # result (the state copied back, `step` advanced, `t = t_start + step * dt`, the series entry appended,
  # a sample written every `every` steps), an `out` array starts each call NaN-filled (a committed cell the
  # call leaves unwritten folds to a non-finite series entry, and a predicate that reads it is refused), and a false result ends the loop on the last committed state;
  # on a node without `loop` the one call runs on the states themselves, each `out` starting at its
  # `initial_state` content, and `step` becomes 1 only on a true result. After every call each logical
  # `out` is written into its state as 1 / 0.
  init:                                    # optional; ONE entry, never a list
    operation: "<spec_id>__init"
    result: "<a logical out dummy>"
    arguments: {"<dummy>": "<binding>"}
  step:                                    # one entry, or a LIST of entries each adding `cases: [<case_id>, ...]`
    operation: "<spec_id>__step"           # a problem's `__step`; a component's published operation
    result: "<a logical out dummy>"        # (d) the operation's input-guard logical
    arguments: {"<dummy>": "<binding>"}
  loop:                                    # optional; absent = ONE call per case
    n_step: "<ref>"                        # <ref> = inputs.<path> | derived.<name> | state.<var> (a scalar `init` writes)
    dt: "<ref>"
    t_start: "<ref>"
    t_end: "<ref>"                         # required with `loop` (e)
  history:                                 # REQUIRED with `loop`, refused without it: the variables sampled; `{}` when tests.md says `history: none`
    <var>: "inputs.<path>"                 # a schema variable -> the input holding ITS stride (an inputs reference only; 0 means no sample); variables of one tests.md `history:` line share that line's input, a variable absent is never sampled
  restart_points:                          # REQUIRED with `loop`, refused without it
    every: "inputs.<path>"                 # the input of tests.md's `restart_points:` line (an inputs reference only; 0 means no restart point)
  distribute:                              # REQUIRED (issue #610): the spatial axes, `axes: []` for `distribute: none`
    axes:                                  # grid-dimension order (axis k splits along grid dimension k+1); at most 2
      - {name: x, cells: "inputs.<path>", ghost: "inputs.<path>", extended: "inputs.<path>", min_block: 2}
  # `distribute` TRANSCRIBES the tests.md `distribute:` line member for member (its form and what each
  #   member means: docs/TESTS.md §Description format): each `cells` / `ghost` / `extended` is the line's
  #   path with `inputs.` prefixed, present iff the line names it (`extended` requires `ghost`), and
  #   `min_block` the line's (1 when absent). The layout of every array is DERIVED from its dims tokens.
  # BINDINGS (an `arguments` value): "inputs.<dotted path>" (the case input, a nested list for an array),
  #   "derived.<name>", "state.<var>" (a schema variable), "time" (the driver's t), "step" (the committed
  #   step count), "block.<axis>.first" (a rank-0 integer `in` only: the global index of the first owned cell
  #   along a declared axis, 1 on a serial driver, and the binding — not the literal 1 — of a dummy the spec
  #   describes as that index; where the driver hands the operation a BLOCK of the case, a rank-0 dummy bound to
  #   an axis's `cells` / `extended` input receives the block's count (plus twice the ghost width for `extended`),
  #   and a dummy that needs the case's whole count binds a `derived` entry whose value is that input
  #   (`derived.nx_g: inputs.<cells path>`), never the input itself), a number or boolean literal, or a PROCEDURE BINDING for a dummy whose type is `procedure`
  #   and for no other:
  #     {procedure: "<expression>", calls: "state.<scalar>", record: {"<prototype in dummy>": "state.<rank-1>" | ["state.<var>", ...]}}
  #   The host renders a procedure of the prototype the dummy's `interface` names. It assigns the prototype's
  #   one real array `out` elementwise from the expression, which reads only the prototype's rank-0 real and
  #   same-rank real `in` dummies, `inputs.*` and the constants, and calls only abs, sqrt, exp, log, sin, cos,
  #   min, max. `calls` (optional) names a scalar state the driver counts the calls into. `record` (optional)
  #   stores what the operation passed at its first calls: a rank-0 dummy into ONE rank-1 state, one entry per
  #   call; an array dummy into a LIST of states of its rank, one per call. The `calls` and `record` states are
  #   the driver's: they start at 0, take no `initial_state` entry, and count as bound and as written by
  #   the entry.
  # BY DUMMY INTENT, gate (b): `in` takes any binding but a procedure binding, an array dummy an array value; `inout` is
  #   an array bound to "state.<var>" (a rank-0 `inout` is refused); an `out` array binds "state.<var>"; a
  #   logical `out` binds "state.<var>" of a `scalar` schema variable (a LOGICAL STATE, no `initial_state`
  #   entry); a rank-0 real / integer `out` of `init`, or of `step` on a node WITHOUT `loop`, binds
  #   "state.<the dummy's own name>", and of `step` on a `loop` node is refused (a kernel scalar is not a
  #   per-step fact; a run-wide extremum is the host's fold over series.* / history.*). Every dummy of each
  #   bound operation is bound exactly once, by no key that is not a dummy; a state array has at most one
  #   reading (`in` / `inout`) and one writing (`out` / `inout`) dummy per entry, and on a node without
  #   `loop` an `in` / `out` pair binds two DIFFERENT states; on a `loop` node a pair binds ONE state, or
  #   each step starts again from the initial state, with no gate to say so (the host cannot tell
  #   a pair from two unrelated arrays): the reviewer judges it. Every schema variable is bound by a dummy of
  #   `drive`.
  # CLASSES ARE PER CASE: for case `c` they follow from `init` and the `step` entries that run `c` (one
  #   entry on the mapping form; the entry whose `cases` lists `c` on the list form). A predicate reads
  #   kernel state in `c` only through a variable an entry running `c` writes (`final.<v>`, its history and
  #   series), or `init` writes (`initial.<v>`); it must read some in EVERY case its scope evaluates, and every
  #   target case of a test must be valued by a read that is kernel state in THAT case, or on an
  #   `xfail` test by a flag predicate with `value: 0`.
  # GATES (TestContract.static, primary_evidence.drive_violations; each a `TestContract fail`): (a) a `problem`
  #   publishes `<spec_id>__step` and every `step` entry names it; (b) the intent rules above, and the
  #   procedure binding as stated above; (c) each array
  #   dummy's `dims` (a dims-less one: its state's `shape_expr`) EVALUATE PER CASE under the entry's bindings
  #   — a token naming a rank-0 dummy bound to an input, a `derived` value or a literal, or in a `shape_expr` a
  #   scalar `derived` value, resolves, `nx + 1` arithmetic included, any other token is refused; an extent of 0 or below only on a case only `xfail` tests target
  #   (the flag judges it); an array no entry running the case binds: as the
  #   driver block states — every dummy bound to one state gives the same
  #   extents, a numeric `shape_expr` extent agrees, and an array input or `derived` value has its dummy's
  #   extents; (d) `result` above; (e) `loop` references resolve (`state.<var>` only to a scalar `init`
  #   writes), `t_end` is declared, a rank-0 `step` dummy named `dt` binds `loop.dt`'s reference and one
  #   named `t` binds `time`; (f) `initial_state` as the `case` block states, under each case's classes, a `calls` or `record` state
  #   of a procedure binding taking no entry; (f') a `step` list's
  #   `cases` partition `test_case_set` exactly once, and a `loop` node has one mapping entry; (g) the
  #   `initial_state` / `derived` name rules of the `case` block, checked statically; (h) `step_series`,
  #   `state_history` and `restart_points` as their `required_evidence` entries state; (i) the one-call scalar pairing
  #   (`predicates`); (j) the `predicates` rules, unchanged; (k) every variable `init` writes is read by a
  #   predicate over `initial.<v>`, and for a scalar that `loop.n_step` / `loop.dt` references, that predicate also
  #   reads `initial.<a>` of an ARRAY `init` writes; (l) THE ZERO-STEP CLOSURE, matched by its TEXT after
  #   whitespace normalisation: on a `loop` node every `pass` test carries `quantity: run.n_step`,
  #   `expr: "final.step - <ref>"`, `op: eq`, `value: 0`, <ref> the counterpart of
  #   `loop.n_step`'s binding and nothing else: that `derived.<n>` / `inputs.<path>` verbatim, or, for
  #   `n_step: state.<n>` (a scalar `init` writes), `initial.<n>` or `final.<n>` — and then also the `init`
  #   result's flag eq 1 (a refused `__init` planning 0 steps satisfies `0 - 0`); on a node without `loop`
  #   every `pass` test carries the `step` result's flag eq 1 (ONE result its cases' entries share); each
  #   over ALL the test's target cases, under its fixed quantity (`run.n_step`, the result's name), which
  #   the test's tests.md `quantities` line lists; (m) a `loop` node's tests.md carries its
  #   `history:` lines (docs/TESTS.md §Description format) — one per stride input, or `history: none` — and ONE
  #   `restart_points:` line: `drive.history` is EXACTLY the lines' variable -> input map (the input spelled without
  #   `inputs.`; no variable added, dropped or moved to another stride), `drive.restart_points.every` the
  #   `restart_points:` line's input, and each case's input equals the line's number; a node without `loop` carries
  #   neither line; (n) on a node
  #   with axes, each axis input is an integer of every case bound to a rank-0 integer dummy; every array
  #   dummy has `dims`; each dims token is `cells` (cell), `cells + 1` (face), `extended` or `cells +
  #   2*ghost` (ghost), or names no axis input (a literal, `ncomp`, a ghost width alone), any other form
  #   is refused; a `record` state takes the layout of the prototype `in` dummy it records and its
  #   `shape_expr` agrees; no `out` / `inout` and no record is ghost-extended; no rank-0 real / integer `out`
  #   of a one-call `step`; per case each extent fits its layout, and a case whose `extended` is not cells
  #   + 2*ghost is refused when tests target it and all are `pass`; (o) the tests.md carries ONE `distribute:` line
  #   equal to `drive.distribute` (axes in order, paths as strings, `min_block`); (p) a continuation case
  #   is on a `loop` node, its `restart` exactly `{from, step}` (`step` an integer >= 1), its base another
  #   case, no continuation, targeted by a `pass` test and no `xfail` test, the base's `restart_points.every` >= 1
  #   dividing `step` and `step` below a host-data `n_step`; and per restart variable `<v>` a `pass` test
  #   targeting exactly the base and the continuation carries `quantity: restart.<v>`, `case:
  #   <continuation>`, `expr: "maxabs(final.<v> - at('<base>').final.<v>)"`, `op: le`, `value: 0`, no
  #   `bind` (a `bind` or a comparand under that quantity is refused); (r) a `loop` node with continuation
  #   cases carries ONE tests.md `restart:` line stating exactly them (`<case> = <base> @ <K>`); a node
  #   without `loop` none; (q) a `problem` (the catalog's kind) whose `drive` declares `loop` carries at
  #   least one continuation case. The host also
  #   EVALUATES every case (primary_evidence.evaluate_case_inputs) and refuses a non-finite value, a shape
  #   mismatch, a host-data `loop.n_step` that is not an integer >= 1, a host-data `loop.dt` <= 0, an `every`
  #   that is not an integer >= 0, and, when all four `loop` references are host data,
  #   |t_start + n_step * dt - t_end| > 4 ulp(t_end); a case only `xfail` tests target may carry
  #   an invalid dt, the kernel's refusal being its subject (both checks spare that dt alone), and a
  #   `derived` entry with no value at its inputs (a division by zero, a non-finite result, a reduction
  #   over an empty array) is evaluated as 1 there, later entries reading that 1. No gate parses a threshold.
```

### `<ir_ref>/dependency_graph.json` sidecar (conductor-authored)
The conductor writes this at Compile (`workflow_conductor._write_dependency_graph`), copies it into
`<ir_ref>` at TestContract phase start, and derives it from `deps.yaml` + `spec_catalog.yaml` — a leaf-non-writable managed path (like
`test_contract_static_meta.json`; no `operations`):
```yaml
{ "node_key": "<kind>/<id>@<v>",
  "all_nodes":       [{"node_key": "...", "topo_level": <int>}, ...],   # incl. self; topo_level = height
  "transitive_deps": [{"node_key": "...", "via": ["<intermediate>", ...]}, ...],
  "profiles":        [{"node_key": "profile/<id>@<v>", "profile_id": "...", "profile_version": "...",
                       "version_constraint": "...",
                       "components": [{"component_id": "...", "version_constraint": "..."}]}, ...],
  "generated_by": "conductor" }
```
The host directly-required set, which is the IR's `direct_deps`, is
`{all_nodes} − {self} − {transitive_deps}`.

`profiles[]` records the `profile` this node ADOPTS. The profile is never in `all_nodes` — the host
resolves it, it is not a certified node (issue #175) — while every `component` it SELECTS is, as an
ordinary member of the directly-required set. `components[].version_constraint` is the profile's
own declaration; the version each resolved to is in `all_nodes` alone. The key is always present
(`[]` when none is adopted); its ABSENCE means a pre-#175 sidecar and is a `TestContract fail`.

### `shape_expr` allowed forms
`spec/schema/ir/shape_expr.schema.json` is the canonical source. Limited to the 3 forms `scalar` (case-insensitive) / `[d1, d2, ...]` / `(d1, d2, ...)`. Function-call notation such as `vector(N)` / `matrix(M,N)` / `tensor` is forbidden and is a `TestContract fail`. Each dimension token `d_i` is itself limited to an **unsigned integer literal or an identifier**: arithmetic (`[nx + 2*ng]`, `[n-1]`), decimals (`[3.0]`), and signs (`[-3]`) are all a `TestContract fail`. For a computed extent, introduce a named dimension symbol (`nx_total`) and write that name as the token.

# Runner output contract (perf.json / raw/)

> **Audience: a runner-authoring `Generate` leaf and its reviewer.** The single
> canonical source for *what the `runner` must emit* and *how it serializes it* — §3
> (`raw/` evidence) is what the harness `SourceReview.verify` reviewer holds the executable
> entry against (H6–H8). There is no §1:
> the diagnostics document it specified was retired by
> [issue #582](https://github.com/seiya/spec2science/issues/582), and the other sections keep
> their numbers so that a citation holds. It supersedes the runner-output rules once duplicated in
> `phase_02_generate.md` §2-1, `phase_04_validate.md` §4-1, and
> `PERFORMANCE_DIAGNOSTICS.md` §2/§6. The deterministic `Build` / `Validate.execute`
> steps take their contract from `phase_03_build.md` / `phase_04_validate.md`.

> **Scope note (R1/M3c-β → M3d).** On an *M3c node* (a physics node of a target the host
> authors the build control file and renders the runner for, over that target's harness) the
> `runner` is **host-rendered**, the **driver** — the leaf authors the model alone, the harness
> owns the JSON assembly, and the host authors the verdict. A rendered runner calls no writer but
> the capture operations and the performance writer. What it does per case is §3, and what it reads is §6.
> Since M3d this doc is **not for a physics `Generate` leaf** (it authors no runner). It
> governs the runner-authoring one — the `infrastructure` self-test — and its reviewer.
> Both get it (issue #169) as the seed `runner_output_contract.md`: whole,
> followed by the target language's runner-output binding (issue #289), in both
> `harness`-shape `generate` trees. The *authoring* rules below survive as
> **deterministic backstops** (name / forbidden-output / JSON-descriptor /
> capture-directory gates in `validate_pipeline_semantics.py`).

The `runner` emits **only** `perf.json` and the `raw/state_snapshots/` captures
(plus `stdout.log` / `stderr.log`). It must **never** write
`verdict.json`, `aggregate_verdict.json`, `summary.json`, or `trial_meta.json`
— the host authors those at `Validate`. The check is a substring match
against the **whole runner source including comments**: even an identical
string inside a comment or example is a fail.

## 2. `perf.json` (required fields)

One `perf.json` per run: one `write_perf` call, after the last case, never
rewritten. Required fields (a custom minimal
schema such as `{case_count, wall_seconds}` is rejected by the `post_execute`
gate, which mandatorily verifies `walltime_sec` / `throughput_cells_per_sec` /
`parallelism`):

- `case_id`: string
- `target`: `cpu|gpu|...`
- `walltime_sec`: elapsed wall-clock seconds, final before `write_perf` is called.
  - On a host-rendered driver it is the sum over the calls of the `step` operation alone: reading a
    case, allocating, `init`, the captures, the series fold and the samples are outside it. A run
    whose calls measure no positive time writes `1.0e-9`.
  - On a hand-authored runner it is the case executions: from before the first case to after the
    last, the work `steps` / `cells_updated` count. The run-wide writers and a self-test's re-parse
    of its own `perf.json` are outside it.
- `steps`: number of execution steps. On a host-rendered driver, the sum over the cases of the
  committed steps this process ran.
- `cells_updated`: total updated cells (`nx*ny*nz*steps` etc.). On a host-rendered driver, the sum
  over the cases of those steps times the cell count of the case's largest state array,
  saturating at the default integer's largest value. No gate reads `steps` or `cells_updated`.
- `throughput_cells_per_sec`: `cells_updated / walltime_sec`
- `parallelism` (required object): `mpi_ranks` / `threads_per_rank` /
  `gpu_devices` / `parallel_degree_total`
  (`= mpi_ranks * threads_per_rank * max(gpu_devices,1)`); a process-grid harness
  adds `process_grid` (`[p1, p2]`), a device harness `block_size` (threads
  per block; #512)
- `timestamp_utc`: ISO8601 (recommended)

A `perf.json` missing `parallelism` is invalid/unjudgeable.

## 3. `raw/` primary evidence

The required composition is IR-driven —
`spec.ir.yaml.io_contract.raw_requirements.required_evidence` is the canonical
source; do not uniformly require a fixed minimal composition.

The captures of a run are the records under `raw/state_snapshots/`. A runner writes them only
through the capture interface of the target's harness (the harness's `controlled_spec.md` §3.2):
it starts a case's output, puts named float64 values into the open record of a **group**, commits
the record with the committed `step` and the time `t`, and ends the case's output. Which files
hold the records is the target's **output format** (`output.format` of the target profile). The
harness's spec states that layout, and the host reads it through the format's capture store
(`docs/backends/output_format/<id>/CAPTURE_LAYOUT.md`). No runner and no rule of this document
names a capture file. The host creates the format's directories under `raw/state_snapshots/`
before every run, on every node, and a runner creates and lists none.

**What each operation does**, whatever the format. `capture_open(case_id, vars,
restart_point_capacity, series_names, series_capacity)` starts a case's output (its layout
says what it writes); one case is open at a time. `capture_real` and `capture_array_r1..r4(group, name,
value)` put a value into the open record of `group`; in `series` a value is a scalar and its
name is one of `series_names`, which never hold `step` or `t`. `capture_commit(group, step, t)`
closes that record: it holds exactly the values put into `group` since that group's previous
commit, with `step` and `t`, and a `series` commit closes one row. `capture_close()` ends the
case's output. A call with no case open (`capture_open`: with one open), with a `group` that is
none of the five, with an array put into `series`, with a `series` name outside
`series_names`, or with `step` or `t` among `series_names` stops the program with a non-zero
exit status. A non-finite value is written,
never refused by the harness.

- **`final`** — when `state_snapshots` is required, **exactly one record per case**: the state
  after the case's last call. A case is a `case_id` the runner receives on argv
  (`--cases <path> <case_id>...`, one positional per case the invocation runs: a
  continuation case runs alone, below); a case whose `final` record the host does not find fails
  `Validate.execute`'s per-case deliverable gate. Each record must
  hold **every** declared state variable, in every case and on every node (a harness
  self-test as a host-rendered runner), each shape-matching its `snapshot_schema.json`
  declaration (its `shape_expr`), with the `step` and the time its commit carries (the schema's
  `time_variable`, of shape `time_shape_expr`). A case that rejects its input or
  produces no meaningful values (e.g. a `*_xfail` length-guard case) **still
  captures every declared variable, shape-valid**: `0.0` or zeros of the declared extents.
  The host refuses an empty array in a capture, with two exceptions: a variable the node's
  `tests.md` `zero_extent:` line names, which holds no element in any record, and the state
  of a host-rendered driver's zero-extent guard case. It may additionally record a guard flag.
  - Correct (a guard case, `x` declared `[3]`): `x` captured as three zeros, `invalid_rejected` as `1.0`.
  - Wrong: `x` not captured → `post_execute` fails with "declared state_variables missing"; and `x` captured with no element → the host refuses an empty capture.
  - **No placeholder text.** `post_execute` scans every file under
    `raw/state_snapshots/` (`snapshot_schema.json` included), spaces and newlines
    removed, for `"dummy"` / `"placeholder"` / `"sample": "state_recorded"`; a hit
    fails (`placeholder content detected`). Each pattern carries its own quotes, so
    the fail condition is a key or string value exactly `dummy` or `placeholder`, or
    a `sample` field valued `state_recorded` — anywhere in the file.

  When `required_evidence` does not declare `state_snapshots` as required,
  `raw/state_snapshots/` must not be required.
- **`initial`** (host-rendered runners) — the driver the host renders for an M3c physics node
  commits a SECOND record of each case, before the first call of `step`, after `init`, of
  exactly the shape above (Z6, issue #255). It is a deliverable of that runner and is
  shape-checked like the `final` record. A harness self-test commits one in the cases its
  `tests.md` states, and it is shape-checked the same.
- **`history`** (a host-rendered runner on a node whose `drive` declares `loop`, when the IR
  requires `state_history`) — at committed step `<k>`, the variables whose stride
  (`drive.history`; 0: never) divides `<k>`, of the shape above; no record if none is due.
- **`series`** (the same node, when the IR requires `step_series`) — one row per committed step
  the case ran, holding exactly the names the IR's `step_series` entry declares: `step`, and
  `<v>_min` and `<v>_max` of every array state. Each row also carries its `t`, which is not a
  series name. The driver folds the extrema over the committed state and carries a non-finite
  committed cell into the row as `NaN`, and the host's series reader refuses such a row. Every
  case has a series, with no row where it committed none; on a node that declares no
  `step_series` the host does not read it.
- **`restart_point`** (the same node, when the IR requires `restart_points`) — the
  restart variables every `drive.restart_points.every` committed steps (0: none).
- **A harness self-test** commits `history` records, `restart_point` records and `series` rows
  in the cases its `tests.md` states, each at the steps and holding the variables stated
  there, when its IR requires `state_history`, `restart_points` and `step_series`; its series
  holds exactly the names its `step_series` entry declares, in every case.

**What the driver captures.** An `initial` or `final` record of a host-rendered driver holds every
state variable; every record carries the `step` and the `t` of its commit. Per case the driver reads the case through `__read_case` and the getters
(§6), allocates each state and fills it from the case's `initial_state`, and calls `init` if `drive`
declares one on the state itself; a false `init` result leaves the case with both records committed
and no step. It then commits the `initial` record. On a node whose `drive` declares `loop` it calls
`step` up to `n_step` times through work copies: an `inout` dummy receives a copy of the state and every `out`
array a NaN-filled work array. A true result commits the call: the state is copied back, `step`
advances, `t = t_start + step * dt`, a `series` row is committed, then the `history` and `restart_point` records due at
that step. A false result ends the loop on the last committed state. After `init` a loop node's driver
reads `restart.step`; at `K` > 0 (a continuation case: another case continued from its step `K`,
`phase_04_validate.md` §4-1) it restores each `restart.<v>` and starts `step` at `K`. Without `loop` it makes ONE call on the
state itself, each `out` starting at its `initial_state` content, and `step` becomes 1 only on a true
result. After every call each logical `out` is written into its state as 1 or 0. It then commits the
`final` record and ends the case's output; after the last case, `__write_perf`.

## 4. JSON serialization (UTF-8)

`perf.json`, and every capture file a harness writes under `raw/` in an output format that is
JSON, must be a UTF-8 JSON object restorable by a standard JSON parser. Every finite numeric token follows
RFC 8259 (`.123` / `-.123` with a missing leading zero are forbidden).

**A non-finite real** is written as the literal token `NaN`, `Infinity` or `-Infinity`
(`NaN` whatever the sign bit), chosen by branching on the value, never by handing the
value to a numeric format. These three tokens are the one departure from RFC 8259 this
contract takes: they are exactly the non-finite tokens the host's reader accepts, and
any other spelling a numeric format may print for the value (`nan`, `-nan`, `inf`;
a processor-dependent `NaN(...)`) makes the document unreadable. A non-finite value is never written as
`null`, and serializing one never stops the program: the token is
written and the other cases' evidence is still owed. A writer may still stop on an input outside a
range it states for its own arguments (a non-positive `walltime_sec`, which `-Infinity` also
is); that is a refusal of the input, not a spelling of the value, and a value's being
non-finite is never such a range. What the host does with the value is decided elsewhere —
a non-finite value in a declared state variable or the time variable of a capture a
primary predicate reads is a `structural_violation` naming the variable
(`phase_04_validate.md`).

The writer rules a runner of a given language follows to satisfy this — which of its
format descriptors are forbidden for a JSON token and the canonical safe idiom — are that
language backend's: `docs/backends/language/<language>/RUNNER_OUTPUT.md`. The host appends it
to this document wherever this document is seeded whole.

## 5. Other runner constraints

- When the target profile's `toolchain.language` is a compiled language (its language
  backend declares `COMPILED`), the `runner` must not launch an external interpreter
  (`python` / `bash` / `sh` / `node`).
- The `runner` writes its output paths **relatively** so a `cd $(RUNDIR)` in the
  `make test`/`check` target redirects them under the run dir (see the build
  system's control-file document, `docs/backends/build_system/<id>/CONTROL_FILE.md` §2).
- The `runner` is **always** invoked with `--cases <path> <case_id>...`:
  by `run_program` directly and by the `make test`/`check` target (which forwards
  the same argv, so the re-run writes the same captures as `run_program`'s). It
  may treat a missing `--cases` as a hard error (no no-argv mode needed); it takes
  the path positionally; no file need be there. The directory of that
  path is where the case files are (§6).

## 6. The case file

- The host evaluates each case's inputs and writes the result to
  `case_inputs/<case_id>.json` in the directory of the `--cases` path, before the program runs, for every
  case of the IR that is no continuation: at every `Validate.execute`, where it is all the program is handed, and in a `workshop leaf`'s
  `run` operation beside the IR the host seeded in its tree (a continuation's: `phase_04_validate.md` §4-1).
  The `runner` opens this file through the certified harness's `__read_case`
  and reads each value through the typed getters; it does not parse the file itself.
- The file is one flat JSON object, which the host writes on one line with sorted keys. A reader admits JSON
  whitespace (LF, CR included) wherever JSON does, in any key order. A key is
  a name: `inputs.<path>` for an input, `derived.<name>` for a host-evaluated derived value the case's `drive` reads,
  a state variable's name for its initial content, and on a `loop` node `restart.step`, with a continuation's `restart.<v>` (§3). On an
  `infrastructure` node it holds every numeric `inputs.*` leaf of the case, a boolean written as
  `1` or `0`.
- Each value is an RFC 8259 number or a rectangular nested array of numbers of depth 1 to 4
  (the leading array index outermost, as the capture operations write it), an empty array admitted. This
  grammar is not §4's: a number is spelled as the host's serializer spells it (`3`, `0.1`,
  `1e-30`), and no non-finite token occurs, because the host refuses a non-finite input.
- The certified harness's reading operations are the only reader:
  - `__parse_cases` keeps the path when it returns `ok = true`, and a call that returns
    `ok = false` leaves the kept path as it is. The token array holds that path whole, so its width
    is not `case_id_len`.
  - `__read_case(case_id, ok)` reads the file of `case_id` from `case_inputs/` in the directory of
    the kept path (no directory part: the current directory), the whole file whatever its length.
    `ok = true` replaces the loaded case. `ok = false` loads none, so no value of an earlier case
    remains readable. It is `false` exactly when the file is absent, when no `__parse_cases` has
    succeeded, or when the file, its keys' bytes aside, is not one JSON object or holds a nested object, a string value,
    `true` / `false` / `null`, a non-finite token, an array that is not rectangular (ragged or of mixed depth), an array deeper than 4, a `\`
    in a key, or a number that does not convert to a finite binary64 value. What a getter answers
    for a key holding a blank, or a byte RFC 8259 does not admit in a string, is not stated.
    It never stops the program.
  - `__get_real(name)` reads any number token; `__get_int(name)` an integer token (no fraction, no
    exponent) that fits the default integer; `__get_bool(name)` exactly the token `1` (true) or `0` (false);
    `__get_array_r1..r4(name, a)` allocates `a` to the array's extents, the leading array index the
    outermost JSON level. An empty array gives extent 0 at its level and every level below, so `[]`
    reads at every rank and `[[],[]]` at rank 2 and above.
  - A getter holds no default and takes no `ok`. With no case loaded, a name the case does not hold,
    a scalar asked as an array or an array as a scalar, an array of another nesting depth, or a
    token its type does not admit, it stops the program with a non-zero exit status. Do not call a
    getter inside an output statement: a runtime can hold that unit's lock while the stop runs,
    and the program then hangs instead of stopping.

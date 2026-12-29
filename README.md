# Spec2Science

Spec2Science generates, validates, and certifies weather and climate compute kernels from natural-language specifications.

`controlled_spec.md` (physics and algorithm definition), `tests.md` (verification profile), and `deps.yaml` (dependency declaration) are authored by humans and are the canonical source. Every phase after them is executed by a deterministic conductor (`tools/workflow_conductor.py`), which fulfils the `orchestration agent` role: it launches each judgment-bearing `substep` as one isolated `substep agent` (an `LLM` leaf) under a fixed input/output contract, runs the deterministic gates and the build itself in its own process, and performs every build, execution, and syntax check through the build-runtime library (`tools/build_runtime.py`).

## Scope

- Generate the `model` (physics computation) and the `runner` (execution and judgment coordination) for a computation task defined by a `spec`, targeting `CPU` and `GPU` hardware. The material certified in this tree is Fortran on `CPU`. A second target profile, CUDA C++ on `GPU` (`spec/targets/`), builds its harness, and reaches `Validate` only at an execution site with a GPU that the operator's `sites.yaml` names ([issue #293](https://github.com/seiya/spec2science/issues/293); `docs/ORCHESTRATION.md` §Execution sites).
- Manage specifications under four `spec_kind` values: `problem` (integration scenario), `component` (reusable operation), `profile` (component selection policy), and `infrastructure` (the shared runner harness, one node per `(language, hardware)` target).
- Keep the physics definition separated from execution optimization. `spec.ir.yaml` carries physics-affecting structure in its `case` / `io_contract` sections (the algorithm is the `Controlled Spec`'s, which `Generate` reads) and names no implementation target; execution discretion is held in the target profile (`spec/targets/<target_id>.yaml`) and in the generated bundle's lowering plan (`docs/IMPL_PLAN_SPEC.md`).
- Judge each `node` from its own execution evidence, and aggregate the judgment across its dependency closure.

## Workflow

The core workflow is seven phases. Each phase produces exactly one kind of primary artifact. `docs/WORKFLOW.md` is the entry point of the contract, and `docs/workflow/WORKFLOW_CORE.md` is the canonical source for the common invariants and the per-phase I/O contract.

| # | phase | role | primary artifact |
|---|-------|------|------------------|
| 0 | Spec | manual authoring of the natural-language specification | `controlled_spec.md` / `tests.md` / `deps.yaml` (a `profile` has no `tests.md`) |
| 1-a | Compile | specification → interface (deterministic) | `interface.yaml` |
| 1-b | TestContract | natural-language specification → structured IR | `spec.ir.yaml` |
| 2-a | Generate | Controlled Spec + interface → source code (the IR on an `infrastructure` node) | `source/<source_id>/` |
| 2-b | SourceReview | independent review of the source | `source_review.json` |
| 3 | Build | source → binary (deterministic) | `binary/<binary_id>/bin/` |
| 4 | Validate | execution and pass/fail judgment | `verdict.json` / `aggregate_verdict.json` |

`Tune` (implementation-variant exploration) and `Promote` (publication to `releases/`) are optional flows outside the core workflow. `Tune` is implemented for one node on one target with an external tuner (`docs/TUNING_WORKFLOW.md`), `Promote` is not (`docs/WORKFLOW.md` §Optional flows), and no `spec` in this tree carries an official release.

From `SourceReview` onward, `spec.ir.yaml` is the contract for the calling interface, the cases and the I/O contract; a default-shape `Generate` producer reads the calling interface from `interface.yaml` and is shown neither the IR nor `tests.md`. `Generate` and `SourceReview` alone also read `controlled_spec.md`: the producer takes the algorithm from it, and the reviewer judges the source against it.

Each phase runs an ordered substep sequence, and there are three launch shapes. Every `LLM` substep runs as a `workshop leaf` ([issue #534](https://github.com/seiya/spec2science/issues/534); since PR-J4-b there is no other leaf model and no `leaf:` field to write — the `pure-function leaf` it replaced took a host-inlined closed context and returned one JSON document with no tools). A deterministic substep runs in the conductor's own process. The two producing substeps, `TestContract.generate` and `Generate.generate`, run the producing kind: an agent that edits a host-seeded work tree outside the checkout — on `Generate.generate` asking the host to derive, compile and syntax-check its bundle (on a harness node, also to run and self-test it), on `TestContract.generate` writing the whole IR and asking the host to check it as `TestContract.static` will — after which the host snapshots the tree into one document and runs the gates. The two judging substeps, `TestContract.verify` and `SourceReview.verify`, run the reading kind (adopted on the A/B of 2026-10-25), on every provider: it reads its documents as files in a host-seeded tree, is served no host operation, and writes its one verdict document there, which the host checks and writes as it does a returned one (`docs/ORCHESTRATION.md` §workshop leaf). The agentic leaf of the pre-Z4 design ([issue #171](https://github.com/seiya/spec2science/issues/171)), which ran in the checkout with tools and a hook layer around it, is retired, and a node with no bundle shape fails closed rather than falling back to one.

| phase | substeps | `LLM` substeps |
|---|---|---|
| Compile | none (deterministic) | none |
| TestContract | `generate` → `static` → `verify` | `generate`, `verify`, `dispute` |
| Generate | `generate` → `gate` | `generate` |
| SourceReview | `verify` | `verify`, `confirm` |
| Build | none (a single step) | none |
| Validate | `execute` → `private_verify` → `post_judge` | none |

The deterministic `TestContract.static` and `Generate.gate` substeps route a violation back to the phase's `generate` substep, so a `verify` leaf is reached only on a deterministically-clean artifact. A `minor` finding of `SourceReview` routes back to `Generate`. A finding the test contract's captures can show may carry a test: `SourceReview.verify` launches `SourceReview.confirm`, a reader of the specification and the test that does not see the source, from inside its own loop (which is why the substep sequence does not list it), and the tests it admits are published in a revision of the test contract that `Validate` runs (issue #816 W-3). A repair of a source that failed a test may dispute the test instead: `Generate.generate` then launches `TestContract.dispute`, a reader of the specification, `tests.md` and the test that does not see the source, from inside its own loop; a test it decides mistranslated reopens `TestContract`, and a conflict of `tests.md` with the specification or an ambiguous clause stops the run for the operator (issue #816 W-4b). The conductor blocks `Validate` before `execute` when the dependency DAG is not ready, `Validate.private_verify` scores the certified source on the node's private verification suite when the node declares one (`<spec_ref>/verification/`, issue #788 §2), and `Validate.post_judge` runs the `--stage pre_judge` gate over a run whose own tests passed and classifies the severity of a violation it finds.

## Running a workflow

The host prerequisites — the CLI tools, the Python packages, the target `spec`'s toolchain, the sandbox runtime, and the provider credentials — are one list in [docs/RUNBOOK.md](docs/RUNBOOK.md) §0-1, which also carries pointers to the backend documents that carry the install lines, and the reason code each absence is refused with. Every one of them is refused before the first `LLM` leaf is launched. This paragraph used to be a second list, and it was the longer of the two while the one an operator setting up a machine reads was the shorter (issue #109).

A run reads one Project: the tree of `spec` nodes, target profiles and catalog that `--repo-root` names, default the working directory (`docs/GLOSSARY.md` §14). This repository's own `spec` nodes are the sample Project under `sample/`; the run commands below start in it, and name the framework's tools by their path from there; the suite (§Tests) runs from the checkout root. A Project elsewhere has the same shape with the framework checkout's path in place of `..`.

Create the leaf-`LLM` configuration once, in the Project root. It selects the provider, model, and reasoning effort of each `LLM` leaf, and is the only thing that says what a leaf launches: no flag overrides its contents, and `--llm-config` only selects which file is read. It is gitignored.

```bash
cd sample
cp ../docs/examples/llm_claude.example.yaml llm.yaml
```

Every `LLM` leaf is a billed provider call. One node spends at least four of them per full `TestContract` → `Validate` pass — more when a phase re-rolls — a `--with-deps` closure spends them per node, and a leaf that dies on a provider quota terminalizes the run unless `--wait-usage-reset` is passed.

Start a run:

```bash
python3 ../tools/run_workflow.py <spec_ref> <until_phase> --target <target_id> [--llm-config <path>]

# the dependency closure of one problem node, then the node itself
python3 ../tools/run_workflow.py spec/problem/dynamics/advection_diffusion/advdiff1d_linear validate --with-deps --target fortran_cpu
```

`<spec_ref>` is the `spec` directory of the target node, relative to the Project root, and `<until_phase>` is one of `compile` / `test_contract` / `generate` / `source_review` / `build` / `validate`. `--llm-config` defaults to `./llm.yaml`; a missing default stops the run with `llm_config_default_missing` rather than being filled in. `python3 ../tools/run_workflow.py --help` is canonical for the full option set (`docs/CLI_REFERENCE.md` §Information-acquisition policy); the options a first run needs are:

| option | effect |
|---|---|
| `--target` | the target profile `spec/targets/<target_id>.yaml` the run builds for; required while more than one is declared (`docs/RUNBOOK.md` §1-3) |
| `--with-deps` | resolve the transitive dependency closure and run each not-yet-ready dependency node bottom-up before the target |
| `--resume` | continue the latest (or `--orchestration-id`) orchestration from its checkpoint, recovering `spec_ref` / `until_phase` / the launched configuration |
| `--mode` | `dev` (default): a `major` / `critical` verify finding terminalizes the run. `prod`: it is routed to the diagnostician, which decides how far back to recover |
| `--wait-usage-reset` | sleep out a provider usage limit in place and re-launch the dead substep, instead of terminalizing (bounded; opt-in per invocation) |
| `--rederive PHASE[,PHASE]` | run the named phase(s) of the target although they are certified; the previous output stays eligible, and later phases re-derive only if the forced phase changed its output (`docs/RUNBOOK.md` §Updating a shared dependency spec) |
| `--jobs N` | with `--with-deps`: run up to N dependency nodes whose own dependencies are ready at once, each as a child driver process; the explicit parallel-execution instruction the workflow invariants require (default 1 = sequential; `docs/RUNBOOK.md` §Parallel closure) |

`docs/RUNBOOK.md` is the canonical operational procedure: preflight requirements per backend, the minimal loop, the failure-to-phase routing table, and the recovery procedures.

## Build runtime

The conductor calls the build-runtime library `tools/build_runtime.py` in-process for every `compile`, `run`, `quality check`, and `syntax check`; no leaf imports it (a `Generate.generate` `workshop leaf` reaches its three operations — five on an `infrastructure` node — only through the host-served wrapper, which composes every argument), and no build of the workflow (the host's certification build, a wrapper operation) is a one-off `gcc` / `clang` / `gfortran` call; a default-shape generator's builds of its own tests in its work tree are its own. Its entry points, the validation each applies, and the `command_log.jsonl` record each writes are specified in `docs/BUILD_RUNTIME.md`.

## Artifacts

Trial artifacts are confined to `workspace/` under the Project root (`sample/workspace/` for the sample), and a write outside it fails the phase. `docs/GLOSSARY.md` defines the identifiers below (`node_key_safe`, `ir_id`, `pipeline_id`, `source_id`, `binary_id`, `run_id`).

```text
workspace/ir/<node_key_safe>/<ir_id>/                        spec.ir.yaml, ir_meta.json, dependency_graph.json
workspace/pipelines/<node_key_safe>/<target_id>/<pipeline_id>/ lineage.json
  source/<source_id>/                                        Generate output
  binary/<binary_id>/                                        Build output
  runs/<run_id>/<node_key_safe>/                             Validate output and raw evidence
workspace/orchestrations/<orchestration_id>/                 orchestration_meta.json, agent_graph.json, agent_runs.jsonl
```

`Validate` emits `perf.json`, `verdict.json`, `aggregate_verdict.json`, and `summary.json` per `run_id`. Promoted official-version artifacts live under the Project's `releases/<spec_kind>/<domain>/<family>/<spec_id>/<target_id>/<release_id>/`. `docs/WORKSPACE_LAYOUT.md` is the canonical layout source.

The driver prints the run's event stream on stdout (`--stdout-format human`, or `jsonl` for a caller that parses it) and mirrors it to `workspace/orchestrations/<orchestration_id>/run_logs/`. A run's terminal state is `orchestration_meta.json#status`; the node's physics judgment, including its dependencies, is `aggregate_verdict.json`.

## Repository layout

```text
docs/         workflow contracts, phase specifications, runbook, glossary
spec/schema/  the framework's schemas (the IR's shape expressions, the target profile, the codegen bundle)
skills/       execution procedures (SKILL.md) for the flows an operator runs
tools/        workflow driver, conductor, orchestration runtime, gates, validators, tests
.claude/      the operator's own interactive session: settings, and the development skills
sample/       the sample Project (docs/GLOSSARY.md §14):
  spec/         source specs (problem / component / profile / infrastructure / libraries),
                the target profiles and the registry
  releases/     the component registry, and the promoted official artifacts of the Promote flow (none yet)
  workspace/    trial artifacts (State: untracked, with llm.yaml and sites.yaml)
```

## In-tree specifications

| spec_kind | spec_id |
|---|---|
| `problem` | `advdiff1d_linear`; the methods of physics `shallow_water2d` revision 1, `shallow_water2d_rusanov_p0_ssprk2` and `shallow_water2d_rusanov_p0_rk4`; the methods of physics `shallow_water2d_coriolis` revision 1, assembled models that compose one of those two with a Coriolis process, `shallow_water2d_rotating` (a split `RK4` rotation over the `SSPRK2` method), `shallow_water2d_coriolis_held_ssprk2` and `shallow_water2d_coriolis_held_rk4` (a tendency held over an exchange interval); `shallow_water2d_channel`; `shallow_water2d_channel_subcycled` (an assembled model: it sub-cycles `shallow_water2d_channel`, a member with its own setup operation) |
| `component` | `dynamics_advdiff_flux_1d_upwind_center2`, `dynamics_advection_diffusion_boundary_1d_periodic_copy`, `dynamics_advection_diffusion_time_update_1d_euler1`, `dynamics_shallow_water_flux_2d_rusanov_p0`, `dynamics_shallow_water_boundary_2d_periodic_copy`, `dynamics_shallow_water_time_update_2d_ssprk2`, `dynamics_shallow_water_boundary_2d_channel_mirror`, `dynamics_shallow_water_source_2d_coriolis`, `dynamics_shallow_water_time_update_2d_rk4`, `dynamics_shallow_water_reconstruction_2d_muscl_mc`, `dynamics_shallow_water_flux_2d_rusanov`, `dynamics_shallow_water_source_2d_tc4_forcing`, `dense_solve_lu` (it calls an external library, LAPACK; a run past TestContract needs the library listed for the site, as the runbook's section on external libraries states) |
| `profile` | `dynamics_advdiff_profile_1d_upwind_center2_euler1`, `dynamics_shallow_water_profile_2d_rusanov_p0_ssprk2`, `dynamics_shallow_water_profile_2d_channel_p0_rk4`, `dynamics_shallow_water_profile_2d_channel_p1_rk4` |
| `infrastructure` | `harness_fortran_cpu`, `harness_cpp_gpu`, `harness_fortran_cpu_mpi`, `harness_fortran_cpu_netcdf` |

They are the sample Project's, under `sample/spec/`. `sample/spec/registry/spec_catalog.yaml` is the registry of record for placement and state. The three nodes converted from SCALE, which declare the original code as their oracle, left this repository for a SCALE Project of their own ([issue #705](https://github.com/seiya/spec2science/issues/705)).

## Tests

From the framework checkout, run the default suite in parallel with pytest-xdist.
The examples use 4 workers; adjust the count to the cores available for the run.

```bash
python3 -m pytest tools/tests/ -q -n 4
```

The end-to-end runs (scripted workflow runs, seeded defects through a whole harness or
driver, real leaf CLIs) are marked `e2e` and left out unless `--e2e` is given, a node id
included. Run them before a change to the workflow, and label its pull request `e2e` so
CI runs them too (`docs/DEVELOPMENT.md` §Test suite budget).

```bash
python3 -m pytest tools/tests/ -q -n 12 --e2e -m e2e
python3 -m pytest -q --e2e tools/tests/test_fake_leaf.py::FakeLeafTests::test_compile_to_validate
```

A bare `pytest` runs the default suite serially.
`pytest.ini` sets `testpaths` to `tools/tests` and disables the `randomly` plugin.

The review instrument under `.claude/skills/` — `spec2science-verification/scripts/mutation_check.py` —
carries its tests beside it in `scripts/tests/`. Its skill states the command that runs them
(`.claude/skills/spec2science-verification/SKILL.md`), because no command in this section collects
them — measured at `dfeb73dc`: `pytest tools/tests/` and a bare `pytest` each collect 6266, and
that directory holds 52 tests. (A second instrument, `measure_claude_tool.py`, measured the
leaf tools that went in issue #171, and was deleted in issue #445.)

**That command gets none of the guards `tools/tests/conftest.py` installs** for the suite's
own directory: not the environment strip, not the private-root redirect, not
the secret-root refusal, and `--keep-operator-env` is an unrecognized argument there. Nothing
is known to bite — neither the instrument's tests nor the script read a `SPEC2SCIENCE_*` name,
`CODEX_HOME` or `CLAUDE_CONFIG_DIR` — and no `conftest.py` is placed beside them, so an
instrument test that ever does need a guard has to say so itself.

**The suite ignores your `SPEC2SCIENCE_*`, `CODEX_HOME` and `CLAUDE_CONFIG_DIR` environment
variables** (issue #84). They are per-run knobs that `tools/run_workflow.py` sets in every
node's environment, so the shell most likely to have them exported is one used for this
repository's own work — and a suite that inherits them answers a question about the machine
instead of about the code. Measured at `165c26f`: exporting every such name the tree
reads took a clean run of 5280 passed to 181 failed, none of the failures belonging to any
change. (That commit predates the rename, so spell the names `METDSL_*` to re-take it —
`docs/GLOSSARY.md` §13.) Every run says which names it removed. To run against a knob you
set on purpose, pass `--keep-operator-env`; expect failures that belong to the knob. `tools/tests/conftest.py`
and `tools/tests/suite_env_guard.py` are canonical.

## Documentation entry points

| document | content |
|---|---|
| `docs/WORKFLOW.md` | workflow entry point; `docs/workflow/WORKFLOW_CORE.md` and `docs/workflow/phases/` hold the contracts |
| `docs/SPEC.md` | overall policy, `spec` management requirements, registry requirements |
| `docs/RUNBOOK.md` | operational procedure, preflight, recovery |
| `docs/ORCHESTRATION.md` | orchestration design and contract, including the `workshop leaf` every LLM substep runs as and the history of the `pure-function leaf` it replaced |
| `docs/AGENT_SKILLS.md` | phase-to-`SKILL` mapping |
| `docs/GLOSSARY.md` | canonical terminology and artifact definitions |
| `docs/BACKEND_BOUNDARY.md` | where knowledge of a concrete target-stack technology may live, and which `axis` selects it |
| `AGENTS.md` | conventions every agent working in this repository follows |
| `TODO.md` | incomplete tasks aggregated across the repository |

## License

BSD 2-Clause. See `LICENSE`.

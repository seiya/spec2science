"""Drift guards for the derivation TRANSFORMATION versions (issue #250, Z5).

A derivation key (`tools/derivation.py`) hashes a phase's contract inputs together with the
version of the transformation that turns them into an output. The LLM half of that version is
`LEAF_PROMPT_CONTRACT_VERSION`, whose coupled surface `test_leaf_prompt_contract_drift.py` pins.
This module pins the REST:

* `TEST_CONTRACT_INLINED_DOCUMENTS_VERSION` — the documents the test_contract pair is seeded IN FULL: the
  four parts of the test_contract phase contract since issue #750 PR-3 split `phase_01_compile.md`
  (the producer is seeded all four, the reviewer the IR schema and its own part); before it the
  one file, and the two IR examples until issue #737 (the `impl_defaults` schema was a member
  until R4-a PR-3, issue #284, which deleted it with the IR section). The prompt drift
  test refuses to pin them under `LEAF_PROMPT_CONTRACT_VERSION` because a bump of THAT version
  had two side effects (it stopped the certified sibling exemplar, deleted in issue #816 W-2c,
  offering earlier-version exemplars, and refused `--resume` across it); a bump of this one has
  exactly one effect — every node's
  TestContract re-derives — and re-pinning without a bump is the maintainer saying "this edit did not
  change what a valid IR is". Either way the decision is made ONCE, here, instead of a typo
  fix invalidating the corpus through a per-node hash.
* `RENDER_VERSION` / `BUILD_VERSION` / `EXECUTE_VERSION` / `VERDICT_VERSION` — the identity of
  the code that implements each deterministic stage, as a digest of the implementing FUNCTIONS'
  source (`inspect.getsource`, for the conductor's methods, which live in a file that changes on
  most branches) and of whole FILES (for the dedicated modules, which change rarely). A digest
  moves on a comment edit too; that is accepted — the alternative, pinning behaviour, is what the
  stages' own tests do, and this pin is only the prompt to ask "did the transformation change".
* `GENERATE_VERSION` — the default-shape Generate (issue #816 W-2c), of which the digest covers
  the published-surface headers alone: they are the one host render that Generate writes into its
  certified source, and Build copies them. The same members are `RENDER_VERSION`'s, for the harness
  shape, so an edit that changes a header bumps both.
* `SELF_TEST_VERSION` (`tools/self_test.py`, issue #788 §1 PR-3) — the self-test a Generate
  output is accepted under, the generate tuple's last member: pinned the same way, and bumped
  in `tools/self_test.py` rather than in `tools/derivation.py`.
* `CALIBRATION_VERSION` (`tools/private_suite.py`, issue #788 §2 PR-2) — what a calibration of
  a private suite lays out, scores and requires of its controls: a member of the calibration
  key (`Conductor._private_suite_calibration_inputs`), not of a derivation key, pinned the
  same way and bumped in `tools/private_suite.py`. The render, build, run, verdict and
  self-test transformations a scoring runs are members of that key by their own versions, so
  they are not pinned here again. The assembly and the bundle contract a control is held to
  (`workshop_tree.assemble_bundle_document`, `codegen_bundle.pure_bundle_contract_violation`
  and the conductor's inputs to them) are in neither: they are the Generate leaf's contract,
  which no derivation key versions either, and a kept calibration outlives a change to them
  until `--force`.

Each pin here is resolved the same way as the prompt-contract one: on failure, EITHER re-pin
the digest (behaviour-preserving edit) OR bump the constant in `tools/derivation.py` AND add
the new pin (every key of that phase moves). Historical pins are kept so an empty bump or a
silent revert is refused.

The third class of this module is the inlined-document CENSUS: every `pure_context` key the
launch tables declare is classified as node INPUT DATA (hashed per node by the derivation
inputs, or produced by an upstream phase whose output hash is), a CONTRACT document pinned by
the prompt drift test, or a compile-inlined document pinned here. A key added to a table without
a row here fails, so a static document can never be inlined without a version watching it.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import unittest
from pathlib import Path

import tools.derivation as d
import tools.execution_sites as es
import tools.orchestration_runtime as ort
import tools.target_profile as tp
import tools.workflow_conductor as wc
from tools import leaf_contract
from tools.private_suite import CALIBRATION_VERSION
from tools.self_test import SELF_TEST_VERSION

_REPO = Path(wc.__file__).resolve().parents[1]


def _file_digest(rel: str) -> str:
    return hashlib.sha256((_REPO / rel).read_bytes()).hexdigest()


def _source_digest(obj: object) -> str:
    return hashlib.sha256(inspect.getsource(obj).encode("utf-8")).hexdigest()  # type: ignore[arg-type]


def _digest(members: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(members, sort_keys=True).encode("utf-8")).hexdigest()


# The compile-inlined documents, by the KEY the compile builders declare them under
# (`PURE_CONTEXT_REQUIRED_KEYS[("test_contract", "generate")]`) and the path each reads
# (`Conductor._build_leaf_test_contract_context`).
TEST_CONTRACT_INLINED_DOCUMENTS: dict[str, str] = {
    "phase_contract_document": ort.WORKFLOW_PHASE_DOC_BY_STEP["test_contract"],
    # The other three parts of the test_contract phase contract (issue #750 PR-3).
    "ir_schema_document": "docs/workflow/phases/phase_01_test_contract_ir_schema.md",
    "test_contract_gates_document": "docs/workflow/phases/phase_01_test_contract_gates.md",
    "test_contract_verify_contract_document": "docs/workflow/phases/phase_01_test_contract_verify.md",
}


def contract_documents_tuple() -> dict[str, str]:
    return {key: _file_digest(rel) for key, rel in TEST_CONTRACT_INLINED_DOCUMENTS.items()}


def registry_attr(capability: str) -> str:
    """The `CAPABILITY_MODULE_ATTR` row a capability dispatches by (the submodule name)."""
    from tools.backends import registry
    return registry.CAPABILITY_MODULE_ATTR[capability]


def _value_digest_of_column_limit() -> str:
    from tools.backends.language.fortran import runner
    return hashlib.sha256(f"fortran:{runner.MAX_RENDERED_LINE}".encode("utf-8")).hexdigest()


def generate_tuple() -> dict[str, str]:
    """The published-surface headers a default-shape Generate writes into its source (its own and
    the copy of each closure member's): the renderer, its lowering, the dispatch, the writers."""
    return {
        "tools/backends/language/cuda_cpp/header.py":
            _file_digest("tools/backends/language/cuda_cpp/header.py"),
        "tools/backends/language/cuda_cpp/signatures.py":  # the header's lowering
            _file_digest("tools/backends/language/cuda_cpp/signatures.py"),
        "registry interface_header attr": registry_attr("interface_header"),
        "Conductor._interface_header_module":
            _source_digest(wc.Conductor._interface_header_module),
        "Conductor._interface_header_text":
            _source_digest(wc.Conductor._interface_header_text),
        "Conductor._write_interface_header":
            _source_digest(wc.Conductor._write_interface_header),
        "Conductor._write_dependency_headers":
            _source_digest(wc.Conductor._write_dependency_headers),
    }


def render_tuple() -> dict[str, str]:
    """The host-rendered runner and control file: the language backend's runner renderer, the
    host render module, the bundle-derived control-file writer."""
    import tools.codegen_bundle as cb
    return {
        "tools/host_render.py": _file_digest("tools/host_render.py"),
        "tools/backends/language/fortran/runner.py":
            _file_digest("tools/backends/language/fortran/runner.py"),
        # The names the host gives the runner and the build compiler it pins when the profile
        # pins none are the language's `bundle_facts` since issue #289 (R4-b PR-2).
        "tools/backends/language/fortran/bundle.py":
            _file_digest("tools/backends/language/fortran/bundle.py"),
        # A host-rendered procedure argument's interface is rendered into the driver module by
        # `render_symbol_to_fortran` (`_render_procedure`), so this module and the logical-line
        # reader under it shape rendered bytes too. The embedded harness blocks are read by the
        # pin alone (`assert_harness_pin`, `harness_block_drift`), so no rendered byte depends on
        # block text (issue #690).
        "tools/backends/language/fortran/signatures.py":
            _file_digest("tools/backends/language/fortran/signatures.py"),
        "tools/backends/language/fortran/lines.py":
            _file_digest("tools/backends/language/fortran/lines.py"),
        # The column limit the renderer keeps every line under (refusing by it) is the runner's
        # own `MAX_RENDERED_LINE` since issue #769 (the fortran linter's `LINE_LENGTH_LIMIT` from
        # issue #424 until then, the same value). The module is digested above; the VALUE is
        # digested here as well, so the row names what it pins.
        "fortran runner column limit": _value_digest_of_column_limit(),
        "Conductor._runner_text": _source_digest(wc.Conductor._runner_text),
        # The control file's text is the build system's renderer composing the language's
        # rules since issue #289 (R4-b PR-3); the conductor only calls them.
        "tools/backends/build_system/make/control_file.py":
            _file_digest("tools/backends/build_system/make/control_file.py"),
        "tools/backends/language/fortran/control_file.py":
            _file_digest("tools/backends/language/fortran/control_file.py"),
        # What the writer hands the renderer, and which renderer: the language's rules are
        # built from the target's toolchain here (the flags, `-fopenmp` among them) — logic the
        # writers held inline until R4-b PR-3, when it left the digested sources above.
        "Conductor._control_file_rules": _source_digest(wc.Conductor._control_file_rules),
        "Conductor._control_file_module": _source_digest(wc.Conductor._control_file_module),
        # ... and the dispatch between them and the renderer: the registry row naming the
        # submodule and the two package `__init__`s re-exporting it (a re-export rewired to
        # another module moved no pin until R4-b PR-3's round 2).
        "registry control_file attr": registry_attr("control_file"),
        "tools/backends/build_system/make/__init__.py":
            _file_digest("tools/backends/build_system/make/__init__.py"),
        "tools/backends/language/fortran/__init__.py":
            _file_digest("tools/backends/language/fortran/__init__.py"),
        "Conductor._render_leaf_makefile_from_graph":
            _source_digest(wc.Conductor._render_leaf_makefile_from_graph),
        # What `_render_leaf_makefile_from_graph` hands the renderer (issue #534 PR-1 moved it
        # into a helper the workshop wrapper binds too).
        "Conductor._control_file_render_inputs":
            _source_digest(wc.Conductor._control_file_render_inputs),
        # The control file's `CASES ?=` default lists the base cases alone (issue #632): a
        # continuation case runs only in `Validate.execute`'s second pass.
        "Conductor.read_base_case_ids": _source_digest(wc.Conductor.read_base_case_ids),
        "Conductor._write_leaf_bundle_artifacts":
            _source_digest(wc.Conductor._write_leaf_bundle_artifacts),
        # Which driver and control file are written beside a bundle's sources (issue #816 W-2b).
        "Conductor._write_host_build_files":
            _source_digest(wc.Conductor._write_host_build_files),
        # The second language's host renders (issue #289, R4-b PR-4): its control-file rules,
        # its `bundle_facts`, the published-surface header the host writes beside its bundle (and the
        # lowering it renders with),
        # the package re-exporting them, and the conductor methods that write the header.
        "tools/backends/language/cuda_cpp/control_file.py":
            _file_digest("tools/backends/language/cuda_cpp/control_file.py"),
        "tools/backends/language/cuda_cpp/bundle.py":
            _file_digest("tools/backends/language/cuda_cpp/bundle.py"),
        "tools/backends/language/cuda_cpp/header.py":
            _file_digest("tools/backends/language/cuda_cpp/header.py"),
        "tools/backends/language/cuda_cpp/signatures.py":  # the header's lowering
            _file_digest("tools/backends/language/cuda_cpp/signatures.py"),
        "tools/backends/language/cuda_cpp/__init__.py":
            _file_digest("tools/backends/language/cuda_cpp/__init__.py"),
        "registry interface_header attr": registry_attr("interface_header"),
        "Conductor._interface_header_module":
            _source_digest(wc.Conductor._interface_header_module),
        "Conductor._write_interface_header":
            _source_digest(wc.Conductor._write_interface_header),
        # Issue #534 PR-3: the header's rendering moved here from `_write_interface_header`,
        # so a `workshop leaf`'s tree can be seeded with the same text.
        "Conductor._interface_header_text":
            _source_digest(wc.Conductor._interface_header_text),
        # The second language's RUNNER (issue #289, R4-b PR-6): its renderer, the neutral IR
        # readers both renderers share (the drive plan among them since issue #589), the
        # declaration reader its harness pin reads, the parallelism its perf line states
        # (`host_execution.perf_parallelism` and the class's `perf_facts`), the dispatch row, and
        # the conductor method that copies each closure member's header into `src/`. The checks
        # header and its ABI table (`checks_abi.py`, `Conductor._checks_header`) went with the
        # checks module in issue #589.
        "tools/backends/language/cuda_cpp/runner.py":
            _file_digest("tools/backends/language/cuda_cpp/runner.py"),
        "tools/backends/language/cuda_cpp/declarations.py":
            _file_digest("tools/backends/language/cuda_cpp/declarations.py"),
        "tools/runner_ir.py": _file_digest("tools/runner_ir.py"),
        "tools/host_execution.py": _file_digest("tools/host_execution.py"),
        "tools/backends/hardware/gpu/perf.py": _file_digest("tools/backends/hardware/gpu/perf.py"),
        "registry runner_render attr": registry_attr("runner_render"),
        "Conductor._write_dependency_headers":
            _source_digest(wc.Conductor._write_dependency_headers),
        "Conductor._copy_bound_file": _source_digest(wc.Conductor._copy_bound_file),
        # The compiler the control file pins (issue #316): the parallel backend's compiler
        # wrapper when it declares one — the two conductor functions that choose it, the
        # dispatch row, and every package that implements the capability.
        "workflow_conductor.build_compiler": _source_digest(wc.build_compiler),
        "workflow_conductor.compiler_wrapper": _source_digest(wc.compiler_wrapper),
        "registry compiler_wrapper attr": registry_attr("compiler_wrapper"),
        **compiler_wrapper_declarations(),
        # The graph the bundle-derived control file is rendered from (issue #415): the role
        # precedence that orders it (a value, which no source digest of the functions reading
        # it carried), `derive_build_graph`, and every module-local function it calls directly
        # (listed from its AST at issue #415's round 1) plus `_role_rank` under the sort key.
        "codegen_bundle.derive_build_graph": _source_digest(cb.derive_build_graph),
        "codegen_bundle.ROLE_BUILD_PRECEDENCE": json.dumps(cb.ROLE_BUILD_PRECEDENCE),
        "codegen_bundle._role_rank": _source_digest(cb._role_rank),
        "codegen_bundle._bundle_file_sort_key": _source_digest(cb._bundle_file_sort_key),
        "codegen_bundle._topological_order": _source_digest(cb._topological_order),
        # The object-name rule is the build system's `control_file.object_name` since issue
        # #424 PR-2 (`make/control_file.py`, digested above); this is the dispatch to it.
        "codegen_bundle._object_name_rule": _source_digest(cb._object_name_rule),
        "codegen_bundle.optimization_unit_members": _source_digest(cb.optimization_unit_members),
        "codegen_bundle._spec_id_of_node_key": _source_digest(cb._spec_id_of_node_key),
        "codegen_bundle._is_node_key": _source_digest(cb._is_node_key),
        "codegen_bundle._projected_toolchain": _source_digest(cb._projected_toolchain),
        "codegen_bundle.language_facts": _source_digest(cb.language_facts),
        # The directories the `test` recipe creates before the runner runs (issue #644, Part 3
        # P3): the conductor's answer, which the writer hands the renderer, and the capture
        # store it asks.
        "Conductor._run_raw_dirs": _source_digest(wc.Conductor._run_raw_dirs),
        **{f"capture store: {k}": v for k, v in capture_store_members().items()},
    }


def compiler_wrapper_declarations() -> dict[str, str]:
    """Each parallel record that declares `compiler_wrapper`: its package and the module
    `registry.capability_module` returns, digested (a new record or a rewired re-export moves
    it, as `launch_declarations` does for the launch capabilities)."""
    from tools.backends import registry

    members: dict[str, str] = {}
    for (axis, backend_id), record in sorted(registry._BACKENDS.items()):
        if axis != "parallel" or "compiler_wrapper" not in record.backend_provides:
            continue
        package = registry.load(axis, backend_id)
        module = registry.capability_module(axis, backend_id, "compiler_wrapper")
        for label, loaded in (("package", package), ("module", module)):
            rel = Path(loaded.__file__).resolve().relative_to(_REPO).as_posix()
            members[f"parallel/{backend_id} compiler_wrapper {label} {rel}"] = _file_digest(rel)
    return members


def _build_runtime():
    from tools import build_runtime
    return build_runtime


def checked_build_members() -> dict[str, str]:
    """The bounds-checked second build (issue #589 PR-0): the neutral seam that resolves the
    target compiler, its checked flags, the control file's flag rules and the `checked` row's
    shape, and — per compiler record — whether it declares `checked_flags`, the attribute row
    the dispatch resolves by, and the package and module files `capability_module` returns.
    Build composes the second build from these and Validate.execute runs the row they shape, so
    they are members of both tuples."""
    from tools.backends import registry

    members: dict[str, str] = {"tools/checked_build.py": _file_digest("tools/checked_build.py"),
                               "registry checked_flags attr": registry_attr("checked_flags")}
    for (axis, backend_id), record in sorted(registry._BACKENDS.items()):
        if axis != "compiler":
            continue
        declared = "checked_flags" in record.backend_provides
        members[f"compiler/{backend_id} checked_flags declared"] = json.dumps(declared)
        if declared:
            package = registry.load(axis, backend_id)
            module = registry.capability_module(axis, backend_id, "checked_flags")
            for label, loaded in (("package", package), ("module", module)):
                rel = Path(loaded.__file__).resolve().relative_to(_REPO).as_posix()
                members[f"compiler/{backend_id} checked_flags {label} {rel}"] = _file_digest(rel)
    return members


def library_members() -> dict[str, str]:
    """External libraries (issue #644, Part 3 P1): the neutral seam that resolves a closure's
    declarations at the site, composes the build's library words and the run's loader path, and
    runs the post-build symbol checks; and — per compiler record — whether it declares
    `library_flags` / `library_binary`, the attribute row each dispatch resolves by, and the
    package and module files `capability_module` returns. Build links and checks with them and
    Validate.execute runs the binary under the loader path they compose, so they are members of
    both tuples."""
    from tools.backends import registry

    members: dict[str, str] = {
        "tools/external_library.py": _file_digest("tools/external_library.py")}
    for capability in ("library_flags", "library_binary"):
        members[f"registry {capability} attr"] = registry_attr(capability)
        for (axis, backend_id), record in sorted(registry._BACKENDS.items()):
            if axis != "compiler":
                continue
            declared = capability in record.backend_provides
            members[f"compiler/{backend_id} {capability} declared"] = json.dumps(declared)
            if declared:
                package = registry.load(axis, backend_id)
                module = registry.capability_module(axis, backend_id, capability)
                for label, loaded in (("package", package), ("module", module)):
                    rel = Path(loaded.__file__).resolve().relative_to(_REPO).as_posix()
                    members[f"compiler/{backend_id} {capability} {label} {rel}"] = \
                        _file_digest(rel)
    return members


def capture_store_members() -> dict[str, str]:
    """The capture store (issue #644, Part 3 P3): the neutral seam every reader and writer of a
    run's captures goes through, the attribute row its dispatch resolves by, and — per
    `output_format` record — whether it declares `capture_store`, and the package and module
    files `capability_module` returns. The control file's `test` recipe creates the directories
    it names, Validate.execute places and promotes a run's captures through it, and the verdict
    reads them through it, so they are members of those three tuples (Build reads no capture and
    carries none of them)."""
    from tools.backends import registry

    members: dict[str, str] = {
        "tools/capture_store.py": _file_digest("tools/capture_store.py"),
        "registry capture_store attr": registry_attr("capture_store")}
    for (axis, backend_id), record in sorted(registry._BACKENDS.items()):
        if axis != "output_format":
            continue
        declared = "capture_store" in record.backend_provides
        members[f"output_format/{backend_id} capture_store declared"] = json.dumps(declared)
        if declared:
            package = registry.load(axis, backend_id)
            module = registry.capability_module(axis, backend_id, "capture_store")
            for label, loaded in (("package", package), ("module", module)):
                rel = Path(loaded.__file__).resolve().relative_to(_REPO).as_posix()
                members[f"output_format/{backend_id} capture_store {label} {rel}"] = \
                    _file_digest(rel)
    return members


def host_run_members() -> dict[str, str]:
    """What a `Build` or `Validate.execute` command at the `local` site runs confined under
    (issue #764): the conductor's helper and the install roots it composes, the head's
    renderer and the body it shares with the wrapper's, the base environment the head declares,
    and the roots it hides."""
    import tools.workshop_wrapper as ww
    return {
        "Conductor._host_run": _source_digest(wc.Conductor._host_run),
        "Conductor._host_run_roots": _source_digest(wc.Conductor._host_run_roots),
        "orchestration_runtime.render_host_run_sandbox_prefix":
            _source_digest(ort.render_host_run_sandbox_prefix),
        "orchestration_runtime._render_sandbox_prefix":
            _source_digest(ort._render_sandbox_prefix),
        "orchestration_runtime.sandbox_hidden_roots": _source_digest(ort.sandbox_hidden_roots),
        "orchestration_runtime.wrapper_toolchain_ro_roots":
            _source_digest(ort.wrapper_toolchain_ro_roots),
        "workshop_wrapper.wrapper_base_env": _source_digest(ww.wrapper_base_env),
    }


def build_tuple() -> dict[str, str]:
    """The in-process build: the library's `compile_project` and its command runner, the
    conductor's build body and its dependency staging, the bundle build-graph derivation."""
    import tools.codegen_bundle as cb
    server = _build_runtime()
    return {
        "build_runtime.tool_compile_project": _source_digest(server.tool_compile_project),
        "build_runtime._run_command": _source_digest(server._run_command),
        # The argv table and the two defaults `tool_compile_project` builds with (issue #333
        # PR-1 moved the defaults out of its body, which is what this tuple digested; round 1
        # found the move had taken them out of the pin).
        "build_runtime.build_command": _source_digest(server.build_command),
        "build_runtime.default_build_jobs": _source_digest(server.default_build_jobs),
        "build_runtime.COMPILE_PROJECT_TIMEOUT_SEC":
            str(server.COMPILE_PROJECT_TIMEOUT_SEC),
        "Conductor._build_inproc": _source_digest(wc.Conductor._build_inproc),
        # The tree it compiles (issue #816 W-2b): a copy of the source and the host's files.
        "Conductor._lay_out_build_tree": _source_digest(wc.Conductor._lay_out_build_tree),
        "workflow_conductor.copy_source_files": _source_digest(wc.copy_source_files),
        # Where it builds (issue #333): the remote executor a build at a site runs through, the
        # launch seam its site refusal and the local platform record come from, the site
        # record, and the version argv the job's toolchain probe runs.
        "tools/remote_execution.py": _file_digest("tools/remote_execution.py"),
        "tools/host_execution.py": _file_digest("tools/host_execution.py"),
        "workflow_conductor._local_site_record": _source_digest(wc._local_site_record),
        "orchestration_runtime.toolchain_version_argv":
            _source_digest(ort.toolchain_version_argv),
        "Conductor._stage_dependency_sources":
            _source_digest(wc.Conductor._stage_dependency_sources),
        "Conductor._copy_bound_file": _source_digest(wc.Conductor._copy_bound_file),
        "codegen_bundle.derive_build_graph": _source_digest(cb.derive_build_graph),
        # The staged dependency's name is the language's `bundle_facts` since issue #289.
        "tools/backends/language/fortran/bundle.py":
            _file_digest("tools/backends/language/fortran/bundle.py"),
        # ... and the second language's (issue #589 found it missing when it moved here).
        "tools/backends/language/cuda_cpp/bundle.py":
            _file_digest("tools/backends/language/cuda_cpp/bundle.py"),
        # The failed build's `failure_category` (a `binary_meta.json` field) is the build
        # system's classification since issue #289 (R4-b PR-3); it was a conductor staticmethod
        # `_build_inproc` called, which no member of this tuple digested.
        "tools/backends/build_system/make/failure.py":
            _file_digest("tools/backends/build_system/make/failure.py"),
        "Conductor._classify_build_failure_category":
            _source_digest(wc.Conductor._classify_build_failure_category),
        # ... and the dispatch between that method and `failure.py`: the attribute row, the
        # package `__init__` and the capability module that re-exports the classifier (round 3
        # of R4-b PR-3 rewired that re-export and moved only render-5).
        "Conductor._control_file_module": _source_digest(wc.Conductor._control_file_module),
        "registry control_file attr": registry_attr("control_file"),
        "tools/backends/build_system/make/__init__.py":
            _file_digest("tools/backends/build_system/make/__init__.py"),
        "tools/backends/build_system/make/control_file.py":
            _file_digest("tools/backends/build_system/make/control_file.py"),
        # What driving the build system means — the overrides a build is handed, its argv, the
        # binary-missing record — is the build system's `build_execute` since issue #424 PR-2;
        # it was spelled in `_build_inproc` and `build_command`, which the rows above digest.
        # The module, its attribute row, and the two dispatches that reach it.
        "tools/backends/build_system/make/execute.py":
            _file_digest("tools/backends/build_system/make/execute.py"),
        "registry build_execute attr": registry_attr("build_execute"),
        "Conductor._require_build_execute":
            _source_digest(wc.Conductor._require_build_execute),
        "build_runtime._build_execute_module":
            _source_digest(server._build_execute_module),
        # The bounds-checked second build (issue #589 PR-0): its flags, the control file's flag
        # rules it composes them after (the same `_control_file_rules` the control file is
        # rendered from), and whether Build delivers its binary.
        **{f"checked build: {k}": v for k, v in checked_build_members().items()},
        "Conductor._control_file_rules": _source_digest(wc.Conductor._control_file_rules),
        "Conductor._builds_checked": _source_digest(wc.Conductor._builds_checked),
        # The closure's external libraries (issue #644): which ones the build links, the words
        # make is handed, and the symbol checks over the node's own objects.
        **{f"libraries: {k}": v for k, v in library_members().items()},
        "Conductor._closure_libraries": _source_digest(wc.Conductor._closure_libraries),
        "Conductor._library_build_args": _source_digest(wc.Conductor._library_build_args),
        # The oracle's builds (issue #680 PR-2): the declaration the build reads, which
        # builds it makes and how.
        "tools/oracle.py": _file_digest("tools/oracle.py"),
        "Conductor._oracle": _source_digest(wc.Conductor._oracle),
        "Conductor._oracle_build_ids": _source_digest(wc.Conductor._oracle_build_ids),
        "Conductor._build_oracle": _source_digest(wc.Conductor._build_oracle),
        # The confinement every local build runs under (issue #764).
        **{f"host run: {k}": v for k, v in host_run_members().items()},
    }


#: The capabilities whose DECLARATION decides a launch environment (issue #289): which parallel
#: value gets a package environment and which gets the empty one, and which hardware class runs
#: at all, are read off the registry records by `tools/host_execution.py`. And what a site's
#: scheduler runs a job under (issue #293 PR-4), read the same way by
#: `tools/remote_execution._submission`: the prefix decides which machine runs the commands and
#: with what allocation, as the hardware class's module decides the device probe. And the device
#: trace a parallel model's binary runs under (issue #307), read the same way: its prefix and its
#: summary command are what `Validate.execute` runs. And the launcher a parallel model's ranks are
#: started by (issue #316), read the same way: its prefix is what the binary runs under.
_LAUNCH_CAPABILITIES = frozenset({"execution", "execution_env", "job_submit", "device_trace",
                                  "launcher"})
_LAUNCH_AXES = ("parallel", "hardware", "scheduler")


def launch_declarations() -> dict[str, str]:
    """What `tools/host_execution.launch_shape` actually resolves, digested per record.

    Round 1 digested the records' declarations and one named module, and round 2 changed the
    re-export attribute (`CAPABILITY_MODULE_ATTR`) and the package `__init__` to route openmp's
    environment through a new module with every pin green. So this reads what the dispatch
    READS: each parallel / hardware / scheduler record's module and where it declares a launch capability,
    the attribute row the dispatch resolves by, and — for every capability a package implements
    — the file of the package and of the module `registry.capability_module` returns. A new
    record, a moved declaration, a renamed row or a rewired re-export each move it."""
    from tools.backends import registry

    members: dict[str, str] = {}
    for (axis, backend_id), record in sorted(registry._BACKENDS.items()):
        if axis not in _LAUNCH_AXES:
            continue
        key = f"{axis}/{backend_id}"
        members[f"{key} record"] = json.dumps(
            [record.module, sorted(record.core_provides & _LAUNCH_CAPABILITIES),
             sorted(record.backend_provides & _LAUNCH_CAPABILITIES)])
        for capability in sorted(record.backend_provides & _LAUNCH_CAPABILITIES):
            package = registry.load(axis, backend_id)
            module = registry.capability_module(axis, backend_id, capability)
            members[f"{key} {capability} attr"] = registry.CAPABILITY_MODULE_ATTR[capability]
            for label, loaded in (("package", package), ("module", module)):
                rel = Path(loaded.__file__).resolve().relative_to(_REPO).as_posix()
                members[f"{key} {capability} {label} {rel}"] = _file_digest(rel)
    return members


def execute_tuple() -> dict[str, str]:
    """The in-process execute: the library's two run tools, the conductor's execute body, the
    case files it writes, and the evidence promotion / quality-check authoring it composes the
    run record from."""
    server = _build_runtime()
    return {
        "build_runtime.tool_run_program": _source_digest(server.tool_run_program),
        "build_runtime.tool_run_quality_checks":
            _source_digest(server.tool_run_quality_checks),
        "build_runtime._run_command": _source_digest(server._run_command),
        "Conductor._execute_inproc": _source_digest(wc.Conductor._execute_inproc),
        # The case files the rendered driver reads (issue #589): what a run computes is what
        # `write_case_inputs` wrote. Its closure is most of this module (the input evaluator, the
        # drive model, the expression grammar), so the file is the member, as it is the verdict's.
        "tools/primary_evidence.py": _file_digest("tools/primary_evidence.py"),
        # Which per-case files a run owes, the `series/` one among them since issue #589, read off
        # by the method that fails the run when one is absent.
        "Conductor._snapshot_deliverable_gap":
            _source_digest(wc.Conductor._snapshot_deliverable_gap),
        # The capture directories the run is given (issue #534 moved them into a helper the
        # workshop wrapper reads too).
        "Conductor._run_raw_dirs": _source_digest(wc.Conductor._run_raw_dirs),
        # The local site's record (issue #333: shared with the build's).
        "workflow_conductor._local_site_record": _source_digest(wc._local_site_record),
        # The launch shape `_execute_inproc` runs the binary with (issue #289): the neutral seam.
        "tools/host_execution.py": _file_digest("tools/host_execution.py"),
        # And every launch capability a registry record resolves to: the declaration, the
        # attribute row, the package and the module (`launch_declarations`).
        **{f"registry launch: {k}": v for k, v in launch_declarations().items()},
        # Where it runs (issue #293): the remote executor that runs the same two commands at a
        # site, the site resolution, and the quality-check argv table both sites read.
        "tools/remote_execution.py": _file_digest("tools/remote_execution.py"),
        "execution_sites.SitesConfig.site_for":
            _source_digest(es.SitesConfig.site_for),
        "build_runtime.quality_check_command":
            _source_digest(server.quality_check_command),
        # The preset table that function reads — a VALUE, which no source digest above carried
        # while it was a literal — and, since issue #424 PR-2, the build system's
        # `build_execute` it is composed from (the preset, its argv and its environment), the
        # attribute row and the dispatch.
        "build_runtime._QUALITY_CHECK_PRESET_COMMANDS":
            json.dumps(server._QUALITY_CHECK_PRESET_COMMANDS, sort_keys=True),
        "tools/backends/build_system/make/execute.py":
            _file_digest("tools/backends/build_system/make/execute.py"),
        "tools/backends/build_system/make/__init__.py":
            _file_digest("tools/backends/build_system/make/__init__.py"),
        "registry build_execute attr": registry_attr("build_execute"),
        "Conductor._require_build_execute":
            _source_digest(wc.Conductor._require_build_execute),
        "Conductor._promote_run_evidence": _source_digest(wc.Conductor._promote_run_evidence),
        # The second pass (issue #632): a shape's continuation files and `restart/` layout, and
        # its outcome — a continuation's captures are moved into its shape's own capture
        # directory only after the start check — moved out of `_execute_inproc` into this module
        # by issue #788 §1, with the host verdict over a shape's captures.
        "tools/case_execution.py": _file_digest("tools/case_execution.py"),
        "Conductor._merge_continuation_captures":
            _source_digest(wc.Conductor._merge_continuation_captures),
        "Conductor.read_base_case_ids": _source_digest(wc.Conductor.read_base_case_ids),
        "Conductor._author_quality_check": _source_digest(wc.Conductor._author_quality_check),
        "Conductor._author_snapshot_schema": _source_digest(wc.Conductor._author_snapshot_schema),
        # Issue #512: what the quality check compares each execution shape by (the state
        # agreement), what it tells a repair (the failure lines and how much stderr they keep),
        # and the shapes a profile names — the profile hash binds the YAML, not the code that
        # turns it into shapes and labels.
        "Conductor._shape_state_agreement": _source_digest(wc.Conductor._shape_state_agreement),
        "Conductor._quality_check_failure_lines":
            _source_digest(wc.Conductor._quality_check_failure_lines),
        "workflow_conductor._SHAPE_STDERR_* / _EXCERPT_*":
            json.dumps([wc._SHAPE_STDERR_LINES, wc._SHAPE_STDERR_CHARS,
                        wc._EXCERPT_STDERR_HEAD, wc._EXCERPT_STDERR_TAIL,
                        wc._EXCERPT_LINE_CHARS]),
        "workflow_conductor._stderr_head_and_tail": _source_digest(wc._stderr_head_and_tail),
        # The bounds-checked binary's row (issue #589 PR-0): which targets run it and its shape.
        **{f"checked build: {k}": v for k, v in checked_build_members().items()},
        # The loader path every run of a binary linking external libraries is given (issue
        # #644), composed from the Build's recorded directories.
        **{f"libraries: {k}": v for k, v in library_members().items()},
        # The store the run's captures are placed, promoted and read through (issue #644, Part
        # 3 P3): the file names, the copy and the move left the conductor methods above for it.
        **{f"capture store: {k}": v for k, v in capture_store_members().items()},
        # The oracle comparison (issue #680 PR-3): the declaration's case plan and the names it
        # holds, the conductor's reading of the declaration, the run and the comparison, and the
        # report a disagreement fails with.
        "tools/oracle.py": _file_digest("tools/oracle.py"),
        "Conductor._oracle": _source_digest(wc.Conductor._oracle),
        "Conductor._compare_with_oracle": _source_digest(wc.Conductor._compare_with_oracle),
        # The private suite's scoring of the candidate (issue #788 §2): the substep body, its
        # record, and the suite's check against the IR. The calibration it reads back, and the
        # layout and scoring it shares with it, are `CALIBRATION_VERSION`'s
        # (`calibration_tuple`), a member of the calibration key.
        **{f"Conductor.{name}": _source_digest(getattr(wc.Conductor, name))
           for name in ("_private_verify_inproc", "_private_verify_record",
                        "_private_suite_checked")},
        "workflow_conductor.PRIVATE_VERIFY_RECORD / _PRIVATE_VERIFY_EXCERPT_MAX_CHARS":
            json.dumps([wc.PRIVATE_VERIFY_RECORD, wc._PRIVATE_VERIFY_EXCERPT_MAX_CHARS]),
        # The confinement every local run is under (issue #764), and the rule on what a run
        # directory may hold after the run.
        **{f"host run: {k}": v for k, v in host_run_members().items()},
        # The walk and the reason `_host_run` gives (`_run_dir_entry_refusal`, the wrapper's
        # wording of the same walk, is not called by a host run since it split).
        **{f"workflow_conductor.{name}": _source_digest(getattr(wc, name))
           for name in ("_run_dir_entry_finding", "_run_dir_entry_reason")},
        "workflow_conductor._oracle_disagreement_report":
            _source_digest(wc._oracle_disagreement_report),
        "target_profile.ExecutionShape": _source_digest(tp.ExecutionShape),
        "target_profile.CERTIFIED_SHAPE_LABEL": tp.CERTIFIED_SHAPE_LABEL,
        **{f"TargetProfile.{name}": _source_digest(getattr(tp.TargetProfile, name).fget)
           for name in ("certified_shape", "sweep_shapes", "execution_shapes",
                        "thread_count_observable")},
    }


def verdict_tuple() -> dict[str, str]:
    """The verdict: the predicate evaluator, the per-test verdict author (`verdict.json`, a
    Validate deliverable — a round-1 census found it in no tuple) and the derived-artifact
    author."""
    return {
        "tools/verdict_evaluator.py": _file_digest("tools/verdict_evaluator.py"),
        # Z6 (issue #255): the host-evaluated primary predicates are half of the verdict.
        "tools/primary_evidence.py": _file_digest("tools/primary_evidence.py"),
        # The evaluation half since issue #680 PR-3: `_execute_inproc` writes the document it
        # returns (`_write_run_node_meta`), after the oracle comparison when there is one.
        "Conductor._evaluate_execute_verdict":
            _source_digest(wc.Conductor._evaluate_execute_verdict),
        "Conductor._author_derived_validate_artifacts":
            _source_digest(wc.Conductor._author_derived_validate_artifacts),
        # The aggregate's private-suite blocker (issue #788 §2): the record held to the
        # suite the key bound.
        "Conductor._private_verify_blocker":
            _source_digest(wc.Conductor._private_verify_blocker),
        # The store the predicates' captures are found and decoded through (issue #644, Part 3
        # P3): the file layout and the decoding left `primary_evidence.py` for it.
        **{f"capture store: {k}": v for k, v in capture_store_members().items()},
        # The comparand selection (`resolve_comparands`, `COMPARAND_OWN_VERDICTS`), the
        # `aggregate_verdict.json#cross_target` author and the comparand binding were members
        # from R4-d (issue #324) through verdict-8. Issue #383 (verdict-9) took the comparison
        # out of the verdict and its key: the cross-target agreement is evaluated on demand and
        # stored in no certified artifact, so it is no transformation of this phase.
    }


def self_test_tuple() -> dict[str, str]:
    """The self-test a Generate output is accepted under (issue #788 §1; a member of the
    generate transformation since PR-3, as `self-test-<SELF_TEST_VERSION>`): what it reads,
    builds, runs and evaluates, the development cases' rules, the record and the submission
    check (`tools/self_test.py`), the wrapper operation that runs it, and the conductor's facts
    it is frozen with and its check of a submission. The case execution it shares with
    `Validate.execute` (`tools/case_execution.py`) and the verdict it evaluates with are
    `EXECUTE_VERSION`'s and `VERDICT_VERSION`'s."""
    import tools.workshop_wrapper as ww
    return {
        "tools/self_test.py": _file_digest("tools/self_test.py"),
        **{f"workshop_wrapper.{name}": _source_digest(getattr(ww, name))
           for name in ("_op_self_test", "_self_test", "_self_test_build",
                        "_self_test_run", "_self_test_pass")},
        **{f"Conductor.{name}": _source_digest(getattr(wc.Conductor, name))
           for name in ("_self_test_facts", "_self_test_submission")},
    }


def calibration_tuple() -> dict[str, str]:
    """A private suite's calibration (issue #788 §2 PR-2): the suite's declaration, its two
    IRs, the control's tree and the verdict over the controls (`tools/private_suite.py`), and
    the conductor's layout, scoring and calibration. The render, the build, the run and the
    evaluation it calls are their own versions' (`RENDER_VERSION`, `BUILD_VERSION`,
    `EXECUTE_VERSION`, `VERDICT_VERSION`, `SELF_TEST_VERSION`), members of the calibration key
    beside this one; the assembly and the bundle contract it calls are in neither (module
    docstring)."""
    return {
        "tools/private_suite.py": _file_digest("tools/private_suite.py"),
        **{f"Conductor.{name}": _source_digest(getattr(wc.Conductor, name))
           for name in ("_private_suite_calibration_inputs", "_private_suite_tree",
                        "_private_suite_score", "_private_suite_site_job",
                        "calibrate_private_suite")},
    }


def interface_tuple() -> dict[str, str]:
    """What Compile composes (issue #816, W-1): the composer, and the readers of §5 / §5.1 it
    composes from and refuses on, and of the §6 Step rules (issue #865 Part 2) and Exchanges
    (Part 3) it refuses on.
    No gate re-reads a certified interface against them."""
    import tools.validate_pipeline_semantics as vps
    return {
        **{rel: _file_digest(rel) for rel in (
            "tools/interface_contract.py", "tools/structured_signatures.py",
            "tools/step_rules.py")},
        **{name: _source_digest(getattr(vps, name)) for name in (
            "published_surface_violations", "_section51_surface_violations",
            "_parse_public_api_from_controlled_spec",
            "_parse_canonical_interface_from_controlled_spec", "_section51_fence_body",
            "_extract_controlled_spec_section", "_extract_subsection_51")},
    }


PINNED_INTERFACE: dict[str, str] = {
    # interface-1 re-pinned in place by issue #816 (W-6): `tools/interface_contract.py` loses
    # `CONTRACT_SECTIONS`, a constant nothing read; what Compile composes is the same. The
    # digest at 7ddcd41b:
    "interface-1@7ddcd41b": "b648a864f3a09301d811965e6490f8a0b78a7d4e63dfeae17c7e47c4576bb2de",
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "interface-1@57d86e80": "0bae65981cbb4d75a0458d24c781ad32413f5176d6ec8ab75e440b34d404435f",
    "interface-1@ac283be0": "b7e40d4eb300500ab591f409ca789058683ae79affedecc950e28d1a04e0fcae",
    # Re-pinned in place by issue #865 Part 2 PR-1: Compile checks a `### 6.<n> Step rules`
    # subsection of `controlled_spec.md` §6 and refuses a malformed one, writing nothing of it
    # into `interface.yaml`. No spec of this repository or the SCALE Project has the
    # subsection, so every interface composed from the corpus is the same. The expression
    # grammar and the YAML loader the check calls (`tools/primary_evidence.py`,
    # `tools/yaml_cache.py`) are not members: a change there can change what Compile refuses
    # without moving this digest, while no byte of interface.yaml comes from either.
    "interface-1@5c7757a5": "ccf01bd0e714fc9ffcac576a19aa5626166cdd025a5c1d38a0e1b577056dc1d2",
    # Re-pinned in place by issue #865 Part 3 PR-2: Compile checks a `### 6.<n> Exchanges`
    # subsection the same way (the form, an `argument` that is a rank-0 real `in` dummy of
    # `__step`, Step rules beside an `argument`) and writes nothing of it into
    # `interface.yaml`. No spec of this repository or the SCALE Project has the subsection.
    "interface-1": "52addcb246e07e8b5634ec054836f3fae26810fe66907e3d1226f1f02d8dba2e",
}

PINNED_CALIBRATION: dict[str, str] = {
    # calibration-1 (issue #788 §2 PR-2): the contract PR-2 introduced.
    # The digest `calibration-1` shipped with at 8f86af00:
    "calibration-1@8f86af00": "9fe10e46c00fe32268ef1b05f6630a451a3b0a32e8dcc188dea95010cae1e00f",
    # Re-pinned in place by #788 §2 PR-3: `calibrate_private_suite` removes the controls'
    # scratch when it ends, which changes nothing a calibration records.
    "calibration-1@115bd93f": "eca9b58b3a8d2aaf42fa7ddc6f399b2231abcbc867113c06d87642852a682c75",
    # Re-pinned in place by #788 §2 PR-4: a suite may declare `drivers`, the runner a scoring
    # builds in place of the bundle's on a node whose runner the leaf writes (`driven`), and
    # `check` requires one there and refuses one elsewhere. A suite that declares none is
    # calibrated as before, and no suite on main 115bd93f declares one: no node declared a
    # suite there, so no calibration it kept is computed differently.
    # calibration-1 re-pinned in place by issue #816 (W-1): a phase's new name in comments, docstrings
    # and a message; what the transformation produces is the same. The digest at 20ab94c0:
    "calibration-1@20ab94c0": "21275f6a808cdf9b1a869aa2d071d06d493627042bcdc43fc327114e36f8e341",
    # calibration-1 re-pinned in place by issue #816 (W-2b): a scoring writes the driver and the control
    # file as Build does, and its run is handed the case files and no IR; what it records is the
    # same. The digest at f7576d7b:
    "calibration-1@f7576d7b": "576e56d3623ad59b0c57042647414b06c7869c27f8c3f329f4321717b00332dd",
    # calibration-1 re-pinned in place by issue #816 (W-2c): the closure entry helper is renamed
    # (`_closure_member_entry`); the members it hashes are the same. The digest at 6f341016:
    "calibration-1@6f341016": "a0585ca6bbe5d9c50a5fefacb8989d5677d363134b0ef864eaed7d4c40c2803a",
    # calibration-1 re-pinned in place by issue #816 (private-suite vocabulary): the module docstring of
    # `tools/private_suite.py` points at `docs/SPEC.md` requirement 18 for the names a suite shares with the contract; no
    # code moved. The digest at a98327e8:
    "calibration-1@a98327e8": "6023242e01eea247415337285ed7bc07eca1aa3ba2e1ded0100b2efd04af9a18",
    # calibration-1 re-pinned in place by issue #816 (W-3): the gates and the evaluator read the
    # tests of origin `review` beside the derived ones, and the private suite's check refuses an id
    # under the prefix `review_` those tests reserve; on a contract with no review test, and a suite
    # with no such id, what is produced is the same. The digest at e9418c97:
    "calibration-1@e9418c97": "862fd610d2af029162d336d9d0bbd34b06c0c1ba02fe438a66ae451142d01f9c",
    # Re-pinned in place again (issue #816 W-3): the module docstring names the `review_`
    # refusal. The digest at 17d387fb:
    "calibration-1@17d387fb": "b7b6817836ad8da8d3db64696bfa5d9da2551145c5224ef6380827dcfa0a7fb8",
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "calibration-1@57d86e80": "98a40d338a0cc0156d1e7a099f06fda02615c209703985a2ab0552ada017c23b",
    # calibration-1 re-pinned in place by issue #921: a scoring runs at a remote site that declares
    # `confine` as well, as one confined job (`_private_suite_site_job`, a new member), and is
    # launched without the device trace, which no class scored before declares; at the local site
    # what is built, run and judged is the same. The digest at 8f93dea3:
    "calibration-1@8f93dea3": "e9d96902d9cb2b4218f5963b597b35f7d87f12c884e8b56d30488bbf056fbbaa",
    "calibration-1": "3b39934e8417fc2ab8baf5b0c656e2224e197104da550955532e5d501585f969",
}


# version -> digest, per transformation. KEEP historical entries; ADD the new one on a bump.
PINNED_SELF_TEST: dict[str, str] = {
    # self-test-1 (issue #788 §1 PR-3): the contract PR-2 introduced, pinned when PR-3 made it a
    # member of the generate transformation.
    # The digest `self-test-1` shipped with at f50c88cd:
    "self-test-1@f50c88cd": "cde6015e6981e5cafa3dbfa89cbda4974b3bc4b6a9c7ecf1e0008beb42954982",
    # self-test-1 re-pinned in place by issue #788 §2 PR-1 (not bumped): the checks of
    # `parse_dev_cases` move to `check_case_subset`, which the private suite shares; the
    # development cases reach it with `name` = dev_cases.yaml, `noun` = development and no
    # judging inputs, so every finding and every accepted document is unchanged (round 1
    # compared origin/main's and the branch's `parse_dev_cases` at 049e2718 over 21 IRs x 11
    # documents x 4 spec kinds: 924 results, 0 differences; `noun`, added after, defaults to
    # the wording those findings carry).
    # self-test-1 re-pinned in place by issue #816 (W-1): a phase's new name in comments, docstrings
    # and a message; what the transformation produces is the same. The digest at 20ab94c0:
    "self-test-1@20ab94c0": "d535a55228c6a768fea583d384a17a027105ecb1c510dffbb3b36aee668f73b3",
    # self-test-1 re-pinned in place by issue #816 (W-2b): a self-test run is handed the case files
    # and no IR, so what it computes is the same. The digest at f7576d7b:
    "self-test-1@f7576d7b": "3fd9d84a07beda8fc25dbe42dcbaa0f78124acf1e3baf7490ef9ce37dcb465f8",
    # self-test-1 re-pinned in place by issue #816 (W-2c): the accepted submission no longer
    # keeps the `dev_cases.yaml` text for the deleted re-measurement, the module docstring
    # says the self-test is the harness shape's, and the development runner rendered for a node
    # whose runner the host renders is deleted (only the harness self-tests, and it authors its
    # runner, so that branch could no longer be taken); what a self-test computes and accepts is
    # the same. The digest at 6f341016:
    "self-test-1@6f341016": "7cd170df2ffe2ecf629a8f7a987aab2c8374a1801e6356a94250d81da6b4b176",
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "self-test-1@57d86e80": "22c7110d38f63fcd7d0b555749ef29b342ab6964f1515fb29deea32b8eacad8f",
    "self-test-1": "30815b6d22888f52f11552cc55fbf8efebaf3d86728c7f9d0c41dd77338bbc21",
}

PINNED_TEST_CONTRACT_DOCUMENTS: dict[str, str] = {
    "compile-docs-1": "5f2a2b23cefa67a97a5c3ca493df8fcb37f870de3c2c65076897fd8b544648e1",
    # Z6 PR-1 (issue #255): `phase_01_compile.md` now states what a snapshot variable IS (primary
    # state, bound in the checks module) and the identifier rule its name must satisfy — a
    # compile leaf reading it authors a different IR, so the key moves.
    "compile-docs-2": "1c4e903efb34e2ed8699159a0cac0a994573d4d8269cbab61223d93a82d6263a",
    # Z6 PR-2 (issue #255): `phase_01_compile.md` gains `io_contract.primary_predicates`, the
    # snapshot schema's `coordinates[]`, a condition's `quantity`, and the V3 fidelity rule over
    # them — a compile leaf reading it authors the host-evaluated corroborants, so the key moves.
    # Re-pinned in round 1 before shipping (the version is new on this branch): the grammar
    # block gains the cross-case `at('<case>').inputs` / `.<coordinate>` roots, the operand
    # pairing rule, the arity caps and the coordinate-name rule; V3 gains item (iv).
    # Re-pinned again in round 2: a coordinate carries the state's shape, the time variable's
    # provenance and the declared end time in the examples, finite thresholds.
    # Re-pinned in rounds 3 and 4: every entry reads captured state (a bind `expr` reaches;
    # syntactic), the xfail semantics, the depth bound, the end-state-minimum note.
    "compile-docs-3": "569a188ed9fcad5b59c64bb90e5049b7e8d523636fc09505755a5575f2918eb5",
    # issue #255 (Z6 PR-3): `quantity` is required on every condition and the per-test coverage
    # rule is stated at the condition; the COVERAGE block replaces the NOT DEGENERATE one;
    # grammar 2 (a numeric-list input, the harness-shape capture errors); a run-wide metric
    # shares its end-state primary's name (the positivity example) and the harness sentinel
    # example; V3 (i) gains the window and vacuity clauses.
    # Re-pinned in round 1 (the version is new on this branch): the coverage block and V3 state
    # the scope rule, two "a number" sentences say "or a numeric list", "at least one per quantity".
    # Re-pinned in round 2: the rule is stated over the cases a corroborant READS.
    # Re-pinned in round 3 (disclosure): the harness self-test's snapshot variables and its
    # tests.md-prescribed corroborants are carved out of the "primary state only" rule and
    # V3 (iv); "names and cases read" at the condition.
    # Re-pinned (issue #266 PR-2), and NOT bumped, on this reasoning: `phase_01_compile.md`
    # gains the `public_api.interfaces` carrier and its V8 pin, both conditional on a §5.1
    # `interfaces` list, and no §5.1 the previous validator accepted carries one (it refused
    # the key outright before PR-1 and refused the prototype until this PR) — so for every IR
    # the previous version could certify, what a valid IR is has not changed. A bump would
    # re-derive every node's Compile for an instruction none of them reaches.
    # Re-pinned in round 1: the IR example's comment names the `interfaces` key beside the two
    # it listed (same conditional).
    # Re-pinned (issue #269), and NOT bumped, on this reasoning: the ref-vocabulary line stops
    # offering `checks.<id>.pass`, a shape the runner never emitted (`ref_absent` at execute on
    # every run). The three certified IRs that carried it (a fourth is revoked, refused
    # before any validator runs) are refused by the SAME `_check_ref`
    # rule at readiness (`ir_rejected_by_current_validator`, issue #238) and re-derive under
    # their own key — and `DerivationResolver.select` already prefers a newer `.status`
    # sibling for each of their three nodes (measured 2026-09-22), so no production node
    # re-derives; every other IR in the corpus already reads `.status` (547 of 566 `checks` refs
    # in `workspace/ir`, 2026-09-22) and is unchanged by the instruction. A bump would
    # re-derive every node's Compile for an instruction they already satisfy.
    # Re-pinned in round 1 (not bumped, same reasoning): the line also states how the status
    # is compared (`eq` against `"pass"|"fail"`, which every certified `.status` predicate
    # already does — 547 of 547, 2026-09-22) and that a per-case slice may hold `na`.
    # Re-pinned in round 2: the per-case `na` is spelled unquoted (the harness releases in the
    # corpus write both `"na"` and `"na  "`; the statement names the state, not a spelling).
    # Re-pinned in round 3: the per-case sentence tells the leaf to read a non-applying
    # check with `case:` at the case computing it (17 certified predicates do exactly that)
    # instead of "do not target that case", which contradicted the `case:` scope rule.
    "compile-docs-4": "55a12fc15fa5c311c213a4ff6d2f14f47dc45fed931328580c750de4554a28ac",
    # compile-docs-5 (issue #284, R4-a PR-3): the IR is target-free. `phase_01_compile.md` loses
    # the `impl_defaults` section contract, the fixed/knob split, V5-V7 and the harness-in-graph
    # statements; the two IR examples' header comments stop naming an `impl_defaults` section
    # (neither ever carried one); the `impl_defaults` schema leaves the set (deleted with the
    # section). Every node's Compile re-derives — it does
    # anyway, `DERIVATION_KEY_VERSION = 2`.
    "compile-docs-5": "65569909a396b72ecfbdd2b3ec0a6a9256069c51cdb6aadc02c1ecc61f890d79",
    # compile-docs-6 (issue #289, R4-b PR-2): `phase_01_compile.md` stops naming a language —
    # the bound state is a module-level float64 variable, a §5.1 signature is not source text
    # and Generate renders it to the target language, and the runner-name ASCII rule speaks of
    # the runner's language. The IR contract it states is unchanged; Compile is target-free.
    # Unshipped, so re-pinned in place in round 3 of its review, which found the first version
    # had left five mentions (a snapshot's `real(dp)`, "the Fortran-language backend", the §5.1
    # kind name, the "gfortran backstop", the runner's file name): now none.
    # Re-pinned (issue #289, the R4-b PR-4 preconditions' round 2), without a bump: the
    # case_id rule's RATIONALE in `phase_01_compile.md` named the Fortran runner's
    # `select case` / `error stop`, which the target-free Compile leaf read; it now says
    # "the host-rendered runner's case dispatch". What a valid IR is did not change (the
    # distinctness, length and character rules are word for word the same).
    # Re-pinned again by R4-b PR-4 (issue #289), without a bump, on the same ground: four
    # Fortran spellings the target-free Compile leaf read became neutral — the `operations`
    # rule's "subroutine" (now "operation"), V4c-i's "`use`/`call`" (now "the import and the
    # call"), the snapshot-variable rule's `sb_<name> => <name>` (now "binds under the alias
    # `sb_<name>`", the case-insensitivity reason now attributed to a bound target language),
    # and the spec_id rule's "f2008 63-character limit" (now the shortest identifier bound an
    # implemented language backend declares, still 63). No rule's bound or character set moved.
    "compile-docs-6": "853ccc0b0fb4f0a2fdf756fc113f59cfe36f2487c673b75804d289bf436d1c63",
    # R4-d PR-2 (issue #324): `phase_01_compile.md` states grammar 3's `comparand.` names, the
    # cross-target transcription (a primary predicate only, no condition, outside COVERAGE), its
    # worked translation and V3 (v) — a compile leaf reading it authors cross-target predicates
    # from a tests.md cross-target judgment, so the key moves.
    # Re-pinned in round 1 (the version is new on this branch): the header and V3 (v) state the
    # compile gate's transcription-set check. Re-pinned in round 3: V3 (v) says a normaliser that
    # reads the other named variables is not "a different variable" (a clarification; the
    # adoption run's IRs were compiled under the round-1 text and are unchanged by it).
    "compile-docs-7": "64673aef2dd4db32ff77d2445c584f59617fdec8b3ec0de85e0091a7f875240e",
    # compile-docs-8 (issue #327): the grammar block states grammar 4's `atan2` — a compile
    # leaf can transcribe a discrete mode's phase, so the key moves.
    "compile-docs-8": "d8e3d56132520d638b0a71ff7facf98012381d26f5efe3bba5e9f2febddfdb10",
    # compile-docs-9 (issue #340): the schema block, section 1-1 and V3 (ii) state the rule for
    # a judged quantity no state variable the spec declares enters — the entry transcribes the
    # tests.md §5 primary-evidence statement, and where none exists Compile fails; a compile
    # leaf reading it refuses instead of inventing a corroborant, so the key moves.
    # Re-pinned in place in rounds 1 and 2 of its review (the version is new on this branch):
    # an input guard's xfail_condition and a quantity a declared state variable enters are
    # outside the class, a snapshot variable echoing an input-fixed value is not a way out of
    # it, the xfail sentence says what the observed time step does and does not show, and the
    # worked row states the form without the 0.4.2 invented corroborant. Re-pinned after round
    # 3: "a captured state variable" is defined by exclusion (an echo of an input-fixed value),
    # V3 (ii) says the statement's expression is the judgment's quantity for (i), and §1-1's
    # `last_fail_reason` names `docs/TESTS.md` requirement 9.
    # Re-pinned for issue #355: §1-1's "How a `Compile fail` is declared" names the terminus,
    # `fail_closed` in both workflow modes under `compile_declared_fail`, in place of "the
    # same terminus the agentic declaration reaches". What a valid IR is did not move, so the
    # key does not. Re-pinned again on the same branch (the
    # value above was never shipped): §On-failure behavior stops calling a self-check
    # invariant violation a `Compile fail` — the producer authors an IR that meets it, the
    # reviewer reports it — and drops the agentic-era "repair_strategy defaults to `reuse`"
    # (the conductor chooses). The rubric already graded those findings; a valid IR is unchanged.
    "compile-docs-9": "b80537c8914db054f3e83e99fc3f53bfe7b0fb0fd360bda543b75310ed166dd4",
    # ...and the digest `compile-docs-9` SHIPPED with (origin/main a09eed1a), kept so a later
    # version returning to those bytes collides (`test_no_empty_bump_or_silent_revert`).
    "compile-docs-9@a09eed1a": "bf6397869f7ffe89c4129f2cc62ad99038c231fc70616b777deb85aeffdb5000",
    # compile-docs-10 (issue #346): the schema block classifies the case inputs (a runtime input
    # is a value the node's algorithm takes; the provenance inputs and anything the algorithm
    # does not take ask nothing of the code), §1-1 asks for a route per runtime input, V9 (case
    # input routing: presence, the route forms, the per-case null-member exemption) joins the
    # verify scope and the scope sentence names it, the `evidence_ref` comment and V3 point at
    # V9, and the `minor` bullet and §On-failure behavior name V9. A compile leaf reading it authors routes a
    # compile-docs-9 leaf did not, so the key moves.
    "compile-docs-10": "582c39877703453db3fa865c2db288f4d40cf02ec4bc64958778396ed4ed1e60",
    # compile-docs-11 (issue #358): the schema block's `profile_selection` comment says the key
    # is present exactly when `profiles` is non-empty — a `profiles: []` node declares none and
    # its `tests.md` gives the name no other meaning — and the `_validate_profile_selection`
    # static-gate note drops "an `infrastructure` harness uses the same name for an unrelated
    # plumbing aspect". A compile leaf reading it authors no harness `profile_selection`.
    # Re-pinned (issue #386), and NOT bumped, on this reasoning: V3 and the schema block's
    # `checks[].id` comment add a judgment a test applies and reports without gating (a
    # threshold, a per-case status, never `na`) to the coverage rule, exclude one whose
    # threshold is `informational_only`, and spell the Diagnostics contract / test sections
    # §5 / §6 instead of the stale §3 / §4. Measured 2026-10-03 over every IR of a current
    # `spec_version` whose `tests.md` carries such a judgment: `shallow_water2d_channel` 0.2.2
    # (`…_20261003_001`: `depth_positivity`) and `shallow_water2d` 0.4.3 (`…_20261002_001`:
    # `depth_positivity`; `…_20261002_002`: `h_positivity`) all carry the check, and no
    # `l0_cfl_guard_xfail` `pass_when` references it; `advdiff1d_linear` 0.4.3's one such
    # judgment is `informational_only`, so both of its IRs stay valid. The one IR that lacks
    # the check (`shallow_water2d_channel` 0.2.1 `…_20261002_001`) is of a superseded
    # `spec_version`. A bump would re-derive every node's Compile for a rule they satisfy.
    # Re-pinned in round 1 (same reasoning): V3 drops "(neither more nor less)" over the
    # Diagnostics contract's keys — a `problem` one names none, so read literally it refused
    # the `cfl` id every guard's `verdict.failed_checks includes 'cfl'` needs — and says what
    # an id answers to instead: a key the Diagnostics contract names, a check a `pass_when`
    # names, or a judgment a test applies. Every id of the five IRs above answers to one
    # (advdiff `…_20261001_001`'s `mass_conservation` to `l2_mass_conservation_long_run`'s
    # judgment, channel's `n_step` to the step-count judgment); the `major` example "a
    # `pass_when` that names a check its §3 does not declare" becomes "…no judgment of
    # `tests.md` defines" for the same reason.
    # Re-pinned in round 2 (same reasoning): V3 says a cross-target judgment is no source of a
    # check id either way (it has no `diagnostics.json` field, `docs/TESTS.md`); no current
    # IR carries such an id (113 current-`spec_version` IRs, ids matched on `cross` / `comparand` /
    # `agreement`: the one hit, `analytic_agreement`, is the analytic comparison).
    # Re-pinned in round 3: the `major` example reads "a check neither its Diagnostics contract
    # names nor any judgment of `tests.md` defines" — eight `component` and three
    # `infrastructure` guards name `input_guard`, a key only their Diagnostics contract defines. The 0.2.1 IR above is
    # left invalid by this re-pin; nothing selects it, because an IR directory is keyed by
    # `spec_version` (`workflow_conductor.node_key_safe`: `<kind>__<id>__<version>`) and the
    # spec on disk is 0.2.2.
    # Re-pinned by issue #396 (same reasoning form): the schema block loses its
    # `min_samples: <int>` line, which no sentence of the document gave a meaning; the snapshot
    # count is the per-case deliverable gate's. The Compile-static gate loses the key's type
    # check and gains nothing, so no IR's Compile verdict moves the wrong way: measured
    # 2026-10-04 over the 271 `spec.ir.yaml` under `workspace/ir`, every one carries the key and
    # the deleted check refused none. What moves is `post_execute`: the 4 IRs declaring a floor
    # above their case count (`tc4_forcing` 0.1.1 `…_20261003_001`/`_002`/`_004`/`_005`, 24 on
    # 12 cases) stop failing a count no runner can meet. A key a stale IR still carries is
    # ignored, so a bump would re-derive every node's Compile for nothing. (Measured by diffing
    # `compile_documents_tuple()` against origin/main dd5bbcb8's: the `phase_contract_document`
    # row and no other.)
    # Re-pinned by issue #383 (same reasoning form): the cross-target lines of the schema block
    # say the predicate is evaluated by the host's cross-target agreement and never in a run's
    # verdict, where they said it "holds vacuously" with no comparand and that a disagreement
    # "fails the test"; the normaliser line says the comparand's side does not decide the
    # agreement (it said "the verdict"). What a valid IR is does not change: no gate reads those comment lines,
    # and the --stage compile gate's cross-target rules (`validate_pipeline_semantics`) are
    # untouched, so a bump would re-derive every node's Compile for nothing.
    "compile-docs-11": "4414d17503b9d455d3e32bcb4b72b0991b0d884b17bf0a794ce4ec67d28d6a55",
    # The digest `compile-docs-11` shipped with at e6654c17 (before issue #383's re-pin above):
    "compile-docs-11@e6654c17": "bc88a25ad5cfac068f292bd6569e1aeb9632aad355d19600b256dc1c40ba3c60",
    # ...and the digest `compile-docs-11` SHIPPED with (origin/main 1807917d), kept so a later
    # version returning to those bytes collides (`test_no_empty_bump_or_silent_revert`).
    "compile-docs-11@1807917d": "d07c8ad3e8c38ef2b4fa5b923459ba4e71bdfe3b605febd2fb50952cadd2fb1b",
    # The digest `compile-docs-11` shipped with at dd5bbcb8 (before issue #396's re-pin above):
    "compile-docs-11@dd5bbcb8": "033e228bb452e4b6a9aad2ad75c1256f8bf11b19acc486dd0268eeb405eb3c29",
    # compile-docs-12 (issue #437): the schema block gains the OPTIONAL
    # `diagnostics_contract.checks[].per_case_status` (a status tests.md fixes for an id in a named
    # case, compared literally at post_execute), and V3 says an id carries it only where its
    # `tests.md` states one (the compile gate compares the two); the stale "(Generate never
    # reads tests.md)" comment is shortened away. Not yet shipped, so re-pinned in place.
    "compile-docs-12": "ad5badc4eae5b5cb777669bb5f95fe6f3e7ca549bfe9bf218894389d4c09a734",
    # compile-docs-13 (issue #440): the `coordinates:` line defines the STATE's shape for a
    # mixed-rank schema (the shape the highest-rank snapshot variables share, which `axis`
    # indexes) and says a coordinate pairs only at that rank; the grammar header and the V3
    # gate list state the static operand-rank check; V3 gains (vi), `count` against the `axis`
    # token. A leaf reading it authors a different schema for a mixed-rank state.
    # Re-pinned in round 1 before shipping: the lower-rank remedy is a component mask over the
    # stacked variables (a stacked output keeps its stacked capture), and the grammar's errors
    # line no longer lists an array result or an unequal-rank pair as an evaluation error.
    # Round 2: the component coordinate's `count` and `length` are both the case's component
    # count, and V3 (vi) compares the `count` value with the token's extent, whatever its key.
    # Round 3: the parenthetical says `count` is every case's extent (why an `inputs.<path>`).
    # Re-pinned (issue #455), behaviour-preserving: §"Acceptance of retry from Validate" states
    # the route the conductor runs (a judge `fail` escalates; a reopening directive revokes the
    # IR with the judge's findings) in place of the deleted decision-table contract
    # (`validate_feedback:<finding_id>`, a `confidence` gate, `repair_target_sections[]`), which
    # no code implemented and which told the producer nothing it does differently: both role
    # lines keep their instruction (the producer authors the IR from the finding text and
    # returns `last_fail_reason: null`; the reviewer judges on the merits). A bump would
    # re-derive every node's Compile for an IR authored to the same rules.
    "compile-docs-13": "1a0faa43c123b0b228f67226a23034ba1141a5179e9a6df4105161bda6b0f020",
    # ...and the digest `compile-docs-13` SHIPPED with (origin/main b9a2a615), kept so a later
    # version returning to those bytes collides (`test_no_empty_bump_or_silent_revert`).
    "compile-docs-13@b9a2a615": "6dc0a6af22e9a4bce122425315e233ead04b835a1e7cb431f1e02218c99aaa70",
    # Re-pinned (issue #469, PR-3): V8's `module_parameters` bullet says names are compared under
    # each rendering language's case rule (copy the §5.1 spelling), and the dependency-operations
    # bullet says the subset is by exact spelling — the gates that now say so refuse a case-only
    # variant. Measured by running `_validate_published_surface` and
    # `_validate_component_dep_operations_membership` over all 360 IRs under workspace/ir (258
    # of them `verification_status: pass`) at this branch and at origin/main c2b012e9: the two revisions report the
    # identical violation set for every one of them, so no certified IR is newly refused and a
    # bump would re-derive every node's Compile for an IR the leaves already authored to the
    # tightened rule. The V8 signatures bullet also stops saying the comparison is "case-folded":
    # false since the CUDA C++ backend joined the languages Compile renders in (an upper-cased
    # argument name passes the Fortran currency alone and fails the pin at c2b012e9 and here),
    # so that sentence corrects a statement and moves no gate. The digest `compile-docs-13`
    # shipped with at c2b012e9:
    "compile-docs-13@c2b012e9": "5d4c5f299a75f456cc1ffd55ca987096f225ab7360fd5c19f7fa068da979b1f6",
    # Re-pinned (issue #469, PR-4), behaviour-preserving: the node-identity bullet says the
    # `spec_id` bound of 55 is the minimum of the declared language backends' `SPEC_ID_MAX`
    # (the spec-input gate now asks them instead of spelling the number); the bound is 55 at
    # both revisions, so no IR is authored differently. The digest `compile-docs-13` shipped
    # with at 84cd9a41:
    "compile-docs-13@84cd9a41": "1cea359d6717d085c79431096de5c5c71f424b4958b0f80beab3ed625749df65",
    # compile-docs-14 (issue #483): the reads-state rule in the schema block says a read only
    # inside a term multiplied by a literal zero, raised to a literal zero or subtracted from
    # itself is no read; the `required_raw_variables` bullet covers the state a test's own
    # corroborant reads; V3 (i)/(ii) name the vacuous shapes the gate cannot see. A bump, not a
    # re-pin: a leaf reading it authors under new obligations, and the gate newly refuses six
    # IRs under workspace/ir — measured by running `validate_primary_predicate_schema` over all
    # 305 IRs carrying `primary_predicates` at this branch and at origin/main 146861b1: coriolis
    # 0.1.0 `…20260924_001` (`input_guard`) and advdiff1d_linear 0.3.1 `…20260925_001`, 0.4.0
    # `…20260925_001` / `…20260925_002` / `…20260927_001`, 0.4.1 `…20260928_005`
    # (`cfl_combined_max`, `mode_gain_error`, `mode_phase_error_rad`, and on `…20260925_002`
    # also `cfl_check_failed` / `guard_overall_fail`); 34 entries; no other IR changes.
    # Re-pinned in round 1 before shipping: V3 (i)'s CFL example is a stability bound (`le`)
    # over only the initial-state speed; an `xfail` guard's exceedance is not it. Round 2: the
    # `required_raw_variables` clause excludes the time variable, and the schema comment names
    # the negated-add form, spelled the same. Round 3: that clause names the test's corroborants
    # (cross-target predicates excluded), and V3 (ii) says the gate refuses the literal spelling
    # only as the entry's sole state read.
    "compile-docs-14": "1c3dff7766b266275a37a80e0fb258e3b2d249a6bb3124141bcfac49584b3bd8",
    # compile-docs-15 (issue #486): the dependency surface carries each component dependency's
    # `public_api` `signatures` / `interfaces` / `module_parameters`. §I/O contract, V4c-ii's
    # sidecar description and V8's name-half bullet say so; V4c-iii is a new reviewer item (a
    # procedure passed to a dependency's procedure-typed argument states the listed prototype);
    # the V4c-ii gate bullet says the gate does not read the ABI block; §On-failure says the
    # surface is an input. A bump, not a re-pin: a leaf reading it authors under a new
    # obligation. No gate changed, so no IR is newly refused; only `phase_contract_document`
    # moved (the two examples are untouched). Re-pinned in round 1 before shipping: V4c-iii's
    # backstop sentence says the syntax probe refuses a type / kind / rank / `intent` mismatch and
    # not permuted shape bounds or swapped same-typed arguments. Round 2: constant bounds are
    # refused too, the rest is exposed only by a case with unequal extents, and the fail ban is
    # for the ABSENCE of a listed prototype (a spec contradicting it is still a fail). Round 3:
    # the scope paragraph counts V4c-iii among the items with no deterministic backstop (four).
    "compile-docs-15": "59442f590423e239156bd66efa011c18f76425b9cec7e77a72ce1250fadc2832",
    # compile-docs-16 (issue #513): the grammar block's function lines name `transpose`, `flip`
    # and `coarsen` (grammar 5). A bump: a leaf reading it may author a predicate the previous
    # grammar refused. Re-pinned in round 1 before shipping: `transpose(a, i, j)`, and the
    # operands line admits a cross-case state brought to this case's shape by `transpose` /
    # `flip` / `coarsen` (it had said only `roll`). Round 2: that line says the finer of the two
    # states is coarsened (the carrier is the finest case, which coarsens its own). Round 3: the
    # errors line names an axis outside the rank and a non-dividing factor (values the gate does
    # not check).
    "compile-docs-16": "2189cbe5f154c9bfe02a6ef295716b020116705173ea5ccc3bf7937dcd6e7c63",
    # compile-docs-17 (issue #526 PR-1): §1-1 and the schema block state a `Compile fail` as the
    # structured `compile_fail` object (`input` / `where` / `what`), and say that a declaration
    # naming no admissible input is a document violation, repaired and retried like any producer
    # failure. A bump: the producer reads it as the contract of its third exit. Re-pinned in
    # place (unshipped) by round 1: §Acceptance of retry from Validate's producer line says
    # `compile_fail` / `compile_fail: null` (it still said `last_fail_reason`). Round 3: §1-1
    # lists a `compile_fail` beside a non-null `ir` among the document violations.
    "compile-docs-17": "167765a8988a2442684bcb81217f30cc42aa0d5c17c6139d8743126136b74661",
    # compile-docs-18 (issue #526 PR-2): the substep bullet of phase_01 says the host assembles
    # `Compile.generate`'s IR from a core call and one call per test. A bump: the producer and
    # every part read that document whole. Re-pinned in place (unshipped) by round 1: §1-1's
    # "How a `Compile fail` is declared" says `input` is one of the inputs the launch prompt
    # lists, never the IR core a per-test call is shown.
    "compile-docs-18": "3eb4c2de23728f6f43459cee80136ed96fcd8ec6f28b927712268eafc5b1dd68",
    # compile-docs-19 (issue #526 follow-up): the substep bullet and §1-1 say a call per GROUP
    # of tests (a "verification call" rather than a per-test one). A bump: the producer reads
    # the document whole, and the §1-1 sentence is inside the excerpt every part reads.
    "compile-docs-19": "539892082d6f1509187139d40ab010ad0597dd143b6a6418d7817126bdd97cc1",
    # compile-docs-20 (issue #532): the schema block, the grammar's `inputs.<a>.<b>` entry, V3
    # and V9's floor say a primary predicate's own-case `inputs.<path>` resolves in every case
    # its scope evaluates (X under `case: X`) and `at('<case>').inputs.<path>` in that case —
    # they said "every target case", and a codex leaf declared `compile_fail` on that reading.
    # A bump: the producer and every verification part read those sections.
    # Re-pinned (issue #534 step 2 PR-1), and NOT bumped: the substep bullet and "How a
    # `Compile fail` is declared" name the `workshop leaf` transport of `Compile.generate` (the
    # IR written in its tree, the declaration as `compile_fail.json`). No rule of the IR a leaf
    # authors changes, so a bump would re-derive every node's Compile for nothing.
    "compile-docs-20": "38edd6ce85608dbe230211bb6346dcc90229040847bea06e6901de4119b19321",
    # The digest `compile-docs-20` SHIPPED with (origin/main f684c756), kept so a later version
    # returning to those bytes collides (`test_no_empty_bump_or_silent_revert`).
    "compile-docs-20@f684c756": "39978e082a639ad84b4cc444c3c0e5e3bf4a80b43360c16814ad0bd5b1f0079c",
    # compile-docs-21 (issue #534 PR-J4's deferred leaf-read text, landed with `leaf-85`):
    # `phase_01_compile.md` states the `workshop leaf` both compile substeps run as — the seeds
    # of each leaf's work tree, `spec.ir.yaml` / `compile_fail.json` / `verdict.json` at the
    # tree root, the host writing `ir_meta.json` — where it stated the deleted pure leaf (the
    # `{ir, compile_fail}` reply, "a pure reply carries no comments", "on the PURE path"), and
    # the two IR examples' headers say the host seeds them into both work trees. A bump taken
    # with `leaf-85`, which re-derives every Compile anyway, so this one costs no extra
    # re-derivation; measured 100149 bytes with `wc -c` in the checkout at the commit
    # that takes it (ceiling 100200, no bump).
    "compile-docs-21": "325557f84cceedb3fd418b08a5588955c8f3c63445541e2d835cdf64f5dc5317",
    # Issue #567 (first form; the re-pins below narrow it to STATE reads): the COVERAGE block
    # says a `case: X` corroborant reads X plus the cases an
    # at('<case>') reference that ENTERS ITS VALUE names (in expr or a bind expr reaches,
    # outside a term constant by form), the schema block's bind comment says a bind expr does
    # not reach enters no value, and V3 (ii) says the coverage gate no longer counts the case
    # a `0 *` term names. The leaf pin does not hash this document (it stays `leaf-85`);
    # measured 100691 bytes with `wc -c` in the checkout at the commit that takes it
    # (ceiling 100200 -> 100800).
    # Re-pinned in place before shipping (issue #567 review round 1; the version is new on this
    # branch): the COVERAGE block counts only captured STATE reads — an `at('<case>').inputs`
    # normaliser, `at('<case>').final.t` or a coordinate values none of that case's state, and
    # the predicate's own case is read only when its own state enters the value. Re-pinned
    # again in round 1: the schema block's bind comment says what an unreached bind still
    # undergoes (parsed, name-resolved, ranked, evaluated; a `comparand.` read in it makes the
    # entry cross-target) instead of the false "counts for no rule here". And once more: V3 (ii)'s
    # parenthetical names the four literal forms and the non-state reads the coverage gate stops
    # counting, so a re-spelling no literal form shows is not read as uncounted. Round 2: the
    # COVERAGE block spells the time read in the grammar's form, at('<case>').final.<time variable>.
    "compile-docs-22": "212e5c5233749fd29bccfc3abbce03e03561e18994fb1fee431b9e71a4d63f5a",
    # compile-docs-23 (issue #582): the judging half of the checks module is retired.
    "compile-docs-23": "81d774fe9e21f6b22527cc581cf5a0d0232e467fe81ca3348436e41e2a4fe6c9",
    # compile-docs-24 (the issue's PR-3): a harness self-test's variables no longer hold a
    # round-trip deviation; the schema block names the perf fields it re-parses.
    "compile-docs-24": "33c85442a90a6b0b6c2d905bec8f7e8d198b0188f14a76f2554fa7c46b346e8c",
    # compile-docs-25 (issue #589, PR-1a): the phase contract and both IR examples describe the
    # `drive` block, per-case `initial_state` / `derived`, history and series, and grammar 6.
    "compile-docs-25": "b152166156eb9954af32853b269980720520fc0d7ab94f04be30840844fded17",
    # compile-docs-26 (issue #589, PR-1b): `phase_01_compile.md` follows the rendered driver and the
    # checks module's deletion.
    # Measured against origin/main a55f7390: that row and no other.
    "compile-docs-26": "0ca0000e09f751fb15af5d99d84ce361ee75eee9417db683e85b6798922b8cc0",
    # compile-docs-27 (issue #589, PR-3): `phase_01_compile.md` states the zero extent of a guard
    # case, a dims token naming a scalar `derived` value and the one-cell reduction, and
    # `docs/TESTS.md` the extent guards and the host-rendered tendency.
    "compile-docs-27": "e2f6af75c30ef32ce2a57293ef55abe728b2f7613efd528c7bde25980a068390",
    # compile-docs-28 (issue #610, PR-B1): `phase_01_compile.md` states `drive.distribute`, the
    # `block.<axis>.first` binding, gates (n) and (o) and V3 (iv)'s `distribute:` clause.
    "compile-docs-28": "8a8eb609c64741c4ca74eff37fcbb8d9e19e21ecf5b5aaac587c58c3e5a7d57c",
    # compile-docs-29 (issue #610, PR-B3): `phase_01_compile.md` states that a dummy bound to an
    # axis's `cells` / `extended` input receives the block's count (plus twice the ghost width for
    # `extended`) where the driver hands a block,
    # and that a dummy needing the case's whole count binds `derived` (BINDINGS, V3 (iv)); review
    # round 1 added the `block.<axis>.first` binding of a first-global-index dummy and the
    # extent-dummy exception, and review round 2 scoped the whole-count clause to a node with
    # an axis (the version was unreleased, so its digest moved in place each time).
    "compile-docs-29": "c32a21eb875b67af5aa43881584f4bc033b7f813cd08499fbe2de58539c1e578",
    # compile-docs-30 (issue #619, the rename to Spec2Science): `phase_01_compile.md`, the seed
    # both compile leaves read, carries seven issue links, now at `github.com/seiya/spec2science`
    # (no other site). Measured 111222 bytes with `wc -c` in the checkout at the
    # commit that takes it (ceiling 111250, no bump).
    "compile-docs-30": "c0cf513daed0331c6c70d36c14d39476752debe02019679c6bb732935bb93799",
    # compile-docs-31 (the system tier's Part 1): `phase_01_compile.md` states a `problem`
    # declared under `problems:` as a direct dependency a node calls (its `operations` gated as a
    # component's, V4c-i and V4c-ii) and the three spec-input refusals of a `problems:` entry.
    # Re-pinned in place before it shipped (review round 1, cor-L4): V4c-ii's "Once each
    # `component` and `problem` IR pins its published op NAMES". Again in review round 2
    # (cor-L3): V8's `problem` bullet says a member `problem`'s NAME half is what its consumer's
    # V4c-ii and sidecar read. Again in review round 3 (disc-L3): the identity preconditions say
    # where `profile_declares_problem` is refused and scope "enforced at spec-input" to the rules
    # outside a `profile`.
    "compile-docs-31": "3f4a2c7a6c8b3045a4b0b2edb718e99d654c2cd59b67584af187653c142c8c5d",
    # compile-docs-32 (issue #632, system tier Part 2 P1): `phase_01_compile.md` states the
    # continuation case (`restart: {from, step}` in the `case` block), the driver's restart point,
    # the `series.*` range on a continuation and gates (p) and (r).
    "compile-docs-32": "842a8bd6c4dee12b07f4f9ed804f7b1f702945efbceb73287e2a0349c22a8d66",
    # compile-docs-33 (issue #632 P2): gate (q) (a time-marching `problem` carries a continuation
    # case) in the gate lists and the `case` block, and V3 (vii), where the cut is placed.
    # Re-pinned in place before it shipped (review round 1, F4: the io_contract gate list; review
    # round 3, F7: V3 (vii) names the repeat case of an `__init` publisher).
    "compile-docs-33": "0c1e1da97b30b4aaf660eb851246fc213e513afec33409b9fa28d65de7542cf4",
    # compile-docs-34 (issue #632 P3): the member `__init` rule — the spec-input reasons
    # `problem_dependency_surface_not_step_or_init` / `problem_dependency_init_not_published` in
    # the node-identity list, and V4c-iv (a `problem` member's `operations` equal its §5.1).
    "compile-docs-34": "19eed56f9ffc4d2b301c660ac992d1ed2915cdcad070487c7560ad32328f9369",
    # compile-docs-35: phase_01_compile.md states the `libraries` list of `dependency_surface.json` (issue #644 P1).
    "compile-docs-35": "76b905c10c8b8591e9c3ef0db49362527085370d17524a623c17ddcc3a33f9cd",
    # compile-docs-36 (issue #644 P4a): `phase_01_compile.md` names the capture groups where it named capture files.
    "compile-docs-36": "b21bb5f7d526e5e9a23260e5e11f7beb092b6888d99df38e7709871f01568d2d",
    # compile-docs-37 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "compile-docs-37": "700bc87fbd7537c9efea8c65d19da08b2314f9a71d4bd7072655b3b8ab6dc74d",
    # compile-docs-38 (issue #644 P4b, the harness side): the capture-group case of the harness suites, the evidence entries and `restart_point.*` on an `infrastructure` IR, the `zero_extent` line, and §1 to §4 and §6 of the controlled spec seeded to the harness producer.
    # compile-docs-38 re-pinned in place by issue #643 PR-4, behaviour-preserving (operator
    # decision 2026-11-18, no bump): `phase_01_compile.md` stops saying the Compile gate refuses a
    # `tests.md` carrying a `reported:` line (the detector went, VP1-102; `docs/TESTS.md` says the
    # line is retired and not read) and stops listing `ir_meta.json: must be json object` among
    # the `--stage compile` reports (`_validate_ir_meta_json` went, VP1-53). Both checks were
    # already gone from the code, so the text now describes the gate that runs: every IR the
    # previous text certified is still valid, no IR is authored differently, and no Compile
    # re-derives. (Measured by diffing the drift members against main cfde9a2e: the
    # `phase_contract_document` member alone.) The digest `compile-docs-38` shipped with at
    # cfde9a2e:
    "compile-docs-38@cfde9a2e": "efb48b2c006df4d8a7a3440ac86a9942a143a2b4eebbb2a066c0fd81b6e905a1",
    # compile-docs-38 re-pinned in place by issue #643 PR-6 (operator decision R1, 2026-11-17):
    # `phase_01_compile.md` stops saying a `source` key on a snapshot-schema variable is a
    # `Compile fail` (U36, PE-207: the refusal went; no code reads the key, no committed IR or
    # fixture carries it). It widens what Compile admits by a key nothing reads, so every IR the
    # previous version certified is still valid, and a bump would re-derive every node's Compile
    # for a rule they satisfy. (Measured by diffing `compile_documents_tuple()` against main
    # efbf8454's: that row and no other.) The digest `compile-docs-38` shipped with at efbf8454:
    "compile-docs-38@efbf8454": "b11a65b6977d3a7ab8d4886e9b8fb1e9eb9fdf7c2ef7de44a2ed31c14ce05b26",
    # compile-docs-38 re-pinned in place by issue #661 (operator decision O1, 2026-11-18):
    # `phase_01_compile.md` says the `direct_deps` consistency gate compares each key with its
    # `@version` and drops "version drift is soft (the Build compile is the backstop)" — no such
    # backstop exists, the build closure is derived from the graph. The rule is stricter, and
    # every IR the previous text certified still satisfies it: over `workspace/ir/` (797 IRs,
    # 1,005 `direct_deps` keys, measured at this commit's parent) 0 keys are not a host key
    # exactly, so no IR is authored differently and a bump would re-derive every node's Compile
    # for a rule they already satisfy. (Measured by diffing `compile_documents_tuple()` against
    # main 7a9af525's: the `phase_contract_document` row alone.) The digest `compile-docs-38`
    # shipped with at 7a9af525:
    "compile-docs-38@7a9af525": "443705f57de79df0fa9679bc97f4494fe8518ee834ebc24cdff52c4eb25d8433",
    # compile-docs-38 re-pinned in place by issue #709 F-1b: `phase_01_compile.md`'s `drive`
    # block says a `shape_expr` token of an array no entry running the case binds, which no
    # entry's rank-0 dummy names, resolves as the case's scalar `derived` value of that name, as
    # gate (c) now resolves it. The rule only admits more, by construction: the `derived` value
    # is read only where the previous rule refused (no entry has the dummy), so every IR it
    # admitted is admitted with the same case payloads. Measured as well: over the 113 `drive`
    # IRs of `sample/workspace/ir/`, the SCALE Project's `workspace/ir/` and `ir/`, and the
    # pr3_evidence fixtures, `drive_violations` and `evaluate_case_inputs` are equal at main
    # 3a60cdbe and at this change except on the one IR main refused (`dynamics_flux_xyz_3d_cd4`, gate (c)
    # refusals -> 0). So no certified Compile is invalid, and a bump would re-derive every
    # node's Compile for a rule each satisfies. The edit widens what a valid IR is, which the
    # module docstring's in-place criterion does not cover; the re-pin without a bump of
    # compile-docs-38, execute-22 and verdict-20 is the operator's decision (2026-11-21), as
    # #643 PR-6's widening was. (Measured by diffing `compile_documents_tuple()`
    # against main 3a60cdbe's: the `phase_contract_document` row alone.) The digest
    # `compile-docs-38` shipped with at 3a60cdbe:
    "compile-docs-38@3a60cdbe": "7f8365c96cc429ae5dc78a91e0ebcc210d3a1a95ef4e70a4cef5f47bfd18aa03",
    # compile-docs-38 re-pinned in place by issue #716 F-1b (operator decision D2, 2026-11-23):
    # `phase_01_compile.md` states a coordinate's optional `rank` (the rank of a snapshot
    # variable, by default the highest rank), `take` (grammar 8), and the lift of a coordinate
    # beside an operand one rank above it. The edit widens what a valid IR is and changes no IR
    # it admitted, with one exception no IR has: a coordinate or bind named `take`, now a
    # grammar name, was admitted at a72f9f3c and is refused here. An IR without `rank` is
    # shaped by the previous rule at every reader, by construction. Measured as well, at main a72f9f3c and at this change, over 872 YAML files
    # (858 IRs; the other 14 are mutant, band and control tables, a config and a run list
    # under `tools/tests/data/drive_ir/`) of both Projects (every
    # certified pipeline's IR, `workspace/ir/**`, the SCALE Project's `ir/`, and
    # `tools/tests/data/drive_ir/`): the 10,738 files `write_case_inputs` writes are
    # byte-identical, and the `Compile` gate's violation lists (`drive_violations`,
    # `validate_primary_predicate_schema` under `predicate_schema_context`) are equal; no IR
    # carries a `rank` key or names `take`. It DEPARTS from the practice for a grammar function:
    # grammars 4 to 7 each bumped this constant (compile-docs-8, -16, -25, -37), since a leaf
    # reading the document may author what the previous grammar refused. The ground for not
    # bumping: a bump buys a re-authoring that may use the new vocabulary, and no certified
    # node's test needs a coordinate below the highest rank or `take` (238 of the 858 IRs hold
    # snapshot variables of two or more ranks, and their coordinates take the highest rank as
    # before), so it would re-derive every node's Compile for nothing it could use. (Measured by diffing `compile_documents_tuple()` against
    # main a72f9f3c's: the `phase_contract_document` row alone.) The digest `compile-docs-38`
    # shipped with at a72f9f3c:
    "compile-docs-38@a72f9f3c": "71fbf78f86c48463ba74ff2dda37191f087b6bcc35b25f72c81d64320e87cd54",
    # compile-docs-38 re-pinned in place by issue #724 PR-3 (operator decision O1 (a),
    # 2026-11-25): `Generate` now reads `controlled_spec.md` (the producer takes the algorithm
    # from it, the model `Generate.verify` reviewer judges against it), and what changed in
    # `phase_01_compile.md` (`:4`, `:16`, `:360`'s comment, `:598`'s premise, `:669-670`,
    # `:701`, `:713`) and in the 2D example's `:68-70` comment is statements about OTHER phases
    # and the reasons given for obligations: no obligation on what a `Compile` leaf writes is
    # added, removed or changed, and no gate moved. Unlike the earlier re-pins, this one cannot
    # claim that no IR is authored differently: `:598`'s premise ("the IR is `Generate`'s sole
    # algorithm carrier", now "the IR's `algorithm` is what `Compile.verify` and the
    # deterministic gates read") is what tells a leaf how fully to lower, so a leaf reading the
    # new text may lower less fully than one reading the old within the same obligation. A bump
    # would re-derive every `Compile` (SCALE: +156 M tokens at recorded rates) for that; what
    # the `algorithm` section is for now is the follow-up of O2 (issue #724: the section's
    # readers in `Generate` are the default producer's rule 5 and the harness producer and reviewer; no `Generate.gate` check reads it). (Measured by diffing
    # `compile_documents_tuple()` against main 4b5e9ca1's: the `phase_contract_document` and
    # `ir_algorithm_2d_example_document` rows alone.) The digest `compile-docs-38` shipped
    # with at 4b5e9ca1:
    "compile-docs-38@4b5e9ca1": "47f3c200d4b13ae99ff83b20731d94136bab0b8d09c70004069a7021f4d772af",
    "compile-docs-38": "7c129ffcb7231500410738f137d55daa2ee71a062374aa025e1739203845e873",
    # compile-docs-39 (issue #737): the `algorithm` section, V2, its gates and
    # `io_contract.inputs` / `outputs` / `semantic_dependency` out of `phase_01_compile.md`; V9's
    # route admits a `state` binding; the two `algorithm` examples leave the tuple.
    "compile-docs-39": "15458d10664bd145ff884054d274a06e08d4a76f1235935f414d653332ae8de3",
    # compile-docs-40 (issue #750 PR-3): `phase_01_compile.md` is split into four files — it,
    # `phase_01_compile_ir_schema.md`, `phase_01_compile_gates.md`, `phase_01_compile_verify.md`
    # — and the tuple's one member becomes four. The split is verbatim except cross-references
    # that name the part a moved passage is in, and the authored leads; no rule changes.
    "compile-docs-40": "d3ffd99d713904184f4e1755d608763011df44ecbf7853b9b7b135df0d2d48f5",
    # compile-docs-41 (issue #754): V9 Presence says a state's pre-call content (declared by its
    # `initial_state` entry) and a case's operation (declared by its `drive.step` entry) need not
    # also be declared in `inputs`.
    "compile-docs-41": "fc87fb01c3dc69d49353a3c7838ccd4abe3aaf3d4d7b7f05205e669cf7d3f52f",
    # compile-docs-42 (issue #726 change 2): the IR schema says a `derived` entry with no value
    # at its inputs is evaluated as 1 on a case only `xfail` tests target.
    # compile-docs-42 re-pinned in place by issue #771 (operator decision OQ-5 (a),
    # 2026-12-05): `phase_01_compile.md` §Overview's tool-surface sentence names the producer's
    # second operation, `run_script`, beside `check_ir`. No obligation on what a `Compile` leaf
    # writes is added, removed or changed, and no gate moved: the sentence is seeded to the
    # producer, whose launch prompt names the same two operations, and no reader of a certified
    # result reads it (the reviewer is seeded two other parts). A bump would re-derive every
    # `Compile` for a statement about the tool surface. (Measured by diffing
    # `compile_documents_tuple()` against main 4bac82fb's: the `phase_contract_document` row
    # alone.) The digest `compile-docs-42` shipped with at 4bac82fb:
    "compile-docs-42@4bac82fb": "a0b863635eb8f0569a1a34e0f31168262214e2e6fc06176929ce5ae5eaa25a30",
    "compile-docs-42": "b90ca05469af7cc86bf33ad5ad3f331852263ea1ebd534222c3e46bf5157133c",
    # compile-docs-43 (issue #816, W-1): the interface sections are the host's; derived tests.
    # compile-docs-43 re-pinned in place by issue #816 (W-2a): the source review's phase, substep and
    # document are named by their new names in two of the parts; nothing a leaf is asked for moves.
    # The digest at 6518d36b:
    "compile-docs-43@6518d36b": "2e6e9a605a9b441579dc10a0b8db38f2493c7cab546f4654112b155a32ee6ff4",
    # compile-docs-43 re-pinned in place by issue #816 (W-3): the IR schema and the gates of the
    # contract the test roles are seeded name the tests of origin `review` a source review adds;
    # neither test role is asked to write one (static admits one a producer writes, as it admits a
    # `derived` test), and nothing a test role is asked for moves. The digest at
    # e9418c97:
    "compile-docs-43@e9418c97": "454abc4d19bf7089b444570f029aa5d541243c6b98b0a6c3019115a97c713ece",
    # compile-docs-43 re-pinned in place by issue #816 (W-5a), not bumped (the plan's decision,
    # issue #816 c-7693696969): the parts name the tests a new base carries forward, the gate that
    # checks the producer's `carried.yaml` and the reviewer's V10. All three apply only to a base
    # seeded `carried_tests.yaml`, which no certified contract was, so nothing a test role is
    # asked for over any existing contract moves (later rounds of W-5a: the carried tests come
    # from this spec version or an earlier one; one carried item per finding, under its
    # `carry_id`; a retired test leaves the IR, and the gate holds its `origin: review` tests
    # equal to the kept ones; a correction takes precedence over its finding, in §1-1 and V10;
    # a correction comes from a decision over the previous contract's chain or from a base's
    # `carried[]`, where it stays once decided until a decision finds the test correct; a kept
    # test takes the clause of a finding it covers). The digest at a5a3ac8d:
    "compile-docs-43@a5a3ac8d": "d8d4de38b5550cb7c8c289fc3e0c0684eb466c517069e7476c2bcce83de6eb70",
    # compile-docs-43 re-pinned in place by issue #816 stage D-2 round 2 (P-1; the version has not
    # left the issue-816/workflow branch): §1-1 says `carried_from` is recorded on every base
    # the node had a certified contract before, also when nothing is carried;
    # nothing a test role is asked for moves. The digest at 1aced2a9:
    "compile-docs-43@1aced2a9": "c17ae6402cf0c6631769fc80c99777ed24ea56e17f24930bb6ee1d5588d17d65",
    # compile-docs-43 re-pinned in place again (round 3, Q-2): round 2 P-2's output line (the
    # host's `carried_tests.yaml` on every base) is reverted, so the digest is the one at
    # dd4d1e24 again. The digest at cd4b7939:
    "compile-docs-43@cd4b7939": "f5cfa5bd79919a37fbc5ea2cc9460d8168c79b4ccd417b2aab9ae475fa91ee32",
    "compile-docs-43": "1a35bc09e9ad6cda13c883428a43db147fa263e109149f6c850069c1318e3336",
    # compile-docs-44 (issue #816, stage D): the IR schema states the closed list of a guard's
    # degenerate values beside `guard_coverage`.
    "compile-docs-44": "a3720e15d3ed219b35b52f4bacbd6cf8fdbfd9254caaba5fee3c801d03edea80",
    # compile-docs-45 (issue #816, stage D): the IR schema says what a guard is.
    "compile-docs-45": "4bdb19f406f3dbb1b537f6ca8182125b7631a1b2f6d226cf54360c647604d035",
    # compile-docs-46 (issue #816, stage D-5): the IR schema says a case only `xfail` tests target
    # may have a negative extent or coordinate count.
    "compile-docs-46": "5f4b4ffffcbc23099c39df4f71bb34bfad1dbe8c54e8b36bb1db014a95fbd585",
    # test-contract-docs-47 (issue #816): the string takes the phase's own name, and the gates part
    # no longer names the deleted lint.
    "test-contract-docs-47": "3b2585153e1ad4cb63fc79d103b231724ea365e466d19879f74c1d2c77d3917e",
}
PINNED_GENERATE: dict[str, str] = {
    "generate-1": "a9b78097e7c16a5c28935f2c0b5017bc61188cec8ea91822cd282485b3e03bea",
}
PINNED_RENDER: dict[str, str] = {
    "render-1": "f70621b85c8d456126b20eed138facf20a56d2b2feb257c1a34d1245cd21cf43",
    # Z6 PR-1 (issue #255): the rendered runner reads bound storage (`sb_<var> => <var>`)
    # instead of calling getters, captures twice per case, and the build control file creates
    # `raw/state_snapshots/initial`.
    "render-2": "8409184903c2dc3dca987c853f134fa24ec4cbd38b7623a08457a49ff1b501d3",
    # render-3 (issue #261): the rendered runner states, in a comment under its
    # `use <spec_id>_checks`, the `metric_compute` dummy declaration the compiler cannot check
    # against its call; `runner.py` also gained `checks_abi_dummy_violation`, the bundle
    # acceptance reader of that declaration, beside the renderer.
    # Re-pinned (issue #266 PR-1), behaviour-preserving: `runner.py` unpacks the stanza
    # splitter's new 4-tuple in `assert_harness_pin` and refuses a prototype in the embedded
    # harness surface; nothing the renderer emits changed.
    "render-3": "20c14201fa66ab4a77528d1df6179211bfbac5de5e43d6c43dffc285d9c9d052",
    # render-4 (issue #284, R4-a PR-2): both host renders read the TARGET PROFILE. The control
    # file's `-fopenmp` follows the profile's `parallel.backend` for every node — the
    # `infrastructure` harness included, whose IRs said `serial` — and the runner's perf record
    # takes the profile's hardware class and threads per rank instead of the IR's `target.class`
    # and `backend_overrides.openmp.num_threads`. Re-pinned within PR-2's review (round 1),
    # behaviour-preserving: the Makefile writer's docstring now states the measured IR counts
    # its rationale rests on; no emitted byte changed.
    # Re-pinned (issue #284, R4-a PR-3), behaviour-preserving for this transformation:
    # `_write_runner` takes the harness node_key from the TARGET PROFILE instead of the IR's one
    # `infrastructure` direct dependency. For a given generate key the harness is the same node
    # — the key's `harness.node_key` input moved to the target in the same change — so the
    # runner text rendered for it is unchanged.
    # Re-pinned again in PR-3's round 3, behaviour-preserving: a `runner.py` docstring no longer
    # says an M3c node has exactly one infra dep.
    "render-4": "194ee0ba4bfd05a93d548f0d010a17f2b19ecf65116351521b06f1fc1b98bd35",
    # render-5 (issue #289, R4-b PR-2): the runner's file name and the control file's default
    # `FC` come from the target language's `bundle_facts` (`runner_basename`,
    # `DEFAULT_COMPILER`), whose module joins the tuple. For `fortran` every emitted byte is
    # unchanged; the bump is the plan's (every Generate key moves with `pure-50` anyway).
    # Re-pinned (issue #289, R4-b PR-3), behaviour-preserving: the two control-file templates
    # moved out of the conductor into the `make` backend's renderer, which composes the
    # language's `control_file` rules (both modules join the tuple). Measured byte-identical to
    # the templates they replace over 240 parameter combinations: the IR-shaped writer over
    # checks module present / absent (2) × parallel backend openmp / none / serial (3) × closure
    # of 0 / 1 / 3 dependencies (3) × compiler gfortran / ifx (2) × case sets of 0 / 1 / 2 (3) ×
    # standard f2008 / f2018 (2) = 216, and the graph writer over 3 graph shapes × 2 backends × 2
    # compilers × 2 case sets = 24 (a scratch differential against bf2871e5's templates, not
    # kept in the tree). Re-pinned again in round 1 of that PR's review: the tuple gained
    # `_control_file_rules` / `_control_file_module`, the conductor methods that now build what the
    # renderer composes — a change there moved no pin until then (found by two reviewers).
    # Re-pinned again in round 2: the tuple gained the dispatch between those methods and the
    # renderer (the `control_file` attribute row and the two package `__init__`s).
    # Re-pinned (issue #289, the R4-b PR-4 preconditions), behaviour-preserving: `runner.py`
    # gained the checks-ABI remedy sentences the bundle layer and the validator show a leaf
    # (moved verbatim out of `codegen_bundle` / `validate_pipeline_semantics`), and
    # `host_render.py` the seam functions that reach them; nothing the renderer emits changed.
    # Re-pinned (issue #289, R4-b PR-4), behaviour-preserving for every existing target: the
    # conductor hands a language's control-file rules the target's `hardware.architecture` (the
    # CUDA C++ rules put it in `-arch=`); the Fortran rules accept and do not read it, and return
    # the identical rule set (measured: equal with and without the argument). Re-pinned again in
    # round 3 of that PR's review: the tuple gained the CUDA C++ host renders (control-file rules,
    # bundle facts, the header and its lowering, the conductor's header writer), which no pin
    # watched — a change to the header or to `-O2` left every `cuda_cpp` key unmoved. No
    # `cuda_cpp` node has run, and nothing the Fortran path renders changed.
    # Re-pinned (issue #289, R4-b PR-6), behaviour-preserving for every certified output: the
    # Fortran runner's IR readers moved to the neutral `tools/runner_ir.py` (the rendered runner
    # and `ir_content_violations` are byte-identical over all 148 IRs under `workspace/ir/`,
    # measured against origin/main 4f81d082), `host_render` gained `render_checks_header`
    # (Fortran answers None, so `_write_runner` writes nothing more for it), and the tuple gained
    # the CUDA C++ runner, its checks header and the dependency-header copy. The certified
    # `cuda_cpp` output (the harness) renders no runner and copies no header, and its control
    # file and published-surface header are unchanged; no `cuda_cpp` physics node has run.
    # Re-pinned again within the same PR's review (round 3): the CUDA C++ runner ends every exit
    # with `std::_Exit` (`finish`). Only the `cuda_cpp` physics runner's text moved, and no such
    # node has run; the Fortran render and the harness's control file and header are unchanged.
    # And in round 4: the Fortran runner's import block reordered (ruff I001) and a redundant
    # `return None` dropped — the rendered Fortran runner and `ir_content_violations` are
    # byte-identical over all 148 IRs under `workspace/ir/` to origin/main 4f81d082 (re-measured).
    # And in round 5: the CUDA C++ runner defers every harness write (snapshots included) to
    # after the node's last callback. Only the `cuda_cpp` physics runner moved; the Fortran
    # render over the same 148 IRs is byte-identical to origin/main 4f81d082 (re-measured).
    # And once more: the `gpu` class's `perf_facts` gained `DEFAULT_ARCHITECTURE` (`all`) and
    # admit `all`; `parallelism` and every rendered byte are unchanged. What moves the `cpp_gpu`
    # outputs is the profile's sha256, which now carries the default (`target_profile.
    # _fill_default_architecture`), so no certified output is reused under a key whose render
    # would differ; the Fortran render is untouched.
    # Re-pinned (issue #307, PR-2), behaviour-preserving for the render: `tools/host_execution.py`
    # (digested whole for `perf_parallelism`) gained the device-trace launch half, which the
    # execute body reads and no renderer calls; `perf_parallelism` is unchanged. Re-pinned again in
    # that PR's round 3 for `launch_argv_prefix`, which the post-execute gate reads.
    "render-5": "35c326ad415d8a4635380ad6424bcee2294e2096a137497745b65f024abf0d3d",
    # Bumped (issue #307): the CUDA C++ runner's `finish` resets the device before `std::_Exit`.
    # `_Exit` skipped the exit hook through which the kernel trace's profiler flushes, so the
    # trace of a node whose kernels ran held none (measured at the gpu site). A bump, not a
    # re-pin: certified `cuda_cpp` physics outputs carry the old runner, and a reused one would
    # be refused by the device-kernel gate again. Every node's Generate key moves; the Fortran
    # render is unchanged.
    # Re-pinned (issue #316, R4-c PR-1), behaviour-preserving for every existing target: the
    # control file's compiler is chosen by `workflow_conductor.build_compiler` (the parallel
    # backend's compiler wrapper when it declares one; no checked-in target's does), the
    # language rules accept `compiler_wrapper`, and `host_execution.perf_parallelism` takes the
    # rank count from the profile (1 for every checked-in profile). Measured on the working tree
    # of commit 70128dbb before it was committed, against origin/main fcced0b6: every Fortran and CUDA C++ runner render over the 154
    # `workspace/ir/*/*/spec.ir.yaml` for both checked-in targets, both targets' control-file
    # rules and `perf_parallelism` — 312 digests, identical.
    "render-6": "b1faea49f2211d4fd60d9e81d8cc9419eef9ff761ba792aeb3f8d8ac60337f63",
    # Re-pinned (issue #316, R4-c PR-4), behaviour-preserving for every existing target: the
    # Fortran renderer gained the variant a harness that runs the program as several ranks
    # renders (the only such harness is new, so no certified runner is one), its perf line reads
    # the threads and devices from `host_execution.perf_parallelism` (`1, <threads>, 0` for a
    # cpu target, as the literal was; the rank count stays a literal 1), the tuple gained the
    # §5.1 stanza splitter the distributed runner's ABI comment is printed through
    # (`fortran/signatures.py`, `fortran/lines.py`; round 3 of that PR's review), and both renderers answer the two new seam questions (`physics_harness_uses`,
    # `distributed_state_names`) that no render calls. Measured against origin/main 916561f4:
    # every Fortran and CUDA C++ runner render over the 159 `workspace/ir/*/*/spec.ir.yaml` for
    # both checked-in single-process targets — 318 digests, identical.
    # ...and the digest `render-6` SHIPPED with (origin/main 916561f4), kept so a later version
    # returning to those bytes collides (`test_no_empty_bump_or_silent_revert`).
    "render-6@916561f4": "679d5cab4299f216581eaa1598a113dea558122c9f2783ecbc769c9cc33fefac",
    # Re-pinned by issue #333 PR-2 (round 1): one member moved, `tools/host_execution.py`, whose
    # `LaunchUnavailable` docstring now says the seam is also asked by a remote Build. What a
    # runner or a control file renders is unchanged. The digest `render-6` shipped with at
    # 032ee643:
    "render-6@032ee643": "e7875ad9dbf23153f9a1de63bf4e0ad786d2aa63a1c958f1ee0138a09e65c14d",
    # Re-pinned by issue #333 PR-3: one member moved, `tools/host_execution.py`, whose module
    # docstring and `launch_shape`'s launcher-at-a-remote-site refusal message now give the
    # reason that remains (a remote site does not place a launcher's ranks yet) instead of the
    # binary being built here. What a runner or a control file renders is unchanged. (Measured
    # by diffing `render_tuple()` against origin/main a88dcc14's: that row and no other.) The
    # digest `render-6` shipped with at a88dcc14:
    "render-6@a88dcc14": "083e2926353e02d3ddad1a8a0452c719fb7467ccbf154ffc307b29c575660d29",
    # Re-pinned by a site's `setup` lines: `tools/host_execution.py`'s `LaunchShape` docstring
    # says the job script sets the overrides after those lines. A docstring only. (Measured by
    # diffing `render_tuple()` against origin/main f317c42f's: that row and no other.) The
    # digest `render-6` shipped with at f317c42f:
    "render-6@f317c42f": "0320a2b26a52f2deccb1ed00c1e3a2e1af4eb89c0942c282f3cbc447665249fb",
    # Re-pinned by issue #359: one member moved, `tools/backends/language/fortran/signatures.py`,
    # whose refusal of an imported pinned module parameter now names its remedy. A message only;
    # what a runner or a control file renders is unchanged. The digest `render-6` shipped with at
    # 9fcd49b3:
    "render-6@9fcd49b3": "2145df4b464609a05f165638f600a3f29b784157b2f52c927f80c08e916a1da0",
    # Re-pinned by issue #363: one member moved, `tools/backends/language/fortran/signatures.py`,
    # whose `source_atoms` drops an access-spec attribute (`public` / `private`) from a
    # declaration, so the §5.1 gate's presence check and the renderer's harness pin both accept
    # the attribute-form export harness §3 leaves free. A relaxation of both: no source either
    # accepted before is refused now, so no certified output is invalidated — a re-pin, not a
    # bump. What a runner renders is unchanged. (Measured against origin/main e1e78155: the
    # `render_tuple()` diff is that row and no other; every Fortran and CUDA C++ runner render
    # over the 214 `workspace/ir/*/*/spec.ir.yaml` for the three checked-in targets — 642
    # digests, identical — rendered through `host_render.render_runner(<toolchain.language>,
    # ir, <meta.spec_id>, <harness.infrastructure_id>, target=<profile doc>)`. Rendering does
    # not run the harness pin, so the relaxation was measured separately: `--stage
    # post_generate` over the 241 source bundles carrying a `gate_meta.json` changed the exit
    # code of the 4 attribute-form sources, FAIL to PASS, and of no other.) The digest
    # `render-6` shipped with at e1e78155:
    "render-6@e1e78155": "a48164785fdd1f989803bc70dd122bbde3ad77efd9ba97abf4d8f40f20db4127",
    # Re-pinned by issue #368: three members moved, `make/control_file.py` and the two conductor
    # writers that call it. The `test:` recipe pre-creates `raw/state_snapshots/initial` only
    # when the host renders the runner (`initial_capture_dir`), `raw/state_snapshots` otherwise;
    # the m3c Makefile is byte-identical, a harness node's loses `/initial`. A re-pin, not a
    # bump: the same change bumps `PURE_PROMPT_CONTRACT_VERSION` to pure-59 (RUNNER_OUTPUT_CONTRACT
    # §3 states the directory set), which is in the generate transformation tuple, so every
    # Generate key moves and every certified harness Makefile is re-rendered whatever this version
    # says (the precedent is `execute-8`'s issue #346 re-pin). (Measured by diffing
    # `render_tuple()` against origin/main 6add2b17's: those three rows and no other.) The digest
    # `render-6` shipped with at 6add2b17:
    "render-6@6add2b17": "2bcc28eabe5c8b08a8b03a391f8a70d1569fdeece377fd1dace659d6bc7b1054",
    # Bumped (issue #380, PR-1): the CUDA C++ published-surface header declares a pointwise
    # operation of a `component` node `__host__ __device__` (`signatures.is_pointwise`, the
    # header renderer now takes the node's kind), and the control file's `NVCCFLAGS` carries
    # `-rdc=true`. A bump, not a re-pin: a certified `cuda_cpp` flux component defines its
    # operation as a plain host function, which the §5.1 pin now refuses against the new header,
    # and every certified `cuda_cpp` Makefile lacks the flag a consumer kernel's call needs. The
    # Fortran render is unchanged (its `generated_source_violations` accepts and does not read
    # the new `procedures` argument, which no renderer calls). Re-pinned in place within PR-1's
    # review (round 3), before it shipped: the §5.1 pin's drift message names the specifier the
    # definition must carry (`__device__`) instead of "both" — a message only.
    # Re-pinned (issue #343), behaviour-preserving for this transformation: the harness pin
    # compared (until issue #430 PR-2 deleted it) a derived type's layout through
    # `signatures.type_layout_list`, which drops a
    # `public` attribute from the type HEADER, so a certified harness written
    # `type, public :: t` no longer stops a dependent's render. Every harness the pin
    # accepted before renders the same bytes; one it refused had no render to change.
    # (Measured by diffing `render_tuple()` against origin/main 98dd37aa's: the two Fortran
    # backend modules and no other row.) The digest `render-7` shipped with at 98dd37aa:
    "render-7@98dd37aa": "4b6b9b354f6b21b021b48aec6a69b2ea49d3031f56562c5a385d1ad0035ef562",
    "render-7": "1c56ef99a4e417db86388ffba46905d112a9318b02e3cc2af9d1b347e027e788",
    # Bumped (issue #415): `ROLE_BUILD_PRECEDENCE` builds the model FIRST and every private
    # file (`internal_module`, `helper`) after it, so the bundle-derived control file of every
    # bundle that carries a private file changes its order and prerequisites. A bump, not a
    # re-pin: a certified bundle with a private file (a `helper` the checks module `use`s, for
    # one) no longer reproduces the control file it was certified with. The tuple gained eleven
    # `codegen_bundle` rows — the order was a value no row digested, and neither were the graph
    # derivation and its callees.
    "render-8": "a7fdeaa8fb6c87c1abbb058a1f76f8103808713b055b1aa7f5f295a493eab773",
    # Re-pinned (issue #430 PR-2), behaviour-preserving for this transformation: the §5.1 gate
    # and `runner.assert_harness_pin` compare a §5.1 derived type with its one module-level
    # definition in the publishing module (`signatures.type_layout_drift`, read through the
    # structure front end) where they compared the whole-file splitter's stanza of that name
    # (`type_layout_list`, deleted). The renderers are untouched — the same 2197 renders as
    # PR-1's measurement give one sha256 at fbf160a5 and here — and the pin decides WHETHER a
    # render happens, never its bytes. (Measured by diffing `render_tuple()` against origin/main
    # fbf160a5's: `fortran/signatures.py` and `fortran/runner.py`, no other row.) The digest
    # `render-8` shipped with at fbf160a5:
    "render-8@fbf160a5": "b26c7a240962a990363ec0bc2ec3a12e47bfe8d661e9a4f2955b9382e730e666",
    # Re-pinned (issue #430 PR-1), behaviour-preserving for this transformation: the §5.1 gate
    # and `runner.assert_harness_pin` compare a generated procedure by what its definition
    # declares (`signatures.surface_drift`) where they compared atom membership. The renderers
    # are untouched — `render_symbol_to_fortran` / `render_module_parameter_to_fortran` over
    # every `public_api.signatures[].signature` and `module_parameters` entry of every
    # `workspace/ir/**/spec.ir.yaml` give byte-identical output at 37dc0539 and here (2197
    # renders, one sha256 over them) — and the pin decides WHETHER a render happens, never its
    # bytes. (Measured by diffing `render_tuple()` against origin/main 37dc0539's:
    # `fortran/signatures.py` and `fortran/runner.py`, no other row.) The digest `render-8`
    # shipped with at 37dc0539:
    "render-8@37dc0539": "4b4331fc1becda83f619d9785467eacf9ad8de77c26cb4403a460b79be3e27b9",
    # Re-pinned (issue #424 PR-3), behaviour-preserving: the runner renderer's column limit is
    # the fortran linter's `LINE_LENGTH_LIMIT` read through the registry (`max_rendered_line()`)
    # where it was the literal `MAX_RENDERED_LINE = 100`; the value is unchanged, so every
    # rendered byte is too, and the tuple gained the `fortran runner column limit` row that
    # digests it. (Measured by diffing `render_tuple()` against origin/main 36a450e3's:
    # `fortran/runner.py` moved and the new row was added, no other row.) The digest the PR-2
    # re-pin shipped with at 37b68bb5:
    "render-8@37b68bb5": "ef7898a0ebc1366ded1727455564e10780d0fe8bc9d324f3cc7201102c9ede54",
    # Re-pinned (issue #424 PR-2), behaviour-preserving: the object-name rule moved from
    # `codegen_bundle._object_name` to the build system's `control_file.object_name` (the row
    # is now the dispatch, `_object_name_rule`), and the control file's basename is read off
    # the same backend by `_write_makefile` / `_write_pure_bundle_artifacts`; the names and
    # the rendered bytes are unchanged. (Measured by diffing `render_tuple()` against
    # origin/main 2e04c2c3's: `make/control_file.py`, `make/__init__.py`, `_write_makefile`,
    # `_write_pure_bundle_artifacts`, `derive_build_graph` moved, `_object_name` became
    # `_object_name_rule`, no other row.) The digest `render-8` shipped with at 2e04c2c3:
    "render-8@2e04c2c3": "8db4b92c9d015a824f61a58ac26f5272411f8c0f00e83e97afb726105c649cb6",
    # render-9 (issue #437): the rendered cuda_cpp runner drops the trailing blanks of each
    # status `checks_compute` returns before it fills the harness check record, so a padded
    # "na  " never reaches the harness writer from a physics node.
    "render-9": "f71a767b4174571ac1b15c38ce4071217429ea73d84bc3645d7d20f4e37c889e",
    # Re-pinned (issue #444), behaviour-preserving: two comments moved: `parallel/mpi/wrapper.py`
    # and `language/fortran/bundle.py` cite `tools/build_runtime.py` instead of
    # `mcp_servers/build_runtime_server.py`; nothing rendered moved. (Measured by diffing the tuple
    # against origin/main ef28faa1's.) The digest `render-9` shipped with at ef28faa1:
    "render-9@ef28faa1": "7d8a56413fd63d105b977996ce8a9db00a347c7caf687d1e6657a44119e956d9",
    # render-10 (issue #512): the rendered Fortran runner over the distributed harness imports
    # eight partition variables per bound array (`sb_<var>_axis<d>` / `_lo<d>` / `_hi<d>` /
    # `_glo<d>`, one group per process-grid dimension) and calls every gather with both slots;
    # its pinned harness interface is `harness_fortran_cpu_mpi@0.2.0`'s. Re-pinned in place
    # (unshipped) by round 1 of the same branch: `tools/host_execution.py` hands a profile's
    # process grid to the launch environment, which renders nothing, and the runner's shift
    # lines are split onto a block `if`. (Measured by diffing `render_tuple()` against
    # origin/main b60c642c's: those two rows.) Re-pinned in place again by the closing-run
    # fix: the runner's ABI comment says a component's model names no harness operation.
    "render-10": "f69756d2dd31d0871a4a8ff94bbf17b68f65a763cceb17c22c09e5e41e7e5eff",
    # Re-pinned (issue #512, PR-4b), behaviour-preserving: `tools/host_execution.py` gains
    # `serial_execution_env` and an execution-shape argument to `launch_shape`; the renderers
    # read `perf_parallelism`, which is unchanged, and render nothing the module moved.
    # (Measured by diffing `render_tuple()` against origin/main 79e90e32's: that row and no
    # other.) The digest `render-10` shipped with at 79e90e32:
    "render-10@79e90e32": "1a8602441c121673af4819425483d766510e6f778121e9439f2ca5aea5b3792d",
    # render-11 (issue #512, PR-4c): the CUDA C++ runner calls the harness's `__block_size`
    # before the first case and stores it in `spec2science::launch_block_size`, which the rendered
    # header now declares for every source of the program; the renderer's pin gains the
    # operation (`harness_cpp_gpu@0.2.0` §5.1). Rows moved: `cuda_cpp/runner.py`,
    # `cuda_cpp/header.py`, and `tools/host_execution.py` (the block size reaches the launch
    # environment; the renderers read `perf_parallelism`, which is unchanged).
    "render-11": "7ba0b330c74f399d05d15a2f1dd60e05a266bcee996e0e6fe9c6cc9b58524c2a",
    # render-12 (issue #512): the single-process Fortran runner passes no thread count to the
    # harness's `__write_perf`, which takes none and writes the count the run's shared-memory
    # runtime gives the program (`harness_fortran_cpu@0.8.0` §3.2), where it used to pass the
    # profile's count; the renderer's pin of that harness carries the seven-argument writer.
    # Rows moved: `fortran/runner.py`, and the docstrings of `tools/host_execution.py`
    # (`perf_parallelism`) and `tools/host_render.py` (`render_runner`).
    "render-12": "686b3a94c52a25ab973da285341b8f6b234c8ff800107087baee948e2d39bf6e",
    # render-13 (issue #582): the judging half of the checks module is retired. Re-pinned (the
    # issue's PR-3), behaviour-preserving: both renderers' pins of their harness drop the two
    # writers and four types `0.9.0` / `0.3.0` no longer publish, and the runner they render, which
    # stopped calling them in PR-H, is byte-identical. The digest `render-13` shipped with at
    # bb06b9ef:
    # Re-pinned again (issue #589, PR-1a), behaviour-preserving: `tools/runner_ir.py` gains the
    # `drive` readers PR-1b's renderers will call, and no renderer calls them yet, so every
    # rendered runner is byte-identical. The digest `render-13` carried at 41026a47:
    "render-13": "475440522ccb133915439cddd932871e2c39319864ea1b92e046474dd4e9f7ff",
    "render-13@41026a47": "8d8f0e6f30346dfb6ff134014e9e533a5d3b3af961edfbb9635a5b2543338295",
    "render-13@bb06b9ef": "f09b4e3e6428b1f3e9282940d3de9396f90d9087cfbefc6c421b21b222989559",
    # render-14 (issue #589, PR-2): both renderers' pins carry the reading operations
    # `harness_fortran_cpu@0.10.0`, `harness_cpp_gpu@0.4.0` and `harness_fortran_cpu_mpi@0.4.0`
    # publish. No rendered runner calls them yet, and `assert_harness_pin` compares only the
    # symbols a runner uses, so a runner rendered from the same IR is byte-identical. A bump,
    # because the harness every runner links against moves with the catalog.
    "render-14": "8a81ae875cf65a18714bd92be8ee3415e80fab113924d6e228916a2c02420e24",
    # render-15 (issue #589, PR-1b): both languages render the driver from the IR's `drive` block
    # (`tools/runner_ir.py`, the two `runner.py`); the checks header goes. Rows out with what they
    # hash: `cuda_cpp/checks_abi.py`, `Conductor._checks_header`. Rows moved, measured against
    # origin/main a55f7390: the two runners and packages, the two `bundle.py`, `runner_ir`,
    # `host_render`, `host_execution`, `fortran/lines.py`, `fortran/signatures.py`,
    # `make/control_file.py`, `ROLE_BUILD_PRECEDENCE`, `_write_runner`, `_write_makefile`,
    # `_render_leaf_makefile_from_graph`.
    # Re-pinned, NOT bumped: the list form's `select case (entry_no)` gains the `case default` the
    # lint gate requires. Only a list-form runner's text changes, and at this pin no list-form
    # node holds a certified output: every certified node keeps its bytes, and no key names two
    # certified texts. On `fortran_cpu`, the only target with `render-15` certificates, the
    # list-form nodes are saturation (its one `render-15` run stopped at this finding) and Kessler
    # (no `render-15` run). The digest `render-15` shipped with at 8dbba52f:
    # Re-pinned for issue #610 PR-B1, NOT bumped: `runner_ir` admits `drive.distribute` and the
    # `block.<axis>.first` binding (both runners spell it `1`) and gains `array_layouts`,
    # `distribute_layouts` and `distribute_plan`, which no render calls yet. Method (taken at
    # 51ae4f81, re-taken at f205d406): the 19 IRs as they stand at 33eaeec8 (the 17 under
    # `data/drive_ir/pr3_evidence/ir/` and the coriolis / shallow_water2d_0.4.7 fixtures) are
    # rendered by each language's `render_runner` for `fortran_cpu` and `cpp_gpu` by a
    # `git archive 33eaeec8` tree, by this tree, and by this tree with this tree's
    # `drive.distribute` added to each IR (the 33eaeec8 tree refuses that key), and every
    # runner's sha256 is equal across the three. The comparison is from the same IR: this
    # tree's flux and euler1 bench IRs render other bytes, because fd895868 flattened their
    # `inputs.grid.*` to `inputs.*`. No certified IR carries `block.*`. The digest `render-15`
    # shipped with at 33eaeec8:
    "render-15": "163c4233eed104015d16a8ac727c6b474b6ed33c94f8b046092b1b2c5ce73d7c",
    "render-15@33eaeec8": "2a0ca8d3d95293acd135a46595f29fe7dcb3852e3fea4ffb7726c4ce4573e543",
    "render-15@8dbba52f": "0e4cb18fd5c9e038c0f0a43e7d146cd4dd14d3efcedb20a683ce8f9da2e68aa7",
    # render-16 (issue #610, PR-B2): a harness that runs the program as several ranks takes the
    # distributed form of the driver (the Fortran `runner.py`; `runner_ir` gains the grid list,
    # the replication table and the per-entry facts it reads), where it was refused. Moved,
    # measured against 84c5ff88: `fortran/runner.py`, `runner_ir.py`, `host_execution.py`. A
    # bump, because a launcher target's render is new. The serial and device renders are
    # byte-identical to 84c5ff88's: the 52 renders of the 17 bench IRs, the two drive fixtures
    # and seven toy IRs, for fortran_cpu and cpp_gpu (sha256, measured). Re-pinned in place once
    # before it shipped (review round 2: the perf cell count is sized per drive entry).
    "render-16": "442f58ba9a64b90a1f39d6ebd7218958d7b7da19f43a46a0856b504f895064b5",
    # render-17 (issue #619, the rename to Spec2Science): the CUDA C++ model header the host
    # renders guards its `View` with `SPEC2SCIENCE_VIEW_DEFINED` (the former name's prefix before).
    # A bump, because rendered bytes move. Rows moved, measured against origin/main 9360d799:
    # `cuda_cpp/header.py` (the guard) and `fortran/bundle.py` (a comment naming
    # `SPEC2SCIENCE_SYNTAX_COMPILERS`). Re-pinned in place once before it shipped (K5 of the same
    # PR): the CUDA C++ header, runner and gates declare and read the namespace `spec2science`
    # (`cuda_cpp/header.py`, `runner.py`, `signatures.py`; `source.py` is no member) — rendered bytes, covered
    # by this same bump. Re-pinned in place again before it shipped (K6 of the same PR): `parallel/mpi/wrapper.py`'s
    # binding canary (a probe program the wrapper check compiles, not a rendered file) is
    # named `spec2science_mpi_binding_canary`. Again in review round 1: an article in a docstring
    # of `cuda_cpp/runner.py` and of `cuda_cpp/signatures.py`.
    "render-17": "131dacb348a66b80f47ebe5e2cbd9965548eac550e75c815dbdcce87d82ac21c",
    # render-18 (issue #613): in a list-form `drive.step`, each entry's driver-written set is
    # computed from the `calls` and `record` states of its own procedures, where an entry listed
    # after such an entry also zeroed that entry's, so a state the gate's per-case classes require
    # from the case file was allocated and zeroed instead. So, of the nodes `render-17` rendered,
    # this part moves bytes exactly where
    # some entry is listed after an entry whose procedures write a state by `calls` or `record`
    # and does not write that state itself (by its own procedures, its `init`'s outputs or a
    # logical `out`); a node whose only such entry is listed last renders the same bytes. Where
    # such a state is an array whose extent names no rank-0 dummy of the later entry, `render-17`
    # could not zero it and refused the node, which renders now (review round 3). Under
    # a predicate that judges `final.*` against `initial.*` the old text could certify a wrong
    # kernel (its `initial/` capture held the zeros). A bump, because rendered bytes move. Re-pinned in place twice before it
    # shipped, in the same PR. First: a host-rendered procedure's name is numbered over the plan
    # (two entries binding one each both took `driver_rhs_1`, and neither language's driver
    # compiled), and the Fortran procedure module's `public` statement is continued through
    # `_wrap`, which continues a `public ::` statement longer than its 88-character width (an
    # export list longer than 78), in either drive form: a statement of 89 to 97 characters
    # rendered one line before and renders two now (a mapping-form node whose two procedures'
    # dummy names are 31 characters long: one line of 94 columns before), and one of 98 or more
    # made a line of 100 columns or more, which the render refused (seven procedures: 108).
    # Second,
    # behaviour-preserving: the `DriverPlan.record_states` comment (review round 1). Moved:
    # `runner_ir.py`, `fortran/runner.py`. Census against a `git archive 4eb23e7f` tree: of 89 renders (the 17
    # bench IRs and two drive fixtures for fortran_cpu, cpp_gpu and fortran_cpu_mpi; the seven
    # toy IRs for fortran_cpu and cpp_gpu; the five MPI fixtures and `lst_ir` with its entries
    # reversed for the three targets) exactly the three reversed `lst_ir` renders differ; the
    # 105 renders of the 35 drive-carrying IRs under `workspace/ir/` and `releases/` of the
    # operator's checkout are byte-identical; none raises. Re-pinned after it shipped,
    # behaviour-preserving: `fortran/runner.py::_wrap` searches a continuation's cut after its
    # two-blank indent. Where the old search found a blank at index 2 or later the new one finds
    # the same blank; where it found only the indent's blank at index 1 the old loop never
    # returned (a render that hung, found by issue #613's review round 3; the `TODO.md` item that
    # recorded it is removed by the commit that re-pins), and the new one leaves the remainder
    # whole, which the column check refuses from 100 columns. So every render that returned
    # before returns the same bytes. Re-pinned again, and no driver that compiled before changes:
    # the Fortran renderer names a host-rendered procedure `driver_<n>` where the plan's
    # `driver_<dummy>_<n>` is past the language's 63 characters (a dummy of 55 characters or more
    # for n of 1 to 9, 54 for 10 to 99); a name that fits is unchanged (`ProcedurePlan.number`).
    # The cuda_cpp renderer is unchanged. On a node with one procedure, from 55 to 72 the old runner rendered and did not
    # compile (a dummy of 64 or more is not a legal name either, so its own model does not
    # compile now); from 73 the old render was refused at 100 columns and the new one renders.
    # No such runner ever compiled, so no certified driver changes. Census against `8bd76fb1`:
    # the 105 renders of the 35 drive-carrying IRs under `workspace/ir/` and `releases/` of the
    # operator's checkout and the 57 of the 19 under `tools/tests/data/`, each for fortran_cpu,
    # fortran_cpu_mpi and cpp_gpu, are byte-identical; none raises.
    "render-18": "dabba79c328665766932a222e9be736080d97ab9abc2ccd06a2373ca641405cf",
    # render-19 (issue #632, system tier Part 2 P1): a loop node's driver reads the host-owned
    # `restart.step` after `init`, and on a continuation case its restart variables, and starts its
    # step count, time and series there; perf counts the steps this process ran. The control
    # file's `CASES ?=` default lists the base cases (`Conductor.read_base_case_ids`, a member).
    "render-19": "25d4f625ec8f39ab1d3df26ce44666785e6c801846c18134be12b7d1c0b9b7cb",
    # render-20: every control file declares LIBINC/LIBS and the flag string references $(LIBINC) (issue #644 P1).
    # Issue #644 Part 3 P3 re-pinned render-20 in place (the `test` recipe's directories are the capture store's, handed to the renderer (`capture_dirs`); the rendered bytes are unchanged).
    # The digest main b3282e9b shipped is kept, so a revert under this version collides.
    "render-20@b3282e9b": "9beddb37541b9193256787b04d308b31a230aebb066edc8b9add7fe605ca0665",
    "render-20": "4edbfa8ac1b3d99c893a3b1e8250ffde561a41dfcf0f03171337c1a33c95dcfa",
    # The digest `render-18` had at 8bd76fb1:
    "render-18@8bd76fb1": "b83f9db74f47769e30434c52f5fa4a7e56e36845b9fafd0fab51e4f6c6ea3a49",
    # The digest `render-18` shipped with at d6554bd7:
    "render-18@d6554bd7": "5a2efead32d294df963d93fa69916039346c1b2d448cc83e53fd7122f4f2ebbe",
    # Re-pinned (issue #574), behaviour-preserving: a generate key binds no source any more, so
    # the docstrings and refusal texts of `_write_dependency_headers` and `_copy_bound_file` say
    # the attempt bound it, and a language's dependency-operations header no longer calls the source
    # the one Build will compile, which a reused Generate makes false; that text is not what the
    # phase renders, and what is staged and copied is byte-identical. The digest `render-12`
    # shipped with at ee8eceb4:
    "render-12@ee8eceb4": "94410f59920cefbca0b06b643d6ac76bd8b3d9a12ec7f9422b16cffac919aed3",
    # Re-pinned (issue #534 PR-3), behaviour-preserving: `_write_interface_header` writes what
    # the new `_interface_header_text` renders (joins the tuple), so a `workshop leaf`'s tree is
    # seeded with the header the gates read; the header written is byte-identical. The digest
    # `render-12` shipped with at 4f35f054:
    "render-12@4f35f054": "9bafc15cbd642af8b5ac4ba07f1dc7efdf574978408a3e52338373913f21123f",
    # Re-pinned (issue #534 PR-1), behaviour-preserving: `_render_pure_makefile_from_graph`
    # reads the renderer and its host-owned arguments from `_control_file_render_inputs`
    # (joins the tuple), so a `workshop leaf`'s wrapper binds the same ones; the control file
    # rendered from a graph is byte-identical. (Measured by diffing `render_tuple()` against
    # origin/main ad0393fd's: that row moved and one row was added.) The digest `render-12`
    # shipped with at ad0393fd:
    "render-12@ad0393fd": "67911b82b871d27a4b45aeaf8679f736cdd7aebf115970e5a43378cfafd33e90",
    # Re-pinned (issue #469), behaviour-preserving: `make/control_file.py` gains
    # `CONTROL_FILE_BASENAMES`, the names `make` reads without `-f`, which `codegen_bundle`
    # derives its reserved bundle basenames from; nothing it renders moved. (Measured by diffing
    # `render_tuple()` against origin/main cb3da418's: that row and no other.) The digest
    # `render-9` shipped with at cb3da418:
    "render-9@cb3da418": "085095e71a92c9d5aa5fafd4e5ebdd7830af76f05d0908f5fca4909f6d1458ad",
    # Re-pinned (issue #469, PR-3), behaviour-preserving: both languages' `bundle.py` gain
    # `identifier_key` (Fortran folds, CUDA C++ does not), and `derive_build_graph` compares a
    # bundle module against a staged dependency's under the target language's key instead of a
    # fold. For Fortran the key IS the fold; for CUDA C++ the one change is that a bundle module
    # differing from a staged `<spec_id>_model` only in case is no longer refused — a refusal
    # becoming an acceptance, so no output a passing run rendered moves. (Measured by diffing
    # `render_tuple()` against origin/main c2b012e9's: those three rows and no other.) The
    # digest `render-9` shipped with at c2b012e9:
    "render-9@c2b012e9": "a175345a2eb32c20da23c8a45bc0b3ad9309273438839825d14005b4915d99ff",
    # Re-pinned (issue #469, PR-4), behaviour-preserving: both languages' `bundle.py` gain
    # `SPEC_ID_MAX` (the derivation the runners carried), and both `runner.py` read it as
    # `MAX_SPEC_ID_LEN` — 55 and 1016 at both revisions, so no runner renders differently.
    # (Measured by diffing `render_tuple()` against origin/main 84cd9a41's: those four rows and
    # no other.) The digest `render-9` shipped with at 84cd9a41:
    "render-9@84cd9a41": "01e4d562a59c46173661817abb4800a6351365b94cdca6c4e9e5a579ca93a13c",
    # Re-pinned (issue #469, PR-5), behaviour-preserving: three Fortran backend comments
    # (`bundle.py`, `lines.py`, `signatures.py`) cite issue #469 instead of the `TODO.md` item it
    # closed, and the package docstring (`__init__.py`) cites the registry's `backend_provides`
    # instead of a `BACKEND_BOUNDARY.md` statement about still-inlined capabilities; no code moved.
    # Re-pinned in place during the review loop (not shipped). (Measured by diffing
    # `render_tuple()` against origin/main 3502ee67's: those four rows and no other.) The digest
    # `render-9` shipped with at 3502ee67:
    "render-9@3502ee67": "787bc235e2831b2311e8e34b2844adf34dc91b0d93c79eb0cb079726abaaadb0",
    # Re-pinned (issue #501), and NOT bumped, on this reasoning: `lines.py`'s mask writes a BOZ
    # literal as zeros of its length where it blanked its contents, so a source carrying one is
    # read rather than refused. The mask's output differs only on a text that carries a BOZ; no
    # certified source carries one, and a refused Generate wrote no `source_meta.json`, so
    # `_stage_meta_candidates` never offers it as a stored output (the five refused stages hold
    # none); no rendered byte with a stored key moves. `signatures.py` gains a comment. (Measured by diffing `render_tuple()`
    # against origin/main 0b070284's: those two rows and no other.) The digest `render-9`
    # shipped with at 0b070284:
    "render-9@0b070284": "9eb1dcaf07f462a7016968eca34aa98619bb41788157f659a25a8a0bde0fae09",
    # Re-pinned (issue #504), behaviour-preserving for this transformation: `signatures.py`'s
    # `generated_source_violations` — a Generate.static gate, not a renderer — reads §5.1
    # prototypes from the structure front end instead of the stanza splitter, and
    # `parse_interface_stanzas` reports a line it cannot place instead of skipping it — which no
    # host-rendered text carries (`test_every_in_tree_section51_renders`,
    # `test_every_harness_pin_the_runner_renders_against_splits_clean`), so no `render_*` output
    # and no harness-pin answer moves. Re-pinned in place during the review loop. (Measured by diffing `render_tuple()` against origin/main 3ff3f789's: that
    # row and no other.) The digest `render-9` shipped with at 3ff3f789:
    "render-9@3ff3f789": "8567602b0caba3a16668cbfae6362a97435c697645fc03b98071c883deea806d",
    # Re-pinned (issue #534 PR-J4-d), behaviour-preserving: renames only. Two members are
    # renamed (`_render_pure_makefile_from_graph` -> `_render_leaf_makefile_from_graph`,
    # `_write_pure_bundle_artifacts` -> `_write_leaf_bundle_artifacts`), `_write_runner` and
    # `_control_file_render_inputs` call renamed methods, and `fortran/lines.py`'s docstring
    # names `tools/leaf_contract.py` (was `tools/pure_leaf.py`). Each moved method's source
    # maps back to origin/main's byte for byte under the PR's reverse rename map. (Measured by
    # diffing `render_tuple()` against origin/main c38a3d8b's: those rows and no other.) The
    # digest `render-12` shipped with at c38a3d8b:
    "render-12@c38a3d8b": "e67d6b26885115087847d3cb1ae58e95657a261335fc00e35716c51dcb0c5d2d",
    # render-21 (issue #644 P4a): the driver renderers write through the harness's capture interface (no file name, no token), and every node's run gets the capture store's directories.
    "render-21": "a9f04a6520758140ac05f95e783e1454f30c7c3b07b6c6de7b37db579eaf20d4",
    # render-22 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    # render-22 re-pinned in place by issue #644 P5a: the slice gains the netcdf output format's
    # records (no target selects it), and no json-target node's bytes move.
    "render-22@ed14bd25": "8af4b980ada187e30a4df39e27f8a19160da92108cb07fd24371fb0a60d324d2",
    # render-22 re-pinned in place again by issue #644 P5b: `fortran/runner.py` gains the
    # `netcdf` harness's pin (`_HARNESS_PINS`), which only a node built for a target naming that
    # harness renders against, and the `netcdf` store (a member) refuses a record dimension that
    # is not unlimited and a negative or out-of-order step; a json-target node's rendered bytes
    # do not move (a round-1 reviewer rendered 1252 runners
    # of the workspace's IRs over the json and MPI harnesses at 66d77304 and 58b6963a: equal). The digest
    # `render-22` shipped with at 66d77304:
    "render-22@66d77304": "8e9be2c2d7695586278f02ff0a1c01d8c443f7057182cf70cfa03da292b67522",
    # render-22 re-pinned in place by issue #643 PR-1, behaviour-preserving: `_write_makefile`
    # loses an early return reached only for a toolchain without `control_file`, which the launch
    # gate (`target_profile.toolchain_servable_reasons`) refuses before any phase, and
    # `_control_file_module` / `_control_file_rules` stop renaming the registry's own exception;
    # a servable node's rendered control file and runner do not move. (Measured by diffing
    # `render_tuple()` against main 31dfcbf1's: those three rows and no other; review rounds 1
    # to 3 then corrected `_write_makefile`'s docstring.) The digest
    # `render-22` shipped with at 31dfcbf1:
    "render-22@31dfcbf1": "24e8b24edcacb42c932c25e944822abdee12db048bda707c926bc001a2191094",
    # render-22 re-pinned in place by issue #643 PR-4, behaviour-preserving:
    # `_write_leaf_bundle_artifacts` loses its skip of a non-object `files[]` entry, an empty
    # `logical_path` or a non-string `content`, and its refusal of a path resolving outside
    # `src/`. Its one caller runs after the producer's acceptance (`validate_bundle`'s
    # `_files_schema_violations` and `logical_path_violations`), which refuses each of those
    # shapes, so every bundle a leaf could have certified writes the same files. (Measured by
    # diffing `render_tuple()` against main cfde9a2e's: that row and no other.) The digest
    # `render-22` shipped with at cfde9a2e:
    "render-22@cfde9a2e": "bf48dafee8de7bd5f9068f80d7d175d39bed916e5c8a4140d9785b5734abdf8c",
    # render-22 re-pinned in place by issue #643 PR-5, behaviour-preserving:
    # `_interface_header_text` loses its rewrap of the renderer's `ValueError` as
    # `interface_header_unrenderable` (WC2-70); the §5.1 published-surface pin at Compile refuses
    # such an IR first, and the header text of every renderable IR is unchanged. (Measured by
    # diffing `render_tuple()` against main ed5b95e2's: that row and no other.) The digest
    # `render-22` shipped with at ed5b95e2:
    "render-22@ed5b95e2": "4c38f647a74aaf2fca89b29a433f15f9ab43ea3d4877e28f6e874fd7a6b16936",
    # render-22 re-pinned in place by issue #643 PR-6, comment-only: `tools/runner_ir.py`'s
    # comments on `HARNESS_RESERVED_SNAPSHOT_KEYS` and `PROCEDURE_FUNCTIONS` say
    # `primary_evidence` imports them (U35 deleted its copies), and
    # `tools/backends/language/fortran/bundle.py` drops the post_generate syntax certification
    # the B-1 rows removed from `MANDATORY_SYNTAX_COMPILER`'s comment. (Measured by diffing
    # `render_tuple()` against main efbf8454's: those two rows and no other.) The digest
    # `render-22` shipped with at efbf8454:
    "render-22@efbf8454": "f2f0743a57a193a72c37f1f247cd75adb999a9d86d7367629d302213d12fe3e6",
    # render-22 re-pinned in place by issue #674, behaviour-preserving:
    # `tools/backends/build_system/make/control_file.py` loses `QUALITY_CHECK_PRESETS` (each
    # preset's target, which the deleted validator reader required the control file to declare)
    # and `targets()` (the Makefile target reader that check once used); no non-test code read
    # either, and no rendered control file changes. (Measured by diffing `render_tuple()` against
    # main 8adea1c4's: that row and no other.) The digest
    # `render-22` shipped with at 8adea1c4:
    "render-22@8adea1c4": "6d0a0b63e7fe4d33bd54891b80abd16841e7af1d8d73a59b2fb1696dd8fb9df4",
    # render-22 re-pinned in place by issue #690 PR-2, behaviour-preserving: the language backends
    # write their harness interface blocks under a placeholder substituted with the harness's own
    # `<spec_id>__` names, and select the block by the capability tokens the target implies
    # (`harness_provides`, a new required keyword of the four `tools/host_render.py` functions
    # that take a harness, which `Conductor._write_runner` passes) instead of by a table of sample
    # harness ids; `__real_token` leaves the blocks. No renderer path reads a block (the pin and
    # `harness_block_drift` do), and the driver's form still follows the process model: each of
    # the 28 runners rendered from a certified IR equals the stored one, and the 84 renders of
    # every catalogued node over the four targets have the digests they had at main. (Measured by
    # diffing `render_tuple()` against main 05e839e3's: those four rows and no other.) The digest
    # `render-22` shipped with at 05e839e3:
    "render-22@05e839e3": "422e604a67722e068a2d0f17ef53a2dd0654e9217356517327171744d87d712f",
    # render-22 re-pinned in place by issue #700 PR-1, behaviour-preserving for every existing
    # target: `tools/host_execution.py` asks each member of a `parallel.backend` that combines
    # several models (`mpi+openmp`), and the Fortran control file's `-fopenmp` follows membership
    # of `openmp` in the value instead of equality, which is the same answer for a one-member
    # value. No checked-in profile names a combination, so no render of a certified node moves.
    # (Measured by diffing `render_tuple()` against main 8d4419a9's: those two rows and no other.)
    # The digest `render-22` shipped with at 8d4419a9:
    "render-22@8d4419a9": "f629096e659a94cf4898c68bc90f8ddd9e453dfc3bfa947c9239d78ae3b5a866",
    # render-22 re-pinned in place by issue #700 PR-2, behaviour-preserving for every target that
    # holds a certified render: the Fortran distributed form's perf writer takes no thread count
    # (`fortran/runner.py`: one writer stanza; `_threads` and the driver's argument deleted),
    # which only a consumer of a `distributed_state` harness renders, and none holds a certified
    # Generate; `tools/host_execution.py` hands the thread count to the member that declares
    # `RUNS_THREADS` and one to every other, the same environment for every one-member value.
    # (Measured by diffing `render_tuple()` against main ee52b1d8's: those two rows and no other;
    # the 28 certified host-rendered runners render byte-identically.)
    # The digest `render-22` shipped with at ee52b1d8:
    "render-22@ee52b1d8": "dbb6ee61f0b95899ed5206b6db3dc15bb8f7f764a8ee5cf6fcf95d71b44fe511",
    # render-22 re-pinned in place by issue #700 PR-3 (issue #337): `tools/host_execution.py` no
    # longer refuses a launcher target at a remote site in `launch_shape` and its docstrings say
    # so; every launch the seam composed before is composed the same. (Measured by diffing
    # `render_tuple()` against main 7e2dcde0's: that row and no other.) V-a: every (target, node,
    # step) selection of the operator's tree is byte-identical before and after (500 rows); V-h:
    # the Build and Validate.execute requests of a target without a launcher at a remote site,
    # none and slurm, render the same job script and `request_sha256`.
    # Within PR-3 the digest moved once more, for `host_execution.py`'s docstring (review 1);
    # the evidence above was re-taken at the branch head.
    # The digest `render-22` shipped with at 7e2dcde0:
    "render-22@7e2dcde0": "738169315b6c7d8ec4886ee5d42454e5660839003c6b01ae6f8082bd84a37a4f",
    # The digest `render-22` shipped with at d476c7b8:
    "render-22@d476c7b8": "5c4d72f947cbb00dfa60257547c3e582ef02f7bbca2d4dd2c7c5d73eb59ae1f2",
    # render-22 re-pinned in place by issue #713 F-1: the Fortran backend's distributed-state
    # block gains `exchange_halo_r3` and `PHYSICS_CALLABLE_DISTRIBUTED_OPS` lists it
    # (`fortran/runner.py`). No rendered byte depends on the block's text; the pin compares it
    # with a certified harness, and the `use` list a physics source may name grows by one.
    # (V-b, measured before the commit: the 349 (IR, target) pairs — 81 IR files of the
    # sample's and the SCALE Project's `workspace/ir/`, on each target of their Project — that
    # render a runner on main render the same text on this branch.) Within F-1 the digest moved once more, for a comment of `runner.py`
    # (review round 2).
    "render-22": "4f2fb9fe170d9f7f8e2e1d01cdc2357c0aa7d7433d2e0f5269d36d77bac5b0df",
    # render-23 (issue #724 PR-3, 2026-11-26): `tools/capture_store.py`'s module docstring stops naming the judge's excerpt among the capture
    # store's readers, the judge having been deleted in PR-2. Comment-only; bumped rather than
    # re-pinned because PR-3 re-derives every row from `Generate` anyway (decision recorded in
    # the plan's PR-3), so the version string costs no run.
    # (`render_tuple()` against main 4b5e9ca1's: the `capture store: tools/capture_store.py` row
    # and no other.)
    # The digest `render-23` shipped with at 13af67c8:
    "render-23@13af67c8": "b7e4746adec1f30b4e071085d9d3e4ffee4752c9e6fda7fb9d0a4d727e280d7e",
    # render-23 re-pinned in place by issue #769 (lint left `Generate.gate`): the Fortran
    # signature gate refuses an unrestricted `use` (lint rule C121 held it), comments that named
    # lint as a holder are reworded, and the runner's column limit is its own constant
    # (`MAX_RENDERED_LINE`, the value 100 the linter package answered). No rendered byte moves.
    # The digest `render-23` shipped with at df6f864f:
    "render-23@df6f864f": "cd383af08576ceaf543e26d846f66d5daee70400ffba609164f643fcf6e47e21",
    # render-23 re-pinned in place by issue #775: the Fortran signature gate judges a source both
    # as written and with each `!$` line as code, and refuses a `!$&` line (`fortran/signatures.py`;
    # the renderer does not call the gate). No rendered byte moves (`render_tuple()` against main df6f864f's: the
    # `signatures.py` row and no other; the 47 runners `test_fortran_runner`'s evidence IRs and
    # MPI fixtures render are byte-identical).
    # The digest `render-23` shipped with at c19c0673:
    "render-23@c19c0673": "998e3b7814cbd37b545db3a21e8aeaea88fa6fc9f87418556eb164005b96cdc4",
    # render-23 re-pinned in place by issue #782: the `cuda_cpp` gates read the compiler's
    # preprocessed view of each leaf source. `control_file.py` factors the build's flags into
    # `compile_flags`, which `flags()` joins as before and the view's argv reuses;
    # `signatures.py` reads the model's text from the `views` mapping. No rendered byte moves
    # (`render_tuple()` against main c19c0673's: the `control_file.py` and `signatures.py` rows
    # and no other).
    # The digest `render-23` shipped with at f67159de:
    "render-23@f67159de": "e37f63785972d7c5175aa6e2ccedb6d8d6daed8472bca718c5cc306307f619b0",
    # render-23 re-pinned in place by issue #788 §2 PR-0: the `cuda_cpp` driver allocates an
    # array it zeroes (`zero_arrays`) at an extent floored at 0, as `allocate` gives the Fortran
    # one, for a case only `xfail` tests target whose extent evaluates below 0, which Compile
    # refused before this change. The rendered bytes move only for a driver with such an array:
    # of the 217 `cpp_gpu` runners under the two Projects' `workspace/pipelines/`, the only ones
    # that allocate one (`.assign(`) are the harness runners the leaf writes, which the host
    # does not render, so no certified rendered runner moves and no key names two of them.
    # The digest `render-23` shipped with at 5afbb6c5:
    "render-23@5afbb6c5": "62f9600e4e68fdb23c887fa3415c950608c201fbaaa5bf8aa950dc6ca6cae0de",
    # render-23 re-pinned in place by issue #788 §2 PR-2: `Conductor._write_runner` is split
    # into the render (`_runner_text(refs, ir)`, a new row) and the write, so a private suite's
    # scoring renders the runner from the IR its cases are added to. The render's statements
    # are unchanged and `_write_runner` hands it the IR it read before, so no rendered byte
    # moves (`render_tuple()` against main 5afbb6c5's: the `_write_runner` row and the new
    # `_runner_text` row and no other).
    # render-23 re-pinned in place by issue #816 (W-1): a phase's new name in comments, docstrings
    # and a message; what the transformation produces is the same. The digest at 20ab94c0:
    "render-23@20ab94c0": "e0fd6577c0030c46899a7c5b1406993b8becf8d9a39142ae416a31e4a6d54e2d",
    # render-23 re-pinned in place by issue #816 (W-2b): the driver and the control file are written
    # by Build, the IR-shaped control-file writer is deleted, and the bundle-derived one loses a
    # comment line; no driver byte moves. The digest at f7576d7b:
    "render-23@f7576d7b": "f7fa4a518ac9cfd836e1d43e6da424499495efd33a34dac0bda97e1511111b0c",
    "render-23": "51f4eade23f4ab402a9db6d2d60f19a7e10cdbf14d3e1d652f1cde8344daee2c",
    # render-24 (issue #816, W-2c): the control file gains the `objects` target (every compile
    # unit's object, nothing linked) a default-shape generator's `compile` builds, so the file
    # Build writes is another; the node's interface header is rendered from `interface.yaml`,
    # whose `public_api` is the IR's. Re-pinned in place during the review loop (not shipped):
    # `render_from_graph` takes `library_values`, the library variables' defaults, which only
    # a default-shape generator's control file is handed; the file Build writes is unchanged
    # (round 2, Cluster 2).
    "render-24": "135a81bb9e1f2ed75e8a2371c1e854bdcee9e79247e0cd88fb670047e909bff2",
    # render-25 (issue #816): the driver's usage text calls the positional argument `<path>`, not
    # `<spec>`: no file need be there.
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "render-25@57d86e80": "9e30f18ddd819b0012749b0531ad60b3d0c9e5224156e8a639ad039fd9b1f898",
    # Re-pinned in place (issue #865 Part 5 PR-1): `host_execution.launch_shape` takes
    # `device_trace`, default True, the behaviour every caller of the phase had; only the
    # operator's `run_configuration` passes False. The rest is docstrings (citations of
    # functions no longer in the tree, in `host_execution` and `checked_build`). Nothing the phase
    # produces moves. The digest at fdb94237:
    "render-25@fdb94237": "aac62cf84873284e54d0cd747e6b4d91a26da471fd89ba308d352e48e4ec9417",
    # render-25 re-pinned in place by issue #921: a docstring of `host_execution` names the
    # second launch made without the device trace. The digest at 8f93dea3:
    "render-25@8f93dea3": "f224fe71bdffde03ebd70e76feed822b3374487c926324a88fbd6359beb7141b",
    "render-25": "6fe1dfe9fdfe9524c16f3e872fbe6baabdd640663687ce666386a16f1ed148aa",
}
PINNED_BUILD: dict[str, str] = {
    # Re-pinned (issue #284, R4-a PR-2), behaviour-preserving for this transformation:
    # `_build_inproc` reads the language / build system off the target profile (the same
    # values the bridge gate holds the IR to) and records the target's toolchain identity with
    # its `target_id` on `binary_meta.json`, a record the certification does not hash; the
    # compile invocation and the binary it produces are unchanged. The build KEY moves anyway —
    # its `toolchain` input gained `target_id`.
    # Re-pinned (issue #284, R4-a PR-3), behaviour-preserving for this transformation:
    # `_build_inproc`'s `dependency_check` block on `binary_meta.json` lists the target's harness
    # beside the IR's direct dependencies (the harness left deps.yaml and the IR), a record the
    # certification does not hash; the staged closure it compiles was already the pipeline
    # closure, so the compile invocation and the binary are unchanged.
    # Re-pinned (issue #289, R4-b PR-2), behaviour-preserving for this transformation: the
    # staged dependency's file name and the build graph's staged source come from the target
    # language's `bundle_facts.model_basename` (the module joins the tuple) — for `fortran` the
    # same `<spec_id>_model.f90` byte for byte, so the compile invocation and the binary are
    # unchanged.
    # Re-pinned (issue #289, R4-b PR-3), behaviour-preserving for this transformation: the
    # build-failure classification moved into the `make` backend (`failure.py` joins the tuple,
    # its patterns and categories unchanged), and `_build_inproc` asks the registry's
    # `build_execute` where it compared the build system against `make` — the same answer for
    # every profile the launch gate admits. Re-pinned again in that PR's round 2: the tuple
    # gained `Conductor._classify_build_failure_category`, and in round 3 the rest of the dispatch
    # into `failure.py` (the attribute row, the make package `__init__` and `control_file.py`).
    # Re-pinned (issue #289, R4-b PR-4), comment only: `_build_inproc`'s note on the recorded
    # `compiler_version` now says it is the first VERSIONED line of `--version` (the server's
    # probe changed; for a compiler that prints its version first, the value is the same line).
    # Re-pinned (issue #289, R4-b PR-6), behaviour-preserving for every certified output:
    # `_stage_dependency_sources` also stages a closure member's interface header when its
    # binding carries one, which only a language declaring `interface_header` binds (`cuda_cpp`;
    # the Fortran binding is unchanged, so its staging is too), and the sha-checked copy moved
    # into `_copy_bound_file` (joins the tuple). The one certified `cuda_cpp` build — the
    # harness — has no closure to stage.
    # Re-pinned (issue #316, R4-c PR-1), behaviour-preserving: a comment in `_build_inproc`
    # (what `binary_meta.json#compiler` records under a compiler wrapper). The build's command
    # and its toolchain identity for every existing target are unchanged.
    # Re-pinned (issue #333, PR-1), behaviour-preserving: `tool_compile_project` reads its two
    # defaults from `COMPILE_PROJECT_TIMEOUT_SEC` and `default_build_jobs()` (the same 1800 s and
    # half the CPUs), and calls the argv table by its public name `build_command`, so a build at
    # a remote site can be handed the same values. (Measured by diffing `build_tuple()` against
    # origin/main 0f768622's: that row and no other.) And within PR-1's review (round 1): the
    # tuple gained `build_command` and the two defaults, which the move had taken out of the
    # digested body; their values are 0f768622's. The digest `build-1` shipped with at
    # 0f768622 is kept below.
    "build-1": "ae9423b40b3419e3e29535674b0b267508ed968655d5331a52d03581013f3f85",
    "build-1@0f768622": "d279606d469db72dddc11a02b957405774124a4b71cf7cf44f130ea8240fb417",
    # build-2 (issue #333 PR-2): the binary is built at the execution site the target maps to —
    # in-process here, or as one job at a remote site whose collected binary is the node's —
    # and `binary_meta.json` records `environment` (`platform`, `build_site`, and the compiler
    # version as the building machine answered). A bump: every certified build-1 record lacks
    # `environment`, which `Validate.execute` now requires. The tuple gained the remote
    # executor, the launch seam, the site record and the version argv.
    "build-2": "61588a8db04430e9ce9bc4195f986f98883972bc65abb5a7761ec76b4712e8fc",
    # Re-pinned (issue #574), behaviour-preserving: `_copy_bound_file`'s docstring and refusal
    # text, as under `render-12@ee8eceb4`. The digest `build-2` shipped with at ee8eceb4:
    "build-2@ee8eceb4": "4d085fa1c7bd2e28c816e442b0cb3eee5b1decd3546fa199270535e6b3bc94ca",
    # Re-pinned, behaviour-preserving: the `tools/remote_execution.py` docstring states the
    # loader's two exit codes as measured, no longer that a launch prefix replaces the 127.
    # (Measured by diffing `build_tuple()` against fb25d422's: that row and no other.) The digest
    # `build-2` shipped with at fb25d422:
    "build-2@fb25d422": "f07a084a7dbf701cbbf95d74bb9a30ccf793726a397410a030e959f115b7fda4",
    # Re-pinned (issue #512, PR-4b), behaviour-preserving: `tools/host_execution.py` gains
    # `serial_execution_env` and an execution-shape argument to `launch_shape`, whose default is
    # the certified shape — the one the build's backstop call asks for, with the argv prefix,
    # environment and refusals it had. (Measured by diffing `build_tuple()` against origin/main
    # 79e90e32's: that row and no other.) The digest `build-2` shipped with at 79e90e32:
    "build-2@79e90e32": "e2559263012048780bff1a791db971827b07bacf974ae55c55eeb9a945bcd92f",
    # Re-pinned by issue #333 PR-3: two members moved. `tools/remote_execution.py` no longer
    # checks the site's C library in the job script (a binary is built at the site that runs
    # it), checks the machine only against a `JobRequest.machine` the caller names (a build
    # names none), and its launch probe ends with a line saying it ran to its end;
    # `tools/host_execution.py` changes a docstring and a refusal message. A build job that runs
    # records what it recorded before. (Measured by diffing `build_tuple()` against origin/main
    # a88dcc14's: those two rows and no other.) The digest `build-2` shipped with at a88dcc14:
    "build-2@a88dcc14": "247f04e220377a25f137a4cc70edea100ad2cef1e96abad186a0a12add31eaab",
    # Re-pinned by a site's `setup` lines: `tools/remote_execution.py` runs them first in the
    # job script and in the launch probe, and `tools/host_execution.py` changes a docstring. A
    # site without `setup` renders a byte-identical job script, so a build job there records
    # what it recorded before; one with it runs its build in the environment the operator
    # named, whose compiler version the job reads as before. (Measured by diffing
    # `build_tuple()` against origin/main f317c42f's: those two rows and no other.) The digest `build-2` shipped with at f317c42f:
    "build-2@f317c42f": "4bc9c88fe47769f34d62c2fff119fd35e5b9c1f7c55127681f828723c29bced5",
    # Re-pinned by issue #368: one member moved, `make/control_file.py`, whose `test:` recipe
    # (render-6's re-pin) Build never runs — it makes `all`. (Measured by diffing `build_tuple()`
    # against origin/main 6add2b17's: that row and no other.) The digest `build-2` shipped with
    # at 6add2b17:
    "build-2@6add2b17": "df6a89f5d73fccd79faf1909db6a184ba70d985df2f725ca8ec422a92395b580",
    # Re-pinned (issue #422), behaviour-preserving: the server import preamble of
    # `Conductor._build_inproc` calls `orchestration_runtime._build_runtime_server_module()`
    # instead of putting `<repo_root>/mcp_servers` on `sys.path`, so the server is resolved
    # from the checkout's code location; the names imported and the build they run are
    # unchanged. (Measured by diffing `build_tuple()` against origin/main 72fdbd56's: that row
    # and no other.) The digest `build-2` shipped with at 72fdbd56:
    "build-2@72fdbd56": "cef34f457ad57adbd5edbca28e5f860f30a893eac860873500a4d5120eebc683",
    # Re-pinned (issue #424), behaviour-preserving: `Conductor._build_inproc` hands
    # `_extract_failure_source_refs` the node language's `syntax_promotions.STAGED_SUFFIXES`
    # instead of a literal suffix list. Only a FAILED build's `failure_source_refs` changes
    # (`p_model.cu` is no longer recorded as `src/p_model.c`), and a failed record is never
    # reused; a passing build's invocation and binary are unchanged (round 2 of that PR also
    # rewords the call-site comment, which moves the same row). (Measured by diffing
    # `build_tuple()` against origin/main 3b1e8f73's: that row and no other.) The digest
    # `build-2` shipped with at 3b1e8f73:
    "build-2@3b1e8f73": "0ab2630ed277636003d05abd78ec03e8997eea696b639cbecbd5fd46b3d0060c",
    # Re-pinned (issue #424 PR-2), behaviour-preserving: what driving make means — the
    # OBJDIR / BINDIR / BIN overrides, the `make -j<n>` argv, the binary-missing record — moved
    # from `_build_inproc` and `build_command` into `make/execute.py` (`build_execute`); the
    # argv a build runs and the record it writes are unchanged. The tuple gained the module,
    # its attribute row and the two dispatches (`_require_build_execute`,
    # `_build_execute_module`), which carry what the moved literals carried. (Measured by
    # diffing `build_tuple()` against origin/main 2e04c2c3's: `build_command`, `_build_inproc`,
    # `_stage_dependency_sources` (prose), `derive_build_graph`, `make/__init__.py`,
    # `make/control_file.py` moved, four rows added, no other row.) The digest `build-2`
    # shipped with at 2e04c2c3:
    "build-2@2e04c2c3": "044347847c6a7b86593fc9622284ec137eb65ee4face4441c1a891f183106f70",
    # Re-pinned (issue #444), behaviour-preserving: the library moved to `tools/build_runtime.py`
    # (row labels renamed `build_runtime.*`); `_build_inproc` imports it as `from
    # tools.build_runtime import` and stops passing the unread `repo_root` key;
    # `tool_compile_project` drops the retired-argument refusal (no caller sends one); the rest is
    # docstrings (`build_command` among them), comments, and `remote_execution` calling the library
    # through a module import instead of a `sys.path` loader. The build command and the `command_log.jsonl` entry
    # are byte-identical (measured on a make project at both revisions, timing fields aside).
    # (Measured by diffing the tuple against origin/main ef28faa1's.) The digest `build-2` shipped
    # with at ef28faa1:
    "build-2@ef28faa1": "89efa6b9e029686253fceeaffc94306f1405906972029812e0439e12121d0f37",
    # Re-pinned (issue #457), behaviour-preserving: the library's argv/env content validation
    # is deleted — `tool_compile_project` keeps only the type checks, `_build_inproc` stops
    # calling the deleted validator on the remote path, and `remote_execution` stops calling it
    # on each command's `env`. Removed are the refusals and the stripping of whitespace around a
    # `target`; no in-tree caller composed a value they refused, and none passes a `target`, so
    # every build that ran before runs the same argv and writes the same record. (Measured by diffing `build_tuple()` against origin/main 93a9e683's: those three
    # rows and no other.) The digest `build-2` shipped with at 93a9e683:
    "build-2@93a9e683": "4ba48dd98634f7851c4ff052945dd4feaf45c7490427c3ac54be785978ba5c9a",
    # Re-pinned by issue #464: `Conductor._build_inproc` stops writing
    # `binary_meta.json#failure_source_refs` (read by nothing) and no longer calls the deleted
    # `_extract_failure_source_refs`. The Generate repair now carries `failure_excerpt` through
    # `_read_repair_findings`, which is not a tuple member. Only a FAILED build's record changes,
    # and a failed record is never reused (the `build-2@3b1e8f73` ground). A passing build's
    # invocation and binary are unchanged; its record loses the always-empty
    # `"failure_source_refs": []` key, which nothing reads. (Measured by diffing `build_tuple()` against
    # origin/main 01970646's: that row and no other.) The digest `build-2` shipped with at
    # 01970646:
    "build-2@01970646": "48f39285564b16bbcf9e0ba7683330152d45c9b870feb05c597bbbf8c48f0bc7",
    # Re-pinned (issue #469), behaviour-preserving: `make/control_file.py` gains
    # `CONTROL_FILE_BASENAMES` (read by `codegen_bundle`'s reserved basenames only); the build
    # command and its record are unchanged. (Measured by diffing `build_tuple()` against
    # origin/main cb3da418's: that row and no other.) The digest `build-2` shipped with at
    # cb3da418:
    "build-2@cb3da418": "4a1391a7fde53a8f635e1b45b1be948872576001c6390a6d11f39cce751f2a5e",
    # Re-pinned (issue #469, PR-2), behaviour-preserving: `tool_compile_project` refuses a call
    # that names no `build_system` over a directory with no marker instead of defaulting to
    # `make`, reads the dependency-aware domain from `known_build_systems()` (the values
    # `build_command` answers) instead of a second list, and its compiled-language refusal
    # loses "make is the default.". The conductor passes `build_system` on every build, so no
    # run reaches the deleted default; the command and record of a build it runs are unchanged.
    # The compiled-language set moved out of that body into `COMPILED_LANGUAGE_BUILD_SYSTEMS`,
    # so the tuple gains a row for it (same four members). (Measured by diffing `build_tuple()`
    # against origin/main f4158bfa's: that row changed, that row added, and no other.) The
    # digest `build-2` shipped with at f4158bfa:
    "build-2@f4158bfa": "6ab2137e8a06756cd4a464474f3c70d096ca5b67aa86dfc2b51fb6e94df962d0",
    # Re-pinned (issue #469, PR-3), behaviour-preserving: the Fortran `bundle.py` gains
    # `identifier_key` and `derive_build_graph` compares a bundle module against a staged
    # dependency's under it (the render-9 re-pin above gives the argument); the build command
    # and its record are unchanged. (Measured by diffing `build_tuple()` against origin/main
    # c2b012e9's: those two rows and no other.) The digest `build-2` shipped with at c2b012e9:
    "build-2@c2b012e9": "b6737b6ee4c78cf5d778d2cb715b0e10d6fab880e3a5455dd88bf029ec05715a",
    # Re-pinned (issue #469, PR-4), behaviour-preserving: the Fortran `bundle.py` gains
    # `SPEC_ID_MAX`, which no build reads. (Measured by diffing `build_tuple()` against
    # origin/main 84cd9a41's: that row and no other.) The digest `build-2` shipped with at
    # 84cd9a41:
    "build-2@84cd9a41": "e8d42fc79126f8066dadfb7535e895e57d51e69ae2b692298dcaa665cefeab54",
    # Re-pinned (issue #469, PR-5), behaviour-preserving: a comment in the Fortran `bundle.py`
    # cites issue #469 instead of the `TODO.md` item it closed. (Measured by diffing
    # `build_tuple()` against origin/main 3502ee67's: that row and no other.) The digest
    # `build-2` shipped with at 3502ee67:
    "build-2@3502ee67": "8569e4f261029d575fc46fd2e426e2eac2e3231d718c724892c7881f7f29f1c3",
    # Re-pinned (issue #512, PR-4a), behaviour-preserving for the build: `tools/host_execution.py`
    # passes a profile's `execution.process_grid` to the launch environment, which no build
    # reads. (Measured by diffing `build_tuple()` against origin/main b60c642c's: that row and
    # no other.) The digest `build-2` shipped with at b60c642c:
    "build-2@b60c642c": "0c46f46b2434ec8f33b0ec597e2ae5e06a267cb63a6b5719b4a4bc9489ff1345",
    # Re-pinned (issue #512, PR-4c), behaviour-preserving for the build: `tools/host_execution.py`
    # passes a shape's thread-block size to the launch environment and refuses one for a backend
    # that imposes none, which no build reads — the build's backstop call asks for the certified
    # shape's site half only. (Measured by diffing `build_tuple()` against origin/main
    # f661ee31's: that row and no other.) The digest `build-2` shipped with at f661ee31:
    "build-2@f661ee31": "5b48ee7cbac94d7dc27fc8c8ccdcc95f6c7dbc10787aa2551418723669df71bf",
    # Re-pinned (issue #512, the thread-count tie), behaviour-preserving for the build: only the
    # `perf_parallelism` docstring of `tools/host_execution.py` changed (it says which count the
    # harness's writer obtains instead of its runner passing it). (Measured by diffing `build_tuple()` against
    # origin/main ea903073's: that row and no other.) The digest `build-2` shipped with at
    # ea903073:
    "build-2@ea903073": "af361cddb5c06ef041a7038f6651a7c393fbc7eb08aa425731fcf8fedba36597",
    # Re-pinned (issue #534 PR-1), behaviour-preserving for the build: `_run_command` and
    # `tool_compile_project` take an optional `sandbox_argv_prefix` (and `on_spawn`), which
    # `_build_inproc` never passes; the unprefixed path runs the same `subprocess.run` and
    # writes the same `command_log.jsonl` entry. One difference, on a timeout only: the
    # result's `stdout` / `stderr` are text, where they were the bytes `TimeoutExpired`
    # carries (which `_build_inproc`'s log write could not take); a timed-out build is a
    # failure and is never reused. (Measured by diffing `build_tuple()` against
    # origin/main ad0393fd's: those two rows and no other.) The digest `build-2` shipped with at ad0393fd:
    "build-2@ad0393fd": "8607644d9d7dc718cc7dabac0481be902360ce0f08aad91257e9e9e1f94d1793",
    # Re-pinned (issue #534 PR-J4-d), behaviour-preserving: `_stage_dependency_sources` calls
    # methods renamed `_pure_*` -> `_leaf_*`; its source maps back to origin/main's byte for
    # byte under the PR's reverse rename map. (Measured by diffing `build_tuple()` against
    # origin/main c38a3d8b's: that row and no other.) The digest `build-2` shipped with at
    # c38a3d8b:
    "build-2@c38a3d8b": "64c97d62cdd775f0e98d12bf19964a514264c9534bc8b03ff2d4f3ce0e102b65",
    # build-3 (issue #589 PR-0): Build makes a second, bounds-checked binary at
    # `binary/<id>/bin_checked/<exe>` from the same control file under the target compiler's
    # `checked_flags` (a new deliverable, hashed and required fresh), and records it in
    # `binary_meta.json#checked_build`. New rows: `tools/checked_build.py`, the compiler
    # records' `checked_flags` declarations and modules, `Conductor._control_file_rules`,
    # `Conductor._builds_checked`.
    "build-3": "95b062f0a5d7b9978a194bf614b97b9513b066e16907f59e86d975d9dccdce43",
    # build-4 (issue #589, PR-1b): the control file links the driver and a model with no checks
    # object. Rows moved, measured against origin/main a55f7390: `make/control_file.py`,
    # `fortran/bundle.py`, `tools/host_execution.py`. Row added: `cuda_cpp/bundle.py`, which names
    # a staged dependency on that language as `fortran/bundle.py` does on its own.
    # Re-pinned for issue #610 PR-B2, NOT bumped: `tools/host_execution.py` (a member) loses
    # `DRIVER_DISTRIBUTED_PENDING`, which no build reads (its readers were the preflight refusal
    # and the render backstop, both deleted). Measured against 84c5ff88: that file is the one
    # member that moved. The digest `build-4` shipped with at 84c5ff88 is `build-4@84c5ff88`.
    # Re-pinned for issue #619 (the rename to Spec2Science), NOT bumped: a comment in
    # `fortran/bundle.py` names `SPEC2SCIENCE_SYNTAX_COMPILERS` under the new prefix; no code moved.
    # Measured against 9360d799: that file is the one member that moved. Re-pinned in place
    # once before it shipped (K3 of the same PR): `tools/remote_execution.py`'s site probe names
    # its scratch executable `.spec2science-probe-$$` (the former name before); the file is made,
    # run and removed in the remote workdir, and no build input or output moves. The digest
    # `build-4` shipped with at 9360d799 is `build-4@9360d799`. Re-pinned in place again
    # before it shipped (K6): `tools/remote_execution.py`'s job-script markers and setup-line
    # variable are spelled `spec2science-*` / `spec2science_setup_line`; the job script and the
    # reader of its output are the same module and move together, and no build output moves.
    "build-4": "a26c5e752d6e83f924bb8401485db6dfccf2c1d83f673aa44b90f55f9da5d20e",
    # build-5: the library variables on every build, the post-build symbol checks, the library members (issue #644 P1).
    # Issue #644 Part 3 P3 re-pinned build-5 in place (`make/control_file.py` takes `capture_dirs`; the build is unchanged).
    # The digest main b3282e9b shipped is kept, so a revert under this version collides.
    "build-5@b3282e9b": "061cd7e29290976e3858f2c8b953f756e44d2544d41ed4ec145bf4b1587e3dc3",
    # Issue #644 P4a re-pinned build-5 in place: of its members only `make/control_file.py` moved between 1812c09e and this pin, by a docstring (which directories the `test` recipe is handed); no build output moves. The digest main 1812c09e shipped is kept, so a revert under this version collides.
    "build-5@1812c09e": "7854bf7dac3a0e053471b12e76ae632abe468b20ba98d5d14c1d675364063b10",
    "build-4@9360d799": "f925375af62254708ae667732af21fd04f7173d55c8fd4cd1415db5193a172a6",
    "build-4@84c5ff88": "e8cc5bf4cf9ad95aaac5e491818e0312f2c6334eb59f7c490efdf33018795434",
    # build-5 re-pinned in place by issue #643 PR-1, behaviour-preserving: `tool_compile_project`
    # and `_run_command` lose argument refusals no caller reaches (types and minimums of host-composed
    # values, an empty argv, a missing project directory the caller created on the line before)
    # and the build-system domain and compiled-language refusals, whose values the launch gate
    # refuses first; the tuple loses the `COMPILED_LANGUAGE_BUILD_SYSTEMS` row with the constant;
    # `_require_build_execute` loses its pre-check (the registry's own refusal, still wrapped,
    # answers the same toolchain) and the control-file lookups their rename. The command and the
    # record of every build the conductor runs do not move. (Measured by diffing `build_tuple()`
    # against main 31dfcbf1's: those six rows and no other; review round 1 then corrected two
    # docstrings of `tools/remote_execution.py`.) The digest `build-5` shipped with at
    # 31dfcbf1:
    "build-5@31dfcbf1": "e6d209160c8cc5dfba1b79cc523f60537ba8439e2742ee576da8adb33d84fb05",
    # build-5 re-pinned in place by issue #643 PR-5, behaviour-preserving: `_build_inproc` no
    # longer writes `binary_meta.json#source_ir_id`, which no code reads (OR1-52; the chain binds
    # by the upstream output hash in the key), nor refuses a staging set that moved between its
    # two `_stage_dependency_sources` calls over the one closure binding (WC4-23), and its
    # comments drop the retired exit code 4; `_closure_libraries` loses its rewrap of
    # `LibraryDeclarationError` (WC2-60; the driver decides the declarations before any phase).
    # The commands and the binary of every build do not move. (Measured by diffing
    # `build_tuple()` against main ed5b95e2's: those two rows and no other.) The digest `build-5`
    # shipped with at ed5b95e2:
    "build-5@ed5b95e2": "db34c0c66ebfd344f5ed12276ecfcb3ecdbfca7f29495c842aba382461cd2931",
    # build-5 re-pinned in place by issue #643 PR-6, comment-only:
    # `tools/backends/language/fortran/bundle.py` drops the post_generate syntax certification
    # the B-1 rows removed from `MANDATORY_SYNTAX_COMPILER`'s comment. (Measured by diffing
    # `build_tuple()` against main efbf8454's: that row and no other.) The digest `build-5`
    # shipped with at efbf8454:
    "build-5@efbf8454": "c2c0b3fdaa83ad10495fb593b7dc5d377bc9b66512467c3e86103f9e8f240894",
    # build-5 re-pinned in place by issue #674, behaviour-preserving: the same `control_file.py`
    # edit as render-22's entry, and the `execute.py` / `build_runtime._run_command` edits of
    # execute-22's; no build command changes. (Measured by diffing `build_tuple()` against main
    # 8adea1c4's: those three rows and no other.) The digest `build-5` shipped with at 8adea1c4:
    "build-5@8adea1c4": "84ee4b2a0e88983c82e36261b2f35dd1ed53b126a0d70c54510fbb84970c1457",
    # build-5 re-pinned in place by issue #680 PR-2: `Build` builds a declared oracle
    # (`Conductor._build_oracle`, rows added with `tools/oracle.py`, `Conductor._oracle` and
    # `Conductor._oracle_build_ids`). A node that declares no oracle — every node in the tree —
    # is built by the same commands into the same paths and records `binary_meta.json#oracle:
    # null`; a node that declares one has a new build key (the member's `use`,
    # `oracle.ORACLE_USE_VERSION`), so no Build certified before is reused for it. The digest
    # `build-5` shipped with at 3f9b6878:
    "build-5@3f9b6878": "dc63f773028a82aa385bc2f57d00dd629a1f8d3c4e4277d0c4548329917c9e0c",
    # build-5 re-pinned in place by issue #680 PR-3: `tools/oracle.py` (a build-tuple member)
    # gained the comparison's record name and reasons, and `ORACLE_USE_VERSION` moved to 3, which
    # moves the build key of a node that declares an oracle alone (no node in the tree does).
    # `Conductor._oracle`'s docstring names the launch. No build command or record changes. The
    # digest `build-5` shipped with at 0260f5ba:
    "build-5@0260f5ba": "53d9be6b017c828721618b968fe08084e156597569e9a0bbfae561203ff1dd92",
    # build-5 re-pinned in place by issue #696 PR-1: `tools/remote_execution.py` (a build-tuple
    # member as a whole file) submits a batch scheduler's job with the backend's submit command,
    # polls it and collects it, and reads the statuses in the job's output file against the
    # scheduler's record of how the script ended. A `none` site's job — and `local`, which does
    # not reach the executor — runs the same script, read the same way, and records the same
    # entries; a node built at a batch site binds the same inputs before and after, and no key
    # holds a site or a job. (Measured by diffing `build_tuple()` against main 8694434f's: that
    # row and no other.) The digest `build-5` shipped with at 8694434f:
    "build-5@8694434f": "db3e77ef9b85dfd8e645a2a510ea1049db47d91ac756dba54f0e5e9028fd2f39",
    # build-5 re-pinned in place by issue #696 PR-2: `tools/remote_execution.py` keeps a site job
    # record of a batch job and adopts the recorded job on a later attempt when the request that
    # attempt composes for the recorded job directory has the recorded digest, and
    # `Conductor._build_inproc` composes its request as a function of the job directory and
    # writes the job's output back from the directory the job ran in. The commands, the files
    # and the recorded entries of a job are those of PR-1; a `none` site's job is unchanged, and
    # no key holds a site, a job or a record; review 1's fixes (the record removed once the job
    # directory is copied, the directives in the request digest, the deleted adoption checks)
    # and review 2's and 3's (the refusals that keep the record name it, `JobNotStated` and the
    # record's field check deleted, a forgotten job's refusal not claiming adoption) move
    # `tools/remote_execution.py` alone. (Measured by diffing `build_tuple()` against main
    # 37db7547's: those two rows and no other.) The digest `build-5` shipped with at 37db7547:
    "build-5@37db7547": "4420f4123ad1ac6c6af17c03494d709a6717c502a138dccf8259c3d7fcc2d08f",
    # build-5 re-pinned in place by issue #700 PR-1, for the `tools/host_execution.py` change of
    # render-22's entry. (Measured by diffing `build_tuple()` against main 8d4419a9's: that row
    # and no other.)
    # The digest `build-5` shipped with at 8d4419a9:
    "build-5@8d4419a9": "e1bd38039325fdc8a8ee100929fea53a2331c32592df1c7adceae17c138b7d1d",
    # build-5 re-pinned in place by issue #700 PR-2, for the `tools/host_execution.py` change of
    # render-22's ee52b1d8 entry. (Measured by diffing `build_tuple()` against main ee52b1d8's:
    # that row and no other.)
    # The digest `build-5` shipped with at ee52b1d8:
    "build-5@ee52b1d8": "64e1690c2ec8a7e675af2e916e3d66309e6f988078d29aeded4c575efb2c88d9",
    # build-5 re-pinned in place by issue #700 PR-3 (issue #337), for the
    # `tools/host_execution.py` change of render-22's 7e2dcde0 entry and
    # `Conductor._build_inproc`, whose remote job starts with the launch canary's three commands
    # for a launcher target of more than one rank — a target that ran nowhere but `local` before —
    # and is otherwise the job it was. (Measured by diffing `build_tuple()` against main
    # 7e2dcde0's: those two rows and no other.) V-a: every (target, node, step) selection of the
    # operator's tree is byte-identical before and after (500 rows); V-h: the Build and
    # Validate.execute requests of a target without a launcher at a remote site, none and slurm,
    # render the same job script and `request_sha256`.
    # Within PR-3 the digest moved twice more, for `_build_inproc`'s canary log argument and
    # `host_execution.py`'s docstring (review 1); the evidence above was re-taken at the branch
    # head.
    # The digest `build-5` shipped with at 7e2dcde0:
    "build-5@7e2dcde0": "a7196261eecea15f0a2a7617048e9c12534f38192900908cc40ac8c308a436e9",
    # build-5 re-pinned in place by issue #705 PR-1: `Conductor._build_inproc` starts the
    # post-build validator by its path under the framework root (`framework_tool`) instead of a
    # path relative to the Project root, which is the same file in a checkout that is both.
    # The validator, its arguments and its working directory are unchanged, and so is every
    # build command and record. (Measured by diffing `build_tuple()` against main 5cc1099c's:
    # that row and no other.) The digest `build-5` shipped with at 5cc1099c:
    "build-5@5cc1099c": "71d70ae3463509fc80fbcdd4ac4f5b8076fdddd32655f16dd3c3191037afbd11",
    # build-5 re-pinned in place by issue #709 F-1: `tools/oracle.py` `compared_cases` leaves
    # continuation cases out of the oracle comparison. `Build` reads the declaration's builds
    # and libraries alone, which are unchanged; the case plan is read by `Validate.execute`.
    # (Measured by diffing `build_tuple()` against main 031178f0's: that row and no other.)
    # The digest `build-5` shipped with at 031178f0:
    "build-5@031178f0": "62fbe08dc647337f070e00e53f8ebf67803604ac0bbf3bc2b2ae358aab91bfc1",
    "build-5": "da468f721bcbed1929c591ecb61c0f8d061e6c4c03186dc2cc5670d49fafd6e3",
    # build-6 (issue #724 PR-3, 2026-11-26): `tools/external_library.py` `facts_text`'s docstring names the Compile and Generate leaves that
    # read the block instead of the deleted judge. Comment-only; bumped rather than re-pinned
    # because PR-3 re-derives every row from `Generate` anyway, so the version string costs no run.
    # (`build_tuple()` against main 4b5e9ca1's: the `libraries: tools/external_library.py` row
    # and no other.)
    # build-6 re-pinned in place by issue #764 PR-1 (decision OQ-2 (a)): every local build now
    # runs under the host-run head (`Conductor._host_run`, `render_host_run_sandbox_prefix`),
    # `src/` read-only, its own object and binary directories read-write, the wrapper's base
    # environment declared. Not bumped: the head changes nothing a build that reads only its own
    # inputs produces. Measured on copies of three certified rows (issue #764, issuecomment-7407711657 §3.2): every build
    # `ok`, the binaries byte-identical to the certified ones where the binary embeds no path of
    # the run; no certified source of the 78 lineages at stake holds an include line, so none
    # reads anything outside `src/` and the staged closure at compile time. (`build_tuple()`
    # against main 899d7741's: `Conductor._build_inproc` and `Conductor._build_oracle` changed,
    # the `host run: *` rows added, no other.) The digest `build-6` shipped with at 899d7741:
    "build-6@899d7741": "81bba0d8861726014f6630ad017c953a0900ecd0055b29e383844ddb8279ac0d",
    # The digest `build-6` shipped with at 13af67c8:
    "build-6@13af67c8": "d9307fba3ab25d590a94655b049a8ec4138dd573d739869415ee68963fb00abc",
    # build-6 re-pinned in place by issue #769 (lint left `Generate.gate`): `orchestration_runtime.wrapper_toolchain_ro_roots`'s docstring stops naming the linter
    # among the programs a wrapper run starts. Docstring only.
    # build-6 re-pinned in place by issue #816 (W-1): a phase's new name in comments, docstrings
    # and a message; what the transformation produces is the same. The digest at 20ab94c0:
    "build-6@20ab94c0": "2c04982d4393654f5cf42210b1759d2eb3beea94927f31154df0e8c86bd64124",
    # build-6 re-pinned in place by issue #816 (W-2a): the review's new name in a docstring of
    # `tools/external_library.py`; what the transformation produces is the same.
    # The digest at 6518d36b:
    "build-6@6518d36b": "3c080b5a893c92bd60f14729af9c1732b777a9e7f18b69bb5d10bff5be1b70c0",
    "build-6": "c7cd0cd4a58f98a7210eafa93298ac56e1845bf9096366b4eb9ba219a6645914",
    # build-7 (issue #816, W-2b): Build compiles `binary/<binary_id>/src`, a copy of the source with
    # the driver and the control file the host writes there.
    # build-7 re-pinned in place by issue #816 (W-2c): its member `control_file.py` gained the
    # `objects` target, which Build does not build (that change is `render-24`'s); the digest
    # at 6f341016:
    "build-7@6f341016": "5dc60a97b0e4864f78d10767179169717a25b901b1de87c6852b4d2cd354402c",
    # Re-pinned in place again (round 2, Cluster 2): `control_file.py`'s `library_values`,
    # which Build does not pass.
    "build-7@cd2a7462": "62c7d7416dc3b022f7a5f8022b65a6185ee249a764b241b1b98221635b147083",
    # Re-pinned in place (the TODO "quality-check repair quotes run stderr"): `_host_run`'s
    # refusal of a run-directory entry leaves the entry's path out of `error`. Build's calls
    # are not judged (`judged=False`), so the walk does not run for them; nothing Build
    # produces moves. The digest at cd2a7462 is kept above.
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "build-7@57d86e80": "2e88efc2c2e4c6b2957a6b315be0d41b567fa12b005f2b4ebab9222a7f35f6ec",
    # Re-pinned in place (issue #865 Part 5 PR-1): `host_execution.launch_shape` takes
    # `device_trace`, default True, the behaviour every caller of the phase had; only the
    # operator's `run_configuration` passes False. The rest is docstrings (citations of
    # functions no longer in the tree, in `host_execution` and `checked_build`). Nothing the phase
    # produces moves. The digest at fdb94237:
    "build-7@fdb94237": "0f2101f2e5a60940dc26138b75a4a36c0cb643e37a228902ee0d38722b94d182",
    # build-7 re-pinned in place by issue #921: `remote_execution` and `execution_sites` gain the
    # head of a confined command at a site, which no `Build` command is given, and the site key
    # `confine` that declares it. What a Build produces is the same. The digest at 8f93dea3:
    "build-7@8f93dea3": "5693d68666bb9b22c9b10114e0f33fd71ba58a95e66af285fcdde2a5069dc7a5",
    "build-7": "3692192e28b458f60416e4205d10a28571ca74635bd5d3a76ad2b836ddc1e5c9",
}
PINNED_EXECUTE: dict[str, str] = {
    "execute-1": "8bd25306f0ec274b4879be41b33430e0cddf9fe62e19a6d8be4e96dcc4e014be",
    # Z6 PR-1 (issue #255): execute promotes and requires the `initial/<case_id>.json` captures
    # of a host-rendered runner — a new deliverable of the phase.
    "execute-2": "28a3364616ba866133a0e34933a67c0154f0de61409d4cf5ffb95103933eb182",
    # execute-3 (issue #284, R4-a PR-2): the execute body runs with the TARGET's hardware class
    # and threads per rank (the thread count was a literal 1), and `trial_meta.json#environment`
    # records the target id and the target's parallel backend (it read a key the IR never had).
    # Re-pinned within PR-2's review (round 1): quality_check.json's note names the thread
    # count run instead of a literal 1 — byte-identical for every run at threads_per_rank 1,
    # which is every run stamped execute-3 so far.
    "execute-3": "c58d0d4b1df5250180634dca834c0d6d64c2000bac0f8793ae0e450c64c71aab",
    # execute-4 (issue #289, R4-b PR-1): the binary is launched with the shape
    # `tools/host_execution.py` composes from the target profile — `run_program` is handed the
    # parallel model's environment as `env` instead of a hardware class and a thread count, a
    # class this host cannot run on is refused, and `trial_meta.json#environment` records
    # `launch` and `platform.site` in place of `openmp_env`. Re-pinned within PR-1's review
    # (rounds 1 and 2), before any run was stamped execute-4: the tuple gained what the launch
    # seam resolves through the registry (`launch_declarations`), and the docstrings the env's
    # override semantics.
    # Re-pinned (issue #289, R4-b PR-3), behaviour-preserving: the `openmp` package's
    # `__init__` (a digested launch member) re-exports its new `directives` module beside
    # `execution`; the environment `launch_shape` resolves is unchanged.
    # Re-pinned (issue #289, R4-b PR-4), behaviour-preserving for every existing profile: the
    # tuple gained the new `parallel/cuda` record's `execution_env` module and package (an empty
    # environment); what `launch_shape` resolves for an `openmp` / `none` profile is unchanged.
    "execute-4": "caf20787a818c920fc403b29150b50b452e1b20c1848b3ba27da62b0a8a93224",
    # execute-5 (issue #293, PR-3): the binary runs at the EXECUTION SITE the operator's
    # `sites.yaml` maps the target to — in-process here, or as one job over ssh at a remote site
    # (`tools/remote_execution.py`) whose collected output is what every later step reads — and
    # `trial_meta.json#environment` records `platform.gpu` (the class's device probe) and
    # `execution_site`. The tuple gained the remote executor, the site resolution and the
    # quality-check argv table both paths read; the `gpu` record declares `execution` with a
    # package module, which `launch_declarations` digests. The derivation inputs are unchanged: a
    # site is a record, and a run at `local` and one at a remote site of the same tree key equal.
    # Re-pinned within PR-3's review, without a bump, three times (rounds 1, 2 and 3): the
    # remote executor's launch-time probe (`probe_site`: a leading empty line, the workdir /
    # noexec / `timeout -k` / startup-output checks) and its removal of an emptied orchestration
    # directory after collection, and docstrings (`LaunchShape`, the `gpu` probe module). None of
    # them changes what a job runs or records. Two runs carry `execute-5` from earlier digests of
    # this branch — the self-ssh run orch_20260926T082603Z_3dbb0c04 (round-0 code) and the remote
    # acceptance run orch_20260926T085603Z_0083aa59 (round-1 code, 24b09466) — and what they ran
    # is the job script and the conductor wiring these re-pins leave unchanged.
    # Re-pinned by PR-4 (the `slurm` scheduler), without a bump: a `none` site's job runs the
    # same script and is read the same way (no scheduler lines, `job_id` null, `queue_wait_ms`
    # 0), and a scheduler's job runs that same script under its backend's prefix and records the
    # job id and the queue wait — `execution_site` fields, a record of where and how, like the
    # site itself, and in no key. Re-pinned again in PR-4's round 1: a line whose first word only
    # BEGINS with a scheduler marker is refused rather than skipped, which a `none` site's job
    # never prints. And once more in round 1: the tuple gained the scheduler records and the
    # `slurm` package's `job_submit` module, which the round-1 review found outside it (a change
    # to the prefix a job runs under moved no pin). None of it changes a none site's job. Then the
    # prefix's time limit moved before the directives (a directive may shorten it). And a
    # docstring corrected in round 2 (what a process reaching the script's stdout can do), and
    # docstrings again in round 3. One none-site input IS read differently since PR-4, found in
    # round 3: a platform value containing a scheduler marker (a node named `spec2science-jobs01`) is
    # now refused as a marker off its line's start, where origin/main recorded it. It fails
    # closed, so no certified output is wrong without a bump.
    # Re-pinned (issue #289, R4-b PR-6), behaviour-preserving: `tools/host_execution.py` gained
    # `perf_parallelism`, which the CUDA C++ runner renderer reads for its perf line and the
    # execute body does not call; `launch_shape` is unchanged.
    "execute-5": "44aaabf0ccd5337cdd91dc87577891b3c9621cbf83f7e10c07fdced176ab3e7f",
    # execute-6 (issue #307, PR-2): a binary whose parallel backend declares `device_trace` (CUDA)
    # runs under Nsight Systems — the launch shape's `argv_prefix` — and a third command writes
    # the trace's per-kernel summary between the run and the quality check, locally and in the
    # remote job; `Validate.execute` promotes it to `kernel_trace.csv` (a new deliverable) and
    # records it in `trial_meta.json#kernel_trace`, and a failed or missing summary is a
    # `deterministic_validate_error`. The tuple gained the `device_trace` capability
    # (`_LAUNCH_CAPABILITIES`). What an `openmp` / `none` target's execute runs is unchanged.
    # Re-pinned within PR-2's review (round 1), before any run was stamped execute-6: the summary
    # command empties its output path before the stats run (a read-only file there survived it);
    # and `defined_kernels` blanks every CUDA `__name__(…)` attribute, a reader no execute calls.
    # And in round 2: the summary command requires the export database a readable report gives
    # (an unreadable one exits 0 with an empty summary); `defined_kernels` blanks the CUDA
    # attributes by name; and comments in `tools/remote_execution.py` name the binary the gate binds.
    # And in round 3: `host_execution.launch_argv_prefix`, the prefix the post-execute gate admits;
    # and the summary failure's message names the backend's document (round 4: not the run
    # directory, which the tmp cleanup removes); trace.py cites the site measurement.
    "execute-6": "3cddccc0691a4d702b6bae0cd7e7aa05fadc4efaad92e6404188e54fc0222d20",
    # execute-7 (issue #307, PR-3): the post-execute validator answers exit code 6 when a traced
    # run executed none of the kernels the node defines, and `_execute_inproc` maps it to the
    # terminal `device_kernels_absent`; the device trace's `defined_kernels` (in the tuple as
    # `device_trace`) reads a kernel marked by the `global` attribute and resolves a mark to the
    # declarator before its parameter list. A bump rather than a re-pin of execute-6 so that an
    # execute-6 run certified before this gate existed (none yet) is re-derived under it: the
    # gate itself is the validator's, outside this tuple. Re-pinned within PR-3's review (round
    # 3, before any run was stamped execute-7): comments in `_execute_inproc` only.
    "execute-7": "6817439f559b6e9beed9428d9245ab5916e598f7d84ea190270041798950b39a",
    # Issue #316 (R4-c PR-1): a parallel backend that declares `launcher` runs the binary under
    # it with the profile's `execution.ranks`, and the run record changes shape for every
    # target — `trial_meta.json#environment.ranks`, `quality_check.json#comparison.{reference,
    # candidate}.ranks` and, under a launcher, `environment.platform.parallel_runtime`. A bump:
    # a certified execute-7 record has none of them, and the post-execute gate reads them.
    # Re-pinned by R4-c PR-2 (issue #316): one member moved, the `parallel/openmp` package's
    # `__init__.py` (hashed as the `execution_env` package), which now also re-exports the
    # `prompts` module. The launch imports that package and so imports `prompts` too, and reads
    # nothing from it; the record's member is unchanged, because the tuple keeps only launch
    # capabilities and `prompt_fragments` is not one. What Validate.execute produces is
    # unchanged. (Measured by diffing `execute_tuple()` against origin/main b37ce9a6's.)
    # Re-pinned by issue #346: `Conductor._execute_inproc` writes `trial_meta.json#
    # test_profile_id` / `test_profile_version`, the value every case of the IR declares (null
    # when a case lacks it or two disagree) — the record every `tests.md` §8 asks for. A re-pin,
    # not a bump: the record's bytes DO change (unlike the refusal-only re-pins above), but no
    # gate and no verdict predicate reads the two fields (`Validate.judge` is shown the record
    # whole), and the same change bumps `PURE_PROMPT_CONTRACT_VERSION` to pure-54, which is in
    # the validate transformation tuple (`tools/derivation.py`), so every validate key moves
    # and every certified Validate re-derives — with the new record — whatever this version
    # says. A bump here would move nothing more. (Measured by diffing `execute_tuple()` against
    # origin/main 7b67f5f3's: the `_execute_inproc` row and no other.)
    # Re-pinned by issue #396: `Conductor._author_snapshot_schema` stops copying the IR's
    # `min_samples` into `raw/state_snapshots/snapshot_schema.json`. As for issue #346 the
    # record's bytes DO change, but nothing reads the key: the `post_execute` gate reads the
    # file's `variables` / `time_variable` / `time_shape_expr`, and the judge's excerpt no
    # longer copies it. (Measured by diffing `execute_tuple()` against origin/main dd5bbcb8's:
    # the `Conductor._author_snapshot_schema` row and no other.) The digest `execute-8` shipped
    # with at dd5bbcb8 is kept below.
    "execute-8": "2da291789bbf24b25baeeb1b0c776ba6c937977859ac1927a6683db159465e3d",
    # ...and the digest `execute-8` SHIPPED with (origin/main b37ce9a6), kept so a later version
    # returning to those bytes collides (`test_no_empty_bump_or_silent_revert`), as the pure
    # prompt contract's `pure-50@3c117410` entry does.
    "execute-8@b37ce9a6": "f144238e30606cab3371c69c987cfd6463472b0c4330ae6ec85878bebbc4a417",
    # Re-pinned by R4-c PR-4 (issue #316): one member moved, the `parallel/mpi` package's
    # `__init__.py` (hashed as its `execution_env` and `launcher` package), which now also
    # re-exports `directives` and `prompts`. The launch reads nothing from either. (Measured by
    # diffing `execute_tuple()` against origin/main 916561f4's: those two rows and no other.)
    # The digest `execute-8` shipped with at 916561f4 is kept below.
    "execute-8@916561f4": "fedfe66b22fa9804fb518c733129e3fc9ffb467a4a28481af6f37c318c05eb62",
    # Re-pinned by issue #330: one member moved, `tools/remote_execution.py`, which refuses a
    # site whose C library is not this host's family or is older — in the job script before any
    # command, and in `probe_site`'s answer the driver refuses at launch. Only refusals are
    # added: a job that runs produces a byte-identical record, and a site is outside every key,
    # so the `cpp_gpu` components certified at a glibc 2.34 site on 2026-09-29 stay valid and
    # are not re-derived. (Measured by diffing `execute_tuple()` against origin/main
    # be296e1b's: that row and no other.) The digest `execute-8` shipped with at be296e1b:
    "execute-8@be296e1b": "690e8ac0e1e086c77fc93456a1282c164c6005b5f3e70c8a92003293cd3dfbe1",
    # Re-pinned by issue #333 PR-1: one member moved, `tools/remote_execution.py`, which gained
    # three request fields no caller passes yet — `CommandSpec.record_argv` (the entry's
    # `command` in local paths), `JobRequest.required_programs` (checked before any command) and
    # `JobRequest.toolchain_probe` (one more fact line, read into `JobResult.toolchain_version`).
    # With each at its default the job script and the recorded entries are byte-identical, so a
    # Validate.execute job produces the same record. (Measured by diffing `execute_tuple()`
    # against origin/main 0f768622's: that row and no other.) The digest `execute-8` shipped
    # with at 0f768622:
    "execute-8@0f768622": "50d67b32185aa2e8adf91109a008dd3d2420783093de7b52ff2f6a597203ebd0",
    # Re-pinned by issue #333 PR-2: `Validate.execute` refuses a binary whose
    # `binary_meta.json#environment.build_site.site` is not the site it would run at (a
    # refusal before anything runs, `deterministic_validate_error`); the local site's record
    # comes from `_local_site_record`, which joins the tuple, with the same value; and
    # `tools/remote_execution.py` and (round 1) `tools/host_execution.py` carry docstring edits.
    # A run that
    # passes the check produces the record it produced before. The digest `execute-8` shipped
    # with at 032ee643:
    "execute-8@032ee643": "780bf2835256f9bf79dff009cf7bf5d0aaab058506146a3e354c059cbdc499dd",
    # Re-pinned by issue #333 PR-3: three members moved. `tools/remote_execution.py` and
    # `tools/host_execution.py`, as in `build-2`'s re-pin: the job script's C library check is
    # retired with issue #330's launch refusals, its machine check compares against the machine
    # the binary was built on (`JobRequest.machine`) instead of this host's, the launch probe
    # (the driver's, before any job) ends with an end line, and a docstring and a refusal
    # message change. And `Conductor._execute_inproc`, which passes that machine from
    # `binary_meta.json#environment.platform.machine` and refuses a remote run whose record
    # names none. Only refusals change: a job that runs produces a byte-identical record.
    # (Measured by diffing `execute_tuple()` against origin/main a88dcc14's: those three rows
    # and no other.) The digest `execute-8` shipped with at a88dcc14:
    "execute-8@a88dcc14": "4d8a339b7aaae1c7bd9891cdd7a887e9affc7e6be8e92e2671b72b83b8379087",
    # Re-pinned by a site's `setup` lines, as in `build-2`'s re-pin: `tools/remote_execution.py`
    # runs them first in the job script and in the launch probe, a site without `setup`
    # renders a byte-identical job script, and `tools/host_execution.py` changes a docstring.
    # (Measured by diffing `execute_tuple()` against origin/main f317c42f's: those two rows and
    # no other.) The digest `execute-8` shipped with at
    # f317c42f:
    "execute-8@f317c42f": "8fd899fce01c2f63d3733071d406a485db3b75254b986ac2f60905f709275f2f",
    # The digest `execute-8` shipped with at 7b67f5f3 (before issue #346's re-pin above):
    "execute-8@7b67f5f3": "c019eaa5d8cde94157fbc12286ed1dec3fbc5196f2cdce214ca9f1dfa8c237ea",
    # Re-pinned by issue #368: `Conductor._execute_inproc` pre-creates
    # `raw/state_snapshots/initial/` in the run directory (local and at a site) only for a
    # host-rendered runner. A hand-authored runner's run directory loses an empty directory it
    # never wrote, which `_promote_run_evidence` already did not promote; the record of a run
    # that passed is unchanged. And pure-59 is in the validate tuple too, so every validate key
    # moves whatever this version says. (Measured by diffing `execute_tuple()` against
    # origin/main 6add2b17's: the `_execute_inproc` row and no other.) The digest `execute-8`
    # shipped with at 6add2b17:
    "execute-8@6add2b17": "eb6aa6fcc8641e0f35a9aa9b28f8316d17c25ee03a408d7192d10a7ef92e1aa0",
    "execute-8@dd5bbcb8": "db99ce42579cf0221c5eabaf0cdd8aa904997bcd8eb6b6d93cf900eba6c36157",
    # Re-pinned (issue #422), behaviour-preserving: the server import preamble of
    # `Conductor._execute_inproc`, as in `build-2`'s re-pin — the server is resolved through
    # `orchestration_runtime._build_runtime_server_module()` rather than from
    # `<repo_root>/mcp_servers`. (Measured by diffing `execute_tuple()` against origin/main
    # 72fdbd56's: the `_execute_inproc` row and no other.) The digest `execute-8` shipped with
    # at 72fdbd56:
    "execute-8@72fdbd56": "48ecddf30462b52c87f07f8a76b47db7a2738c6ddd2f97452b81b75c41c41e43",
    # Re-pinned (issue #424 PR-2), behaviour-preserving: the quality check's preset, its argv
    # and its environment moved from `_execute_inproc` and the server's literal preset table
    # into `make/execute.py` (`build_execute`); the command the re-run executes and the
    # environment it gets are unchanged. The tuple gained the preset table's VALUE (a literal no
    # row digested), the module, the package `__init__`, its attribute row and
    # `_require_build_execute`. (Measured by diffing `execute_tuple()` against origin/main
    # 2e04c2c3's: `_execute_inproc` and `_author_quality_check` (prose) moved, five rows added,
    # no other row.) The digest `execute-8` shipped with at 2e04c2c3:
    "execute-8@2e04c2c3": "0012a7a9ab3bbb200b40a047f470602ebc9874b3b897f5db85301878036268ab",
    # Re-pinned (issue #444), behaviour-preserving: as `build-2`'s: the library move, the import
    # line and the unread `repo_root` key in `_execute_inproc`, the retired-argument refusal gone
    # from `tool_run_program` / `tool_run_quality_checks`, `remote_execution`'s module import,
    # docstrings (`quality_check_command` among them). (Measured by diffing the
    # tuple against origin/main ef28faa1's.) The digest `execute-8` shipped with at ef28faa1:
    "execute-8@ef28faa1": "5fb6403d122596bed8e02ed4529a9dfd12b32edf18799da3c58db77e6fff621e",
    # Re-pinned (issue #457), behaviour-preserving: `tool_run_program` and
    # `tool_run_quality_checks` stop calling the deleted env validator (and the latter's
    # PYTHONPATH comment is reworded), and `remote_execution` stops calling it on each command's
    # `env`. Only refusals are removed; the launch env and the quality-check env the conductor
    # composes were never refused, so every run records what it recorded before. (Measured by
    # diffing `execute_tuple()` against origin/main 93a9e683's: those three rows and no other.)
    # The digest `execute-8` shipped with at 93a9e683:
    "execute-8@93a9e683": "069da8155c9b74c2c071d59de8d11ca6ff8edf8f628f61f5f04713b5313572e1",
    # Re-pinned by issue #464: `Conductor._author_quality_check` stops writing
    # `comparison.per_case_verdict_match` (`{}` in 423/423 records under `workspace/`: it
    # read `cases`, and every current harness writes `per_case` — 0 of 423 diagnostics files
    # there carry `cases`; the archived `workspace_*` trees hold 38 that do and one non-empty
    # record) and `comparison.diagnostics_checks_match`. As for issue #396 the record's bytes DO change,
    # but no gate, verdict or document reads either key. (Measured by diffing `execute_tuple()`
    # against origin/main 8f8f0298's: the `Conductor._author_quality_check` row and no other.)
    # The digest `execute-8` shipped with at 8f8f0298:
    "execute-8@8f8f0298": "0e61c90960c5568a4fd5a2eefed86693c250ff0b47d289289f23722cb1a3d4d0",
    # Re-pinned (issue #469), behaviour-preserving: `Conductor._execute_inproc`'s cause line for
    # a quality-check re-run that emitted no verdict names the control file and its preset from
    # the build system's backend instead of spelling `make`'s, and states the runner argv as
    # `<binary> --cases <spec> <case_id>...` rather than in make variables. Only a FAILED
    # execute's stderr changes, and a failed record is never reused; a passing run's record is
    # byte-identical. That stderr is also the `quality_check_mismatch` excerpt the warm Generate
    # repair receives as its findings (`_read_repair_findings`), so the line a repair leaf reads
    # changed with it.
    # (Measured by diffing `execute_tuple()` against origin/main cb3da418's: that row and no
    # other.) The digest `execute-8` shipped with at cb3da418:
    "execute-8@cb3da418": "41f91e600bc6d362177325f639ad15107107bbb2274bb856bb32999eca8b74e5",
    # Re-pinned (issue #469, PR-2), behaviour-preserving: `tool_run_quality_checks` requires
    # `preset` instead of defaulting to `make_test`. The conductor passes it on every quality
    # check, so no run reaches the deleted default; the preset table's digest is unchanged.
    # (Measured by diffing `execute_tuple()` against origin/main f4158bfa's: that row and no
    # other.) The digest `execute-8` shipped with at f4158bfa:
    "execute-8@f4158bfa": "2006092142e7b93ec637d4c5589ba5b2f9aac95bad8565525cf02f1708bc9dce",
    # execute-9 (issue #512, PR-4a): a launcher target's run is launched with the process grid
    # its profile imposes (`execution.process_grid` -> `SPEC2SCIENCE_PROCESS_GRID` through the mpi
    # backend's `execution_env`). Rows moved: `tools/host_execution.py` and the mpi
    # `execution_env` module.
    "execute-9": "498b82394e172d1a5c391e6a0e31e9596180770b52d29e5673cbf841cc165b52",
    # execute-10 (issue #512, PR-4b): the binary also runs once per shape of the target's
    # `execution.sweep`, the quality check's re-run is the serial reference (one thread, and the
    # grid (1, 1) for a launcher backend), and `quality_check.json` compares every shape with it
    # by check statuses, verdict and captured state under the IR's cross-target predicates
    # (`shapes`); `trial_meta.json#environment` gains `sweep` and `serial_reference_env`. A bump:
    # a certified execute-9 record carries no `shapes`, which the post-execute gate requires.
    # Rows moved: `Conductor._execute_inproc`, `Conductor._author_quality_check`,
    # `tools/host_execution.py`, and the mpi and cuda `execution_env` modules (a thread count
    # other than one is refused).
    # Re-pinned in place (unshipped) by round 1: the tuple gained what decides the comparison
    # and the shapes — `_shape_state_agreement`, `_quality_check_failure_lines` and its stderr
    # bounds, `ExecutionShape`, `CERTIFIED_SHAPE_LABEL` and the three `TargetProfile` shape
    # properties (a later edit to any of them moved no pin before); the failure record moved.
    # Round 2 added `_stderr_head_and_tail` and the excerpt bounds (`_EXCERPT_*`) to the
    # tuple; round 3 stopped the local sweep at its first failing shape.
    "execute-10": "c274efe8a29659110643cae39921cfb18b0e79ab4a050802f650fb6d9909df80",
    # execute-11 (issue #512, PR-4c): a target whose parallel backend imposes a thread-block
    # size runs each shape in its block (`ExecutionShape.block_size`, the `block_<b>` sweep
    # shapes), the serial reference in the certified one, and `quality_check.json#shapes` gains
    # `block_size`, `observed_block_size` and `block_match`, which the post-execute gate reads.
    # Rows moved: `Conductor._execute_inproc`, `_author_quality_check`,
    # `_quality_check_failure_lines`, `ExecutionShape`, `TargetProfile.certified_shape` /
    # `sweep_shapes`, `tools/host_execution.py`, the cuda `execution_env` module.
    "execute-11": "d9d01da9e609546a75ec48a4090f6f7385f5467e3d5e2a78e7f590d0d13a17fa",
    # execute-12 (issue #512): `quality_check.json#shapes` records `observed_threads_per_rank`
    # on every shape and, on a target some shape of which runs more than one thread per rank
    # (`TargetProfile.thread_count_observable`, a new row of the tuple), `thread_match`, which
    # fails the shape and the post-execute gate reads. Rows moved: `_author_quality_check`,
    # `_quality_check_failure_lines`, `Conductor._execute_inproc`, the new row, and
    # `tools/host_execution.py` (the `perf_parallelism` docstring).
    "execute-12": "f83edc25a1fdb1b31c2b275ea41b7ed3ceee3cb6f24e7d11869e70541e35f182",
    # execute-13 (issue #582): the judging half of the checks module is retired.
    "execute-13": "bc1e143ed29bd5f116810e5ac2c1b2c6e2072c1cf0c806b9d811cb05c11c954b",
    # Re-pinned, behaviour-preserving: the `tools/remote_execution.py` docstring states the
    # loader's two exit codes as measured, no longer that a launch prefix replaces the 127.
    # (Measured by diffing `execute_tuple()` against fb25d422's: that row and no other.) The digest
    # `execute-12` shipped with at fb25d422:
    "execute-12@fb25d422": "60f80a1ccc153d67787eda960ecc432e7740713fcce0d7a0af488e05aa0e58d8",
    # Re-pinned (issue #534 PR-1), behaviour-preserving for the execute: `_run_command` and the
    # two run tools take an optional `sandbox_argv_prefix` (and `on_spawn`), which
    # `_execute_inproc` never passes; the unprefixed path is unchanged but for a timeout's
    # result, whose `stdout` / `stderr` are now text rather than bytes (see the build pin).
    # And `_execute_inproc` reads its capture directories from `_run_raw_dirs` (joins the
    # tuple), the same tuple it computed inline. (Measured by diffing
    # `execute_tuple()` against origin/main ad0393fd's: those four rows moved, the helper's row
    # was added, no other.) The
    # digest `execute-12` shipped with at ad0393fd:
    "execute-12@ad0393fd": "7d0bf312f0768f31579cf210435a16f781c9d38531db52f9d782225123a0da42",
    # execute-14 (issue #589 PR-0): Validate.execute runs the bounds-checked binary last, bare,
    # under the serial reference's environment, as `quality_check.json#shapes`' `checked` row;
    # it refuses a binary with no checked binary when the compiler declares flags. New rows:
    # the checked-build members (`checked_build_members`).
    "execute-14": "65e04c39018bc3db7314446fbb65d3cef614ef95afb5e8268b8d4f2adec1ca5b",
    # execute-15 (issue #589, PR-1b): `Validate.execute` writes the case files the driver reads,
    # creates and promotes three raw directories (`initial`, `history`, `series`) and clears an
    # earlier attempt's samples. Rows moved, measured against origin/main a55f7390:
    # `_execute_inproc`, `_promote_run_evidence`, `_run_raw_dirs`, `tools/host_execution.py`. Rows
    # added: `tools/primary_evidence.py` (`write_case_inputs`), `_snapshot_deliverable_gap`. The
    # wrapper's `_write_case_files` is no member: no row of this tuple is a wrapper's, and a
    # workshop run certifies nothing.
    "execute-15": "4f68805600577b99bbac3d4640cde317f8337726ae3e1a1bc57b77dffc3e14bb",
    # execute-16 (issue #589, PR-3): `write_case_inputs` admits a zero extent on a case only `xfail`
    # tests target, and a dims token naming a scalar `derived` value.
    # Re-pinned for issue #610 PR-B1, NOT bumped: `primary_evidence.py` (a member) gains gate (n),
    # which runs at `Compile.static` and in the gate body, never inside `_evaluate_cases`, and
    # reads `block.<axis>.first`, which the case evaluator skips. Method (taken at 51ae4f81,
    # re-taken at f205d406): `evaluate_case_inputs` over the same 19 IRs as `render-15`'s, as
    # they stand at 33eaeec8, by a `git archive 33eaeec8` tree, by this tree, and by this tree
    # with `drive.distribute` added, gives case files whose sha256 (sorted-key JSON) is equal
    # across the three. Taken three times on this branch, each in place (unshipped): 51ae4f81
    # (the measurement); 9ec02e88 (the gate-range docstrings of `drive_violations` and
    # `_drive_kind_violations`); 93a732f1 (review round 1: the untargeted-case refusal deleted
    # inside `_distribute_violations`, gate (n)'s body, which `drive_violations` and
    # `distribute_layouts` alone call). The digest `execute-16` shipped with at 33eaeec8 is
    # `execute-16@33eaeec8`.
    # Re-pinned again for issue #610 PR-B2, NOT bumped: `tools/host_execution.py` (a member) loses
    # `DRIVER_DISTRIBUTED_PENDING`, which no run reads (`_execute_inproc` and the quality-check
    # author are unchanged). Measured against 84c5ff88: that file is the one member that moved.
    # The digest `execute-16` shipped with at 84c5ff88 is `execute-16@84c5ff88`.
    "execute-16": "d11577e8e31950adb620fc26f0ac102754108e5609f14d7ffa8448ce39f1c2a4",
    "execute-16@84c5ff88": "51938898b5d9415f1e27468e48aa1f28e1936efabb13067f0b20946041ecd7d0",
    "execute-16@33eaeec8": "0ed726abf3542050c341c1a20529fa31d2e3f73bcc87d28392a887d0b585211b",
    # Re-pinned for issue #607: the file member moved, and `load_case_env`, the one
    # thing that changed, is reached by the predicate evaluator alone, so no case file
    # or binary run differs. A verdict `quality_check.json` carries can, and the
    # `verdict-16` bump moves the same Validate key.
    "execute-16@719970bc": "126f988a9463f525777a4eb54f187f44c56338516e8efdb1a87c3d37dc629352",
    # execute-17 (issue #619, the rename to Spec2Science): the environment variables the host
    # passes a program are `SPEC2SCIENCE_CUDA_BLOCK` and `SPEC2SCIENCE_PROCESS_GRID` (the
    # former prefix before); the harness specs name the same variables. Rows moved, measured against
    # origin/main 9360d799: the registry launch rows of `parallel/cuda/execution.py` and
    # `parallel/mpi/execution.py`. Re-pinned in place once before it shipped (K3 of the same PR):
    # `tools/remote_execution.py`'s site probe names its scratch executable
    # `.spec2science-probe-$$`, made, run and removed in the remote workdir. Re-pinned in
    # place again before it shipped (K6): the remote job-script markers (as for `build-4`) and
    # `parallel/mpi/launcher.py`'s launch canary (`spec2science_mpi_launch_canary`, its size
    # line `spec2science-mpi-size`) — a probe the host writes and reads itself.
    "execute-17": "582ad49a3417a2a0b3585a8f0cd75c0c0745540ea17f310b4de085e9d400486f",
    # execute-18 (issue #632, system tier Part 2 P1): `Validate.execute` runs the base cases first
    # and each continuation case in a process of its own from its shape's sample, checks where it
    # started and merges its captures (`Conductor._merge_continuation_captures`, a member); the case
    # file of a loop node carries `restart.step`.
    "execute-18": "455401740956c07c7757572260025941d80ab30f009777f32e08a54ac14bea97",
    # execute-19: the loader path of the Build's library directories on every run, the library members (issue #644 P1).
    # Issue #644 Part 3 P3 re-pinned execute-19 in place (the run's captures are placed, promoted and read through the capture store; no run output changes).
    # The digest main b3282e9b shipped is kept, so a revert under this version collides.
    "execute-19@b3282e9b": "63c1cbc1721760f2e16b2517dc5d9cd75ac78deee92603ff9d9587bbd465bbed",
    "execute-19": "cc250ea6cc74b1b3783ca96ec5fb5d3d34ba63ffa0e7ef6c5b8399cbec4a6d85",
    # execute-20 (issue #644 P4a): the json store's restart points and series chunks, the capture
    # directories on every node (`_run_raw_dirs`, `_execute_inproc`), promotion and the
    # deliverable gap over the chunked series, and `primary_evidence.py`'s per-row series `t`.
    # Re-pinned in place, behaviour-preserving: `effective_names` prunes without deep-copying the
    # parsed expression (`_pruned`, a non-mutating rewrite, replaces `_ConstantByFormPruner`).
    # Its result was compared with the shipped one over every expression of the tree's IRs and
    # specs and a generated family (31281 expressions, 13769 of them changed by the pruning):
    # equal on each, the input tree unmodified. Outside that set one input differs: an attribute
    # chain of 250 to 980 components made main's deep copy raise `RecursionError` out of the
    # gate, and is now read and refused as an unresolved input (a round-3 reviewer's
    # measurement; no such chain is in the tree). The digest main 68692c3c shipped is kept.
    "execute-20@68692c3c": "519eb9f0d784cb08762164dc9150520e21357315dcfab38085ae4f1e9a1c7610",
    "execute-20": "c461a0027e23fa96f0751a98113d86979099a3d80f6a59a5630e72f249bf92aa",
    # execute-21 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "execute-21": "ba611d7a69b8a38610f0923956160c63aea182c2072247feb108da90e0162bc3",
    # execute-22 (issue #644 P4b, the harness side): the capture-group case of the harness suites, the evidence entries and `restart_point.*` on an `infrastructure` IR, the `zero_extent` line, and §1 to §4 and §6 of the controlled spec seeded to the harness producer.
    # execute-22 re-pinned in place by issue #644 P5a: the slice gains the netcdf output format's
    # records (no target selects it), and no json-target node's bytes move.
    "execute-22@ed14bd25": "9a21a24c41de2da81d30005aa7e6e90677f635fc77cdbeb4a1f93d95cec91710",
    # execute-22 re-pinned in place by issue #644 P5b: `tools/backends/output_format/netcdf/store.py`,
    # a member of this tuple, refuses a record dimension that is not unlimited and a negative or
    # out-of-order step; no node of this host's workspace is certified at this version
    # (66d77304's selection, 2026-11-16).
    # The digest `execute-22` shipped with at 66d77304:
    "execute-22@66d77304": "c22f5e7cf3ef798640047ce9d2e96322a4e64534c74793dcfec02ffc48062bf8",
    # execute-22 re-pinned in place again (the R3 stop of issue #644): `_execute_inproc` names the
    # build-runtime library's reason (a timeout) for a quality-check re-run it stopped, in
    # trial_meta.json#failure_excerpt, and for a run it stopped, in the operator's log; only a
    # failed attempt's text moves, and no key (keys hold the version label, not this digest).
    # The digest `execute-22` shipped with at 2b60b8c4:
    "execute-22@2b60b8c4": "7e164fc524b7025f839e59af008497e22810ae11700251683070e0bb97f090ad",
    # execute-22 re-pinned in place by issue #643 PR-1, behaviour-preserving: `tool_run_program`,
    # `tool_run_quality_checks` and `_run_command` lose argument refusals no caller reaches (the
    # conductor and the wrapper compose every argument), `_require_build_execute` its pre-check,
    # and `tools/primary_evidence.py` the case-file writer's case-id token refusal, which the
    # Compile gate (`_validate_case_ids`) applies to every IR that reaches Validate. A run's argv,
    # its case files and its record do not move. (Measured by diffing `execute_tuple()` against
    # main 31dfcbf1's: those five rows and no other; review round 1 then corrected two
    # docstrings of `tools/remote_execution.py`.) The digest `execute-22` shipped with at
    # 31dfcbf1:
    "execute-22@31dfcbf1": "786b9f363017168893cc886ecbee5a155154500da3ec50d004cce0984b0ed57c",
    # execute-22 re-pinned in place by issue #643 PR-5, behaviour-preserving: `_execute_inproc`
    # loses its refusal of a Build with no checked binary (WC5-04; the stamp requires
    # `bin_checked/<exe>` when the compiler declares checked flags), the RuntimeError wraps of
    # the case-file writers' `PrimaryEvidenceError` (WC5-05/06; the same rc 1 fail_closed with
    # the owner's message), `trial_meta.json#repo_revision` (WC5-19, no reader) and the arm of
    # the retired exit code 4, which no gate answers since PR-4; `_author_quality_check` loses
    # `state_agreement_applies`, a restatement of the shape's status (WC4-65b, no reader). A
    # run's argv, case files, status and shapes do not move. (Measured by diffing
    # `execute_tuple()` against main ed5b95e2's: those two rows and no other.) The digest
    # `execute-22` shipped with at ed5b95e2:
    "execute-22@ed5b95e2": "66ccc17eaea8853193d785e871de1a0d0680135518f123bd5ff0c634d1242e89",
    # execute-22 re-pinned in place by issue #643 PR-6, behaviour-preserving:
    # `tools/primary_evidence.py` loses the evaluator's re-checks of Compile-gated fields (U34),
    # its copies of runner_ir's reserved-name and procedure-function sets (U35), the retired
    # `source` key refusal (U36) and `comparand_evidence_sha256` with the `evidence` field it fed
    # (PE-021, no reader); `Conductor._shape_state_agreement` stops passing that field. On every
    # IR the Compile gate admits, the evaluator's records and the case payloads are identical
    # (15,000 mutants, 2,292 gate-clean, against main efbf8454), and a shape with no capture
    # still ends `unevaluable`. (Measured by diffing `execute_tuple()` against main efbf8454's:
    # those two rows and no other.) The digest `execute-22` shipped with at efbf8454:
    "execute-22@efbf8454": "34e2125490ad2ae1baab7477eb8c8ba3be17f3dfea1a1d893f31851f35133f91",
    # execute-22 re-pinned in place by issue #674 (operator decision O4, 2026-11-18):
    # `_author_quality_check` takes the serial reference re-run's own `ok` (`reference_ok`) and
    # its status requires it, and `_execute_inproc` passes it and names a re-run that exited
    # non-zero in trial_meta.json#failure_excerpt; its comment on the post-execute gate no longer
    # says the gate reads quality_check.json. A run whose re-run exits 0 writes the same
    # records (quality_check.json gains no key); one whose re-run exits non-zero already failed
    # on every declared target (each later shape's row is `not_run`), and on a target with no
    # further shape the post-execute gate's `ok` member refused it. No certified Validate output
    # changes status. Round 1 of its review also deleted `build_execute.quality_check_preset`
    # (`tools/backends/build_system/make/execute.py`), the deleted validator reader's preset
    # match, which no non-test code called, and reworded the comment of `build_runtime._run_command`
    # that named it; neither changes a command or a record. (Measured by diffing
    # `execute_tuple()` against main 8adea1c4's: those four rows and no other.) The digest
    # `execute-22` shipped with at 8adea1c4:
    "execute-22@8adea1c4": "b1f87278a22c0ebf72c53d58677822a6d703ecfc0a162769777b6def2c20a238",
    # execute-22 re-pinned in place by issue #680 PR-3: `Validate.execute` runs and compares a
    # declared oracle (`Conductor._compare_with_oracle`, `_oracle_disagreement_report`, rows added
    # with `tools/oracle.py` and `Conductor._oracle`), and evaluates the verdict before it writes
    # it. A node that declares no oracle — every node in the tree — runs the same commands and
    # writes the same records; a node that declares one has a new validate key (the member's
    # `use`, `oracle.ORACLE_USE_VERSION` 3), so no Validate certified before compared it. The
    # digest `execute-22` shipped with at 0260f5ba:
    "execute-22@0260f5ba": "f76069607d72f9416d5b4b4f2e6aea74ae4d68559241dd90e70c084d6aae6661",
    # execute-22 re-pinned in place by issue #690 PR-2, comment-only: the module docstrings of
    # `tools/backends/parallel/{mpi,cuda}/execution.py` cite "its controlled_spec §3.3" for the
    # target's harness instead of a sample harness id. (Measured by diffing `execute_tuple()`
    # against main 05e839e3's: those two rows and no other.) The digest `execute-22` shipped with
    # at 05e839e3:
    "execute-22@05e839e3": "4ae0b95b6820f77832ee6670497811d3ddba17145f01cb5037ef5db8e76c0304",
    # execute-22 re-pinned in place by issue #696 PR-1, for the `tools/remote_execution.py` change
    # of build-5's entry, and the `slurm` package's `job_submit` module and docstring
    # (`launch_declarations`): the job is submitted with `sbatch` and polled with `scontrol`
    # instead of run under `srun`. A `none` site's job runs and is read as before, and a site and
    # a job are in no key. (Measured by diffing `execute_tuple()` against main 8694434f's: those
    # three rows and no other.) The digest `execute-22` shipped with at 8694434f:
    "execute-22@8694434f": "692592d3358d609bfbea204da1c3f02cd783d8bc01459986878039ad4c5d32a7",
    # execute-22 re-pinned in place by issue #696 PR-2, for the `tools/remote_execution.py` change
    # of build-5's entry, and `Conductor._execute_inproc` composing its two jobs' requests as
    # functions of the job directory for that adoption, and review 1's, 2's and 3's fixes named
    # at build-5. (Measured by diffing `execute_tuple()` against main 37db7547's: those two rows
    # and no other.) The digest `execute-22` shipped with at 37db7547:
    "execute-22@37db7547": "af0e2ff111d5e18826a184d03374cd8dc2036b026cd7724fd8b01aa05c6e4969",
    # execute-22 re-pinned in place by issue #700 PR-1, for the `tools/host_execution.py` change
    # of render-22's entry (a combination's launch environment merges its members'; a one-member
    # value's is the one it was), and for `Conductor._execute_inproc` naming the document of the
    # member that declares the device trace in its trace-failure message, which for a one-member
    # value is the value itself. (Measured by diffing `execute_tuple()` against main 8d4419a9's:
    # those two rows and no other.)
    # The digest `execute-22` shipped with at 8d4419a9:
    "execute-22@8d4419a9": "8de9817fbc6f6bc320814895c97c4398c0c5388ae48325e6832884304f3550f9",
    # execute-22 re-pinned in place by issue #700 PR-2: the `mpi` and `cuda` launch environments
    # lose their refusal of a thread count above one (the launch gate refuses such a count before
    # anything runs), `openmp` declares `RUNS_THREADS`, and `tools/host_execution.py` routes the
    # count by it; every checked-in profile's launch shapes and serial environment are unchanged.
    # `TargetProfile.thread_count_observable` moves by its docstring alone. (Measured by diffing
    # `execute_tuple()` against main ee52b1d8's: those five rows and no other.)
    # The digest `execute-22` shipped with at ee52b1d8:
    "execute-22@ee52b1d8": "b5417e951b1b2f9cc31de010faafe132fcd3afddbb3eedd44dd1c6af65d1a6bb",
    # execute-22 re-pinned in place by issue #700 PR-3 (issue #337), for the
    # `tools/host_execution.py` change of render-22's 7e2dcde0 entry and the `mpi` launcher
    # module, whose `launch_canary_problem` takes the rank count it checks (the local startup
    # probe passes `LAUNCH_CANARY_RANKS`, as it checked before). (Measured by diffing
    # `execute_tuple()` against main 7e2dcde0's: those two rows and no other.) V-a: every (target,
    # node, step) selection of the operator's tree is byte-identical before and after (500 rows);
    # V-h: the Build and Validate.execute requests of a target without a launcher at a remote
    # site, none and slurm, render the same job script and `request_sha256`.
    # Within PR-3 the digest moved once more, for `host_execution.py`'s docstring (review 1);
    # the evidence above was re-taken at the branch head.
    # The digest `execute-22` shipped with at 7e2dcde0:
    "execute-22@7e2dcde0": "6d8a0ad19dc63a7a64217e8af1b2b85dcb1cc4b040e50dfbfed7aa7fefcc2d95",
    # execute-22 re-pinned in place by issue #705 PR-1: `Conductor._execute_inproc` starts the
    # post-execute validator by its path under the framework root, and `tools/primary_evidence.py`
    # gains `--repo-root` in its `main()` — the profile of `--target` is read from the Project
    # that holds the run instead of the tool's own checkout. No function the host evaluates
    # predicates with changes, and nothing under `tools/` or `skills/` calls `main()`.
    # (Measured by diffing `execute_tuple()` against main 5cc1099c's: those two rows and no
    # other.) The digest `execute-22` shipped with at 5cc1099c:
    "execute-22@5cc1099c": "8aa5466068a4e4be8fa78d5551da022c46351900e0d7cef649dcc1a640926b4e",
    # execute-22 re-pinned in place by issue #709 F-1: the oracle comparison leaves continuation
    # cases out (`tools/oracle.py` `compared_cases`; `Conductor._compare_with_oracle` runs the
    # plan's cases and compares in them alone through `Conductor._shape_state_agreement`'s
    # `cases`, which `tools/primary_evidence.py` `evaluate_primary_predicates` takes as
    # `only_cases`). Not bumped, as `ORACLE_USE_VERSION` is not (see its comment):
    # no node that certified under `ORACLE_USE_VERSION = 3` compared a continuation case (such a
    # node stopped `oracle_unevaluable` on every run), and for every other node the cases run
    # and compared are unchanged, so no certified output changes meaning.
    # (Measured by diffing `execute_tuple()` against main 031178f0's: those four rows and no
    # other.) The digest `execute-22` shipped with at 031178f0:
    "execute-22@031178f0": "7e150ed5cbf2529e81dda1a6299d66ab14d3aa2762d21edd1b075867f78b78ce",
    # execute-22 re-pinned in place by issue #709 F-1b: `tools/primary_evidence.py`
    # `_unbound_extent` (gate (c), and the extent of a state no entry running the case binds in
    # `evaluate_case_inputs`) also resolves a `shape_expr` token as the case's scalar `derived`
    # value where no entry's rank-0 dummy names it. Not bumped: on an IR the previous
    # rule admitted the case payloads are unchanged (the measurement at compile-docs-38's
    # 3a60cdbe entry), so no case file and no run of a certified node moves; an IR only the new
    # rule admits was refused at Compile before and has no certified output. (Measured by
    # diffing `execute_tuple()` against main 3a60cdbe's: that row and no other.) The digest
    # `execute-22` shipped with at 3a60cdbe:
    "execute-22@3a60cdbe": "daf2e8b51c121f33adce87ab6a8d55c112c5592a36d5429962863ede9abab4ea",
    # execute-22 re-pinned in place by issue #716 F-1b (operator decision D3, 2026-11-23):
    # `tools/primary_evidence.py` gives a coordinate its own `rank` (`coordinate_ranks`, read by
    # the evaluator, the static ranker, the count check and the expansion of `derived`) and adds
    # `take` (grammar 8). Not bumped: on every IR the previous rule admitted the case files are
    # byte-identical (the measurement at compile-docs-38's a72f9f3c entry), so no case file and
    # no run of a certified node moves; the predicate records move only by `grammar_version`,
    # which verdict-21 carries. (Measured by diffing `execute_tuple()` against main a72f9f3c's:
    # that row and no other.) The digest `execute-22` shipped with at a72f9f3c:
    "execute-22@a72f9f3c": "ca86ccd2ed12cd0bae952ad28b13a00fce1c02092f5e9ae78a9b86f554350da2",
    "execute-22": "18f0f3fc0f977883d4523f3772fd5cb9c396afb646eaa1b419f657e2559bfc64",
    # execute-23 (issue #725; issue #724's plan, PR-1): `tools/primary_evidence.py`
    # `evaluate_primary_predicates` evaluates only the binds a predicate's `expr` reaches
    # (`reached_binds` over the unpruned references), so a bind that enters no value can no
    # longer fail a predicate no source can satisfy. Bumped, not re-pinned: the file is a member
    # of this tuple and the version string costs only the re-run the verdict-22 bump already
    # owes (`Validate`; no case file moves, `Compile` and `Generate` keys are untouched).
    # (`execute_tuple()` against main 7496ad67's: the `tools/primary_evidence.py` row and no other.)
    "execute-23": "dd1c60bff92056d8530dd5eaad8eeaf3bf8888008d3e55eef61d51b2dfe9177a",
    # execute-24 (issue #724 PR-2): `Conductor._execute_inproc` stops naming `validate.judge` in
    # its docstring and comments, the substep being deleted. Bumped rather than re-pinned: the
    # validate tuple moves anyway (its two judge members leave it, decision O10), so the version
    # string costs nothing more. (`execute_tuple()` against main fd4f3619's: the
    # `Conductor._execute_inproc` row and no other.)
    "execute-24": "bead4eb42863decc107ac0d4aaae10c50ccd57de894374445f2d7d6391c7c877",
    # execute-25 (issue #724 PR-3, 2026-11-26): `tools/external_library.py` `facts_text`'s docstring names the Compile and Generate leaves that
    # read the block instead of the deleted judge. Comment-only; bumped rather than re-pinned
    # because PR-3 re-derives every row from `Generate` anyway, so the version string costs no run.
    # (`execute_tuple()` against main 4b5e9ca1's: the `libraries: tools/external_library.py` and
    # `capture store: tools/capture_store.py` rows and no other; the second is render-23's edit.)
    # execute-25 re-pinned in place by issue #726 change 2 (issue #750 PR-5, decision OQ-4 (a)):
    # `tools/primary_evidence.py` `_evaluate_case` gives a `derived` entry with no finite value
    # `REFUSAL_STAND_IN` on a case only `xfail` tests target, where it raised before. Not bumped:
    # an IR on which it raised could not pass `Compile.static`, so no certified row executes
    # differently; `evaluate_case_inputs` is byte-equal on every `spec.ir.yaml` of both States.
    # (`execute_tuple()` against main 5ea8e52a's: the `tools/primary_evidence.py` row and no
    # other.) The digest `execute-25` shipped with at 5ea8e52a:
    "execute-25@5ea8e52a": "f828e7c27de98b883cb9e1f3961d6974a2c57a79c8f64220819739a56c0cefbc",
    "execute-25": "b465d21e28c0e6add008fbf99031b3e6291e4458bdaecf6d3c6a35198e59da9e",
    # execute-26 (issue #764 PR-1): every local run of a built binary runs under the host-run
    # head (`Conductor._host_run`) — its own shape directory read-write, its binary's directory
    # and the IR directory read-only, the wrapper's base environment declared and the loader
    # overlay laid over it — but a device class's; and a run whose directory holds an entry that
    # is neither a regular file nor a directory fails (`_run_dir_entry_refusal`). Bumped: what a
    # run may read, its environment and its pass condition changed, so every certified row
    # re-runs `Validate` alone (no leaf is part of it). (`execute_tuple()` against main
    # 899d7741's: `Conductor._execute_inproc` and `Conductor._compare_with_oracle` changed, the
    # `host run: *` rows and `workflow_conductor._run_dir_entry_refusal` added, no other.)
    # The digest `execute-26` shipped with at 13af67c8:
    "execute-26@13af67c8": "b853b5aafd15a49f87e53ed2c15b9936cc614636e7a1d5c7287ef65f58d4a90e",
    # execute-26 re-pinned in place by issue #769 (lint left `Generate.gate`): `orchestration_runtime.wrapper_toolchain_ro_roots`'s docstring stops naming the linter
    # among the programs a wrapper run starts. Docstring only.
    # The digest `execute-26` shipped with at 2da7a66e:
    "execute-26@2da7a66e": "048d38fa31f77cf4a56d003f8b7230dc12145c0065c8c815afecdc019141e669",
    # execute-26 re-pinned in place by issue #788 §1 PR-1: the second pass's per-shape set-up and
    # outcome leave `Conductor._execute_inproc`'s closures for `tools/case_execution.py`
    # (`prepare_restart`, `fold_continuation`), which also holds the bodies of
    # `Conductor._merge_continuation_captures` and `Conductor._shape_verdict`, now delegations.
    # A move, not a change: the same files are written and moved in the same order, and the run
    # record is built from the same values. (`execute_tuple()` against main 2da7a66e's:
    # `Conductor._execute_inproc` and `Conductor._merge_continuation_captures` changed,
    # `tools/case_execution.py` added, no other.)
    "execute-26": "7a15aa3d356856990b0383668e24d5fbffbf6a0c63b84fe36f036712f1068743",
    # execute-27 (issue #788 §1 PR-2): `tools/case_execution.py` `merge_continuation_captures`
    # refuses a continuation's captures when the first pass wrote any capture under its id, not
    # only a name the move would overwrite, so a forged final record beside a continuation that
    # wrote only its initial one no longer passes the restart test; and `prepare_restart` empties
    # the shape's `restart/` directory before the second pass, so a capture the first pass left
    # there is not moved as the continuation's own (review round 4). Bumped, not re-pinned: the
    # pass condition changed, and that no certified row's first pass wrote a continuation's
    # capture is not something the tuple's members show; the cost is one `Validate` re-run per
    # certified row, which launches no leaf while the row passes. (`execute_tuple()` against
    # the previous pin: the `tools/case_execution.py` row and no other.)
    # execute-27 re-pinned in place by issue #803: `tools/primary_evidence.py` admits to a
    # reduction the value a `take` made of an array it admits, and what is computed from it
    # with no other unadmitted array (`_Taken`, `_carry_mark`), so a reduction over a `take` of a
    # one-cell state is valued where it was refused. The case-file writer evaluates with no
    # captured shape, so no `take` there is marked, and no case file and no run moves.
    # (`execute_tuple()` against main 3887a795's: the `tools/primary_evidence.py` row and no
    # other.) The digest
    # `execute-27` shipped with at 3887a795:
    "execute-27@3887a795": "ba74e0976fcfce1723eb6015af9bc28724e83d9b9223051c6e2a49df8bf49089",
    # The digest `execute-27` shipped with at f67159de:
    "execute-27@f67159de": "f4d6b8456d14d0fb8e22c4e05d7a9855b4475d8dc51fa9987ce06227ca8bf006",
    # execute-27 re-pinned in place by issue #788 §2 PR-0: `tools/primary_evidence.py` takes a
    # dimension that evaluates below 0 as an axis of no element on a case only `xfail` tests
    # target (`_extent_by`), and a coordinate count below 0 the same way (`coordinate_arrays`,
    # which refuses one on any other case, as before). It only admits what
    # was refused, so every case file of an IR it admitted is the same.
    # Measured: over the 1011 IRs of `sample/workspace/ir/`, the SCALE Project's
    # `workspace/ir/` and `tools/tests/data/drive_ir/`, `validate_primary_predicate_schema`
    # (13 refused alike) and, on the 280 with `drive`, `drive_violations` and
    # `evaluate_case_inputs` (34 refused alike) are equal at main f67159de and at this change.
    "execute-27": "240eac511adb76890c25c4e2987698fbef2b36f87ad7797b3bf8f920708c4dbf",
    # execute-28 (issue #788 §2 PR-3): Validate gains `private_verify` — the certified source
    # rebuilt with the node's private suite's cases, run confined and judged against reference
    # values the candidate never sees, after the suite's calibration — and its key gains
    # `source`, `private_suite`, `private_scoring` and `dependencies`. New rows: the substep's
    # body (it lays out the certified `src/` byte for byte), record and suite check. (New on
    # this branch, so re-pinned in place by its review rounds.)
    "execute-28@115bd93f": "f5222ed586c9c38330c0f129650681622f7ce20923613f645da5c73b2abaec3e",
    # execute-28 re-pinned in place by issue #788 §2 PR-4: `private_verify` scores the certified
    # bundle with the suite's driver in place of its runner (`private_suite.driven`), and the
    # suite check is handed whether the leaf writes the runner. A node without a suite, or
    # with one that declares no driver, is scored as before; no node declared a suite at main
    # 115bd93f, so no record it certified is computed differently.
    # The digest `execute-28` shipped with at 0c76f157:
    "execute-28@0c76f157": "169aaf41a5592400fe91cb2cb5704ff9d7d303f997eb814c36d07a4a3380501a",
    # execute-28 re-pinned in place by issue #820: `tools/primary_evidence.py` `state_shape_of`
    # selects the captured arrays of a rank by their declared rank. It is read when a verdict
    # loads its captures and by no writer of a case file. (`execute_tuple()` against main
    # 0c76f157's: the `tools/primary_evidence.py` row and no other.)
    # execute-28 re-pinned in place by issue #816 (W-1): a phase's new name in comments, docstrings
    # and a message; what the transformation produces is the same. The digest at 20ab94c0:
    "execute-28@20ab94c0": "e76d19ec9852a2a30a9aa6d8c22c732d94532eee59e23a6cdc2abf27ef758dae",
    # execute-28 re-pinned in place by issue #816 (W-2a): the review's new name in a docstring of
    # `tools/external_library.py`; what the transformation produces is the same.
    # The digest at 6518d36b:
    "execute-28@6518d36b": "9956d4b5819485d193e5fd2dfaf7c8ff47cecafa867174ac6efbce293d7cdf74",
    "execute-28": "778b05b89d794ddc26e529d0675aeec1fd3352fd22b8922cc8caf4dbbacdfe28",
    # execute-29 (issue #816, W-2b): a run is handed the case files and no IR, and the quality check
    # runs in the build tree.
    # execute-29 re-pinned in place by issue #816 (W-2c): `trial_meta.json` records the run's
    # `ir_ref`, which the semantic validator reads in place of the pipeline's lineage. What a run
    # computes and its verdict are the same, and a run that records none is read as before: a
    # pipeline holds the runs of more than one contract only under the W-2c generate key, which
    # no earlier source carries. The digest at 617b2288:
    "execute-29@617b2288": "02113eea14f43d24784b40c51573438b6b7687b5bf152ee43d4f3e7854ca92b8",
    # execute-29 re-pinned in place by issue #816 (W-3): the gates and the evaluator read the tests
    # of origin `review` beside the derived ones, and the private suite's check refuses an id under
    # the prefix `review_` those tests reserve; on a contract with no review test, and a suite with
    # no such id, what is produced is the same. The digest at e9418c97:
    "execute-29@e9418c97": "dbe71fb5e8baca25e06337316935e7aa2c455269e761f418c1191002882b089f",
    "execute-29@e54e7b8b": "e713819c23a6395de8fecf36c94a6607c2c9ae2bfe84fa3b11750569937909f3",
    # execute-29 re-pinned in place by issue #816 (W-4a): `trial_meta.json` names the source and
    # the contract it ran (`source`, `contract`), and a failed test's `failure_excerpt` is the
    # notice of the failed tests (`_failed_test_notice`), bounded case by case rather than by its
    # tail (round 1 U1). What a passing run certifies is the same.
    # Numeric capture validation visits plain int and float list elements inline.
    "execute-29@76d91ef5": "f1aa101dc41fc2dabbdaae16a41748f90ffa11f5daed19cbcbf5975637d6b7c2",
    # execute-29 re-pinned in place by issue #816 (W-5b): `tools/primary_evidence.py` gains the
    # `pending` field of the comparand resolution and of the cross-target agreement, on which no
    # Validate.execute or verdict output depends (readiness and the run's record read it); what
    # a run produces is the same. The digest at 665191a2:
    "execute-29@665191a2": "4ad12683dc95cb2a9c01d93d9e37055344c00945a69774feadaddbafd5266f33",
    # execute-29 re-pinned in place by issue #816 (W-6): `_execute_inproc` drops the arm for
    # the validator's exit code 5, which `--stage post_execute` never answered (only
    # `--stage post_build` did, and the code is deleted); what a run produces is the same. The
    # digest at 7ddcd41b:
    "execute-29@7ddcd41b": "1cebdc63a7add7ef12011ff5d678de598aeed18cb9a7f16403d1bd9128673bde",
    "execute-29@076d3fe9": "cb47ad13c4255a860dc42d1bb9e95178be7fc239e05131205a6fe678456ca008",
    # execute-29 re-pinned in place by issue #816 (stage D-1): a run that did not exit 0 records
    # `trial_meta.json` with `runtime_error` and the host's notice of the case it ended in
    # (`_runtime_error_notice`), where it recorded none. A run that exits 0 is executed and
    # recorded as before, so what a passing run certifies is the same; a failed run certifies
    # nothing and no key selects it. The digest at 076d3fe9 is kept above. Re-pinned again in
    # round 2 of its review, on the same ground (only a failed run's notice changes): the
    # notice drops the run's standard error, and a run refused for an entry of its directory is
    # not read for the case it ended in, and the case a run ended in is the first whose final
    # record does not read (an incomplete netcdf case file is not finished). Re-pinned in round
    # 3: every run record also names its orchestration (`trial_meta.json#orchestration_id`, read
    # by the C2 count alone); what a run executes, captures and judges is unchanged.
    # Re-pinned in place by issue #816 stage D-2: a docstring of `tools/primary_evidence.py`
    # names `evidence_predecessors`; nothing it computes moves. The digest at 67808af2:
    "execute-29@67808af2": "50fed2267d10013b69d7edf2fdc2ef94cec64b90a64a5b9ac3d444ec1083d0f5",
    # execute-29 re-pinned in place again (issue #816 stage D-2 round 1, F4): the docstring of
    # `ComparandResolution.pending` names the replaced contract; nothing computed moves. At c51422db:
    "execute-29@c51422db": "4c5e3d09032d253aa5e9eeb3ada526e6eea927ebfe8db8eaefc26ec27dd5ab01",
    # execute-29 re-pinned in place again (stage D-2 round 2, P-1): the docstring of
    # `ComparandResolution.pending` says the walk passes any status and searches the
    # contract's own version directory; nothing computed moves. At 1aced2a9:
    "execute-29@1aced2a9": "434ac13f1596b512fcccb3865874a8ac309e73aaf5ec3101c95969ada8168869",
    # execute-29 re-pinned in place again (stage D-2 round 3, Q-1): the docstring of
    # `ComparandResolution.pending` says the walk stays within the current contract's spec
    # version; nothing computed moves. At 4d508a6b:
    "execute-29@4d508a6b": "e6d7f134445a6fba3d8255f99b85d4e6ff54b257b50b7f989bbc1fe90e6a803d",
    # execute-29 re-pinned in place by issue #816 stage D-5: `tools/primary_evidence.py`
    # (`_carry_mark`) admits to a reduction an array of no captured shape (a `derived` or input
    # field, a coordinate, another case's array) paired with a `take` of the state whose shape
    # the result has, on a grid of extent 1. It refused that pairing, so a record can
    # only turn from an evaluation error into a value. The digest at 598123b7:
    "execute-29@598123b7": "e4e93d4f4d2fcf6f3fdae12c721aeaf432dae2159b2e252522f175e1e6b71fb9",
    "execute-29@cd2a7462": "ceaa2b30e27caf170760d95324af03b263545730ab903d88e9c3dd3eb98145de",
    # execute-29 re-pinned in place (the TODO "quality-check repair quotes run stderr", on
    # stage D-1's ground): on a node whose runner the host renders, a failed sweep shape,
    # checked row, second pass or serial reference re-run is described by its exit status and
    # the first case with no final record, never its standard error, and a refused
    # run-directory entry's path leaves `error`. `run_failure` exists only on a row whose
    # status is fail, which fails the run, so no certified record carries it and no key
    # selects one; what a passing run executes, captures and judges is unchanged. The digest at
    # cd2a7462 is kept above.
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "execute-29@57d86e80": "730812324c48af9f70e165ed1e62acd6319042973ae21fb0c443b62eba2ac5d5",
    "execute-29@d9317457": "523fab7d180a8f5638ed5e86e040d0ac99cb68e9a06d79badd3091c5630b32af",
    # execute-29 re-pinned in place by issue #865 Part 4: `quality_check.json` records whether
    # the serial reference ran (`reference_ok`), which the route of a failed run reads
    # (`_sweep_value_disagreement`); no gate, verdict or key reads it, the run's status is the
    # same, and a record without it routes as before. `_quality_check_failure_lines` also takes
    # an optional `doc` (a disagreement's deciding rows, for the repair's findings and
    # notice); the run passes none and reads the file as before.
    # A state disagreement's `failures` also name the predicate's `expr`, and its excerpt line
    # quotes it: what the run records and tells a repair grows; no status, gate or key reads it.
    # The digest at d9317457 is kept above.
    # Re-pinned in place (issue #865 Part 5 PR-1): `host_execution.launch_shape` takes
    # `device_trace`, default True, the behaviour every caller of the phase had; only the
    # operator's `run_configuration` passes False. The rest is docstrings (citations of
    # functions no longer in the tree, in `host_execution` and `checked_build`). Nothing the phase
    # produces moves. The digest at fdb94237:
    "execute-29@fdb94237": "4f4a7c45042b1cd57fda4444d6074c0157648b1aee9e25b1d1e1322c18203249",
    # execute-29 re-pinned in place by issue #921: `remote_execution` and `execution_sites` gain the
    # head of a confined command at a site, which no `Validate.execute` command is given, and the
    # site key `confine` that declares it. What the phase produces is the same. The digest at 8f93dea3:
    "execute-29@8f93dea3": "e00adf6f4f753c10b86afcaecf61545beed4da30446765679166fcafd9afc2ea",
    "execute-29": "45adbc8fdf84b1c5c669c858a42b6797aa63cd6acf61445280369d964c504323",
}
PINNED_VERDICT: dict[str, str] = {
    "verdict-1": "06eb14a32fac4eb5353837261702121c19275f1b3cb61aa9d8dc44a7550a31cb",
    # Z6 PR-2 (issue #255): the verdict conjoins `io_contract.primary_predicates`, valued by
    # `tools/primary_evidence.py` from the captures under the run node directory, with the
    # diagnostics predicates; `basis.primary[]` / `basis.corroboration` are new per-test keys.
    # Re-pinned in round 1 before shipping (the version is new on this branch): every
    # interpreter / numpy exception on admitted operands becomes a per-predicate structural
    # record, the operand rule pairs shapes rather than ranks, `at()` reads a case's inputs
    # and coordinates, and a record's `target_cases` must equal its test's.
    # Re-pinned again in round 2: coordinates are expanded to the captured state's shape, a
    # reduction over an unexpanded coordinate field is refused, a threshold must be finite, an
    # empty capture is refused, and the module's own errors are kept verbatim.
    # Re-pinned in round 3 (the sweep commit e3d97b4e broke this pin with a comment and did
    # not re-pin — the suite was red at that commit): `basis.corroboration` gains
    # `unevaluated`, the tree depth is bounded at parse, a predicate reading no captured state
    # is refused, `na_allowed` / `expected_outcome` are refused as primary keys. Round 4: the
    # state-read rule is transitive over the binds `expr` reaches, `unevaluated` covers a
    # secondary-side gap too, the CLI's exit codes hold for an unreadable IR / run directory.
    "verdict-2": "1594ef48dbb275d9ec64d345ebcdf500356f7a1f165740191d9616001260b715",
    # issue #255 (Z6 PR-3): every condition's `quantity` is required (`validate_predicate_schema`),
    # `degenerate_predicate_violations` is deleted for `primary_evidence.coverage_violations`,
    # grammar 2 — `inputs.<path>` may be a rectangular numeric list (an array), a capture carries
    # the variables its file holds and `initial` is None where no `initial/` capture exists
    # (a variable or capture a predicate names and the case lacks fails that predicate).
    # Re-pinned in round 1 (new on this branch): the coverage gate's scope rule and its re-check in
    # `evaluate_verdict`, a record's `case`, the overflow guard, the initial-capture message.
    # Re-pinned in round 2: the rule is over the cases a corroborant READS (`cases_read` on the
    # record replaces `case`), `per_case` / `na_allowed` must be booleans, one dead check gone.
    # Re-pinned in round 3 (disclosure; comment / docstring wording only).
    # Re-pinned (issue #269), behaviour-preserving for this transformation: `_check_ref` gained
    # the `checks.<id>.status` pin and `CHECK_REF_LEAF`; it runs at `--stage compile` only
    # (its one production caller is `validate_predicate_schema` <- `_validate_test_predicates`
    # <- the compile stage), and `evaluate_verdict` / `evaluate_predicate` / the `primary_evidence` module
    # are byte-identical, so every run's `verdict.json` is unchanged. (The digest was taken
    # after the refusal's return statement was parenthesised for ruff ISC004 — the pin hashes
    # bytes, so a lint-only edit moves it; the first digest of this re-pin never landed.)
    # Re-pinned in round 1: `validate_predicate_schema` refuses a whitespace-padded `ref`
    # instead of validating its stripped spelling (compile-stage only; the evaluator is
    # unchanged).
    # Re-pinned in round 1 (second): `_check_status_condition` pins a `checks` condition's op to
    # `eq` and its value to `CHECK_STATUS_VALUES` at --stage compile; evaluator unchanged.
    # Re-pinned in round 2: the `verdict` arm gets the `checks` arm's tail pin and its two
    # fields' op / value pins; a per-case value map is judged leaf by leaf; `na_allowed` on a
    # status ref is refused; the ordered-op numeric rule stands down on a status ref. All at
    # --stage compile; evaluator unchanged.
    # Re-pinned in round 3: `verdict.failed_checks eq <list of declared ids>` admitted again
    # (origin/main admitted it; round 2 over-refused); comment wording. Evaluator unchanged.
    "verdict-3": "04832862db97fa774546f4689271e6d0e42b09e6f764e95d5adf6c236bcd7897",
    # verdict-4 (issue #284, R4-a PR-2): the derived-artifact author decides a direct
    # dependency's readiness — whether the aggregate is `blocked` — from that dependency's
    # pipelines FOR THE RUN'S TARGET only, and reads its display facts for that target; a
    # dependency validated for another target (or in a pre-target pipeline) no longer counts.
    # The evaluator is unchanged.
    "verdict-4": "6ca012df4f7cee86fc413f1c08d5cae7aa1a2576ece17d86fa0cd6bd11a12dde",
    # verdict-5 (issue #284, R4-a PR-3): the derived-artifact author's direct dependencies and
    # `dependency_set` carry the target's harness (it left deps.yaml and the IR, so the IR's
    # block no longer names it), so an aggregate is `blocked` when the harness is not validated
    # for the run's target. The evaluator is unchanged.
    "verdict-5": "1a84ff04e23f79b8158c9a2a9a6524185cee4de9e7d6fa898a7c8727160f643b",
    # verdict-6 (issue #324, R4-d PR-1): grammar 3 — a primary predicate may read
    # `comparand.initial.<var>` / `comparand.final.<var>`, another target's certified run of
    # the node, evaluated per comparand the validate key bound; every record carries
    # `comparands` and `grammar_version: 3`, `verdict.json` gains `own_verdict`, a cross-target
    # record is no corroborant, and `aggregate_verdict.json` gains `cross_target` for a verdict
    # with one. The tuple gains the comparand selection (`resolve_comparands`, its verdict set)
    # and the aggregate's reader of the cross-target records.
    # Re-pinned in round 1 before shipping (the version is new on this branch): a revoked
    # comparand run is read off `verification_status`, and the evaluator's docstring states
    # what a disagreement actually stops. Round 2: a comparand run must have been judged over
    # this IR (`verdict.json#ir_hash`, which the execute author now writes), passed by the
    # judge when its verdict passed, and `pass` in its validate_meta when it has one; a
    # comparand of another state shape is a `physics` disagreement. Round 3: a passed verdict
    # needs a passing post-judge gate record (validate_meta is written `pass` before the gate).
    "verdict-6": "9808cac8401a744a1739d0fa2ba05a66a54ece50530ef1328c6388ee3d0858a2",
    # verdict-7 (issue #327): grammar 4 — `atan2(y, x)` joins the function table, and every
    # record carries `grammar_version: 4`.
    # Re-pinned by issue #345 PR-1 (not bumped): `resolve_comparands` matches another target's
    # Build under the toolchain identity it was stamped with (`comparand=True`) rather than
    # this host's probe. Wherever that answers another comparand set, the validate key moves
    # through its own `comparand[]` input, so no standing record with unchanged inputs yields
    # another verdict; PR-2 bumps to verdict-8 for its new record field. (Measured by diffing
    # `verdict_tuple()` against origin/main 1b5c30de's: that row and no other.) The shipped
    # digest stays pinned below, so a later version whose `resolve_comparands` source returns to
    # those bytes collides (`test_no_empty_bump_or_silent_revert`). The comparand selection rule
    # itself (`DerivationResolver`'s comparand mode) is outside the tuple and is held by
    # `ResolveComparandsTests`, not by this pin.
    "verdict-7@1b5c30de": "9847c038a082ccae4a3ca3d6f539377a75fbf4e9f937aae0128ea1a7ad478e45",
    "verdict-7": "2ddc3713d10e2a9acfc4fe7cb30e42dc817aedd8d6ec08973c70369412c06acb",
    # verdict-8 (issue #345 PR-2): `resolve_comparands` returns a `ComparandResolution` whose
    # `absent` names every other declared target that is not a comparand and why;
    # `verdict.json` gains `comparands_absent` for an IR with a cross-target predicate, and
    # `aggregate_verdict.json#cross_target` gains `absent`, copied from it.
    # Re-pinned in round 1 before shipping (the version is new on this branch): the
    # `ComparandResolution` docstring names an upstream refusal (`derivation_key_mismatch:ir`).
    # Re-pinned again in round 1: the tuple gains `Conductor._bind_comparands`, which supplies
    # the verdict author's binding and was in no tuple (a mutant emptying its `absent` changed
    # `verdict.json` and left this file green).
    # Re-pinned in round 3: the `ComparandResolution` docstring states which side is stale for
    # `derivation_key_mismatch:ir` and `compile_ir_mismatch`.
    "verdict-8": "40e7bdc9359fdf43b9f8a661f33839fdc7bcf120ed46a85f547710b0045d5659",
    # verdict-9 (issue #383): the verdict evaluates no cross-target comparison — every
    # cross-target record is the `no_comparand` placeholder, an evaluated one is refused,
    # `own_verdict` and `comparands_absent` are gone — and the tuple loses the comparand
    # selection, the binding and the `aggregate_verdict.json#cross_target` author, which no
    # certified artifact carries any more (the agreement is evaluated on demand).
    # Re-pinned by issue #440 (not bumped): the Compile gate ranks every primary predicate
    # statically (`expr_rank`, `_rank_violation`, `_predicate_rank_violation` added,
    # `validate_primary_predicate_schema` calls them, docstrings state it). A `--stage
    # compile`-only edit: `evaluate_primary_predicates`, `_eval_node`, `_call`,
    # `_shape_compatible` and `_scalar` are byte-identical, so no record's value moves.
    # Measured by diffing `verdict_tuple()` against a480284b: the `tools/primary_evidence.py`
    # row and no other. The shipped digest stays pinned (`test_no_empty_bump_or_silent_revert`).
    "verdict-9@a480284b": "4eaaaabfd095b10841108ef2c82084eac4ac86c6c02293b34c00f47dbc39c001",
    # Round 1: the module docstring says the array-valued `expr` refusal names the rank where
    # `_scalar` names the shape (it had claimed the evaluator's wording for all three).
    # Round 3: the docstring names what the gate adds to those messages.
    "verdict-9@7ec49b5c": "bfb50946de87f542065ddf7f7f0e866b1d6dbb67c7e4f7f9cacc8e31b01a9b0b",
    # Re-pinned (issue #445), behaviour-preserving: `tools/primary_evidence.py` loses
    # `_REDUCTIONS`, a module constant nothing read (the evaluator dispatches each reduction by
    # name in `_call`). No record's value moves. The shipped digest stays pinned.
    "verdict-9@146861b1": "3553630cb67af5d397f8f89db68bf1de07949cec298ebc69fbe9e30ec6b6391b",
    # Re-pinned by issue #483 (not bumped): the primary schema gate refuses a predicate whose
    # state reads all sit inside a term constant by form (`effective_names`,
    # `_ConstantByFormPruner`, `_is_literal_zero` added; `validate_primary_predicate_schema`
    # calls them; docstrings state it). A `--stage compile`-only edit: the source of
    # `evaluate_primary_predicates`, `_eval_node`, `_call`, `_shape_compatible` and `_scalar`
    # is byte-identical to 146861b1's, and `predicate_reads_state` differs in its docstring
    # only, so no record's value moves. Measured by diffing `verdict_tuple()` against
    # 146861b1: the `tools/primary_evidence.py` row and no other. A certified IR carrying such
    # a term is refused by the current gate before reuse (`_ir_certification`), never valued.
    # Re-pinned in round 1 before shipping: `X + -X` / `-X + X` fold too (`_negates`).
    # Round 2: `-(-X)` collapses to `X` before the comparison, and the refusal message names
    # the negated-add form.
    "verdict-9": "954dd3143c47cd945f7e48bbac23f859cd0257606daa226c09a2a084bae7a96b",
    # verdict-10 (issue #513): grammar 5 — `transpose(a)`, `flip(a, k)` and `coarsen(a, f)` join
    # the function table (a symmetry pair reads its base through the axis exchange or a mirror;
    # a refinement family restricts its finest level by the block mean), and every record
    # carries `grammar_version: 5`. A bump, as verdict-7 was for grammar 4. Re-pinned in round 1
    # before shipping (the version is new on this branch): `transpose(a, i, j)` exchanges two
    # axes alone, so a stacked `[ncomp, nx, ny]` state's axis exchange is writable. Round 3: the
    # `_RANK_RULES` comment and the module docstring name transpose's axis range among the
    # evaluation errors (comment / docstring only; no record's value moves).
    "verdict-10@62f1bc76": "565659840661d2cc65fef640ca9b86fd5446503a36a41f6e3038d0c621a8571d",
    # Re-pinned by issue #532 (not bumped): the primary schema gate resolves an own-case
    # `inputs.<path>` in the cases the predicate's scope evaluates it in (X under `case: X`)
    # rather than in every target case, as `_predicate_rank_violation` already ranked it. A
    # `--stage compile`-only edit: `evaluate_primary_predicates` and the evaluator it calls are
    # untouched, so no record's value moves. The shipped digest stays pinned.
    "verdict-10": "612e17b631d6b1e514a2dbda306a3b98557b5b592b59ca2a794d4d544025d3c0",
    # Issue #567: `cases_read` lists the cases a predicate VALUES — references from
    # `effective_names`, binds followed only when `expr` (pruned) reaches them, the walk shared
    # with `predicate_reads_state` — and every primary record's `cases_read` comes from it.
    # A bump, not a re-pin: live records' lists move (the #532 precedent moved none) — 216 IR
    # predicates in 3 IRs, which on disk are 504 records in 7 `verdict.json` files (72 each:
    # swe2d `20261029_001` and channel `20261029_001` on fortran_cpu / fortran_cpu_mpi /
    # cpp_gpu, and channel `20261025_004` on fortran_cpu under pipeline
    # `shallow-water2d-channel_20261025_001`), measured by os.walk over `workspace/pipelines`
    # matching each run's `lineage.json` `ir_ref` at 93be8321 (review round 2; round 1's
    # "432 in 6" matched pipeline directory NAMES and missed the renamed lineage, and round 0's
    # "216 live records" counted IR predicates). Over all 585 `verdict.json` the state-read rule
    # moves 556 records in 15 files: those 504, plus 52 in 8 files of three advdiff1d IRs today's
    # schema gate refuses (re-measured the same way at a1ec27c1, review round 3).
    # Re-pinned in place before shipping (round 1): `cases_read` takes the snapshot schema's
    # state names and counts only captured STATE reads that enter the value — an own-case
    # read values the cases the scope evaluates, an `at('<case>').<point>.<var>` read values
    # that case; `inputs`, time, coordinate and `comparand.` reads value no case. Re-pinned
    # again in round 2 (message only): the "has no host-evaluated corroborant" remedy says an
    # entry whose expr or bind does not parse, or whose scope is malformed, is no corroborant
    # and is repaired rather than joined by a second one.
    # Round 3: a docstring sentence that was inexact about `_predicate_scope` is deleted.
    "verdict-11": "7327cb51dfbf36f29441cf6b918275bdb2bf3b3f2be70e86228d30c6a870b96b",
    # verdict-12 (issue #582): the judging half of the checks module is retired.
    # Re-pinned (the issue's PR-3), behaviour-preserving: a comment in `primary_evidence.py` says
    # a harness self-test writes every declared variable. The digest shipped at bb06b9ef:
    "verdict-12": "0123aff7d06f8acd4092bfc65f6c1e5af794bb1685150b9525e8b9539cb4bfbd",
    "verdict-12@bb06b9ef": "48cf3bbbf0da29c071cf56b0825499548fac7a975562968c86fe386e600e8702",
    # verdict-13 (issue #589, PR-1a): grammar 6 (history / series / derived, smax / smin / ssum,
    # the step capture), the drive model and the case-input evaluator, D7 re-checked on the
    # records; the source / reported / reference classes deleted.
    "verdict-13": "107181f60aaeeb09b035afa064e319cb64afb64b3d705548c78a4421a2d46991",
    # verdict-14 (issue #589, PR-1b): `primary_evidence` reads the driver's series and samples
    # (`_input_paths`, the series loader, the procedure gate, gate (h)). Rows moved, measured
    # against origin/main a55f7390: `tools/primary_evidence.py`, and `tools/verdict_evaluator.py`
    # (its docstring alone).
    "verdict-14": "6cb03ad825ada03b6ace831882eb6bce4a6c27563e78160bb93a8f7b124323e3",
    # verdict-15 (issue #589, PR-3): a one-cell state reduces, and a driver capture with no cell
    # loads; the post-execute gate admits the same capture.
    "verdict-15": "1929577324c3948284fae07a3568ecf1814f88bbb18c2f4c25caf4f74af80d36",
    # verdict-16 (issue #607): a `derived` array takes the state's shape when a predicate reads
    # it, so a reduction over a field of one coordinate values every cell, not refused.
    # Re-pinned for issue #610 PR-B1, NOT bumped: `primary_evidence.py` gains gate (n) and the
    # `distribute` parse, read by `drive_violations` alone. Method (taken at 51ae4f81, re-taken
    # at f205d406): over the same 19 IRs as `render-15`'s, as they stand at 33eaeec8, the
    # reprs of the `drive_model` classes, `state_reads`, `step_series_names` and
    # `predicate_schema_context` the verdict evaluates under are equal by a `git archive
    # 33eaeec8` tree, by this tree, and by this tree with `drive.distribute` added, all under
    # `PYTHONHASHSEED=0` (the set reprs depend on it). Taken three times on this branch, each in
    # place (unshipped): 51ae4f81 (the measurement); 9ec02e88 (the gate-range docstrings of
    # `drive_violations` and `_drive_kind_violations`); 93a732f1 (review round 1: the
    # untargeted-case refusal deleted inside `_distribute_violations`, gate (n)'s body, which
    # `drive_violations` and `distribute_layouts` alone call). The digest `verdict-16` shipped
    # with at 33eaeec8:
    "verdict-16": "06a855ebb07aa7568f0beddee7192811d6b7a9f0294e8e74dfe486b66e18e633",
    # verdict-17 (issue #632, system tier Part 2 P1): `primary_evidence.py` evaluates a
    # continuation case as its base, and gains gate (p), the continuation writer and the start
    # check.
    # Issue #644 Part 3 P3 re-pinned verdict-17 in place (the predicates' captures are read through the capture store; no verdict changes).
    # The digest main b3282e9b shipped is kept, so a revert under this version collides.
    "verdict-17@b3282e9b": "1c567db76c7df37709810a3807c9e8d529d8298b48b66c198103622a0949b4a2",
    "verdict-17": "d23dd1ffdd2a71d52e0fc5747ab210330304b5ee1f9d7ee4317491f229aebb6c",
    "verdict-16@33eaeec8": "6954ae02c413dede59048692c7c58787f322e477a9938afee88fe0f12fbcbb79",
    # verdict-18 (issue #644 P4a): a series is its chunks joined and carries one `t` per row.
    # Re-pinned in place, behaviour-preserving: `effective_names` prunes without deep-copying the
    # parsed expression (`_pruned`, a non-mutating rewrite, replaces `_ConstantByFormPruner`).
    # Its result was compared with the shipped one over every expression of the tree's IRs and
    # specs and a generated family (31281 expressions, 13769 of them changed by the pruning):
    # equal on each, the input tree unmodified. Outside that set one input differs: an attribute
    # chain of 250 to 980 components made main's deep copy raise `RecursionError` out of the
    # gate, and is now read and refused as an unresolved input (a round-3 reviewer's
    # measurement; no such chain is in the tree). The digest main 68692c3c shipped is kept.
    "verdict-18@68692c3c": "2c1862be224006f9ae7e99ba9c63d9ff20d749d3a5480b46dfbab9483d93b32a",
    "verdict-18": "5693e1d0f751d9d73280632f0b82fcda9736091437e23c6d96df31e02962eaa3",
    # verdict-19 (issue #644 P4b): a stride per sampled variable (`drive.history`), restart points as their own records (`drive.restart_points`), grammar 7.
    "verdict-19": "ecb0e2db6e8e3d1b3aa280205e9058f89f49ec2f6315b1d5c305e1e2dce58180",
    # verdict-20 (issue #644 P4b, the harness side): the capture-group case of the harness suites, the evidence entries and `restart_point.*` on an `infrastructure` IR, the `zero_extent` line, and §1 to §4 and §6 of the controlled spec seeded to the harness producer.
    # verdict-20 re-pinned in place by issue #644 P5a: the slice gains the netcdf output format's
    # records (no target selects it), and no json-target node's bytes move.
    "verdict-20@ed14bd25": "33fce73aeb3347208370b46a700b5a1ae000200a2cee845585e20f89cc20d82c",
    # verdict-20 re-pinned in place by issue #644 P5b: `tools/backends/output_format/netcdf/store.py`,
    # a member of this tuple, refuses a record dimension that is not unlimited and a negative or
    # out-of-order step; no node of this host's workspace is certified at this version
    # (66d77304's selection, 2026-11-16).
    # The digest `verdict-20` shipped with at 66d77304:
    "verdict-20@66d77304": "e6af2b212c11122f0ded2ed18dbefaf47671484f01b2a73081f8722180a24013",
    # verdict-20 re-pinned in place by issue #643 PR-1, behaviour-preserving: the member
    # `tools/primary_evidence.py` loses the case-file writer's case-id token refusal (the Compile
    # gate applies the same rule to every IR that reaches Validate); no verdict moves. (Measured
    # by diffing `verdict_tuple()` against main 31dfcbf1's: that row and no other.) The digest
    # `verdict-20` shipped with at 31dfcbf1:
    "verdict-20@31dfcbf1": "ec33f052a7217312b3eee4a04774a00a06ebc211933d146a75e2fa8c561a6def",
    # verdict-20 re-pinned in place by issue #643 PR-3 (operator decision 2026-11-18): the member
    # `Conductor._author_derived_validate_artifacts` no longer folds a ready dependency whose
    # certified verdict does not resolve through `DerivationResolver.select` as `pass` (OR1-87);
    # it folds as `blocked`. Every output certified at this version is unchanged: the census of
    # `docs/design/check_inventory_643/verify/ver_defects.md` item 3 found 0 ready-with-no-fact
    # dependency rows over 876 recorded aggregates. The digest `verdict-20` shipped with at 03643f31:
    "verdict-20@03643f31": "6a8e679f3d71687194e6e84e27f4a10895c6db3def95cc1c762d2972e84ca00e",
    # verdict-20 re-pinned in place by issue #643 PR-5, behaviour-preserving:
    # `_author_derived_validate_artifacts` no longer writes `aggregate_verdict.json`'s
    # `dependency_set` and `dependency_nodes` (WC5-40, WC5-41c; no code or document reads them,
    # and the escalate diagnostician, which is shown the file whole, has no rule naming them)
    # and loses two `except Exception` around a token normalisation that cannot raise and a
    # readiness probe whose raise now ends the attempt fail_closed rather than `blocked` (WC5-41;
    # neither certifies); its comments also stop calling the readiness check the pre_judge
    # substep's (U33, WC5-39: `run_phase`'s pre-launch guard). `aggregate_verdict`,
    # `self_verdict`, `blocked`, `blocking_direct_deps`,
    # `summary.json` and `validate_meta.json` do not move, and no consumer key binds a Validate
    # output hash. (Measured by diffing `verdict_tuple()` against main ed5b95e2's: that row and
    # no other.) The digest `verdict-20` shipped with at ed5b95e2:
    "verdict-20@ed5b95e2": "dd02f3c2f75fec924679d7c319b748f1d7b35a7834feccc4525108d16ff9b87b",
    # verdict-20 re-pinned in place by issue #643 PR-6, behaviour-preserving: the
    # `tools/primary_evidence.py` edits named at execute-22 above (U34, U35, U36, PE-021); every
    # verdict record of a gate-admitted IR is unchanged. (Measured by diffing `verdict_tuple()`
    # against main efbf8454's: that row and no other.) The digest `verdict-20` shipped with at
    # efbf8454:
    "verdict-20@efbf8454": "2e7a0a471203d54aabb53bd3cae9c4166ab37833eb108e9cf889fd51dfb6f211",
    # verdict-20 re-pinned in place by issue #680 PR-3: `_author_execute_verdict` split into its
    # evaluation (`Conductor._evaluate_execute_verdict`, the member now) and the write, which
    # `_execute_inproc` does after the oracle comparison. The document written is byte-identical.
    # The digest `verdict-20` shipped with at 0260f5ba:
    "verdict-20@0260f5ba": "46376f99b2c95312f68a779650ba33d6d4ec20f98502e254bd7f4f7db791e0be",
    # verdict-20 re-pinned in place by issue #705 PR-1, for the `tools/primary_evidence.py`
    # `main()` change of execute-22's 5cc1099c entry. (Measured by diffing `verdict_tuple()`
    # against main 5cc1099c's: that row and no other.) The digest `verdict-20` shipped with at
    # 5cc1099c:
    "verdict-20@5cc1099c": "14827cb21fd16d0de0fd717337390d8f9e6b1f28b8244ad07ea0dcc50d995b31",
    # verdict-20 re-pinned in place by issue #709 F-1, for the `only_cases` keyword that
    # `tools/primary_evidence.py` `evaluate_primary_predicates` gains (execute-22's 031178f0
    # entry): absent, as every verdict caller leaves it, the evaluation is unchanged. (Measured by diffing `verdict_tuple()` against main 031178f0's: that row and
    # no other.) The digest `verdict-20` shipped with at 031178f0:
    "verdict-20@031178f0": "61a8787977b0e2584ce638fd79c327271a361e3c0ba7459a2738b22f46a57cd7",
    # verdict-20 re-pinned in place by issue #709 F-1b, for the `tools/primary_evidence.py`
    # `_unbound_extent` change of execute-22's 3a60cdbe entry: the case values the verdict
    # evaluates predicates under (`_evaluate_cases`) are unchanged on every IR the previous rule
    # admitted, so no verdict record moves. (Measured by diffing `verdict_tuple()` against main 3a60cdbe's:
    # that row and no other.) The digest `verdict-20` shipped with at 3a60cdbe:
    "verdict-20@3a60cdbe": "d395c605b0f7c4b816e31853f6e8ef454aafe0920825ac0763e6faebf092dff7",
    "verdict-20": "38e69d17c1e95f973b5a95c9862e61956b045f1adf6823f5903f2d2041098004",
    # verdict-21 (issue #716 F-1b, operator decision D3): grammar 8 — `take`, and a coordinate's
    # own `rank` — so every predicate record carries `grammar_version: 8`. Measured at main
    # a72f9f3c and at this change over the 715 runs with a verdict (705 certified) of both
    # Projects — every `runs/*/*/verdict.json` under a `workspace/pipelines/*/*/*/lineage.json`,
    # re-evaluated by `evaluate_primary_predicates(ir, run_dir, output_format=<its target's>)`
    # with `netCDF4` importable: with `grammar_version` removed no record differs (2 runs
    # refused with the same message at both). (`verdict_tuple()` against main a72f9f3c's: the `tools/primary_evidence.py` row and
    # no other.)
    "verdict-21": "1419f410d9ae0cca5e132ae3d78e1f10da94b8c97194857c57044a68b504bbb4",
    # verdict-22 (issue #725; issue #724's plan, PR-1): the evaluator skips a bind `expr` does
    # not reach (execute-23's entry). Measured at this change over every run with a verdict of
    # both Projects (every `runs/*/*/verdict.json` under a `workspace/pipelines/*/*/*/lineage.json`;
    # SCALE Project 66 runs and 6,847 records, sample 692 runs and 14,121 records), each against
    # the IR its lineage's `ir_ref` names, in its target's output format, with no comparand (as
    # the verdict author calls it), evaluating with the filter against the same evaluator
    # without it: no record differs (2 sample runs raise the same message at both). The
    # comparand passes are not exercised by that sweep; no stored cross-target predicate has an
    # unreached bind (SCALE 0 of 1,508, sample 0 of 2,013), so the cross-target agreement
    # cannot move either. Against the stored `verdict.json` every SCALE run's
    # `per_test` is equal once `grammar_version` is removed (23 were stored at grammar 7). On
    # the run issue #725 reports (outside both Projects): 181 -> 184 of 184 satisfied.
    # (`verdict_tuple()` against main 7496ad67's: the `tools/primary_evidence.py` row and no
    # other.)
    "verdict-22": "504be2a553dd6a45733369cbe82d35785b9c1aec467473772ebc6e1cd8d24a7a",
    # verdict-23 (issue #724 PR-2): `Conductor._author_derived_validate_artifacts` writes
    # `validate_meta.json` without `judge_command_ref` and with `attempt_count: 1`, the judge
    # whose review the one named and whose launches the other counted being deleted.
    # (`verdict_tuple()` against main fd4f3619's: the
    # `Conductor._author_derived_validate_artifacts` row and no other.)
    "verdict-23": "b2030ee181c01455b240246f40e9654163d84a4197d2737cd9a43dccfdeaf3a9",
    # verdict-24 (issue #724 PR-3, 2026-11-26): `tools/capture_store.py`'s module docstring stops naming the judge's excerpt among the capture
    # store's readers, the judge having been deleted in PR-2. Comment-only; bumped rather than
    # re-pinned because PR-3 re-derives every row from `Generate` anyway (decision recorded in
    # the plan's PR-3), so the version string costs no run.
    # (`verdict_tuple()` against main 4b5e9ca1's: the `capture store: tools/capture_store.py` row
    # and no other.)
    # verdict-24 re-pinned in place by issue #726 change 2 for the same edit and on the same
    # ground as execute-25's entry above. (`verdict_tuple()` against main 5ea8e52a's: the
    # `tools/primary_evidence.py` row and no other.) The digest `verdict-24` shipped with at
    # 5ea8e52a:
    "verdict-24@5ea8e52a": "4ea355849a62f92d9c03c3dcd29aa6247ae5acbf6cd298a658accec7a37243b3",
    # verdict-24 re-pinned in place by issue #803, for the `tools/primary_evidence.py` change
    # its execute-27 entry above describes: it only values what was refused, so a record that
    # evaluated keeps its value.
    # Measured over every run with a verdict of both Projects (every `runs/*/*/verdict.json`
    # under a `workspace/pipelines/*/*/*/lineage.json`; sample 764 runs and 18,564 records,
    # SCALE Project 437 runs and 43,219 records), each against the IR its lineage's `ir_ref`
    # names in its target's output format, main 3887a795's evaluator against this one: no
    # record differs (2 sample runs raise the same message at both). (`verdict_tuple()` against
    # main 3887a795's: the `tools/primary_evidence.py` row and no other.) The digest
    # `verdict-24` shipped with at 3887a795:
    "verdict-24@3887a795": "cbb69c55c7998570dcc1f4f6e8764a008776d8e49c0bb9d4c1da3bea1ae71331",
    # The digest `verdict-24` shipped with at f67159de:
    "verdict-24@f67159de": "f559d27e709d5149311143958127bb74bb079d82afb42f380cab5a96f7a48b31",
    # verdict-24 re-pinned in place by issue #788 §2 PR-0, for the change its execute-27 entry
    # describes. The evaluator's only new reading is `coordinate_arrays` taking a count below 0
    # as 0 cells on a case only `xfail` tests target, where it refused; the Compile gate
    # refused such a count on every IR before this change (the same measurement), so no
    # certified IR's record moves.
    # Measured: over the 1011 IRs of `sample/workspace/ir/`, the SCALE Project's
    # `workspace/ir/` and `tools/tests/data/drive_ir/`, `validate_primary_predicate_schema`
    # (13 refused alike) and, on the 280 with `drive`, `drive_violations` and
    # `evaluate_case_inputs` (34 refused alike) are equal at main f67159de and at this change.
    "verdict-24": "3c81379159b6606bac22cea10c6167f5ff128aaaf71128844f51afc554bcc2f3",
    # verdict-25 (issue #788 §2 PR-3): the aggregate is `blocked` when the run's
    # `private_verify.json` is absent while the key binds a suite, is not a pass, or names a
    # suite other than the key's (`_private_verify_blocker`, a new row). (New on this branch,
    # so re-pinned in place by its review rounds.)
    # The digest `verdict-25` shipped with at 0c76f157:
    "verdict-25@0c76f157": "53b710fb45ab260b02625a88d854dc1edb07963c66a60e5f34f4d8b4f7e45da4",
    # verdict-25 re-pinned in place by issue #820, for the change its execute-28 entry
    # describes: a captured array of no element no longer gives its shape to a rank it is not
    # declared of. It moves the record of a case with a zero extent alone.
    # Measured over the 1454 runs with a `verdict.json` of the sample and SCALE Projects, main
    # 0c76f157's evaluator against this one: none of the 78,218 records differs (2 runs raise
    # the same message at both). (`verdict_tuple()` against main 0c76f157's: the
    # `tools/primary_evidence.py` row and no other.)
    # verdict-25 re-pinned in place by issue #816 (W-1): a phase's new name in comments, docstrings
    # and a message; what the transformation produces is the same. The digest at 20ab94c0:
    "verdict-25@20ab94c0": "fa46594ef2add22bb7d46cedd24d31597dbbe1e0d61a68c696e2d67cd067b4a9",
    # verdict-25 re-pinned in place by issue #816 (W-2b): `tools/primary_evidence.py` writes the case
    # files a run is handed; the verdict half is untouched. The digest at f7576d7b:
    "verdict-25@f7576d7b": "a62f9aefb859a8e03717127e7c7c545b1342a88ddd27030d7ae41264cf6c5ccb",
    # verdict-25 re-pinned in place by issue #816 (W-3): the gates and the evaluator read the tests
    # of origin `review` beside the derived ones, and the private suite's check refuses an id under
    # the prefix `review_` those tests reserve; on a contract with no review test, and a suite with
    # no such id, what is produced is the same. The digest at e9418c97:
    "verdict-25@e9418c97": "aac58bcd429260d6f97f30beeb9c1116aef63de26b9f1730b105bd1fd489a3b9",
    # Numeric capture validation visits plain int and float list elements inline.
    "verdict-25@76d91ef5": "94af55fb4bb8cde6c5bc3db6ef6188019bd69953c111adf55e23976ff8460ec4",
    # verdict-25 re-pinned in place by issue #816 (W-5b): `tools/primary_evidence.py` gains the
    # `pending` field of the comparand resolution and of the cross-target agreement, on which no
    # Validate.execute or verdict output depends (readiness and the run's record read it); what
    # a run produces is the same. The digest at 665191a2:
    "verdict-25@665191a2": "efd66b08e56ce28bf2e331097935b0b1b5ea990e1efd85aa23133ee2c204cd80",
    # verdict-25 re-pinned in place by issue #816 stage D-2: a docstring of
    # `tools/primary_evidence.py` names `evidence_predecessors`; nothing it computes moves. The
    # digest at 67808af2:
    "verdict-25@67808af2": "6529354491d018e84faef821f0d00cad58c8827bd74bbb1f296dc3356458b146",
    # verdict-25 re-pinned in place again (issue #816 stage D-2 round 1, F4): the docstring of
    # `ComparandResolution.pending` names the replaced contract; nothing computed moves. At c51422db:
    "verdict-25@c51422db": "c6c3bbe083d376e8973ca4fc2d08cb4c211ab019d916b28284a3ac349020d598",
    # verdict-25 re-pinned in place again (stage D-2 round 2, P-1): the docstring of
    # `ComparandResolution.pending` says the walk passes any status and searches the
    # contract's own version directory; nothing computed moves. At 1aced2a9:
    "verdict-25@1aced2a9": "36c76205495183092948db5c4f5f3a7530ad7a24257525e95a80adeb9ff28d0a",
    # verdict-25 re-pinned in place again (stage D-2 round 3, Q-1): the docstring of
    # `ComparandResolution.pending` says the walk stays within the current contract's spec
    # version; nothing computed moves. At 4d508a6b:
    "verdict-25@4d508a6b": "4a8ae8a73fe84ce58ca9d6dbe2327fa7c606d0e027c5fd72711b33c65e6f5674",
    # verdict-25 re-pinned in place by issue #816 stage D-5: `tools/primary_evidence.py`
    # (`_carry_mark`) admits to a reduction an array of no captured shape (a `derived` or input
    # field, a coordinate, another case's array) paired with a `take` of the state whose shape
    # the result has, on a grid of extent 1. It refused that pairing, so a record can
    # only turn from an evaluation error into a value. The digest at 598123b7:
    "verdict-25@598123b7": "2d7fb40ca5f21e44cc6f5a9df8da8d4dd7bf1cb99c8b873ceb6143408529c4ff",
    # Re-pinned in place (the host reads YAML through `tools/yaml_cache.safe_load`, libyaml's
    # parser when PyYAML has it): every YAML file of this repository and the SCALE Project
    # parses to equal values under both parsers, so nothing produced from the corpus moves; a
    # document of a shape the two read differently (`tools/yaml_cache.py`) can. The digest at
    # 57d86e80:
    "verdict-25@57d86e80": "ef57e8eeec86fd70f05aaf3fa84d8fcefc152b1f50d08d7b3b5e5352c865f16a",
    "verdict-25": "3a20f2a35d258ff5dc87ebc2404a825ad4e77868f07da04c2867c348636dcbc3",
}


class _DriftCase:
    """One (constant, tuple, pins) triple; `TransformationDriftTests` drives each."""

    def __init__(self, name: str, version: str, tuple_fn, pinned: dict[str, str]) -> None:
        self.name, self.version, self.tuple_fn, self.pinned = name, version, tuple_fn, pinned


def _cases() -> list[_DriftCase]:
    return [
        _DriftCase("TEST_CONTRACT_INLINED_DOCUMENTS_VERSION", d.TEST_CONTRACT_INLINED_DOCUMENTS_VERSION,
                   contract_documents_tuple, PINNED_TEST_CONTRACT_DOCUMENTS),
        _DriftCase("GENERATE_VERSION", d.GENERATE_VERSION, generate_tuple, PINNED_GENERATE),
        _DriftCase("RENDER_VERSION", d.RENDER_VERSION, render_tuple, PINNED_RENDER),
        _DriftCase("BUILD_VERSION", d.BUILD_VERSION, build_tuple, PINNED_BUILD),
        _DriftCase("EXECUTE_VERSION", d.EXECUTE_VERSION, execute_tuple, PINNED_EXECUTE),
        _DriftCase("VERDICT_VERSION", d.VERDICT_VERSION, verdict_tuple, PINNED_VERDICT),
        _DriftCase("SELF_TEST_VERSION", f"self-test-{SELF_TEST_VERSION}", self_test_tuple,
                   PINNED_SELF_TEST),
        _DriftCase("CALIBRATION_VERSION", f"calibration-{CALIBRATION_VERSION}",
                   calibration_tuple, PINNED_CALIBRATION),
        _DriftCase("INTERFACE_VERSION", d.INTERFACE_VERSION, interface_tuple, PINNED_INTERFACE),
    ]


class TransformationDriftTests(unittest.TestCase):
    def test_each_current_version_is_pinned_and_matches(self) -> None:
        for case in _cases():
            with self.subTest(constant=case.name):
                members = case.tuple_fn()
                computed = _digest(members)
                self.assertIn(
                    case.version, case.pinned,
                    f"{case.name} = {case.version!r} has no pin. Add "
                    f"PINNED[...][{case.version!r}] = {computed!r} (its members: "
                    f"{sorted(members)}).")
                self.assertEqual(
                    case.pinned[case.version], computed,
                    f"\n\nThe {case.name} surface moved (recomputed digest: {computed}).\n"
                    "Resolve ONE of two ways:\n"
                    f"  (1) the edit changed what the transformation PRODUCES: bump "
                    f"{case.name} in tools/derivation.py, keep the existing pins, add the new "
                    "one — every derivation key of that phase moves, and every certified "
                    "output of it re-derives on the next run;\n"
                    "  (2) the edit is behaviour-preserving (a comment, a refactor, a message): "
                    f"re-pin PINNED[{case.version!r}] = {computed!r}.\n"
                    f"Members: {json.dumps(members, indent=2, sort_keys=True)}")

    def test_no_empty_bump_or_silent_revert(self) -> None:
        for case in _cases():
            with self.subTest(constant=case.name):
                digests = list(case.pinned.values())
                self.assertEqual(len(digests), len(set(digests)),
                                 f"{case.name}: two pinned versions share a digest")

    def test_the_compile_documents_are_the_ones_the_builder_inlines(self) -> None:
        """The census half for the test_contract pair: the documents pinned here (the four parts of the
        test_contract phase contract since issue #750 PR-3) are exactly
        the static keys of the test_contract producer's context that the prompt drift test does NOT
        pin, and each is read from the path this table names (a renamed file would otherwise
        keep an old pin green over a document nobody inlines any more)."""
        declared = set(ort.PURE_CONTEXT_REQUIRED_KEYS[("test_contract", "generate")])
        self.assertTrue(set(TEST_CONTRACT_INLINED_DOCUMENTS) <= declared)
        builder = inspect.getsource(wc.Conductor._build_leaf_test_contract_context)
        for key, rel in TEST_CONTRACT_INLINED_DOCUMENTS.items():
            with self.subTest(key=key):
                self.assertTrue((_REPO / rel).is_file(), rel)
                self.assertIn(f'"{key}"', builder)
                # The phase document is read through the runtime's table; the other three
                # parts by their literal path.
                self.assertIn(rel if key != "phase_contract_document"
                              else 'WORKFLOW_PHASE_DOC_BY_STEP["test_contract"]', builder)

    @staticmethod
    def _builder_documents(name: str) -> set[str]:
        """The `docs/**.md` documents one `Conductor` context builder names, read from its AST
        in the spellings the builders use (a literal path, a `WORKFLOW_PHASE_DOC_BY_STEP[...]`
        subscript), as `test_leaf_wiring._inlined_repo_documents` reads all of them."""
        import ast
        import re
        import textwrap
        tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(wc.Conductor, name))))
        func = tree.body[0]
        body = func.body[1:] if ast.get_docstring(func) is not None else func.body
        doc_re = re.compile(r"docs/[\w./-]+\.md")
        found: set[str] = set()
        for stmt in body:
            for sub in ast.walk(stmt):
                if (isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                        and doc_re.fullmatch(sub.value)):
                    found.add(sub.value)
                elif (isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name)
                        and sub.value.id == "WORKFLOW_PHASE_DOC_BY_STEP"
                        and isinstance(sub.slice, ast.Constant)):
                    found.add(ort.WORKFLOW_PHASE_DOC_BY_STEP[sub.slice.value])
        return found

    def test_the_parts_on_disk_are_the_documents_the_producer_is_seeded(self) -> None:
        """Issue #750 PR-3: the coverage row of `TEST_CONTRACT_CONTRACT_PARTS`'s `glob`. Every
        `phase_01_test_contract*.md` on disk is a document the producer's builder seeds and this
        module's digest covers, and the two the reviewer's builder seeds are among them. A fifth
        part added under `docs/` that no leaf is seeded and no digest covers is red here; so is
        a part the producer stops being seeded."""
        from tools.tests.framework_fixture import TEST_CONTRACT_CONTRACT_PARTS
        parts = set(TEST_CONTRACT_CONTRACT_PARTS)
        self.assertEqual(len(parts), 4, parts)
        self.assertEqual(parts, set(TEST_CONTRACT_INLINED_DOCUMENTS.values()))
        self.assertEqual(parts, self._builder_documents("_build_leaf_test_contract_context"))
        reviewer = self._builder_documents("_build_leaf_test_contract_verify_context")
        self.assertEqual(reviewer, {"docs/workflow/phases/phase_01_test_contract_ir_schema.md",
                                    "docs/workflow/phases/phase_01_test_contract_verify.md"})
        self.assertLessEqual(reviewer, parts)


# --- the inlined-document census ------------------------------------------------------

#: Every `pure_context` key the launch tables declare, classified. `input`: node input data,
#: hashed per node by the derivation inputs (`phase_derivation_inputs`) or an artifact of an
#: upstream phase whose OUTPUT HASH is; `contract`: a static document or slice pinned by
#: `test_leaf_prompt_contract_drift._contract_tuple` under `LEAF_PROMPT_CONTRACT_VERSION`, and
#: under a phase's reader constant when that phase's reader reads it;
#: `compile-docs`: pinned above under `TEST_CONTRACT_INLINED_DOCUMENTS_VERSION`; `derived`: a
#: host-computed value that is a function of `input` members and the transformation version
#: (not hashed on its own); `same-phase`: an artifact an EARLIER substep of the same phase
#: produced, which the phase's reviewer reads — not a key input of that phase (the
#: key was taken at phase start, before it existed), covered by the phase's own stamp and
#: output hash; `diagnosis`: the escalate diagnostician's, which certifies nothing.
INLINED_DOCUMENT_CLASS: dict[str, str] = {
    "controlled_spec_document": "input",
    "tests_document": "input",
    "deps_document": "input",
    "profile_spec_document": "input",
    "interface_document": "input",             # the compile output hash (`interface`)
    "dependency_graph_document": "input",      # the derived closure signature is hashed
    "dependency_surface_document": "derived",  # each dependency's §5.1, hashed as `dependency_surface`
    # the test_contract output hash; on a default-shape source_review key the contract's cases
    # and review tests (`cases`, issue #816 W-3)
    "ir_document": "input",
    "bundle_document": "same-phase",           # the producer's bundle (the reviewer's subject)
    # The tests a source review proposes, which the test reviewer judges (issue #816 W-3).
    "proposals_document": "same-phase",
    # The tests a generator disputes, which the dispute decider decides (issue #816 W-4b).
    "disputes_document": "same-phase",
    "harness_capabilities": "input",           # `harness.manifest`
    "target_profile": "input",                 # the target profile's hash (`target.profile`)
    # `runner_document` went in issue #816 W-2c: no generator is shown the host's driver.
    # The eight keys `validate.judge` alone declared (`io_contract_document`, the run's six
    # documents and `raw_evidence_excerpt_document`) went with it in issue #724 PR-2.
    "phase_contract_document": "compile-docs",
    # The other three parts of the test_contract phase contract (issue #750 PR-3).
    "ir_schema_document": "compile-docs",
    "test_contract_gates_document": "compile-docs",
    "test_contract_verify_contract_document": "compile-docs",
    "severity_rubric_document": "contract",
    "runner_output_contract_document": "contract",
    "gate_guards_document": "contract",
    # §1 to §4 and §6 of the harness node's own spec (issue #644 P4b): `spec.controlled_spec`
    "controlled_spec_sections_document": "input",
    "diagnosis_document": "diagnosis",
}


class InlinedDocumentCensusTests(unittest.TestCase):
    def test_every_declared_context_key_is_classified(self) -> None:
        declared: set[str] = set()
        for keys in ort.PURE_CONTEXT_REQUIRED_KEYS.values():
            declared |= set(keys)
        for keys in ort.PURE_CONTEXT_REQUIRED_KEYS_BY_SHAPE.values():
            declared |= set(keys)
        self.assertEqual(
            set(INLINED_DOCUMENT_CLASS), declared,
            "a pure_context key was added to (or dropped from) the launch tables without a "
            "row in INLINED_DOCUMENT_CLASS — decide whether it is node input data, a pinned "
            "contract document, a compile-inlined document, or derived, before a leaf sees it")
        self.assertEqual(set(INLINED_DOCUMENT_CLASS.values()),
                         {"input", "contract", "compile-docs", "derived", "same-phase",
                          "diagnosis"})

    def test_the_contract_rows_are_members_of_the_prompt_drift_tuple(self) -> None:
        """A key classified `contract` must be pinned by the prompt drift test's tuple — read
        off that test's `_contract_tuple` source, so a row here cannot claim a pin that
        module does not take."""
        from tools.tests import test_leaf_prompt_contract_drift as drift
        tuple_source = inspect.getsource(drift._contract_tuple)
        expected_member = {
            "severity_rubric_document": "source_review_severity_rubric_section",
            "runner_output_contract_document": "runner_output_contract_document",
            "gate_guards_document": "gate_guards_section",
        }
        contract_keys = {k for k, v in INLINED_DOCUMENT_CLASS.items() if v == "contract"}
        self.assertEqual(contract_keys, set(expected_member))
        for key, member in expected_member.items():
            with self.subTest(key=key):
                self.assertIn(f'"{member}":', tuple_source)

    def test_every_contract_row_a_reader_reads_is_in_that_readers_set(self) -> None:
        """A key classified `contract` is in a reader's digest exactly when that reader is seeded
        it, read off the launch tables (issue #574). A reader is a reading pair, and for
        `source_review.verify` a reviewer shape (issue #750 O20): the by-shape row is the harness
        reviewer's. The converse is what keeps the split worth anything — a table listing every
        member under both source_review readers would pass the first half."""
        from tools.tests import test_leaf_prompt_contract_drift as drift
        member = {
            "severity_rubric_document": "source_review_severity_rubric_section",
            "runner_output_contract_document": "runner_output_contract_document",
        }
        tables = [*(((step, substep), step, keys)
                    for (step, substep), keys in ort.PURE_CONTEXT_REQUIRED_KEYS.items()),
                  *(((step, substep), f"{step}.{shape}", keys)
                    for (step, substep, shape), keys
                    in ort.PURE_CONTEXT_REQUIRED_KEYS_BY_SHAPE.items())]
        seen = set()
        readers = set()
        for pair, reader, keys in tables:
            # The test reviewer is a reader whose contract keys nothing (issue #816 W-3, Q2), and
            # so is the dispute decider (W-4b).
            if (pair not in leaf_contract.WORKSHOP_READING_PAIRS
                    or pair in (("source_review", "confirm"), ("test_contract", "dispute"))):
                continue
            readers.add(reader)
            for key, name in member.items():
                seeded = key in keys
                seen.update({key} if seeded else set())
                with self.subTest(reader=reader, key=key):
                    self.assertEqual(name in drift.READER_MEMBERS[reader], seeded)
        self.assertEqual(seen, set(member))
        self.assertEqual(readers, set(drift.READER_MEMBERS))
        self.assertEqual({k for k, v in INLINED_DOCUMENT_CLASS.items() if v == "contract"
                          and any(k in keys for pair, _, keys in tables
                                  if pair in leaf_contract.WORKSHOP_READING_PAIRS)},
                         set(member))

    def test_the_compile_docs_rows_are_the_pinned_table(self) -> None:
        self.assertEqual({k for k, v in INLINED_DOCUMENT_CLASS.items() if v == "compile-docs"},
                         set(TEST_CONTRACT_INLINED_DOCUMENTS))


if __name__ == "__main__":
    unittest.main()

"""The host-rendered driver, compiled and run (issue #589 PR-1b).

`data/driver_e2e/` holds what a run links against: the certified harness writers with hand-written
reading operations (not a certified source, `harness_read_case/` says why), the toy operations of
`drv_toy_model.*`, and the certified `shallow_water2d@0.4.7` model cut to one `__step`. Each row
drives the real `render_runner`, `write_case_inputs`, the compiler and `evaluate_primary_predicates`
or the captures, and observes what the program wrote. The Fortran rows run wherever the suite does;
the C++ rows need `nvcc` and no device (the toy model is host code).
"""
from __future__ import annotations

import copy
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from typing import Any

import numpy as np
import pytest
import yaml

from tools.tests.target_fixtures import SAMPLE_ROOT, provides_for
from tools import capture_store
from tools import primary_evidence as pe
from tools import runner_ir, verdict_evaluator
from tools.backends.language.cuda_cpp import header as cpp_header
from tools.backends.language.cuda_cpp import runner as cpp_runner
from tools.backends.language.fortran import runner as f_runner
from tools.host_render import RenderError
from tools.tests import netcdf_harness, object_cache, skip_probes
from tools.tests.object_cache import compile_cached as _compile_cached
from tools.tests.yaml_fixtures import load_yaml_fixture

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(__file__).parent / "data" / "driver_e2e"
DRIVE_IR = Path(__file__).parent / "data" / "drive_ir"
CPU = {"hardware": {"class": "cpu"}, "execution": {"threads_per_rank": 1}}
GPU = {"hardware": {"class": "gpu"}, "execution": {"threads_per_rank": 1}}
REAL = {"type": "real", "kind": "dp"}


def _arg(name: str, intent: str, spec: dict[str, Any], dims: list[str] | None = None) -> dict:
    out: dict[str, Any] = {"name": name, "intent": intent, "spec": spec}
    if dims:
        out["dims"] = dims
        out["rank"] = len(dims)
    return out


INT = {"type": "integer"}
LOGICAL = {"type": "logical"}
OPS = {
    "drv_toy__init": [
        _arg("nx", "in", INT), _arg("mode", "in", INT), _arg("n_plan", "out", INT),
        _arg("dt_plan", "out", REAL), _arg("u", "out", REAL, ["nx"]),
        _arg("init_ok", "out", LOGICAL)],
    "drv_toy__step": [
        _arg("nx", "in", INT), _arg("mode", "in", INT), _arg("dt", "in", REAL),
        _arg("t", "in", REAL), _arg("stepno", "in", INT), _arg("u", "inout", REAL, ["nx"]),
        _arg("w", "out", REAL, ["nx"]), _arg("ok", "out", LOGICAL)],
    "drv_toy__apply": [
        _arg("nx", "in", INT), _arg("mode", "in", INT), _arg("a", "in", REAL, ["nx"]),
        _arg("b", "out", REAL, ["nx"]), _arg("c", "inout", REAL, ["nx"]), _arg("s", "out", REAL),
        _arg("ok", "out", LOGICAL)],
    "drv_toy__advance": [
        _arg("nx", "in", INT), _arg("t", "in", REAL), _arg("dt", "in", REAL),
        _arg("u_n", "in", REAL, ["nx"]),
        {"name": "rhs", "spec": {"type": "procedure", "interface": "drv_rhs_proto"}},
        _arg("u_np1", "out", REAL, ["nx"]), _arg("ok", "out", LOGICAL)],
}
PROTOTYPE = {"kind": "subroutine", "name": "drv_rhs_proto", "args": [
    _arg("nx", "in", INT), _arg("t", "in", REAL), _arg("u", "in", REAL, ["nx"]),
    _arg("dudt", "out", REAL, ["nx"])]}


def _api() -> dict[str, Any]:
    return {
        "published_operations": [{"operation_id": op} for op in OPS],
        "module_parameters": [{"name": "dp", "value": "float64"}],
        "interfaces": [{"name": "drv_rhs_proto", "signature": PROTOTYPE}],
        "signatures": [{"symbol": op, "signature": {"kind": "subroutine", "name": op,
                                                    "args": args}}
                       for op, args in OPS.items()]}


def _ir(variables: dict[str, str], drive: dict[str, Any], cases: list[dict[str, Any]]) -> dict:
    return {
        "meta": {"spec_id": "drv_toy", "spec_kind": "component"},
        "public_api": _api(),
        "drive": drive,
        "case": {"test_case_set": cases},
        "io_contract": {"raw_requirements": {"required_evidence": [
            {"artifact": "state_snapshots", "required": True,
             "schema": {"time_variable": "t", "variables": [
                 {"name": n, "shape_expr": s} for n, s in variables.items()]}}]}},
    }


def sampled(variables: Any, path: str = "inputs.every") -> dict[str, Any]:
    """The `drive` keys of a loop fixture that samples every variable and commits its restart
    points at one stride: `history` (a stride per variable) and `restart_points`."""
    return {"history": {v: path for v in variables}, "restart_points": {"every": path}}


def loop_ir(*modes: int, every: int = 2, n_step: int = 4, dt: float = 0.25) -> dict[str, Any]:
    """A loop node: `u` an inout state, `w` a lone out, `ok` the result; one case per mode."""
    drive = {
        "step": {"operation": "drv_toy__step", "result": "ok", "arguments": {
            "nx": "inputs.grid.nx", "mode": "inputs.mode", "dt": "derived.dt", "t": "time",
            "stepno": "step", "u": "state.u", "w": "state.w", "ok": "state.ok"}},
        "loop": {"n_step": "inputs.n_step", "dt": "derived.dt", "t_start": "inputs.t_start",
                 "t_end": "inputs.t_end"},
        **sampled(("u", "w", "ok"))}
    cases = [{"case_id": f"m{m}", "derived": {"dt": dt},
              "inputs": {"grid": {"nx": 3}, "mode": m, "n_step": n_step, "t_start": 1.0,
                         "t_end": 1.0 + n_step * dt, "every": every},
              "initial_state": {"u": [1.0, 2.0, 3.0], "w": 0.0}} for m in modes]
    return _ir({"u": "[nx]", "w": "[nx]", "ok": "scalar"}, drive, cases)


def init_ir(*modes: int) -> dict[str, Any]:
    """A loop node whose `init` writes the loop scalars and the state."""
    drive = {
        "init": {"operation": "drv_toy__init", "result": "init_ok", "arguments": {
            "nx": "inputs.grid.nx", "mode": "inputs.mode", "n_plan": "state.n_plan",
            "dt_plan": "state.dt_plan", "u": "state.u", "init_ok": "state.init_ok"}},
        "step": {"operation": "drv_toy__step", "result": "ok", "arguments": {
            "nx": "inputs.grid.nx", "mode": "inputs.mode", "dt": "state.dt_plan", "t": "time",
            "stepno": "step", "u": "state.u", "w": "state.w", "ok": "state.ok"}},
        "loop": {"n_step": "state.n_plan", "dt": "state.dt_plan", "t_start": "inputs.t_start",
                 "t_end": "inputs.t_end"},
        **sampled(("u", "w", "n_plan", "dt_plan", "init_ok", "ok"))}
    cases = [{"case_id": f"m{m}", "inputs": {"grid": {"nx": 3}, "mode": m, "t_start": 0.0,
                                             "t_end": 0.75, "every": 0},
              "initial_state": {"w": -5.0}} for m in modes]
    return _ir({"u": "[nx]", "w": "[nx]", "n_plan": "scalar", "dt_plan": "scalar",
                "init_ok": "scalar", "ok": "scalar"}, drive, cases)


def call_ir(*modes: int) -> dict[str, Any]:
    """A one-call node: `a` and `c` read, `b` an output with a pre-call literal, `s` its scalar."""
    drive = {"step": {"operation": "drv_toy__apply", "result": "ok", "arguments": {
        "nx": "inputs.grid.nx", "mode": "inputs.mode", "a": "state.a", "b": "state.b",
        "c": "state.c", "s": "state.s", "ok": "state.ok"}}}
    cases = [{"case_id": f"m{m}", "inputs": {"grid": {"nx": 3}, "mode": m},
              "initial_state": {"a": [1.0, 2.0, 3.0], "b": -999.0, "c": [5.0, 5.0, 5.0],
                                "s": -7.0}} for m in modes]
    return _ir({"a": "[nx]", "b": "[nx]", "c": "[nx]", "s": "scalar", "ok": "scalar"},
               drive, cases)


def procedure_ir(expr: str = "inputs.lam * u + sin(t) - 2 ** 2 / max(abs(u), 3.0)",
                 dt: float = 0.5) -> dict[str, Any]:
    """A one-call node over a procedure argument, with the driver's call records."""
    drive = {"step": {"operation": "drv_toy__advance", "result": "ok", "arguments": {
        "nx": "inputs.grid.nx", "t": "inputs.t", "dt": "inputs.dt", "u_n": "state.u_n",
        "rhs": {"procedure": expr, "calls": "state.n_calls",
                "record": {"t": "state.stage_t", "u": ["state.stage_u1", "state.stage_u2"]}},
        "u_np1": "state.u_np1", "ok": "state.ok"}}}
    cases = [{"case_id": "c", "inputs": {"grid": {"nx": 3}, "t": 0.25, "dt": dt, "lam": -2.0},
              "initial_state": {"u_n": [1.0, 2.0, 4.0], "u_np1": -9.0}}]
    return _ir({"stage_t": "[2]", "u_n": "[nx]", "u_np1": "[nx]", "ok": "scalar",
                "n_calls": "scalar", "stage_u1": "[nx]", "stage_u2": "[nx]"}, drive, cases)


def with_dummy(ir: dict[str, Any], dummy: str) -> dict[str, Any]:
    """`ir` with its procedure dummy `rhs` renamed `dummy`, in the signature and the bindings."""
    ir = copy.deepcopy(ir)
    for sig in ir["public_api"]["signatures"]:
        sig["signature"]["args"] = [{**arg, "name": dummy} if arg["name"] == "rhs" else arg
                                    for arg in sig["signature"]["args"]]
    steps = ir["drive"]["step"]
    for entry in steps if isinstance(steps, list) else [steps]:
        entry["arguments"][dummy] = entry["arguments"].pop("rhs")
    return ir


def init_call_ir(*modes: int) -> dict[str, Any]:
    """A one-call node whose `init` writes the state the operation reads."""
    drive = {
        "init": {"operation": "drv_toy__init", "result": "init_ok", "arguments": {
            "nx": "inputs.grid.nx", "mode": "inputs.mode", "n_plan": "state.n_plan",
            "dt_plan": "state.dt_plan", "u": "state.a", "init_ok": "state.init_ok"}},
        "step": {"operation": "drv_toy__apply", "result": "ok", "arguments": {
            "nx": "inputs.grid.nx", "mode": "inputs.apply_mode", "a": "state.a", "b": "state.b",
            "c": "state.c", "s": "state.s", "ok": "state.ok"}}}
    cases = [{"case_id": f"m{m}", "inputs": {"grid": {"nx": 3}, "mode": m, "apply_mode": 0},
              "initial_state": {"b": -999.0, "c": [5.0, 5.0, 5.0], "s": -7.0}} for m in modes]
    return _ir({"a": "[nx]", "b": "[nx]", "c": "[nx]", "s": "scalar", "n_plan": "scalar",
                "dt_plan": "scalar", "init_ok": "scalar", "ok": "scalar"}, drive, cases)


def init_host_loop_ir(*modes: int) -> dict[str, Any]:
    """`init` beside a loop whose count is host data: a refused `init` still takes no step."""
    ir = init_ir(*modes)
    ir["drive"]["loop"]["n_step"] = "inputs.n_step"
    for case in ir["case"]["test_case_set"]:
        case["inputs"]["n_step"] = 3
    return ir


def list_ir(*modes: int) -> dict[str, Any]:
    """The list form: each case to its own entry."""
    ir = call_ir(*modes)
    entry = ir["drive"]["step"]
    ir["drive"]["step"] = [{**entry, "cases": [f"m{m}"]} for m in modes]
    return ir


def list_record_ir(record_first: bool) -> dict[str, Any]:
    """The list form over a procedure record (issue #613): case `c`'s entry is `procedure_ir`'s
    call, recording `n_calls`, `stage_t`, `stage_u1` and `stage_u2`; case `p`'s entry binds no
    procedure, so in case `p` all four are read from the case file — an array record, the rank-1
    record of a rank-0 dummy and the scalar `calls` state. ``record_first`` lists the recording
    entry first."""
    record = {"operation": "drv_toy__advance", "result": "ok", "cases": ["c"], "arguments": {
        "nx": "inputs.grid.nx", "t": "inputs.t", "dt": "inputs.dt", "u_n": "state.u_n",
        "rhs": {"procedure": "inputs.lam * u", "calls": "state.n_calls",
                "record": {"t": "state.stage_t", "u": ["state.stage_u1", "state.stage_u2"]}},
        "u_np1": "state.u_np1", "ok": "state.ok"}}
    plain = {"operation": "drv_toy__apply", "result": "ok", "cases": ["p"], "arguments": {
        "nx": "inputs.grid.nx", "mode": "inputs.mode", "a": "state.stage_u1", "b": "state.u_np1",
        "c": "state.u_n", "s": "state.s", "ok": "state.ok"}}
    cases = [
        {"case_id": "p", "inputs": {"grid": {"nx": 3}, "mode": 0},
         "initial_state": {"stage_u1": [1.0, 2.0, 4.0], "stage_u2": [7.0, 8.0, 9.0],
                           "stage_t": [0.5, 0.25], "n_calls": 9.0, "u_n": [5.0, 5.0, 5.0],
                           "u_np1": -9.0, "s": -7.0}},
        {"case_id": "c", "inputs": {"grid": {"nx": 3}, "t": 0.25, "dt": 0.5, "lam": -2.0},
         "initial_state": {"u_n": [1.0, 2.0, 4.0], "u_np1": -9.0, "s": -7.0}}]
    return _ir({"stage_t": "[2]", "u_n": "[nx]", "u_np1": "[nx]", "ok": "scalar",
                "n_calls": "scalar", "stage_u1": "[nx]", "stage_u2": "[nx]", "s": "scalar"},
               {"step": [record, plain] if record_first else [plain, record]}, cases)


#: The store's group directories under the capture directory, which `Validate.execute` creates
#: before a run (`capture_store.run_dirs`): the harness opens each file relatively.
CAPTURE_SUBDIRS = capture_store.store("json").run_dirs()


def read_series(snap_dir: Path, case_id: str) -> dict[str, Any]:
    """The series of ``case_id`` under ``snap_dir``, its chunks joined by the store."""
    return capture_store.store("json").read_record(snap_dir, capture_store.SERIES, case_id)


class Run:
    """One driver built and run in a temporary directory; `snapshot(name)` reads a capture,
    `series(case_id)` a case's series."""

    def __init__(self, directory: Path, proc: subprocess.CompletedProcess,
                 output_format: str = "json") -> None:
        self.dir = directory
        self.proc = proc
        self.output_format = output_format
        self.snapshots = directory / "run" / "raw" / "state_snapshots"
        self.captures = pe._Captures.of(directory / "run", output_format)

    def snapshot(self, name: str) -> dict[str, Any]:
        return json.loads((self.snapshots / f"{name}.json").read_text())

    def series(self, case_id: str) -> dict[str, Any]:
        return read_series(self.snapshots, case_id)

    def perf(self) -> dict[str, Any]:
        return json.loads((self.dir / "run" / "perf.json").read_text())


_IR_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


def _prepare(tmp: Path, ir: dict[str, Any], case_ids: list[str] | None,
             output_format: str = "json") -> list[str]:
    (tmp / "ir").mkdir()
    (tmp / "ir" / "spec.ir.yaml").write_text(yaml.dump(ir, Dumper=_IR_DUMPER))
    pe.write_case_inputs(ir, tmp / "ir")
    for sub in capture_store.store(output_format).run_dirs():
        (tmp / "run" / "raw" / "state_snapshots" / sub).mkdir(parents=True, exist_ok=True)
    # the first pass: every case that is no continuation (issue #632), in declaration order
    return case_ids if case_ids is not None else [
        c["case_id"] for c in ir["case"]["test_case_set"] if not pe.is_continuation(c)]


#: The serial driver uses the test fixture's single thread. The hybrid matrix
#: below explicitly sets the thread count of each parallel shape it exercises.
_OMP_ENV = {"OMP_NUM_THREADS": "1"}


def _exec(tmp: Path, ids: list[str], env: dict[str, str] | None = None,
          output_format: str = "json") -> Run:
    proc = subprocess.run([str(tmp / "bin"), "--cases", str(tmp / "ir" / "spec.ir.yaml"), *ids],
                          cwd=tmp / "run", capture_output=True, text=True, timeout=300,
                          env={**os.environ, **_OMP_ENV, **(env or {})})
    return Run(tmp, proc, output_format)


#: The harness a Fortran driver is rendered against, by the output format its captures take:
#: `run_fortran` links that harness's hand model (`data/driver_e2e/<harness>_model.f90`).
FORTRAN_HARNESS = {"json": "harness_fortran_cpu", "netcdf": netcdf_harness.HARNESS}


def run_fortran(tmp: Path, ir: dict[str, Any], sid: str = "drv_toy",
                deps: tuple[str, ...] = (), case_ids: list[str] | None = None,
                model: str | None = None, harness: str | None = None,
                output_format: str = "json", rename: str | None = None,
                model_source: str | None = None) -> Run:
    """Build and run ``ir``'s Fortran driver against the harness of ``output_format``
    (`FORTRAN_HARNESS`); ``harness`` is the harness model's source in place of the fixture's
    (`counting_harness`), and ``model_source`` the node model's. The `netcdf` harness takes its library's compile and link words and
    the loader overlay (`netcdf_harness`). ``rename``: the same harness model under another id,
    by text substitution, with the driver rendered for that id and the capability set of the
    sample harness's target (issue #690)."""
    ids = _prepare(tmp, ir, case_ids, output_format)
    sample_id = FORTRAN_HARNESS[output_format]
    harness_id = rename or sample_id
    netcdf = output_format == "netcdf"
    objs = []
    # `-O0`: no row here observes optimised code; the one defect only an optimiser shows (the
    # result reset as a dead store) is `ResultResetOptimisationTest`'s, under its own flags.
    flags = ["-std=f2008", "-O0", "-fopenmp", "-fcheck=bounds"]
    # each source enters the directory just before its own compile (`_compile_cached`)
    for stem in (harness_id, *deps, model or sid):
        if stem == harness_id and (harness is not None or rename):
            text = harness if harness is not None else (DATA / f"{sample_id}_model.f90").read_text()
            (tmp / f"{stem}_model.f90").write_text(text.replace(sample_id, harness_id))
        elif stem == (model or sid) and model_source is not None:
            (tmp / f"{stem}_model.f90").write_text(model_source)
        else:
            shutil.copy(DATA / f"{stem}_model.f90", tmp)
        extra = netcdf_harness.compile_flags() if netcdf and stem == harness_id else []
        _compile_cached(["gfortran", *flags, *extra, "-c", f"{stem}_model.f90", "-o",
                         f"{stem}.o"], tmp)
        objs.append(f"{stem}.o")
    text = f_runner.render_runner(ir, sid, harness_id, target=CPU,
                                  harness_provides=provides_for(sample_id))
    (tmp / "runner.f90").write_text(text)
    try:
        _compile_cached(["gfortran", *flags, "-c", "runner.f90", "-o", "runner.o"], tmp)
    except AssertionError as exc:
        raise AssertionError(f"{exc}\n{text[:3000]}") from exc
    link = netcdf_harness.link_words() if netcdf else []
    _compile_cached(["gfortran", *flags, *objs, "runner.o", *link, "-o", "bin"], tmp)
    return _exec(tmp, ids, netcdf_harness.run_env({**os.environ, **_OMP_ENV}) if netcdf else None, output_format)


def second_pass(ir: dict[str, Any], shape_dir: Path, binary: Path,
                env: dict[str, str] | None = None,
                output_format: str = "json") -> tuple[list[str], list[str]]:
    """`Validate.execute`'s second pass over one execution shape (issue #632), for a test row or
    an evidence bench that judges a whole IR: the real continuation writer reads the shape's
    pass-1 restart points under ``shape_dir``, each continuation runs ``binary`` in a process of its
    own under `<shape_dir>/restart/`, the host's start check is applied, and its captures are
    merged into ``shape_dir`` by the conductor's own helper. Returns the continuation ids merged
    and one line per continuation that was not (no restart point, a non-zero exit, a failed
    start check, a refused merge); both are empty on an IR without a continuation."""
    from tools.workflow_conductor import Conductor
    files, refused = pe.write_continuation_inputs(
        ir, shape_dir, pe.restart_point_reader(shape_dir, output_format))
    problems = [f"{cid}: no restart point: {why}" for cid, why in sorted(refused.items())]
    if not files:
        return [], problems
    rdir = shape_dir / pe.RESTART_DIRNAME
    for sub in capture_store.store(output_format).run_dirs():
        (rdir / "raw" / "state_snapshots" / sub).mkdir(parents=True, exist_ok=True)
    (rdir / "spec.ir.yaml").write_text(yaml.dump(ir, Dumper=_IR_DUMPER))
    merged = []
    for cf in files:
        proc = subprocess.run([str(binary), "--cases", str(rdir / "spec.ir.yaml"), cf.case_id],
                              cwd=rdir, capture_output=True, text=True, timeout=3000,
                              check=False, env=env)
        why = (f"second-pass rc={proc.returncode}: {proc.stderr[-400:]}" if proc.returncode
               else pe.continuation_start_violation(ir, rdir, cf, output_format)
               or Conductor._merge_continuation_captures(rdir, shape_dir, cf.case_id,
                                                         output_format))
        if why:
            problems.append(f"{cf.case_id}: {why}")
        else:
            merged.append(cf.case_id)
    return merged, problems


def run_second_pass(run: Run, ir: dict[str, Any]) -> list[str]:
    """`second_pass` over ``run``'s directory, raising on any continuation it did not merge."""
    env = {**os.environ, **_OMP_ENV}
    merged, problems = second_pass(
        ir, run.dir / "run", run.dir / "bin",
        netcdf_harness.run_env(env) if run.output_format == "netcdf" else env, run.output_format)
    if problems:
        raise AssertionError("; ".join(problems))
    return merged


def _harness_public_api() -> dict[str, Any]:
    spec = (SAMPLE_ROOT / "spec/infrastructure/infra/harness/harness_cpp_gpu/controlled_spec.md").read_text()
    block = yaml.safe_load(spec.split("### 5.1", 1)[1].split("```yaml", 1)[1].split("```", 1)[0])
    return {"module_parameters": block["module_parameters"],
            "signatures": [{"symbol": t["name"], "signature": t} for t in block["types"]]
            + [{"symbol": p["name"], "signature": p} for p in block["procedures"]]}


def run_cpp(tmp: Path, ir: dict[str, Any], sid: str = "drv_toy",
            harness: str | None = None, rename: str | None = None) -> Run:
    """Build and run ``ir``'s C++ driver; ``harness`` is the harness model's source in place
    of the fixture's (`counting_harness`). ``rename``: the same harness under another id, by
    text substitution (issue #690).

    Every source is compiled as host C++ (`-x c++ -include cuda_runtime.h`): the toy model and
    the harness model are host code, and the runner's one CUDA dependency is `cudaDeviceReset`,
    so the device pass adds time and no observation. The real `nvcc` front end on each runner
    shape is witnessed by `test_language_cuda_cpp_runner.NvccSmokeTest.
    test_each_shape_of_driver_passes_the_syntax_stage` and `CppGpuPackageCompilesTest` (both
    `e2e`), and on one shape in the default suite by `NvccSmokeTest.
    test_the_init_driver_passes_the_syntax_stage`."""
    ids = _prepare(tmp, ir, None)
    hid = rename or "harness_cpp_gpu"
    api = json.loads(json.dumps(_harness_public_api()).replace("harness_cpp_gpu", hid))
    harness_text = (harness if harness is not None
                    else (DATA / "harness_cpp_gpu_model.cu").read_text())
    # each stage's files enter the directory just before its compile (`_compile_cached`)
    sources = {
        f"{hid}_model": {
            f"{hid}_model.cuh": cpp_header.render(hid, api, spec_kind="infrastructure"),
            f"{hid}_model.cu": harness_text.replace("harness_cpp_gpu", hid)},
        f"{sid}_model": {
            f"{sid}_model.cuh": cpp_header.render(sid, ir["public_api"], spec_kind="component"),
            f"{sid}_model.cu": (DATA / f"{sid}_model.cu").read_text()},
        "runner": {"runner.cu": cpp_runner.render_runner(
            ir, sid, hid, target=GPU, harness_provides=provides_for("harness_cpp_gpu"))}}
    objs = []
    for stem, files in sources.items():
        for name, text in files.items():
            (tmp / name).write_text(text)
        _compile_cached(["nvcc", "-std=c++17", "-O0", "-I.", "-x", "c++", "-include", "cuda_runtime.h",
                         "-c", f"{stem}.cu", "-o", f"{stem}.o"], tmp)
        objs.append(f"{stem}.o")
    _compile_cached(["nvcc", *objs, "-o", "bin"], tmp)
    return _exec(tmp, ids, {"SPEC2SCIENCE_CUDA_BLOCK": "64"})


#: What `counting_harness` adds to a harness model's `capture_open`: a file
#: `capacity_<case_id>.txt` in the working directory, one `<what> <count>` line each for the
#: restart point capacity, the series capacity and every declared variable's history capacity.
#: The json models read none of the three (their format needs nothing defined up front), so a
#: run is the only witness of what the driver hands over.
_COUNT_FORTRAN = """    block
      integer :: cu, kv
      open(newunit=cu, file='capacity_'//trim(case_id)//'.txt', status='replace', &
        & action='write', form='formatted')
      write(cu, '(A,1X,I0)') 'restart_point', restart_point_capacity
      write(cu, '(A,1X,I0)') 'series', series_capacity
      do kv = 1, size(vars)
        write(cu, '(A,1X,I0)') vars(kv)%name, vars(kv)%history_capacity
      end do
      close(cu)
    end block
"""
_COUNT_CPP = """    {
        std::FILE* cu = std::fopen(("capacity_" + case_id + ".txt").c_str(), "w");
        std::fprintf(cu, "restart_point %d\\nseries %d\\n", restart_point_capacity,
                     series_capacity);
        for (const auto& v : vars) {
            std::fprintf(cu, "%s %d\\n", v.name.c_str(), v.history_capacity);
        }
        std::fclose(cu);
    }
"""


def counting_harness(cpp: bool) -> str:
    """The fixture harness model whose `capture_open` also writes what it was handed
    (`_COUNT_FORTRAN` / `_COUNT_CPP`); `capacities` reads it back."""
    if cpp:
        text = (DATA / "harness_cpp_gpu_model.cu").read_text()
        anchor = "    cap_case = case_id;\n"
        if "<cstdio>" not in text:
            text = "#include <cstdio>\n" + text
        assert text.count(anchor) == 1
        return text.replace(anchor, _COUNT_CPP + anchor)
    text = (DATA / "harness_fortran_cpu_model.f90").read_text()
    anchor = "    cap_case = trim(case_id)\n"
    assert text.count(anchor) == 1
    return text.replace(anchor, _COUNT_FORTRAN + anchor)


def capacities(run_dir: Path, case_id: str) -> dict[str, int]:
    """What `counting_harness`'s `capture_open` was handed for ``case_id`` in ``run_dir``."""
    lines = (run_dir / f"capacity_{case_id}.txt").read_text().splitlines()
    return {name: int(n) for name, n in (line.split() for line in lines)}


def strides_ir(eu: int = 2, ew: int = 3, er: int = 5, n_step: int = 12) -> dict[str, Any]:
    """`loop_ir`'s node with a stride per sampled variable (issue #644 P4b): `u` every ``eu``
    steps, `w` every ``ew``, `ok` not sampled, and the restart points (`u`, `w`) every ``er``.
    At the defaults the steps 1..12 hold every kind of step: none due (1, 5, 7, 11), one
    variable due (2, 3, 4, 8, 9, 10), both (6, 12), a restart point that is no history
    sample's step (5) and one that is (10)."""
    ir = loop_ir(0, n_step=n_step)
    ir["drive"]["history"] = {"u": "inputs.eu", "w": "inputs.ew"}
    ir["drive"]["restart_points"] = {"every": "inputs.er"}
    for case in ir["case"]["test_case_set"]:
        case["inputs"].update(eu=eu, ew=ew, er=er)
    return ir


def _toy_u(k: int, dt: float = 0.25) -> list[float]:
    """`u` (and `w`) of `loop_ir`'s mode-0 case after ``k`` committed steps: `u += dt`."""
    return [1.0 + k * dt, 2.0 + k * dt, 3.0 + k * dt]


class _DriverBehaviour:
    """One language's rows; `build_and_run(tmp, ir)` builds and runs. What each row observes is the captures."""

    build_and_run: Any

    def setUp(self) -> None:  # noqa: N802
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _run(self, ir: dict[str, Any]) -> Run:
        run = type(self).build_and_run(Path(self._tmp.name), ir)
        self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
        return run

    def test_block_first_renders_one_on_the_serial_driver(self) -> None:
        """Issue #610 (B5): `block.<axis>.first` is the block's first global index, `1` on a
        serial or device driver. The toy kernel refuses exactly `mode == 1` (`ok = mode /= 1`),
        so `mode` bound to `block.x.first` captures what the literal-1 case captures, and not
        what the mode-0 case does (`ok == 1` on `call_ir(0)`'s `m0`, which
        `test_one_call_runs_on_the_state_itself` asserts on the same IR and case: this row ran
        that build a second time to repeat it)."""
        def run(ir: dict[str, Any], case: str) -> dict[str, Any]:
            with tempfile.TemporaryDirectory() as tmp:
                got = type(self).build_and_run(Path(tmp), ir)
                self.assertEqual(got.proc.returncode, 0, got.proc.stderr[-2000:])
                return got.snapshot(case)

        ir = call_ir(0)
        ir["drive"]["distribute"] = {"axes": [{"name": "x", "cells": "inputs.grid.nx"}]}
        ir["drive"]["step"]["arguments"]["mode"] = "block.x.first"
        bound = run(ir, "m0")
        self.assertEqual(bound["ok"], 0.0)
        self.assertEqual(bound["b"], [2.0, 4.0, 6.0])
        one = run(call_ir(1), "m1")
        self.assertEqual({k: v for k, v in bound.items() if k != "case_id"},
                         {k: v for k, v in one.items() if k != "case_id"})

    def test_a_loop_runs_n_step_committed_steps_with_step_and_t_the_drivers(self) -> None:
        run = self._run(loop_ir(0))
        final = run.snapshot("m0")
        self.assertEqual(final["step"], 4.0)
        self.assertEqual(final["t"], 2.0)
        self.assertEqual(final["u"], [2.0, 3.0, 4.0])
        self.assertEqual(final["ok"], 1.0)
        initial = run.snapshot("initial/m0")
        self.assertEqual(initial["step"], 0.0)
        self.assertEqual(initial["t"], 1.0)
        self.assertEqual(initial["ok"], 0.0)
        self.assertEqual(initial["w"], [0.0, 0.0, 0.0])
        self.assertEqual(run.perf()["steps"], 4)
        self.assertEqual(run.perf()["cells_updated"], 12)

    def test_samples_land_every_every_steps_as_flat_files_with_their_own_step(self) -> None:
        run = self._run(loop_ir(0, every=2))
        names = sorted(p.name for p in (run.snapshots / "history").iterdir())
        self.assertEqual(names, ["m0__2.json", "m0__4.json"])
        sample = run.snapshot("history/m0__2")
        self.assertEqual(sample["step"], 2.0)
        self.assertEqual(sample["t"], 1.5)
        self.assertEqual(sample["u"], [1.5, 2.5, 3.5])
        self.assertEqual(sample["w"], [1.5, 2.5, 3.5])

    def test_every_zero_writes_no_sample(self) -> None:
        run = self._run(loop_ir(0, every=0))
        self.assertEqual(list((run.snapshots / "history").iterdir()), [])

    # --- per-variable strides and restart points (issue #644 P4b) ---------------------------

    def _build_run(self, ir: dict[str, Any], **kw: Any) -> Run:
        run = type(self).build_and_run(Path(self._tmp.name), ir, **kw)
        self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
        return run

    @staticmethod
    def _stepped(snaps: Path, group: str, case_id: str) -> dict[int, dict[str, Any]]:
        """The records of ``case_id`` in a stepped group, by the step in their name."""
        out = {}
        for path in (snaps / group).glob(f"{case_id}__*.json"):
            out[int(path.stem.rsplit("__", 1)[1])] = json.loads(path.read_text())
        return out

    def _assert_strided_records(self, snaps: Path, cid: str, eu: int, ew: int, er: int,
                                steps: range) -> None:
        """`cid`'s history and restart point records over ``steps`` are exactly what
        `strides_ir` at those strides commits: one history record at a step where a stride
        divides it, holding exactly the variables due there (never `ok`, which `drive.history`
        leaves out), and none where no stride does; a restart point at each multiple of ``er``,
        holding exactly the restart variables, `step` and `t`."""
        history = self._stepped(snaps, "history", cid)
        due = {k: {v for v, e in (("u", eu), ("w", ew)) if e > 0 and k % e == 0} for k in steps}
        self.assertEqual(sorted(history), sorted(k for k, names in due.items() if names))
        for k, record in history.items():
            self.assertEqual(set(record), due[k] | {"step", "t"}, k)
            self.assertEqual((record["step"], record["t"]), (float(k), 1.0 + 0.25 * k), k)
            for var in due[k]:
                self.assertEqual(record[var], _toy_u(k), (k, var))
        points = self._stepped(snaps, "restart_point", cid)
        self.assertEqual(sorted(points), [k for k in steps if er > 0 and k % er == 0])
        for k, record in points.items():
            self.assertEqual(set(record), {"u", "w", "step", "t"}, k)
            self.assertEqual((record["step"], record["t"]), (float(k), 1.0 + 0.25 * k), k)
            self.assertEqual((record["u"], record["w"]), (_toy_u(k), _toy_u(k)), k)

    def test_each_history_record_holds_exactly_the_variables_due_at_its_step(self) -> None:
        """Two variables at two strides (`u` every 2, `w` every 3), a third (`ok`) sampled by
        neither: one record per step a stride divides, holding the variables due there and no
        other, and no record at a step where none is due. Kills: a record holding every
        variable at every sampled step (the pre-P4b whole-state sample); one stride for both
        variables; a variable absent from `drive.history` captured anyway; an empty record
        written at a step where none is due (the `any(csel)` guard dropped); `csel` not reset
        between steps."""
        run = self._build_run(strides_ir())
        self.assertEqual(set(pe.restart_variables(strides_ir())), {"u", "w"})
        self._assert_strided_records(run.snapshots, "m0", 2, 3, 5, range(1, 13))
        # the initial and the final capture still hold every variable
        for name in ("initial/m0", "m0"):
            self.assertEqual(set(run.snapshot(name)), {"u", "w", "ok", "step", "t"}, name)

    def test_an_empty_history_writes_no_record_and_a_zero_stride_none_for_its_variable(
            self) -> None:
        """`history: {}` samples nothing: no history record at all, the restart points and the
        series unchanged. A stride of 0 samples its variable never, the other's still. Kills
        sampling a variable `drive.history` does not name, and a zero stride read as 1."""
        ir = strides_ir()
        ir["drive"]["history"] = {}
        run = self._build_run(ir)
        self.assertEqual(list((run.snapshots / "history").iterdir()), [])
        self._assert_strided_records(run.snapshots, "m0", 0, 0, 5, range(1, 13))
        self.assertEqual(run.series("m0")["step"], list(range(1, 13)))
        with tempfile.TemporaryDirectory() as tmp:
            run = type(self).build_and_run(Path(tmp), strides_ir(eu=0))
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self._assert_strided_records(run.snapshots, "m0", 0, 3, 5, range(1, 13))

    def test_restart_points_land_at_their_own_stride_and_hold_the_restart_variables(
            self) -> None:
        """A restart stride (5) that no history stride equals: restart points at its multiples
        only, each holding exactly the restart variables (`u`, `w`: not `ok`) with `step` and
        `t`, at steps with no history record (5) and with one (10); a stride of 0 commits none.
        Kills: the restart point committed at a history stride; a restart point holding every
        variable (`csel` not set to `crestart`); none committed (the pre-P4b driver)."""
        run = self._build_run(strides_ir())
        self.assertNotIn(5, self._stepped(run.snapshots, "history", "m0"))
        self.assertIn(10, self._stepped(run.snapshots, "history", "m0"))
        self._assert_strided_records(run.snapshots, "m0", 2, 3, 5, range(1, 13))
        with tempfile.TemporaryDirectory() as tmp:
            run = type(self).build_and_run(Path(tmp), strides_ir(er=0))
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self.assertEqual(list((run.snapshots / "restart_point").iterdir()), [])
            self.assertEqual(sorted(p.name for p in (run.snapshots / "series").iterdir()),
                             ["m0__0.json"])

    def test_the_series_is_chunked_at_each_restart_point_and_reads_back_whole(self) -> None:
        """The json harness closes a series chunk before each restart point, so a case with
        restart points at 5 and 10 of 12 steps has the chunks `__0` (steps 1..5), `__1`
        (6..10) and `__2` (11..12), and the store joins them into the whole series in order.
        Kills the restart point committed before the series row of its step (chunk `__0`
        would end at 4) and a restart stride taken from a history stride."""
        run = self._build_run(strides_ir())
        chunks = sorted((run.snapshots / "series").glob("m0__*.json"))
        self.assertEqual([p.name for p in chunks], ["m0__0.json", "m0__1.json", "m0__2.json"])
        self.assertEqual([json.loads(p.read_text())["step"] for p in chunks],
                         [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10], [11, 12]])
        series = run.series("m0")
        self.assertEqual(series["step"], list(range(1, 13)))
        self.assertEqual(series["t"], [1.0 + 0.25 * k for k in range(1, 13)])
        self.assertEqual(series["u_min"], [_toy_u(k)[0] for k in range(1, 13)])
        self.assertEqual(series["w_max"], [_toy_u(k)[2] for k in range(1, 13)])

    def test_a_continuation_from_a_restart_point_off_every_history_stride_equals_its_base(
            self) -> None:
        """A continuation from the restart point at 5 (no history stride divides 5): its
        history records and restart points are its base's at every step after 5 and none at
        or before, its series the base's rows 6..12, its final capture the base's. Kills a
        continuation that counts its strides from `step0` (`mod(n - step0, E)`), and a
        restart point the second pass cannot find (written under `history/`)."""
        ir = self._with_continuation(strides_ir(), "m0", 5)
        run = self._build_run(ir)
        files, refused, rdir = self._continue(run, ir)
        self.assertEqual(refused, {})
        self.assertEqual([(f.case_id, f.step) for f in files], [("m0_cont", 5)])
        self.assertIsNone(pe.continuation_start_violation(ir, rdir, files[0], "json"))
        snaps = rdir / "raw" / "state_snapshots"
        self._assert_strided_records(snaps, "m0_cont", 2, 3, 5, range(6, 13))
        for group in ("history", "restart_point"):
            base = self._stepped(run.snapshots, group, "m0")
            cont = self._stepped(snaps, group, "m0_cont")
            self.assertEqual(cont, {k: v for k, v in base.items() if k > 5}, group)
        self.assertEqual(read_series(snaps, "m0_cont"),
                         {k: v[5:] for k, v in run.series("m0").items()})
        self.assertEqual({k: v for k, v in json.loads((snaps / "m0_cont.json").read_text())
                          .items() if k != "case_id"},
                         {k: v for k, v in run.snapshot("m0").items() if k != "case_id"})

    def test_the_capacities_handed_to_capture_open_bound_the_records_written(self) -> None:
        """What the driver hands `capture_open` (each variable's history capacity, the restart
        point capacity, the series capacity) is the most the case may commit, and on a case
        that runs to its end equals what it commits, read off the captures (a case the kernel
        refuses mid-run commits fewer): on the strided base case, on its continuation from step 5 (the counts are
        of `step0 + 1 .. n_c`: `u` 4, `w` 3, one restart point, 7 rows), and on an `init` node
        whose step count the state holds. Kills a capacity counted from step 1 on a
        continuation, `(n_c - step0) / E` (`u` would read 3), the restart capacity left 0 or
        taken from a history stride, and a variable `drive.history` leaves out given its
        neighbour's count. It builds its own drivers because the three capacity paths need
        three node shapes (strided, continuation, `init`-held step count) and a harness of its
        own that records what `capture_open` was handed (`counting_harness`), which no other
        row's build shares."""
        harness = counting_harness(type(self).build_and_run is run_cpp)

        def written(snaps: Path, cid: str) -> dict[str, int]:
            history = self._stepped(snaps, "history", cid).values()
            out = {v: sum(v in r for r in history) for v in self._names}
            out["restart_point"] = len(self._stepped(snaps, "restart_point", cid))
            out["series"] = len(read_series(snaps, cid)["step"])
            return out

        self._names = ("u", "w", "ok")
        ir = self._with_continuation(strides_ir(), "m0", 5)
        run = self._build_run(ir, harness=harness)
        base = capacities(run.dir / "run", "m0")
        self.assertEqual(base, {"u": 6, "w": 4, "ok": 0, "restart_point": 2, "series": 12})
        self.assertEqual(base, written(run.snapshots, "m0"))
        _files, _refused, rdir = self._continue(run, ir)
        cont = capacities(rdir, "m0_cont")
        self.assertEqual(cont, {"u": 4, "w": 3, "ok": 0, "restart_point": 1, "series": 7})
        self.assertEqual(cont, written(rdir / "raw" / "state_snapshots", "m0_cont"))
        # an `init` node: `n_c` is the state `init` wrote (3), every variable at stride 1
        with tempfile.TemporaryDirectory() as tmp:
            ir = init_ir(0)
            ir["case"]["test_case_set"][0]["inputs"]["every"] = 1
            run = type(self).build_and_run(Path(tmp), ir, harness=harness)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self._names = ("u", "w", "n_plan", "dt_plan", "init_ok", "ok")
            got = capacities(run.dir / "run", "m0")
            self.assertEqual(got, {**{v: 3 for v in self._names}, "restart_point": 3,
                                   "series": 3})
            self.assertEqual(got, written(run.snapshots, "m0"))
        # a stride of 0 samples nothing and is handed 0, for a history stride and for the
        # restart stride (kills: the capacity without its `> 0` test, which the `max(E, 1)`
        # divisor turns into the step count)
        with tempfile.TemporaryDirectory() as tmp:
            run = type(self).build_and_run(Path(tmp), strides_ir(eu=0, er=0), harness=harness)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self._names = ("u", "w", "ok")
            got = capacities(run.dir / "run", "m0")
            self.assertEqual(got, {"u": 0, "w": 4, "ok": 0, "restart_point": 0, "series": 12})
            self.assertEqual(got, written(run.snapshots, "m0"))

    def test_the_series_holds_one_entry_per_committed_step_of_every_array(self) -> None:
        run = self._run(loop_ir(0))
        env = pe._load_series(run.captures, "m0")
        self.assertEqual(sorted(env), sorted(["step", "u_min", "u_max", "w_min", "w_max"]))
        self.assertEqual(env["step"].tolist(), [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(env["u_min"].tolist(), [1.25, 1.5, 1.75, 2.0])
        self.assertEqual(env["u_max"].tolist(), [3.25, 3.5, 3.75, 4.0])

    def test_a_refused_step_commits_nothing_of_what_it_wrote(self) -> None:
        run = self._run(loop_ir(1))
        final = run.snapshot("m1")
        self.assertEqual(final["ok"], 0.0)
        self.assertEqual(final["step"], 2.0)
        self.assertEqual(final["t"], 1.5)
        self.assertEqual(final["u"], [1.5, 2.5, 3.5])
        self.assertEqual(pe._load_series(run.captures, "m1")["step"].tolist(), [1.0, 2.0])
        self.assertEqual(run.perf()["steps"], 2)

    def test_a_refusal_at_the_first_step_leaves_the_initial_state_byte_equal(self) -> None:
        run = self._run(loop_ir(3))
        final, initial = run.snapshot("m3"), run.snapshot("initial/m3")
        self.assertEqual(final["u"], initial["u"])
        self.assertEqual(final["w"], initial["w"])
        self.assertEqual(final["step"], 0.0)
        self.assertEqual(final["t"], initial["t"])
        self.assertEqual(pe._load_series(run.captures, "m3")["step"].tolist(), [])

    def test_every_case_has_a_series_and_one_with_no_committed_row_an_empty_one(self) -> None:
        # Issue #644 P4a: the series is opened and closed on every case, a one-call node's with
        # no name but the commit's, and a loop case refused at its first step commits no row.
        self.assertEqual(self._run(loop_ir(3)).series("m3"),
                         {name: [] for name in ("step", "t", "u_min", "u_max", "w_min", "w_max")})
        with tempfile.TemporaryDirectory() as tmp:
            run = type(self).build_and_run(Path(tmp), call_ir(0))
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self.assertEqual(run.series("m0"), {"step": [], "t": []})

    def test_a_never_assigned_result_reads_zero(self) -> None:
        run = self._run(loop_ir(3))
        self.assertEqual(run.snapshot("m3")["ok"], 0.0)

    def test_a_result_is_reset_before_every_call(self) -> None:
        """A true result of the case before must not stand for a kernel that assigns none."""
        run = self._run(call_ir(0, 3))
        self.assertEqual(run.snapshot("m0")["ok"], 1.0)
        self.assertEqual(run.snapshot("m3")["ok"], 0.0)
        self.assertEqual(run.snapshot("m3")["step"], 0.0)

    def test_t_is_t_start_plus_n_dt_not_an_accumulation(self) -> None:
        final = self._run(loop_ir(0, every=0, n_step=10, dt=0.1)).snapshot("m0")
        self.assertEqual(final["t"], 1.0 + 10 * 0.1)
        accumulated = 1.0
        for _ in range(10):
            accumulated += 0.1
        self.assertNotEqual(final["t"], accumulated)

    def test_the_series_carries_the_time_of_the_last_committed_state(self) -> None:
        # Every row carries its own `t` (issue #644 P4a), and the last row's is the time of the
        # last committed state.
        run = self._run(loop_ir(1))
        doc = run.series("m1")
        self.assertEqual(doc["step"], [1, 2])
        self.assertEqual(doc["t"], [1.25, 1.5])
        self.assertEqual(doc["t"][-1], run.snapshot("m1")["t"])

    def test_walltime_is_summed_over_the_step_calls(self) -> None:
        perf = self._run(loop_ir(0, every=0, n_step=500)).perf()
        self.assertNotEqual(perf["walltime_sec"], 1.0e-9)
        self.assertGreater(perf["walltime_sec"], 0.0)

    def test_cells_updated_multiply_the_largest_state_array(self) -> None:
        self.assertEqual(self._run(procedure_ir()).perf()["cells_updated"], 3)

    def test_a_refused_init_on_a_one_call_node_takes_no_call(self) -> None:
        run = self._run(init_call_ir(10))
        final = run.snapshot("m10")
        self.assertEqual(final["init_ok"], 0.0)
        self.assertEqual(final["ok"], 0.0)
        self.assertEqual(final["step"], 0.0)
        self.assertEqual(final["b"], [-999.0] * 3)

    def test_an_accepted_init_on_a_one_call_node_feeds_the_call(self) -> None:
        run = self._run(init_call_ir(0))
        self.assertEqual(run.snapshot("initial/m0")["a"], [1.0] * 3)
        self.assertEqual(run.snapshot("m0")["b"], [2.0] * 3)

    def test_a_refused_init_takes_no_step_when_the_count_is_host_data(self) -> None:
        run = self._run(init_host_loop_ir(10, 0))
        self.assertEqual(run.snapshot("m10")["step"], 0.0)
        self.assertEqual(run.snapshot("m0")["step"], 3.0)

    def test_an_init_written_array_is_reallocated_for_each_case(self) -> None:
        run = self._run(init_ir(0, 5))
        self.assertEqual(run.snapshot("initial/m5")["u"], [1.0] * 3)

    def test_an_init_written_array_takes_each_case_s_extents(self) -> None:
        ir = init_ir(0, 5)
        ir["case"]["test_case_set"][1]["inputs"]["grid"]["nx"] = 5
        run = self._run(ir)
        self.assertEqual(len(run.snapshot("m0")["u"]), 3)
        self.assertEqual(len(run.snapshot("m5")["u"]), 5)

    def test_an_init_written_array_of_a_negative_extent_holds_nothing(self) -> None:
        """Issue #788 §2 (Q3 a-i): on a case only `xfail` tests target, an extent below 0 is an
        axis of no element. The driver allocates what `init` writes from the extent itself, so
        it must hold nothing there, where a cast of the negative extent would stop the run."""
        ir = init_ir(0, 5)
        ir["case"]["test_case_set"][1]["inputs"]["grid"]["nx"] = -2
        ir["io_contract"]["tests"] = [
            {"test_id": "t_pass", "expected_outcome": "pass", "target_cases": ["m0"]},
            {"test_id": "t_neg_xfail", "expected_outcome": "xfail", "target_cases": ["m5"]}]
        run = self._run(ir)
        self.assertEqual(run.snapshot("m5")["u"], [])
        self.assertEqual(run.snapshot("m5")["w"], [])
        self.assertEqual(len(run.snapshot("m0")["u"]), 3)

    def test_an_integer_input_authored_as_a_whole_float_runs(self) -> None:
        ir = call_ir(0)
        ir["case"]["test_case_set"][0]["inputs"]["grid"]["nx"] = 3.0
        self.assertEqual(self._run(ir).snapshot("m0")["b"], [2.0, 4.0, 6.0])

    def test_the_list_form_runs_each_case_through_its_entry(self) -> None:
        run = self._run(list_ir(0, 1))
        self.assertEqual(run.snapshot("m0")["ok"], 1.0)
        self.assertEqual(run.snapshot("m1")["ok"], 0.0)

    def test_a_case_no_entry_runs_stops_the_program(self) -> None:
        run = self._run(list_ir(0))
        source = run.dir / "ir" / "case_inputs" / "m0.json"
        shutil.copy(source, source.with_name("other.json"))
        second = _exec(run.dir, ["other"])
        self.assertNotEqual(second.proc.returncode, 0)
        self.assertIn("no drive entry", second.proc.stdout + second.proc.stderr)

    def test_more_calls_than_recorded_slots_are_counted_and_not_stored(self) -> None:
        ir = procedure_ir()
        variables = ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"][
            "variables"]
        next(v for v in variables if v["name"] == "stage_t")["shape_expr"] = "[1]"
        final = self._run(ir).snapshot("c")
        self.assertEqual(final["n_calls"], 2.0)
        self.assertEqual(final["stage_t"], [0.25])

    def test_an_unassigned_cell_of_a_lone_out_reaches_the_capture_as_nan(self) -> None:
        run = self._run(loop_ir(2))
        doc = json.loads((run.snapshots / "m2.json").read_text())
        self.assertNotEqual(doc["w"][0], doc["w"][0])
        self.assertEqual(doc["w"][1:], [3.0, 4.0])
        with self.assertRaises(pe.PrimaryEvidenceError):
            pe._load_capture(run.captures, capture_store.FINAL, "m2", None, {"w": ["nx"]}, "t")

    def test_the_fold_carries_a_committed_nan_into_the_series_and_the_loader_refuses_it(self) -> None:
        run = self._run(loop_ir(4))
        doc = run.series("m4")
        self.assertEqual(doc["u_min"][0], 1.25)
        self.assertNotEqual(doc["u_min"][1], doc["u_min"][1])
        self.assertNotEqual(doc["u_max"][1], doc["u_max"][1])
        with self.assertRaises(pe.PrimaryEvidenceError):
            pe._load_series(run.captures, "m4")

    def test_a_refused_init_leaves_finite_captures_and_runs_no_step(self) -> None:
        run = self._run(init_ir(10))
        initial, final = run.snapshot("initial/m10"), run.snapshot("m10")
        self.assertEqual(initial["init_ok"], 0.0)
        self.assertEqual(final["init_ok"], 0.0)
        self.assertEqual(final["step"], 0.0)
        self.assertEqual(final["ok"], 0.0)
        self.assertEqual(final["w"], [-5.0, -5.0, -5.0])
        self.assertEqual(pe._load_series(run.captures, "m10")["step"].tolist(), [])

    def test_init_writes_the_loop_scalars_the_driver_runs_by(self) -> None:
        run = self._run(init_ir(0))
        initial, final = run.snapshot("initial/m0"), run.snapshot("m0")
        self.assertEqual(initial["n_plan"], 3.0)
        self.assertEqual(initial["dt_plan"], 0.25)
        self.assertEqual(initial["init_ok"], 1.0)
        self.assertEqual(final["step"], 3.0)
        self.assertEqual(final["t"], 0.75)

    def test_init_planning_no_step_or_no_dt_stops_the_run_before_a_capture(self) -> None:
        for mode in (11, 12):
            with self.subTest(mode=mode):
                tmp = Path(self._tmp.name) / f"m{mode}"
                tmp.mkdir()
                run = type(self).build_and_run(tmp, init_ir(mode))
                self.assertNotEqual(run.proc.returncode, 0)
                self.assertFalse((run.snapshots / "initial" / f"m{mode}.json").exists())

    def test_an_invalid_host_dt_is_the_kernels_to_refuse_not_the_drivers(self) -> None:
        ir = loop_ir(5, n_step=1)
        case = ir["case"]["test_case_set"][0]
        case["derived"]["dt"] = -0.5
        # a case only `xfail` tests target may carry the dt its kernel's refusal is the subject of
        ir["io_contract"]["tests"] = [{"test_id": "t", "expected_outcome": "xfail",
                                       "target_cases": ["m5"]}]
        run = self._run(ir)
        self.assertEqual(run.snapshot("m5")["u"], [-0.5, -0.5, -0.5])

    def test_a_name_the_case_does_not_hold_stops_the_run_before_a_capture(self) -> None:
        run = self._run(loop_ir(0))
        for path in run.snapshots.rglob("*.json"):
            path.unlink()
        path = run.dir / "ir" / "case_inputs" / "m0.json"
        doc = json.loads(path.read_text())
        del doc["derived.dt"]
        path.write_text(json.dumps(doc))
        second = _exec(run.dir, ["m0"])
        self.assertNotEqual(second.proc.returncode, 0)
        self.assertFalse((run.snapshots / "initial" / "m0.json").exists())

    def test_one_call_runs_on_the_state_itself(self) -> None:
        run = self._run(call_ir(0))
        final = run.snapshot("m0")
        self.assertEqual(final["b"], [2.0, 4.0, 6.0])
        self.assertEqual(final["c"], [6.0, 6.0, 6.0])
        self.assertEqual(final["s"], 6.0)
        self.assertEqual(final["ok"], 1.0)
        self.assertEqual(final["step"], 1.0)
        self.assertEqual(run.snapshot("initial/m0")["b"], [-999.0] * 3)

    def test_a_one_call_kernel_that_writes_then_refuses_leaves_its_writes_in_the_capture(self) -> None:
        final = self._run(call_ir(1)).snapshot("m1")
        self.assertEqual(final["c"], [6.0, 6.0, 6.0])
        self.assertEqual(final["ok"], 0.0)
        self.assertEqual(final["step"], 0.0)

    def test_what_a_one_call_kernel_never_assigns_reads_its_initial_state_content(self) -> None:
        final = self._run(call_ir(2)).snapshot("m2")
        self.assertEqual(final["b"], [-999.0] * 3)
        self.assertEqual(final["s"], -7.0)
        self.assertEqual(final["ok"], 1.0)

    def test_a_one_call_result_never_assigned_reads_zero(self) -> None:
        final = self._run(call_ir(3)).snapshot("m3")
        self.assertEqual(final["ok"], 0.0)
        self.assertEqual(final["step"], 0.0)

    def test_the_state_of_one_case_does_not_reach_the_next(self) -> None:
        run = self._run(call_ir(0, 2))
        self.assertEqual(run.snapshot("m2")["b"], [-999.0] * 3)
        self.assertEqual(run.snapshot("m2")["c"], [5.0] * 3)


    def _heun(self, expr: str, u: np.ndarray, t: float, dt: float) -> tuple[np.ndarray, ...]:
        """The host's reading of the same expression, through the predicate evaluator."""
        def rhs(tv: float, uv: np.ndarray) -> np.ndarray:
            env = pe.CaseEnv(case_id="c", initial=None, final={}, inputs={"lam": -2.0},
                             coordinates={"u": uv, "t": np.float64(tv)})
            return np.broadcast_to(pe.evaluate(pe.parse_expr(expr), env), uv.shape)
        k1 = rhs(t, u)
        stage = u + dt * k1
        return u + 0.5 * dt * (k1 + rhs(t + dt, stage)), stage

    def test_a_procedure_binding_agrees_with_the_hosts_reading_and_records_its_calls(self) -> None:
        expr = ("inputs.lam * u + sin(t) - 2 ** 2 / max(abs(u), 3.0) + sqrt(exp(log(abs(u) + pi)))"
                " + (-cos(t)) * min(u, e, 2.0)")
        run = self._run(procedure_ir(expr))
        final = run.snapshot("c")
        u = np.array([1.0, 2.0, 4.0])
        expected, stage = self._heun(expr, u, 0.25, 0.5)
        np.testing.assert_allclose(final["u_np1"], expected, rtol=1e-14)
        self.assertEqual(final["n_calls"], 2.0)
        self.assertEqual(final["stage_t"], [0.25, 0.75])
        self.assertEqual(final["stage_u1"], [1.0, 2.0, 4.0])
        np.testing.assert_allclose(final["stage_u2"], stage, rtol=1e-14)
        self.assertEqual(run.snapshot("initial/c")["n_calls"], 0.0)
        self.assertEqual(run.snapshot("initial/c")["stage_t"], [0.0, 0.0])

    def test_a_refusing_operation_leaves_the_records_at_zero(self) -> None:
        final = self._run(procedure_ir("u", dt=-1.0)).snapshot("c")
        self.assertEqual(final["n_calls"], 0.0)
        self.assertEqual(final["stage_t"], [0.0, 0.0])
        self.assertEqual(final["ok"], 0.0)

    def test_a_state_another_entry_records_is_read_from_the_file_in_either_entry_order(
            self) -> None:
        """Issue #613: a state entry `c` records is read from the case file in entry `p`, which
        records nothing — whichever entry is listed first and whichever case runs first. Before
        the fix a recording entry listed first zeroed the four records in `p` as well."""
        for record_first in (False, True):
            ir = list_record_ir(record_first)
            self.assertEqual(pe.drive_violations(
                {**ir, "drive": {**ir["drive"], "distribute": {"axes": []}}},
                kind="component"), [])
            for reversed_cases in (False, True):
                with self.subTest(record_first=record_first, reversed_cases=reversed_cases):
                    tmp = Path(self._tmp.name) / f"r{int(record_first)}c{int(reversed_cases)}"
                    tmp.mkdir()
                    built = copy.deepcopy(ir)
                    if reversed_cases:
                        built["case"]["test_case_set"].reverse()
                    run = type(self).build_and_run(tmp, built)
                    self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
                    initial_p, final_p = run.snapshot("initial/p"), run.snapshot("p")
                    self.assertEqual(initial_p["stage_u1"], [1.0, 2.0, 4.0])
                    self.assertEqual(initial_p["stage_u2"], [7.0, 8.0, 9.0])
                    self.assertEqual(initial_p["stage_t"], [0.5, 0.25])
                    self.assertEqual(initial_p["n_calls"], 9.0)
                    self.assertEqual(final_p["u_np1"], [2.0, 4.0, 8.0])
                    self.assertEqual(final_p["n_calls"], 9.0)
                    initial_c, final_c = run.snapshot("initial/c"), run.snapshot("c")
                    self.assertEqual(initial_c["n_calls"], 0.0)
                    self.assertEqual(initial_c["stage_t"], [0.0, 0.0])
                    self.assertEqual(initial_c["stage_u1"], [0.0, 0.0, 0.0])
                    self.assertEqual(final_c["n_calls"], 2.0)
                    self.assertEqual(final_c["stage_u1"], [1.0, 2.0, 4.0])
                    self.assertEqual(final_c["stage_t"], [0.25, 0.75])

    def test_two_entries_that_each_bind_a_procedure_render_two_procedures(self) -> None:
        """Issue #613: a host-rendered procedure is numbered over the node, so two entries that
        each bind `rhs` render `driver_rhs_1` and `driver_rhs_2`, where both took `driver_rhs_1`
        and the driver did not compile. Each case's entry zeroes and fills the records itself."""
        ir = procedure_ir("inputs.lam * u")
        entry = ir["drive"]["step"]
        ir["drive"]["step"] = [{**copy.deepcopy(entry), "cases": ["c"]},
                               {**copy.deepcopy(entry), "cases": ["p"]}]
        ir["case"]["test_case_set"].append(
            {"case_id": "p", "inputs": {"grid": {"nx": 3}, "t": 1.0, "dt": 0.25, "lam": 3.0},
             "initial_state": {"u_n": [2.0, 2.0, 2.0], "u_np1": -9.0}})
        self.assertEqual(pe.drive_violations(
            {**ir, "drive": {**ir["drive"], "distribute": {"axes": []}}}, kind="component"), [])
        run = self._run(ir)
        final_p, final_c = run.snapshot("p"), run.snapshot("c")
        self.assertEqual(final_p["n_calls"], 2.0)
        self.assertEqual(final_p["stage_t"], [1.0, 1.25])
        self.assertEqual(final_p["stage_u1"], [2.0, 2.0, 2.0])
        self.assertEqual(final_p["stage_u2"], [3.5, 3.5, 3.5])
        self.assertEqual(final_c["n_calls"], 2.0)
        self.assertEqual(final_c["stage_t"], [0.25, 0.75])
        self.assertEqual(final_c["stage_u1"], [1.0, 2.0, 4.0])
        self.assertEqual(final_c["stage_u2"], [0.0, 0.0, 0.0])
        for cid in ("p", "c"):
            initial = run.snapshot(f"initial/{cid}")
            self.assertEqual(initial["n_calls"], 0.0, cid)
            self.assertEqual(initial["stage_t"], [0.0, 0.0], cid)
            self.assertEqual(initial["stage_u1"], [0.0] * 3, cid)
            self.assertEqual(initial["stage_u2"], [0.0] * 3, cid)

    # --- the continuation case (system tier Part 2, issue #632) ----------------------------------

    def _continue(self, run: Run, ir: dict[str, Any]) -> tuple[list[Any], dict[str, str], Path]:
        """The second pass over ``run``'s directory, as `Validate.execute` lays it out: the real
        continuation writer reads the first pass's restart points, and each continuation runs the same
        binary in a process of its own under `run/restart/`, on the one case."""
        files, refused = pe.write_continuation_inputs(
            ir, run.dir / "run", pe.restart_point_reader(run.dir / "run", "json"))
        rdir = run.dir / "run" / pe.RESTART_DIRNAME
        for sub in CAPTURE_SUBDIRS:
            (rdir / "raw" / "state_snapshots" / sub).mkdir(parents=True, exist_ok=True)
        (rdir / "spec.ir.yaml").write_text(yaml.dump(ir, Dumper=_IR_DUMPER))
        for cf in files:
            proc = subprocess.run([str(run.dir / "bin"), "--cases", str(rdir / "spec.ir.yaml"),
                                   cf.case_id], cwd=rdir, capture_output=True, text=True,
                                  timeout=300, check=False,
                                  env={**os.environ, **_OMP_ENV, "SPEC2SCIENCE_CUDA_BLOCK": "64"})
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        return files, refused, rdir

    @staticmethod
    def _with_continuation(ir: dict[str, Any], base: str, step: int) -> dict[str, Any]:
        ir = copy.deepcopy(ir)
        case = copy.deepcopy(next(c for c in ir["case"]["test_case_set"]
                                  if c["case_id"] == base))
        case.pop("initial_state", None)
        case["case_id"] = f"{base}_cont"
        case["restart"] = {"from": base, "step": step}
        ir["case"]["test_case_set"].append(case)
        return ir

    def _assert_continues(self, ir: dict[str, Any], base: str, step: int, n_step: int) -> None:
        ir = self._with_continuation(ir, base, step)
        cid = f"{base}_cont"
        # the first pass runs the base cases: the writer wrote no file for the continuation
        self.assertFalse((Path(self._tmp.name) / "ir" / "case_inputs" / f"{cid}.json").exists())
        run = type(self).build_and_run(Path(self._tmp.name), ir)
        self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
        self.assertFalse((run.dir / "ir" / "case_inputs" / f"{cid}.json").exists())
        files, refused, rdir = self._continue(run, ir)
        self.assertEqual(refused, {})
        self.assertEqual([(f.case_id, f.base, f.step) for f in files], [(cid, base, step)])
        self.assertIsNone(pe.continuation_start_violation(ir, rdir, files[0], "json"))
        snaps = rdir / "raw" / "state_snapshots"
        full = run.snapshot(base)
        second = json.loads((snaps / f"{cid}.json").read_text())
        self.assertEqual({k: v for k, v in second.items() if k != "case_id"},
                         {k: v for k, v in full.items() if k != "case_id"})
        self.assertEqual(full["step"], float(n_step))
        initial = json.loads((snaps / "initial" / f"{cid}.json").read_text())
        # it started from its base's restart point (issue #644 P4b: no longer a history
        # sample), which holds the restart variables alone
        point = run.snapshot(f"restart_point/{base}__{step}")
        self.assertEqual(set(point), set(pe.restart_variables(ir)) | {"step", "t"})
        self.assertEqual(initial["step"], float(step))
        self.assertEqual(initial["t"], point["t"])
        for var in pe.restart_variables(ir):
            self.assertEqual(initial[var], point[var], var)
        # the continuation commits only its own rows: the base's from `step + 1` on, each with
        # its own `t`
        series = read_series(snaps, cid)
        base_series = run.series(base)
        self.assertEqual(sorted(series), sorted(base_series))
        self.assertEqual(series["step"], list(range(step + 1, n_step + 1)))
        for name, column in series.items():
            self.assertEqual(column, base_series[name][step:], name)
        later = sorted(p.name for p in (snaps / "history").iterdir())
        self.assertEqual(later, sorted(f"{cid}__{k}.json" for k in range(step + 1, n_step + 1)
                                       if (run.dir / "run" / "raw" / "state_snapshots"
                                           / "history" / f"{base}__{k}.json").exists()))
        for name in later:
            k = name.rsplit("__", 1)[1]
            self.assertEqual(json.loads((snaps / "history" / name).read_text()),
                             run.snapshot(f"history/{base}__{k[:-5]}"))
        # and its own restart points after `step`, the base's at the same steps
        points = sorted(p.name for p in (snaps / "restart_point").iterdir())
        self.assertEqual(points, sorted(
            f"{cid}__{k}.json" for k in range(step + 1, n_step + 1)
            if (run.snapshots / "restart_point" / f"{base}__{k}.json").exists()))
        self.assertTrue(points)
        for name in points:
            k = name.rsplit("__", 1)[1][:-5]
            self.assertEqual(json.loads((snaps / "restart_point" / name).read_text()),
                             run.snapshot(f"restart_point/{base}__{k}"))
        self.assertEqual(json.loads((rdir / "perf.json").read_text())["steps"], n_step - step)

    def test_a_continuation_reads_its_state_after_the_case_file_s_and_equals_its_base(
            self) -> None:
        """A node with no `init`: the state is read from the case file (its `initial_state`)
        and then overwritten from `restart.<v>`, in a process of its own (§4.2 step 2's first
        run over a `from_file` state)."""
        self._assert_continues(loop_ir(0, every=1, n_step=4), "m0", 2, 4)

    def test_a_continuation_reads_its_state_after_init_and_equals_its_base(self) -> None:
        """A node whose `init` writes the state and the loop scalars: `init` runs on the base's
        inputs in the continuation's process, then the state is overwritten (E4's order)."""
        ir = init_ir(0)
        ir["case"]["test_case_set"][0]["inputs"]["every"] = 1
        self._assert_continues(ir, "m0", 1, 3)

    def test_a_restart_step_outside_the_run_stops_the_program_before_a_capture(self) -> None:
        for step in (-1, 4, 5):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as tmp:
                ir = loop_ir(0)
                run = type(self).build_and_run(Path(tmp), ir)
                self.assertEqual(run.proc.returncode, 0)
                case_file = Path(tmp) / "ir" / "case_inputs" / "m0.json"
                case = json.loads(case_file.read_text())
                case_file.write_text(json.dumps({**case, "restart.step": step}))
                shutil.rmtree(run.snapshots)
                for sub in CAPTURE_SUBDIRS:
                    (run.snapshots / sub).mkdir(parents=True)
                again = _exec(Path(tmp), ["m0"])
                self.assertNotEqual(again.proc.returncode, 0)
                self.assertIn("restart.step", again.proc.stderr)
                self.assertFalse((run.snapshots / "initial" / "m0.json").exists())

    def test_a_case_init_refuses_starts_at_zero_whatever_restart_step_says(self) -> None:
        """Round 2 (axis A, D5 / D11): on a case `init` refuses, the driver restores nothing and
        starts at 0 — it reads no `restart.<v>` (the file has none here, so a read would stop
        the program) and its captures carry step 0."""
        ir = init_ir(10)                       # mode 10: init refuses
        run = self._run(ir)
        case_file = run.dir / "ir" / "case_inputs" / "m10.json"
        case_file.write_text(json.dumps({**json.loads(case_file.read_text()),
                                         "restart.step": 2}))
        for sub in CAPTURE_SUBDIRS:
            shutil.rmtree(run.snapshots / sub)
            (run.snapshots / sub).mkdir()
        again = _exec(run.dir, ["m10"], {"SPEC2SCIENCE_CUDA_BLOCK": "64"})
        self.assertEqual(again.proc.returncode, 0, again.proc.stderr[-2000:])
        self.assertEqual(again.snapshot("initial/m10")["step"], 0.0)
        self.assertEqual(again.snapshot("m10")["step"], 0.0)

    def test_a_case_file_without_restart_step_stops_the_program(self) -> None:
        """The key is read on every loop case: a getter's refusal stops the program."""
        ir = loop_ir(0)
        run = self._run(ir)
        case_file = run.dir / "ir" / "case_inputs" / "m0.json"
        case = json.loads(case_file.read_text())
        del case["restart.step"]
        case_file.write_text(json.dumps(case))
        self.assertNotEqual(_exec(run.dir, ["m0"]).proc.returncode, 0)


class FortranDriverTest(_DriverBehaviour, unittest.TestCase):
    """`_DriverBehaviour` on the Fortran driver, and the rows that run on it alone: a Fortran
    limit (the 63-character name), or host logic (the start check, `second_pass`, the stop on a
    missing case file) that one language's driver exercises whole. The C++ stop on a missing
    case file is `test_language_cuda_cpp_runner`'s."""

    build_and_run = staticmethod(run_fortran)

    def test_a_case_with_no_file_stops_the_run_and_writes_nothing(self) -> None:
        tmp = Path(self._tmp.name)
        run = self._run(loop_ir(0))
        for path in run.snapshots.rglob("*.json"):
            path.unlink()
        (run.dir / "run" / "perf.json").unlink()
        second = _exec(tmp, ["m0", "no_such_case"])
        self.assertNotEqual(second.proc.returncode, 0)
        self.assertFalse((run.dir / "run" / "perf.json").exists())
        self.assertFalse((run.snapshots / "no_such_case.json").exists())

    def test_a_procedure_dummy_of_every_legal_length_builds_and_runs(self) -> None:
        """A procedure dummy of 55 to 63 characters made the Fortran driver's procedure name,
        `driver_<dummy>_1`, longer than the language's 63, and the runner did not compile. 54 is
        the longest whose name fits, 55 the shortest that does not, 63 the longest legal dummy."""
        for width in (54, 55, 63):
            with self.subTest(width=width), tempfile.TemporaryDirectory() as tmp:
                run = type(self).build_and_run(
                    Path(tmp), with_dummy(procedure_ir("inputs.lam * u"), "r" * width))
                self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
                final = run.snapshot("c")
                self.assertEqual(final["n_calls"], 2.0)
                self.assertEqual(final["stage_t"], [0.25, 0.75])

    def test_the_start_check_refuses_a_continuation_that_re_ran_its_base(self) -> None:
        """Instrument controls: a file written with `restart.step: 0`, and one whose
        `restart.<v>` are the base's initial state, each pass every equality predicate and are
        refused by the host's start check alone."""
        ir = self._with_continuation(loop_ir(0, every=1), "m0", 2)
        run = type(self).build_and_run(Path(self._tmp.name), ir)
        self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
        files, _refused = pe.write_continuation_inputs(
            ir, run.dir / "run", pe.restart_point_reader(run.dir / "run", "json"))
        cf = files[0]
        rdir = run.dir / "run" / pe.RESTART_DIRNAME
        base_case = json.loads((run.dir / "ir" / "case_inputs" / "m0.json").read_text())
        for label, edit in (
                ("step zero", {"restart.step": 0}),
                ("the initial state", {"restart.u": base_case["u"], "restart.w": [0.0] * 3})):
            with self.subTest(label):
                cf.path.write_text(json.dumps({**json.loads(cf.path.read_text()), **edit}))
                for sub in CAPTURE_SUBDIRS:
                    shutil.rmtree(rdir / "raw" / "state_snapshots" / sub, ignore_errors=True)
                    (rdir / "raw" / "state_snapshots" / sub).mkdir(parents=True)
                (rdir / "spec.ir.yaml").write_text(yaml.dump(ir, Dumper=_IR_DUMPER))
                proc = subprocess.run([str(run.dir / "bin"), "--cases",
                                       str(rdir / "spec.ir.yaml"), cf.case_id], cwd=rdir,
                                      capture_output=True, text=True, timeout=300,
                                      check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
                why = pe.continuation_start_violation(ir, rdir, cf, "json")
                self.assertIsNotNone(why)
                self.assertIn("did not start at step 2", why)
                pe.write_continuation_inputs(   # restore the file
                    ir, run.dir / "run", pe.restart_point_reader(run.dir / "run", "json"))

    def test_second_pass_reports_each_continuation_it_does_not_merge(self) -> None:
        """`second_pass`, the helper the evidence scripts and the certified end-to-end row
        trust (review round 1, cor-F5: dropping its start check, ignoring the exit code and
        dropping the refused-restart-point lines each survived the suite): the unmutated run
        merges the continuation; a driver without the restart read, a second-pass process
        that exits non-zero after writing its captures, a missing restart point and a refused
        merge are each a problem line naming the continuation, and nothing is merged."""
        env = dict(os.environ)
        ir = self._with_continuation(loop_ir(0, every=1), "m0", 2)

        def no_read(a: Any, _plan: Any, _entry: Any, _h: Any, ind: str, *_rest: Any) -> None:
            a(f"{ind}step0 = 0")   # the read omitted, the count kept: the run re-runs its base

        def fresh(sub: str, patch: bool = False) -> Run:
            root = Path(self._tmp.name) / sub
            root.mkdir()
            if patch:
                with mock.patch.object(f_runner, "_render_restart", no_read):
                    run = type(self).build_and_run(root, ir)
            else:
                run = type(self).build_and_run(root, ir)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            return run

        def merged_capture(run: Run) -> bool:
            return (run.snapshots / "m0_cont.json").exists()

        run = fresh("ok")
        self.assertEqual(second_pass(ir, run.dir / "run", run.dir / "bin", env), (["m0_cont"], []))
        self.assertTrue(merged_capture(run))

        run = fresh("no_read", patch=True)
        merged, problems = second_pass(ir, run.dir / "run", run.dir / "bin", env)
        self.assertEqual(merged, [])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("m0_cont", problems[0])
        self.assertIn("did not start at step 2", problems[0])
        self.assertFalse(merged_capture(run))

        run = fresh("rc3")
        wrapper = run.dir / "exits3.sh"
        wrapper.write_text(f'#!/bin/sh\n"{run.dir / "bin"}" "$@"\nexit 3\n')
        wrapper.chmod(0o755)
        merged, problems = second_pass(ir, run.dir / "run", wrapper, env)
        self.assertEqual(merged, [])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("m0_cont", problems[0])
        self.assertIn("second-pass rc=3", problems[0])
        # the process wrote its captures; they stay under restart/ and are not merged
        self.assertTrue((run.dir / "run" / pe.RESTART_DIRNAME / "raw" / "state_snapshots"
                         / "m0_cont.json").exists())
        self.assertFalse(merged_capture(run))

        run = fresh("no_point")
        (run.snapshots / "restart_point" / "m0__2.json").unlink()
        merged, problems = second_pass(ir, run.dir / "run", run.dir / "bin", env)
        self.assertEqual(merged, [])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("m0_cont: no restart point", problems[0])
        self.assertFalse(merged_capture(run))

        # a refused merge (round 2, cor-F4): a file of the continuation's name already in the
        # shape's capture directory; the merge moves nothing and the line names it (since
        # issue #788 §1 any capture of the continuation the first pass wrote is refused)
        run = fresh("merge_refused")
        planted = run.snapshots / "initial" / "m0_cont.json"
        planted.write_text("{}")
        merged, problems = second_pass(ir, run.dir / "run", run.dir / "bin", env)
        self.assertEqual(merged, [])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("m0_cont", problems[0])
        self.assertIn("the first pass wrote a capture of continuation 'm0_cont' "
                      "(initial/m0_cont.json)", problems[0])
        self.assertEqual(planted.read_text(), "{}")
        self.assertFalse(merged_capture(run))


@skip_probes.skip_unless_installed("cuda_compiler_driver")
class CppDriverTest(_DriverBehaviour, unittest.TestCase):
    build_and_run = staticmethod(run_cpp)


class CppDriverAllocatedExtentTest(unittest.TestCase):
    """Issue #788 §2 (Q3 a-i): the C++ driver floors at 0 every extent of an array it allocates
    itself, in its size and in each stored extent, so a refusal case's negative extent is an
    axis of no element. The rank-1 row runs (`test_an_init_written_array_of_a_negative_extent_
    holds_nothing`); no fixture model has a rank >= 2 array `init` writes, so its spelling is
    read here, on a render of `init_ir` with `u` made rank 2."""

    def test_a_rank_2_allocated_array_floors_its_size_and_each_extent(self) -> None:
        ir = copy.deepcopy(init_ir(0))
        ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"]["variables"] = [
            {**v, "shape_expr": "[nx, nx]"} if v["name"] in ("u", "w") else v
            for v in ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"]
            ["variables"]]
        for sig in ir["public_api"]["signatures"]:
            for arg in sig["signature"]["args"]:
                if arg["name"] in ("u", "w"):
                    arg.update({"rank": 2, "dims": ["nx", "nx"]})
        text = cpp_runner.render_runner(ir, "drv_toy", "harness_cpp_gpu", target=GPU,
                                        harness_provides=provides_for("harness_cpp_gpu"))
        plan = runner_ir.driver_plan(ir, {"u": "[nx, nx]", "w": "[nx, nx]", "n_plan": "scalar",
                                          "dt_plan": "scalar", "init_ok": "scalar",
                                          "ok": "scalar"})
        [(var, extents)] = plan.entries[0].zero_arrays.items()
        self.assertEqual((var, len(extents)), ("u", 2))
        floor = [f"std::max(0L, static_cast<long>({e}))" for e in extents]
        size = " * ".join(f"static_cast<std::size_t>({e})" for e in floor)
        self.assertIn(f"st_u.data.assign({size}, 0.0);", text)
        for k, e in enumerate(floor):
            self.assertIn(f"st_u.extent[{k}] = {e};", text)


class RestartRenderTest(unittest.TestCase):
    """Issue #632: only a loop node's driver reads `restart.step`; a one-call node's renders
    with no word of it, in both languages — on the Fortran driver but for each state's capture
    flag `restart` (issue #644 P4a), false on such a node — and the loop node's names the
    host's key spelling."""

    def test_a_node_without_loop_renders_no_restart_read(self) -> None:
        for ir in (call_ir(0), init_call_ir(0)):
            text = cpp_runner.render_runner(ir, "drv_toy", "harness_cpp_gpu", target=GPU,
                harness_provides=provides_for("harness_cpp_gpu"))
            self.assertNotIn("restart", text)
            self.assertNotIn("step0", text)
            text = f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
                harness_provides=provides_for("harness_fortran_cpu"))
            flags = [ln for ln in text.splitlines() if "%restart = " in ln]
            self.assertTrue(flags)
            self.assertEqual({ln.split("%restart = ", 1)[1] for ln in flags}, {".false."})
            self.assertNotIn("restart", "\n".join(ln for ln in text.splitlines()
                                                   if "%restart = " not in ln))
            self.assertNotIn("step0", text)

    def test_a_loop_node_reads_the_host_s_key(self) -> None:
        ir = loop_ir(0)
        for text in (f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
            harness_provides=provides_for("harness_fortran_cpu")),
                     cpp_runner.render_runner(ir, "drv_toy", "harness_cpp_gpu", target=GPU,
                         harness_provides=provides_for("harness_cpp_gpu"))):
            self.assertIn(runner_ir.RESTART_STEP_KEY, text)
            for var in ("u", "w"):
                self.assertIn(f"{runner_ir.RESTART_KEY_PREFIX}{var}", text)
            self.assertNotIn(f"{runner_ir.RESTART_KEY_PREFIX}ok", text)


class ResultResetOptimisationTest(unittest.TestCase):
    """gfortran clobbers a plain `intent(out)` scalar actual at the call, so the driver's reset is a
    dead store unless the actual is `volatile`: a kernel that never assigns its result would read
    `true`. Measured to depend on the flags, so each flag set a build can use is run here. The
    dead store is the caller's and the callee's (the runner and `drv_toy`), so only those two
    are compiled under each flag set; the harness is compiled once, at a fixed one, through the
    object cache."""

    #: The harness's one flag set: without `-fopenmp`, so it links under every flag set below.
    HARNESS_FLAGS = ("-std=f2008", "-O2")

    def _ok_after_true_case(self, flags: list[str]) -> float:
        ir = call_ir(0, 3)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ids = _prepare(root, ir, None)
            shutil.copy(DATA / "harness_fortran_cpu_model.f90", root)
            _compile_cached(["gfortran", *self.HARNESS_FLAGS, "-c", "harness_fortran_cpu_model.f90",
                             "-o", "harness_fortran_cpu.o"], root)
            shutil.copy(DATA / "drv_toy_model.f90", root)
            subprocess.run(["gfortran", *flags, "-c", "drv_toy_model.f90", "-o", "drv_toy.o"],
                           cwd=root, check=True, capture_output=True)
            (root / "runner.f90").write_text(
                f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
                    harness_provides=provides_for("harness_fortran_cpu")))
            subprocess.run(["gfortran", *flags, "-c", "runner.f90", "-o", "r.o"], cwd=root,
                           check=True, capture_output=True)
            subprocess.run(["gfortran", *flags, "harness_fortran_cpu.o", "drv_toy.o", "r.o", "-o",
                            "bin"], cwd=root, check=True, capture_output=True)
            run = _exec(root, ids)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-1000:])
            return run.snapshot("m3")["ok"]

    def test_a_never_assigned_result_reads_zero_under_every_flag_set(self) -> None:
        for flags in (["-std=f2008", "-O0"], ["-std=f2008", "-O2"], ["-std=f2008", "-O3"],
                      ["-std=f2008", "-O2", "-fcheck=bounds"],
                      ["-std=f2008", "-O2", "-fopenmp"]):
            with self.subTest(flags=flags):
                self.assertEqual(self._ok_after_true_case(flags), 0.0)

    def test_the_scalars_an_out_dummy_takes_are_volatile(self) -> None:
        text = f_runner.render_runner(call_ir(0), "drv_toy", "harness_fortran_cpu", target=CPU,
            harness_provides=provides_for("harness_fortran_cpu"))
        self.assertIn("logical, volatile :: lg_ok", text)
        self.assertIn("real(dp), volatile :: st_s", text)


class HarnessModelRestartPointTest(unittest.TestCase):
    """The hand-written Fortran harness model's `restart_point` path, called here directly by a
    program written for it (the rendered driver's restart points are `_DriverBehaviour`'s
    strided rows, issue #644 P4b), and the store reads what the model wrote. The ordering
    rule is `docs/backends/output_format/json/CAPTURE_LAYOUT.md`'s: the series rows committed
    since the previous chunk are written as a chunk before each restart point's record."""

    _PROGRAM = """program cap
  use harness_fortran_cpu_model
  implicit none
  type(harness_fortran_cpu__h_var) :: v(1)
  character(len=6), parameter :: names(2) = [character(len=6) :: 'ab', 'abcdef']
  integer :: n
  v(1)%name = 'u'
  v(1)%rank = 1
  v(1)%shape = [3, 0, 0, 0]
  v(1)%history_capacity = 0
  v(1)%restart = .true.
  call harness_fortran_cpu__capture_open('c', v, 2, names, 5)
  do n = 1, 2
    call row(n)
  end do
  call harness_fortran_cpu__capture_array_r1('restart_point', 'u', [1.0_dp, 2.0_dp, 3.0_dp])
  call harness_fortran_cpu__capture_commit('restart_point', 2, 0.5_dp)
  do n = 3, 4
    call row(n)
  end do
  call harness_fortran_cpu__capture_array_r1('restart_point', 'u', [4.0_dp, 5.0_dp, 6.0_dp])
  call harness_fortran_cpu__capture_commit('restart_point', 4, 1.0_dp)
  call row(5)
  call harness_fortran_cpu__capture_array_r1('final', 'u', [7.0_dp, 8.0_dp, 9.0_dp])
  call harness_fortran_cpu__capture_commit('final', 5, 1.25_dp)
  call harness_fortran_cpu__capture_close()
contains
  subroutine row(n)
    integer, intent(in) :: n
    call harness_fortran_cpu__capture_real('series', 'ab', real(n, dp))
    call harness_fortran_cpu__capture_real('series', 'abcdef', -real(n, dp))
    call harness_fortran_cpu__capture_commit('series', n, 0.25_dp * n)
  end subroutine row
end program cap
"""

    def _run(self, root: Path, blocked: str | None = None) -> subprocess.CompletedProcess:
        for parts in capture_store.run_dirs("json"):
            root.joinpath("run", *parts).mkdir(parents=True)
        if blocked is not None:  # a directory where the model will open a file
            (root / "run" / "raw" / "state_snapshots" / blocked).mkdir()
        shutil.copy(DATA / "harness_fortran_cpu_model.f90", root)
        (root / "cap.f90").write_text(self._PROGRAM)
        subprocess.run(["gfortran", "-std=f2008", "harness_fortran_cpu_model.f90", "cap.f90",
                        "-o", "cap"], cwd=root, check=True, capture_output=True)
        return subprocess.run([str(root / "cap")], cwd=root / "run", capture_output=True,
                              text=True, timeout=60)

    def test_restart_points_cut_the_series_into_chunks_written_before_them(self) -> None:
        st = capture_store.store("json")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = self._run(root)
            self.assertEqual(0, proc.returncode, proc.stderr)
            sdir = capture_store.snapshot_dir(root / "run")
            self.assertEqual({"step": [1, 2, 3, 4, 5], "t": [0.25, 0.5, 0.75, 1.0, 1.25],
                              "ab": [1.0, 2.0, 3.0, 4.0, 5.0],
                              "abcdef": [-1.0, -2.0, -3.0, -4.0, -5.0]},
                             st.read_record(sdir, capture_store.SERIES, "c"))
            self.assertEqual([2, 4], st.restart_point_steps(sdir, "c"))
            self.assertEqual({"u": [1.0, 2.0, 3.0], "step": 2, "t": 0.5},
                             st.read_record(sdir, capture_store.RESTART_POINT, "c", 2))
            self.assertEqual({"u": [4.0, 5.0, 6.0], "step": 4, "t": 1.0},
                             st.read_record(sdir, capture_store.RESTART_POINT, "c", 4))
            self.assertEqual({"u": [7.0, 8.0, 9.0], "step": 5, "t": 1.25},
                             st.read_record(sdir, capture_store.FINAL, "c"))
            chunks = [json.loads(p.read_text()) for p in st.case_paths(sdir, "c")
                      if p.parent.name == "series"]
            # three chunks: the rows before each restart point, then the rest at the close
            self.assertEqual([[1, 2], [3, 4], [5]], [c["step"] for c in chunks])
        with tempfile.TemporaryDirectory() as tmp:
            # the chunk before the first restart point cannot be written: the restart point's
            # record, which comes after it, is not written either
            root = Path(tmp)
            proc = self._run(root, blocked="series/c__0.json")
            self.assertNotEqual(0, proc.returncode)
            self.assertEqual([], st.restart_point_steps(
                capture_store.snapshot_dir(root / "run"), "c"))


class FortranProcedureNameTest(unittest.TestCase):
    def test_a_procedure_name_past_the_identifier_limit_drops_the_dummy(self) -> None:
        """The plan's `driver_<dummy>_<n>` where it fits, `driver_<n>` where it does not, and no
        rendered identifier past the limit either way: the second of two procedures checks that
        the number is the plan's, not a constant."""
        from tools.backends.language.fortran import bundle as f_bundle

        limit = f_bundle.IDENTIFIER_MAX
        base = procedure_ir("inputs.lam * u")
        entry = base["drive"]["step"]
        base["drive"]["step"] = [{**copy.deepcopy(entry), "cases": ["c"]},
                                 {**copy.deepcopy(entry), "cases": ["p"]}]
        base["case"]["test_case_set"].append(copy.deepcopy(base["case"]["test_case_set"][0]))
        base["case"]["test_case_set"][1]["case_id"] = "p"
        for width, names in ((limit - 9, ["driver_" + "r" * (limit - 9) + "_1",
                                          "driver_" + "r" * (limit - 9) + "_2"]),
                             (limit - 8, ["driver_1", "driver_2"]),
                             (limit, ["driver_1", "driver_2"])):
            with self.subTest(width=width):
                ir = with_dummy(base, "r" * width)
                self.assertEqual(f_runner.ir_content_violations(
                    ir, "drv_toy", "harness_fortran_cpu",
                        harness_provides=provides_for("harness_fortran_cpu")), [])
                text = f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
                    harness_provides=provides_for("harness_fortran_cpu"))
                code = re.sub(r"'[^']*'|\"[^\"]*\"|!.*", "", text)
                self.assertLessEqual(
                    max(len(w) for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", code)), limit)
                for name in names:
                    self.assertIn(f"  subroutine {name}(", text)


class FortranTokenWidthTest(unittest.TestCase):
    def test_an_argument_past_the_token_width_stops_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = run_fortran(Path(tmp), call_ir(0))
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-500:])
            long = "x" * (f_runner.TOKEN_LEN + 1)
            second = _exec(Path(tmp), [long])
            self.assertNotEqual(second.proc.returncode, 0)
            self.assertIn("exceeds the token width", second.proc.stderr)


_WRAP_PROBE = """
import json, sys
from tools.tests.test_driver_render import CPU, procedure_ir
from tools.backends.language.fortran import runner as f_runner
from tools.host_render import RenderError
out = {"wrap": f_runner._wrap("y " * 40 + "z" * 95), "render": {}}
for k in (17, 18, 30):
    ir = procedure_ir("abs(" * k + "u" + ")" * k)
    try:
        text = f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
                                      harness_provides={"sync_single_case@1"})
        out["render"][k] = max(len(line) for line in text.splitlines())
    except RenderError as exc:
        out["render"][k] = str(exc)
json.dump(out, sys.stdout)
"""


class FortranWrapTest(unittest.TestCase):
    """A continuation whose remainder holds no blank before the width (TODO item, found by issue
    #613's review round 3): `_wrap` found its own indent's blank, cut nothing and never returned,
    so the render — and `TestContract.static`'s dry render in the conductor's process — hung, its
    memory growing. Run in a child under a timeout and an address-space cap, so a regression
    fails the row rather than hanging the suite or exhausting the runner's memory."""

    def test_a_blank_free_remainder_longer_than_the_width_returns(self) -> None:
        import resource

        def cap() -> None:
            # 4 GiB of address space. The probe's VmPeak was 0.1 GB at one BLAS thread and 1.7 GB
            # at 48 (numpy reserves per thread); the old loop grew about 180 MB/s.
            resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
        proc = subprocess.run([sys.executable, "-c", _WRAP_PROBE], cwd=ROOT, text=True,
                              capture_output=True, timeout=60, preexec_fn=cap)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        out = json.loads(proc.stdout)
        self.assertEqual(out["wrap"], ["y " * 39 + "y &", "  " + "z" * 95])
        render = out["render"]
        self.assertLess(render["17"], f_runner.MAX_RENDERED_LINE)
        self.assertLess(render["18"], f_runner.MAX_RENDERED_LINE)
        self.assertIsInstance(render["30"], str)
        self.assertIn("column limit", render["30"])


#: The member `shallow_water2d@0.4.7`'s components, as `CertifiedModelEndToEndTest` links them.
SW2D_COMPONENTS_047 = ("dynamics_shallow_water_boundary_2d_periodic_copy",
                       "dynamics_shallow_water_flux_2d_rusanov_p0",
                       "dynamics_shallow_water_time_update_2d_ssprk2")


def _certified_model_run(tmp: Path, ir: dict, sid: str, deps: tuple[str, ...],
                         output_format: str = "json", model_source: str | None = None) -> Run:
    """The two JSON continuation tests start from the same real first pass."""
    if (sid != "shallow_water2d" or deps != SW2D_COMPONENTS_047 or output_format != "json"
            or model_source is not None or json.dumps(ir, sort_keys=True) != json.dumps(
                load_yaml_fixture(DRIVE_IR / "shallow_water2d_0.4.7" / "spec.ir.yaml"),
                sort_keys=True)):
        return run_fortran(tmp, ir, sid=sid, deps=deps, output_format=output_format,
                           model_source=model_source)
    root = object_cache._root()
    entry = root / "shallow-water-first-pass"
    with (root / "shallow-water-first-pass.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not entry.exists():
            with tempfile.TemporaryDirectory(dir=root) as stage:
                build = Path(stage) / "build"
                build.mkdir()
                run = run_fortran(build, ir, sid=sid, deps=deps)
                run.proc.check_returncode()
                (build / "process.json").write_text(json.dumps(vars(run.proc)), encoding="utf-8")
                build.rename(entry)
    # Each continuation writes and merges only into its own copy.
    shutil.copytree(entry / "run", tmp / "run")
    shutil.copy2(entry / "bin", tmp / "bin")
    proc = subprocess.CompletedProcess(**json.loads((entry / "process.json").read_text()))
    return Run(tmp, proc)


@pytest.mark.e2e
class CertifiedModelEndToEndTest(unittest.TestCase):
    """The driver over a certified kernel: every test's status is the certified run's, which
    is every test's `expected_outcome` on these two nodes (issue #589 PR-1b's end to end; the
    swe2d model is the certified one cut to `__step`, `data/driver_e2e/`). The swe2d fixture
    carries a continuation case (issue #632 P2), which `run_second_pass` runs in a process of
    its own as `Validate.execute` does, so its restart test is judged on the certified model."""

    def _verdict(self, ir_path: Path, sid: str, deps: tuple[str, ...],
                 output_format: str = "json") -> dict[str, Any]:
        ir = load_yaml_fixture(ir_path)
        perf, statuses = self._statuses(ir, sid, deps, output_format)
        expected = {t["test_id"]: t["expected_outcome"] for t in ir["io_contract"]["tests"]}
        self.assertEqual(statuses, expected)
        return perf

    def _statuses(self, ir: dict[str, Any], sid: str, deps: tuple[str, ...],
                  output_format: str = "json", model_source: str | None = None
                  ) -> tuple[dict[str, Any], dict[str, str]]:
        """The perf record and each test's status of ``ir``'s run over the node's model (or
        ``model_source``)."""
        with tempfile.TemporaryDirectory() as tmp:
            run = _certified_model_run(Path(tmp), ir, sid, deps, output_format, model_source)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self.assertEqual(sorted(run_second_pass(run, ir)),
                             sorted(c["case_id"] for c in ir["case"]["test_case_set"]
                                    if pe.RESTART_CASE_KEY in c))
            records = pe.evaluate_primary_predicates(ir, Path(tmp) / "run",
                                                     output_format=output_format)
            verdict = verdict_evaluator.evaluate_verdict(ir["io_contract"]["tests"], records)
            return run.perf(), {t["test_id"]: t["status"] for t in verdict["per_test"]}

    def test_coriolis_one_call(self) -> None:
        perf = self._verdict(DRIVE_IR / "coriolis_0.2.0.spec.ir.yaml",
                             "dynamics_shallow_water_source_2d_coriolis", ())
        self.assertEqual(perf["steps"], 7)

    def test_coriolis_negative_extent_guard_cases(self) -> None:
        """Issue #788 §2 (Q3 a-i): a negative `nx` / `ny` on a case only an `xfail` test targets
        reaches the kernel, whose guard is what the test judges. The certified kernel refuses
        it; a kernel that guards only the zero extent (the prior trial's `zero_only_extent_guard`
        control) accepts it and fails the test, while every zero-extent test still holds."""
        ir = load_yaml_fixture(DRIVE_IR / "coriolis_0.2.0.spec.ir.yaml")
        cases = {c["case_id"]: c for c in ir["case"]["test_case_set"]}
        added = []
        for axis, base in (("nx", "l0_nx0"), ("ny", "l0_ny0")):
            case = copy.deepcopy(cases[base])
            case["case_id"] = f"l0_{axis}_negative"
            case["inputs"]["grid"][axis] = -1
            ir["case"]["test_case_set"].append(case)
            test_id = f"l0_negative_{axis}_xfail"
            added.append(test_id)
            ir["io_contract"]["tests"].append(
                {"test_id": test_id, "expected_outcome": "xfail",
                 "target_cases": [case["case_id"]], "quantities": ["guard_pass"]})
            ir["io_contract"]["predicates"].append(
                {"test_id": test_id, "quantity": "guard_pass", "target_cases": [case["case_id"]],
                 "per_case": True, "expr": "final.guard_pass", "op": "eq", "value": 0.0})
        self.assertEqual(pe.drive_violations(ir, kind="component"), [])
        # the case file is the zero-extent case's but for the input the kernel reads
        payloads = pe.evaluate_case_inputs(ir)
        for axis, base in (("nx", "l0_nx0"), ("ny", "l0_ny0")):
            self.assertEqual(payloads[f"l0_{axis}_negative"],
                             {**payloads[base], f"inputs.grid.{axis}": -1})
        sid = "dynamics_shallow_water_source_2d_coriolis"
        expected = {t["test_id"]: t["expected_outcome"] for t in ir["io_contract"]["tests"]}
        _perf, statuses = self._statuses(ir, sid, ())
        self.assertEqual(statuses, expected)
        guard = "\n    guard_pass = (ncomp == 3) .and. (nx >= 1) .and. (ny >= 1)\n"
        source = (DATA / f"{sid}_model.f90").read_text()
        self.assertEqual(source.count(guard), 1)
        _perf, statuses = self._statuses(
            ir, sid, (), model_source=source.replace(
                guard, "\n    guard_pass = (ncomp == 3) .and. (nx /= 0) .and. (ny /= 0)\n"))
        self.assertEqual(statuses, {**expected, **{t: "fail" for t in added}})

    def test_shallow_water2d_loop(self) -> None:
        perf = self._verdict(DRIVE_IR / "shallow_water2d_0.4.7" / "spec.ir.yaml",
                             "shallow_water2d",
                             ("dynamics_shallow_water_boundary_2d_periodic_copy",
                              "dynamics_shallow_water_flux_2d_rusanov_p0",
                              "dynamics_shallow_water_time_update_2d_ssprk2"))
        # the figures the certified run recorded (2026-11-03)
        self.assertEqual((perf["steps"], perf["cells_updated"]), (9546, 89930752))

    def test_both_over_the_netcdf_harness(self) -> None:
        """The same two nodes, every case and the continuation, at their expected outcomes over
        the `netcdf` harness's hand model (issue #644 P5b)."""
        perf = self._verdict(DRIVE_IR / "coriolis_0.2.0.spec.ir.yaml",
                             "dynamics_shallow_water_source_2d_coriolis", (), "netcdf")
        self.assertEqual(perf["steps"], 7)
        perf = self._verdict(DRIVE_IR / "shallow_water2d_0.4.7" / "spec.ir.yaml",
                             "shallow_water2d", SW2D_COMPONENTS_047, "netcdf")
        self.assertEqual((perf["steps"], perf["cells_updated"]), (9546, 89930752))


# --- A `problem` over a `problem` (the system tier, Part 1, PR-S1) ---------------------------
#
# The composite `shallow_water2d_rotating` (`data/driver_e2e/shallow_water2d_rotating_model.f90`,
# hand-written) calls the member `shallow_water2d__step` and then, every `rotation_every` steps,
# one RK4 step of the Coriolis source. Its drive IR is the member's 0.4.7 IR with the composite's
# arguments added: `step`, the case inputs `rotation` / `rotation_every`, and `f` a snapshot
# schema variable bound as `state.f`, as `z_b` is.

SW2D_COMPONENTS = ("dynamics_shallow_water_boundary_2d_periodic_copy",
                   "dynamics_shallow_water_flux_2d_rusanov_p0",
                   "dynamics_shallow_water_time_update_2d_ssprk2")
CORIOLIS = "dynamics_shallow_water_source_2d_coriolis"
RK4 = "dynamics_shallow_water_time_update_2d_rk4"
ROTATING = "shallow_water2d_rotating"
ROTATING_NODE_KEY = f"problem/{ROTATING}@0.1.0"
#: The composite's direct dependencies, as its IR's `dependency.direct_deps` names them.
ROTATING_DIRECT_DEPS = (("problem", "shallow_water2d", "0.5.1", "shallow_water2d__step"),
                        ("component", CORIOLIS, "0.2.0", f"{CORIOLIS}__apply"),
                        ("component", RK4, "0.1.1", f"{RK4}__advance"))
#: What `run_fortran` links before the composite (the harness is implicit): the member's
#: components, the member, then the composite's own components.
ROTATING_LINK = (*SW2D_COMPONENTS, "shallow_water2d", CORIOLIS, RK4)


def shallow_water2d_ir() -> dict[str, Any]:
    return load_yaml_fixture(DRIVE_IR / "shallow_water2d_0.4.7" / "spec.ir.yaml")


def shallow_water2d_rotating_ir(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """The composite's drive IR over `cases`, derived from the member's 0.4.7 IR."""
    ir = shallow_water2d_ir()
    op = f"{ROTATING}__step"
    ir["meta"].update({"node_key": ROTATING_NODE_KEY, "spec_id": ROTATING,
                       "spec_version": "0.1.0"})
    spec_dir = f"spec/problem/dynamics/shallow_water/{ROTATING}"
    ir["meta"]["source_refs"] = {"controlled_spec": f"{spec_dir}/controlled_spec.md",
                                 "tests": f"{spec_dir}/tests.md",
                                 "deps": f"{spec_dir}/deps.yaml"}
    ir["dependency"] = {
        "node_key": ROTATING_NODE_KEY,
        "direct_deps": [{"kind": kind, "node_key": f"{kind}/{sid}@{ver}", "operations": [o]}
                        for kind, sid, ver, o in ROTATING_DIRECT_DEPS]}
    ir["case"]["test_case_set"] = cases
    step = ir["drive"]["step"]
    step["operation"] = op
    step["arguments"].update({"step": "step", "rotation": "inputs.rotation.on",
                              "rotation_every": "inputs.rotation.every", "f": "state.f"})
    entry = ir["public_api"]["signatures"][0]
    args: list[dict[str, Any]] = []
    for arg in entry["signature"]["args"]:
        if arg["name"] == "z_b":
            args += [{"intent": "in", "name": n, "rank": 0, "spec": {"type": "integer"}}
                     for n in ("step", "rotation", "rotation_every")]
            args.append({"dims": ["nx", "ny"], "intent": "in", "name": "f", "rank": 2,
                         "spec": dict(REAL)})
        args.append(arg)
    entry["signature"]["args"] = args
    entry["signature"]["name"] = entry["symbol"] = op
    ir["public_api"]["published_operations"][0]["operation_id"] = op
    variables = ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"]["variables"]
    variables.insert([v["name"] for v in variables].index("z_b") + 1,
                     {"name": "f", "shape_expr": "[nx, ny]"})
    # the member samples its whole state at one stride; the composite's `f` with it
    ir["drive"]["history"]["f"] = ir["drive"]["history"]["z_b"]
    return ir


def with_rotation(case: dict[str, Any], *, on: int, every: int, f0: float) -> dict[str, Any]:
    """`case` with the composite's inputs: the selector, the interval and a uniform `f = f0`."""
    out = copy.deepcopy(case)
    out["inputs"]["rotation"] = {"on": on, "every": every, "f0": f0}
    out["initial_state"]["f"] = "inputs.rotation.f0"
    return out


def rotating_section_5_1(ir: dict[str, Any]) -> str:
    """A §5.1 canonical interface block equal to `ir`'s `public_api` (for a fixture
    `controlled_spec.md`), so the signature pin reads the surface the IR declares."""
    block = {"module_parameters": ir["public_api"]["module_parameters"], "types": [],
             "procedures": [e["signature"] for e in ir["public_api"]["signatures"]]}
    body = yaml.safe_dump(block, sort_keys=False)
    return f"### 5.1 Canonical interface block\n\n```yaml\n{body}```\n"


def rotating_closure_graph(repo: Path) -> dict[str, Any]:
    """The two-level dependency graph of the composite, built by `build_dependency_graph` over a
    fixture repository written into `repo`: composite -> member problem -> its three
    components, and composite -> Coriolis, RK4."""
    from tools.dependency_graph import build_dependency_graph
    from tools.tests.orchestration_fixtures import ensure_spec_entry

    def deps(components: tuple[str, ...], problems: tuple[str, ...] = ()) -> str:
        text = "dependencies:\n  components:\n" + "".join(
            f"    - component_id: {c}\n      version_constraint: \">=0.1.0\"\n"
            for c in components)
        text += "  profiles: []\n  infrastructure: []\n"
        if problems:
            text += "  problems:\n" + "".join(
                f"    - problem_id: {p}\n      version_constraint: \">=0.1.0\"\n"
                for p in problems)
        return text

    for sid, version in zip(SW2D_COMPONENTS, ("0.2.1", "0.2.1", "0.4.1")):
        ensure_spec_entry(repo, f"component/{sid}@{version}")
    ensure_spec_entry(repo, f"component/{CORIOLIS}@0.2.0")
    ensure_spec_entry(repo, f"component/{RK4}@0.1.1")
    ensure_spec_entry(repo, "problem/shallow_water2d@0.5.1", deps_yaml=deps(SW2D_COMPONENTS))
    ensure_spec_entry(repo, ROTATING_NODE_KEY,
                      deps_yaml=deps((CORIOLIS, RK4), ("shallow_water2d",)))
    graph, error = build_dependency_graph(
        repo, target_spec_ref=f"spec/problem/{ROTATING}", target_node_key=ROTATING_NODE_KEY)
    if error is not None:
        raise AssertionError(error)
    return graph


def rotating_closure(graph: dict[str, Any]) -> list[str]:
    """The composite's closure spec_ids in compile order, as `_closure_nodes_from_graph` decides
    it. `all_nodes` is handed over REVERSED: the builder already lists it deepest first (and
    `component/` sorts before `problem/`), so only a reversed input observes the order the
    function imposes."""
    from tools.orchestration_runtime import _closure_nodes_from_graph
    shuffled = {**graph, "all_nodes": list(reversed(graph["all_nodes"]))}
    return [nk.split("/", 1)[1].split("@", 1)[0]
            for nk in _closure_nodes_from_graph(shuffled, ROTATING_NODE_KEY)]


def render_rotating_makefile(closure: list[str]) -> str:
    """The make control file Build writes for the composite, over
    `closure` (spec_ids, deepest first), for the fortran_cpu toolchain."""
    from tools.backends import registry
    from tools.tests.control_file_fixture import render_model_and_runner
    rules = registry.capability_module("language", "fortran", "control_file").rules(
        standard="f2008", parallel_backend="openmp")
    return render_model_and_runner(
        rules=rules, compiler="gfortran", bin_name=f"{ROTATING}_runner", cases_default="c",
        model_stem=f"{ROTATING}_model", runner_stem=f"{ROTATING}_runner", closure=closure,
        capture_dirs=capture_store.run_dirs("json"))


@pytest.mark.e2e
class ProblemOverProblemEndToEndTest(unittest.TestCase):
    """The composing fixture built and run by the host-rendered driver over the member fixture,
    the certified Coriolis source and the certified RK4 source (`data/driver_e2e/`)."""

    def test_a_problem_over_a_problem_dependency_builds_and_runs(self) -> None:
        member_ir = shallow_water2d_ir()
        base = next(c for c in member_ir["case"]["test_case_set"]
                    if c["case_id"] == "swe2d_ref_n032_sx000_sy000_dts100")
        cid = base["case_id"]

        # (a) Rotation off: the composite's final state is the member's own run of the same
        # case, bitwise. The member is built here from its 0.4.7 IR cut to the case.
        member_ir["case"]["test_case_set"] = [base]
        off = shallow_water2d_rotating_ir([with_rotation(base, on=0, every=1, f0=5.0)])
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            member = run_fortran(Path(a), member_ir, sid="shallow_water2d", deps=SW2D_COMPONENTS)
            composite = run_fortran(Path(b), off, sid=ROTATING, deps=ROTATING_LINK)
            for run in (member, composite):
                self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            m, c = member.snapshot(cid), composite.snapshot(cid)
        self.assertEqual((c["ok"], c["step"]), (1.0, m["step"]))
        self.assertGreater(m["step"], 0)
        for name in ("h", "hu", "hv"):
            diff = float(np.max(np.abs(np.asarray(c[name]) - np.asarray(m[name]))))
            self.assertEqual(diff, 0.0, name)

        # (b) Rotation on over a flat state at rest in `h`, uniform velocity, uniform `f`: the
        # member is the identity there, so each rotation call is one RK4 step of
        # dz/dt = -i f z on z = hu + i hv (the Coriolis spec's source [0, f hv, -f hu]), and the
        # final z is z0 * R(-i f k dt)^n, R the RK4 polynomial, n the steps s in 0..n_step-1 with
        # mod(s + 1, k) == 0 (the driver's `step` is the committed count s during call s + 1).
        flat = next(c for c in shallow_water2d_ir()["case"]["test_case_set"]
                    if c["case_id"] == "swe2d_flat_ref_n032_sx000_sy000_dts100")
        f0, hu0, hv0, n_step = 5.0, 0.3, 0.1, 40
        ks = (1, 3, 4)
        cases = []
        for k in ks:
            case = with_rotation(flat, on=1, every=k, f0=f0)
            case["case_id"] = f"rot_flat_k{k}"
            case["initial_state"].update({"h": "inputs.constants.H_0", "hu": str(hu0),
                                          "hv": str(hv0)})
            case["derived"]["n_step"] = str(n_step)
            case["inputs"]["history"]["every"] = 0
            cases.append(case)
        closed: dict[int, complex] = {}
        with tempfile.TemporaryDirectory() as t:
            run = run_fortran(Path(t), shallow_water2d_rotating_ir(cases), sid=ROTATING,
                              deps=ROTATING_LINK)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            for k in ks:
                cid = f"rot_flat_k{k}"
                inputs = json.loads((Path(t) / "ir" / "case_inputs" / f"{cid}.json").read_text())
                np.testing.assert_array_equal(np.asarray(inputs["f"]), f0)
                np.testing.assert_array_equal(np.asarray(inputs["z_b"]), 0.0)
                dt = inputs["derived.dt"]
                w = -1j * f0 * k * dt
                calls = sum(1 for s in range(n_step) if (s + 1) % k == 0)
                closed[k] = complex(hu0, hv0) * (1 + w + w**2 / 2 + w**3 / 6 + w**4 / 24) ** calls
                final = run.snapshot(cid)
                self.assertEqual((final["ok"], final["step"]), (1.0, n_step))
                err = max(float(np.max(np.abs(np.asarray(final["hu"]) - closed[k].real))),
                          float(np.max(np.abs(np.asarray(final["hv"]) - closed[k].imag))))
                h0 = np.asarray(inputs["h"])
                drift = float(np.max(np.abs(np.asarray(final["h"]) - h0)))
                with self.subTest(k=k):
                    # Rounding over 40 linear RK4 steps is a few 1e-16 on |z| ~ 0.3; 1e-12
                    # leaves three orders above it and is far below what separates the
                    # intervals (asserted below).
                    self.assertLess(err, 1e-12)
                    self.assertEqual(drift, 0.0)
        # The tolerance discriminates: each interval's closed form is 1e3 tolerances from the
        # others' and from no rotation at all, and k = 3 (40 = 13 * 3 + 1) is the interval
        # whose call count depends on the firing phase `mod(step + 1, k) == 0`.
        for k1, k2 in ((1, 3), (1, 4), (3, 4)):
            self.assertGreater(abs(closed[k1] - closed[k2]), 1e3 * 1e-12)
        for k in ks:
            self.assertGreater(abs(closed[k] - complex(hu0, hv0)), 1e-2)

    def test_the_control_file_orders_a_two_level_closure_deepest_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            closure = rotating_closure(rotating_closure_graph(Path(tmp)))
        self.assertEqual(sorted(closure), sorted(ROTATING_LINK))
        member = closure.index("shallow_water2d")
        self.assertTrue(all(closure.index(c) < member for c in SW2D_COMPONENTS), closure)
        makefile = render_rotating_makefile(closure)
        dep_objs = [f"$(OBJDIR)/{d}_model.o" for d in closure]
        linked = re.search(r"^\$\(BINDIR\)/\$\(BIN\): (.*) \|", makefile, re.MULTILINE)
        self.assertEqual(linked.group(1).split(), [
            *dep_objs, f"$(OBJDIR)/{ROTATING}_model.o", f"$(OBJDIR)/{ROTATING}_runner.o"])
        member_rule = re.search(r"^\$\(OBJDIR\)/shallow_water2d_model\.o: (.*)$", makefile,
                                re.MULTILINE).group(1).split()
        for component in SW2D_COMPONENTS:
            self.assertIn(f"$(OBJDIR)/{component}_model.o", member_rule)
        self.assertNotIn(f"$(OBJDIR)/{ROTATING}_model.o", member_rule)
        model_rule = re.search(rf"^\$\(OBJDIR\)/{ROTATING}_model\.o: (.*)$", makefile,
                               re.MULTILINE).group(1).split()
        self.assertLessEqual(set(dep_objs), set(model_rule))

        if shutil.which("make") is None or shutil.which("gfortran") is None:
            self.skipTest("make or gfortran is not on PATH: the rendered file is not run")
        # The rendered file, run over the staged fixtures as the conductor stages them (the
        # harness first, as `pipeline_closure_nodes` puts it): it builds the composite.
        flat = next(c for c in shallow_water2d_ir()["case"]["test_case_set"]
                    if c["case_id"] == "swe2d_flat_ref_n032_sx000_sy000_dts100")
        ir = shallow_water2d_rotating_ir([with_rotation(flat, on=1, every=2, f0=5.0)])
        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            ids = _prepare(out, ir, None)
            staged = ["harness_fortran_cpu", *closure, ROTATING]
            for stem in staged:
                shutil.copy(DATA / f"{stem}_model.f90", out)
            (out / f"{ROTATING}_runner.f90").write_text(
                f_runner.render_runner(ir, ROTATING, "harness_fortran_cpu", target=CPU,
                    harness_provides=provides_for("harness_fortran_cpu")))
            (out / "Makefile").write_text(render_rotating_makefile(staged[:-1]))
            build = subprocess.run(["make", "all", "BIN=bin"], cwd=out, capture_output=True,
                                   text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stdout[-2000:] + build.stderr[-2000:])
            order = [line.split()[-1] for line in build.stdout.splitlines() if " -o " in line]
            self.assertLess(order.index("./shallow_water2d_model.o"),
                            order.index(f"./{ROTATING}_model.o"))
            run = _exec(out, ids)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self.assertEqual(run.snapshot(ids[0])["ok"], 1.0)


def rotating_netcdf_ir() -> dict[str, Any]:
    """The composite over three cases of the member's IR with rotation on: the 64-cell case, its
    continuation (a restart point at step 90 of the base, read back to start the second pass)
    and the guard case (the kernel refuses a step, so the final record holds `ok = 0`). Each
    test the IR keeps names only these cases."""
    member = shallow_water2d_ir()["case"]["test_case_set"]
    ids = ("swe2d_ref_n064_sx000_sy000_dts100", "swe2d_ref_n064_sx000_sy000_dts100_cont",
           "swe2d_guard_n032_sx000_sy000_dts240")
    cases = []
    for c in member:
        if c["case_id"] not in ids:
            continue
        if pe.is_continuation(c):   # the base's state, `f` included, is its initial state
            c = copy.deepcopy(c)
            c["inputs"]["rotation"] = {"on": 1, "every": 3, "f0": 0.5}
            cases.append(c)
        else:
            cases.append(with_rotation(c, on=1, every=3, f0=0.5))
    ir = shallow_water2d_rotating_ir(cases)
    io = ir["io_contract"]
    io["tests"] = [t for t in io["tests"] if set(t["target_cases"]) <= set(ids)]
    kept = {t["test_id"] for t in io["tests"]}
    io["predicates"] = [p for p in io["predicates"] if p["test_id"] in kept]
    return ir


def every_record(output_format: str, snap_dir: Path, case_ids: list[str]) -> dict[str, Any]:
    """Every record of each case through the store of ``output_format``: the initial and final
    records, the series, each sample and each restart point, by group and step."""
    store = capture_store.store(output_format)
    out: dict[str, Any] = {}
    for cid in case_ids:
        for group in (capture_store.INITIAL, capture_store.FINAL, capture_store.SERIES):
            out[(cid, group)] = store.read_record(snap_dir, group, cid)
        for step in store.history_steps(snap_dir, cid):
            out[(cid, "history", step)] = store.read_record(snap_dir, capture_store.HISTORY,
                                                            cid, step)
        for step in store.restart_point_steps(snap_dir, cid):
            out[(cid, "restart_point", step)] = store.read_record(
                snap_dir, capture_store.RESTART_POINT, cid, step)
    return out


@pytest.mark.e2e
class NetcdfHarnessEndToEndTest(unittest.TestCase):
    """The `netcdf` harness's hand model (issue #644 P5b) under the host-rendered driver of the
    composite `shallow_water2d_rotating`, run with its second pass as `Validate.execute` runs
    it, against the same driver over the `json` harness's hand model: every record the two
    stores read is equal, bit for bit, and every test has the same status. The netcdf run is
    the first a Fortran writer of the layout made under the driver: the restart-point reader,
    `write_continuation_inputs`, `continuation_start_violation` and the continuation merge
    read and move its files here, and `evaluate_primary_predicates` judges them."""

    def test_the_netcdf_harness_writes_what_the_json_harness_writes(self) -> None:
        ir = rotating_netcdf_ir()
        cases = [c["case_id"] for c in ir["case"]["test_case_set"]]
        statuses, records = {}, {}
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for fmt, tmp in (("json", Path(a)), ("netcdf", Path(b))):
                run = run_fortran(tmp, copy.deepcopy(ir), sid=ROTATING, deps=ROTATING_LINK,
                                  output_format=fmt)
                self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
                self.assertEqual(run_second_pass(run, ir),
                                 ["swe2d_ref_n064_sx000_sy000_dts100_cont"])
                verdict = verdict_evaluator.evaluate_verdict(
                    ir["io_contract"]["tests"],
                    pe.evaluate_primary_predicates(ir, tmp / "run", output_format=fmt))
                statuses[fmt] = {t["test_id"]: t["status"] for t in verdict["per_test"]}
                records[fmt] = every_record(fmt, run.snapshots, cases)
            self.assertEqual(sorted(p.name for p in Path(b, "run/raw/state_snapshots").iterdir()
                                    if p.suffix == ".nc"), sorted(f"{c}.nc" for c in cases))
        self.assertTrue(statuses["json"])
        self.assertEqual(statuses["netcdf"], statuses["json"])
        self.assertEqual(set(records["netcdf"]), set(records["json"]))
        # the run holds every kind of record: samples and restart points of the base, the
        # continuation's own, a refused step's final record
        kinds = {key[1] for key in records["json"]}
        self.assertEqual(kinds, {"initial", "final", "series", "history", "restart_point"})
        for key, doc in records["json"].items():
            with self.subTest(record=key):
                got = records["netcdf"][key]
                self.assertEqual(set(got), set(doc))
                for name, value in doc.items():
                    np.testing.assert_array_equal(np.asarray(got[name]), np.asarray(value))


def every_record_or_why(output_format: str, snap_dir: Path,
                        case_ids: list[str]) -> dict[str, Any]:
    """`every_record`, with a record a store does not read as its refusal kind."""
    store = capture_store.store(output_format)
    out: dict[str, Any] = {}
    for cid in case_ids:
        for group in (capture_store.INITIAL, capture_store.FINAL, capture_store.SERIES):
            try:
                out[(cid, group)] = store.read_record(snap_dir, group, cid)
            except capture_store.CaptureError as exc:
                out[(cid, group)] = ("unread", exc.absent)
        for step in store.history_steps(snap_dir, cid):
            out[(cid, "history", step)] = store.read_record(snap_dir, capture_store.HISTORY,
                                                            cid, step)
        for step in store.restart_point_steps(snap_dir, cid):
            out[(cid, "restart_point", step)] = store.read_record(
                snap_dir, capture_store.RESTART_POINT, cid, step)
    return out


@pytest.mark.e2e
class NetcdfDriverEdgeCaseTest(unittest.TestCase):
    """The driver's edge cases over the two Fortran harnesses (issue #644 P5b): no sample
    (`every = 0`, and one step under a stride of two), a stride per variable with one variable
    never sampled, an `init` that refuses, and a one-call node. The `netcdf` model
    defines a variable's `history` group only when the case may sample it, so these are the
    cases whose files differ most from a run with every group in use. Each record the two stores
    read is equal, and the post-execute gate's raw-evidence check says the same of both (its
    list holds the stub quality check's findings on both, and would hold any raw-evidence one).
    These toy IRs declare no predicate; `CertifiedModelEndToEndTest` judges predicates."""

    VARIANTS = {
        "every_zero": (lambda: loop_ir(0, 1, every=0), "drv_toy"),
        "one_step_under_the_stride": (lambda: loop_ir(0, n_step=1, every=2), "drv_toy"),
        "strides_one_unsampled": (lambda: strides_ir(eu=0), "drv_toy"),
        "init_refused": (lambda: init_ir(0, 10), "drv_toy"),
        "one_call": (lambda: call_ir(0, 1), "drv_toy"),
    }

    def test_each_edge_case_reads_the_same_in_both_formats(self) -> None:
        from tools.tests.test_netcdf_capture_store import _post_execute
        for name, (build, sid) in self.VARIANTS.items():
            with self.subTest(variant=name):
                ir = build()
                cases = [c["case_id"] for c in ir["case"]["test_case_set"]]
                seen = {}
                for fmt in ("json", "netcdf"):
                    with tempfile.TemporaryDirectory() as tmp:
                        run = run_fortran(Path(tmp), copy.deepcopy(ir), sid=sid,
                                          output_format=fmt)
                        self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
                        seen[fmt] = (
                            every_record_or_why(fmt, run.snapshots, cases),
                            pe.evaluate_primary_predicates(ir, Path(tmp) / "run",
                                                           output_format=fmt),
                            _post_execute(self, Path(tmp) / "run", ir, fmt))
                self.assertTrue(seen["json"][0])
                self.assertEqual(seen["netcdf"][1:], seen["json"][1:])
                self.assertEqual(set(seen["netcdf"][0]), set(seen["json"][0]))
                for key, doc in seen["json"][0].items():
                    got = seen["netcdf"][0][key]
                    if isinstance(doc, tuple):
                        self.assertEqual(got, doc, key)
                        continue
                    self.assertEqual(set(got), set(doc), key)
                    for member, value in doc.items():
                        np.testing.assert_array_equal(np.asarray(got[member]),
                                                      np.asarray(value), err_msg=str(key))


class ComposingModelGateTest(unittest.TestCase):
    """The composing fixture passes the `problem` model gates with the member among its
    dependencies, and each gate refuses a mutation of it in its own reach."""

    DEPS = ["shallow_water2d", CORIOLIS, RK4]
    CALL = "    call shallow_water2d__step(nx, ny, dx, dy, g, dt, t, z_b, h, hu, hv, member_ok)\n"

    def _text(self) -> str:
        return (DATA / f"{ROTATING}_model.f90").read_text()

    def _gates(self, text: str) -> list[str]:
        from tools.backends.language.fortran import source
        found: list[str] = []
        source.model_source_gates(
            node_key=ROTATING_NODE_KEY, model_file=Path("m.f90"), text=text,
            dep_spec_ids=self.DEPS, violations=found, multidim_spec_id=ROTATING,
            init_member_ids=())
        return found

    def _calls(self, text: str) -> list[str]:
        from tools.backends.language.fortran import source
        found: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{ROTATING}_model.f90"
            path.write_text(text)
            source.validate_dependency_operations([path], self.DEPS, found)
        return found

    def test_the_composing_fixture_passes_the_model_source_gates(self) -> None:
        self.assertEqual(self._gates(self._text()), [])
        self.assertEqual(self._calls(self._text()), [])

    def test_the_composing_fixture_without_its_member_call_is_refused(self) -> None:
        """The dependency-call gate refuses the fixture with the member's call removed. The
        dataflow gate does not: it reads the calls a model MAKES, and the RK4 call's result
        still reaches the state."""
        cut = self._text().replace(self.CALL, "    member_ok = .true.\n")
        self.assertNotEqual(cut, self._text())
        self.assertTrue(any("missing dependency operation call (shallow_water2d__*)" in v
                            for v in self._calls(cut)), self._calls(cut))
        self.assertEqual(self._gates(cut), [])

    def test_a_tendency_that_discards_the_coriolis_result_is_refused(self) -> None:
        """The dataflow gate reads the composite's tendency: one that drops the Coriolis
        operation's output is refused, so the passing row is not vacuous."""
        cut = self._text().replace("    dUdt = s\n", "    dUdt = 1.0_dp\n")
        self.assertNotEqual(cut, self._text())
        self.assertTrue(any("coriolis_tendency does not propagate" in v
                            for v in self._gates(cut)), self._gates(cut))


CMP_MEM, CMP_SUB = "cmp_mem", "cmp_sub"
CMP_SUB_NODE_KEY = f"problem/{CMP_SUB}@0.1.0"
_CMP_INIT_ARGS = [_arg("nx", "in", INT), _arg("mode", "in", INT), _arg("u", "out", REAL, ["nx"]),
                  _arg("dt", "out", REAL), _arg("n_plan", "out", INT),
                  _arg("init_ok", "out", LOGICAL)]


def cmp_ir(sid: str, cases: list[dict[str, Any]]) -> dict[str, Any]:
    """The IR of the member (`cmp_mem`) or of the composite over it (`cmp_sub`, issue #632 P3):
    `init` writes the state and the loop plan; the composite's `__step` takes `substeps`."""
    step_args = [_arg("nx", "in", INT), _arg("dt", "in", REAL), _arg("t", "in", REAL)]
    step_bind = {"nx": "inputs.grid.nx", "dt": "state.dt", "t": "time"}
    if sid == CMP_SUB:
        step_args.append(_arg("substeps", "in", INT))
        step_bind["substeps"] = "inputs.substeps"
    step_args += [_arg("u", "inout", REAL, ["nx"]), _arg("ok", "out", LOGICAL)]
    step_bind.update({"u": "state.u", "ok": "state.ok"})
    ops = {f"{sid}__init": _CMP_INIT_ARGS, f"{sid}__step": step_args}
    ir = {
        "meta": {"spec_id": sid, "spec_kind": "problem", "node_key": f"problem/{sid}@0.1.0"},
        "public_api": {
            "published_operations": [{"operation_id": op} for op in ops],
            "module_parameters": [{"name": "dp", "value": "float64"}],
            "signatures": [{"symbol": op, "signature": {"kind": "subroutine", "name": op,
                                                        "args": args}}
                           for op, args in ops.items()]},
        "drive": {
            "init": {"operation": f"{sid}__init", "result": "init_ok", "arguments": {
                "nx": "inputs.grid.nx", "mode": "inputs.mode", "u": "state.u", "dt": "state.dt",
                "n_plan": "state.n_plan", "init_ok": "state.init_ok"}},
            "step": {"operation": f"{sid}__step", "result": "ok", "arguments": step_bind},
            "loop": {"n_step": "state.n_plan", "dt": "state.dt", "t_start": "inputs.t_start",
                     "t_end": "inputs.t_end"},
            **sampled(("u", "dt", "n_plan", "init_ok", "ok"))},
        "case": {"test_case_set": cases},
        "io_contract": {"raw_requirements": {"required_evidence": [
            {"artifact": "state_snapshots", "required": True,
             "schema": {"time_variable": "t", "variables": [
                 {"name": n, "shape_expr": s} for n, s in (
                     ("u", "[nx]"), ("dt", "scalar"), ("n_plan", "scalar"),
                     ("init_ok", "scalar"), ("ok", "scalar"))]}}]}},
    }
    if sid == CMP_SUB:
        ir["dependency"] = {"direct_deps": [{"node_key": f"problem/{CMP_MEM}@0.1.0",
                                             "operations": [f"{CMP_MEM}__init",
                                                            f"{CMP_MEM}__step"]}]}
    return ir


def cmp_case(case_id: str, mode: int, substeps: int | None = None) -> dict[str, Any]:
    inputs: dict[str, Any] = {"grid": {"nx": 4}, "mode": mode, "t_start": 0.0, "t_end": 1.5,
                              "every": 1}
    if substeps is not None:
        inputs["substeps"] = substeps
    return {"case_id": case_id, "inputs": inputs}


def cmp_section_5_1(ir: dict[str, Any]) -> str:
    """A §5.1 block equal to `ir`'s `public_api` signatures."""
    block = {"module_parameters": ir["public_api"]["module_parameters"], "types": [],
             "procedures": [e["signature"] for e in ir["public_api"]["signatures"]]}
    return ("### 5.1 Canonical interface block\n\n```yaml\n"
            + yaml.safe_dump(block, sort_keys=False) + "```\n")


class ComposingInitEndToEndTest(unittest.TestCase):
    """Issue #632 P3: a composite over a member that publishes `__init`, in the subcycling shape
    (`data/driver_e2e/cmp_sub_model.f90` over `cmp_mem_model.f90`), rendered, built and run
    through both passes by the host's own driver and second pass. The member's `__init`
    establishes private state from the case's `mode`, so a composite that did not call it in
    every process, for every case, would not reproduce the member's captures."""

    def test_the_composite_runs_both_passes_and_agrees_with_its_member(self) -> None:
        # a1 and c1 are the same configuration around b2, which has another mode: the repeat
        # case of `docs/TESTS.md`. b2_cont continues b2 from its sample at step 2.
        cases = [cmp_case("a1", 1, 1), cmp_case("b2", 2, 2), cmp_case("c1", 1, 1)]
        cont = {**cmp_case("b2", 2, 2), "case_id": "b2_cont", "restart": {"from": "b2",
                                                                          "step": 2}}
        ir = cmp_ir(CMP_SUB, [*cases, cont])
        member_ir = cmp_ir(CMP_MEM, [cmp_case("a1", 1), cmp_case("b2", 2)])
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            composite = run_fortran(Path(a), ir, sid=CMP_SUB, deps=(CMP_MEM,))
            member = run_fortran(Path(b), member_ir, sid=CMP_MEM)
            for run in (composite, member):
                self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            self.assertEqual(run_second_pass(composite, ir), ["b2_cont"])
            final = {cid: composite.snapshot(cid) for cid in ("a1", "b2", "c1", "b2_cont")}
            member_a1 = member.snapshot("a1")
            member_b2 = member.snapshot("b2")
        for cid in ("a1", "b2", "c1"):
            self.assertEqual((final[cid]["ok"], final[cid]["init_ok"], final[cid]["step"]),
                             (1.0, 1.0, 6.0), cid)
        # substeps 1: the member's own run, bitwise, every state variable
        for name in ("u", "dt", "n_plan"):
            self.assertEqual(final["a1"][name], member_a1[name], name)
        # the repeat case equals the first; the continuation equals its base
        self.assertEqual(final["c1"]["u"], final["a1"]["u"])
        self.assertEqual({k: v for k, v in final["b2_cont"].items() if k != "case_id"},
                         {k: v for k, v in final["b2"].items() if k != "case_id"})
        # substeps 2 with another mode is neither the member's b2 nor a1: the inputs reached it
        self.assertNotEqual(final["b2"]["u"], member_b2["u"])
        self.assertNotEqual(final["b2"]["u"], final["a1"]["u"])

    def test_the_composite_passes_its_model_gates_and_each_placement_mutant_is_refused(
            self) -> None:
        """The backend's gates over the fixture: clean as written; each misplacement refused by
        the placement gate (the presence half or the absence half), in its own words."""
        from tools.backends.language.fortran import source
        text = (DATA / f"{CMP_SUB}_model.f90").read_text()
        call = "    call cmp_mem__init(nx, mode, u, dt, n_plan, init_ok)\n"
        in_step = "    dts = dt / real(substeps, dp)\n"
        again = "    call cmp_mem__init(nx, 1, u, dts, j, ok)\n"
        use = "  use cmp_mem_model, only: cmp_mem__init, cmp_mem__step\n"

        def gates(model: str, others: dict[str, str] | None = None) -> list[str]:
            found: list[str] = []
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"{CMP_SUB}_model.f90"
                path.write_text(model)
                for name, body in (others or {}).items():
                    (Path(tmp) / name).parent.mkdir(parents=True, exist_ok=True)
                    (Path(tmp) / name).write_text(body)
                source.model_source_gates(
                    node_key=CMP_SUB_NODE_KEY, model_file=path, text=model,
                    dep_spec_ids=[CMP_MEM], violations=found, multidim_spec_id=None,
                    init_member_ids=(CMP_MEM,))
                source.validate_dependency_operations([path], [CMP_MEM], found)
            return found

        self.assertEqual(gates(text), [])
        # The call by the local name of a module-level rename is the call (the use gate's
        # reader), and the import statement itself is no occurrence.
        renamed = text.replace(use, "  use cmp_mem_model, only: mi => cmp_mem__init, "
                                    "cmp_mem__step\n").replace(call, call.replace(
                                        "cmp_mem__init", "mi"))
        self.assertNotIn("call cmp_mem__init", renamed)
        self.assertEqual(gates(renamed), [])
        mutants = {
            "from __step": (text.replace(in_step, in_step + again), "is named outside"),
            "not from __init": (text.replace(call, "    u = 1.0_dp\n    dt = 0.25_dp\n"
                                             "    n_plan = 6\n    init_ok = .true.\n"),
                                "does not call `cmp_mem__init`"),
            "a third procedure": (text.replace(in_step, in_step + "    call reinit()\n").replace(
                "end module", "  subroutine reinit()\n    real(dp) :: v(1), d\n    integer :: n\n"
                "    logical :: q\n" + again.replace("nx, 1, u, dts, j, ok", "1, 1, v, d, n, q")
                + "  end subroutine reinit\nend module"), "is named outside"),
            "a renamed import": (text.replace(use, use + "  use cmp_mem_model, only: mi => "
                                              "cmp_mem__init\n").replace(
                in_step, in_step + again.replace("cmp_mem__init", "mi")), "a local name for"),
            "a procedure pointer": (text.replace("  implicit none\n", "  implicit none\n"
                                                 "  procedure(), pointer :: pp => null()\n")
                                    .replace(call, "    pp => cmp_mem__init\n" + call),
                                    "other than as the callee"),
            "an actual argument": (text.replace(call, "    call keep(cmp_mem__init)\n" + call),
                                   "other than as the callee"),
            "no __init at all": (text.replace("cmp_sub__init", "cmp_sub__setup"),
                                 "defines no `cmp_sub__init`"),
            "the composite's own __init from __step": (
                text.replace(in_step, in_step + again.replace("cmp_mem__init", "cmp_sub__init")),
                "`cmp_sub__init` is named outside its own definition"),
            # Issue #769: the lint rule OB021 held this until lint left `Generate.gate`.
            "an entry statement in __init": (
                text.replace(call, call + "    entry cmp_sub_again(nx, mode, u, dt, n_plan, "
                                          "init_ok)\n"),
                "an `entry` statement"),
            "a labelled entry after a semicolon": (
                text.replace(call, call + "    u = 1.0_dp; 10 entry cmp_sub_again(nx)\n"),
                "an `entry` statement"),
            # Review round 2 (Codex): a `!$` line the reader cannot take as code made the
            # `!$`-as-code parse fail, and the refusal returned before reading the `entry`.
            # Review round 3: an `entry` behind `!$` is live code on an OpenMP target, so the main
            # path reads the `!$`-as-code view, not the source as written.
            "an entry behind the conditional sentinel": (
                text.replace(call, call + "    !$ entry cmp_sub_again(nx)\n"),
                "an `entry` statement"),
            # Issue #773: a `!$` line the `!$`-as-code reading cannot parse is refused, and the
            # model is read no further; the `entry` beside it is reached on the next attempt (the
            # row above keeps the main path's `entry` coverage).
            "an entry beside an unreadable conditional line": (
                text.replace(call, call + "    entry cmp_sub_again(nx)\n    !$ end do\n"),
                "is not a statement an OpenMP build can compile"),
            # Issue #773: the same line used to return before the PRESENCE and ABSENCE checks.
            "a prose conditional line hides a call from __step": (
                text.replace(in_step, in_step + again + "    !$ NOTE: serial here\n"),
                "is not a statement an OpenMP build can compile"),
            "a prose conditional line hides a missing call": (
                text.replace(call, "    u = 1.0_dp\n    dt = 0.25_dp\n    n_plan = 6\n"
                                   "    init_ok = .true.\n    !$ end do\n"),
                "is not a statement an OpenMP build can compile"),
        }
        for label, (model, phrase) in mutants.items():
            with self.subTest(mutant=label):
                self.assertNotEqual(model, text)
                found = gates(model)
                self.assertTrue(any(phrase in v for v in found), found)
        # A `!$` line that IS code (an OpenMP build compiles it) is no refusal: the refusal is
        # for a line that is not a statement, not for every `!$` line.
        valid_conditional = text.replace(in_step, in_step + "    !$ u = u\n")
        self.assertNotEqual(valid_conditional, text)
        self.assertEqual(gates(valid_conditional), [])
        # A variable named `entry` is no `entry` statement.
        entry_variable = text.replace(in_step, in_step + "    entry = 1\n    entry(1) = 0\n"
                                                         "    entry (2) = 0\n")
        self.assertNotEqual(entry_variable, text)
        self.assertFalse([v for v in gates(entry_variable) if "`entry` statement" in v])
        # Review round 1: a private file beside the model (a submodule the model's `__step`
        # reaches through a separate module procedure) holds the member's `__init` call; the
        # model itself names it only in `__init`. The host-rendered runner, which calls the
        # composite's `__init`, is not such a file.
        sub = text.replace("  public :: cmp_sub__init, cmp_sub__step\n",
                           "  public :: cmp_sub__init, cmp_sub__step\n  interface\n"
                           "    module subroutine cmp_sub_reinit(nx, u)\n"
                           "      integer, intent(in) :: nx\n"
                           "      real(dp), intent(inout) :: u(nx)\n"
                           "    end subroutine cmp_sub_reinit\n  end interface\n").replace(
            in_step, in_step + "    call cmp_sub_reinit(nx, u)\n")
        impl = ("submodule (cmp_sub_model) cmp_sub_impl\n  use cmp_mem_model, only: mi => "
                "cmp_mem__init\ncontains\n  module subroutine cmp_sub_reinit(nx, u)\n"
                "    integer, intent(in) :: nx\n    real(dp), intent(inout) :: u(nx)\n"
                "    real(dp) :: d\n    integer :: n\n    logical :: q\n"
                "    call mi(nx, 1, u, d, n, q)\n  end subroutine cmp_sub_reinit\n"
                "end submodule cmp_sub_impl\n")
        self.assertEqual([v for v in gates(sub) if "cmp_mem__init" in v], [])
        for name, body, phrase in (
                ("cmp_sub_impl.f90", impl, "`mi` is named in a source other than"),
                ("nested/x.F90", "! x\nsubroutine y()\n  call cmp_mem__init()\nend\n",
                 "`cmp_mem__init` is named in a source other than"),
                ("helper.f90", "subroutine y()\n  call cmp_sub__init()\nend\n",
                 "`cmp_sub__init` is named in a source other than")):
            with self.subTest(other=name):
                found = gates(sub, {name: body})
                self.assertTrue(any(phrase in v and name.rsplit("/", 1)[-1] in v
                                    for v in found), found)
        # Review round 1: the call held only by a contained procedure `__init` never calls is
        # not a call (presence reads live code); the call moved from `__init` to `__step` is
        # refused by BOTH halves; a callee whose name only starts with the member's `__init`
        # does not count as its call; `endsubroutine <name>` is the definition's end.
        dead = text.replace(call, "    u = 1.0_dp\n    dt = 0.25_dp\n    n_plan = 6\n"
                                  "    init_ok = .true.\n  contains\n    subroutine never()\n"
                                  "      real(dp) :: v(1), d\n      integer :: n\n"
                                  "      logical :: q\n      call cmp_mem__init(1, 1, v, d, n, q)\n"
                                  "    end subroutine never\n")
        self.assertTrue(any("does not call `cmp_mem__init`" in v for v in gates(dead)))
        moved = text.replace(call, "    u = 1.0_dp\n    dt = 0.25_dp\n    n_plan = 6\n"
                                   "    init_ok = .true.\n").replace(in_step, in_step + again)
        found = gates(moved)
        self.assertTrue(any("does not call `cmp_mem__init`" in v for v in found), found)
        self.assertTrue(any("`cmp_mem__init` is named outside" in v for v in found), found)
        prefixed = text.replace(call, "    call cmp_mem__init_x(cmp_mem__init)\n" + call)
        self.assertTrue(any("other than as the callee" in v for v in gates(prefixed)))
        self.assertEqual(gates(text.replace("end subroutine cmp_sub__init",
                                            "endsubroutine cmp_sub__init")), [])
        # Review round 2: a `!$` conditional-compilation line is a statement to an OpenMP build;
        # one local bound to two targets keeps both; the composite's own `__init` imported under
        # another name; a rename written without `only:`.
        cases = {
            "a `!$` call from __step": (
                text.replace(in_step, in_step + "!$  call cmp_mem__init(nx, 1, u, dts, j, ok)\n"),
                "`cmp_mem__init` is named outside"),
            # Issue #775: a continued conditional line, `!$ &`, which `-fopenmp` compiles. (A
            # `!$&` line is refused by the isolation gate over every leaf source of this node,
            # pinned in `test_fortran_lines`.)
            "a `!$ &` call from __step": (
                text.replace(in_step, in_step + "!$ dts = dts; &\n"
                             "!$ & call cmp_mem__init(nx, 1, u, dts, j, ok)\n"),
                "`cmp_mem__init` is named outside"),
            "a `!$` call of the own __init": (
                text.replace(in_step, in_step + "!$  call cmp_sub__init(nx, 1, u, dts, j, ok)\n"),
                "`cmp_sub__init` is named outside its own definition"),
            "one local, two targets": (
                text.replace(use, "  use cmp_mem_model, only: mi => cmp_mem__step, "
                                  "cmp_mem__init, cmp_mem__step\n").replace(
                    in_step, in_step + "    block\n      use cmp_mem_model, only: mi => "
                    "cmp_mem__init\n      call mi(nx, 1, u, dts, j, ok)\n    end block\n"),
                "`mi` (a local name for `cmp_mem__init`) is named outside"),
            "the own __init imported": (
                text + "subroutine stray(nx, u)\n  use cmp_sub_model, only: reset => "
                       "cmp_sub__init\n  integer, intent(in) :: nx\n  real(8) :: u(nx), d\n"
                       "  integer :: n\n  logical :: q\n  call reset(nx, 1, u, d, n, q)\n"
                       "end subroutine stray\n",
                "a `use` imports `cmp_sub__init`"),
            "a rename without only:": (
                text.replace(use, use + "  use cmp_mem_model, go => cmp_mem__init\n").replace(
                    in_step, in_step + "    call go(nx, 1, u, dts, j, ok)\n"),
                "`go` (a local name for `cmp_mem__init`) is named outside"),
        }
        for label, (model, phrase) in cases.items():
            with self.subTest(round2=label):
                self.assertNotEqual(model, text)
                found = gates(model)
                self.assertTrue(any(phrase in v for v in found), found)
        # Issue #778: a `!$` line that opens a character literal continued by `&` makes the next
        # written line string content in the `!$`-as-code reading; a build without OpenMP takes
        # the `!$` line for a comment and compiles the next line. The absence half judges both
        # readings, in the model and in another source of the bundle.
        def swallowed(line: str) -> str:
            return f"    !$ j = len(\"&\n{line} ! \")\n"

        issue_778 = {
            "a swallowed member call from __step": (
                text.replace(in_step, in_step + swallowed(again.rstrip("\n"))),
                "`cmp_mem__init` is named outside"),
            "a swallowed own __init call from __step": (
                text.replace(in_step, in_step + swallowed(
                    again.rstrip("\n").replace("cmp_mem__init", "cmp_sub__init"))),
                "`cmp_sub__init` is named outside its own definition"),
            "a swallowed entry in __step": (
                text.replace(in_step, in_step + swallowed("    entry cmp_sub_again(nx)")),
                "an `entry` statement"),
        }
        for label, (model, phrase) in issue_778.items():
            with self.subTest(issue_778=label):
                self.assertNotEqual(model, text)
                found = gates(model)
                self.assertTrue(any(phrase in v for v in found), found)
        # Issue #778 review round 1: the PRESENCE twin. A `!$` literal swallows the written call
        # in `__init`, so the OpenMP build never runs the member's `__init` (gfortran 11.4).
        with self.subTest(issue_778="a member call in __init the OpenMP build swallows"):
            swallowed_init = text.replace(call, "    !$ n_plan = len('&\n" + call.rstrip("\n")
                                          + " ! &\n    !$ &')\n")
            self.assertNotEqual(swallowed_init, text)
            found = gates(swallowed_init)
            self.assertTrue(any("does not call `cmp_mem__init`" in v for v in found), found)
        # Review round 2 (Codex): with the call made through a module-level rename, a `!$ use`
        # without `only:` in `__init` may bind the local in the OpenMP reading, so presence
        # refuses; the refusal names that cause, and each remedy it gives passes.
        header = "subroutine cmp_sub__init(nx, mode, u, dt, n_plan, init_ok)\n"
        renamed_call = renamed.replace(header, header + "    !$ use omp_lib\n")
        self.assertNotEqual(renamed_call, renamed)
        with self.subTest(issue_778="an unrestricted `!$ use` beside a renamed call"):
            found = gates(renamed_call)
            self.assertTrue(any("does not call `cmp_mem__init`" in v
                                and "a `use` without `only:`" in v for v in found), found)
        for label, remedied in (
                ("an only: list", renamed_call.replace(
                    "!$ use omp_lib\n", "!$ use omp_lib, only: omp_get_max_threads\n")),
                ("the member's own name", renamed_call.replace(
                    "    call mi(", "    call cmp_mem__init(").replace(
                    "only: mi => cmp_mem__init,", "only: cmp_mem__init,"))):
            with self.subTest(issue_778=f"the remedy: {label}"):
                self.assertNotEqual(remedied, renamed_call)
                self.assertEqual(gates(remedied), [])
        # Issue #778 review round 2: PRESENCE asks for the call on every path through `__init`,
        # not for its text: a top-level `call` statement of `__init`'s own body with nothing
        # before it that can carry control past it.
        preset = "    u = 1.0_dp\n    dt = 0.25_dp\n    n_plan = 6\n    init_ok = .true.\n"
        skipped = {
            "a one-line if": "    if (.false.) " + call.lstrip(),
            "inside an if construct": "    if (mode > 99) then\n" + call + "    end if\n",
            "inside a block": "    blk: block\n" + call + "    end block blk\n",
            "after a return": "    return\n" + call,
            "after a conditional return": "    if (mode > 0) then\n      return\n    end if\n"
                                          + call,
            "after a `!$` return": "    !$ return\n" + call,
            "after a go to": "    go to 10\n" + call + "10  continue\n",
            "after an arithmetic if": "    if (mode) 10, 10, 10\n" + call + "10  continue\n",
            "after an end= label": "    read (*, *, end=10) n_plan\n" + call + "10  continue\n",
        }
        for label, body in skipped.items():
            with self.subTest(issue_778=f"presence: {label}"):
                model = text.replace(call, preset + body)
                self.assertNotEqual(model, text)
                found = gates(model)
                self.assertTrue(any("does not call `cmp_mem__init`" in v for v in found),
                                found)
                # The refusal names the admitted shape, so a leaf can follow it.
                self.assertTrue(any("at the top level of `cmp_sub__init`" in v
                                    and "with no `return`" in v for v in found), found)
        def via_helper(head: str, inner: str) -> str:
            return text.replace(call, preset + head + "  contains\n    subroutine helper()\n"
                                + inner + "    end subroutine helper\n")
        # The helper writes `__init`'s own outputs by host association, as the dataflow gate
        # asks of a composite.
        helper_call = "      call cmp_mem__init(nx, mode, u, dt, n_plan, init_ok)\n"
        for label, model in (
                ("a contained subroutine called under an if",
                 via_helper("    if (mode > 99) call helper()\n", helper_call)),
                ("a contained subroutine that returns before the call",
                 via_helper("    call helper()\n", "      return\n" + helper_call)),
                ("a contained subroutine that calls it under an if",
                 via_helper("    call helper()\n", "      if (mode > 99) then\n"
                            + helper_call + "      end if\n")),
                ("a return before the contained subroutine's call",
                 via_helper("    return\n    call helper()\n", helper_call))):
            with self.subTest(issue_778=f"presence: {label}"):
                found = gates(model)
                self.assertTrue(any("does not call `cmp_mem__init`" in v for v in found),
                                found)
        # Review round 5: a `use` that gives another procedure the member's `__init` name made a
        # call by that name call the other procedure, and presence took it for the member's.
        shim = ("module cmp_shim\n  use, intrinsic :: iso_fortran_env, only: dp => real64\n"
                "  implicit none\ncontains\n"
                "  subroutine noop(nx, mode, u, dt, n_plan, init_ok)\n"
                "    integer, intent(in) :: nx, mode\n    real(dp), intent(out) :: u(nx), dt\n"
                "    integer, intent(out) :: n_plan\n    logical, intent(out) :: init_ok\n"
                "    u = real(mode, dp); dt = 0.25_dp; n_plan = 6; init_ok = .true.\n"
                "  end subroutine noop\nend module cmp_shim\n")
        with self.subTest(issue_778="a use renames another procedure to the member's __init"):
            model = shim + text.replace(
                "    integer, intent(in) :: nx\n    integer, intent(in) :: mode\n",
                "    use cmp_shim, only: cmp_mem__init => noop\n"
                "    integer, intent(in) :: nx\n    integer, intent(in) :: mode\n", 1)
            self.assertNotEqual(model, shim + text)
            found = gates(model)
            self.assertTrue(any("renames another procedure to `cmp_mem__init`" in v
                                for v in found), found)
        with self.subTest(issue_778="a module-level use renames another procedure to it"):
            model = shim + text.replace(
                "  use cmp_mem_model, only: cmp_mem__init, cmp_mem__step\n",
                "  use cmp_mem_model, only: cmp_mem__step\n"
                "  use cmp_shim, only: cmp_mem__init => noop\n", 1)
            self.assertNotEqual(model, shim + text)
            found = gates(model)
            self.assertTrue(any("renames another procedure to `cmp_mem__init`" in v
                                for v in found), found)
        with self.subTest(issue_778="presence admits a contained subroutine it calls"):
            self.assertEqual(gates(via_helper("    call helper()\n", helper_call)), [])
        for label, body in (
                ("an if construct before the call", "    if (mode > 99) then\n"
                 "      dt = 0.5_dp\n    end if\n" + call),
                ("a stop before the call", "    if (nx < 1) stop\n" + call),
                ("a block left by exit", "    blk: block\n      exit blk\n    end block blk\n"
                 + call),
                # Review round 5: names and shapes the transfer reader must not take for a
                # label or an arithmetic `if`.
                ("a variable named err", "    blk: block\n      integer :: err\n      err = 0\n"
                 "      n_plan = err\n    end block blk\n" + call),
                ("a one-line if whose action ends in two numbers",
                 "    if (mode > 99) write (*, *) 1, 2\n" + call),
                ("an iostat= read", "    blk: block\n      integer :: ios\n"
                 "      read (*, *, iostat=ios) n_plan\n    end block blk\n" + call)):
            with self.subTest(issue_778=f"presence admits {label}"):
                model = text.replace(call, body)
                self.assertNotEqual(model, text)
                self.assertEqual(gates(model), [])
        # Issue #778 review round 2: a directive names no member `__init`: an `!$omp declare
        # reduction` combiner naming one runs it from `__step` under `-fopenmp`.
        combiner = ("    !$omp declare reduction(rs: real(dp): cmp_mem__init(1, 1, omp_out, "
                    "omp_in, j, ok))\n")
        for label, model, phrase in (
                ("a combiner in __step", text.replace(in_step, in_step + combiner),
                 "`cmp_mem__init` is named in a compiler directive"),
                ("a combiner naming a renamed local", renamed.replace(
                    in_step, in_step + combiner.replace("cmp_mem__init", "mi")),
                 "`mi` is named in a compiler directive"),
                ("a combiner naming the own __init", text.replace(
                    in_step, in_step + combiner.replace("cmp_mem__init", "cmp_sub__init")),
                 "`cmp_sub__init` is named in a compiler directive")):
            with self.subTest(issue_778=label):
                self.assertNotEqual(model, text)
                found = gates(model)
                self.assertTrue(any(phrase in v for v in found), found)
        with self.subTest(issue_778="a combiner in another source"):
            found = gates(text, {"helper.f90": "subroutine y()\n" + combiner + "end\n"})
            self.assertTrue(any("`cmp_mem__init` is named in a source other than" in v
                                and "helper.f90" in v for v in found), found)
        # Both readings refuse a written call from `__step` in the same words: it is reported
        # once. The same call written again on a `!$` line is a second occurrence, refused too
        # (review round 3: a set union had merged the two).
        for label, added, count in (
                ("a written call: one refusal", again, 1),
                ("the same call written twice: two", again + again, 2),
                ("the same call again on a `!$` line: two", again + "    !$ " + again.lstrip(), 2)):
            with self.subTest(issue_778=label):
                found = gates(text.replace(in_step, in_step + added))
                self.assertEqual(count, sum("`cmp_mem__init` is named outside" in v
                                            for v in found), found)
        with self.subTest(issue_778="a swallowed member call in another source"):
            found = gates(text, {"helper.f90": "subroutine y()\n  integer :: j\n"
                                 + swallowed("  call cmp_mem__init()") + "end\n"})
            self.assertTrue(any("`cmp_mem__init` is named in a source other than" in v
                                and "helper.f90" in v for v in found), found)
        # Codex's form: the reused local's other target belongs to a second `__init` member and
        # sorts first, so a one-target-per-local map kept that one and dropped `cmp_mem__init`.
        two = text.replace(use, use + "  use aaa_mem_model, only: mi => aaa_mem__step, "
                                      "aaa_mem__init\n").replace(
            "    call cmp_mem__init(nx, mode, u, dt, n_plan, init_ok)\n",
            "    call cmp_mem__init(nx, mode, u, dt, n_plan, init_ok)\n"
            "    call aaa_mem__init(nx, mode, u, dt, n_plan, init_ok)\n").replace(
            in_step, in_step + "    call mi(nx, u)\n    block\n      use cmp_mem_model, only: mi"
            " => cmp_mem__init\n      call mi(nx, 1, u, dts, j, ok)\n    end block\n")
        found: list[str] = []
        source.validate_member_init_placement(
            node_spec_id=CMP_SUB, model_file=Path(tempfile.gettempdir()) / "absent" / "m.f90",
            lowered=two.lower(), init_member_ids=("aaa_mem", "cmp_mem"), violations=found)
        self.assertTrue(any("`mi` (a local name for `cmp_mem__init`) is named outside" in v
                            for v in found), found)
        found = gates(text, {"helper.f90": "subroutine y()\n!$ use cmp_mem_model, only: go => "
                                           "cmp_mem__init\n!$ call go()\nend\n"})
        self.assertTrue(any("is named in a source other than" in v for v in found), found)
        # Review round 3: a `!$` call is no call for the presence half either — a build without
        # the OpenMP flag compiles none.
        sentinel_only = text.replace(call, "!$  call cmp_mem__init(nx, mode, u, dt, n_plan, "
                                           "init_ok)\n    u = 1.0_dp\n    dt = 0.25_dp\n"
                                           "    n_plan = 6\n    init_ok = .true.\n")
        found = gates(sentinel_only)
        self.assertTrue(any("does not call `cmp_mem__init`" in v for v in found), found)
        # an OpenMP directive is no conditional line
        self.assertEqual(gates(text.replace(in_step, in_step + "!$omp barrier\n")), [])
        # comments and literals in another file, and the runner, are not occurrences
        self.assertEqual(gates(text, {
            "helper.f90": "! calls cmp_mem__init\nsubroutine y()\n  print *, 'cmp_sub__init'\nend\n",
            f"{CMP_SUB}_runner.f90": "program r\n  call cmp_sub__init()\nend program r\n"}), [])


class DelegatingInitMetricGateTest(unittest.TestCase):
    """Issue #632 P3: on a multi-dimensional composite, `<node>__init` that only delegates to the
    member's `__init` writes five or more outputs with neither an array input nor a loop, which
    the metric-only gate refused. It is exempt only where a member publishes `__init` and only
    while its body holds a call; the placement gate then requires that call to be the member's."""

    MODEL = """module c2d_model
  use, intrinsic :: iso_fortran_env, only: real64
  use m2d_model, only: m2d__init, m2d__step
  implicit none
  integer, parameter :: dp = real64
  private
  public :: c2d__init, c2d__step
contains
  subroutine c2d__init(nx, a, h, hu, hv, dt, n_plan, init_ok)
    integer, intent(in) :: nx
    real(dp), intent(in) :: a
    real(dp), intent(out) :: h(nx), hu(nx), hv(nx), dt
    integer, intent(out) :: n_plan
    logical, intent(out) :: init_ok
    call m2d__init(nx, a, h, hu, hv, dt, n_plan, init_ok)
  end subroutine c2d__init
  subroutine c2d__step(nx, dt, h, ok)
    integer, intent(in) :: nx
    real(dp), intent(in) :: dt
    real(dp), intent(inout) :: h(nx)
    logical, intent(out) :: ok
    call m2d__step(nx, dt, h, ok)
  end subroutine c2d__step
end module c2d_model
"""
    LITERAL = ("    h = 1.0_dp\n    hu = 0.0_dp\n    hv = 0.0_dp\n    dt = 0.1_dp\n"
               "    n_plan = 3\n    init_ok = .true.\n")

    def _gates(self, text: str, members: tuple[str, ...]) -> list[str]:
        from tools.backends.language.fortran import source
        found: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            source.model_source_gates(
                node_key="problem/c2d@0.1.0", model_file=Path(tmp) / "c2d_model.f90",
                text=text, dep_spec_ids=["m2d"], violations=found, multidim_spec_id="c2d",
                init_member_ids=members)
        return [v for v in found if "metric-only" in v or "m2d__init" in v]

    def test_a_delegating_init_is_exempt_only_under_an_init_member(self) -> None:
        self.assertEqual(self._gates(self.MODEL, ("m2d",)), [])
        # No member publishes `__init`: the gate reads it as before.
        self.assertTrue(any("c2d__init is metric-only" in v
                            for v in self._gates(self.MODEL, ())))
        # The call replaced by literal outputs: no exemption, and the placement gate refuses.
        literal = self.MODEL.replace(
            "    call m2d__init(nx, a, h, hu, hv, dt, n_plan, init_ok)\n", self.LITERAL)
        found = self._gates(literal, ("m2d",))
        self.assertTrue(any("c2d__init is metric-only" in v for v in found), found)
        self.assertTrue(any("does not call `m2d__init`" in v for v in found), found)
        # Another procedure that delegates in the same way is not exempt.
        other = self.MODEL.replace("c2d__step(nx, dt, h, ok)", "c2d__step(nx, dt, h, ok)", 1)
        other = other.replace("end module c2d_model", """  subroutine c2d_other(nx, a, h, hu, hv, dt, n_plan, init_ok)
    integer, intent(in) :: nx
    real(dp), intent(in) :: a
    real(dp), intent(out) :: h(nx), hu(nx), hv(nx), dt
    integer, intent(out) :: n_plan
    logical, intent(out) :: init_ok
    call m2d__step(nx, a, h, init_ok)
    hu = 0.0_dp
    hv = 0.0_dp
    dt = 0.1_dp
    n_plan = 3
  end subroutine c2d_other
end module c2d_model""")
        self.assertTrue(any("c2d_other is metric-only" in v
                            for v in self._gates(other, ("m2d",))))


@skip_probes.skip_unless_installed("cuda_compiler_driver")
@pytest.mark.e2e
class CppGpuPackageCompilesTest(unittest.TestCase):
    """The package the `cpp_gpu` end to end runs at a site (`data/driver_e2e/package_cpp_gpu.py`)
    compiles here. Compiled for the device with no device: the run itself is the site's, recorded
    on the pull request."""

    def test_each_node_compiles(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("package_cpp_gpu",
                                                      DATA / "package_cpp_gpu.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for node in module.NODES:
            with self.subTest(node=node), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                stems = module.package(out, node)
                build = subprocess.run(
                    ["nvcc", "-std=c++17", "-O1", "-rdc=true", "-I.", "-c", f"{stems[-1]}.cu", "-o", "r.o"],
                    cwd=out, capture_output=True, text=True)
                self.assertEqual(build.returncode, 0, build.stdout[-1500:] + build.stderr[-1500:])
                for stem in stems[:-1]:
                    built = subprocess.run(
                        ["nvcc", "-std=c++17", "-O1", "-rdc=true", "-I.", "-c", f"{stem}.cu", "-o",
                         f"{stem}.o"], cwd=out, capture_output=True, text=True)
                    self.assertEqual(built.returncode, 0, stem + built.stderr[-1500:])


@pytest.mark.e2e
class CppGpuPackageSecondPassTest(unittest.TestCase):
    """The package's second pass (issue #632; Codex review round 2): `go.sh` runs the base cases
    only, `continue` writes the continuation's case file and `go2.sh`, and `judge` start-checks
    and merges before judging. The site's binary is stood in for by the certified Fortran model
    of the same IR, run by `run_fortran` (pass 1) and on `go2.sh`'s command line (pass 2)."""

    def test_the_continuation_runs_in_a_second_invocation_and_is_judged(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("package_cpp_gpu",
                                                      DATA / "package_cpp_gpu.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        path, sid, _, deps = module.NODES["swe"]
        ir = load_yaml_fixture(path)
        conts = sorted(pe.continuation_cases(ir))
        self.assertEqual(conts, ["swe2d_ref_n064_sx000_sy000_dts100_cont"])
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "pkg"
            module.package(pkg, "swe")
            go = (pkg / "go.sh").read_text()
            self.assertNotIn(conts[0], go)
            self.assertIn("swe2d_ref_n064_sx000_sy000_dts100 ", go)
            # pass 1 at the "site": the Fortran stand-in over the same IR
            (Path(tmp) / "f").mkdir()
            run = _certified_model_run(Path(tmp) / "f", ir, sid, deps)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
            shutil.copytree(run.dir / "run", pkg / "run")
            self.assertEqual(module.continue_(pkg, "swe"), conts)
            go2 = (pkg / "go2.sh").read_text()
            self.assertIn(f'--cases "$PWD/spec.ir.yaml" {conts[0]}', go2)
            rdir = pkg / "run" / pe.RESTART_DIRNAME
            self.assertTrue((rdir / "case_inputs" / f"{conts[0]}.json").is_file())
            # pass 2 as go2.sh runs it, with the stand-in binary
            proc = subprocess.run([str(run.dir / "bin"), "--cases", str(rdir / "spec.ir.yaml"),
                                   conts[0]], cwd=rdir, capture_output=True, text=True,
                                  env={**os.environ, **_OMP_ENV}, timeout=600, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            with mock.patch("sys.stdout", new_callable=io.StringIO) as printed:
                rc = module.judge(pkg, "swe")
            report = json.loads(printed.getvalue())
            self.assertEqual((rc, report["wrong"], report["continuations_not_merged"]),
                             (0, {}, []), report)
            # a second `judge` reads the merged captures again (review round 3)
            with mock.patch("sys.stdout", new_callable=io.StringIO) as printed:
                rc = module.judge(pkg, "swe")
            report = json.loads(printed.getvalue())
            self.assertEqual((rc, report["wrong"], report["continuations_not_merged"]),
                             (0, {}, []), report)
            self.assertTrue((pkg / "run" / "raw" / "state_snapshots" / f"{conts[0]}.json")
                            .is_file())

class ProblemModelGateTest(unittest.TestCase):
    """The canonical `__step` shape passes the `problem` dataflow gates: `intent(inout)` state and
    one logical `intent(out)` result set from literals (issue #589 D3)."""

    DEPS = ["dynamics_shallow_water_boundary_2d_periodic_copy",
            "dynamics_shallow_water_flux_2d_rusanov_p0",
            "dynamics_shallow_water_time_update_2d_ssprk2"]

    def _violations(self, text: str) -> list[str]:
        from tools.backends.language.fortran import source
        found: list[str] = []
        source.model_source_gates(
            node_key="problem/shallow_water2d@0.4.7", model_file=Path("m.f90"), text=text,
            dep_spec_ids=self.DEPS, violations=found, multidim_spec_id="shallow_water2d",
            init_member_ids=())
        return found

    def test_the_step_fixture_passes(self) -> None:
        self.assertEqual(self._violations((DATA / "shallow_water2d_model.f90").read_text()), [])

    def test_a_step_that_discards_every_dependency_result_is_refused(self) -> None:
        text = (DATA / "shallow_water2d_model.f90").read_text()
        cut = text.replace("h(i, j) = 0.5_dp * u_n(1, i, j) + 0.5_dp * u_2(1, i, j)", "h(i, j) = g")
        cut = cut.replace("hu(i, j) = 0.5_dp * u_n(2, i, j) + 0.5_dp * u_2(2, i, j)", "hu(i, j) = g")
        cut = cut.replace("hv(i, j) = 0.5_dp * u_n(3, i, j) + 0.5_dp * u_2(3, i, j)", "hv(i, j) = g")
        self.assertNotEqual(cut, text)
        self.assertTrue(any("does not propagate" in v for v in self._violations(cut)))


class RenderRefusalTest(unittest.TestCase):
    def test_a_distributed_harness_takes_the_distributed_form(self) -> None:
        """Issue #610: what was refused here as `driver_distributed_pending` until PR-B2 renders
        the distributed form; an axis-less node keeps the serial body under the distributed
        harness's names, with rank 0 capturing and the result reduced, and no partition."""
        text = f_runner.render_runner(loop_ir(0), "drv_toy", "harness_fortran_cpu_mpi",
                                      target=CPU,
                                          harness_provides=provides_for("harness_fortran_cpu_mpi"))
        self.assertIn("  call harness_fortran_cpu_mpi__init()", text)
        self.assertIn("lg_ok = nok == nranks", text)
        self.assertIn("    if (rank == 0) call harness_fortran_cpu_mpi__capture_commit(group, "
                      "step_c, t_c)", text)
        # only rank 0 calls a capture operation, here and on a distributed fixture
        for rendered in (text, _mpi_runner_text("fx_loop")):
            calls = [ln.strip() for ln in rendered.splitlines()
                     if "call harness_fortran_cpu_mpi__capture_" in ln]
            self.assertTrue(calls)
            self.assertEqual([c for c in calls if not c.startswith("if (rank == 0) call ")], [])
        self.assertNotIn("__partition", text)
        self.assertNotIn("nranks", f_runner.render_runner(loop_ir(0), "drv_toy",
                                                          "harness_fortran_cpu", target=CPU,
                                                              harness_provides=provides_for("harness_fortran_cpu")))

    def test_an_ir_with_no_drive_is_refused_as_content(self) -> None:
        ir = loop_ir(0)
        del ir["drive"]
        for module, harness, target in ((f_runner, "harness_fortran_cpu", CPU),
                                        (cpp_runner, "harness_cpp_gpu", GPU)):
            with self.assertRaises(RenderError) as caught:
                module.render_runner(ir, "drv_toy", harness, target=target,
                    harness_provides=provides_for(harness))
            self.assertFalse(caught.exception.identity)

    def test_the_shapes_the_renderers_have_no_spelling_for_are_refused(self) -> None:
        def integer_array(ir: dict) -> None:
            ir["public_api"]["signatures"][0]["signature"]["args"][2]["spec"] = INT

        def logical_in_state(ir: dict) -> None:
            args = ir["public_api"]["signatures"][0]["signature"]["args"]
            args[2]["spec"] = LOGICAL
            args[2].pop("dims"), args[2].pop("rank")

        def string_dummy(ir: dict) -> None:
            ir["public_api"]["signatures"][0]["signature"]["args"][1]["spec"] = {
                "type": "string", "len": "assumed"}

        def result_not_logical(ir: dict) -> None:
            ir["drive"]["step"]["result"] = "s"

        def unknown_extent(ir: dict) -> None:
            ir["public_api"]["signatures"][0]["signature"]["args"][2]["dims"] = ["nope"]

        def history_without_loop(ir: dict) -> None:
            ir["drive"]["history"] = {"x": "inputs.mode"}
            ir["drive"]["restart_points"] = {"every": "inputs.mode"}

        for mutate, ir_of in ((integer_array, lambda: call_ir(0)),
                              (logical_in_state, lambda: call_ir(0)),
                              (string_dummy, lambda: call_ir(0)),
                              (result_not_logical, lambda: call_ir(0)),
                              (history_without_loop, lambda: call_ir(0))):
            with self.subTest(mutate=mutate.__name__):
                ir = ir_of()
                ir["public_api"]["signatures"] = [
                    s for s in ir["public_api"]["signatures"] if s["symbol"] == "drv_toy__apply"]
                ir["public_api"]["signatures"] = json.loads(
                    json.dumps(ir["public_api"]["signatures"]))
                mutate(ir)
                with self.assertRaises(RenderError):
                    f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
                        harness_provides=provides_for("harness_fortran_cpu"))
        ir = init_ir(0)
        ir["public_api"] = json.loads(json.dumps(ir["public_api"]))
        init_sig = next(s for s in ir["public_api"]["signatures"]
                        if s["symbol"] == "drv_toy__init")["signature"]
        next(a for a in init_sig["args"] if a["name"] == "u")["dims"] = ["nope"]
        with self.assertRaisesRegex(RenderError, "extent token 'nope'"):
            f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
                harness_provides=provides_for("harness_fortran_cpu"))

    def test_a_host_rendered_procedure_binds_what_it_does_not_read(self) -> None:
        """The promoted unused-dummy warning would refuse a file no leaf can edit."""
        ir = procedure_ir("inputs.lam * u")
        rhs = ir["drive"]["step"]["arguments"]["rhs"]
        del rhs["record"], rhs["calls"]
        schema = ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"]
        schema["variables"] = [v for v in schema["variables"]
                               if v["name"] in ("u_n", "u_np1", "ok")]
        text = f_runner.render_runner(ir, "drv_toy", "harness_fortran_cpu", target=CPU,
            harness_provides=provides_for("harness_fortran_cpu"))
        self.assertIn("unused_t => t", text)
        with tempfile.TemporaryDirectory() as tmp:
            run = run_fortran(Path(tmp), ir)
            self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-500:])
            subprocess.run(
                ["gfortran", "-std=f2008", "-c", "-Wall", "-Werror=unused-dummy-argument",
                 "-Wno-unused-variable", "runner.f90", "-o", "w.o"], cwd=tmp, check=True,
                capture_output=True)

    def test_the_two_readers_of_a_procedure_binding_agree(self) -> None:
        raw = {"procedure": " inputs.lam * u ", "calls": "state.n",
               "record": {"t": "state.st", "u": ["state.a", "state.b"]}}
        kind, (text, calls, record) = runner_ir.drive_binding(raw)
        got = pe.parse_binding(raw)
        self.assertEqual((kind, text, calls, record), (got.kind, got.ref, got.calls, got.record))
        tree = runner_ir._procedure_tree("inputs.a.b + inputs.c * u - inputs.a.b")
        names = [r.name for r in pe.expr_names(pe.parse_expr("inputs.a.b + inputs.c * u"))
                 if r.kind == "inputs"]
        self.assertEqual(sorted(runner_ir.procedure_input_paths(tree)), sorted(names))


class ProcedureGateTest(unittest.TestCase):
    """Gate (b) of `{procedure: expr}` and the case file's half of it (amendment 1)."""

    def _violations(self, ir: dict[str, Any]) -> list[str]:
        block, v = pe._parse_drive(ir)
        self.assertIsNotNone(block, v)
        schema = pe.snapshot_schema(ir)
        variables = pe.schema_variables(schema)
        out: list[str] = []
        pe._binding_violations(ir, pe._model_from_block(block, variables), variables, out)
        return out

    def _binding(self, ir: dict[str, Any]) -> dict[str, Any]:
        return ir["drive"]["step"]["arguments"]["rhs"]

    def test_the_inputs_the_expression_reads_are_in_the_case_file(self) -> None:
        payload = pe.evaluate_case_inputs(procedure_ir("inputs.lam * u"))["c"]
        self.assertEqual(payload["inputs.lam"], -2.0)

    def test_a_clean_binding_passes_and_its_records_need_no_initial_state(self) -> None:
        ir = procedure_ir()
        self.assertEqual(self._violations(ir), [])
        model = pe.drive_model(ir)
        self.assertEqual(model.records, {"n_calls", "stage_t", "stage_u1", "stage_u2"})
        self.assertFalse(model.needs_initial() & model.records)
        self.assertTrue(model.records <= model.written)

    def test_refusals(self) -> None:
        for mutate, needle in (
            (lambda b: b.update(procedure="final.u * 2"), "reads"),
            (lambda b: b.update(procedure="roll(u, 1)"), "not elementwise"),
            (lambda b: b.update(procedure="nx * u"), "reads 'nx'"),
            (lambda b: b.update(calls="state.u_n"), "not a scalar"),
            (lambda b: b.update(record={"nope": "state.stage_t"}), "not an in dummy"),
            (lambda b: b.update(record={"t": "state.ok"}), "one rank-1 state"),
            (lambda b: b.update(record={"u": ["state.stage_t", "state.ok"]}), "has rank"),
        ):
            with self.subTest(needle=needle):
                ir = procedure_ir()
                mutate(self._binding(ir))
                found = self._violations(ir)
                self.assertTrue(any(needle in x for x in found), found)

    def test_an_input_the_expression_reads_must_be_a_finite_number(self) -> None:
        """Since issue #643 PR-6 (PE-166) `_evaluate_case`'s `resolve_input_value` over the
        inputs an expression reads is the one refusal of a bool, non-number, non-finite or
        absent value (`_authored_json` no longer re-checks it): gate (c) reports it, and nothing
        reaches the case file."""
        absent = object()
        for value in (True, float("nan"), "x", absent):
            with self.subTest(value=value):
                ir = procedure_ir("inputs.lam * u")
                inputs = ir["case"]["test_case_set"][0]["inputs"]
                if value is absent:
                    del inputs["lam"]
                else:
                    inputs["lam"] = value
                found = pe.drive_violations(ir, kind="component")
                self.assertTrue(any(m.startswith("(c)") and "inputs.lam" in m for m in found),
                                found)
                with self.assertRaises(pe.PrimaryEvidenceError):
                    pe.evaluate_case_inputs(ir)

    def test_an_array_input_in_an_expression_is_refused(self) -> None:
        ir = procedure_ir("inputs.lam * u")
        ir["case"]["test_case_set"][0]["inputs"]["lam"] = [1.0, 2.0, 3.0]
        with self.assertRaisesRegex(pe.PrimaryEvidenceError, "scalar inputs"):
            pe.evaluate_case_inputs(ir)

    def test_a_state_listed_as_a_record_takes_no_initial_state(self) -> None:
        ir = procedure_ir()
        ir["case"]["test_case_set"][0]["initial_state"]["n_calls"] = 0.0
        # TestContract's gate (f) refuses it (the evaluator's copy went in issue #643)
        self.assertTrue(any(m.startswith("(f) case 'c': initial_state.n_calls") and "call record"
                            in m for m in pe.drive_violations(ir, kind="component")))


# --- the distributed driver, compiled and run under the launcher (issue #610, PR-B2) -------------
#
# `data/driver_e2e/mpi/` holds the certified `harness_fortran_cpu_mpi@0.2.0` model with three
# blocks of the certified `harness_fortran_cpu@0.10.0` model inserted under its names (the
# variables of the reading state, `__parse_cases` in the form that keeps the spec path, and
# `__read_case` with its getters) and the capture operations written by hand (issue #644 P4a):
# `0.5.0`'s surface by hand, held to the real `0.5.0` §5.1 by
# `assert_harness_pin` below; and the rank-3 halo exchange of `0.7.0` by hand (issue #713). Five hand-written models, each with the IR its builder returns and the
# `tests.md` line gate (o) holds that IR to.

MPI_DATA = DATA / "mpi"
MPI_HARNESS = "harness_fortran_cpu_mpi"
#: The grids of `fortran_cpu_mpi` (the certified 4-rank grid and its sweep, 2 to 4 ranks), uneven partitions
#: kept, and the singleton the quality check runs.
MPI_GRIDS = ((2, 2), (4, 1), (1, 4), (3, 1), (1, 3), (2, 1), (1, 2))
CHECKED_GRIDS = ((2, 2), (1, 4))
SINGLETON = (1, 1)


def _mpi_target() -> dict[str, Any]:
    return load_yaml_fixture(SAMPLE_ROOT / "spec/targets/fortran_cpu_mpi.yaml")


def _mpi_flag_sets() -> dict[str, list[str]]:
    """The flag sets the host builds a binary of this target with: the release build's
    (`control_file.flags`, without its module-directory options) and the `checked` row's (the
    compiler's `CHECKED_FLAGS` appended)."""
    from tools.backends.compiler.gfortran import checked_flags
    from tools.backends.language.fortran import control_file
    release = control_file.flags("f2008", "mpi").split(" -J")[0].split()
    return {"release": release, "checked": [*release, *checked_flags.CHECKED_FLAGS]}


def _mpi_ir(sid: str, kind: str, ops: dict[str, list[dict[str, Any]]], drive: dict[str, Any],
            cases: list[dict[str, Any]], variables: dict[str, str], tests: list[dict[str, Any]],
            predicates: list[dict[str, Any]], interfaces: tuple[dict[str, Any], ...] = ()
            ) -> dict[str, Any]:
    ir: dict[str, Any] = {
        "schema_version": 1,
        "meta": {"spec_id": sid, "spec_kind": kind, "spec_version": "0.1.0",
                 "node_key": f"{kind}/{sid}@0.1.0"},
        "public_api": {
            "published_operations": [{"operation_id": op} for op in ops],
            "module_parameters": [{"name": "dp", "value": "float64"}],
            "interfaces": [{"name": p["name"], "signature": p} for p in interfaces],
            "signatures": [{"symbol": op, "signature": {"kind": "subroutine", "name": op,
                                                        "args": args}}
                           for op, args in ops.items()]},
        "drive": drive,
        "case": {"test_case_set": cases},
        "dependency": {"node_key": f"{kind}/{sid}@0.1.0", "direct_deps": []},
        "io_contract": {
            "raw_requirements": {"required_evidence": [
                {"artifact": "state_snapshots", "required": True,
                 "schema": {"time_variable": "t", "variables": [
                     {"name": n, "shape_expr": s} for n, s in variables.items()]}}]},
            "tests": tests, "predicates": predicates}}
    if "loop" in drive:
        names = ["step", *(f"{v}_{m}" for v, s in variables.items() if s != "scalar"
                           for m in ("min", "max"))]
        ir["io_contract"]["raw_requirements"]["required_evidence"] += [
            {"artifact": "state_history"}, {"artifact": "restart_points"},
            {"artifact": "step_series", "names": names}]
    return ir


def _one_test_per_case(cases: list[dict[str, Any]], checks: list[tuple[str, str, str, Any]],
                       xfail: dict[str, list[tuple[str, str, str, Any]]] | None = None
                       ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """One test per case, carrying the predicates ``checks`` (quantity, expr, op, value); a case
    of ``xfail`` gets an `xfail` test carrying that entry's predicates instead (each holds on the
    refusal it states)."""
    tests, predicates = [], []
    for case in cases:
        tid, ids = f"t_{case['case_id']}", [case["case_id"]]
        own = (xfail or {}).get(ids[0], checks)
        tests.append({"test_id": tid,
                      "expected_outcome": "xfail" if ids[0] in (xfail or {}) else "pass",
                      "target_cases": ids, "quantities": sorted({q for q, *_ in own})})
        predicates += [{"test_id": tid, "quantity": q, "target_cases": ids, "per_case": True,
                        "expr": expr, "op": op, "value": value} for q, expr, op, value in own]
    return tests, predicates


def recon_ir() -> dict[str, Any]:
    """Model (1), muscl's shape: a ghosted `in` (`u_in`, its domain ghosts a sentinel) and two
    face `out`s. `c6x4` under `(1, 4)` is the one-cell-block case (`min_block` 1, B6); `cbad`'s
    `nx_total` is inconsistent, so it is replicated with its raw inputs and refused (`xfail`)."""
    sid = "fx_recon"
    ops = {f"{sid}__apply": [
        _arg("nx", "in", INT), _arg("ny", "in", INT), _arg("ng", "in", INT),
        _arg("nx_total", "in", INT), _arg("ny_total", "in", INT),
        _arg("u_in", "in", REAL, ["nx_total", "ny_total"]),
        _arg("u_l", "out", REAL, ["nx + 1", "ny"]), _arg("u_r", "out", REAL, ["nx", "ny + 1"]),
        _arg("ok", "out", LOGICAL)]}
    drive = {
        "distribute": {"axes": [
            {"name": "x", "cells": "inputs.grid.nx", "ghost": "inputs.grid.ng",
             "extended": "inputs.grid.nx_total"},
            {"name": "y", "cells": "inputs.grid.ny", "ghost": "inputs.grid.ng",
             "extended": "inputs.grid.ny_total"}]},
        "step": {"operation": f"{sid}__apply", "result": "ok", "arguments": {
            "nx": "inputs.grid.nx", "ny": "inputs.grid.ny", "ng": "inputs.grid.ng",
            "nx_total": "inputs.grid.nx_total", "ny_total": "inputs.grid.ny_total",
            "u_in": "state.u_in", "u_l": "state.u_l", "u_r": "state.u_r", "ok": "state.ok"}}}

    def case(cid: str, nx: int, ny: int, ng: int, nx_total: int | None = None) -> dict:
        nxt, nyt = (nx + 2 * ng if nx_total is None else nx_total), ny + 2 * ng
        u = [[-999.0 if not (ng <= i < nx + ng and ng <= j < ny + ng) else
              1.0 + 0.1 * (i - ng + 1) + 0.37 * (j - ng + 1) + 0.013 * (i - ng + 1) ** 2
              * (j - ng + 1) for j in range(nyt)] for i in range(nxt)]
        return {"case_id": cid, "inputs": {"grid": {"nx": nx, "ny": ny, "ng": ng,
                                                    "nx_total": nxt, "ny_total": nyt}},
                "initial_state": {"u_in": u, "u_l": -999.0, "u_r": -999.0}}
    cases = [case("c6x4", 6, 4, 2), case("c12x8", 12, 8, 2), case("c1x1", 1, 1, 2),
             case("cbad", 6, 4, 2, nx_total=9)]
    tests, predicates = _one_test_per_case(
        cases, [("ok", "final.ok", "eq", 1),
                ("faces", "maxabs(final.u_l) + maxabs(final.u_r)", "gt", 0.0)],
        xfail={"cbad": [("ok", "final.ok", "eq", 0),
                        ("faces", "maxabs(final.u_l) + maxabs(final.u_r)", "gt", 0.0)]})
    return _mpi_ir(sid, "component", ops, drive, cases,
                   {"u_in": "[nx_total, ny_total]", "u_l": "[nx + 1, ny]",
                    "u_r": "[nx, ny + 1]", "ok": "scalar"}, tests, predicates)


def prob_ir() -> dict[str, Any]:
    """Model (2), a stencil `problem`: periodic along x, walls along y, `__init` from the block's
    offsets (`block.<axis>.first`) and the global counts (`derived` values), a mid-step exchange,
    the walls restored by global index, a rank-local refusal at step `refuse_at` (`ny8r`), and a
    block-local `init` refusal on the block holding the global last cell (`ny8i`, channel's
    `__init` depth refusal in shape): the result's reduction (B8) refuses the case on every rank,
    and without it the other ranks go on alone into a collective (a hang).
    `min_block 2`: `ny4` replicates on `(1, 4)` and `(1, 3)` and distributes on `(1, 2)`, `(2, 2)`."""
    sid = "fx_prob"
    ops = {
        f"{sid}__init": [
            _arg("nx", "in", INT), _arg("ny", "in", INT), _arg("nx_g", "in", INT),
            _arg("ny_g", "in", INT), _arg("i0", "in", INT), _arg("j0", "in", INT),
            _arg("refuse_init", "in", INT),
            _arg("h", "out", REAL, ["nx", "ny"]), _arg("dt", "out", REAL),
            _arg("n_cells", "out", INT), _arg("ok", "out", LOGICAL)],
        f"{sid}__step": [
            _arg("nx", "in", INT), _arg("ny", "in", INT), _arg("nx_g", "in", INT),
            _arg("ny_g", "in", INT), _arg("i0", "in", INT), _arg("j0", "in", INT),
            _arg("refuse_at", "in", INT), _arg("stepno", "in", INT), _arg("dt", "in", REAL),
            _arg("h", "inout", REAL, ["nx", "ny"]), _arg("ok", "out", LOGICAL)]}
    common = {"nx": "inputs.nx", "ny": "inputs.ny", "nx_g": "derived.nx_g",
              "ny_g": "derived.ny_g", "i0": "block.x.first", "j0": "block.y.first"}
    drive = {
        "distribute": {"axes": [{"name": "x", "cells": "inputs.nx", "min_block": 2},
                                {"name": "y", "cells": "inputs.ny", "min_block": 2}]},
        "init": {"operation": f"{sid}__init", "result": "ok", "arguments": {
            **common, "refuse_init": "inputs.refuse_init", "h": "state.h", "dt": "state.dt",
            "n_cells": "state.n_cells", "ok": "state.init_ok"}},
        "step": {"operation": f"{sid}__step", "result": "ok", "arguments": {
            **common, "refuse_at": "inputs.refuse_at", "stepno": "step", "dt": "state.dt",
            "h": "state.h", "ok": "state.step_ok"}},
        "loop": {"n_step": "inputs.n_step", "dt": "state.dt", "t_start": "inputs.t_start",
                 "t_end": "inputs.t_end"},
        **sampled(("h", "dt", "n_cells", "init_ok", "step_ok"))}
    cases = [{"case_id": cid, "derived": {"nx_g": "inputs.nx", "ny_g": "inputs.ny"},
              "inputs": {"nx": 8, "ny": ny, "refuse_at": refuse_at, "refuse_init": refuse_init,
                         "n_step": 6, "t_start": 0.0, "t_end": 1.0, "every": 2}}
             for cid, ny, refuse_at, refuse_init in (("ny4", 4, -1, 0), ("ny8", 8, -1, 0),
                                                     ("ny8r", 8, 3, 0), ("ny8i", 8, -1, 1))]
    tests, predicates = _one_test_per_case(
        cases, [("init", "min(initial.h) + initial.dt + initial.init_ok", "gt", 1.0),
                ("n_cells", "initial.n_cells - inputs.nx * inputs.ny", "eq", 0),
                ("run.n_step", "final.step - inputs.n_step", "eq", 0),
                ("h", "maxabs(final.h)", "gt", 0.0)],
        xfail={"ny8r": [("step_ok", "final.step_ok", "eq", 0),
                        ("h", "maxabs(final.h)", "gt", 0.0)],
               "ny8i": [("init_ok", "final.init_ok", "eq", 0),
                        ("h", "maxabs(final.h)", "gt", 0.0)]})
    return _mpi_ir(sid, "problem", ops, drive, cases,
                   {"h": "[nx, ny]", "dt": "scalar", "n_cells": "scalar", "init_ok": "scalar",
                    "step_ok": "scalar"},
                   tests, predicates)


def wit_ir() -> dict[str, Any]:
    """Model (3), the witness: `w` holds the `nx` the call was handed, `wb` the `nx_b` of a
    second dummy bound to the same input, `wg` the `nx_g` bound to a `derived` value."""
    sid = "fx_wit"
    ops = {f"{sid}__apply": [
        _arg("nx", "in", INT), _arg("nx_b", "in", INT), _arg("nx_g", "in", INT),
        _arg("w", "out", REAL, ["nx"]), _arg("wb", "out", REAL, ["nx"]),
        _arg("wg", "out", REAL, ["nx"]), _arg("ok", "out", LOGICAL)]}
    drive = {"distribute": {"axes": [{"name": "x", "cells": "inputs.nx"}]},
             "step": {"operation": f"{sid}__apply", "result": "ok", "arguments": {
                 "nx": "inputs.nx", "nx_b": "inputs.nx", "nx_g": "derived.nx_g",
                 "w": "state.w", "wb": "state.wb", "wg": "state.wg", "ok": "state.ok"}}}
    cases = [{"case_id": "c6", "derived": {"nx_g": "inputs.nx"}, "inputs": {"nx": 6},
              "initial_state": {"w": -999.0, "wb": -999.0, "wg": -999.0}}]
    tests, predicates = _one_test_per_case(cases, [("ok", "final.ok", "eq", 1),
                                                   ("w", "maxabs(final.w)", "gt", 0.0)])
    return _mpi_ir(sid, "component", ops, drive, cases,
                   {"w": "[nx]", "wb": "[nx]", "wg": "[nx]", "ok": "scalar"}, tests, predicates)


def loop_mpi_ir() -> dict[str, Any]:
    """Model (4), a `loop` component in rk4's and tc4's shape: `u [ncomp, nx, ny]` from the
    case file, the host arrays `derived.f`, `derived.x`, `derived.y`, a procedure binding whose
    `record` fills two states from the prototype's `q` (named like no state) and a `[4]` stamp,
    a ghosted `in` state `ug [nx + 2*ng]` (domain ghosts a sentinel) and a cell `in` state
    `zb [nx, ny]`."""
    sid = "fx_loop"
    proto = {"kind": "subroutine", "name": "fx_rhs_proto", "args": [
        _arg("ncomp", "in", INT), _arg("nx", "in", INT), _arg("ny", "in", INT),
        _arg("t", "in", REAL), _arg("q", "in", REAL, ["ncomp", "nx", "ny"]),
        _arg("dqdt", "out", REAL, ["ncomp", "nx", "ny"])]}
    ops = {f"{sid}__advance": [
        _arg("ncomp", "in", INT), _arg("nx", "in", INT), _arg("ny", "in", INT),
        _arg("ng", "in", INT), _arg("u", "in", REAL, ["ncomp", "nx", "ny"]),
        _arg("ug", "in", REAL, ["nx + 2*ng"]), _arg("zb", "in", REAL, ["nx", "ny"]),
        _arg("f", "in", REAL, ["nx", "ny"]), _arg("x", "in", REAL, ["nx"]),
        _arg("y", "in", REAL, ["ny"]),
        {"name": "rhs", "spec": {"type": "procedure", "interface": "fx_rhs_proto"}},
        _arg("t", "in", REAL), _arg("dt", "in", REAL),
        _arg("u_np1", "out", REAL, ["ncomp", "nx", "ny"]), _arg("ok", "out", LOGICAL)]}
    drive = {
        "distribute": {"axes": [
            {"name": "x", "cells": "inputs.grid.nx", "ghost": "inputs.grid.ng"},
            {"name": "y", "cells": "inputs.grid.ny"}]},
        "step": {"operation": f"{sid}__advance", "result": "ok", "arguments": {
            "ncomp": "inputs.grid.ncomp", "nx": "inputs.grid.nx", "ny": "inputs.grid.ny",
            "ng": "inputs.grid.ng", "u": "state.u", "ug": "state.ug", "zb": "state.zb",
            "f": "derived.f", "x": "derived.x", "y": "derived.y",
            "rhs": {"procedure": "inputs.lam * q", "calls": "state.n_calls",
                    "record": {"t": "state.stage_t",
                               "q": ["state.stage_q1", "state.stage_q2"]}},
            "t": "time", "dt": "inputs.time.dt", "u_np1": "state.u", "ok": "state.ok"}},
        "loop": {"n_step": "inputs.time.n_step", "dt": "inputs.time.dt",
                 "t_start": "inputs.time.t_start", "t_end": "inputs.time.t_end"},
        **sampled(("u", "ok", "n_calls", "stage_t", "stage_q1", "stage_q2", "ug", "zb"),
                  "inputs.history.every")}

    def case(cid: str, nx: int, ny: int, ng: int) -> dict[str, Any]:
        u = [[[(k + 1) * (i + 1) + 10 * (j + 1) + 0.01 * i * j for j in range(ny)]
              for i in range(nx)] for k in range(2)]
        ug = [-999.0 if (i < ng or i >= nx + ng) else (i - ng + 1) * 0.5
              for i in range(nx + 2 * ng)]
        return {"case_id": cid,
                "derived": {"f": "inputs.fld.f", "x": "inputs.fld.x", "y": "inputs.fld.y"},
                "inputs": {"grid": {"ncomp": 2, "nx": nx, "ny": ny, "ng": ng}, "lam": 0.5,
                           "fld": {"f": [[1.0 + 0.1 * i - 0.05 * j for j in range(ny)]
                                         for i in range(nx)],
                                   "x": [0.5 + i for i in range(nx)],
                                   "y": [100.0 + 2 * j for j in range(ny)]},
                           "time": {"dt": 0.1, "n_step": 3, "t_start": 0.0, "t_end": 0.3},
                           "history": {"every": 1}},
                "initial_state": {"u": u, "ug": ug, "zb": [[0.2 * i + 0.03 * j for j in range(ny)]
                                                           for i in range(nx)]}}
    cases = [case("big", 12, 8, 2), case("nearly", 9, 5, 1), case("tiny", 3, 1, 2)]
    tests, predicates = _one_test_per_case(
        cases, [("ok", "final.ok", "eq", 1),
                ("run.n_step", "final.step - inputs.time.n_step", "eq", 0),
                ("u", "maxabs(final.u)", "gt", 0.0)])
    return _mpi_ir(sid, "component", ops, drive, cases,
                   {"u": "[ncomp, nx, ny]", "ok": "scalar", "n_calls": "scalar",
                    "stage_t": "[4]", "stage_q1": "[ncomp, nx, ny]",
                    "stage_q2": "[ncomp, nx, ny]", "ug": "[nx + 2*ng]", "zb": "[nx, ny]"},
                   tests, predicates, interfaces=(proto,))


def lst_ir(record_first: bool = False) -> dict[str, Any]:
    """Model (5), a list-form `component` with axis `x` (review round 2 of PR-B2): case `a`'s
    entry reads `q [nx]` from the case file, case `b`'s entry has `q` recorded by a procedure
    binding (the prototype's `in` dummy `q`), so `q` is file-backed in `a`'s entry and
    driver-written in `b`'s. ``record_first`` lists `b`'s entry first (issue #613: the entry
    order carries no meaning, so the captures are the same). `a` has 8 cells and `b` 6, so with
    `min_block` 2 both distribute on `(2, 1)` and `(2, 2)` and `b` alone replicates on
    `(4, 1)`."""
    sid = "fx_lst"
    proto = {"kind": "subroutine", "name": "fx_lst_proto", "args": [
        _arg("nx", "in", INT), _arg("q", "in", REAL, ["nx"]), _arg("dqdt", "out", REAL, ["nx"])]}
    ops = {f"{sid}__plain": [_arg("nx", "in", INT), _arg("q", "in", REAL, ["nx"]),
                              _arg("w", "out", REAL, ["nx"]), _arg("ok", "out", LOGICAL)],
           f"{sid}__proc": [_arg("nx", "in", INT),
                             {"name": "rhs", "spec": {"type": "procedure",
                                                      "interface": "fx_lst_proto"}},
                             _arg("w", "out", REAL, ["nx"]), _arg("ok", "out", LOGICAL)]}
    drive = {"distribute": {"axes": [{"name": "x", "cells": "inputs.nx", "min_block": 2}]},
             "step": [
                 {"operation": f"{sid}__plain", "result": "ok", "cases": ["a"],
                  "arguments": {"nx": "inputs.nx", "q": "state.q", "w": "state.w",
                                "ok": "state.ok"}},
                 {"operation": f"{sid}__proc", "result": "ok", "cases": ["b"],
                  "arguments": {"nx": "inputs.nx",
                                "rhs": {"procedure": "inputs.lam * q",
                                        "record": {"q": "state.q"}},
                                "w": "state.w", "ok": "state.ok"}}]}
    cases = [{"case_id": "a", "inputs": {"nx": 8, "lam": 0.5},
              "initial_state": {"q": [1.0 + i for i in range(8)], "w": -999.0}},
             {"case_id": "b", "inputs": {"nx": 6, "lam": 0.5},
              "initial_state": {"w": -999.0}}]
    if record_first:
        drive["step"].reverse()
    tests, predicates = _one_test_per_case(cases, [("ok", "final.ok", "eq", 1),
                                                   ("w", "maxabs(final.w)", "gt", 0.0)])
    return _mpi_ir(sid, "component", ops, drive, cases,
                   {"q": "[nx]", "w": "[nx]", "ok": "scalar"}, tests, predicates,
                   interfaces=(proto,))


def _lst_entry(ir: dict[str, Any], operation: str) -> dict[str, Any]:
    """The `drive.step` entry of `lst_ir`'s IR that runs ``operation``, in either entry order."""
    (entry,) = [e for e in ir["drive"]["step"] if e["operation"] == operation]
    return entry


def lst_init_procedure_ir(record_first: bool = False) -> dict[str, Any]:
    """`lst_ir` whose `drive.init` is the `__proc` call recording `r` (issue #613): `init` is
    planned once per entry, so each entry renders its own copy of `init`'s procedure, and `r`
    is driver-written in every case. Gate (k) requires a predicate on each `init` output."""
    ir = lst_ir(record_first)
    init = copy.deepcopy(_lst_entry(ir, "fx_lst__proc"))
    init.pop("cases")
    init["arguments"] = {"nx": "inputs.nx",
                         "rhs": {"procedure": "inputs.lam * q", "record": {"q": "state.r"}},
                         "w": "state.wi", "ok": "state.oki"}
    ir["drive"]["init"] = init
    ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"]["variables"] += [
        {"name": "r", "shape_expr": "[nx]"}, {"name": "wi", "shape_expr": "[nx]"},
        {"name": "oki", "shape_expr": "scalar"}]
    ir["io_contract"]["tests"], ir["io_contract"]["predicates"] = _one_test_per_case(
        ir["case"]["test_case_set"], [
            ("ok", "final.ok", "eq", 1), ("w", "maxabs(final.w)", "gt", 0.0),
            ("oki", "initial.oki", "eq", 1), ("wi", "maxabs(initial.wi)", "ge", 0.0)])
    return ir


def many_procedures_ir(n: int) -> dict[str, Any]:
    """``n`` list entries, each a copy of `lst_ir`'s `__proc` entry for its own case `b<i>`:
    ``n`` host-rendered procedures in one module (issue #613)."""
    ir = lst_ir()
    proc = _lst_entry(ir, "fx_lst__proc")
    ir["drive"]["step"] = [{**copy.deepcopy(proc), "cases": [f"b{i}"]} for i in range(n)]
    cases = [{"case_id": f"b{i}", "inputs": {"nx": 6, "lam": 0.5},
              "initial_state": {"w": -999.0}} for i in range(n)]
    ir["case"]["test_case_set"] = cases
    ir["io_contract"]["tests"], ir["io_contract"]["predicates"] = _one_test_per_case(
        cases, [("ok", "final.ok", "eq", 1), ("w", "maxabs(final.w)", "gt", 0.0)])
    return ir


MPI_FIXTURES = {"fx_recon": recon_ir, "fx_prob": prob_ir, "fx_wit": wit_ir,
                "fx_loop": loop_mpi_ir, "fx_lst": lst_ir}


class MpiRun:
    """One run of a distributed binary: ``rc`` None when it was killed at the timeout."""

    def __init__(self, directory: Path, rc: int | None, stderr: str) -> None:
        self.dir, self.rc, self.stderr = directory, rc, stderr

    def snapshots(self) -> dict[str, Any]:
        root = self.dir / "raw" / "state_snapshots"
        return {str(p.relative_to(root)): json.loads(p.read_text())
                for p in sorted(root.rglob("*.json"))}

    def series(self, case_id: str) -> dict[str, Any]:
        return read_series(self.dir / "raw" / "state_snapshots", case_id)

    def perf(self) -> dict[str, Any]:
        return json.loads((self.dir / "perf.json").read_text())


class MpiBuild:
    """A fixture model's distributed driver, rendered for `fortran_cpu_mpi` and built with the MPI
    pair `test_parallel_mpi` resolves (a missing pair fails, #498), in a temporary directory."""

    def __init__(self, tmp: Path, ir: dict[str, Any], *, flags: list[str],
                 model: str | None = None, runner: str | None = None,
                 harness: str = MPI_HARNESS, rename: str | None = None,
                 harness_text: str | None = None) -> None:
        from tools.backends.parallel.mpi import launcher, wrapper
        from tools.tests.test_parallel_mpi import _require_mpi_pair
        pair = Path(_require_mpi_pair())
        self.launcher = str(pair / launcher.EXECUTABLE)
        self.tmp, self.ir = tmp, ir
        sid = ir["meta"]["spec_id"]
        (tmp / "ir").mkdir(parents=True)
        (tmp / "ir" / "spec.ir.yaml").write_text(yaml.dump(ir, Dumper=_IR_DUMPER))
        pe.write_case_inputs(ir, tmp / "ir")
        # `rename`: the sample harness's model under another id, by text substitution, driven
        # with the sample's capability set (issue #690).
        self.runner = runner if runner is not None else f_runner.render_runner(
            ir, sid, rename or harness, target=_mpi_target(),
            harness_provides=provides_for(harness))
        harness_src = (MPI_DATA / f"{MPI_HARNESS}_model.f90" if harness == MPI_HARNESS
                       else DATA / "harness_fortran_cpu_model.f90")
        compiler = str(pair / wrapper.COMPILER_WRAPPER) if harness == MPI_HARNESS else "gfortran"
        # Every source is named relative to the build directory and enters it just before its
        # own compile (`_compile_cached`), so a row that builds what an earlier row of the
        # worker did reuses its objects: the defect rows' references are the unedited fixture.
        # `harness_text`: a variant of the sample harness's model, seeded with a defect.
        sources = {"harness": (harness_text if harness_text is not None
                               else harness_src.read_text()).replace(harness, rename or harness),
                   "model": model if model is not None
                   else (MPI_DATA / f"{sid}_model.f90").read_text(),
                   "runner": self.runner}
        objs = []
        for stem, text in sources.items():
            (tmp / f"{stem}.f90").write_text(text)
            _compile_cached([compiler, *flags, "-c", f"{stem}.f90", "-o", f"{stem}.o"], tmp)
            objs.append(f"{stem}.o")
        _compile_cached([compiler, *flags, *objs, "-o", "bin"], tmp)

    def run(self, grid: tuple[int, int], *, cases: list[str] | None = None,
            timeout: float = 120, launch_env: dict[str, str] | None = None) -> MpiRun:
        """Run under ``grid``: the singleton bare, as the quality check runs it, and a grid of
        several ranks under the launcher with `--oversubscribe` and the grid variable. A run past
        ``timeout`` has its process group killed: the launcher, not the ranks, which the launcher
        puts in groups of their own. A real MPI rank then ends by itself within seconds, on
        losing its launcher (measured 2026-11-11: the `ny8r` hang's four ranks under init right
        after the row passed, gone ten seconds later). ``launch_env`` is added to the run's environment
        after the grid's, as a shape's launch environment is (`host_execution.launch_shape`)."""
        import signal
        from tools.backends.parallel.mpi import execution
        d = self.tmp / f"run_{grid[0]}x{grid[1]}"
        shutil.rmtree(d, ignore_errors=True)
        for sub in CAPTURE_SUBDIRS:   # what `capture_store.run_dirs` creates
            (d / "raw" / "state_snapshots" / sub).mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k != execution.PROCESS_GRID_VARIABLE}
        # Open MPI opens its matching-transport components at start to see whether a fabric
        # answers, and on a host without one that is 0.2 s of a 0.5 s start under the launcher
        # (measured 2026-11-16 on 4.1.2, `MPI_Init` + `MPI_Finalize` alone, 4 ranks; 0.6 to
        # 0.4 s bare). The variable REPLACES the installation's own `mtl` setting (`^ofi` in this
        # host's configuration file, which is why `ofi` is repeated here); the point-to-point
        # layer and the byte-transfer layers selected are the same with and without it (ob1;
        # self, tcp, vader). Intel MPI ran the same program with the variable set.
        env.setdefault("OMPI_MCA_mtl", "^psm,psm2,ofi")
        argv = [str(self.tmp / "bin")]
        if grid != SINGLETON:
            env.update(execution.environment(1, process_grid=grid))
            argv = [self.launcher, "--oversubscribe", "-n", str(grid[0] * grid[1]), *argv]
        env.update(launch_env or {})
        ids = cases if cases is not None else [c["case_id"] for c in
                                               self.ir["case"]["test_case_set"]]
        # A seeded kernel defect HANGS on purpose (a rank alone in a collective), in a session
        # of its own that outlives this process unless something kills it. The `finally` covers
        # any way out of `communicate` other than the timeout (an interrupt, a failure in this
        # frame). A SIGKILLed worker runs no `finally`, so the run also sits under coreutils
        # `timeout`, a minute past the deadline here (measured 2026-11-11: the `ny8r` hang of a
        # killed run had held four cores for 2.5 h under init). TERM first and KILL ten seconds
        # later only matters for a rank that is not an MPI program — a `tail -f` rank stayed
        # under init after a KILL-only backstop and not after TERM, while real MPI ranks ended
        # under either. `timeout` re-raises a child's fatal signal, so `rc` reads -N as before;
        # a core-dumping signal adds one localized line of its own to `stderr`.
        argv = ["timeout", "-k", "10", str(int(timeout) + 60), *argv]
        proc = subprocess.Popen([*argv, "--cases", str(self.tmp / "ir" / "spec.ir.yaml"), *ids],
                                cwd=d, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, start_new_session=True,
                                stdin=subprocess.DEVNULL)
        try:
            _out, err = proc.communicate(timeout=timeout)
            return MpiRun(d, proc.returncode, err)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            return MpiRun(d, None, "timeout")
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()

    def verdict(self, run: MpiRun) -> dict[str, str]:
        records = pe.evaluate_primary_predicates(self.ir, run.dir, output_format="json")
        verdict = verdict_evaluator.evaluate_verdict(self.ir["io_contract"]["tests"], records)
        return {t["test_id"]: t["status"] for t in verdict["per_test"]}


def _witness_expectation(ir: dict[str, Any], grid: tuple[int, int]) -> dict[str, list[float]]:
    """What model (3)'s capture holds under ``grid``: on a case `distribute_plan` distributes,
    each cell of `w` and `wb` the count of the block holding it (the harness's partition: the
    first `nx mod p` ranks of a line one cell more), on a replicated one the case's `nx`; `wg` the
    case's `nx` everywhere."""
    case = ir["case"]["test_case_set"][0]
    nx = case["inputs"]["nx"]
    if runner_ir.distribute_plan(ir, case, grid):
        p = grid[0]
        blocks = [nx // p + (1 if c < nx % p else 0) for c in range(p)]
        local = [float(b) for b in blocks for _ in range(b)]
    else:
        local = [float(nx)] * nx
    return {"w": local, "wb": local, "wg": [float(nx)] * nx}


#: The seeded defects that HANG a grid, and how long their rows wait for one grid's run: a hang
#: is waited out in full. The other rows of the two helpers keep the 30 s they have always had
#: (the witness row runs one grid under `MpiBuild.run`'s default), because a run killed at the
#: bound counts as the defect detected. A round-1 reviewer's measurement (2026-11-16, f639aea2):
#: "the record gather is dropped" with its defect cancelled, pinned to one core beside 14 busy
#: loops (`OMPI_MCA_hwloc_base_binding_policy=none`, or the launcher rebinds the ranks), passed
#: at a 10 s bound on a (2, 2) run killed at 10.05 s and failed, as it must, at 30 s.
_HANGING_DEFECTS = frozenset({"the result is not reduced over the ranks",
                              "a refusal before the exchange on one rank (a hang)"})
_HANG_TIMEOUT_S = 10


def _defect_timeout(label: str) -> int:
    return _HANG_TIMEOUT_S if label in _HANGING_DEFECTS else 30


@pytest.mark.e2e
class DistributedDriverEndToEndTest(unittest.TestCase):
    """The distributed form of the host-rendered driver (issue #610, plan B §3.3), compiled with
    the fixture harness and run with the real launcher on every grid of `fortran_cpu_mpi`
    and bare as the singleton: each shape's captures and verdict equal the singleton's. The
    seeded defects below show what each comparison detects; the documented-limit row shows the
    one thing the capture is silent on (B10)."""

    @classmethod
    def setUpClass(cls) -> None:
        from tools.tests.test_parallel_mpi import _require_mpi_pair
        _require_mpi_pair()

    def setUp(self) -> None:  # noqa: N802
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._n = 0

    def _build(self, ir: dict[str, Any], *, flags: str = "release", **kw: Any) -> MpiBuild:
        self._n += 1
        return MpiBuild(Path(self._tmp.name) / f"b{self._n}", ir,
                        flags=_mpi_flag_sets()[flags], **kw)

    def _first_disagreement(self, build: MpiBuild, reference: dict[str, Any],
                            grids: tuple[tuple[int, int], ...] = MPI_GRIDS,
                            **kw: Any) -> tuple[tuple[int, int], str] | None:
        """The first grid whose run fails or whose captures differ from ``reference``."""
        for grid in grids:
            run = build.run(grid, **kw)
            if run.rc != 0:
                return grid, f"rc {run.rc}: {run.stderr[-300:]}"
            got = run.snapshots()
            if got != reference:
                bad = sorted(k for k in reference if got.get(k) != reference[k])
                return grid, f"captures differ: {bad[:3]}"
        return None

    def _agree_on_grids(self, sid: str, flags: str) -> None:
        ir = MPI_FIXTURES[sid]()
        build = self._build(ir, flags=flags)
        single = build.run(SINGLETON)
        self.assertEqual(single.rc, 0, single.stderr[-2000:])
        reference, verdict = single.snapshots(), build.verdict(single)
        self.assertEqual(verdict, {t["test_id"]: t["expected_outcome"]
                                   for t in ir["io_contract"]["tests"]})
        serial_cells = single.perf()["cells_updated"]
        # Release exercises the complete partition sweep for each model. The checked
        # build repeats a two-axis partition and the thin/replicated Y case.
        grids = MPI_GRIDS if flags == "release" else CHECKED_GRIDS
        for grid in grids:
            # A hang (a rank alone in a collective) is killed at the timeout and ends the row:
            # one bounded wait, not one per grid.
            run = build.run(grid, timeout=60)
            if run.rc is None:
                self.fail(f"{sid} {flags} {grid}: killed at the timeout (a hang)")
            with self.subTest(sid=sid, flags=flags, grid=grid):
                self.assertEqual(run.rc, 0, run.stderr[-2000:])
                got = run.snapshots()
                if sid == "fx_wit":
                    final = got["c6.json"]
                    self.assertEqual({k: final[k] for k in ("w", "wb", "wg")},
                                     _witness_expectation(ir, grid))
                else:
                    self.assertEqual(sorted(got), sorted(reference))
                    for name in reference:
                        self.assertEqual(got[name], reference[name], name)
                self.assertEqual(build.verdict(run), verdict)
                perf = run.perf()
                self.assertEqual(perf["parallelism"]["mpi_ranks"], grid[0] * grid[1])
                self.assertEqual(perf["parallelism"]["process_grid"], list(grid))
                self.assertEqual(perf["cells_updated"], serial_cells)

    def test_a_hybrid_run_reports_each_shape_s_thread_count(self) -> None:
        """Issue #700 (V-d, V-g): on `fortran_cpu_mpi_openmp` the sample harness's
        seven-argument writer records the thread count the shared-memory runtime gives rank 0,
        so a model with threaded loops under the rendered distributed driver, built with the
        host's flags for the combination (the compiler's thread switch among them), reports
        each shape's count — the certified one, the thread sweep's and a grid's — and passes
        the quality check's thread tie against the bare one-thread reference. Built without the
        switch it reports 1, and a harness whose writer records a constant reports that
        constant: each fails `thread_match` on the shapes whose count differs."""
        import shutil as _shutil

        from tools import target_profile as tp
        from tools import workflow_conductor as wc
        from tools.backends.language.fortran import control_file
        from tools.host_execution import launch_shape, serial_execution_env
        profile = tp.load_target_profile(SAMPLE_ROOT, "fortran_cpu_mpi_openmp")
        self.assertTrue(profile.thread_count_observable)
        shapes = [s for s in profile.execution_shapes
                  if s.label in ("certified", "threads_3", "grid_3x1")]
        self.assertEqual([(s.threads_per_rank, s.ranks) for s in shapes],
                         [(2, 4), (2, 3), (3, 4)])
        hybrid = control_file.flags("f2008", profile.parallel_backend).split(" -J")[0].split()
        self.assertIn("-fopenmp", hybrid)
        self.assertEqual([f for f in hybrid if f != "-fopenmp"], _mpi_flag_sets()["release"])
        queried = "!$  nthreads = omp_get_max_threads()"
        harness = (MPI_DATA / f"{MPI_HARNESS}_model.f90").read_text()
        self.assertEqual(harness.count(queried), 1)
        model = (MPI_DATA / "fx_recon_model.f90").read_text()
        loop = "    do j = 1, ny"
        self.assertEqual(model.count(loop + "\n"), 1)
        threaded = model.replace("    end do\n    do j = 1, ny + 1\n",
                                 "    end do\n    !$omp end parallel do\n"
                                 "    !$omp parallel do private(i)\n    do j = 1, ny + 1\n")
        threaded = threaded.replace(loop + "\n", "    !$omp parallel do private(i)\n"
                                    + loop + "\n", 1)
        threaded = threaded.replace("  end subroutine fx_recon__apply",
                                    "    !$omp end parallel do\n  end subroutine fx_recon__apply")
        self.assertEqual(threaded.count("!$omp parallel do"), 2)
        ir = MPI_FIXTURES["fx_recon"]()
        root = Path(self._tmp.name)
        for name, flags, text, observed in (
                ("queried", hybrid, None, lambda s: s.threads_per_rank),
                ("no thread switch", _mpi_flag_sets()["release"], None, lambda s: 1),
                ("constant", hybrid, harness.replace(queried, "    nthreads = 2"),
                 lambda s: 2)):
            with self.subTest(name):
                self._n += 1
                build = MpiBuild(root / f"b{self._n}", ir, flags=flags, model=threaded,
                                 harness_text=text)
                single = build.run(SINGLETON,
                                   launch_env=serial_execution_env(profile.parallel_backend))
                self.assertEqual(single.rc, 0, single.stderr[-2000:])
                self.assertEqual(single.perf()["parallelism"]["threads_per_rank"],
                                 2 if name == "constant" else 1)
                reference = root / f"ref{self._n}"
                _shutil.copytree(single.dir, reference)
                runs = []
                for shape in shapes:
                    run = build.run(shape.process_grid, timeout=60,
                                    launch_env=launch_shape(profile, shape=shape).env)
                    self.assertEqual(run.rc, 0, run.stderr[-2000:])
                    self.assertEqual(run.perf()["parallelism"]["threads_per_rank"],
                                     observed(shape), shape.label)
                    kept = root / f"r{self._n}_{shape.label}"
                    _shutil.copytree(run.dir, kept)
                    runs.append({"shape": shape, "dir": kept, "ok": True,
                                 "command_id": shape.label})
                node = root / f"node{self._n}"
                node.mkdir()
                status = wc.Conductor._author_quality_check(
                    node, "Q", "make_test", ir=ir, reference_dir=reference, shape_runs=runs,
                    launcher=True, output_format="json", reference_ok=True,
                    threads_checked=profile.thread_count_observable)
                doc = json.loads((node / "quality_check.json").read_text())
                self.assertEqual(
                    [(r["label"], r["launch_match"], r["thread_match"]) for r in doc["shapes"]],
                    [(s.label, True, observed(s) == s.threads_per_rank) for s in shapes])
                self.assertEqual(status, "pass" if name == "queried" else "fail")

    def test_a_continuation_equals_its_base_under_the_same_partition(self) -> None:
        """Issue #632, the distributed form: a continuation case of model (2) (`init` writes the
        partitioned state) and of model (4) (the state read from the case file, a ghosted and a
        recorded state beside it), each from its base's sample in a process of its own under the
        same grid, its blocks copied out of the global `restart.<v>` every rank reads. Its
        restart variables end equal to its base's, and the host's start check holds; the call
        records count this process's calls and are not compared."""
        for sid, base, step in (("fx_prob", "ny8", 4), ("fx_loop", "big", 1),
                                ("fx_loop", "nearly", 2)):
            ir = MPI_FIXTURES[sid]()
            case = copy.deepcopy(next(c for c in ir["case"]["test_case_set"]
                                      if c["case_id"] == base))
            case.pop("initial_state", None)
            cid = f"{base}_cont"
            case.update(case_id=cid, restart={"from": base, "step": step})
            ir["case"]["test_case_set"].append(case)
            names = sorted(pe.restart_variables(ir))
            build = self._build(ir)
            # Restore file-backed state across a 3-way Y cut and, for the
            # 9-by-5 case, uneven cuts along both axes on (2, 2).
            grids = {
                "ny8": ((2, 2), (3, 1), (1, 3), SINGLETON),
                "big": ((1, 3), SINGLETON),
                "nearly": ((2, 2), SINGLETON),
            }[base]
            for grid in grids:
                with self.subTest(sid=sid, base=base, grid=grid):
                    run = build.run(grid, cases=[base], timeout=60)
                    self.assertEqual(run.rc, 0, run.stderr[-2000:])
                    files, refused = pe.write_continuation_inputs(
                        ir, run.dir, pe.restart_point_reader(run.dir, "json"))
                    self.assertEqual(refused, {})
                    rdir = run.dir / pe.RESTART_DIRNAME
                    (rdir / "spec.ir.yaml").write_text(yaml.dump(ir, Dumper=_IR_DUMPER))
                    second = MpiBuild.__new__(MpiBuild)
                    second.__dict__.update(build.__dict__, tmp=rdir.parent / "c")
                    # the continuation's own process: the restart directory, its spec, one case
                    shutil.rmtree(second.tmp, ignore_errors=True)
                    (second.tmp / "ir").mkdir(parents=True)
                    shutil.copy(rdir / "spec.ir.yaml", second.tmp / "ir" / "spec.ir.yaml")
                    shutil.copytree(rdir / "case_inputs", second.tmp / "ir" / "case_inputs")
                    (second.tmp / "bin").symlink_to(build.tmp / "bin")
                    cont = second.run(grid, cases=[cid], timeout=60)
                    self.assertEqual(cont.rc, 0, cont.stderr[-2000:])
                    self.assertIsNone(pe.continuation_start_violation(ir, cont.dir, files[0],
                                                                      "json"))
                    got = cont.snapshots()[f"{cid}.json"]
                    want = run.snapshots()[f"{base}.json"]
                    for var in [*names, "step", "t"]:
                        self.assertEqual(got[var], want[var], var)

    def test_two_history_strides_and_a_restart_stride_on_every_grid(self) -> None:
        """Issue #644 P4b, the distributed form: model (4) with `u` (partitioned, gathered)
        sampled every 2 steps, the call record `stage_q1` (gathered from the record) every 3,
        the other variables not at all, and its restart points every 4 of 6 steps. On the
        singleton and on several grids, each history record holds exactly the variables due at
        its step (none at 1 and 5), each restart point exactly the restart variables with
        `step` and `t`, the series is chunked at the restart point, and every record equals the
        singleton's. Kills the distributed capture ignoring `csel` (a record holding every
        variable), the whole state at every sampled step, and a restart point at a history
        stride."""
        ir = MPI_FIXTURES["fx_loop"]()
        ir["drive"]["history"] = {"u": "inputs.history.a", "stage_q1": "inputs.history.b"}
        ir["drive"]["restart_points"] = {"every": "inputs.history.r"}
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["history"] = {"every": 1, "a": 2, "b": 3, "r": 4}
            case["inputs"]["time"].update(n_step=6, t_end=0.6)
        restart = set(pe.restart_variables(ir))
        self.assertEqual(restart, {"u"})
        build = self._build(ir)
        reference = None
        for grid in (SINGLETON, (2, 2), (3, 1), (1, 3)):
            with self.subTest(grid=grid):
                run = build.run(grid, timeout=60)
                self.assertEqual(run.rc, 0, run.stderr[-2000:])
                got = run.snapshots()
                for case in ir["case"]["test_case_set"]:
                    cid = case["case_id"]
                    history = {int(n.rsplit("__", 1)[1][:-5]): doc for n, doc in got.items()
                               if n.startswith(f"history/{cid}__")}
                    self.assertEqual(sorted(history), [2, 3, 4, 6], cid)
                    for k, record in history.items():
                        due = {v for v, e in (("u", 2), ("stage_q1", 3)) if k % e == 0}
                        self.assertEqual(set(record), due | {"step", "t"}, (cid, k))
                    points = {int(n.rsplit("__", 1)[1][:-5]): doc for n, doc in got.items()
                              if n.startswith(f"restart_point/{cid}__")}
                    self.assertEqual(sorted(points), [4], cid)
                    self.assertEqual(set(points[4]), restart | {"step", "t"}, cid)
                    self.assertEqual(points[4]["u"], history[4]["u"], cid)
                    self.assertEqual([got[f"series/{cid}__{i}.json"]["step"] for i in (0, 1)],
                                     [[1, 2, 3, 4], [5, 6]], cid)
                    self.assertNotIn(f"series/{cid}__2.json", got)
                if reference is None:
                    reference = got
                else:
                    self.assertEqual(sorted(got), sorted(reference))
                    for name in reference:
                        self.assertEqual(got[name], reference[name], name)

    def test_the_singleton_is_the_serial_driver(self) -> None:
        """On `(1, 1)` every case is replicated (B6), so the distributed binary bare writes what
        the serial driver over the single-process harness writes, `cells_updated` included."""
        for sid in ("fx_recon", "fx_wit", "fx_loop", "fx_lst"):
            with self.subTest(sid=sid):
                ir = MPI_FIXTURES[sid]()
                single = self._build(ir).run(SINGLETON)
                self.assertEqual(single.rc, 0, single.stderr[-2000:])
                serial = self._build(ir, harness="harness_fortran_cpu",
                                     flags="release").run(SINGLETON)
                self.assertEqual(serial.rc, 0, serial.stderr[-2000:])
                self.assertEqual(single.snapshots(), serial.snapshots())
                self.assertEqual(single.perf()["cells_updated"], serial.perf()["cells_updated"])
                self.assertEqual(single.perf()["steps"], serial.perf()["steps"])

    def test_the_driver_replicates_the_witness_case_the_plan_replicates(self) -> None:
        """`distribute_plan` distributes the witness case under `(2, 1)`, and with it patched to
        replicate the case, the `(2, 1)` capture holds the case's count: the row that fails if
        the driver distributes a replicated case. The other direction, the real plan's capture —
        the block counts in `w` and `wb` (a second dummy bound to the same cell-count input),
        the case's in `wg` (the count a `derived` entry carries) — is `test_agree_fx_wit_*`'s,
        on the release sweep and checked grids (`_witness_expectation`); this row ran the `(2, 1)` one
        a second time to repeat it."""
        ir = wit_ir()
        self.assertTrue(runner_ir.distribute_plan(ir, ir["case"]["test_case_set"][0], (2, 1)))
        self.assertEqual(_witness_expectation(ir, (2, 1)),
                         {"w": [3.0] * 6, "wb": [3.0] * 6, "wg": [6.0] * 6})
        with mock.patch.object(runner_ir, "distribute_plan", return_value=False):
            replicated = self._build(ir).run((2, 1))
        self.assertEqual(replicated.rc, 0, replicated.stderr[-1000:])
        self.assertEqual(replicated.snapshots()["c6.json"]["w"], [6.0] * 6)

    def _driver_defect_fails_a_grid(self, sid: str, label: str, old: str, new: str) -> None:
        """Plan B §5's driver defects (`_DRIVER_DEFECTS`, one row each), each seeded into the
        rendered text of the model whose captures show it: every one fails — a run failure, a hang
        killed at the timeout, or captures that differ from the singleton's (on the witness, from
        what `distribute_plan` implies) — on at least one grid."""
        ir = MPI_FIXTURES[sid]()
        text = _mpi_runner_text(sid)
        self.assertEqual(text.count(old), 1, (label, old))
        build = self._build(ir, runner=text.replace(old, new))
        if sid == "fx_wit":
            run = build.run((2, 1))
            self.assertNotEqual(
                {k: run.snapshots()["c6.json"][k] for k in ("w", "wb", "wg")}
                if run.rc == 0 else None, _witness_expectation(ir, (2, 1)), label)
            return
        reference = self._build(ir).run(SINGLETON).snapshots()
        self.assertIsNotNone(self._first_disagreement(
            build, reference, timeout=_defect_timeout(label)), label)

    def _kernel_defect_fails_a_grid(self, sid: str, label: str,
                                    edits: tuple[tuple[str, str], ...], cases: list[str],
                                    grids: tuple[tuple[int, int], ...]) -> None:
        """Plan B §6's kernel defects (`_KERNEL_DEFECTS`, one row each): on the singleton each
        writes what the correct model writes (every case replicated, a grid of one rank), and
        each fails a grid of `MPI_GRIDS` — a hang among them, which the timeout kills with the ranks."""
        ir = MPI_FIXTURES[sid]()
        model = (MPI_DATA / f"{sid}_model.f90").read_text()
        for old, new in edits:
            self.assertEqual(model.count(old), 1, (label, old))
            model = model.replace(old, new)
        reference = self._build(ir).run(SINGLETON, cases=cases).snapshots()
        build = self._build(ir, model=model)
        single = build.run(SINGLETON, cases=cases)
        self.assertEqual(single.rc, 0, single.stderr[-1000:])
        self.assertEqual(single.snapshots(), reference)
        self.assertIsNotNone(self._first_disagreement(
            build, reference, grids, cases=cases, timeout=_defect_timeout(label)), label)

    def test_an_init_scalar_unequal_across_the_ranks_stops_the_run(self) -> None:
        """B8: after an accepted `init`, a rank-0 real or integer it wrote must agree across the
        ranks. Model (2) taking its step size from its block's counts gives each rank its own `dt`
        under `(3, 1)` (blocks of 3, 3 and 2 cells), and the run stops naming it; a `(2, 2)` run,
        whose blocks are equal, agrees across the ranks and differs from the singleton instead."""
        ir = prob_ir()
        model = (MPI_DATA / "fx_prob_model.f90").read_text()
        old = "    dt = 0.8_dp / real(nx_g + ny_g, dp)"
        self.assertEqual(model.count(old), 1)
        build = self._build(ir, model=model.replace(old, "    dt = 0.8_dp / real(nx + ny, dp)"))
        run = build.run((3, 1), cases=["ny8"])
        self.assertNotEqual(run.rc, 0)
        self.assertIn("error: init wrote dt unequal across the ranks for case ny8", run.stderr)
        self.assertEqual(build.run(SINGLETON, cases=["ny8"]).rc, 0)
        nan = model.replace(old, "    dt = merge(ieee_value(1.0_dp, ieee_quiet_nan), 0.1_dp, "
                                 "i0 > 1)").replace(
            "  use harness_fortran_cpu_mpi_model,",
            "  use, intrinsic :: ieee_arithmetic, only: ieee_value, ieee_quiet_nan\n"
            "  use harness_fortran_cpu_mpi_model,")
        run = self._build(ir, model=nan).run((2, 1), cases=["ny8"])
        self.assertNotEqual(run.rc, 0)
        self.assertIn("error: init wrote a non-finite dt on a rank for case ny8", run.stderr)
        # An integer `out` is checked the same way (channel's `n_step_plan`): the count of the
        # block's cells instead of the field's differs per rank under `(3, 1)`.
        old = "    n_cells = nx_g * ny_g"
        self.assertEqual(model.count(old), 1)
        build = self._build(ir, model=model.replace(old, "    n_cells = nx * ny"))
        run = build.run((3, 1), cases=["ny8"])
        self.assertNotEqual(run.rc, 0)
        self.assertIn("error: init wrote n_cells unequal across the ranks for case ny8",
                      run.stderr)
        self.assertEqual(build.run(SINGLETON, cases=["ny8"]).rc, 0)

    def test_the_perf_size_of_a_state_comes_from_the_entry_that_ran_the_case(self) -> None:
        """Model (5): `q` is read from the file in case `a`'s entry and recorded in case `b`'s,
        so `cells_updated` is 8 for `a` and 6 for `b` whatever the order and the grid — not the
        size of `a`'s global copy of `q` (16 for `a b`), nor of one never allocated (`b` alone,
        or first). Under the `checked` flags, on grids that distribute both
        cases, and on `(4, 1)`, which replicates `b` alone (6 cells under 4 ranks of
        `min_block` 2)."""
        for record_first in (False, True):     # the entry order too (issue #613)
            ir = lst_ir(record_first)
            cases = {c["case_id"]: c for c in ir["case"]["test_case_set"]}
            self.assertFalse(runner_ir.distribute_plan(ir, cases["b"], (4, 1)))
            self.assertTrue(runner_ir.distribute_plan(ir, cases["a"], (4, 1)))
            build = self._build(ir, flags="checked")
            for ids, cells in ((["a", "b"], 14), (["b"], 6), (["b", "a"], 14), (["a"], 8)):
                # (2, 1) distributes both entries; (4, 1) replicates only b.
                for grid in ((2, 1), (4, 1)):
                    with self.subTest(record_first=record_first, cases=ids, grid=grid):
                        run = build.run(grid, cases=ids, timeout=60)
                        self.assertEqual(run.rc, 0, run.stderr[-1000:])
                        self.assertEqual(run.perf()["cells_updated"], cells)

    def test_a_recording_entry_listed_first_leaves_the_other_entry_s_state_file_backed(
            self) -> None:
        """Issue #613: model (5) in either entry order reads `q` from the case file in case
        `a` (whose entry records nothing) and zeroes it in case `b` (whose procedure records
        it), under both flag sets, on the singleton, on distributed and replicated cases, and on the serial driver.
        Before the fix the recording entry listed first zeroed `q` in case `a` too."""
        for record_first in (False, True):
            ir = lst_ir(record_first)
            for flags in ("checked", "release"):
                with self.subTest(record_first=record_first, flags=flags):
                    build = self._build(ir, flags=flags)
                    single = build.run(SINGLETON)
                    self.assertEqual(single.rc, 0, single.stderr[-2000:])
                    self._assert_lst_captures(single.snapshots())
                    self.assertEqual(build.verdict(single), {"t_a": "pass", "t_b": "pass"})
                    self.assertIsNone(self._first_disagreement(build, single.snapshots(), ((2, 1), (4, 1))))
                    serial = self._build(ir, flags=flags, harness="harness_fortran_cpu")
                    run = serial.run(SINGLETON)
                    self.assertEqual(run.rc, 0, run.stderr[-2000:])
                    self._assert_lst_captures(run.snapshots())

    def _assert_lst_captures(self, snaps: dict[str, Any]) -> None:
        self.assertEqual(snaps["initial/a.json"]["q"], [1.0 + i for i in range(8)])
        self.assertEqual(snaps["a.json"]["w"], [2.0 * (1.0 + i) for i in range(8)])
        self.assertEqual(snaps["initial/b.json"]["q"], [0.0] * 6)
        self.assertEqual(snaps["b.json"]["q"], [3.0] * 6)

    def test_a_wrong_kernel_fails_a_relative_predicate_in_either_entry_order(self) -> None:
        """Issue #613, the certification consequence: case `a`'s predicate judges `final.w`
        against `initial.q`, an IR the gates admit. A model computing `w = 3q` instead of `2q`
        fails it in either entry order, on the serial driver and on `(2, 2)`. Before the fix the
        recording entry listed first zeroed `q` in case `a`, so `initial.q` and `final.w` were
        both zero and the wrong kernel passed."""
        model = (MPI_DATA / "fx_lst_model.f90").read_text()
        self.assertEqual(model.count("w = 2.0_dp * q"), 1)
        wrong = model.replace("w = 2.0_dp * q", "w = 3.0_dp * q")
        for record_first in (False, True):
            ir = lst_ir(record_first)
            for pred in ir["io_contract"]["predicates"]:
                if pred["test_id"] == "t_a" and pred["quantity"] == "w":
                    pred["expr"], pred["op"], pred["value"] = (
                        "maxabs(final.w - 2.0 * initial.q)", "le", 1e-12)
            tests, preds = ir["io_contract"]["tests"], ir["io_contract"]["predicates"]
            cases = {c["case_id"]: c for c in ir["case"]["test_case_set"]}
            self.assertEqual(pe.drive_violations(ir, kind="component"), [])
            self.assertEqual(pe.quantity_violations(tests, preds), [])
            self.assertEqual(list(pe.validate_primary_predicate_schema(
                preds, case_ids=set(cases), test_ids=[t["test_id"] for t in tests],
                schema=pe.snapshot_schema(ir), cases=cases,
                test_target_cases={t["test_id"]: t["target_cases"] for t in tests},
                **pe.predicate_schema_context(ir))), [])
            for harness, grid in (("harness_fortran_cpu", SINGLETON), (MPI_HARNESS, (2, 2))):
                for kernel, text, outcome in (("correct", None, "pass"), ("wrong", wrong, "fail")):
                    with self.subTest(record_first=record_first, harness=harness, kernel=kernel):
                        build = self._build(ir, flags="checked", harness=harness, model=text)
                        run = build.run(grid, timeout=60)
                        self.assertEqual(run.rc, 0, run.stderr[-2000:])
                        # the verdict first: before the fix the reversed wrong kernel PASSED
                        self.assertEqual(build.verdict(run)["t_a"], outcome)
                        self.assertEqual(run.snapshots()["initial/a.json"]["q"],
                                         [1.0 + i for i in range(8)])

    def test_a_state_bound_to_no_dummy_of_its_entry_is_read_from_the_file_on_every_grid(
            self) -> None:
        """Issue #613: `rhs` records `q` over two calls (`q`, then `d`) and counts them in `nc`,
        so in case `a`, whose entry binds no procedure, `d` and `nc` are file-backed and bound to
        no dummy of the entry. `d` is a spatial `cell` array, so the distributed driver
        block-copies it at the extents derived from the schema token `nx` through the entry's
        `nx` dummy. The default-order release covers every grid; the variants cover split and replicated cases."""
        model = (MPI_DATA / "fx_lst_model.f90").read_text()
        one = "    call rhs(nx, z, w)\n"
        self.assertEqual(model.count(one), 1)
        model = model.replace(one, one + "    z = w\n" + one)
        for record_first in (False, True):
            ir = lst_ir(record_first)
            rhs = _lst_entry(ir, "fx_lst__proc")["arguments"]["rhs"]
            rhs["record"], rhs["calls"] = {"q": ["state.q", "state.d"]}, "state.nc"
            ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"][
                "variables"] += [{"name": "d", "shape_expr": "[nx]"},
                                 {"name": "nc", "shape_expr": "scalar"}]
            case_a = next(c for c in ir["case"]["test_case_set"] if c["case_id"] == "a")
            case_a["initial_state"].update({"d": [10.0 + i for i in range(8)], "nc": 5.0})
            self.assertEqual(pe.drive_violations(ir, kind="component"), [])
            variables = {v["name"]: v["shape_expr"] for v in pe.snapshot_schema(ir)["variables"]}
            with self.subTest(record_first=record_first, plan=True):
                self.assertEqual(runner_ir.distribute_layouts(ir, variables)[0]["d"],
                                 ((0, "cell"),))
                entry_a = next(e for e in runner_ir.driver_plan(ir, variables).entries
                               if e.cases == ("a",))
                self.assertIn("d", entry_a.from_file)
                self.assertEqual(entry_a.extents["d"], ("h1",))
            for flags in ("checked", "release"):
                build = self._build(ir, flags=flags, model=model)
                reference = None
                grids = MPI_GRIDS if not record_first and flags == "release" else ((2, 1), (4, 1))
                for grid in (SINGLETON, *grids):
                    with self.subTest(record_first=record_first, flags=flags, grid=grid):
                        run = build.run(grid, timeout=60)
                        self.assertEqual(run.rc, 0, run.stderr[-2000:])
                        snaps = run.snapshots()
                        reference = snaps if reference is None else reference
                        self.assertEqual(snaps["initial/a.json"]["d"], [10.0 + i for i in range(8)])
                        self.assertEqual(snaps["a.json"]["d"], [10.0 + i for i in range(8)])
                        self.assertEqual(snaps["initial/a.json"]["nc"], 5.0)
                        self.assertEqual(snaps["initial/b.json"]["d"], [0.0] * 6)
                        self.assertEqual(snaps["b.json"]["d"], [1.5] * 6)
                        self.assertEqual(snaps["b.json"]["nc"], 2.0)
                        self.assertEqual(snaps, reference)
                        self.assertEqual(build.verdict(run), {"t_a": "pass", "t_b": "pass"})

    def test_an_init_procedure_builds_in_either_entry_order(self) -> None:
        """Issue #613: an `init` binding a procedure is planned in each entry, so each entry
        renders its own copy under its own name; before the fix the two copies were both
        `driver_rhs_1` and the runner did not compile. `r` (`init`'s record) is driver-written in
        every case and `q` stays file-backed in case `a`: the serial driver, the singleton and
        three grids, `checked` flags."""
        for record_first in (False, True):
            ir = lst_init_procedure_ir(record_first)
            self.assertEqual(pe.drive_violations(ir, kind="component"), [])
            builds = ((self._build(ir, flags="checked", harness="harness_fortran_cpu"),
                       (SINGLETON,)),
                      (self._build(ir, flags="checked"), (SINGLETON, (2, 1), (4, 1), (2, 2))))
            for build, grids in builds:
                for grid in grids:
                    with self.subTest(record_first=record_first, grid=grid):
                        run = build.run(grid, timeout=60)
                        self.assertEqual(run.rc, 0, run.stderr[-2000:])
                        snaps = run.snapshots()
                        self.assertEqual(snaps["initial/a.json"]["q"], [1.0 + i for i in range(8)])
                        self.assertEqual(snaps["initial/a.json"]["r"], [3.0] * 8)
                        self.assertEqual(snaps["b.json"]["q"], [3.0] * 6)
                        self.assertEqual(set(build.verdict(run).values()), {"pass"})

    def test_seven_procedures_render_a_wrapped_public_statement(self) -> None:
        """Issue #613: the procedure module's `public` statement is continued over lines, so
        seven host-rendered procedures render under the linter's column limit (one line of 108
        columns was refused before), build on the serial driver and pass."""
        ir = many_procedures_ir(7)
        self.assertEqual(pe.drive_violations(ir, kind="component"), [])
        text = f_runner.render_runner(ir, "fx_lst", "harness_fortran_cpu", target=CPU,
            harness_provides=provides_for("harness_fortran_cpu"))
        self.assertLess(max(len(line) for line in text.splitlines()), 100)
        build = self._build(ir, flags="checked", harness="harness_fortran_cpu")
        run = build.run(SINGLETON, timeout=60)
        self.assertEqual(run.rc, 0, run.stderr[-2000:])
        self.assertEqual(set(build.verdict(run).values()), {"pass"})
        self.assertEqual(len(build.verdict(run)), 7)

    @staticmethod
    def _rank3_exchange_model(layout: str) -> str:
        """Model (2) with its ghost-extended temporary carried as one level of a rank-3 work
        array, exchanged whole by the harness's `exchange_halo_r3` (issue #713): `levels first`
        holds `w(2, 0:nx + 1, 0:ny + 1)` (the partitioned axes at positions 2 and 3, SCALE's
        `(KA, IA, JA)`), `levels last` `w(0:nx + 1, 0:ny + 1, 2)` (positions 1 and 2). The
        second level is twice the first and the step reads `(w1 + w2 / 2) / 2`, so a level the
        exchange leaves wrong shows; the stencil reads one corner, so the second exchange must
        carry the ghosts the first one filled."""
        H = MPI_HARNESS
        base = (MPI_DATA / "fx_prob_model.f90").read_text()
        lv = {"levels first": ("2, ", "", "{k}, :, :", 2, 3),
              "levels last": ("", ", 2", ":, :, {k}", 1, 2)}[layout]
        pre, post, sect, ax1, ax2 = lv
        w1, w2 = sect.format(k=1), sect.format(k=2)
        edits = (
            (f"  use {H}_model, only: {H}__exchange_halo_r2\n",
             f"  use {H}_model, only: {H}__exchange_halo_r3\n"),
            ("    real(dp) :: he(0:nx + 1, 0:ny + 1)\n",
             ("    real(dp) :: he(0:nx + 1, 0:ny + 1)\n"
              f"    real(dp) :: w({pre}0:nx + 1, 0:ny + 1{post})\n")),
            ((f"    call {H}__exchange_halo_r2(he, 1, 1, 1, .true.)\n"
              f"    call {H}__exchange_halo_r2(he, 2, 2, 1, .false.)\n"),
             (f"    w({w1}) = he\n    w({w2}) = 2.0_dp * he\n"
              f"    call {H}__exchange_halo_r3(w, {ax1}, 1, 1, .true.)\n"
              f"    call {H}__exchange_halo_r3(w, {ax2}, 2, 1, .false.)\n"
              f"    he = 0.5_dp * (w({w1}) + 0.5_dp * w({w2}))\n")),
            ("          + 0.5_dp * he(i, j + 1) - 4.5_dp * he(i, j))\n",
             ("          + 0.5_dp * he(i, j + 1) + 0.25_dp * he(i - 1, j - 1) "
              "- 4.75_dp * he(i, j))\n")))
        for old, new in edits:
            assert base.count(old) == 1, old
            base = base.replace(old, new)
        return base

    #: Seeded defects of the fixture harness's rank-3 exchange, each an edit inside that
    #: subroutine alone: (label, old, new, what the singleton does under it — `stops` (a
    #: non-zero exit), `differs` (rc 0, other captures) or `kept` (the unedited harness's
    #: captures)). A `kept` defect is one only a grid of several ranks can see, and its row
    #: requires that grid, so the seed observes the exchange between ranks.
    _R3_HARNESS_DEFECTS: tuple[tuple[str, str, str, str], ...] = (
        ("the owned count read along the wrong axis (stops the run)",
         "    nloc = size(a, axis) - 2 * ng\n",
         "    nloc = size(a, 1 + mod(axis, 3)) - 2 * ng\n", "stops"),
        ("the unpartitioned axis carried in reverse",
         "      sbuf = reshape(a(:, nloc + 1:nloc + ng, :), [cnt])\n",
         "      sbuf = reshape(a(size(a, 1):1:-1, nloc + 1:nloc + ng, :), [cnt])\n", "differs"),
        ("the wrong grid dimension", "    call line_neighbours(dim, periodic, left, right)\n",
         "    call line_neighbours(3 - dim, periodic, left, right)\n", "kept"),
        ("the trailing ghosts one cell off",
         "      a(:, ng + nloc + 1:nloc + 2 * ng, :) = reshape(rbuf, s)\n",
         "      a(:, nloc + ng:nloc + 2 * ng - 1, :) = reshape(rbuf, s)\n", "differs"),
        # The second exchange sends the first one's lower ghost column as zeros: the corner a
        # stencil reads across a block edge along y, and nothing else.
        ("the second exchange does not carry the first's ghosts",
         "      sbuf = reshape(a(:, :, nloc + 1:nloc + ng), [cnt])\n",
         ("      sbuf = reshape(a(:, :, nloc + 1:nloc + ng), [cnt])\n"
          "      sbuf(1:size(a, 1)) = 0.0_dp\n"), "kept"),
    )

    def test_a_rank_3_work_array_exchanged_whole_equals_its_singleton_in_both_layouts(
            self) -> None:
        """Issue #713: model (2) with a rank-3 work array exchanged by `exchange_halo_r3` along
        both grid dimensions, the partitioned axes at positions 2 and 3 and at 1 and 2, writes
        the singleton's captures. The levels-first layout covers the sweep; levels-last
        exercises the two-axis partition and the unequal Y cut that replicates ny4."""
        cases = ["ny4", "ny8"]
        for layout in ("levels first", "levels last"):
            with self.subTest(layout=layout):
                build = self._build(prob_ir(), model=self._rank3_exchange_model(layout))
                single = build.run(SINGLETON, cases=cases)
                self.assertEqual(single.rc, 0, single.stderr[-1000:])
                reference = single.snapshots()
                self.assertTrue(reference)
                grids = MPI_GRIDS if layout == "levels first" else ((2, 2), (1, 3))
                self.assertIsNone(self._first_disagreement(build, reference, grids, cases=cases))

    def test_each_seeded_defect_of_the_rank_3_exchange_fails_a_grid(self) -> None:
        """Issue #713: each seeded defect of the fixture harness's `exchange_halo_r3` (the table
        above) makes some shape of the sweep differ from the unedited harness's singleton under
        the `levels first` model, in the way the table states for the singleton: the owned count
        read along the wrong axis stops it; the reversed axis and the trailing ghosts one cell
        off change its captures; the wrong grid dimension and the uncarried corner leave them as
        they were, where nothing crosses a rank, and a grid of several ranks sees them."""
        H = MPI_HARNESS
        harness = (MPI_DATA / f"{H}_model.f90").read_text()
        start = harness.index(f"  subroutine {H}__exchange_halo_r3(")
        end = harness.index(f"  end subroutine {H}__exchange_halo_r3\n")
        body = harness[start:end]
        model = self._rank3_exchange_model("levels first")
        cases = ["ny4", "ny8"]
        good = self._build(prob_ir(), model=model).run(SINGLETON, cases=cases)
        self.assertEqual(good.rc, 0, good.stderr[-1000:])
        reference = good.snapshots()
        for label, old, new, singleton in self._R3_HARNESS_DEFECTS:
            with self.subTest(defect=label):
                self.assertEqual(body.count(old), 1, old)
                seeded = harness[:start] + body.replace(old, new) + harness[end:]
                build = self._build(prob_ir(), model=model, harness_text=seeded)
                single = build.run(SINGLETON, cases=cases)
                if singleton == "stops":
                    self.assertNotEqual(single.rc, 0)
                    continue
                self.assertEqual(single.rc, 0, single.stderr[-1000:])
                if singleton == "differs":
                    self.assertNotEqual(single.snapshots(), reference)
                    continue
                self.assertEqual(singleton, "kept")
                self.assertEqual(single.snapshots(), reference)
                self.assertIsNotNone(self._first_disagreement(
                    build, reference, cases=cases, timeout=30))

    def test_a_whole_field_mean_divides_by_the_reduced_count_of_the_cells_it_summed(self) -> None:
        """Every cell is held by the same number of ranks on every shape the driver runs (a
        replicated case: all of them; a node with fewer axes than the grid has dimensions: all
        along the other dimension; a distributed one: one), so model (2)'s `__init` taking `dt`
        from the field's mean — `__reduce_sum` of its block's sum over `__reduce_sum_int` of its
        block's cell count — writes the singleton's `dt` across the full sweep. The total
        (the mean times the global count from `derived`) repeats the partitioned and replicated
        cases. The one-axis mean (axis `x` alone) also exercises partial replication along Y.
        Dividing the reduced sum by the global count instead — the un-normalised sum — writes
        it `p` times too large where `p` ranks hold each cell, and agrees on the singleton and
        on the grids that distribute both axes. The scalar agreement check (B8) is silent on it:
        a reduced value is equal across the ranks."""
        H = MPI_HARNESS
        base = (MPI_DATA / "fx_prob_model.f90").read_text()
        edits = (
            (f"  use {H}_model, only: {H}__exchange_halo_r2\n",
             f"  use {H}_model, only: {H}__exchange_halo_r2, &\n"
             f"    {H}__reduce_sum, {H}__reduce_sum_int\n"),
            # The collectives are reached on every rank: no return before them.
            ("    n_cells = 0\n    if (.not. ok) return\n", "    n_cells = 0\n"))
        for old, _new in edits:
            self.assertEqual(base.count(old), 1, old)
        mean = (f"({H}__reduce_sum(sum(h)) &\n"
                f"      / real({H}__reduce_sum_int(nx * ny), dp))")
        dt_lines = {
            "mean": f"    dt = 1.0e-3_dp * {mean}\n",
            "total": f"    dt = 1.0e-5_dp * real(nx_g * ny_g, dp) * {mean}\n",
            "unnormalised": f"    dt = 1.0e-3_dp * {H}__reduce_sum(sum(h)) &\n"
                            "      / real(nx_g * ny_g, dp)\n"}
        dt_old = "    dt = 0.8_dp / real(nx_g + ny_g, dp)\n"
        self.assertEqual(base.count(dt_old), 1)
        one_axis = prob_ir()
        one_axis["drive"]["distribute"]["axes"] = one_axis["drive"]["distribute"]["axes"][:1]
        for call in ("init", "step"):
            one_axis["drive"][call]["arguments"]["j0"] = 1
        exchange_y = f"    call {H}__exchange_halo_r2(he, 2, 2, 1, .false.)\n"
        self.assertEqual(base.count(exchange_y), 1)
        cases = ["ny4", "ny8"]
        # (variant, axes, the expected dt ratio to the singleton per grid and case).
        unit = {g: (1.0, 1.0) for g in MPI_GRIDS}
        rows = (
            ("mean", 2, unit),
            ("total", 2, {g: unit[g] for g in ((2, 2), (1, 4))}),
            ("mean", 1, {g: unit[g] for g in ((4, 1), (2, 2), (1, 4))}),
            ("unnormalised", 2, {(1, 4): (4.0, 1.0), (1, 3): (3.0, 1.0), (2, 2): (1.0, 1.0)}),
            ("unnormalised", 1, {(1, 4): (4.0, 4.0), (2, 2): (2.0, 2.0), (4, 1): (1.0, 1.0)}))
        for variant, n_axes, expected in rows:
            with self.subTest(variant=variant, axes=n_axes):
                model = base
                for old, new in (*edits, (dt_old, dt_lines[variant])):
                    model = model.replace(old, new)
                ir = prob_ir() if n_axes == 2 else one_axis
                if n_axes == 1:
                    model = model.replace(exchange_y, "")
                build = self._build(ir, model=model)
                single = build.run(SINGLETON, cases=cases)
                self.assertEqual(single.rc, 0, single.stderr[-1000:])
                ref = single.snapshots()
                for grid, ratios in expected.items():
                    run = build.run(grid, cases=cases, timeout=60)
                    self.assertEqual(run.rc, 0, (grid, run.stderr[-1000:]))
                    got = run.snapshots()
                    for cid, ratio in zip(cases, ratios):
                        dt = got[f"initial/{cid}.json"]["dt"]
                        self.assertAlmostEqual(dt / ref[f"initial/{cid}.json"]["dt"], ratio,
                                               places=12, msg=(grid, cid))
                        if ratio == 1.0:
                            np.testing.assert_allclose(
                                np.asarray(got[f"{cid}.json"]["h"], float),
                                np.asarray(ref[f"{cid}.json"]["h"], float), rtol=1e-12)

    def test_a_committed_nan_on_another_rank_reaches_the_series_on_every_grid(self) -> None:
        """B9: model (2) committing a NaN at the global last cell after its first step, and
        clearing it at the next, writes it into no history sample (`every` 2) and into the
        series' first entry: on the singleton, whose block is the whole field, and on every grid
        of the sweep, where a distributed case holds the cell on the last rank's block and only
        the non-finite flag summed over the ranks carries it to rank 0's entry (`minval` skips a
        NaN). The loader refuses the series on each, as it does the serial driver's."""
        ir = prob_ir()
        model = (MPI_DATA / "fx_prob_model.f90").read_text()
        for old, new in (
                ("  use harness_fortran_cpu_mpi_model,",
                 "  use, intrinsic :: ieee_arithmetic, only: ieee_value, ieee_quiet_nan, "
                 "ieee_is_nan\n  use harness_fortran_cpu_mpi_model,"),
                ("    he = 0.0_dp\n    he(1:nx, 1:ny) = h\n",
                 "    he = 0.0_dp\n    if (ieee_is_nan(h(nx, ny))) h(nx, ny) = 10.0_dp\n"
                 "    he(1:nx, 1:ny) = h\n"),
                ("          + 0.5_dp * he(i, j + 1) - 4.5_dp * he(i, j))\n      end do\n"
                 "    end do\n",
                 "          + 0.5_dp * he(i, j + 1) - 4.5_dp * he(i, j))\n      end do\n"
                 "    end do\n    if (stepno == 0 .and. i0 + nx - 1 == nx_g .and. "
                 "j0 + ny - 1 == ny_g) h(nx, ny) = ieee_value(1.0_dp, ieee_quiet_nan)\n")):
            self.assertEqual(model.count(old), 1, old)
            model = model.replace(old, new)
        build = self._build(ir, model=model)
        for grid in (SINGLETON, *MPI_GRIDS):
            with self.subTest(grid=grid):
                run = build.run(grid, cases=["ny4", "ny8"], timeout=60)
                self.assertEqual(run.rc, 0, run.stderr[-1000:])
                snaps = run.snapshots()
                for cid in ("ny4", "ny8"):
                    series = run.series(cid)
                    for name in ("h_min", "h_max"):
                        column = np.asarray(series[name], float)
                        self.assertTrue(np.isnan(column[0]), (cid, name))
                        self.assertTrue(np.isfinite(column[1:]).all(), (cid, name))
                    for key in (f"initial/{cid}.json", f"{cid}.json",
                                *(f"history/{cid}__{n}.json" for n in (2, 4, 6))):
                        self.assertTrue(np.isfinite(np.asarray(snaps[key]["h"], float)).all(),
                                        key)
                    with self.assertRaises(pe.PrimaryEvidenceError):
                        pe._load_series(pe._Captures.of(run.dir, "json"), cid)

    def test_the_interior_upper_face_is_in_no_record(self) -> None:
        """B10's documented limit: each shared face is taken from the right neighbour's first
        position, so an interior block's upper face is in no record. Model (1) wrong at its LAST
        local face (a one-sided formula there, which the domain's last face takes on the
        singleton too) agrees with the singleton on every grid; the same defect at the FIRST
        local face disagrees. A gather that closed the limit would change this pinned fact."""
        ir = recon_ir()
        model = (MPI_DATA / "fx_recon_model.f90").read_text()
        correct = ("        u_l(i, j) = u_in(i + ng - 1, j + ng) &\n"
                   "          + 0.3_dp * (u_in(i + ng - 1, j + ng) - u_in(i + ng - 2, j + ng))\n")
        self.assertEqual(model.count(correct), 1)
        for face, agrees in (("nx + 1", True), ("1", False)):
            with self.subTest(face=face):
                wrong = correct + f"        if (i == {face}) u_l(i, j) = u_in(i + ng - 1, j + ng)\n"
                build = self._build(ir, model=model.replace(correct, wrong))
                single = build.run(SINGLETON)
                self.assertEqual(single.rc, 0, single.stderr[-1000:])
                found = self._first_disagreement(build, single.snapshots())
                self.assertEqual(found is None, agrees, found)


class DistributedDriverRenderTest(unittest.TestCase):
    """The distributed driver's rendering and fixture gates, which need no launcher or compiler
    (split from `DistributedDriverEndToEndTest`, which is in the `e2e` tier)."""

    def test_the_fixture_irs_pass_gates_n_and_o_and_the_harness_pin(self) -> None:
        """Each fixture IR is one `TestContract.static` admits (gates (a)-(n), and gate (o) against its
        `tests.md` line), and the fixture harness publishes what the renderer pins against the
        real `harness_fortran_cpu_mpi@0.4.0` §5.1 (plan B §8 (k))."""
        from tools.validate_pipeline_semantics import _distribute_line_violations
        spec = (SAMPLE_ROOT / "spec/infrastructure/infra/harness/harness_fortran_cpu_mpi/"
                       "controlled_spec.md").read_text()
        block = yaml.safe_load(spec.split("### 5.1", 1)[1].split("```yaml", 1)[1].split("```", 1)[0])
        signatures = [{"symbol": t["name"], "signature": t} for t in block["types"]] + [
            {"symbol": p["name"], "signature": p} for p in block["procedures"]]
        source = (MPI_DATA / f"{MPI_HARNESS}_model.f90").read_text()
        for sid, builder in MPI_FIXTURES.items():
            with self.subTest(sid=sid):
                ir = builder()
                kind = ir["meta"]["spec_kind"]
                self.assertEqual(pe.drive_violations(ir, kind=kind), [])
                self.assertEqual(_distribute_line_violations(
                    MPI_DATA / f"{sid}.tests.md", ir, kind=kind), [])
                f_runner.assert_harness_pin(ir, sid, MPI_HARNESS, signatures, source,
                    harness_provides=provides_for(MPI_HARNESS))

    def test_a_one_cell_block_under_a_two_cell_ghost_is_distributed(self) -> None:
        """B6's threshold has no `ghost` term: model (1)'s 6x4 case with `ng = 2` is distributed
        under `(1, 4)`, one cell per block along y. That it then agrees with the singleton (the
        margin is sliced from the global array) is `test_agree_fx_recon_checked`'s: it runs every
        case of model (1), `c6x4` among them, on `(1, 4)` under the checked
        flags, against the singleton. This row built and ran that again; it keeps the half no
        agreement row asserts, that the case IS distributed there, and that the agreement rows
        do run that grid (the case's presence is the `next` below)."""
        ir = recon_ir()
        case = next(c for c in ir["case"]["test_case_set"] if c["case_id"] == "c6x4")
        self.assertTrue(runner_ir.distribute_plan(ir, case, (1, 4)))
        self.assertIn((1, 4), CHECKED_GRIDS)

    def test_the_rendered_table_lists_each_grid_once_and_no_wider_than_the_dry_render(self) -> None:
        target = _mpi_target()
        target["execution"]["sweep"]["grids"] = [[2, 2], [4, 1], [1, 1], [4, 1]]
        self.assertEqual(runner_ir.distribute_grids(target), ((2, 2), (4, 1), (1, 1)))
        text = f_runner.render_runner(recon_ir(), "fx_recon", MPI_HARNESS, target=target,
            harness_provides=provides_for(MPI_HARNESS))
        self.assertEqual(text.count("if (p1 == 4 .and. p2 == 1) grid_known = .true."), 1)
        dry = f_runner.render_runner(recon_ir(), "fx_recon", MPI_HARNESS,
                                     target=f_runner._DRY_RUN_TARGET,
                                         harness_provides=provides_for(MPI_HARNESS))
        self.assertIn("if (p1 == 1 .and. p2 == 1) grid_known = .true.", dry)
        self.assertNotIn("p1 == 2", dry)
        width = max(len(line) for line in dry.splitlines())
        self.assertLessEqual(max(len(line) for line in _mpi_runner_text("fx_recon")
                                 .splitlines()), width)

    def test_the_public_statement_wraps_past_88_characters_and_not_at_88(self) -> None:
        """Issue #613 review round 2: the renderer continues the procedure module's `public ::`
        statement once it is longer than 88 characters (the whole statement, not the export
        list). The two probes straddle that width: `n` procedures whose dummy is `width` long
        make a statement of `n * (width + 11) + 8` characters, 88 for two procedures of dummy
        width 29 (one line) and 89 for three of width 16 (continued). A width other than 88
        moves one of them."""
        for n, width, expected in ((2, 29, 88), (3, 16, 89)):
            with self.subTest(statement=expected):
                ir = many_procedures_ir(n)
                dummy = "r" * width
                for sig in ir["public_api"]["signatures"]:
                    sig["signature"]["args"] = [{**arg, "name": dummy} if arg["name"] == "rhs"
                                                else arg for arg in sig["signature"]["args"]]
                for entry in ir["drive"]["step"]:
                    entry["arguments"][dummy] = entry["arguments"].pop("rhs")
                self.assertEqual(pe.drive_violations(ir, kind="component"), [])
                lines = f_runner.render_runner(
                    ir, "fx_lst", "harness_fortran_cpu", target=CPU,
                        harness_provides=provides_for("harness_fortran_cpu")).splitlines()
                first = next(i for i, line in enumerate(lines)
                             if line.startswith("  public :: driver_"))
                end = first
                while lines[end].endswith(" &"):
                    end += 1
                statement = " ".join(line.strip().removesuffix(" &")
                                     for line in lines[first:end + 1])
                self.assertEqual(len(statement), expected, statement)
                self.assertEqual(end - first + 1, 1 if expected <= 88 else 2,
                                 lines[first:end + 1])



class CompileCacheTest(unittest.TestCase):
    """`_compile_cached` hands back an earlier compile's outputs only for the same command line
    over the same input bytes. The "compiler" concatenates its inputs into its output and counts
    its runs in the parent directory, so a stale hit shows as the old bytes and a hit as no run."""

    CMD = ["sh", "-c", "cat a.src a.h > a.o; echo x >> ../runs"]

    def _compile(self, root: Path, name: str, text: str, header: str) -> tuple[str, int]:
        cwd = root / name
        cwd.mkdir()
        (cwd / "a.src").write_text(text)
        (cwd / "a.h").write_text(header)
        _compile_cached(self.CMD, cwd)
        return (cwd / "a.o").read_text(), len((root / "runs").read_text().split())

    def test_a_changed_input_compiles_and_the_same_input_reuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(self._compile(root, "a", "one\n", "h\n"), ("one\nh\n", 1))
            # an edited source and an edited header each miss and compile
            self.assertEqual(self._compile(root, "b", "two\n", "h\n"), ("two\nh\n", 2))
            self.assertEqual(self._compile(root, "c", "one\n", "g\n"), ("one\ng\n", 3))
            # the first one's bytes again, in a fresh directory: copied in, nothing run
            self.assertEqual(self._compile(root, "d", "one\n", "h\n"), ("one\nh\n", 3))

    def test_a_file_the_command_does_not_name_is_in_the_key(self) -> None:
        """No caller lists inputs, so a file a compile reads without naming it (an included
        header, a `.mod`) misses when it changes: here the command names no file. One file
        of each kind a build here leaves or reads, so no suffix can be dropped from the key."""
        for suffix in (".h", ".cuh", ".mod", ".o", ".f90", ".cu", ""):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name, header in (("a", "h\n"), ("b", "g\n")):
                    cwd = root / name
                    cwd.mkdir()
                    (cwd / "a.src").write_text("one\n")
                    (cwd / f"dep{suffix}").write_text(header)
                    _compile_cached(["sh", "-c", "cat * > ../out; mv ../out a.out"], cwd)
                    # `a.src` sorts before `dep*`
                    self.assertEqual((cwd / "a.out").read_text(), "one\n" + header, name)

    def test_a_file_s_name_is_in_the_key(self) -> None:
        """The same bytes under another name are another input: a command reading `b.h` must
        not be handed what it produced where the same bytes were called `c.h`."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, expected in (("b", "y\n"), ("c", "none\n")):
                cwd = root / name
                cwd.mkdir()
                (cwd / "a.src").write_text("x\n")
                (cwd / f"{name}.h").write_text("y\n")
                _compile_cached(["sh", "-c", "cat b.h > a.o 2>/dev/null || echo none > a.o"],
                                cwd)
                self.assertEqual((cwd / "a.o").read_text(), expected, name)

    def test_the_same_inputs_under_another_command_compile(self) -> None:
        """The MPI harness is one source under the release flags and the `checked` ones: a key
        without the command line would hand a `checked` row the release object."""
        with tempfile.TemporaryDirectory() as tmp:
            # one directory per flag set, holding the same bytes: only the command differs (in
            # one directory the first run's `a.o` would be in the second run's key)
            for flag in ("release", "checked"):
                cwd = Path(tmp) / flag
                cwd.mkdir()
                (cwd / "a.src").write_text("one\n")
                _compile_cached(["sh", "-c", f"cat a.src > a.o; echo {flag} >> a.o"], cwd)
                self.assertEqual((cwd / "a.o").read_text(), f"one\n{flag}\n")

    def test_an_output_already_in_the_directory_is_still_cached(self) -> None:
        """An entry holds what the compile wrote, including a file it overwrote: a miss where
        `a.o` already exists must not leave an empty entry for the next hit to copy nothing
        from."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first, second = root / "first", root / "second"
            for d in (first, second):
                d.mkdir()
                (d / "a.src").write_text("one\n")
            (first / "a.o").write_text("stale\n")
            (second / "a.o").write_text("stale\n")
            for d in (first, second):
                _compile_cached(["sh", "-c", "cp a.src a.o # overwrite"], d)
                self.assertEqual((d / "a.o").read_text(), "one\n", d.name)

    def test_a_failing_compile_raises_and_is_not_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            (cwd / "a.src").write_text("x")
            for _ in range(2):   # the second call runs (and fails) again rather than hitting
                with self.assertRaises(AssertionError):
                    _compile_cached(["sh", "-c", "touch a.o; exit 1"], cwd)


def _mpi_runner_text(sid: str) -> str:
    return f_runner.render_runner(MPI_FIXTURES[sid](), sid, MPI_HARNESS, target=_mpi_target(),
        harness_provides=provides_for(MPI_HARNESS))


#: Plan B §5's seeded driver defects: (fixture, label, rendered text, its replacement).
_DRIVER_DEFECTS: tuple[tuple[str, str, str, str], ...] = (
    ("fx_prob", "the result is not reduced over the ranks",
     "      lg_step_ok = nok == nranks\n", ""),
    ("fx_recon", "the face gather leaves out the shared face",
     "        1, 1, dfe1, dlo1, &\n        2, 1, dnl2, dlo2, g_r2)",
     "        1, 1, dnl1, dlo1, &\n        2, 1, dnl2, dlo2, g_r2)"),
    ("fx_loop", "the fold of a written cell array is not reduced",
     "      x_min = harness_fortran_cpu_mpi__reduce_min(minval(arr))\n"
     "      x_max = harness_fortran_cpu_mpi__reduce_max(maxval(arr))\n"
     "    end if\n  end subroutine dfold_r3",
     "      x_min = minval(arr)\n      x_max = maxval(arr)\n"
     "    end if\n  end subroutine dfold_r3"),
    ("fx_loop", "one dummy's local extent is not rewritten",
     "      h3 = dhi2 - dlo2 + 1\n", ""),
    ("fx_loop", "the ghost slice is off by ng",
     "      st_ug = gl_ug(dlo1:dhi1 + 2 * h4)", "      st_ug = gl_ug(dlo1 + h4:dhi1 + 3 * h4)"),
    ("fx_prob", "block.<axis>.first is off by one",
     "    call fx_prob__init( &\n      h1, &\n      h2, &\n      h3, &\n      h4, &\n      dlo1, &",
     "    call fx_prob__init( &\n      h1, &\n      h2, &\n      h3, &\n      h4, &\n"
     "      dlo1 + 1, &"),
    ("fx_wit", "a table row is flipped",
     "    else if (p1 == 2 .and. p2 == 1) then\n      select case (cid)\n      case ('c6')\n"
     "        replicated = .false.",
     "    else if (p1 == 2 .and. p2 == 1) then\n      select case (cid)\n      case ('c6')\n"
     "        replicated = .true."),
    ("fx_loop", "the null axis's offset is wrong in a gather",
     "        call harness_fortran_cpu_mpi__gather_r3(st_u, &\n          2, 1, dnl1, dlo1, &",
     "        call harness_fortran_cpu_mpi__gather_r3(st_u, &\n          1, 1, dnl1, dlo1, &"),
    ("fx_loop", "a derived slice has its axes swapped",
     "h5 = h5g(dlo1:dhi1, dlo2:dhi2)", "h5 = h5g(dlo2:dhi2, dlo1:dhi1)"),
    ("fx_loop", "the record gather is dropped",
     "      if (replicated) then\n        if (rank == 0) call harness_fortran_cpu_mpi__capture_array_r3("
     "group, &\n          'stage_q1', &\n          st_stage_q1)",
     "      if (.true.) then\n        if (rank == 0) call harness_fortran_cpu_mpi__capture_array_r3("
     "group, &\n          'stage_q1', &\n          st_stage_q1)"),
)

#: The seeded kernel defects: (fixture, label, the model edits, cases, grids). Each fails a
#: shape of `MPI_GRIDS` and passes the singleton.
_KERNEL_DEFECTS: tuple[tuple[str, str, tuple[tuple[str, str], ...], list[str],
                             tuple[tuple[int, int], ...]], ...] = (
    ("fx_prob", "a problem that copies its own edges instead of exchanging", (
        ("    call harness_fortran_cpu_mpi__exchange_halo_r2(he, 1, 1, 1, .true.)\n"
         "    call harness_fortran_cpu_mpi__exchange_halo_r2(he, 2, 2, 1, .false.)\n",
         "    he(0, :) = he(nx, :)\n    he(nx + 1, :) = he(1, :)\n"),), ["ny8"], ((2, 2),)),
    ("fx_prob", "a refusal before the exchange on one rank (a hang)", (
        ("    he = 0.0_dp\n",
         "    he = 0.0_dp\n    if (stepno == refuse_at .and. i0 + nx - 1 == nx_g .and. "
         "j0 + ny - 1 == ny_g) then\n      ok = .false.\n      return\n    end if\n"),),
     ["ny8r"], ((2, 2),)),
    ("fx_prob", "a wall decided by the grid coordinate", (
        ("  use harness_fortran_cpu_mpi_model, only: harness_fortran_cpu_mpi__exchange_halo_r2\n",
         "  use harness_fortran_cpu_mpi_model, only: harness_fortran_cpu_mpi__exchange_halo_r2, &\n"
         "    harness_fortran_cpu_mpi__grid_coord, harness_fortran_cpu_mpi__grid_dims\n"),
        ("    integer :: i, j\n    he = 0.0_dp\n",
         "    integer :: i, j, c1, c2, p1, p2\n    he = 0.0_dp\n"),
        ("    if (j0 == 1) he(:, 0) = he(:, 1)\n"
         "    if (j0 + ny - 1 == ny_g) he(:, ny + 1) = he(:, ny)\n",
         "    call harness_fortran_cpu_mpi__grid_coord(c1, c2)\n"
         "    call harness_fortran_cpu_mpi__grid_dims(p1, p2)\n"
         "    if (c2 == 0) he(:, 0) = he(:, 1)\n"
         "    if (c2 == p2 - 1) he(:, ny + 1) = he(:, ny)\n")), ["ny4"], ((1, 4),)),
    ("fx_recon", "a component guard against a global count passed in by hand", (
        ("    ok = nx >= 1 .and. ny >= 1", "    ok = nx >= 6 .and. ny >= 1"),),
     ["c6x4"], ((2, 2),)),
)



def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def _add_defect_rows() -> None:
    """One test method per fixture and flag set, and per seeded defect, so the suite's workers run
    them side by side: the release build covers every grid and the checked build repeats the
    partition and replication cases (issue #589 PR-1b: what the rendered driver reads
    across an `intent(out)` call depends on them)."""
    for sid in MPI_FIXTURES:
        for flags in ("release", "checked"):
            setattr(DistributedDriverEndToEndTest, f"test_agree_{sid}_{flags}",
                    lambda self, a=(sid, flags): self._agree_on_grids(*a))
    for sid, label, old, new in _DRIVER_DEFECTS:
        setattr(DistributedDriverEndToEndTest, f"test_driver_defect_{_slug(label)}",
                lambda self, a=(sid, label, old, new): self._driver_defect_fails_a_grid(*a))
    for sid, label, edits, cases, grids in _KERNEL_DEFECTS:
        setattr(DistributedDriverEndToEndTest, f"test_kernel_defect_{_slug(label)}",
                lambda self, a=(sid, label, edits, cases, grids):
                self._kernel_defect_fails_a_grid(*a))


@pytest.mark.e2e
class RenamedHarnessEndToEndTest(unittest.TestCase):
    """Issue #690: the framework holds no harness name. Each sample harness's hand model, copied
    under another id by text substitution, is driven by the runner rendered for that id under
    the capability set the sample's target implies; it builds, runs, and every capture equals the
    run under the sample's own id. One row per hand model whose toolchain is present."""

    OTHER = "harness_sample_cpu"

    @staticmethod
    def _captures(snap_dir: Path) -> dict[str, bytes]:
        return {str(f.relative_to(snap_dir)): f.read_bytes()
                for f in sorted(snap_dir.rglob("*")) if f.is_file()}

    def test_the_single_process_json_harness_under_another_id(self) -> None:
        ir = loop_ir(0)
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            sample = run_fortran(Path(a), copy.deepcopy(ir))
            other = run_fortran(Path(b), copy.deepcopy(ir), rename=self.OTHER)
            self.assertEqual(other.proc.returncode, 0, other.proc.stderr[-2000:])
            self.assertIn(f"use {self.OTHER}_model", (Path(b) / "runner.f90").read_text())
            self.assertNotIn(FORTRAN_HARNESS["json"], (Path(b) / "runner.f90").read_text())
            got = self._captures(other.snapshots)
            self.assertTrue(got)
            self.assertEqual(got, self._captures(sample.snapshots))

    def test_the_netcdf_harness_under_another_id(self) -> None:
        ir = loop_ir(0)
        cases = [c["case_id"] for c in ir["case"]["test_case_set"]]
        seen = []
        for rename in (None, "harness_sample_cpu_netcdf"):
            with tempfile.TemporaryDirectory() as tmp:
                run = run_fortran(Path(tmp), copy.deepcopy(ir), output_format="netcdf",
                                  rename=rename)
                self.assertEqual(run.proc.returncode, 0, run.proc.stderr[-2000:])
                seen.append((every_record_or_why("netcdf", run.snapshots, cases),
                             pe.evaluate_primary_predicates(ir, Path(tmp) / "run",
                                                            output_format="netcdf")))
        self.assertTrue(seen[0][0])
        self.assertEqual(seen[1][1], seen[0][1])
        self.assertEqual(set(seen[1][0]), set(seen[0][0]))
        for key, doc in seen[0][0].items():
            got = seen[1][0][key]
            if isinstance(doc, tuple):
                self.assertEqual(got, doc, key)
                continue
            self.assertEqual(set(got), set(doc), key)
            for member, value in doc.items():
                np.testing.assert_array_equal(np.asarray(got[member]), np.asarray(value),
                                              err_msg=str(key))

    @skip_probes.skip_unless_installed("cuda_compiler_driver")
    def test_the_device_harness_under_another_id(self) -> None:
        ir = loop_ir(0)
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            sample = run_cpp(Path(a), copy.deepcopy(ir))
            other = run_cpp(Path(b), copy.deepcopy(ir), rename="harness_sample_gpu")
            self.assertEqual(other.proc.returncode, 0, other.proc.stderr[-2000:])
            got = self._captures(other.snapshots)
            self.assertTrue(got)
            self.assertEqual(got, self._captures(sample.snapshots))

    def test_the_distributed_harness_under_another_id(self) -> None:
        from tools.tests.test_parallel_mpi import _require_mpi_pair
        _require_mpi_pair()
        ir = MPI_FIXTURES["fx_loop"]()
        flags = _mpi_flag_sets()["release"]
        with tempfile.TemporaryDirectory() as tmp:
            sample = MpiBuild(Path(tmp) / "a", copy.deepcopy(ir), flags=flags)
            other = MpiBuild(Path(tmp) / "b", copy.deepcopy(ir), flags=flags,
                             rename="harness_sample_cpu_mpi")
            self.assertIn("use harness_sample_cpu_mpi_model", other.runner)
            for grid in (SINGLETON, (2, 2)):
                with self.subTest(grid=grid):
                    want, got = sample.run(grid, timeout=60), other.run(grid, timeout=60)
                    self.assertEqual(got.rc, 0, got.stderr[-2000:])
                    self.assertTrue(got.snapshots())
                    self.assertEqual(got.snapshots(), want.snapshots())


_add_defect_rows()

if __name__ == "__main__":
    unittest.main()

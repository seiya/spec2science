"""`tools/run_configuration.py` (issue #632 P5): a person-written configuration run on a node's
certified binary, outside the workflow.

Each row seeds a certified chain (`orchestration_fixtures.certify_node`) whose IR is a toy node
of `test_driver_render`. Most rows certify that IR's driver, rendered by the real
`render_runner` and built with the toy model, so the selection is the workflow's own resolver
(`DerivationResolver.select`), the evaluation is the host's evaluator, the run is the real
binary, and a continuation is the real driver's restart read under the real start check. The
rows about the process (signals, timeout, a binary that cannot start, the launch environment,
a missing final capture) certify a shell script instead, which they name.
"""
from __future__ import annotations

import atexit
import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import yaml

from tools import capture_store
from tools import run_configuration as rc
from tools.backends.language.fortran import runner as f_runner
from tools.tests.orchestration_fixtures import certify_node
from tools.tests.target_fixtures import SAMPLE_ROOT
from tools.tests.test_driver_render import call_ir, init_ir, loop_ir, run_fortran

NODE = "component/drv_toy@0.1.0"
#: The tail of a script binary that "reaches its end": a final capture with its results true.
FINAL = (b'echo \'{"case_id": "m0", "step": 4.0, "ok": 1.0}\' '
         b'> raw/state_snapshots/m0.json\n')
SPEC_REF = "spec/component/drv_toy"


def _toy_ir(kind: str) -> dict[str, Any]:
    """The loop node with host-evaluated loop scalars (`loop`), or the one whose `init` writes
    `n_step` and `dt` (`init`); each case carries an unread numeric leaf and a string leaf."""
    ir = copy.deepcopy({"loop": lambda: loop_ir(0, 1, every=1, n_step=4),
                        "valid": lambda: loop_ir(0, 1, every=1, n_step=4),
                        "init": lambda: init_ir(0), "call": lambda: call_ir(0)}[kind]())
    if kind == "valid":
        # the step's result dummy `ok` bound to a state of another name
        ir["drive"]["step"]["arguments"]["ok"] = "state.valid"
        schema = ir["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"]
        for var in schema["variables"]:
            if var["name"] == "ok":
                var["name"] = "valid"
        ir["drive"]["history"]["valid"] = ir["drive"]["history"].pop("ok")
    for case in ir["case"]["test_case_set"]:
        case["inputs"]["unused"] = 7
        case["inputs"]["profile"] = "descriptive"
        if kind == "init":
            case["inputs"]["every"] = 1
    return ir


class _Built:
    """One binary per (IR kind, renderer) for the whole module."""

    _dir: Path | None = None
    _cache: ClassVar[dict[tuple[str, bool, str], tuple[dict[str, Any], bytes]]] = {}

    @classmethod
    def get(cls, kind: str, restart_read: bool = True,
            output_format: str = "json") -> tuple[dict[str, Any], bytes]:
        key = (kind, restart_read, output_format)
        if key not in cls._cache:
            if cls._dir is None:
                cls._dir = Path(tempfile.mkdtemp(prefix="run-configuration-bin-"))
                atexit.register(shutil.rmtree, cls._dir, True)
            tmp = cls._dir / f"{kind}_{int(restart_read)}_{output_format}"
            tmp.mkdir()
            ir = _toy_ir(kind)

            def no_read(a: Any, _plan: Any, _entry: Any, _h: Any, ind: str, *_r: Any) -> None:
                a(f"{ind}step0 = 0")   # the read omitted, the count kept

            if restart_read:
                run = run_fortran(tmp, ir, output_format=output_format)
            else:
                with mock.patch.object(f_runner, "_render_restart", no_read):
                    run = run_fortran(tmp, ir, output_format=output_format)
            if run.proc.returncode != 0:
                raise AssertionError(run.proc.stderr[-2000:])
            cls._cache[key] = (ir, (tmp / "bin").read_bytes())
        return cls._cache[key]


class NetcdfRunConfigurationTest(unittest.TestCase):
    """`run_configuration` on a target whose captures are `netcdf` (issue #644 P5b): the toy
    loop node's driver built over the `netcdf` harness's hand model, certified for
    `fortran_cpu_netcdf`. The run takes the library directory its Build recorded ahead of the
    loader path (without it, a program using the binding loads another build of the library
    on the development host and exits 127; on a host with one build only, CI's, the row passes
    without the overlay too, so it kills that mutant only where another build comes first), its record reads the kernel's outcome out of the case file, and that file
    is a restart source at the step it records. A continuation that runs and passes the start
    check is `test_driver_render.NetcdfHarnessEndToEndTest`'s second pass."""

    def setUp(self) -> None:
        from tools.tests import netcdf_harness
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        ir, binary = _Built.get("init", output_format="netcdf")
        refs = certify_node(self.repo, "orch_seed", NODE,
                            ir_text="# certified\n" + yaml.safe_dump(ir), exe_bytes=binary,
                            ir_id="drv-toy_20260101_001", pipeline_id="drv-toy_20260101_001",
                            target=netcdf_harness.TARGET)
        (self.repo / refs["exe_ref"]).chmod(0o755)
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        doc["environment"] = {"build_site": {"site": "local", "host": None}}
        doc["library_dirs"] = [netcdf_harness.resolved().lib_dir]
        meta.write_text(json.dumps(doc))

    def run_tool(self, out: str, **kw: Any) -> int:
        config = self.tmp / "config.yaml"
        config.write_text(yaml.safe_dump({"base_case": "m0"}))
        return rc.run_configuration(self.repo, SPEC_REF, "fortran_cpu_netcdf", config,
                                    self.tmp / out, **kw)

    def record(self, out: str) -> dict[str, Any]:
        return json.loads((self.tmp / out / rc.RUN_RECORD).read_text())

    def test_a_run_and_a_continuation_from_its_case_file(self) -> None:
        self.assertEqual(self.run_tool("full"), 0, self.record("full"))
        full = self.record("full")
        capture = self.tmp / "full" / "raw" / "state_snapshots" / "m0.nc"
        final = capture_store.store("netcdf").read_record(capture.parent, capture_store.FINAL,
                                                          "m0")
        self.assertGreater(final["step"], 0)
        self.assertEqual((full["status"], full["kernel"], full["final_step"]),
                         ("ok", "reached its end", final["step"]))
        self.assertEqual(full["library_dirs"], [netcdf_harness_lib_dir()])
        # A final capture is a restart source as on `json`, and its step is the last: the
        # driver refuses a restart at `n_step` (`test_a_restart_from_a_final_capture_records_
        # its_kind`). A restart point inside the file is not a source (`TODO.md`).
        self.assertEqual(self.run_tool("cont", restart_from=capture), rc.EXIT_RAN_FAILED)
        cont = self.record("cont")
        self.assertEqual((cont["restart"]["source_kind"], cont["restart"]["step"]),
                         ("final", final["step"]))
        self.assertEqual(cont["kept"], {"restart_points": [],
                                        "series": {"rows": 0, "last_step": None}})


def netcdf_harness_lib_dir() -> str:
    from tools.tests import netcdf_harness
    return netcdf_harness.resolved().lib_dir


def certify_harness(repo: Path) -> None:
    """A certified harness the toy node's driver renders against: these rows run the tool as a
    process of its own, which computes the build key — the driver's hash in it — for real."""
    from tools.tests.orchestration_fixtures import FIXTURE_HARNESS_VERSION
    from tools.tests.test_fortran_runner import _HARNESS_STUB, _harness_signatures
    certify_node(repo, "orch_harness",
                 f"infrastructure/harness_fortran_cpu@{FIXTURE_HARNESS_VERSION}",
                 ir_id="harness-fortran-cpu_20260101_001",
                 pipeline_id="harness-fortran-cpu_20260101_001", reserve=False,
                 ir_text=yaml.safe_dump({"public_api": {"signatures": _harness_signatures()}}),
                 model_text=_HARNESS_STUB)


def tearDownModule() -> None:
    # The cache goes with its directory: xdist's worksteal can bring this module back into the
    # same worker, whose next build would otherwise make its directory under the removed one.
    if _Built._dir is not None:
        shutil.rmtree(_Built._dir, ignore_errors=True)
    _Built._dir = None
    _Built._cache.clear()


class RunConfigurationTest(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # --- fixtures ---------------------------------------------------------------------------

    def certify(self, kind: str = "loop", *, restart_read: bool = True,
                exe_bytes: bytes | None = None, build_site: Any = "local") -> dict[str, str]:
        ir, binary = _Built.get(kind, restart_read)
        certify_harness(self.repo)
        refs = certify_node(self.repo, "orch_seed", NODE,
                            ir_text="# certified\n" + yaml.safe_dump(ir),
                            exe_bytes=exe_bytes if exe_bytes is not None else binary,
                            ir_id="drv-toy_20260101_001", pipeline_id="drv-toy_20260101_001")
        (self.repo / refs["exe_ref"]).chmod(0o755)
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        if build_site is not None:
            doc["environment"] = {"build_site": {"site": build_site, "host": None}}
        meta.write_text(json.dumps(doc))
        return refs

    def config(self, doc: Any, name: str = "config.yaml") -> Path:
        path = self.tmp / name
        path.write_text(doc if isinstance(doc, str) else yaml.safe_dump(doc))
        return path

    def run_tool(self, doc: Any, out: str = "out", **kw: Any) -> int:
        return rc.run_configuration(self.repo, SPEC_REF, "fortran_cpu", self.config(doc),
                                    self.tmp / out, **kw)

    def refused(self, doc: Any, out: str = "out", **kw: Any) -> str:
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            self.run_tool(doc, out, **kw)
        # nothing is written under <out> before a refusal
        self.assertFalse((self.tmp / out).exists() and any((self.tmp / out).iterdir()))
        return str(ctx.exception)

    def snap(self, out: str, name: str) -> dict[str, Any]:
        return json.loads((self.tmp / out / "raw" / "state_snapshots" / f"{name}.json")
                          .read_text())

    def record(self, out: str = "out") -> dict[str, Any]:
        return json.loads((self.tmp / out / rc.RUN_RECORD).read_text())

    # --- the run ----------------------------------------------------------------------------

    def test_an_evaluated_override_changes_the_case_file_and_the_capture(self) -> None:
        refs = self.certify()
        ir_inputs = self.repo / refs["ir_ref"] / "case_inputs"
        before = sorted(ir_inputs.rglob("*")) if ir_inputs.exists() else []
        self.assertEqual(self.run_tool({"base_case": "m0"}, "plain"), 0)
        self.assertEqual(
            self.run_tool({"base_case": "m0", "inputs": {"n_step": 8, "t_end": 3.0}}), 0)
        case = json.loads((self.tmp / "out" / "case_inputs" / "m0.json").read_text())
        plain = json.loads((self.tmp / "plain" / "case_inputs" / "m0.json").read_text())
        self.assertEqual((case["inputs.n_step"], case["inputs.t_end"]), (8, 3.0))
        self.assertEqual((plain["inputs.n_step"], plain["inputs.t_end"]), (4, 2.0))
        self.assertEqual({k: v for k, v in case.items() if k not in ("inputs.n_step",
                                                                     "inputs.t_end")},
                         {k: v for k, v in plain.items() if k not in ("inputs.n_step",
                                                                      "inputs.t_end")})
        self.assertEqual(case["restart.step"], 0)
        self.assertEqual(self.snap("out", "m0")["step"], 8.0)
        self.assertEqual(self.snap("plain", "m0")["step"], 4.0)
        self.assertEqual(self.snap("out", "m0")["t"], 3.0)
        # the tool ran the base's id only, and wrote nothing beside the certified IR
        self.assertEqual(sorted(p.name for p in (self.tmp / "out" / "case_inputs").iterdir()),
                         ["m0.json"])
        self.assertEqual(sorted(ir_inputs.rglob("*")) if ir_inputs.exists() else [], before)
        rec = self.record()
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["exit_status"], 0)
        self.assertEqual(rec["statement"], rc.NOT_A_CERTIFICATION)
        self.assertEqual(rec["node_key"], NODE)
        self.assertEqual(rec["binary_id"], refs["binary_id"])
        self.assertEqual(rec["configuration"]["inputs"], {"n_step": 8, "t_end": 3.0})
        self.assertIn("n_step: 8", rec["configuration"]["text"])
        self.assertEqual(rec["command"][1:], ["--cases",
                                              str((self.tmp / "out").resolve() / "cases"),
                                              "m0"])
        # No copy of the IR: the program reads the `--cases` path's directory alone.
        self.assertFalse((self.tmp / "out" / "spec.ir.yaml").exists())
        self.assertIsNone(rec["restart"])

    def test_the_cli_prints_a_refusal_and_exits_two(self) -> None:
        self.certify()
        cfg = self.config({"base_case": "nope"})
        with mock.patch("sys.stderr") as err:
            code = rc.main([SPEC_REF, "--target", "fortran_cpu", "--config", str(cfg),
                            "--out", str(self.tmp / "out"), "--repo-root", str(self.repo)])
        self.assertEqual(code, rc.EXIT_REFUSED)
        self.assertIn("nope", "".join(str(c) for c in err.write.call_args_list))
        code = rc.main([SPEC_REF, "--target", "fortran_cpu", "--config",
                        str(self.config({"base_case": "m0"})), "--out", str(self.tmp / "ok"),
                        "--repo-root", str(self.repo)])
        self.assertEqual(code, 0)

    def test_a_binary_that_exits_non_zero_fails_the_run(self) -> None:
        self.certify(exe_bytes=b"#!/bin/sh\nexit 3\n")
        self.assertEqual(self.run_tool({"base_case": "m0"}), rc.EXIT_RAN_FAILED)
        rec = self.record()
        self.assertEqual((rec["status"], rec["exit_status"]), ("failed", 3))

    def test_the_run_takes_the_target_s_launch_environment(self) -> None:
        from tools.host_execution import launch_shape
        from tools.target_profile import load_target_profile
        self.certify(exe_bytes=b"#!/bin/sh\nenv > env.txt\n" + FINAL)
        self.assertEqual(self.run_tool({"base_case": "m0"}), 0)
        want = launch_shape(load_target_profile(self.repo, "fortran_cpu")).env
        self.assertTrue(want)
        got = dict(line.split("=", 1) for line in
                   (self.tmp / "out" / "env.txt").read_text().splitlines() if "=" in line)
        for key, value in want.items():
            self.assertEqual(got.get(key), value, key)
        self.assertEqual(self.record()["launch_env"], dict(sorted(want.items())))

    def test_the_run_loads_from_the_library_directories_its_build_recorded(self) -> None:
        """Issue #644: the run is given the Build's `binary_meta.json#library_dirs` ahead of the
        inherited loader path, and the record carries the directories, never the joined value."""
        refs = self.certify(exe_bytes=b"#!/bin/sh\nenv > env.txt\n" + FINAL)
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        doc["library_dirs"] = ["/opt/zz/lib"]
        meta.write_text(json.dumps(doc))
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": "/inherited"}):
            self.assertEqual(self.run_tool({"base_case": "m0"}), 0)
        got = dict(line.split("=", 1) for line in
                   (self.tmp / "out" / "env.txt").read_text().splitlines() if "=" in line)
        self.assertEqual(got.get("LD_LIBRARY_PATH"), "/opt/zz/lib:/inherited")
        self.assertEqual(self.record()["library_dirs"], ["/opt/zz/lib"])

    # --- refusals ---------------------------------------------------------------------------

    def test_configuration_refusals(self) -> None:
        self.certify()
        rows = [
            ({"base_case": "nope"}, "not a case of the certified IR"),
            ({"base_case": "m0", "inputs": {"grid.ny": 3}}, "not a key"),
            ({"base_case": "m0", "inputs": {"grid": 3}}, "only a numeric leaf"),
            ({"base_case": "m0", "inputs": {"profile": 3}}, "only a numeric leaf"),
            ({"base_case": "m0", "inputs": {"n_step": 4.0}}, "type change"),
            ({"base_case": "m0", "inputs": {"t_start": 1}}, "type change"),
            ({"base_case": "m0", "inputs": {"n_step": True}}, "not an integer or a finite real"),
            ({"base_case": "m0", "inputs": {"t_end": float("nan")}},
             "not an integer or a finite real"),
            ({"base_case": "m0", "inputs": {"t_start": float("inf")}},
             "not an integer or a finite real"),
            ({"base_case": "m0", "inputs": {"n_step": [1]}}, "not an integer or a finite real"),
            ({"base_case": "m0", "inputs": {"n_step": 8}}, "within 4 ulp"),
            ({"base_case": "m0", "inputs": {"unused": 8}}, "changes nothing the binary reads"),
            ({"base_case": "m0", "inputs": {"n_step": 8, "t_end": 3.0, "unused": 1}},
             "inputs.unused"),
            ({"base_case": "m0", "extra": 1}, "a mapping of `base_case`"),
            ({"inputs": {}}, "a mapping of `base_case`"),
            ("[1, 2]", "a mapping of `base_case`"),
            ({"base_case": "m0", "inputs": {"a..b": 1}}, "not a dotted path"),
        ]
        for i, (doc, why) in enumerate(rows):
            with self.subTest(doc=doc):
                self.assertIn(why, self.refused(doc, f"out{i}"))

    def test_a_continuation_case_is_no_base(self) -> None:
        ir, binary = _Built.get("loop")
        ir = json.loads(json.dumps(ir))
        ir["case"]["test_case_set"].append(
            {"case_id": "m0_cont", "inputs": ir["case"]["test_case_set"][0]["inputs"],
             "derived": {"dt": 0.25}, "restart": {"from": "m0", "step": 2}})
        refs = certify_node(self.repo, "orch_seed", NODE, ir_text=yaml.safe_dump(ir),
                            exe_bytes=binary, ir_id="drv-toy_20260101_001",
                            pipeline_id="drv-toy_20260101_001")
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        doc["environment"] = {"build_site": {"site": "local", "host": None}}
        meta.write_text(json.dumps(doc))
        self.assertIn("is a continuation case", self.refused({"base_case": "m0_cont"}))

    def test_out_under_workspace_or_not_empty_is_refused(self) -> None:
        self.certify()
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.run_configuration(self.repo, SPEC_REF, "fortran_cpu",
                                 self.config({"base_case": "m0"}),
                                 self.repo / "workspace" / "mine")
        self.assertIn("under", str(ctx.exception))
        self.assertFalse((self.repo / "workspace" / "mine").exists())
        (self.tmp / "busy").mkdir()
        (self.tmp / "busy" / "x").write_text("x")
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            self.run_tool({"base_case": "m0"}, "busy")
        self.assertIn("not an empty directory", str(ctx.exception))
        (self.tmp / "empty").mkdir()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "empty"), 0)

    def test_selection_refusals(self) -> None:
        # nothing certified
        from tools.tests.orchestration_fixtures import ensure_spec_entry
        from tools.tests.target_fixtures import install_target_profile
        ensure_spec_entry(self.repo, NODE)
        install_target_profile(self.repo)
        self.assertIn("no certified Validate output", self.refused({"base_case": "m0"}))
        # built at another site, and built at no recorded site
        for site, shown in (("far", "'far'"), (None, "None")):
            with self.subTest(site=site):
                shutil.rmtree(self.repo / "workspace", ignore_errors=True)
                self.certify(build_site=site)
                why = self.refused({"base_case": "m0"})
                self.assertIn(f"built at site {shown}", why)

    # --- the method form (issue #865) -------------------------------------------------------

    def certify_method(self) -> None:
        """The toy node as a method of physics `toy` revision 1, mapping experiment `still` to
        m0 and `pair` to m0 and m1, certified with the pin and the mapping in its keys."""
        from tools.tests.orchestration_fixtures import (
            EMPTY_DEPS_YAML,
            ensure_spec_entry,
        )
        physics = self.repo / "spec" / "physics" / "toy" / "r1"
        physics.mkdir(parents=True)
        (physics / "physics.md").write_text("# toy physics\n")
        (physics / "tests.md").write_text("# shared experiments: still, pair\n")
        ensure_spec_entry(
            self.repo, NODE,
            deps_yaml=EMPTY_DEPS_YAML + "  physics: {physics_id: toy, revision: 1}\n",
            tests_md="# tests\n\n- experiment_cases: still = m0\n"
                     "- `experiment_cases`: pair = m0, m1\n")
        catalog = self.repo / "spec" / "registry" / "spec_catalog.yaml"
        doc = yaml.safe_load(catalog.read_text())
        doc["physics"] = [{"physics_id": "toy", "revision": 1,
                           "physics_path": "spec/physics/toy/r1/physics.md",
                           "tests_path": "spec/physics/toy/r1/tests.md"}]
        catalog.write_text(yaml.safe_dump(doc, sort_keys=False))
        self.certify()

    @staticmethod
    def method_cfg(**kw: Any) -> dict[str, Any]:
        return {"physics": {"physics_id": "toy", "revision": 1}, "experiment": "still",
                "method": "drv_toy", **kw}

    def run_method(self, doc: Any, out: str = "out", spec_ref: str | None = None,
                   **kw: Any) -> int:
        return rc.run_configuration(self.repo, spec_ref, "fortran_cpu", self.config(doc),
                                    self.tmp / out, **kw)

    def refused_method(self, doc: Any, out: str = "out", spec_ref: str | None = None) -> str:
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            self.run_method(doc, out, spec_ref)
        self.assertFalse((self.tmp / out).exists() and any((self.tmp / out).iterdir()))
        return str(ctx.exception)

    def test_the_method_form_runs_the_case_the_experiment_maps(self) -> None:
        self.certify_method()
        self.assertEqual(self.run_method(self.method_cfg(inputs={"n_step": 8, "t_end": 3.0})),
                         0)
        rec = self.record()
        self.assertEqual((rec["status"], rec["node_key"]), ("ok", NODE))
        self.assertEqual(rec["configuration"]["base_case"], "m0")
        self.assertEqual(rec["method"], {
            "physics_id": "toy", "revision": 1,
            "physics_path": "spec/physics/toy/r1/physics.md",
            "physics_sha256": rc._sha256(self.repo / "spec/physics/toy/r1/physics.md"),
            "method": "drv_toy", "experiment": "still", "case": "m0"})
        self.assertEqual(self.snap("out", "m0")["step"], 8.0)
        # an experiment of two cases runs the one named (the toy kernel refuses mode 1, so
        # the run fails: what it ran is the point)
        self.run_method(self.method_cfg(experiment="pair", case="m1"), "m1")
        self.assertEqual(self.record("m1")["configuration"]["base_case"], "m1")
        self.assertEqual(self.record("m1")["command"][-1], "m1")
        self.assertEqual(sorted(p.name for p in (self.tmp / "m1" / "case_inputs").iterdir()),
                         ["m1.json"])
        # the other form records no method
        self.assertEqual(self.run_tool({"base_case": "m0"}, "plain"), 0)
        self.assertIsNone(self.record("plain")["method"])
        # the CLI takes no spec_ref with it
        self.assertEqual(rc.main(["--target", "fortran_cpu", "--config",
                                  str(self.config(self.method_cfg())), "--out",
                                  str(self.tmp / "cli"), "--repo-root", str(self.repo)]), 0)

    def test_method_form_refusals(self) -> None:
        self.certify_method()
        pin = {"physics_id": "toy", "revision": 1}
        rows = [
            (self.method_cfg(physics={"physics_id": "toy", "revision": 2}),
             "solves physics 'toy' revision 1"),
            (self.method_cfg(physics={"physics_id": "other", "revision": 1}),
             "not the requested 'other' revision 1"),
            (self.method_cfg(experiment="nope"), "maps no case to experiment 'nope'"),
            (self.method_cfg(experiment="pair"), "name one with `case:`"),
            (self.method_cfg(experiment="pair", case="m2"), "case 'm2' is not one"),
            (self.method_cfg(case="m1"), "case 'm1' is not one"),
            (self.method_cfg(method="nope"), "method 'nope'"),
            (self.method_cfg(method="spec/component/drv_toy"), "a spec_id, not a path"),
            (self.method_cfg(physics={"physics_id": "toy", "revision": True}),
             "physics must be"),
            (self.method_cfg(physics={**pin, "extra": 1}), "physics must be"),
            (self.method_cfg(physics={**pin, "physics_id": "toy "}),
             "not the requested 'toy ' revision 1"),
            (self.method_cfg(experiment=""), "experiment must be"),
            (self.method_cfg(case=3), "case must be"),
            (self.method_cfg(base_case="m0"), "is expected"),
            ({"physics": pin, "method": "drv_toy"}, "is expected"),
            ({"base_case": "m0"}, "none is given"),
        ]
        for i, (doc, why) in enumerate(rows):
            with self.subTest(doc=doc):
                self.assertIn(why, self.refused_method(doc, f"out{i}"))
        self.assertIn("the method names the node",
                      self.refused_method(self.method_cfg(), "ref", spec_ref=SPEC_REF))

    def test_the_method_is_selected_by_its_spec_id_not_its_directory_name(self) -> None:
        """A catalog entry whose directory is not named after its spec_id: the selection is
        the method's own node (resolving the directory would look up its name)."""
        from tools.tests.orchestration_fixtures import ensure_spec_entry
        catalog = self.repo / "spec" / "registry" / "spec_catalog.yaml"
        catalog.parent.mkdir(parents=True)
        ref = "spec/component/toy_dir"
        catalog.write_text(yaml.safe_dump({"specs": [{
            "spec_kind": "component", "spec_id": "drv_toy", "spec_version": "0.1.0",
            "controlled_spec_path": f"{ref}/controlled_spec.md", "tests_path": f"{ref}/tests.md",
            "deps_path": f"{ref}/deps.yaml"}]}))
        self.assertEqual(ensure_spec_entry(self.repo, NODE), ref)
        self.certify_method()
        self.assertEqual(self.run_method(self.method_cfg()), 0)
        self.assertEqual(self.record()["node_key"], NODE)

    def test_an_unreadable_physics_md_is_a_refusal(self) -> None:
        self.certify_method()
        with mock.patch.object(rc, "_sha256", side_effect=PermissionError("denied")):
            self.assertIn("is unreadable: denied", self.refused_method(self.method_cfg()))

    def test_a_node_that_pins_no_physics_is_no_method(self) -> None:
        self.certify()
        self.assertIn("pins no physics revision", self.refused_method(self.method_cfg()))

    def test_an_edit_of_a_file_the_selection_was_keyed_on_leaves_no_certified_output(self
                                                                                    ) -> None:
        """physics.md, the method's tests.md and its deps.yaml (the pin) are in the
        certification's keys: an edit made after it is refused by the selection, never run on
        the binary certified before it."""
        for rel in ("spec/physics/toy/r1/physics.md", "spec/component/drv_toy/tests.md",
                    "spec/component/drv_toy/deps.yaml"):
            with self.subTest(rel=rel):
                shutil.rmtree(self.repo, ignore_errors=True)
                self.repo.mkdir()
                self.certify_method()
                path = self.repo / rel
                path.write_text(path.read_text() + "\n# edited\n")
                self.assertIn("no certified Validate output",
                              self.refused_method(self.method_cfg(), f"out_{path.name}"))

    def test_a_continuation_of_a_method_form_run(self) -> None:
        self.certify_method()
        self.assertEqual(self.run_method(self.method_cfg(), "full"), 0)
        self.assertEqual(self.run_tool({"base_case": "m0"}, "plain"), 0)
        capture = self.tmp / "full" / "raw" / "state_snapshots" / "restart_point" / "m0__1.json"
        self.assertEqual(self.run_method(self.method_cfg(), "cont", restart_from=capture), 0)
        self._assert_equal_runs("full", "cont", 1, 4)
        self.assertEqual(self.record("cont")["start_check"], "held")
        # the catalog's spelling of the physics path is no part of the selection
        catalog = self.repo / "spec" / "registry" / "spec_catalog.yaml"
        doc = yaml.safe_load(catalog.read_text())
        doc["physics"][0]["physics_path"] = "./spec/physics/toy/r1/physics.md"
        catalog.write_text(yaml.safe_dump(doc, sort_keys=False))
        self.assertEqual(self.run_method(self.method_cfg(), "respelled", restart_from=capture),
                         0)
        # another selection of the same case, or the other form, continues neither way: the
        # record of the continuation would name a selection its first segment was not run under
        plain = self.tmp / "plain" / "raw" / "state_snapshots" / "restart_point" / "m0__1.json"
        for i, (doc, source, spec_ref) in enumerate((
                (self.method_cfg(experiment="pair", case="m0"), capture, None),
                ({"base_case": "m0"}, capture, SPEC_REF),
                (self.method_cfg(), plain, None))):
            with self.subTest(i=i):
                with self.assertRaises(rc.ConfigurationRefused) as ctx:
                    self.run_method(doc, f"x{i}", spec_ref, restart_from=source)
                self.assertIn("['method']", str(ctx.exception))

    def test_a_method_bound_to_roles_its_revision_does_not_name_is_refused(self) -> None:
        """Part 3: at launch, before the selection, a method's `role:` members are checked
        against its physics revision's `roles:` (`physics.role_violations`, whose findings
        `test_physics` covers); an edit of a keyed file does not get its refusal first."""
        self.certify_method()
        tests = self.repo / SPEC_REF / "tests.md"
        tests.write_text(tests.read_text() + "\n# edited\n")
        with mock.patch("tools.physics.role_violations", return_value=["a", "b"]) as seen:
            why = self.refused_method(self.method_cfg())
        self.assertEqual(seen.call_args.args[1], SPEC_REF)
        self.assertIn("its `role:` bindings do not match its physics revision's `roles:` "
                      "(spec_catalog.yaml): a; b", why)

    def test_the_record_carries_the_method_s_couplings(self) -> None:
        self.certify_method()
        self.assertEqual(self.run_method(self.method_cfg()), 0)
        got = self.record()["couplings"]
        self.assertEqual((got["roles"], got["exchanges"]), ({}, []))
        self.assertEqual(got, rc.couplings(self.repo, "drv_toy"))
        self.assertIsNone(self.record()["switch_from"])
        self.assertEqual(self.run_tool({"base_case": "m0"}, "plain"), 0)
        self.assertIsNone(self.record("plain")["couplings"])

    def test_switch_from_checks_the_files_before_the_selection(self) -> None:
        """`--switch-from`, first stage: the earlier run's physics revision, experiment, roles
        (exactly one changed), direct components and exchanges (their keys but `argument`)
        against this method's files, before the selection, so the reason is the switch's even
        where the certification no longer resolves."""
        self.certify_method()
        mine = {"roles": {"dynamics": "problem/a@0.1.0", "radiation": "problem/r@0.1.0"},
                "components": ["component/c@0.1.0"],
                "exchanges": [{"id": "x", "keys": {"sampling": "cell_mean", "to": "dynamics"}}]}
        with mock.patch.object(rc, "couplings", return_value=copy.deepcopy(mine)):
            self.assertEqual(self.run_method(self.method_cfg(), "a"), 0)
        self.assertEqual(self.record("a")["couplings"]["exchanges"],
                         [{"id": "x", "keys": {"sampling": "cell_mean", "to": "dynamics"},
                           "interval": None, "steps": None}])
        prev = self.tmp / "a"
        other = copy.deepcopy(mine)
        other["roles"]["dynamics"] = "problem/b@0.1.0"
        with mock.patch.object(rc, "couplings", return_value=copy.deepcopy(other)):
            self.assertEqual(self.run_method(self.method_cfg(), "b", switch_from=prev), 0)
        self.assertEqual(self.record("b")["switch_from"],
                         {"run": str(prev), "node_key": NODE, "roles": mine["roles"],
                          "result": "matched"})

        def edit(path: str, value: Any) -> dict[str, Any]:
            doc = copy.deepcopy(other)
            *head, last = path.split(".")
            holder: Any = doc
            for part in head:
                holder = holder[int(part)] if part.isdigit() else holder[part]
            holder[last] = value
            return doc

        rows = [
            (self.method_cfg(), copy.deepcopy(mine), "0 roles change ([]), not one"),
            (self.method_cfg(), edit("roles.radiation", "problem/s@0.1.0"),
             "2 roles change (['dynamics', 'radiation']), not one"),
            (self.method_cfg(), edit("roles", {"dynamics": "problem/b@0.1.0"}),
             "roles ['dynamics', 'radiation'] != ['dynamics']"),
            (self.method_cfg(), edit("components", []),
             "direct components ['component/c@0.1.0'] != []"),
            (self.method_cfg(), edit("exchanges", []), "exchanges ['x'] != []"),
            (self.method_cfg(), edit("exchanges.0.keys.sampling", "center"),
             "exchange x: sampling 'cell_mean' != 'center'"),
            (self.method_cfg(), edit("exchanges.0.keys.extra", 1),
             "exchange x: extra <absent> != 1"),
            (self.method_cfg(), edit("exchanges.0.keys.to", None),
             "exchange x: to 'dynamics' != None"),
            # a key stated null on one side and absent on the other, either way round
            (self.method_cfg(), edit("exchanges.0.keys.extra", None),
             "exchange x: extra <absent> != None"),
            (self.method_cfg(), edit("exchanges.0.keys", {"to": "dynamics"}),
             "exchange x: sampling 'cell_mean' != <absent>"),
            (self.method_cfg(), edit("exchanges", [*other["exchanges"], {"id": "y", "keys": {}}]),
             "exchanges ['x'] != ['x', 'y']"),
            (self.method_cfg(experiment="pair", case="m0"), other,
             "experiment 'still' != 'pair'"),
        ]
        # the CLI takes it
        with mock.patch.object(rc, "couplings", return_value=copy.deepcopy(other)):
            self.assertEqual(rc.main([
                "--target", "fortran_cpu", "--config", str(self.config(self.method_cfg())),
                "--out", str(self.tmp / "cli"), "--repo-root", str(self.repo),
                "--switch-from", str(prev)]), 0)
        self.assertEqual(self.record("cli")["switch_from"]["run"], str(prev))
        self.assertEqual(self.run_tool({"base_case": "m0"}, "plain"), 0)
        # an edit of a keyed file: the selection would refuse; the switch speaks first
        tests = self.repo / SPEC_REF / "tests.md"
        tests.write_text(tests.read_text() + "\n# edited\n")
        for i, (cfg, coupling, why) in enumerate(rows):
            with self.subTest(why=why):
                with mock.patch.object(rc, "couplings", return_value=coupling), \
                        self.assertRaises(rc.ConfigurationRefused) as ctx:
                    self.run_method(cfg, f"x{i}", switch_from=prev)
                self.assertIn(f"--switch-from {prev}: unavailable: {why}", str(ctx.exception))
                self.assertFalse((self.tmp / f"x{i}").exists())
        # the form and the source
        for i, (cfg, spec_ref, kw, why) in enumerate((
                ({"base_case": "m0"}, SPEC_REF, {"switch_from": prev}, "base_case form"),
                (self.method_cfg(), None, {"switch_from": prev, "restart_from": prev},
                 "both given"),
                (self.method_cfg(), None, {"switch_from": self.tmp / "none"}, "unreadable"),
                (self.method_cfg(), None, {"switch_from": self.tmp / "plain"},
                 "names no method (a run of the base_case form)"))):
            with self.subTest(why=why):
                with self.assertRaises(rc.ConfigurationRefused) as ctx:
                    self.run_method(cfg, f"y{i}", spec_ref, **kw)
                self.assertIn(why, str(ctx.exception))

    def test_switch_from_compares_the_earlier_record(self) -> None:
        """The earlier record's own members: the physics pin and physics.md's bytes, the
        exchanges' order, a record from before couplings were recorded; and the second stage,
        reached from `run_configuration` after the evaluation, with nothing written."""
        self.certify_method()
        mine = {"roles": {"dynamics": "problem/a@0.1.0"}, "components": [],
                "exchanges": [{"id": "x", "keys": {}}, {"id": "y", "keys": {}}]}
        with mock.patch.object(rc, "couplings", return_value=copy.deepcopy(mine)):
            self.assertEqual(self.run_method(self.method_cfg(), "a"), 0)
        rec = self.record("a")
        other = copy.deepcopy(mine)
        other["roles"]["dynamics"] = "problem/b@0.1.0"

        def source(name: str, change: Any) -> Path:
            run = self.tmp / name
            run.mkdir()
            doc = copy.deepcopy(rec)
            change(doc)
            (run / rc.RUN_RECORD).write_text(json.dumps(doc))
            return run

        rows = [
            (lambda d: d["method"].update(physics_id="other"), "physics_id 'other' != 'toy'"),
            (lambda d: d["method"].update(revision=2), "revision 2 != 1"),
            (lambda d: d["method"].update(physics_sha256="0"), "physics_sha256 '0' != "),
            (lambda d: d["couplings"]["exchanges"].reverse(),
             "exchanges ['y', 'x'] != ['x', 'y']"),
            (lambda d: d.pop("couplings"), "its record holds no couplings (a run of this tool"),
            (lambda d: d["couplings"]["exchanges"][0].update(interval="1/5"),
             "exchange x: interval 1/5 != None"),
        ]
        for i, (change, why) in enumerate(rows):
            with self.subTest(why=why):
                prev = source(f"s{i}", change)
                with mock.patch.object(rc, "couplings", return_value=copy.deepcopy(other)), \
                        self.assertRaises(rc.ConfigurationRefused) as ctx:
                    self.run_method(self.method_cfg(), f"x{i}", switch_from=prev)
                self.assertIn(f"unavailable: {why}", str(ctx.exception))
                self.assertFalse((self.tmp / f"x{i}").exists())
        # the second stage reads this run's evaluated intervals
        with mock.patch.object(rc, "couplings", return_value=copy.deepcopy(other)), \
                mock.patch.object(rc, "exchange_intervals",
                                  return_value={"y": {"interval": "1/4", "steps": 1}}), \
                self.assertRaises(rc.ConfigurationRefused) as ctx:
            self.run_method(self.method_cfg(), "late", switch_from=self.tmp / "a")
        self.assertIn("unavailable: exchange y: interval None != 1/4", str(ctx.exception))
        self.assertFalse((self.tmp / "late").exists())

    def test_couplings_reads_the_roles_the_direct_dependencies_and_the_exchanges(self) -> None:
        node = self.repo / "spec" / "problem" / "asm"
        node.mkdir(parents=True)
        (node / "deps.yaml").write_text(yaml.safe_dump({"dependencies": {
            "problems": [{"problem_id": "dyn", "version_constraint": ">=0.1.0",
                          "role": "dynamics"},
                         {"problem_id": "plain", "version_constraint": ">=0.1.0"}],
            "components": [{"component_id": "src", "version_constraint": ">=0.1.0"}],
            "profiles": []}}))
        (node / "controlled_spec.md").write_text(
            "## 6. P\n### 6.1 Exchanges\n```yaml\nexchanges:\n"
            "  - {id: b, argument: k, to: dynamics, quantities: [hu, hv]}\n"
            "  - {id: a, sampling: center}\n```\n")
        direct = ["problem/dyn@0.2.0", "problem/plain@0.1.0", "component/src@0.3.0"]
        with mock.patch("tools.workflow_conductor.resolve_node",
                        return_value=("problem/asm@0.1.0", "spec/problem/asm")), \
                mock.patch("tools.orchestration_runtime._derived_closure_graph",
                           return_value={}), \
                mock.patch("tools.orchestration_runtime._component_direct_deps",
                           return_value=direct):
            got = rc.couplings(self.repo, "asm")
        self.assertEqual(got, {
            "roles": {"dynamics": "problem/dyn@0.2.0"},
            "components": ["component/src@0.3.0", "problem/plain@0.1.0"],
            "exchanges": [{"id": "b", "keys": {"quantities": ["hu", "hv"], "to": "dynamics"}},
                          {"id": "a", "keys": {"sampling": "center"}}]})

    # --- continuation -----------------------------------------------------------------------

    def _continue(self, first: str, k: int, out: str, cfg: dict[str, Any] | None = None,
                  final: bool = False) -> int:
        capture = (self.tmp / first / "raw" / "state_snapshots"
                   / ("m0.json" if final else f"restart_point/m0__{k}.json"))
        return self.run_tool(cfg or {"base_case": "m0"}, out, restart_from=capture)

    def _assert_equal_runs(self, full: str, cont: str, k: int, n_step: int) -> None:
        self.assertEqual(self.snap(cont, "m0"), self.snap(full, "m0"))
        initial = self.snap(cont, "initial/m0")
        self.assertEqual(initial["step"], float(k))
        for j in range(k + 1, n_step + 1):
            self.assertEqual(self.snap(cont, f"history/m0__{j}"),
                             self.snap(full, f"history/m0__{j}"), j)
            self.assertEqual(self.snap(cont, f"restart_point/m0__{j}"),
                             self.snap(full, f"restart_point/m0__{j}"), j)
        # and nothing at or before the restart step: those are the source run's
        snaps = self.tmp / cont / "raw" / "state_snapshots"
        for group in ("history", "restart_point"):
            self.assertEqual(sorted(int(p.stem.rsplit("__", 1)[1])
                                    for p in (snaps / group).glob("m0__*.json")),
                             list(range(k + 1, n_step + 1)), group)
        series, base = (capture_store.store("json").read_record(
            capture_store.snapshot_dir(self.tmp / out), capture_store.SERIES, "m0")
            for out in (cont, full))
        # every member, `t` and `step` among them, is one entry per committed row
        self.assertEqual(sorted(series), sorted(base))
        self.assertIn("t", series)
        for name, column in series.items():
            self.assertEqual(column, base[name][k:], name)

    def test_a_continuation_from_a_restart_point_equals_the_uninterrupted_run(self) -> None:
        for kind, n_step in (("loop", 4), ("init", 3)):
            with self.subTest(kind=kind):
                shutil.rmtree(self.repo, ignore_errors=True)
                self.repo.mkdir()
                # A value only a predicate reads is in no case file, the first run's included
                # (issue #816).
                ir, binary = _Built.get(kind)
                ir = copy.deepcopy(ir)
                for case in ir["case"]["test_case_set"]:
                    case.setdefault("derived", {})["only_judged"] = "inputs.unused * 2.0"
                self._certify_ir(ir, binary)
                full, cont, chain = f"{kind}_full", f"{kind}_cont", f"{kind}_chain"
                self.assertEqual(self.run_tool({"base_case": "m0"}, full), 0)
                self.assertEqual(self._continue(full, 1, cont), 0)
                self._assert_equal_runs(full, cont, 1, n_step)
                rec = self.record(cont)
                self.assertEqual(rec["start_check"], "held")
                self.assertEqual(rec["restart"]["step"], 1)
                self.assertEqual(rec["restart"]["source_kind"], "restart_point")
                case = json.loads((self.tmp / cont / "case_inputs" / "m0.json").read_text())
                self.assertEqual(case["restart.step"], 1)
                self.assertEqual(case["restart.u"],
                                 self.snap(full, "restart_point/m0__1")["u"])
                # a chain: the continuation's own restart point continues again
                self.assertEqual(self._continue(cont, 2, chain), 0)
                self._assert_equal_runs(full, chain, 2, n_step)

    def test_a_continuation_with_an_override_equals_that_configuration_s_run(self) -> None:
        self.certify()
        cfg = {"base_case": "m0", "inputs": {"n_step": 8, "t_end": 3.0}}
        self.assertEqual(self.run_tool(cfg, "full"), 0)
        self.assertEqual(self._continue("full", 5, "cont", cfg), 0)
        self._assert_equal_runs("full", "cont", 5, 8)

    def test_restart_refusals(self) -> None:
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        hist = self.tmp / "full" / "raw" / "state_snapshots" / "restart_point"
        # a history sample is no restart point (issue #644 P4b): the record at the same step
        # under `history/` is refused by the store's placement
        sample = self.tmp / "full" / "raw" / "state_snapshots" / "history" / "m0__2.json"
        self.assertTrue(sample.is_file())
        self.assertIn("no restart source of 'm0' (expected a restart point",
                      self.refused({"base_case": "m0"}, "x0", restart_from=sample))
        # another configuration than the source's
        why = self.refused({"base_case": "m0", "inputs": {"n_step": 8, "t_end": 3.0}},
                           "x1", restart_from=hist / "m0__2.json")
        self.assertIn("differs from this one in ['case_file', 'inputs']", why)
        # a final capture: K = n_step
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            self._continue("full", 4, "x2", final=True)
        self.assertIn("not below n_step 4", str(ctx.exception))
        # a capture of another case, and one not laid out by a run
        shutil.copy(hist / "m0__2.json", hist / "m1__2.json")
        self.assertIn("no restart source of 'm0'",
                      self.refused({"base_case": "m0"}, "x3", restart_from=hist / "m1__2.json"))
        loose = self.tmp / "m0.json"
        shutil.copy(hist / "m0__2.json", loose)
        self.assertIn("not under <run>/raw/state_snapshots/",
                      self.refused({"base_case": "m0"}, "x4", restart_from=loose))
        # a run directory with no record of this tool
        other = self.tmp / "other" / "raw" / "state_snapshots" / "restart_point"
        other.mkdir(parents=True)
        shutil.copy(hist / "m0__2.json", other)
        self.assertIn("run_record.json is unreadable",
                      self.refused({"base_case": "m0"}, "x5",
                                   restart_from=other / "m0__2.json"))
        # the continuation writer's refusals: a missing restart variable, other extents
        for name, edit, why in (
                ("m0__1.json", lambda d: d.pop("u"), "lacks the restart variable"),
                ("m0__3.json", lambda d: d.update(u=[1.0, 2.0]), "has extents [2]")):
            with self.subTest(name=name):
                path = hist / name
                doc = json.loads(path.read_text())
                edit(doc)
                path.write_text(json.dumps(doc))
                self.assertIn(why, self.refused({"base_case": "m0"}, f"x_{name}",
                                                restart_from=path))
        # a time that is not t_start + K * dt, and a step that is no integer >= 1
        path = hist / "m0__2.json"
        doc = json.loads(path.read_text())
        for edit, why in (({"t": doc["t"] + 0.125}, "within 4 ulp"),
                          ({"step": 0}, "not an integer >= 1")):
            with self.subTest(edit=edit):
                path.write_text(json.dumps({**doc, **edit}))
                self.assertIn(why, self.refused({"base_case": "m0"}, f"x_{next(iter(edit))}",
                                                restart_from=path))

    def test_a_restart_on_a_node_whose_init_writes_n_step_is_bounded_by_the_driver(self) -> None:
        """No host `n_step`: a final capture (K = n_step) passes the tool's checks, and the
        driver refuses `restart.step` outside `0 .. n_step - 1` at run time."""
        self.certify("init")
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        self.assertEqual(self._continue("full", 3, "cont", final=True), rc.EXIT_RAN_FAILED)
        self.assertNotEqual(self.record("cont")["exit_status"], 0)

    def test_a_driver_without_the_restart_read_fails_the_start_check(self) -> None:
        """The instrument control: the binary re-runs the base from step 0, exits 0, and only
        the host's start check refuses the run."""
        self.certify(restart_read=False)
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        self.assertEqual(self._continue("full", 2, "cont"), rc.EXIT_RAN_FAILED)
        rec = self.record("cont")
        self.assertEqual(rec["exit_status"], 0)
        self.assertEqual(rec["status"], "failed")
        self.assertIn("did not start at step 2", rec["start_check"])
        self.assertEqual(self.snap("cont", "m0"), self.snap("full", "m0"))


    # --- review round 1 ---------------------------------------------------------------------

    def _certify_ir(self, ir: dict[str, Any], binary: bytes) -> None:
        refs = certify_node(self.repo, "orch_seed", NODE, ir_text=yaml.safe_dump(ir),
                            exe_bytes=binary, ir_id="drv-toy_20260101_001",
                            pipeline_id="drv-toy_20260101_001")
        (self.repo / refs["exe_ref"]).chmod(0o755)
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        doc["environment"] = {"build_site": {"site": "local", "host": None}}
        meta.write_text(json.dumps(doc))

    def _sample(self, run: str, k: int) -> Path:
        """The restart point of ``run`` at step ``k`` (issue #644 P4b: no longer a history
        sample)."""
        return self.tmp / run / "raw" / "state_snapshots" / "restart_point" / f"m0__{k}.json"

    def _refused_at(self, out: Path) -> str:
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.run_configuration(self.repo, SPEC_REF, "fortran_cpu",
                                 self.config({"base_case": "m0"}), out)
        return str(ctx.exception)

    def test_a_restart_on_an_ir_that_declares_its_own_continuation(self) -> None:
        """The certified restart nodes each carry a continuation case; its own restart point is
        not this run's, at its K or at another."""
        ir, binary = _Built.get("loop")
        ir = copy.deepcopy(ir)
        ir["case"]["test_case_set"].append(
            {"case_id": "m0_cont",
             "inputs": copy.deepcopy(ir["case"]["test_case_set"][0]["inputs"]),
             "derived": {"dt": 0.25}, "restart": {"from": "m0", "step": 2}})
        self._certify_ir(ir, binary)
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        for k in (1, 2, 3):
            with self.subTest(k=k):
                self.assertEqual(self._continue("full", k, f"cont{k}"), 0)
                self._assert_equal_runs("full", f"cont{k}", k, 4)

    def test_a_restart_source_of_another_node_target_ir_binary_or_case_file(self) -> None:
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        rec_path = self.tmp / "full" / rc.RUN_RECORD
        good = rec_path.read_text()
        case_path = self.tmp / "full" / "case_inputs" / "m0.json"
        case = case_path.read_text()
        rows = [("node_key", "component/other@0.1.0"), ("target_id", "fortran_cpu_t2"),
                ("ir_ref", "workspace/ir/x/y"), ("binary_sha256", "0" * 64)]
        for key, value in rows:
            with self.subTest(key=key):
                rec_path.write_text(json.dumps({**json.loads(good), key: value}))
                self.assertIn(f"differs from this one in ['{key}']",
                              self.refused({"base_case": "m0"}, f"r_{key}",
                                           restart_from=self._sample("full", 2)))
        rec_path.write_text(json.dumps({**json.loads(good), "configuration": {
            **json.loads(good)["configuration"], "base_case": "m1"}}))
        self.assertIn("['base_case']", self.refused({"base_case": "m0"}, "r_base",
                                                    restart_from=self._sample("full", 2)))
        # the same configuration under an IR whose base case evaluates otherwise
        rec_path.write_text(good)
        case_path.write_text(json.dumps({**json.loads(case), "inputs.mode": 1}))
        self.assertIn("['case_file']", self.refused({"base_case": "m0"}, "r_case",
                                                    restart_from=self._sample("full", 2)))
        # a chain: the source's own restart.* keys are not compared
        case_path.write_text(json.dumps({**json.loads(case), "restart.step": 2,
                                         "restart.u": [0.0, 0.0, 0.0]}))
        self.assertEqual(self._continue("full", 2, "chain_ok"), 0)

    def test_signals_kill_the_binary_s_process_group_and_the_record_says_so(self) -> None:
        """A `kill` or a closed terminal ends the tool; the binary and a child it started die
        with it, and the record is not left `running`."""
        script = (b"#!/bin/sh\n" b"sleep 120 &\n" b"echo $! > grandchild.pid\n"
                  b"echo $$ > binary.pid\n" b"wait\n")
        self.certify(exe_bytes=script)
        cfg = self.config({"base_case": "m0"})
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(sig=sig):
                out = self.tmp / f"sig{int(sig)}"
                proc = subprocess.Popen(
                    [sys.executable, str(rc.REPO_ROOT / "tools" / "run_configuration.py"),
                     SPEC_REF, "--target", "fortran_cpu", "--config", str(cfg), "--out",
                     str(out), "--repo-root", str(self.repo)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                self.addCleanup(_reap_proc, proc)
                for name in ("binary.pid", "grandchild.pid"):
                    self.addCleanup(_reap_file, out / name)
                deadline = time.monotonic() + 60
                while not ((out / "grandchild.pid").is_file()
                           and (out / "binary.pid").is_file()) \
                        and time.monotonic() < deadline and proc.poll() is None:
                    time.sleep(0.05)
                pids = [int((out / n).read_text()) for n in ("binary.pid", "grandchild.pid")]
                self.addCleanup(_reap, pids)
                proc.send_signal(sig)
                proc.communicate(timeout=60)
                self.assertEqual(proc.returncode, 128 + int(sig))
                for pid in pids:
                    self.assertFalse(_alive(pid), pid)
                rec = json.loads((out / rc.RUN_RECORD).read_text())
                self.assertEqual(rec["status"], "interrupted")
                self.assertEqual(rec["signal"], int(sig))

    # --- what a run that did not reach its end kept (issue #644 P4b) -----------------------

    #: The toy kernel's mode 6 stops the program in step 6 and mode 7 blocks there; at a
    #: stride of 2 over 8 steps the run commits steps 1..5, the restart points 2 and 4, and the
    #: series chunks written before them (rows 1..4); row 5 was never written.
    _UNFINISHED = {"n_step": 8, "t_end": 3.0, "every": 2}
    _KEPT = {"restart_points": [2, 4], "series": {"rows": 4, "last_step": 4}}

    def test_a_run_that_stops_non_zero_records_what_it_kept(self) -> None:
        """A binary that exits non-zero after committing restart points: the record's `kept`
        names them and the series up to the last of them, read off the captures; an exit
        before any capture keeps nothing; a run that reaches its end records no `kept`. Kills
        dropping `kept` from the failed branch and recording it on an `ok` run."""
        self.certify()
        cfg = {"base_case": "m0", "inputs": {"mode": 6, **self._UNFINISHED}}
        self.assertEqual(self.run_tool(cfg, "stopped"), rc.EXIT_RAN_FAILED)
        rec = self.record("stopped")
        self.assertEqual((rec["status"], rec["exit_status"]), ("failed", 7))
        self.assertEqual(rec["kept"], self._KEPT)
        snaps = self.tmp / "stopped" / "raw" / "state_snapshots"
        self.assertEqual(sorted(p.name for p in (snaps / "restart_point").iterdir()),
                         ["m0__2.json", "m0__4.json"])
        # the series the store keeps is the rows 1..4 of the uninterrupted run
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": self._UNFINISHED},
                                       "full"), 0)
        self.assertNotIn("kept", self.record("full"))
        prefix, last = capture_store.store("json").read_series_prefix(snaps, "m0")
        whole = capture_store.store("json").read_record(
            capture_store.snapshot_dir(self.tmp / "full"), capture_store.SERIES, "m0")
        self.assertEqual(last, 4)
        self.assertEqual(prefix, {k: v[:4] for k, v in whole.items()})
        shutil.rmtree(self.repo)
        self.repo.mkdir()
        self.certify(exe_bytes=b"#!/bin/sh\nexit 3\n")
        self.assertEqual(self.run_tool({"base_case": "m0"}, "bare"), rc.EXIT_RAN_FAILED)
        self.assertEqual(self.record("bare")["kept"],
                         {"restart_points": [], "series": {"rows": 0, "last_step": None}})

    def test_kept_names_the_restart_points_that_read(self) -> None:
        """A restart point a kill cut short is on disk and is no restart point
        (`--restart-from` refuses it), so `kept` leaves it out and keeps the ones before it
        (Codex, review round 2). A capture directory that cannot be read gives None,
        so the record is still written (a reviewer's `PermissionError`, round 2). Kills:
        listing the names without reading them; dropping the `OSError` branch."""
        snaps = capture_store.snapshot_dir(self.tmp / "cut")
        points = snaps / "restart_point"
        points.mkdir(parents=True)
        (points / "m0__2.json").write_text('{"u": [1.0], "step": 2, "t": 0.5}\n')
        (points / "m0__4.json").write_text('{"u": [1.0], "st')
        self.assertEqual(rc.kept_records(self.tmp / "cut", "m0", "json"),
                         {"restart_points": [2], "series": {"rows": 0, "last_step": None}})
        # Raised here rather than provoked by a mode: `Path.is_file` answers False on a
        # `PermissionError` since Python 3.14.
        with mock.patch.object(capture_store.store("json"), "restart_point_steps",
                               side_effect=PermissionError("restart_point")):
            self.assertIsNone(rc.kept_records(self.tmp / "cut", "m0", "json"))

    def test_a_timed_out_run_records_what_it_kept(self) -> None:
        """A run killed at the timeout after committing restart points records them in
        `kept` (the failed branch, `timed_out`), with status `failed` and no exit status.
        Kills dropping `kept` from the failed branch."""
        self.certify()
        cfg = {"base_case": "m0", "inputs": {"mode": 7, **self._UNFINISHED}}
        self.assertEqual(self.run_tool(cfg, timeout_sec=1.5), rc.EXIT_RAN_FAILED)
        rec = self.record()
        self.assertTrue(rec["timed_out"])
        self.assertEqual(rec["status"], "failed")
        self.assertIsNone(rec["exit_status"])
        self.assertEqual(rec["kept"], self._KEPT)

    def test_an_interrupted_run_records_what_it_kept(self) -> None:
        """A run the tool is signalled out of after the binary committed restart points: the
        `interrupted` record carries `kept` (the signal branch, a site of its own). Kills
        dropping `kept` from the signal branch."""
        self.certify()
        cfg = self.config({"base_case": "m0", "inputs": {"mode": 7, **self._UNFINISHED}})
        out = self.tmp / "sig"
        proc = subprocess.Popen(
            [sys.executable, str(rc.REPO_ROOT / "tools" / "run_configuration.py"), SPEC_REF,
             "--target", "fortran_cpu", "--config", str(cfg), "--out", str(out),
             "--repo-root", str(self.repo)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(_reap_proc, proc)
        last = out / "raw" / "state_snapshots" / "restart_point" / "m0__4.json"
        deadline = time.monotonic() + 60
        while not last.is_file() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        self.assertTrue(last.is_file())
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 128 + int(signal.SIGTERM))
        rec = json.loads((out / rc.RUN_RECORD).read_text())
        self.assertEqual(rec["status"], "interrupted")
        self.assertEqual(rec["kept"], self._KEPT)

    def test_the_timeout_kills_a_child_the_binary_started(self) -> None:
        self.certify(exe_bytes=b"#!/bin/sh\nsleep 120 &\necho $! > grandchild.pid\nwait\n")
        self.assertEqual(self.run_tool({"base_case": "m0"}, timeout_sec=1.0),
                         rc.EXIT_RAN_FAILED)
        self.assertFalse(_alive(int((self.tmp / "out" / "grandchild.pid").read_text())))

    def test_a_binary_that_cannot_start_is_recorded_as_not_started(self) -> None:
        self.certify(exe_bytes=b"\x00\x01not an executable")
        self.assertEqual(self.run_tool({"base_case": "m0"}), rc.EXIT_REFUSED)
        rec = self.record()
        self.assertEqual(rec["status"], "not_started")
        self.assertIn("Exec format error", rec["error"])

    def test_a_kernel_that_refuses_the_configuration_fails_the_run(self) -> None:
        """The toy kernel refuses mode 1 before its last step and exits 0: the run did not reach
        its end, so it is not `ok`."""
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": {"mode": 1}}),
                         rc.EXIT_RAN_FAILED)
        rec = self.record()
        self.assertEqual(rec["exit_status"], 0)
        self.assertEqual(rec["status"], "failed")
        self.assertIn("the kernel refused the configuration: ok false", rec["kernel"])
        self.assertLess(rec["final_step"], 4)
        self.assertEqual(self.run_tool({"base_case": "m0"}, "fine"), 0)
        self.assertEqual(self.record("fine")["kernel"], "reached its end")
        self.assertEqual(self.record("fine")["final_step"], 4.0)

    def test_an_override_a_min_reads_is_not_a_no_op(self) -> None:
        """A derived `min()` whose other branch binds still reads both inputs; overriding one or
        both is a configuration, not a no-op."""
        ir, binary = _Built.get("loop")
        ir = copy.deepcopy(ir)
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["cfl"] = {"a": 0.25, "b": 0.5}
            case["derived"]["dt"] = "min(inputs.cfl.a, inputs.cfl.b)"
        self._certify_ir(ir, binary)
        for i, inputs in enumerate(({"cfl.b": 0.75},
                                    {"cfl.a": 0.125, "cfl.b": 0.125, "n_step": 8,
                                     "t_end": 2.0})):
            with self.subTest(inputs=inputs):
                self.assertEqual(self.run_tool({"base_case": "m0", "inputs": inputs},
                                               f"o{i}"), 0)
        self.assertIn("changes nothing the binary reads",
                      self.refused({"base_case": "m0", "inputs": {"unused": 8}}, "o_unused"))

    def test_more_refusals(self) -> None:
        self.certify()
        self.assertIn("1.0e-3", self.refused("base_case: m0\ninputs:\n  t_start: 1e-3\n"))
        self.assertIn("inputs must be a mapping",
                      self.refused({"base_case": "m0", "inputs": [1]}, "o1"))
        (self.tmp / "afile").write_text("x")
        self.assertIn("not an empty directory", self._refused_at(self.tmp / "afile"))
        self.assertEqual((self.tmp / "afile").read_text(), "x")
        self.assertIn("under", self._refused_at(self.repo / "workspace"))
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        path = self._sample("full", 2)
        path.write_text(json.dumps({**json.loads(path.read_text()), "step": 1.5}))
        self.assertIn("not an integer >= 1",
                      self.refused({"base_case": "m0"}, "o2", restart_from=path))

    def test_a_node_without_drive_or_without_loop(self) -> None:
        self.certify("call")
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        self.assertIn("declares no loop", self.refused(
            {"base_case": "m0"}, "o1",
            restart_from=self.tmp / "full" / "raw" / "state_snapshots" / "m0.json"))
        shutil.rmtree(self.repo)
        self.repo.mkdir()
        ir, binary = _Built.get("loop")
        ir = copy.deepcopy(ir)
        del ir["drive"]
        self._certify_ir(ir, binary)
        self.assertIn("declares no drive", self.refused({"base_case": "m0"}, "o2"))

    def test_the_site_is_the_one_sites_yaml_maps_the_target_to(self) -> None:
        self.certify(exe_bytes=b"#!/bin/sh\n" + FINAL)
        (self.repo / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1,
            "sites": {"far": {"host": "far.example", "workdir": "/w", "executes": ["cpu"],
                              "scheduler": "none"}},
            "targets": {"fortran_cpu": "far"}}))
        self.assertIn("runs at site far", self.refused({"base_case": "m0"}))
        (self.repo / "sites.yaml").write_text("sites: [")
        self.assertIn("sites.yaml", self.refused({"base_case": "m0"}, "o2"))
        (self.repo / "sites.yaml").unlink()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "o3"), 0)

    def test_a_device_target_at_a_local_site_that_executes_it(self) -> None:
        """The launch shape is the one at the site `sites.yaml` maps the target to: a local
        site that executes the device class runs a device target (the default local site
        does not)."""
        from tools.target_profile import load_target_profile
        gpu = load_target_profile(SAMPLE_ROOT, "cpp_gpu")
        ir, _ = _Built.get("loop")
        refs = certify_node(self.repo, "orch_seed", NODE, ir_text=yaml.safe_dump(ir),
                            exe_bytes=b"#!/bin/sh\n" + FINAL, ir_id="drv-toy_20260101_001",
                            pipeline_id="drv-toy_20260101_001", target=gpu)
        (self.repo / refs["exe_ref"]).chmod(0o755)
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        doc["environment"] = {"build_site": {"site": "local", "host": None}}
        meta.write_text(json.dumps(doc))

        def run(out: str) -> int:
            return rc.run_configuration(self.repo, SPEC_REF, "cpp_gpu",
                                        self.config({"base_case": "m0"}), self.tmp / out)
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            run("o1")
        self.assertIn("not executed at site local", str(ctx.exception))
        (self.repo / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1, "sites": {"local": {"executes": ["cpu", "gpu"]}}}))
        self.assertEqual(run("o2"), 0)
        self.assertEqual(self.record("o2")["command"][0], str(self.repo / refs["exe_ref"]))

    def test_the_selection_refusal_names_the_resolver_s_reason(self) -> None:
        from tools.tests.orchestration_fixtures import ensure_spec_entry
        from tools.tests.target_fixtures import install_target_profile
        ensure_spec_entry(self.repo, NODE)
        install_target_profile(self.repo)
        why = self.refused({"base_case": "m0"})
        self.assertRegex(why, r"on target fortran_cpu: \S+")

    def test_the_record_carries_the_restart_source_s_hash_and_kind(self) -> None:
        import hashlib
        self.certify("init")
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        sample = self._sample("full", 1)
        self.assertEqual(self._continue("full", 1, "cont"), 0)
        rec = self.record("cont")["restart"]
        self.assertEqual(rec["sha256"], hashlib.sha256(sample.read_bytes()).hexdigest())
        self.assertEqual((rec["source_kind"], rec["step"]), ("restart_point", 1))
        self.assertEqual(rec["source_run"], str((self.tmp / "full").resolve()))

    # --- review round 2 ---------------------------------------------------------------------

    def test_a_result_bound_to_a_state_of_another_name(self) -> None:
        """`result: ok` with `arguments.ok: state.valid`: the flag read is `valid` (Codex, round
        2; the dummy's name was read, absent from the capture, and the refusal passed as ok)."""
        self.certify("valid")
        self.assertEqual(rc.result_states(_Built.get("valid")[0], "m0"), ["valid"])
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": {"mode": 1}}),
                         rc.EXIT_RAN_FAILED)
        self.assertIn("valid false", self.record()["kernel"])
        self.assertEqual(self.run_tool({"base_case": "m0"}, "fine"), 0)

    def test_a_missing_final_capture_or_result_fails_the_run(self) -> None:
        for name, script, why in (
                ("none", b"#!/bin/sh\nexit 0\n", "no readable final capture"),
                ("noresult", b'#!/bin/sh\necho \'{"step": 4.0}\' > raw/state_snapshots/m0.json\n',
                 "the final capture holds no ok"),
                ("notobject", b"#!/bin/sh\necho '[1]' > raw/state_snapshots/m0.json\n",
                 "not a JSON object")):
            with self.subTest(name=name):
                shutil.rmtree(self.repo)
                self.repo.mkdir()
                self.certify(exe_bytes=script)
                self.assertEqual(self.run_tool({"base_case": "m0"}, name), rc.EXIT_RAN_FAILED)
                rec = self.record(name)
                self.assertEqual((rec["exit_status"], rec["status"]), (0, "failed"))
                self.assertIn(why, rec["kernel"])

    def test_a_signal_while_the_binary_is_being_started(self) -> None:
        """SIGTERM between the fork and the binding of the process: held until the `try` that
        kills the group, so the binary does not outlive the tool."""
        self.certify(exe_bytes=b"#!/bin/sh\necho $$ > binary.pid\nexec tail -f /dev/null\n")
        real = subprocess.Popen

        started: list[int] = []

        class Racing(real):  # type: ignore[misc, valid-type]
            def __init__(self, *a: Any, **kw: Any) -> None:
                super().__init__(*a, **kw)
                started.append(self.pid)
                # to this thread: under xdist a process-directed signal can land on the
                # worker's other thread and not interrupt this one's wait (the tool has one)
                signal.pthread_kill(threading.get_ident(), signal.SIGTERM)

        self.addCleanup(_reap, started)   # the list is filled when the binary starts
        with mock.patch.object(subprocess, "Popen", Racing), \
                self.assertRaises(rc.Terminated):
            self.run_tool({"base_case": "m0"})
        self.assertEqual(len(started), 1)
        self.assertFalse(_alive(started[0]))
        rec = self.record()
        self.assertEqual((rec["status"], rec["signal"]), ("interrupted", int(signal.SIGTERM)))
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_a_signal_after_the_binary_exited_leaves_no_running_record(self) -> None:
        self.certify()
        real = rc._kernel_outcome

        def stopped(*a: Any) -> Any:
            signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
            return real(*a)

        with mock.patch.object(rc, "_kernel_outcome", stopped), \
                self.assertRaises(rc.Terminated):
            self.run_tool({"base_case": "m0"})
        rec = self.record()
        self.assertEqual((rec["status"], rec["exit_status"]), ("interrupted", 0))

    def test_read_input_paths_names_each_reader(self) -> None:
        ir = {"io_contract": {"raw_requirements": {"required_evidence": [
            {"artifact": "state_snapshots", "schema": {"variables": [], "coordinates": [
                {"name": "x", "axis": 0, "placement": "center", "count": "inputs.g.n",
                 "length": "inputs.g.len"},
                {"name": "y", "axis": 0, "placement": "center", "count": 4, "length": 1.0}]}}]}}}
        case = {"initial_state": {"u": "inputs.a.b * x", "w": [1.0]},
                "derived": {"dt": "min(inputs.c, inputs.d)", "k": 0.5}}
        self.assertEqual(rc.read_input_paths(ir, case, {"inputs.e": 1, "derived.dt": 0.1}),
                         {"e", "a.b", "c", "d", "g.n", "g.len"})

    def test_an_unreadable_source_case_file_is_refused(self) -> None:
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        (self.tmp / "full" / "case_inputs" / "m0.json").unlink()
        self.assertIn("['case_file']", self.refused({"base_case": "m0"}, "o1",
                                                    restart_from=self._sample("full", 2)))

    def test_falsy_inputs_that_are_no_mapping_are_refused(self) -> None:
        self.certify()
        for i, text in enumerate(("[]", "false", "0", "''")):
            with self.subTest(text=text):
                self.assertIn("inputs must be a mapping",
                              self.refused(f"base_case: m0\ninputs: {text}\n", f"o{i}"))
        self.assertEqual(self.run_tool("base_case: m0\ninputs:\n", "null_ok"), 0)

    def test_an_xfail_only_base_with_an_invalid_dt_is_a_refusal_not_a_traceback(self) -> None:
        from tools import primary_evidence as pe
        ir = copy.deepcopy(_Built.get("loop")[0])
        case = ir["case"]["test_case_set"][0]
        case["derived"]["dt"] = -0.25
        case["inputs"]["t_end"] = 0.0
        ir["io_contract"]["tests"] = [{"test_id": "t", "expected_outcome": "xfail",
                                       "target_cases": ["m0"]}]
        payload = pe.evaluate_case_inputs(ir)["m0"]
        capture = self.tmp / "cap.json"
        capture.write_text(json.dumps({"step": 1, "t": 0.75, "u": [1.0, 2.0, 3.0],
                                       "w": [0.0, 0.0, 0.0]}))
        stage = self.tmp / "stage"
        stage.mkdir()
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.continuation_payload(ir, "m0", payload, capture,
                                    json.loads(capture.read_text()), stage)
        self.assertIn("not > 0", str(ctx.exception))

    # --- review round 3 ---------------------------------------------------------------------

    def test_a_restart_from_a_final_capture_records_its_kind(self) -> None:
        self.certify("init")
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        self.assertEqual(self._continue("full", 3, "cont", final=True), rc.EXIT_RAN_FAILED)
        self.assertEqual(self.record("cont")["restart"]["source_kind"], "final")

    def test_an_override_equal_to_the_base_value_of_a_read_input_runs(self) -> None:
        """Not a no-op refusal: the input is read by name (the plan's rule)."""
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": {"n_step": 4}}), 0)
        self.assertEqual(self.record()["status"], "ok")

    def test_the_record_carries_the_binary_s_process_group_and_the_config_path(self) -> None:
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}), 0)
        rec = self.record()
        self.assertIsInstance(rec["binary_pgid"], int)
        self.assertEqual(rec["configuration"]["file"], str((self.tmp / "config.yaml").resolve()))

    def test_a_continuation_from_a_run_that_is_still_running_is_refused(self) -> None:
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        holder = subprocess.Popen(["tail", "-f", "/dev/null"], start_new_session=True)
        self.addCleanup(_reap_proc, holder)
        rec_path = self.tmp / "full" / rc.RUN_RECORD
        rec = json.loads(rec_path.read_text())
        rec_path.write_text(json.dumps({**rec, "status": "running", "binary_pgid": holder.pid}))
        why = self.refused({"base_case": "m0"}, "o1", restart_from=self._sample("full", 2))
        self.assertIn("is still running", why)
        # the remedy stops the session, whose ranks a process group's kill would leave
        self.assertIn(f"kill -TERM {holder.pid}", why)
        self.assertIn(f"pkill -KILL -s {holder.pid}", why)
        holder.kill()
        holder.wait()
        self.assertEqual(self._continue("full", 2, "o2"), 0)

    def test_a_source_whose_launcher_died_and_whose_ranks_run_is_still_running(self) -> None:
        """The source's session, not its leader or its process group, says whether it still
        runs: a launcher gone with a rank (in a process group of its own) computing is a
        running source. Kills the liveness read back on the process group."""
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "full"), 0)
        leader = subprocess.Popen(
            [sys.executable, "-c",
             # the rank's stdout is not the pipe: `tail -f` exits about 1 s after its
             # output pipe's reader closes (measured), which raced the assertions below
             ("import os, subprocess; p = subprocess.Popen(['tail', '-f', '/dev/null'], "
              "preexec_fn=os.setpgrp, stdout=subprocess.DEVNULL); print(p.pid, flush=True)")],
            start_new_session=True, stdout=subprocess.PIPE, text=True)
        rank = int(leader.stdout.readline())
        self.addCleanup(_reap, [rank])
        leader.wait()
        leader.stdout.close()
        rec_path = self.tmp / "full" / rc.RUN_RECORD
        rec = json.loads(rec_path.read_text())
        rec_path.write_text(json.dumps({**rec, "status": "running", "binary_pgid": leader.pid}))
        self.assertIn("is still running", self.refused({"base_case": "m0"}, "o1",
                                                       restart_from=self._sample("full", 2)))
        os.kill(rank, signal.SIGKILL)
        self.assertFalse(_alive(rank))
        self.assertEqual(self._continue("full", 2, "o2"), 0)

    def test_sigint_exits_130_without_a_traceback(self) -> None:
        self.certify(exe_bytes=b"#!/bin/sh\necho $$ > binary.pid\nexec tail -f /dev/null\n")
        out = self.tmp / "int"
        proc = subprocess.Popen(
            [sys.executable, str(rc.REPO_ROOT / "tools" / "run_configuration.py"), SPEC_REF,
             "--target", "fortran_cpu", "--config", str(self.config({"base_case": "m0"})),
             "--out", str(out), "--repo-root", str(self.repo)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.addCleanup(_reap_proc, proc)
        self.addCleanup(_reap_file, out / "binary.pid")
        deadline = time.monotonic() + 60
        while not (out / "binary.pid").is_file() and time.monotonic() < deadline \
                and proc.poll() is None:
            time.sleep(0.05)
        proc.send_signal(signal.SIGINT)
        _, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 130)
        self.assertNotIn("Traceback", err)
        self.assertFalse(_alive(int((out / "binary.pid").read_text())))

    # --- the host's step plan (issue #865 Part 2) -------------------------------------------

    def certify_steps(self, rules: str = "dt_max: 'inputs.dmax'\n",
                      observe_at: list[str] | None = None) -> None:
        """The toy loop node (m0: t 1 -> 2, n_step 4, dt the span over n_step) with Step
        rules in its `controlled_spec.md` §6 and an input `dmax` 0.25 they may read; with ``observe_at``,
        also a method of physics `toy` revision 1 whose experiment `still` (m0) is observed at
        those times. The files are written before the chain is certified, so they are in its
        keys."""
        from tools.tests.orchestration_fixtures import (
            EMPTY_DEPS_YAML,
            ensure_spec_entry,
        )
        spec = f"## 6. Parameters\n\n### 6.1 Step rules\n\n```yaml\n{rules}```\n"
        if observe_at is None:
            ensure_spec_entry(self.repo, NODE, controlled_spec=spec)
        else:
            physics = self.repo / "spec" / "physics" / "toy" / "r1"
            physics.mkdir(parents=True)
            (physics / "physics.md").write_text("# toy physics\n")
            (physics / "tests.md").write_text(
                "# shared\n\n## Experiments\n\n```yaml\n"
                + yaml.safe_dump({"experiments": {"still": {"observe_at": observe_at}}})
                + "```\n")
            ensure_spec_entry(
                self.repo, NODE, controlled_spec=spec,
                deps_yaml=EMPTY_DEPS_YAML + "  physics: {physics_id: toy, revision: 1}\n",
                tests_md="# tests\n\n- experiment_cases: still = m0\n")
            catalog = self.repo / "spec" / "registry" / "spec_catalog.yaml"
            doc = yaml.safe_load(catalog.read_text())
            doc["physics"] = [{"physics_id": "toy", "revision": 1,
                               "physics_path": "spec/physics/toy/r1/physics.md",
                               "tests_path": "spec/physics/toy/r1/tests.md"}]
            catalog.write_text(yaml.safe_dump(doc, sort_keys=False))
        ir, binary = _Built.get("loop")
        ir = copy.deepcopy(ir)
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["dmax"] = 0.25
            case["derived"]["dt"] = "(inputs.t_end - inputs.t_start) / inputs.n_step"
        certify_harness(self.repo)
        self._certify_ir(ir, binary)

    def case_file(self, out: str) -> dict[str, Any]:
        return json.loads((self.tmp / out / "case_inputs" / "m0.json").read_text())

    def test_a_case_without_overrides_runs_its_certified_case_file(self) -> None:
        self.certify()
        self.assertEqual(self.run_tool({"base_case": "m0"}, "plain"), 0)
        self.assertIsNone(self.record("plain")["plan"])
        shutil.rmtree(self.repo)
        self.repo.mkdir()
        self.certify_steps()
        self.assertEqual(self.run_tool({"base_case": "m0"}), 0)
        self.assertEqual(self.case_file("out"), self.case_file("plain"))
        rec = self.record()
        self.assertEqual(rec["plan"], {"dt": "1/4", "n_step": 4, "event_steps": {"2": 4}})
        self.assertIsNone(rec["configuration"]["dt"])

    def test_an_override_the_rules_read_moves_the_step(self) -> None:
        self.certify_steps()
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": {"dmax": 0.125}}), 0)
        case = self.case_file("out")
        self.assertEqual((case["inputs.n_step"], case["derived.dt"]), (8, 0.125))
        self.assertEqual(self.snap("out", "m0")["step"], 8.0)
        self.assertEqual(self.record()["plan"]["n_step"], 8)
        # an override the rules read that the plan's count absorbs changes nothing
        self.assertIn("the run is the same with and without it",
                      self.refused({"base_case": "m0", "inputs": {"dmax": 0.3}}, "same"))
        # the count the plan sets is not overridden
        self.assertIn("the host's step plan sets both",
                      self.refused({"base_case": "m0", "inputs": {"n_step": 8}}, "x"))

    def test_an_explicit_dt(self) -> None:
        self.certify_steps()
        self.assertEqual(self.run_tool({"base_case": "m0", "dt": "0.125"}), 0)
        case = self.case_file("out")
        self.assertEqual((case["inputs.n_step"], case["derived.dt"]), (8, 0.125))
        rec = self.record()
        self.assertEqual((rec["configuration"]["dt"], rec["plan"]["dt"]), ("0.125", "1/8"))
        # an explicit dt equal to the default step writes the same case file
        self.assertEqual(self.run_tool({"base_case": "m0", "dt": "0.25"}, "same"), 0)
        self.assertEqual(self.case_file("same")["inputs.n_step"], 4)
        rows = [({"base_case": "m0", "dt": "0.5"}, "exceeds dt_max"),
                ({"base_case": "m0", "dt": "0.15"}, "does not land on the event times"),
                ({"base_case": "m0", "dt": "-1"}, "not a positive decimal string"),
                ({"base_case": "m0", "dt": 0.125}, "quoted decimal string"),
                ({"base_case": "m0", "inputs": {"dmax": -1.0}}, "not a number > 0")]
        for i, (doc, why) in enumerate(rows):
            with self.subTest(doc=doc):
                self.assertIn(why, self.refused(doc, f"x{i}"))

    def test_dt_choices(self) -> None:
        self.certify_steps("dt_choices: ['0.5', '0.25']\n", observe_at=["1.25"])
        self.assertEqual(self.run_method(self.method_cfg()), 0)
        self.assertEqual(self.record()["plan"],
                         {"dt": "1/4", "n_step": 4, "event_steps": {"5/4": 1, "2": 4}})
        self.assertIn("is not among dt_choices",
                      self.refused_method(self.method_cfg(dt="0.125"), "x0"))
        self.assertIn("does not land on the event times",
                      self.refused_method(self.method_cfg(dt="0.5"), "x1"))

    def test_the_observations_of_the_experiment_the_base_case_is_mapped_to(self) -> None:
        """Both forms plan on the observation times of the experiment the case is mapped to."""
        self.certify_steps(observe_at=["1.5"])
        self.assertEqual(self.run_method(self.method_cfg(dt="0.125")), 0)
        self.assertEqual(self.record()["plan"]["event_steps"], {"3/2": 4, "2": 8})
        for i, doc in enumerate((self.method_cfg(dt="0.2"), {"base_case": "m0", "dt": "0.2"})):
            with self.subTest(doc=doc):
                with self.assertRaises(rc.ConfigurationRefused) as ctx:
                    rc.run_configuration(self.repo, None if "method" in doc else SPEC_REF,
                                         "fortran_cpu", self.config(doc), self.tmp / f"x{i}")
                self.assertIn("['3/2 (1.5)']", str(ctx.exception))
        # an observation the run no longer reaches
        self.assertIn("outside [t_start, t_end]", self.refused_method(
            self.method_cfg(inputs={"t_end": 1.25}), "x9"))

    def test_dt_on_a_node_without_step_rules_is_refused(self) -> None:
        self.certify()
        self.assertIn("states no Step rules", self.refused({"base_case": "m0", "dt": "0.25"}))

    def test_a_continuation_of_a_planned_run(self) -> None:
        self.certify_steps()
        cfg = {"base_case": "m0", "inputs": {"dmax": 0.125}}
        self.assertEqual(self.run_tool(cfg, "full"), 0)
        self.assertEqual(self._continue("full", 5, "cont", cfg), 0)
        self._assert_equal_runs("full", "cont", 5, 8)
        self.assertEqual(self.record("cont")["start_check"], "held")
        # another explicit step is another configuration
        self.assertIn("differs from this one", self.refused(
            {"base_case": "m0", "dt": "0.25"}, "x",
            restart_from=self._sample("full", 5)))

    def test_plan_case_rewrites_the_bound_entries_and_their_readers(self) -> None:
        """A loop bound to `derived` expressions: the count and the step become the plan's
        values, and a `derived` entry that reads them reads the plan's."""
        from fractions import Fraction

        from tools.primary_evidence import evaluate_case_inputs
        from tools.step_rules import StepRules
        ir, _binary = _Built.get("loop")
        ir = copy.deepcopy(ir)
        ir["drive"]["loop"]["n_step"] = "derived.n"
        for case in ir["case"]["test_case_set"]:
            case["derived"] = {"n": "ceil((inputs.t_end - inputs.t_start) / 0.25)",
                               "dt": "(inputs.t_end - inputs.t_start) / derived.n",
                               "half": "derived.dt / 2"}
        step = rc.StepInputs(StepRules((), (Fraction(1, 4), Fraction(1, 10)), None), {}, {})
        same, plan = rc.plan_case(ir, "m0", step, None)
        self.assertIs(same, ir)
        self.assertEqual(plan.n_step, 4)
        ir2, plan = rc.plan_case(ir, "m0", step, "0.1")
        values = evaluate_case_inputs(ir2)["m0"]
        self.assertEqual((values["derived.n"], values["derived.dt"], values["derived.half"]),
                         (10, 0.1, 0.05))
        self.assertEqual(ir["case"]["test_case_set"][0]["derived"]["n"],
                         "ceil((inputs.t_end - inputs.t_start) / 0.25)")
        # an explicit dt at the case's own count still writes the step it names: over 0.3 in
        # three steps the case's expression gives 0.09999999999999999, the request 0.1
        for case in ir["case"]["test_case_set"]:
            case["inputs"].update(t_start=0.0, t_end=0.3)
            case["derived"]["n"] = "3"
        self.assertEqual(evaluate_case_inputs(ir)["m0"]["derived.dt"], 0.09999999999999999)
        step = rc.StepInputs(StepRules((), (Fraction(1, 10),), None), {}, {})
        self.assertIs(rc.plan_case(ir, "m0", step, None)[0], ir)
        ir3, plan = rc.plan_case(ir, "m0", step, "0.1")
        self.assertEqual(plan.n_step, 3)
        self.assertEqual(evaluate_case_inputs(ir3)["m0"]["derived.dt"], 0.1)

    @staticmethod
    def shaped_ir(shape: str) -> dict[str, Any]:
        """The toy loop IR (m0: t 1 -> 2, 4 steps of 0.25, `dmax` 0.25) with `drive.loop`'s
        `n_step` and `dt` bound as the corpus binds them: `inputs` / `inputs` (the sample's
        time-update components); a `derived` alias of the count and the step an input
        (`mixed`, 53 of the SCALE Project's 55 loops); or `derived` aliases of both (`alias`,
        the other 2)."""
        ir = copy.deepcopy(_Built.get("loop")[0])
        for case in ir["case"]["test_case_set"]:
            case["inputs"].update(dmax=0.25, dt=0.25)
            case["derived"] = {"dt": "inputs.dt"} if shape == "inputs" else (
                {"n": "inputs.n_step", "dt": "inputs.dt"})
        if shape != "inputs":
            ir["drive"]["loop"]["n_step"] = "derived.n"
        if shape != "alias":
            ir["drive"]["loop"]["dt"] = "inputs.dt"
        return ir

    def test_an_exchange_interval_enters_the_plan(self) -> None:
        """Part 3: the plan lands on the interval the exchange's `argument` (`mode` here) is
        bound to in the case as overridden; an interval that is no number > 0 refuses the
        configuration, and a node without exchanges is planned as before."""
        from tools.step_rules import Exchange, StepRules
        ir = self.shaped_ir("inputs")
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["mode"] = 0.5
        for entry in ir["public_api"]["signatures"]:   # `mode` a real, as an interval is
            for arg in entry["signature"].get("args") or []:
                if arg["name"] == "mode":
                    arg["spec"] = {"type": "real"}
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {},
                             (Exchange("x", "mode", {}),))
        same, plan = rc.plan_case(ir, "m0", step, None)
        self.assertIs(same, ir)
        self.assertEqual(plan.n_step, 4)
        _ir2, payload, plan = rc.evaluate_configuration(ir, "m0", {"mode": 0.1}, step)
        self.assertEqual((plan.n_step, payload["inputs.n_step"]), (10, 10))
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(ir, "m0", {"mode": 0.1}, step, "0.25")
        self.assertIn("does not land on the exchange intervals", str(ctx.exception))
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(ir, "m0", {"mode": 0.0}, step)
        self.assertIn("exchange x: the interval inputs.mode is 0.0, not a number > 0",
                      str(ctx.exception))
        self.assertEqual(rc.plan_case(ir, "m0", step._replace(exchanges=()), None)[0], ir)
        # the record's interval and its step count, and the switch's second stage
        ir2, _payload, plan = rc.evaluate_configuration(ir, "m0", {"mode": 0.5}, step)
        step2 = step._replace(exchanges=(*step.exchanges, Exchange("y", None, {})))
        got = rc.exchange_intervals(ir2, "m0", step2, plan)
        self.assertEqual(got, {"x": {"interval": "1/2", "steps": 2},
                               "y": {"interval": None, "steps": None}})
        self.assertEqual(rc.exchange_intervals(ir2, "m0", None, plan), {})
        rec = {"couplings": {"exchanges": [{"id": "x", "interval": "1/2"}, {"id": "y"}]}}
        rc.check_switch_intervals(Path("p"), rec, [{"id": k, **v} for k, v in got.items()])
        for now, why in (([{"id": "x", "interval": "1/10"}], "interval 1/2 != 1/10"),
                         # an exchange this run holds no interval for (no Step rules)
                         ([{"id": "x", "interval": None}], "interval 1/2 != None")):
            with self.assertRaises(rc.ConfigurationRefused) as ctx:
                rc.check_switch_intervals(Path("p"), rec, now)
            self.assertIn(f"unavailable: exchange x: {why}", str(ctx.exception))

    def test_a_method_run_records_and_switches_on_its_evaluated_interval(self) -> None:
        """A certified method with Step rules and an exchange whose interval (`mode`) a
        configuration overrides: the record holds the run's interval and step count, not the
        base case's, and the second stage of a switch compares that value. Only the role is
        given (`couplings` reads the rest from the files)."""
        from tools.tests.orchestration_fixtures import EMPTY_DEPS_YAML, ensure_spec_entry
        spec = ("## 6. Parameters\n\n### 6.1 Step rules\n\n```yaml\ndt_max: 'inputs.dmax'\n"
                "```\n\n### 6.2 Exchanges\n\n```yaml\nexchanges:\n"
                "  - {id: x, argument: mode, to: dynamics}\n```\n")
        physics = self.repo / "spec" / "physics" / "toy" / "r1"
        physics.mkdir(parents=True)
        (physics / "physics.md").write_text("# toy physics\n")
        (physics / "tests.md").write_text("# shared\n")
        ensure_spec_entry(self.repo, NODE, controlled_spec=spec,
                          deps_yaml=EMPTY_DEPS_YAML + "  physics: {physics_id: toy, revision: 1}\n",
                          tests_md="# tests\n\n- experiment_cases: still = m0\n")
        catalog = self.repo / "spec" / "registry" / "spec_catalog.yaml"
        doc = yaml.safe_load(catalog.read_text())
        doc["physics"] = [{"physics_id": "toy", "revision": 1,
                           "physics_path": "spec/physics/toy/r1/physics.md",
                           "tests_path": "spec/physics/toy/r1/tests.md"}]
        catalog.write_text(yaml.safe_dump(doc, sort_keys=False))
        ir = self.shaped_ir("inputs")
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["mode"] = 0.5
        for entry in ir["public_api"]["signatures"]:
            for arg in entry["signature"].get("args") or []:
                if arg["name"] == "mode":
                    arg["spec"] = {"type": "real"}
        certify_harness(self.repo)
        self._certify_ir(ir, _Built.get("loop")[1])
        real = rc.couplings

        def run(member: str, out: str, **kw: Any) -> None:
            def with_role(repo: Path, ref: str) -> dict[str, Any]:
                got = real(repo, ref)
                got["roles"] = {"dynamics": member}
                return got
            with mock.patch.object(rc, "couplings", with_role):
                # the toy binary reads `mode` as an integer: the run fails after the record
                self.run_method(self.method_cfg(inputs={"mode": 0.25}), out, **kw)

        run("problem/a@0.1.0", "a")
        self.assertEqual(self.record("a")["couplings"]["exchanges"],
                         [{"id": "x", "keys": {"to": "dynamics"}, "interval": "1/4",
                           "steps": 1}])
        run("problem/b@0.1.0", "b", switch_from=self.tmp / "a")
        self.assertEqual(self.record("b")["switch_from"]["result"], "matched")
        # an earlier run at the base case's interval is not this run's
        rec = self.record("a")
        rec["couplings"]["exchanges"][0]["interval"] = "1/2"
        (self.tmp / "a" / rc.RUN_RECORD).write_text(json.dumps(rec))
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            run("problem/b@0.1.0", "c", switch_from=self.tmp / "a")
        self.assertIn("unavailable: exchange x: interval 1/2 != 1/4", str(ctx.exception))

    def test_step_inputs_carry_the_node_s_exchanges(self) -> None:
        from tools.step_rules import Exchange
        node = self.repo / "spec" / "problem" / "ex"
        node.mkdir(parents=True)
        (node / "deps.yaml").write_text("dependencies: {}\n")
        (node / "tests.md").write_text("# tests\n")
        (node / "controlled_spec.md").write_text(
            "## 6. P\n### 6.1 Step rules\n```yaml\ndt_choices: [\"1\"]\n```\n"
            "### 6.2 Exchanges\n```yaml\nexchanges:\n  - id: x\n    argument: k\n```\n")
        got = rc.step_inputs(self.repo, "spec/problem/ex")
        self.assertEqual(got.exchanges, (Exchange("x", "k", {}),))
        (node / "controlled_spec.md").write_text(
            "## 6. P\n### 6.1 Step rules\n```yaml\ndt_choices: [\"1\"]\n```\n"
            "### 6.2 Exchanges\n```yaml\n- x\n```\n")
        with self.assertRaises(rc.ConfigurationRefused):
            rc.step_inputs(self.repo, "spec/problem/ex")

    def test_t_end_moves_the_plan_on_each_binding_shape(self) -> None:
        """The plan reads the overridden span before the case's own step pair is checked
        against it, so `t_end` is overridden on a node whose loop binds both to inputs."""
        from tools.step_rules import StepRules
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {})
        for shape, n_key in (("inputs", "inputs.n_step"), ("mixed", "derived.n"),
                             ("alias", "derived.n")):
            with self.subTest(shape=shape):
                ir = self.shaped_ir(shape)
                for dt, n in ((None, 8), ("0.125", 16)):
                    _ir2, payload, plan = rc.evaluate_configuration(
                        ir, "m0", {"t_end": 3.0}, step, dt)
                    self.assertEqual((plan.n_step, payload[n_key]), (n, n))
                    self.assertEqual(payload["inputs.t_end"], 3.0)
                # the base case alone is planned: another case's own pair is not asked
                self.assertEqual(rc.plan_case(ir, "m0", step, None)[1].n_step, 4)
                # a t_end the plan keeps the count over: the step is the plan's, not the case's
                ir = self.shaped_ir(shape)
                for case in ir["case"]["test_case_set"]:
                    case["inputs"]["dmax"] = 0.3
                _ir2, payload, plan = rc.evaluate_configuration(ir, "m0", {"t_end": 2.1}, step)
                self.assertEqual((plan.n_step, payload[n_key]), (4, 4))
                self.assertEqual(payload["derived.dt" if shape == "alias" else "inputs.dt"],
                                 float(plan.dt))

    def test_the_plan_reads_the_times_off_a_stand_in_loop(self) -> None:
        """A span that is not positive is the plan's refusal, in its words (a stand-in step
        over the span itself was refused by the evaluator as a step that is not > 0, naming
        the stand-in)."""
        from tools.step_rules import StepRules
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {})
        for t_start in (2.0, 3.0):
            with self.subTest(t_start=t_start):
                with self.assertRaises(rc.ConfigurationRefused) as ctx:
                    rc.evaluate_configuration(self.shaped_ir("inputs"), "m0",
                                              {"t_start": t_start}, step)
                self.assertIn(f"t_end 2.0 is not after t_start {t_start!r}", str(ctx.exception))

    def test_the_step_inputs_bound_to_the_loop_are_not_overridden(self) -> None:
        from tools.step_rules import StepRules
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {})
        for path in ("dt", "n_step"):
            with self.subTest(path=path):
                with self.assertRaises(rc.ConfigurationRefused) as ctx:
                    rc.evaluate_configuration(self.shaped_ir("inputs"), "m0", {path: 0.5}
                                              if path == "dt" else {path: 2}, step)
                self.assertIn(f"inputs.{path} is the step count or the step",
                              str(ctx.exception))

    def test_an_override_of_an_alias_of_the_step_is_refused_not_discarded(self) -> None:
        """`derived.n: inputs.n_step`, `derived.dt: inputs.dt`: where the plan rewrites the
        pair, an override the aliases alone read would not run, and is refused."""
        from fractions import Fraction

        from tools.step_rules import StepRules
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {})
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(self.shaped_ir("alias"), "m0",
                                      {"dt": 0.125, "n_step": 8}, step)
        self.assertIn("inputs.dt: the run is the same with and without it", str(ctx.exception))
        # an alias override where the kept case's step is an ulp off the plan's: over 0.3 in
        # three steps the case gives 0.09999999999999999, the rewritten one 0.1
        ir = self.shaped_ir("alias")
        for case in ir["case"]["test_case_set"]:
            case["inputs"].update(t_start=0.0, t_end=0.3, n_step=3)
            case["derived"]["dt"] = "(inputs.t_end - inputs.t_start) / derived.n"
        choices = rc.StepInputs(StepRules((), (Fraction(1, 10),), None), {}, {})
        self.assertEqual(rc.evaluate_configuration(ir, "m0", {}, choices)[1]["derived.dt"],
                         0.09999999999999999)
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(ir, "m0", {"n_step": 6}, choices)
        self.assertIn("inputs.n_step: the run is the same with and without it",
                      str(ctx.exception))
        # an override the plan moves the step by, beside one that changes nothing
        ir = copy.deepcopy(_Built.get("loop")[0])
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["dmax"] = 0.25
            case["derived"]["dt"] = "(inputs.t_end - inputs.t_start) / inputs.n_step"
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(ir, "m0", {"dmax": 0.125, "unused": 8}, step)
        self.assertIn("inputs.unused: the run is the same with and without it",
                      str(ctx.exception))

    def test_an_override_only_the_rewritten_count_reads_is_refused(self) -> None:
        """The sample's chain (`n = ceil(span / derived.raw)`, `raw` reading `inputs.cfl`, which
        the rules do not read): the plan rewrites `n` and `dt`, `raw` reaches no key of the case
        file, and an override of `cfl` would not run."""
        from tools.step_rules import StepRules
        ir = copy.deepcopy(_Built.get("loop")[0])
        ir["drive"]["loop"]["n_step"] = "derived.n"
        for case in ir["case"]["test_case_set"]:
            case["inputs"].update(dmax=0.25, cfl=1.0)
            case["derived"] = {"raw": "inputs.cfl * 0.25",
                               "n": "ceil((inputs.t_end - inputs.t_start) / derived.raw)",
                               "dt": "(inputs.t_end - inputs.t_start) / derived.n"}
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {})
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(ir, "m0", {"cfl": 0.5}, step)
        self.assertIn("inputs.cfl: the run is the same with and without it", str(ctx.exception))
        # the rules reading it, it moves the plan
        step = rc.StepInputs(StepRules((), None, "inputs.dmax * inputs.cfl"), {}, {})
        self.assertEqual(rc.evaluate_configuration(ir, "m0", {"cfl": 0.5}, step)[2].n_step, 8)

    def test_the_derived_entries_the_case_file_reaches(self) -> None:
        """From each `derived.*` key of the case file, through the `derived` entries their
        expressions read; an entry nothing reaches (a raw step the plan cut) is left out."""
        derived = {"k": "min(inputs.a, inputs.b)", "m": "derived.k * 2", "raw": "inputs.c",
                   "n": "derived.raw"}
        self.assertEqual(set(rc._reached_derived(derived, {"derived.m": 1, "inputs.a": 1})),
                         {"m", "k"})
        self.assertEqual(rc._reached_derived(derived, {"inputs.a": 1}), {})

    def test_an_override_the_plan_admits_no_step_without_is_needed(self) -> None:
        """`t_end` read through the step it is the end of (`te = t_start + n * dt`, `dt =
        duration / n`): once the plan rewrites the pair, `duration` is read by no name, and
        the leave-one-out without it meets the plan's refusal, which keeps it."""
        from tools.step_rules import StepRules
        ir = self.shaped_ir("alias")
        for case in ir["case"]["test_case_set"]:
            case["inputs"]["duration"] = 1.0
            case["derived"] = {"n": "inputs.n_step", "dt": "inputs.duration / derived.n",
                               "te": "inputs.t_start + derived.n * derived.dt"}
        ir["drive"]["loop"]["t_end"] = "derived.te"
        step = rc.StepInputs(StepRules((), None, "inputs.dmax"), {}, {})
        _ir2, payload, plan = rc.evaluate_configuration(ir, "m0", {"duration": 1.5}, step,
                                                        "0.15")
        self.assertEqual((plan.n_step, payload["derived.n"]), (10, 10))

    def test_an_input_of_the_rules_counts_where_it_moves_the_plan(self) -> None:
        """Through an intermediate as through `dt_max`: the override that moves the plan runs,
        and under an explicit `dt`, which the plan takes whatever the input, it changes
        nothing and is refused."""
        self.certify_steps("intermediates: {m: 'inputs.dmax * 1.0'}\ndt_max: 'derived.m'\n")
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": {"dmax": 0.125}}), 0)
        self.assertEqual(self.case_file("out")["inputs.n_step"], 8)
        self.assertIn("the run is the same with and without it", self.refused(
            {"base_case": "m0", "inputs": {"dmax": 0.5}, "dt": "0.125"}, "x"))
        # needed for the explicit step, which exceeds dt_max without it
        self.assertEqual(self.run_tool(
            {"base_case": "m0", "inputs": {"dmax": 0.5}, "dt": "0.5"}, "big"), 0)
        self.assertEqual(self.case_file("big")["inputs.n_step"], 2)

    def test_an_intermediate_under_dt_choices_reads_nothing(self) -> None:
        """The plan evaluates no intermediate under `dt_choices`: an input only one of them
        names changes nothing, and is refused as such."""
        from fractions import Fraction

        from tools.step_rules import StepRules
        step = rc.StepInputs(StepRules((("q", "inputs.unused * 1.0"),), (Fraction(1, 4),),
                                       None), {}, {})
        ir = self.shaped_ir("inputs")
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            rc.evaluate_configuration(ir, "m0", {"unused": 8}, step)
        self.assertIn("inputs.unused: the run is the same with and without it",
                      str(ctx.exception))



_SESSION_PIDS = rc._session_pids

#: A stand-in for `mpirun -n <N> <argv>` shaped as Open MPI 5 was measured to be (issue #865
#: Part 5): it starts N ranks, each in a process group of its own and in the launcher's
#: session, and waits for them (no `exec`: a launcher that is its rank would die with a
#: process group's kill and hide the defect). Each rank's group is set in the child
#: (`setpgrp`), which Python 3.10, CI's interpreter, admits (`process_group=` is 3.11).
#: `FAKE_MPIRUN_ON_TERM` is `forward` (SIGTERM is passed on to the ranks, noted in
#: `forwarded`, and the launcher exits when they have) or `abandon` (the launcher exits at once and leaves its ranks). The handler signals and does
#: not wait: the main thread's wait holds the lock a second `Popen.wait` would block on.
_FAKE_MPIRUN = """\
import os, signal, subprocess, sys
assert sys.argv[1] == "-n"
n, argv = int(sys.argv[2]), sys.argv[3:]
ranks = []


def on_term(*_):
    if os.environ.get("FAKE_MPIRUN_ON_TERM") != "forward":
        os._exit(143)
    for r in ranks:
        os.kill(r.pid, signal.SIGTERM)
    open("forwarded", "w").close()


signal.signal(signal.SIGTERM, on_term)
with open("launcher.pid", "w") as f:
    f.write(str(os.getpid()))
for i in range(n):
    ranks.append(subprocess.Popen(argv, env={**os.environ, "FAKE_RANK": str(i)},
                                  preexec_fn=os.setpgrp))
sys.exit(max(r.wait() for r in ranks))
"""

#: A rank that reaches its end: rank 0 writes the final capture and the harness's record of
#: the run's parallelism; every rank notes the grid it was given.
_RANK_ENDS = (b'#!/bin/sh\necho "$SPEC2SCIENCE_PROCESS_GRID" > grid$FAKE_RANK.txt\n'
              b'[ "$FAKE_RANK" = 0 ] || exit 0\n'
              b'echo \'{"parallelism": {"mpi_ranks": 4, "process_grid": [2, 2], '
              b'"threads_per_rank": 1}}\' > perf.json\n' + FINAL)
#: A rank that runs until it is killed.
_RANK_WAITS = b"#!/bin/sh\necho $$ > rank$FAKE_RANK.pid\nexec tail -f /dev/null\n"


class LauncherRunConfigurationTest(unittest.TestCase):
    """`run_configuration` on a target whose parallel backend declares a launcher (issue #865
    Part 5): the toy node certified for `fortran_cpu_mpi` (4 ranks, grid (2, 2)) over a
    certified MPI harness, its binary a script, `mpirun` the stand-in above, first on PATH."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        fake = self.tmp / "fakebin"
        fake.mkdir()
        (fake / "mpirun").write_text(f"#!{sys.executable}\n{_FAKE_MPIRUN}")
        (fake / "mpirun").chmod(0o755)
        env = mock.patch.dict(os.environ, {"PATH": f"{fake}:{os.environ.get('PATH', '')}",
                                           "FAKE_MPIRUN_ON_TERM": "forward"})
        env.start()
        self.addCleanup(env.stop)
        grace = mock.patch.object(rc, "_TERM_GRACE_SEC", 2.0)
        grace.start()
        self.addCleanup(grace.stop)

    def certify(self, script: bytes, ir: dict[str, Any] | None = None,
                node: str = NODE) -> None:
        from tools.target_profile import load_target_profile
        harness = "harness_fortran_cpu_mpi"
        mpi = load_target_profile(SAMPLE_ROOT, "fortran_cpu_mpi")
        certify_node(self.repo, "orch_harness", f"infrastructure/{harness}@0.7.0",
                     ir_id="harness-mpi_20260101_001", pipeline_id="harness-mpi_20260101_001",
                     reserve=False, target=mpi,
                     ir_text=yaml.safe_dump({"public_api": {"signatures": _mpi_signatures()}}),
                     model_text=(Path(__file__).parent / "data" / "driver_e2e" / "mpi"
                                 / f"{harness}_model.f90").read_text())
        refs = certify_node(self.repo, "orch_seed", node, target=mpi,
                            ir_text=yaml.safe_dump(ir or _Built.get("loop")[0]),
                            exe_bytes=script, ir_id="drv-toy_20260101_001",
                            pipeline_id="drv-toy_20260101_001")
        (self.repo / refs["exe_ref"]).chmod(0o755)
        meta = self.repo / refs["binary_meta"]
        doc = json.loads(meta.read_text())
        doc["environment"] = {"build_site": {"site": "local", "host": None}}
        meta.write_text(json.dumps(doc))

    def run_tool(self, doc: Any, out: str = "out", spec_ref: str = SPEC_REF, **kw: Any) -> int:
        config = self.tmp / f"{out}.yaml"
        config.write_text(yaml.safe_dump(doc))
        return rc.run_configuration(self.repo, spec_ref, "fortran_cpu_mpi", config,
                                    self.tmp / out, **kw)

    def record(self, out: str = "out") -> dict[str, Any]:
        return json.loads((self.tmp / out / rc.RUN_RECORD).read_text())

    def test_the_run_is_under_the_launcher_in_the_certified_shape(self) -> None:
        """The launcher target is selected (it was refused before Part 5); the command starts
        with the launcher and the certified shape's ranks and no trace, every rank gets the
        certified grid, and the record carries the site, the shape and what the harness
        reported."""
        self.certify(_RANK_ENDS)
        self.assertEqual(self.run_tool({"base_case": "m0"}), 0, self.record())
        rec = self.record()
        self.assertEqual(rec["command"][:3], ["mpirun", "-n", "4"])
        self.assertTrue(rec["command"][3].endswith("drv_toy_runner"))
        self.assertEqual(rec["launch_env"], {"SPEC2SCIENCE_PROCESS_GRID": "2,2"})
        for i in range(4):
            self.assertEqual((self.tmp / "out" / f"grid{i}.txt").read_text(), "2,2\n")
        self.assertEqual(rec["execution"], {
            "site": "local", "grid": [2, 2], "distributed": False,
            "shape": {"label": "certified", "ranks": 4, "process_grid": [2, 2],
                      "threads_per_rank": 1, "block_size": None},
            "observed": {"mpi_ranks": 4, "process_grid": [2, 2], "threads_per_rank": 1}})
        self.assertEqual(rec["binary_pgid"],
                         int((self.tmp / "out" / "launcher.pid").read_text()))

    def test_a_split_base_whose_override_cannot_be_split_is_refused(self) -> None:
        """The driver splits by the base's row of Build's table: a base split on (2, 2) whose
        override leaves too few cells for 2 ranks x min_block is refused before anything is
        written; the base itself runs, recorded as split."""
        ir = copy.deepcopy(_Built.get("loop")[0])
        ir["drive"]["distribute"] = {"axes": [{"name": "x", "cells": "inputs.n_step",
                                               "min_block": 2}]}
        self.certify(_RANK_ENDS, ir)
        self.assertEqual(self.run_tool({"base_case": "m0"}), 0, self.record())
        self.assertTrue(self.record()["execution"]["distributed"])
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            self.run_tool({"base_case": "m0", "inputs": {"n_step": 2, "t_end": 1.5}}, "o2")
        self.assertIn("axis x: inputs.n_step = 2 is below 2 rank(s) x min_block 2",
                      str(ctx.exception))
        self.assertFalse((self.tmp / "o2").exists())

    def test_the_ghost_check_reaches_a_problem_and_not_a_component(self) -> None:
        """The node's kind is the selection's: on a `problem` a block (4 cells on 2 ranks)
        narrower than the overridden ghost width is refused; the same override on a
        `component` runs. Kills the call site passing a constant."""
        ir = copy.deepcopy(_Built.get("loop")[0])
        ir["drive"]["distribute"] = {"axes": [{"name": "x", "cells": "inputs.n_step",
                                               "ghost": "inputs.every", "min_block": 1}]}
        override = {"base_case": "m0", "inputs": {"every": 3}}
        self.certify(_RANK_ENDS, ir)
        self.assertEqual(self.run_tool(override, "component"), 0, self.record("component"))
        self.repo = self.tmp / "problem_repo"   # the catalog names one kind per spec id
        self.repo.mkdir()
        self.certify(_RANK_ENDS, ir, node="problem/drv_toy@0.1.0")
        with self.assertRaises(rc.ConfigurationRefused) as ctx:
            self.run_tool(override, "problem", spec_ref="spec/problem/drv_toy")
        self.assertIn("narrower than the ghost width inputs.every = 3", str(ctx.exception))

    def test_a_replicated_base_runs_replicated_whatever_its_overrides(self) -> None:
        """The record's `distributed` is the base's row (what the driver does), not the
        overridden case's: with min_block 3, 4 cells replicate on 2 ranks and 8 would split."""
        ir = copy.deepcopy(_Built.get("loop")[0])
        ir["drive"]["distribute"] = {"axes": [{"name": "x", "cells": "inputs.n_step",
                                               "min_block": 3}]}
        self.certify(_RANK_ENDS, ir)
        self.assertEqual(self.run_tool({"base_case": "m0", "inputs": {"n_step": 8,
                                                                       "t_end": 3.0}}), 0)
        self.assertFalse(self.record()["execution"]["distributed"])

    def _stopped(self, mode: str) -> dict[str, Any]:
        """A run of four waiting ranks stopped at a 3 s timeout under launcher ``mode``; the
        session it ran in has no live process afterwards."""
        os.environ["FAKE_MPIRUN_ON_TERM"] = mode
        self.certify(_RANK_WAITS)
        out = self.tmp / "out"
        pids: list[int] = []
        self.addCleanup(_reap, pids)
        real_run = rc._run

        def run(cmd: Any, cwd: Any, env: Any, timeout: Any, started: Any) -> Any:
            def ranks_up(pid: int) -> None:
                started(pid)
                # every rank is up before the bound starts
                deadline = time.monotonic() + 30
                while len(list(out.glob("rank*.pid"))) < 4 and time.monotonic() < deadline:
                    time.sleep(0.02)
                time.sleep(0.2)   # each rank's `exec`
                pids.extend(int(p.read_text()) for p in out.glob("rank*.pid"))
            return real_run(cmd, cwd, env, timeout, ranks_up)
        with mock.patch.object(rc, "_run", run):
            code = self.run_tool({"base_case": "m0"}, timeout_sec=3.0)
        self.assertEqual(code, rc.EXIT_RAN_FAILED)
        rec = self.record()
        self.assertEqual(len(pids), 4)
        # the module's function, not a row's patch of it (one sends a signal)
        self.assertEqual(_SESSION_PIDS(rec["binary_pgid"]), [])
        for pid in pids:
            self.assertFalse(_alive(pid), pid)
        return rec

    def test_the_timeout_stops_the_launcher_s_ranks(self) -> None:
        """Each rank is in a process group of its own: a process group's kill would leave all
        four. The launcher is asked first (SIGTERM, which it passes on and exits on, inside
        the grace). Kills `_kill` back on `killpg`, and a `_kill` that sends SIGKILL alone."""
        rec = self._stopped("forward")
        self.assertTrue(rec["timed_out"])
        self.assertTrue((self.tmp / "out" / "forwarded").is_file())

    def test_ranks_a_launcher_killed_from_outside_leaves_are_killed(self) -> None:
        """A launcher killed from outside (`kill -9`, the OOM killer) ends the wait with its
        ranks still running: they are killed before the record says the run ended (a review
        finding, round 1). Kills dropping the sweep after the wait."""
        self.certify(_RANK_WAITS)
        out = self.tmp / "out"
        pids: list[int] = []
        self.addCleanup(_reap, pids)
        real_run = rc._run

        def run(cmd: Any, cwd: Any, env: Any, timeout: Any, started: Any) -> Any:
            def kill_launcher(pid: int) -> None:
                started(pid)
                deadline = time.monotonic() + 30
                while len(list(out.glob("rank*.pid"))) < 4 and time.monotonic() < deadline:
                    time.sleep(0.02)
                time.sleep(0.2)   # each rank's `exec`
                pids.extend(int(p.read_text()) for p in out.glob("rank*.pid"))
                os.kill(pid, signal.SIGKILL)
            return real_run(cmd, cwd, env, timeout, kill_launcher)
        with mock.patch.object(rc, "_run", run):
            self.assertEqual(self.run_tool({"base_case": "m0"}, timeout_sec=60.0),
                             rc.EXIT_RAN_FAILED)
        rec = self.record()
        self.assertEqual((rec["exit_status"], rec["timed_out"]), (-9, False))
        self.assertEqual(len(pids), 4)
        self.assertEqual(rc._session_pids(rec["binary_pgid"]), [])
        for pid in pids:
            self.assertFalse(_alive(pid), pid)

    def test_ranks_a_launcher_leaves_on_sigterm_are_killed(self) -> None:
        """A launcher that exits on SIGTERM without stopping its ranks: they are killed by
        the session's SIGKILL. Kills dropping that step."""
        self.assertTrue(self._stopped("abandon")["timed_out"])

    def test_a_leader_that_ignores_sigterm_is_killed_after_the_grace(self) -> None:
        """The wait for the leader is bounded: one that ignores SIGTERM is killed with the
        rest of its session. `_kill` runs in a thread joined with a bound, so an unbounded
        wait fails the row instead of hanging it. Kills `proc.wait()` without its timeout."""
        leader = subprocess.Popen(
            [sys.executable, "-c",
             ("import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
              "print('up', flush=True); signal.pause()")],
            start_new_session=True, stdout=subprocess.PIPE, text=True)
        self.addCleanup(_reap_proc, leader)
        self.assertEqual(leader.stdout.readline().strip(), "up")
        leader.stdout.close()
        with mock.patch.object(rc, "_TERM_GRACE_SEC", 0.5):
            worker = threading.Thread(target=rc._kill, args=(leader,), daemon=True)
            worker.start()
            worker.join(timeout=20)
        self.assertFalse(worker.is_alive())
        self.assertEqual(leader.returncode, -signal.SIGKILL)

    def test_a_signal_while_the_session_is_stopped_does_not_cut_it_short(self) -> None:
        """A second signal (another Ctrl-C) while `_kill` runs is held until the session is
        empty, then ends the tool. Kills dropping the signal block in `_kill`."""
        real = rc._session_pids

        def interrupted(sid: int) -> list[int]:
            signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
            return real(sid)
        with mock.patch.object(rc, "_session_pids", interrupted), \
                self.assertRaises(rc.Terminated):
            self._stopped("abandon")
        rec = self.record()
        self.assertEqual(rec["status"], "interrupted")
        self.assertEqual(real(rec["binary_pgid"]), [])

    def test_a_session_is_alive_while_any_of_its_processes_is_not_a_zombie(self) -> None:
        """The leader dead and a rank alive is a live session; a session whose only process
        is a zombie is not. Kills dropping the zombie exclusion and reading the leader
        alone."""
        zombie = subprocess.Popen(["true"], start_new_session=True)
        self.addCleanup(_reap_proc, zombie)
        deadline = time.monotonic() + 10
        while Path(f"/proc/{zombie.pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z" \
                and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(rc._session_alive(zombie.pid))
        zombie.wait()
        # a leader that started a rank in a process group of its own, and exited
        leader = subprocess.Popen(
            [sys.executable, "-c",
             # the rank's stdout is not the pipe: `tail -f` exits about 1 s after its
             # output pipe's reader closes (measured), which raced the assertions below
             ("import os, subprocess; p = subprocess.Popen(['tail', '-f', '/dev/null'], "
              "preexec_fn=os.setpgrp, stdout=subprocess.DEVNULL); print(p.pid, flush=True)")],
            start_new_session=True, stdout=subprocess.PIPE, text=True)
        rank = int(leader.stdout.readline())
        self.addCleanup(_reap, [rank])
        leader.wait()
        leader.stdout.close()
        self.assertTrue(rc._session_alive(leader.pid))
        self.assertEqual(rc._session_pids(leader.pid), [rank])
        os.kill(rank, signal.SIGKILL)
        self.assertFalse(_alive(rank))
        self.assertFalse(rc._session_alive(leader.pid))


def _mpi_signatures() -> list[dict[str, Any]]:
    """The certified MPI harness's `public_api.signatures`, synthesized from the block the
    driver is rendered against."""
    from tools.backends.language.fortran.runner import harness_interface_block
    from tools.backends.language.fortran.signatures import parse_signatures_from_fortran
    from tools.tests.target_fixtures import provides_for
    harness = "harness_fortran_cpu_mpi"
    struct = parse_signatures_from_fortran(
        harness_interface_block(harness, provides_for(harness)))
    return [{"symbol": s["name"], "signature": s}
            for s in [*struct["procedures"], *struct["types"]]]


def _axis_ir(axes: list[dict[str, Any]], **inputs: Any) -> dict[str, Any]:
    return {"drive": {"distribute": {"axes": axes}},
            "case": {"test_case_set": [{"case_id": "b", "inputs": inputs}]}}


class DistributionRefusalTest(unittest.TestCase):
    """`run_configuration.distribution_refusal` (issue #865 Part 5, plan §2.2): the base IR's
    row against the overridden one, on the certified grid."""

    X: ClassVar[dict[str, Any]] = {"name": "x", "cells": "inputs.nx", "ghost": "inputs.hx",
                                   "min_block": 2}

    def refusal(self, base: dict[str, Any], run: dict[str, Any], grid: tuple[int, int] = (2, 2),
                problem: bool = True) -> str | None:
        return rc.distribution_refusal(_axis_ir([self.X], **base), _axis_ir([self.X], **run),
                                       "b", grid, problem)

    def test_a_split_base_and_an_unsplittable_run_is_refused_naming_the_axis(self) -> None:
        why = self.refusal({"nx": 8, "hx": 2}, {"nx": 3, "hx": 2})
        self.assertIn("axis x: inputs.nx = 3 is below 2 rank(s) x min_block 2", why)
        self.assertIn("base case b is split", why)

    def test_an_extent_not_overridden_with_its_cells_is_named(self) -> None:
        axis = {**self.X, "extended": "inputs.ex"}
        why = rc.distribution_refusal(_axis_ir([axis], nx=8, hx=2, ex=12),
                                      _axis_ir([axis], nx=10, hx=2, ex=12), "b", (2, 2), False)
        self.assertIn("inputs.ex = 12 is not inputs.nx + 2 * inputs.hx = 14 "
                      "(override inputs.ex too)", why)

    def test_a_problem_block_narrower_than_its_ghost_is_refused(self) -> None:
        # nx 5 on 2 ranks: blocks 3 and 2
        why = self.refusal({"nx": 8, "hx": 2}, {"nx": 5, "hx": 3})
        self.assertIn("axis x: the smallest block, inputs.nx // 2 = 2, is narrower than the "
                      "ghost width inputs.hx = 3", why)
        self.assertIsNone(self.refusal({"nx": 8, "hx": 2}, {"nx": 6, "hx": 3}))
        self.assertIsNone(self.refusal({"nx": 8, "hx": 2}, {"nx": 5, "hx": 2}))

    def test_a_component_s_margin_is_not_compared_with_its_block(self) -> None:
        self.assertIsNone(self.refusal({"nx": 8, "hx": 2}, {"nx": 5, "hx": 3}, problem=False))

    def test_an_axis_on_one_rank_is_not_compared_with_its_ghost(self) -> None:
        """On grid (2, 1) the case is split along x and whole along y: y's 2 cells under a
        ghost of 3 are no block boundary. Kills dropping the one-rank skip."""
        y = {"name": "y", "cells": "inputs.ny", "ghost": "inputs.hy", "min_block": 1}
        base = _axis_ir([self.X, y], nx=8, hx=2, ny=2, hy=3)
        self.assertIsNone(rc.distribution_refusal(base, copy.deepcopy(base), "b", (2, 1), True))

    def test_a_replicated_base_and_one_process_say_nothing(self) -> None:
        # base replicated (too few cells), run splittable: the driver replicates it
        self.assertIsNone(self.refusal({"nx": 3, "hx": 2}, {"nx": 8, "hx": 2}))
        self.assertIsNone(self.refusal({"nx": 8, "hx": 2}, {"nx": 1, "hx": 9}, grid=(1, 1)))


def _reap_proc(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait()


def _reap_file(path: Path) -> None:
    try:
        _reap([int(path.read_text())])
    except (OSError, ValueError):
        pass


def _reap(pids: list[int]) -> None:
    """Kill what a row started, whether it passed or not."""
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _alive(pid: int) -> bool:
    """Whether ``pid`` names a live process that is no zombie, after a bounded settle (a kill
    is delivered asynchronously)."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            return False
        if state == "Z":
            return False
        time.sleep(0.05)
    return True


if __name__ == "__main__":
    unittest.main()

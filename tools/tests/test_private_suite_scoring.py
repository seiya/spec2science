"""Scoring and calibration of a private suite (issue #788 §2 PR-2): `Conductor.
_private_suite_score` (what it builds and runs, confined, and how it judges with the reference
values the run never sees), `Conductor.calibrate_private_suite` (each control's bundle assembled
as a leaf's tree is, held to its declaration, and the record kept under its key), the key's
members, and `tools/calibrate_suite.py`'s refusals.

The build-runtime library's two entry points are replaced as in
`test_workshop_tree.WrapperSelfTestTests`: a "compile" that copies the source tree's model file
— a Python loop driver (`test_execute_at_site._LOOP_RUNNER`) — to the binary, and a "run" that
runs the composed command with that interpreter. `_host_run` itself runs, so the confinement
head is rendered and the run directory is scanned; the real sandbox is `test_bwrap_simulation`'s.
The flux and harness calibrations against real compilers are the PR's real-machine record.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

import tools.workflow_conductor as wc
from tools import private_suite as ps
from tools.tests.target_fixtures import FORTRAN_CPU, SAMPLE_ROOT
from tools.tests.test_execute_at_site import _LOOP_RUNNER
from tools.tests.test_workshop_tree import _dev_cases, _self_test_ir

MODEL = "x_model.f90"
LANG = str(FORTRAN_CPU.toolchain["language"])
NODE = "problem/x@0.1.0"
SPEC = "spec/problem/x"
#: A bound no fixture input holds: finding it in what the run is handed is a leak.
SECRET = 97.123


def _suite_doc(*, cap: float = SECRET) -> dict[str, Any]:
    """One private case `d0` (driven as `m0`) whose `u` is judged against the reference bound
    `u_cap`, beside the loop's step-count predicate, and two controls: the correct driver, and
    one that runs a step short and must fail the test."""
    dev = yaml.safe_load(_dev_cases())
    return {
        "cases": dev["cases"],
        "tests": [{"test_id": "p_u", "expected_outcome": "pass", "target_cases": ["d0"],
                   "quantities": ["u_bound", "run.n_step"]}],
        "predicates": [
            {"test_id": "p_u", "quantity": "u_bound", "target_cases": ["d0"],
             "expr": "max(final.u) - inputs.u_cap", "op": "le", "value": 0, "per_case": True},
            {"test_id": "p_u", "quantity": "run.n_step", "target_cases": ["d0"],
             "expr": "final.step - inputs.n_step", "op": "eq", "value": 0, "per_case": True}],
        "reference": {"d0": {"u_cap": cap}},
        "controls": {LANG: [
            {"id": "correct", "sources": ["correct/bundle.yaml", f"correct/{MODEL}"]},
            {"id": "short", "sources": ["short/bundle.yaml", f"short/{MODEL}"],
             "fails": ["p_u"]}]},
    }


#: A driver that stops one step short of `inputs.n_step`.
_SHORT = _LOOP_RUNNER.replace('n, dt, t0, every = d["inputs.n_step"]',
                              'n, dt, t0, every = d["inputs.n_step"] - 1')
#: A driver that exits non-zero.
_CRASH = _LOOP_RUNNER.replace("for c in cases:\n", "sys.exit(3)\nfor c in cases:\n", 1)
_MANIFEST = yaml.safe_dump({"files": [{"logical_path": MODEL}]})


class _Node(unittest.TestCase):
    """A scratch Project holding the node's IR (`_self_test_ir`) and its suite, a Conductor for
    FORTRAN_CPU at the local site, and the library's entry points replaced."""

    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.repo = Path(td.name)
        self.conductor = wc.Conductor(repo_root=self.repo, orchestration_id="o",
                                      orchestration_agent_run_id="o", env={},
                                      target_profile=FORTRAN_CPU)
        self.refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                                target_id=FORTRAN_CPU.target_id)
        self.ir = _self_test_ir()
        ir_dir = self.repo / self.refs.ir_ref
        ir_dir.mkdir(parents=True)
        (ir_dir / "spec.ir.yaml").write_text(yaml.safe_dump(self.ir, sort_keys=False))
        self.builds: list[dict[str, Any]] = []
        self.runs: list[dict[str, Any]] = []
        self.host_runs: list[dict[str, Any]] = []
        for name, value in (("_closure_libraries", lambda refs: []),
                            ("_stage_dependency_sources",
                             lambda refs, obj_dir, *, phase: []),
                            ("_host_run_roots", lambda tc, libraries, launch=None: ())):
            patcher = mock.patch.object(self.conductor, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        real_host_run = self.conductor._host_run

        def host_run(tool, payload, **kw):
            self.host_runs.append({"payload": payload, **kw})
            return real_host_run(tool, payload, **kw)

        patcher = mock.patch.object(self.conductor, "_host_run", side_effect=host_run)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("tool_compile_project", self.compile_project),
                            ("tool_run_program", self.run_program)):
            patcher = mock.patch(f"tools.build_runtime.{name}", value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def compile_project(self, args: dict[str, Any]) -> dict[str, Any]:
        self.builds.append(dict(args))
        src = Path(args["project_dir"])
        if "BROKEN" in (src / MODEL).read_text():
            return {"ok": False, "return_code": 2, "stdout": "", "stderr": "x_model: error",
                    "command_id": f"build-{len(self.builds)}"}
        bin_dir = next(Path(a.split("=", 1)[1]) for a in args["extra_args"]
                       if a.startswith("BINDIR="))
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / f"{self.refs.spec_id}_runner").write_text((src / MODEL).read_text())
        return {"ok": True, "return_code": 0, "stdout": "", "stderr": "",
                "command_id": f"build-{len(self.builds)}"}

    def run_program(self, args: dict[str, Any]) -> dict[str, Any]:
        self.runs.append(dict(args))
        proc = subprocess.run([sys.executable, *args["command"]], cwd=args["project_dir"],
                              capture_output=True, text=True, env=dict(os.environ), check=False)
        return {"ok": proc.returncode == 0, "return_code": proc.returncode,
                "stdout": proc.stdout, "stderr": proc.stderr,
                "command_id": f"run-{len(self.runs)}"}

    def write_suite(self, doc: dict[str, Any] | None = None,
                    controls: dict[str, str] | None = None) -> Path:
        directory = self.repo / SPEC / ps.SUITE_DIR
        directory.mkdir(parents=True, exist_ok=True)
        (directory / ps.SUITE_FILE).write_text(yaml.safe_dump(doc or _suite_doc()))
        for cid, model in (controls or {"correct": _LOOP_RUNNER, "short": _SHORT}).items():
            (directory / cid).mkdir(exist_ok=True)
            (directory / cid / "bundle.yaml").write_text(_MANIFEST)
            (directory / cid / MODEL).write_text(model)
        return directory

    def private(self) -> tuple[ps.Suite, ps.PrivateCases]:
        suite = ps.load(self.repo, SPEC, LANG)
        return suite, ps.check(suite, self.ir, spec_kind="problem")


class ScoreTests(_Node):
    """`_private_suite_score` on a source tree laid out by hand (the model file alone)."""

    def score(self, model: str = _LOOP_RUNNER, *, cap: float = SECRET) -> dict[str, Any]:
        self.write_suite(_suite_doc(cap=cap))
        suite, private = self.private()
        run_ir = ps.private_run_ir(self.ir, private)
        work = self.repo / "work"
        if work.exists():
            shutil.rmtree(work)
        src = work / "src"
        src.mkdir(parents=True)
        (src / MODEL).write_text(model)
        return self.conductor._private_suite_score(
            self.refs, "a1", src=src, work=work, run_ir=run_ir,
            judging_ir=ps.private_judging_ir(run_ir, private), case_ids=["d0"],
            command_log=work / "command_log.jsonl")

    def test_a_correct_model_passes_with_the_reference_it_was_never_handed(self) -> None:
        outcome = self.score()
        self.assertEqual((outcome["stage"], outcome["ok"], outcome["unmet"]),
                         ("tests", True, []), outcome)
        self.assertEqual([(r["test_id"], r["origin"], r["status"]) for r in outcome["tests"]],
                         [("p_u", ps.ORIGIN, "pass")])
        self.assertEqual([c["tool_name"] for c in outcome["commands"]], ["compile", "run"])
        # The run was handed the suite's case alone, from an IR directory of its own, and
        # nothing it could read there names the reference.
        argv = self.runs[0]["command"]
        self.assertEqual(argv[argv.index("--cases") + 2:], ["d0"])
        ir_dir = Path(argv[argv.index("--cases") + 1]).parent
        for path in ir_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn("u_cap", path.read_text().replace("inputs.u_cap", ""), path)
                self.assertNotIn(str(SECRET), path.read_text(), path)
        case_file = json.loads((ir_dir / "case_inputs" / "d0.json").read_text())
        self.assertNotIn("inputs.u_cap", case_file)

    def test_the_reference_decides_the_verdict(self) -> None:
        outcome = self.score(cap=-SECRET)
        self.assertEqual((outcome["stage"], outcome["ok"], outcome["unmet"]),
                         ("tests", False, ["p_u"]), outcome)

    def test_build_and_run_are_confined_to_their_own_directories(self) -> None:
        self.score()
        build, run = self.host_runs
        work = self.repo / "work"
        self.assertEqual((build["rw"], build["ro"], build["judged"]),
                         ([work / "build", work / "bin"], [work / "src"], False))
        self.assertEqual((run["rw"], run["ro"]), ([work / "run"], [work / "bin", work / "ir"]))
        self.assertTrue(run.get("confined", True))
        for call in (*self.builds, *self.runs):
            self.assertIn("sandbox_argv_prefix", call)

    def test_a_failed_build_or_run_stops_at_its_stage(self) -> None:
        outcome = self.score("BROKEN")
        self.assertEqual((outcome["stage"], outcome["ok"]), ("build", False))
        self.assertIn("x_model: error", outcome["findings"])
        self.assertEqual(self.runs, [])
        outcome = self.score(_CRASH)
        self.assertEqual((outcome["stage"], outcome["ok"]), ("run", False))
        self.assertIn("exit 3", outcome["findings"])

    def test_an_unconfined_run_is_refused_before_anything_is_built(self) -> None:
        with mock.patch.object(self.conductor, "_private_suite_unconfined",
                               return_value="the class's runs are not confined"):
            with self.assertRaises(ps.PrivateSuiteUnconfined):
                self.score()
        self.assertEqual((self.builds, self.runs), ([], []))


class UnconfinedTests(unittest.TestCase):
    """`_private_suite_unconfined` asks `_execute_inproc`'s predicate."""

    def conductor(self, **over: Any) -> wc.Conductor:
        return wc.Conductor(repo_root=Path("/nonexistent"), orchestration_id="o",
                            orchestration_agent_run_id="o", env={},
                            target_profile=FORTRAN_CPU, **over)

    def test_a_local_cpu_run_is_confined(self) -> None:
        self.assertIsNone(self.conductor()._private_suite_unconfined())

    def test_a_remote_site_or_a_device_class_is_not(self) -> None:
        from tools.host_execution import LaunchShape

        remote = mock.Mock(is_local=False, site_id="far")
        self.assertIn("site far", self.conductor(site=remote)._private_suite_unconfined())
        probing = mock.Mock(spec=LaunchShape, platform_probe=object())
        with mock.patch("tools.host_execution.launch_shape", return_value=probing):
            self.assertIn("not confined", self.conductor()._private_suite_unconfined())


class CalibrateTests(_Node):
    """`calibrate_private_suite` with its key's members, the closure's binding, the bundle
    contract and the source-tree layout replaced: the layout writes the bundle's files alone."""

    def setUp(self) -> None:
        super().setUp()
        self.inputs: dict[str, Any] = {"ir": "h1", "closure": []}
        self.violation: tuple[str, str] | None = None

        def inputs(refs, suite):
            return {**self.inputs, "suite": suite.digest}

        def tree(refs, doc, run_ir, src):
            src.mkdir(parents=True, exist_ok=True)
            for entry in doc["files"]:
                (src / entry["logical_path"]).write_text(entry["content"])

        for name, value in (("_private_suite_calibration_inputs", inputs),
                            ("_bind_closure_sources",
                             lambda refs, phase, closure, resolver=None: []),
                            ("_leaf_bundle_violation_inputs", lambda refs: {}),
                            ("_leaf_bundle_graph_inputs", lambda refs: {}),
                            ("_private_suite_tree", tree)):
            patcher = mock.patch.object(self.conductor, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch("tools.codegen_bundle.pure_bundle_contract_violation",
                             side_effect=lambda doc, **kw: self.violation)
        patcher.start()
        self.addCleanup(patcher.stop)

    def calibrate(self, *, force: bool = False) -> dict[str, Any]:
        suite, private = self.private()
        return self.conductor.calibrate_private_suite(self.refs, "a1", suite, private,
                                                      force=force)

    def test_a_suite_whose_defective_control_fails_its_tests_is_calibrated(self) -> None:
        self.write_suite()
        record = self.calibrate()
        self.assertEqual((record["ok"], record["findings"]), (True, []), record)
        self.assertEqual([(c["id"], c["stage"], c["unmet"]) for c in record["controls"]],
                         [("correct", "tests", []), ("short", "tests", ["p_u"])])
        kept = ps.calibration_path(self.repo, self.refs.safe, FORTRAN_CPU.target_id,
                                   record["calibration_key"])
        self.assertEqual(json.loads(kept.read_text()), record)
        self.assertEqual(record["calibration_key"],
                         ps.calibration_key(record["calibration_inputs"]))
        # Each control was built from its own bundle: the manifest's file, at its basename.
        self.assertEqual([Path(b["project_dir"]).parent.name for b in self.builds],
                         ["correct", "short"])

    def test_a_defective_control_the_suite_passes_is_not_calibrated(self) -> None:
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _LOOP_RUNNER})
        record = self.calibrate()
        self.assertFalse(record["ok"])
        self.assertEqual(record["findings"], [
            "control 'short' passes the private tests ['p_u'], which it must fail"])

    def test_a_correct_control_that_fails_is_not_calibrated(self) -> None:
        self.write_suite(controls={"correct": _SHORT, "short": _SHORT})
        record = self.calibrate()
        self.assertEqual(record["findings"], [
            "the correct control 'correct' fails the private tests ['p_u']"])

    def test_a_control_that_does_not_reach_its_tests_calibrates_nothing(self) -> None:
        """Not even the control meant to fail: one whose build fails, or whose tree does not
        assemble or keep the bundle contract."""
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": "BROKEN"})
        record = self.calibrate()
        self.assertEqual(record["controls"][1]["stage"], "build")
        self.assertIn("control 'short' did not reach its tests (stage build)",
                      record["findings"][0])
        doc = _suite_doc()
        doc["controls"][LANG][1]["sources"] = [f"short/{MODEL}"]
        self.write_suite(doc, controls={"correct": _LOOP_RUNNER, "short": _SHORT})
        record = self.calibrate()
        self.assertEqual(record["controls"][1]["stage"], "assemble")
        self.assertIn("bundle.yaml", record["controls"][1]["findings"])
        self.assertFalse(record["ok"])
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _SHORT})
        self.violation = ("bundle_schema_violation", "a finding")
        record = self.calibrate()
        self.assertEqual([c["stage"] for c in record["controls"]], ["contract", "contract"])
        self.assertFalse(record["ok"])

    def test_two_sources_of_one_basename_do_not_lay_out(self) -> None:
        doc = _suite_doc()
        doc["controls"][LANG][1]["sources"] = ["short/bundle.yaml", f"short/{MODEL}",
                                               f"correct/{MODEL}"]
        self.write_suite(doc)
        record = self.calibrate()
        self.assertEqual(record["controls"][1]["stage"], "assemble")
        self.assertIn("share a basename", record["controls"][1]["findings"])

    def test_a_kept_calibration_is_read_back_until_an_input_moves(self) -> None:
        directory = self.write_suite()
        first = self.calibrate()
        self.assertEqual(len(self.builds), 2)
        self.assertEqual(self.calibrate(), first)
        self.assertEqual(len(self.builds), 2)
        self.calibrate(force=True)
        self.assertEqual(len(self.builds), 4)
        # Another member's value — the IR here — is another key, calibrated afresh.
        self.inputs["ir"] = "h2"
        second = self.calibrate()
        self.assertNotEqual(second["calibration_key"], first["calibration_key"])
        self.assertEqual(len(self.builds), 6)
        # So is an edit of the suite, a tolerance alone: the digest is a member.
        doc = _suite_doc()
        doc["predicates"][0]["value"] = 0.5
        (directory / ps.SUITE_FILE).write_text(yaml.safe_dump(doc))
        self.assertNotEqual(self.calibrate()["calibration_key"], second["calibration_key"])
        self.assertEqual(len(self.builds), 8)

    def test_an_unconfined_target_is_refused_and_nothing_is_kept(self) -> None:
        self.write_suite()
        with mock.patch.object(self.conductor, "_private_suite_unconfined",
                               return_value="not confined"):
            with self.assertRaises(ps.PrivateSuiteUnconfined):
                self.calibrate()
        self.assertEqual(self.builds, [])
        self.assertFalse((self.repo / ps.CALIBRATIONS_DIR).exists())


class CalibrationInputsTests(unittest.TestCase):
    """The key's members (`_private_suite_calibration_inputs`): each moves the key."""

    def inputs(self, **over: Any) -> dict[str, Any]:
        values = {"digest": "d1", "ir": "h1", "source": "s1", "toolchain": {"v": 1},
                  "libraries": None, **over}
        conductor = wc.Conductor(repo_root=Path("/nonexistent"), orchestration_id="o",
                                 orchestration_agent_run_id="o", env={},
                                 target_profile=FORTRAN_CPU)
        refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                           target_id=FORTRAN_CPU.target_id)
        rt = "tools.orchestration_runtime"
        with mock.patch(f"{rt}._pipeline_closure_for_key", return_value=["component/h@1"]), \
                mock.patch(f"{rt}._certified_output_hash", return_value=values["ir"]), \
                mock.patch(f"{rt}._generate_closure_entry",
                           side_effect=lambda root, nk, resolver: {
                               "node_key": nk, "surface": "f", "source": values["source"]}), \
                mock.patch(f"{rt}._target_toolchain_identity",
                           return_value=values["toolchain"]), \
                mock.patch(f"{rt}._closure_libraries_member",
                           return_value=values["libraries"]):
            return conductor._private_suite_calibration_inputs(
                refs, mock.Mock(digest=values["digest"]))

    def test_the_members(self) -> None:
        self.assertEqual(self.inputs(), {
            "suite": "d1", "ir": "h1",
            "target": {"target_id": FORTRAN_CPU.target_id, "profile": FORTRAN_CPU.sha256},
            "closure": [{"node_key": "component/h@1", "surface": "f", "source": "s1"}],
            "toolchain": {"v": 1}, "calibration_version": ps.CALIBRATION_VERSION})
        self.assertEqual(self.inputs(libraries=[{"id": "l"}])["libraries"], [{"id": "l"}])

    def test_each_member_moves_the_key(self) -> None:
        base = ps.calibration_key(self.inputs())
        for over in ({"digest": "d2"}, {"ir": "h2"}, {"source": "s2"},
                     {"toolchain": {"v": 2}}, {"libraries": [{"id": "l"}]}):
            with self.subTest(over=over):
                self.assertNotEqual(ps.calibration_key(self.inputs(**over)), base)


class CalibrateSuiteCliTests(unittest.TestCase):
    """`tools/calibrate_suite.py`'s refusals, in the order it asks them."""

    #: A sample node no suite is planned for (#788 §2 PR-4 adds them to flux and the harness).
    NODE = "spec/component/numerics/linear_algebra/dense_solve_lu"

    def test_a_node_without_a_suite_is_refused(self) -> None:
        from tools import calibrate_suite
        with self.assertRaises(calibrate_suite.CalibrationRefused) as caught:
            calibrate_suite.calibrate(SAMPLE_ROOT, self.NODE, "fortran_cpu")
        self.assertEqual(caught.exception.reason, "private_suite_not_declared")

    def test_an_unconfined_target_is_refused_before_its_suite_is_read(self) -> None:
        from tools import calibrate_suite
        with mock.patch.object(ps, "declared", return_value=True), \
                mock.patch("tools.orchestration_runtime._certified_ir_candidate",
                           return_value="i1"), \
                mock.patch.object(wc.Conductor, "_private_suite_unconfined",
                                  return_value="not confined"), \
                mock.patch.object(ps, "load", side_effect=AssertionError("read")):
            with self.assertRaises(calibrate_suite.CalibrationRefused) as caught:
                calibrate_suite.calibrate(SAMPLE_ROOT, self.NODE, "fortran_cpu")
        self.assertEqual((caught.exception.reason, caught.exception.detail),
                         ("private_suite_unconfined", "not confined"))


if __name__ == "__main__":
    unittest.main()

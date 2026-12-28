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

import tools.derivation as d
import tools.workflow_conductor as wc
from tools import private_suite as ps
from tools import remote_execution as rx
from tools import self_test
from tools.execution_sites import Site
from tools.tests.target_fixtures import FORTRAN_CPU, SAMPLE_ROOT
from tools.tests.test_execute_at_site import _LOOP_RUNNER
from tools.tests.test_remote_execution import _Harness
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
#: A driver whose state is not finite: it writes its records, and they hold NaN.
_NAN = _LOOP_RUNNER.replace("u = [x + dt * scale for x in u]", 'u = [float("nan") for x in u]')
#: A driver that writes each case's initial record and exits 0 before its first step.
_INITIAL_ONLY = _LOOP_RUNNER.replace("    for k in range(k0 + 1, n + 1):\n",
                                     "    sys.exit(0)\n    for k in range(k0 + 1, n + 1):\n", 1)
#: A driver that runs its first case alone and exits 0.
_FIRST_CASE_ONLY = _LOOP_RUNNER.replace("for c in cases:\n", "for c in cases[:1]:\n", 1)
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
        self.staged: list[tuple[Path, str]] = []
        self.roots_asked: list[tuple[Any, Any]] = []
        #: The closure's libraries as `_closure_libraries` answers; the build arguments and
        #: the loader overlay they map to are replaced below.
        self.libraries: list[Any] = []

        def roots(tc, libraries, launch=None):
            self.roots_asked.append((libraries, launch))
            return ()

        for name, value in (("_closure_libraries", lambda refs: self.libraries),
                            ("_stage_dependency_sources",
                             lambda refs, obj_dir, *, phase: self.staged.append(
                                 (obj_dir, phase)) or []),
                            ("_library_build_args",
                             lambda libraries, execute: [f"LIBS={len(libraries)}"]
                             if libraries else []),
                            ("_host_run_roots", roots)):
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
        for name, value in (("library_dirs", lambda libraries: [f"/lib{len(libraries)}"]),
                            ("loader_env", lambda target, dirs, env: {"LOADER": ":".join(dirs)}
                             if self.libraries else {})):
            patcher = mock.patch(f"tools.external_library.{name}", value)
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
        if "NOEXE" in (src / MODEL).read_text():
            return {"ok": True, "return_code": 0, "stdout": "", "stderr": "",
                    "command_id": f"build-{len(self.builds)}"}
        (bin_dir / f"{self.refs.spec_id}_runner").write_text((src / MODEL).read_text())
        return {"ok": True, "return_code": 0, "stdout": "", "stderr": "",
                "command_id": f"build-{len(self.builds)}"}

    def run_program(self, args: dict[str, Any]) -> dict[str, Any]:
        # What the run directory holds when the binary starts.
        self.runs.append({**args, "tree": sorted(
            str(p.relative_to(args["project_dir"])) for p in Path(args["project_dir"]).rglob("*"))})
        argv = args["command"]
        if "--cases" in argv:
            # What the run was handed beside its cases, read now: a calibration removes its
            # scratch when it ends.
            ir_dir = Path(argv[argv.index("--cases") + 1]).parent
            self.runs[-1]["ir_files"] = {str(f): f.read_text() for f in ir_dir.rglob("*")
                                         if f.is_file()}
        proc = subprocess.run([sys.executable, *args["command"]], cwd=args["project_dir"],
                              capture_output=True, text=True, env=dict(os.environ), check=False)
        self.runs[-1]["after"] = sorted(
            p.relative_to(args["project_dir"]).parts for p in Path(args["project_dir"]).rglob("*")
            if p.is_file())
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
        return suite, ps.check(suite, self.ir, spec_kind="problem", leaf_runner=False)


class ScoreTests(_Node):
    """`_private_suite_score` on a source tree laid out by hand (the model file alone)."""

    def score(self, model: str = _LOOP_RUNNER, *, cap: float = SECRET,
              judging_ir: dict[str, Any] | None = None,
              doc: dict[str, Any] | None = None) -> dict[str, Any]:
        self.write_suite(doc or _suite_doc(cap=cap))
        _suite, private = self.private()
        run_ir = ps.private_run_ir(self.ir, private)
        work = self.repo / "work"
        if work.exists():
            shutil.rmtree(work)
        src = work / "src"
        src.mkdir(parents=True)
        (src / MODEL).write_text(model)
        return self.conductor._private_suite_score(
            self.refs, "a1", src=src, work=work, run_ir=run_ir,
            judging_ir=judging_ir or ps.private_judging_ir(run_ir, private), case_ids=["d0"],
            command_log=work / "command_log.jsonl")

    def test_a_correct_model_passes_with_the_reference_it_was_never_handed(self) -> None:
        outcome = self.score()
        self.assertEqual((outcome["stage"], outcome["ok"], outcome["unmet"]),
                         ("tests", True, []), outcome)
        self.assertEqual([(r["test_id"], r["origin"], r["status"]) for r in outcome["tests"]],
                         [("p_u", ps.ORIGIN, "pass")])
        self.assertEqual([c["tool_name"] for c in outcome["commands"]], ["compile", "run"])
        # The run was handed the suite's case alone, from a directory of its own that holds no IR, and
        # nothing it could read there names the reference.
        argv = self.runs[0]["command"]
        self.assertEqual(argv[argv.index("--cases") + 2:], ["d0"])
        case_dir = Path(argv[argv.index("--cases") + 1]).parent
        self.assertEqual([p.name for p in case_dir.iterdir()], ["case_inputs"])
        for path in case_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn("u_cap", path.read_text().replace("inputs.u_cap", ""), path)
                self.assertNotIn(str(SECRET), path.read_text(), path)
        case_file = json.loads((case_dir / "case_inputs" / "d0.json").read_text())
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
        self.assertEqual((run["rw"], run["ro"]), ([work / "run"], [work / "bin", work / "cases"]))
        self.assertTrue(run.get("confined", True))
        # The run directory the evaluation reads is scanned as a judged run's is.
        self.assertTrue(run.get("judged", True))
        for call in (*self.builds, *self.runs):
            self.assertIn("sandbox_argv_prefix", call)
        # The closure is staged into the build's object directory under the suite's own
        # bindings, and the run's roots are the launch's as well as the toolchain's.
        self.assertEqual(self.staged, [(work / "build", wc.Conductor.PRIVATE_SUITE_PHASE)])
        self.assertEqual([launch is not None for _l, launch in self.roots_asked],
                         [False, True])
        # The capture store's directories exist before the binary starts.
        self.assertTrue(self.conductor._run_raw_dirs(self.refs))
        for parts in self.conductor._run_raw_dirs(self.refs):
            self.assertIn(str(Path(*parts)), self.runs[0]["tree"])

    def test_the_closure_s_libraries_reach_the_build_and_the_run(self) -> None:
        self.libraries = [object(), object()]
        self.score()
        self.assertIn("LIBS=2", self.builds[0]["extra_args"])
        self.assertEqual(self.runs[0]["env"].get("LOADER"), "/lib2")
        self.assertEqual([libraries for libraries, _l in self.roots_asked],
                         [self.libraries, self.libraries])

    def test_a_private_xfail_test_is_met_at_its_expected_outcome(self) -> None:
        doc = _suite_doc()
        # The step-count predicate is not kernel state, which an xfail test may not read.
        doc["tests"][0].update(expected_outcome="xfail", quantities=["u_bound"])
        doc["predicates"] = doc["predicates"][:1]
        outcome = self.score(doc=doc)
        self.assertEqual((outcome["stage"], outcome["ok"], outcome["unmet"]),
                         ("tests", True, []), outcome)
        self.assertEqual([(r["expected"], r["status"]) for r in outcome["tests"]],
                         [("xfail", "xfail")])

    def test_a_failed_build_or_run_stops_at_its_stage(self) -> None:
        outcome = self.score("BROKEN")
        self.assertEqual((outcome["stage"], outcome["ok"]), ("build", False))
        self.assertIn("x_model: error", outcome["findings"])
        self.assertEqual(self.runs, [])
        outcome = self.score(_CRASH)
        self.assertEqual((outcome["stage"], outcome["ok"]), ("run", False))
        self.assertIn("exit 3", outcome["findings"])

    def test_a_build_that_leaves_no_binary_stops_at_the_build(self) -> None:
        outcome = self.score("NOEXE")
        self.assertEqual((outcome["stage"], outcome["ok"]), ("build", False), outcome)
        self.assertIn("left no", outcome["findings"])
        self.assertEqual(self.runs, [])

    def test_captures_that_cannot_be_evaluated_stop_at_the_evaluation(self) -> None:
        judging = copy.deepcopy(self.ir)
        judging["io_contract"]["tests"] = []
        outcome = self.score(judging_ir=judging)
        self.assertEqual((outcome["stage"], outcome["ok"]), ("evaluate", False), outcome)
        self.assertIn("no test to evaluate", outcome["findings"])
        self.assertNotIn("unmet", outcome)

    def test_an_unconfined_run_is_refused_before_anything_is_built(self) -> None:
        with mock.patch.object(self.conductor, "_private_suite_unconfined",
                               return_value="the class's runs are not confined"), \
                self.assertRaises(ps.PrivateSuiteUnconfined):
            self.score()
        self.assertEqual((self.builds, self.runs), ([], []))


#: The site's sandbox, build tool: the first records its arguments and runs what follows its
#: `--`; the second builds as `_Node.compile_project` does, after listing what it was shipped.
_BWRAP_SHIM = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["SHIM_LOG"], "a") as f:
    f.write(json.dumps(["bwrap", *sys.argv[1:]]) + "\\n")
rest = sys.argv[sys.argv.index("--") + 1:]
os.execvp(rest[0], rest)
"""
_MAKE_SHIM = f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
files = {{str(p): p.read_text() for p in Path("..").resolve().rglob("*") if p.is_file()}}
Path(os.environ["SHIM_LOG"] + ".shipped").write_text(json.dumps(files))
Path(os.environ["SHIM_LOG"] + ".dirs").write_text(json.dumps(
    [str(p) for p in Path("..").resolve().rglob("*") if p.is_dir()]))
text = Path("{MODEL}").read_text()
if "BROKEN" in text:
    sys.exit("x_model: error")
out = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("BINDIR="))
if "NOEXE" not in text:
    exe = Path(out, "x_runner")
    exe.write_text("#!/usr/bin/env python3\\n" + text)
    exe.chmod(0o755)
"""


class RemoteScoreTests(ScoreTests):
    """`ScoreTests`' outcomes at a remote site that declares `confine` (issue #921), over
    `test_remote_execution`'s ssh and scp shims: the scoring is one job of a build and a run, each
    under the site's head, and a look at what the run left."""

    def setUp(self) -> None:
        super().setUp()
        root = self.repo / "site"
        root.mkdir()
        self.h = _Harness(str(root))
        for name, body in (("bwrap", _BWRAP_SHIM), ("make", _MAKE_SHIM),
                           (wc.build_compiler(self.conductor._read_toolchain(self.refs)),
                            "#!/bin/sh\n")):
            (self.h.shims / name).write_text(body)
            (self.h.shims / name).chmod(0o755)
        self.site = Site("far", ("cpu",), host="box", workdir=str(self.h.workdir),
                         confine_ro_roots=("/opt/tool",))
        self.conductor.site = self.site

        def stage(refs, obj_dir, *, phase):
            self.staged.append((obj_dir, phase))
            obj_dir.mkdir(parents=True)
            (obj_dir / "dep.src").write_text("a closure member")
            return []

        self.conductor._stage_dependency_sources.side_effect = stage
        env = self.h.env()
        env.start()
        self.addCleanup(env.stop)

    def job(self) -> str:
        return f"{self.h.workdir}/o/a1"

    def heads(self) -> list[list[str]]:
        return [call[1:] for call in self.h.calls() if call[0] == "bwrap"]

    def test_a_correct_model_passes_with_the_reference_it_was_never_handed(self) -> None:
        outcome = self.score()
        self.assertEqual((outcome["stage"], outcome["ok"], outcome["captured"]),
                         ("tests", True, ["d0"]), outcome)
        self.assertEqual([c["tool_name"] for c in outcome["commands"]], ["compile", "run"])
        self.assertTrue(all(c["command_id"] for c in outcome["commands"]))
        shipped = json.loads(Path(str(self.h.log) + ".shipped").read_text())
        self.assertIn(f"{self.job()}/cases/case_inputs/d0.json", shipped)
        self.assertIn(f"{self.job()}/src/{MODEL}", shipped)
        self.assertIn(f"{self.job()}/build/dep.src", shipped)
        # The run finds its capture directories made.
        self.assertLessEqual(
            {"/".join((self.job(), "run", *raw)) for raw in
             self.conductor._run_raw_dirs(self.refs)},
            set(json.loads(Path(str(self.h.log) + ".dirs").read_text())))
        for path, text in shipped.items():
            self.assertNotIn(str(SECRET), text, path)
        # Nothing ran on this host, and the job directory is gone.
        self.assertEqual(self.host_runs, [])
        self.assertFalse(Path(self.job()).exists())

    def test_build_and_run_are_confined_to_their_own_directories(self) -> None:
        self.score()
        j = self.job()
        self.assertEqual(
            [head[:head.index("--") + 1] for head in self.heads()],
            [rx.render_site_sandbox_prefix(self.site, cwd=f"{j}/src", ro=[f"{j}/src"],
                                           rw=[f"{j}/build", f"{j}/bin"])[1:],
             rx.render_site_sandbox_prefix(self.site, cwd=f"{j}/run", rw=[f"{j}/run"],
                                           ro=[f"{j}/bin", f"{j}/cases"])[1:]])
        self.assertEqual(self.staged,
                         [(self.repo / "work" / "build", wc.Conductor.PRIVATE_SUITE_PHASE)])
        # The log holds what the local path's would, and the site's argv under the head.
        from tools import build_runtime as br
        work = self.repo / "work"
        build, run, entries = (json.loads(line) for line in
                               (work / "command_log.jsonl").read_text().splitlines())
        self.assertEqual(
            [(e["tool_name"], e["cwd"], e["timeout_sec"]) for e in (build, run)],
            [("compile_project", f"{work}/src", br.COMPILE_PROJECT_TIMEOUT_SEC),
             ("run_program", f"{work}/run", br.RUN_PROGRAM_TIMEOUT_SEC)])
        self.assertIn(f"BINDIR={work}/bin", build["command"])
        self.assertEqual(run["command"][-4:], [f"{work}/bin/x_runner", "--cases",
                                               f"{work}/cases/cases", "d0"])
        self.assertEqual(entries["command"][-1], f"{work}/run")
        for entry in (build, run, entries):
            self.assertNotIn(j, json.dumps(entry["command"]))
            self.assertEqual((entry["orchestration_id"], entry["agent_run_id"]), ("o", "a1"))
        for entry in (build, run):
            self.assertEqual(entry["site"]["remote_command"][0], "bwrap")

    def test_a_run_that_leaves_a_link_fails(self) -> None:
        """scp copies what a link points to: a capture linked to a file elsewhere at the site
        would be judged as the run's own. It is removed there, so that scp meets none (the shim
        copies a link as a link)."""
        planted = self.h.workdir / "planted.json"
        planted.write_text("{}")
        outcome = self.score(_LOOP_RUNNER + f"os.symlink({str(planted)!r}, 'raw/other')\n")
        self.assertEqual((outcome["stage"], outcome["ok"]), ("run", False), outcome)
        self.assertIn(wc.RUN_DIR_ENTRY_REFUSED, outcome["findings"])
        self.assertIn("raw/other", outcome["findings"])
        self.assertFalse((self.repo / "work" / "run" / "raw" / "other").is_symlink())
        self.assertTrue(planted.is_file())

    def test_the_run_has_the_targets_launch_without_its_device_trace(self) -> None:
        """The launch environment configures the binary (a device target's block size is in it);
        the build compiler, the build tool and the launcher are asked for before the head runs,
        so the absence of one is the site's failure and not a control's."""
        import dataclasses

        from tools import host_execution

        launch = dataclasses.replace(host_execution.launch_shape(FORTRAN_CPU, self.site),
                                     argv_prefix=("env",))
        env = launch.env
        self.assertTrue(env)
        with mock.patch("tools.remote_execution.execute_job", wraps=rx.execute_job) as job, \
                mock.patch("tools.host_execution.launch_shape", return_value=launch) as shape:
            self.assertTrue(self.score()["ok"])
        request = job.call_args.args[0]
        self.assertEqual([dict(c.env) for c in request.commands], [{}, dict(env), {}])
        self.assertEqual(request.required_programs, (wc.build_compiler(
            self.conductor._read_toolchain(self.refs)), "make", "env"))
        self.assertIs(shape.call_args.kwargs["device_trace"], False)

    #: A closure that declares a library is built and run at the local site only.
    test_the_closure_s_libraries_reach_the_build_and_the_run = None  # type: ignore[assignment]

    def test_a_site_that_cannot_run_the_job_raises(self) -> None:
        """A host precondition (`private_suite_error`), not the candidate's failure."""
        with mock.patch.dict(os.environ, {"SHIM_SCP_FAIL": "up"}), \
                self.assertRaises(RuntimeError):
            self.score()


class UnconfinedTests(unittest.TestCase):
    """`_private_suite_unconfined` asks `_execute_inproc`'s predicate."""

    def conductor(self, **over: Any) -> wc.Conductor:
        return wc.Conductor(repo_root=Path("/nonexistent"), orchestration_id="o",
                            orchestration_agent_run_id="o", env={},
                            target_profile=FORTRAN_CPU, **over)

    def test_a_local_cpu_run_is_confined(self) -> None:
        self.assertIsNone(self.conductor()._private_suite_unconfined())

    def test_a_run_at_a_site_that_declares_confine_is_confined(self) -> None:
        remote = Site("far", ("gpu",), host="h", workdir="/w", confine_ro_roots=())
        self.assertIsNone(self.conductor(site=remote)._private_suite_unconfined())

    def test_a_remote_site_or_a_device_class_is_not(self) -> None:
        from tools.host_execution import LaunchShape

        remote = Site("far", ("cpu",), host="h", workdir="/w")
        refused = self.conductor(site=remote)._private_suite_unconfined()
        self.assertIn("site far", refused)
        self.assertIn("`confine`", refused)
        probing = mock.Mock(spec=LaunchShape, platform_probe=object())
        with mock.patch("tools.host_execution.launch_shape", return_value=probing):
            self.assertIn("not confined", self.conductor()._private_suite_unconfined())


class _Calibrating(_Node):
    """`calibrate_private_suite` with its key's members, the closure's binding, the bundle
    contract and the source-tree layout replaced: the layout writes the bundle's files alone.
    Shared with `test_private_verify`, which scores a candidate on the same calibration."""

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

        self.bound: list[tuple[str, Any]] = []

        def bind(refs, phase, closure, resolver=None):
            self.bound.append((phase, closure))
            return [{"node_key": "component/h@1"}]

        for name, value in (("_private_suite_calibration_inputs", inputs),
                            ("_bind_closure_sources", bind),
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


class CalibrateTests(_Calibrating):
    """`calibrate_private_suite` over `_Calibrating`'s replacements."""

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
        # The closure the key names is bound under the suite's own phase, where the tree's
        # layout and the build's staging read it.
        self.assertEqual(self.bound, [(wc.Conductor.PRIVATE_SUITE_PHASE, [])])
        self.assertEqual(self.conductor._phase_closure_bindings[
            (NODE, wc.Conductor.PRIVATE_SUITE_PHASE)], [{"node_key": "component/h@1"}])
        # Each control was built from its own bundle: the manifest's file, at its basename.
        self.assertEqual([Path(b["project_dir"]).parent.name for b in self.builds],
                         ["correct", "short"])
        # What each control's run was handed names no reference value.
        for run in self.runs:
            self.assertTrue(run["ir_files"])
            for path, text in run["ir_files"].items():
                self.assertNotIn(str(SECRET), text, path)
        # The controls' scratch is gone: no agent run records the id a calibration runs under
        # when it is asked after TestContract or by `tools/calibrate_suite.py`, so nothing else
        # removes it. The record stays.
        self.assertFalse((self.repo / "workspace" / "tmp" / "a1").exists())
        self.assertTrue(kept.is_file())

    def test_a_defective_control_the_suite_passes_is_not_calibrated(self) -> None:
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _LOOP_RUNNER})
        record = self.calibrate()
        self.assertFalse(record["ok"])
        self.assertEqual(record["findings"], [
            "control 'short' passes the private tests ['p_u'], which it must fail"])
        # Not read back: a failure's cause can be the host's, which the key does not hold.
        self.calibrate()
        self.assertEqual(len(self.builds), 4)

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

    def test_a_control_that_writes_no_capture_is_no_catch(self) -> None:
        """It exits 0 and leaves the captures its test reads absent: the test is off its
        expected outcome, and no value was judged."""
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": "pass\n"})
        record = self.calibrate()
        self.assertEqual(record["controls"][1]["stage"], "tests", record)
        self.assertEqual(record["controls"][1]["unmet"], ["p_u"])
        self.assertFalse(record["ok"])
        self.assertEqual(record["findings"], [_UNOBSERVED])

    def test_a_control_whose_records_hold_no_finite_value_is_caught(self) -> None:
        """Its records are written and refused when read (`holds a non-finite value`): no
        value was compared, and the suite still refused what the control produced."""
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _NAN})
        record = self.calibrate()
        short = record["controls"][1]
        self.assertEqual((short["stage"], short["unmet"], short["captured"]),
                         ("tests", ["p_u"], ["d0"]), short)
        self.assertEqual({e.get("reason") for e in short["tests"][0]["evaluated"]},
                         {"evaluation_error"})
        self.assertIn("non-finite", short["tests"][0]["evaluated"][0]["error"])
        self.assertEqual((record["ok"], record["findings"]), (True, []), record)

    def test_a_calibration_that_raises_still_removes_its_scratch(self) -> None:
        """A host precondition raising mid-control (the runner's render, the closure's staging)
        is reported by the caller, and the controls' scratch is removed all the same."""
        self.write_suite()
        with mock.patch.object(self.conductor, "_private_suite_score",
                               side_effect=RuntimeError("staging")), \
                self.assertRaises(RuntimeError):
            self.calibrate()
        self.assertFalse((self.repo / "workspace" / "tmp" / "a1").exists())

    def test_a_control_that_writes_only_its_initial_records_is_no_catch(self) -> None:
        """The record that counts is the final one: an initial record (the host-rendered
        runner writes it before the model runs) is not the control's output."""
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _INITIAL_ONLY})
        record = self.calibrate()
        short = record["controls"][1]
        self.assertEqual((short["stage"], short["unmet"], short["captured"]),
                         ("tests", ["p_u"], []), short)
        self.assertTrue(any(parts[-2:] == ("initial", "d0.json")
                            for parts in self.runs[1]["after"]), self.runs[1]["after"])
        self.assertEqual(record["findings"], [_UNOBSERVED])

    def test_a_control_that_stops_before_a_target_case_is_no_catch(self) -> None:
        """A test over two cases, of which the control's run writes the first alone: the
        absent record is reported against the written case, and is still no catch."""
        doc = _suite_doc()
        second = copy.deepcopy(doc["cases"][0])
        second["case_id"] = "d1"
        doc["cases"].append(second)
        doc["reference"]["d1"] = {"u_cap": SECRET}
        for entry in (*doc["tests"], *doc["predicates"]):
            entry["target_cases"] = ["d0", "d1"]
        self.write_suite(doc, controls={"correct": _LOOP_RUNNER, "short": _FIRST_CASE_ONLY})
        record = self.calibrate()
        correct, short = record["controls"]
        self.assertEqual((correct["unmet"], correct["captured"]), ([], ["d0", "d1"]), correct)
        self.assertEqual((short["stage"], short["unmet"], short["captured"]),
                         ("tests", ["p_u"], ["d0"]), short)
        self.assertEqual({e.get("case") for e in short["tests"][0]["evaluated"]}, {"d0"})
        self.assertEqual(record["findings"], [_UNOBSERVED])

    def test_two_sources_of_one_basename_do_not_lay_out(self) -> None:
        doc = _suite_doc()
        doc["controls"][LANG][1]["sources"] = ["short/bundle.yaml", f"short/{MODEL}",
                                               f"correct/{MODEL}"]
        self.write_suite(doc)
        record = self.calibrate()
        self.assertEqual(record["controls"][1]["stage"], "assemble")
        self.assertIn("share a basename", record["controls"][1]["findings"])

    def test_a_passing_calibration_is_read_back_until_an_input_moves(self) -> None:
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

    def test_a_kept_record_survives_a_calibration_that_dies_before_its_record_is_whole(
            self) -> None:
        self.write_suite()
        first = self.calibrate()
        kept = ps.calibration_path(self.repo, self.refs.safe, FORTRAN_CPU.target_id,
                                   first["calibration_key"])
        before = kept.read_bytes()
        # A later record differs from the kept one (its time), so a write that reached the
        # kept file would show.
        real_replace = os.replace
        died: list[Path] = []

        def replace(src, dst):
            if Path(dst) == kept:  # the record's own move alone
                died.append(Path(src))
                raise OSError("no space")
            return real_replace(src, dst)

        with mock.patch.object(wc, "_iso_now", return_value="2999-01-01T00:00:00Z"), \
                mock.patch.object(os, "replace", side_effect=replace), \
                self.assertRaises(OSError):
            self.calibrate(force=True)
        self.assertEqual(len(died), 1)
        self.assertEqual(kept.read_bytes(), before)
        self.assertEqual(json.loads(before), first)

    def test_an_unconfined_target_is_refused_and_nothing_is_kept(self) -> None:
        self.write_suite()
        with mock.patch.object(self.conductor, "_private_suite_unconfined",
                               return_value="not confined"), \
                self.assertRaises(ps.PrivateSuiteUnconfined):
            self.calibrate()
        self.assertEqual(self.builds, [])
        self.assertFalse((self.repo / ps.CALIBRATIONS_DIR).exists())


class CalibrationInputsTests(unittest.TestCase):
    """The key's members (`_private_suite_calibration_inputs`): each moves the key."""

    def inputs(self, **over: Any) -> dict[str, Any]:
        values = {"digest": "d1", "ir": "h1", "source": "s1", "toolchain": {"v": 1},
                  "libraries": None, **over}
        probed: list[Any] = []

        def toolchain(target, *, probe=False):
            probed.append(("toolchain", probe))
            return values["toolchain"]

        def libraries(root, node_key, nodes, resolver, *, probe=False):
            probed.append(("libraries", probe))
            return values["libraries"]

        conductor = wc.Conductor(repo_root=Path("/nonexistent"), orchestration_id="o",
                                 orchestration_agent_run_id="o", env={},
                                 target_profile=FORTRAN_CPU)
        refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                           target_id=FORTRAN_CPU.target_id)
        rt = "tools.orchestration_runtime"
        with mock.patch(f"{rt}._pipeline_closure_for_key", return_value=["component/h@1"]), \
                mock.patch(f"{rt}._certified_output_hash", return_value=values["ir"]), \
                mock.patch(f"{rt}._closure_member_entry",
                           side_effect=lambda root, nk, resolver: {
                               "node_key": nk, "surface": "f", "source": values["source"]}), \
                mock.patch(f"{rt}._target_toolchain_identity", side_effect=toolchain), \
                mock.patch(f"{rt}._closure_libraries_member", side_effect=libraries):
            inputs = conductor._private_suite_calibration_inputs(
                refs, mock.Mock(digest=values["digest"]))
        # The toolchain and the libraries as this host probes them: a compiler or a library
        # upgrade moves the key.
        self.assertEqual(probed, [("toolchain", True), ("libraries", True)])
        return inputs

    def test_the_members(self) -> None:
        self.assertEqual(self.inputs(), {
            "suite": "d1", "ir": "h1",
            "target": {"target_id": FORTRAN_CPU.target_id, "profile": FORTRAN_CPU.sha256},
            "closure": [{"node_key": "component/h@1", "surface": "f", "source": "s1"}],
            "toolchain": {"v": 1},
            "transformation": [d.BUILD_VERSION, d.RENDER_VERSION, d.EXECUTE_VERSION,
                               d.VERDICT_VERSION, f"self-test-{self_test.SELF_TEST_VERSION}"],
            "calibration_version": ps.CALIBRATION_VERSION})
        self.assertEqual(self.inputs(libraries=[{"id": "l"}])["libraries"], [{"id": "l"}])

    def test_each_member_moves_the_key(self) -> None:
        base = ps.calibration_key(self.inputs())
        for over in ({"digest": "d2"}, {"ir": "h2"}, {"source": "s2"},
                     {"toolchain": {"v": 2}}, {"libraries": [{"id": "l"}]}):
            with self.subTest(over=over):
                self.assertNotEqual(ps.calibration_key(self.inputs(**over)), base)
        # So does each transformation a scoring runs, and the calibration's own version.
        for module, name in ((d, "RENDER_VERSION"), (d, "BUILD_VERSION"),
                             (d, "EXECUTE_VERSION"), (d, "VERDICT_VERSION"),
                             (self_test, "SELF_TEST_VERSION"), (ps, "CALIBRATION_VERSION")):
            with self.subTest(constant=name), \
                    mock.patch.object(module, name, f"{getattr(module, name)}-moved"):
                self.assertNotEqual(ps.calibration_key(self.inputs()), base)


class CalibrateSuiteCliTests(unittest.TestCase):
    """`tools/calibrate_suite.py`'s refusals, in the order it asks them."""

    #: A sample node that declares no suite (#788 §2 PR-4 gave one to flux, coriolis and the
    #: CPU harness).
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
                mock.patch.object(ps, "load", side_effect=AssertionError("read")), \
                self.assertRaises(calibrate_suite.CalibrationRefused) as caught:
            calibrate_suite.calibrate(SAMPLE_ROOT, self.NODE, "fortran_cpu")
        self.assertEqual((caught.exception.reason, caught.exception.detail),
                         ("private_suite_unconfined", "not confined"))

    def test_a_node_without_a_certified_ir_is_refused(self) -> None:
        from tools import calibrate_suite
        with mock.patch.object(ps, "declared", return_value=True), \
                mock.patch("tools.orchestration_runtime._certified_ir_candidate",
                           return_value=None), \
                mock.patch.object(wc.Conductor, "_private_suite_unconfined",
                                  side_effect=AssertionError("asked")), \
                self.assertRaises(calibrate_suite.CalibrationRefused) as caught:
            calibrate_suite.calibrate(SAMPLE_ROOT, self.NODE, "fortran_cpu")
        self.assertEqual(caught.exception.reason, "certified_ir_missing")

    def test_a_suite_that_does_not_load_is_refused(self) -> None:
        from tools import calibrate_suite
        with mock.patch.object(ps, "declared", return_value=True), \
                mock.patch("tools.orchestration_runtime._certified_ir_candidate",
                           return_value="i1"), \
                mock.patch.object(wc.Conductor, "_private_suite_unconfined",
                                  return_value=None), \
                mock.patch.object(ps, "load",
                                  side_effect=ps.PrivateSuiteError(["a", "b"])), \
                self.assertRaises(calibrate_suite.CalibrationRefused) as caught:
            calibrate_suite.calibrate(SAMPLE_ROOT, self.NODE, "fortran_cpu")
        self.assertEqual((caught.exception.reason, caught.exception.detail),
                         ("private_suite_invalid", "a; b"))

    def calibrate_with(self, calibrate_private_suite, *, check=None) -> dict[str, Any]:
        """`calibrate` up to the conductor's calibration, which `calibrate_private_suite`
        replaces (handed the call's agent-run id); `check` is the `private_suite.check` the
        call reaches."""
        from tools import calibrate_suite
        suite = mock.Mock()
        check = check or mock.Mock()
        with mock.patch.object(ps, "declared", return_value=True), \
                mock.patch("tools.orchestration_runtime._certified_ir_candidate",
                           return_value="i1"), \
                mock.patch.object(wc.Conductor, "_private_suite_unconfined",
                                  return_value=None), \
                mock.patch.object(ps, "load", return_value=suite), \
                mock.patch.object(ps, "check", check), \
                mock.patch.object(wc.Conductor, "calibrate_private_suite",
                                  side_effect=lambda refs, arid, *a, **k:
                                  calibrate_private_suite(arid)):
            return calibrate_suite.calibrate(SAMPLE_ROOT, self.NODE, "fortran_cpu")

    def test_the_suite_is_checked_with_whether_the_leaf_writes_the_runner(self) -> None:
        """The CLI asks the conductor's question (`_conductor_authors_runner`), so a harness
        suite with a driver is not refused here while the workflow accepts it (round 2)."""
        for authors, leaf_runner in ((True, False), (False, True)):
            with self.subTest(authors=authors):
                check = mock.Mock()
                with mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                                       return_value=authors):
                    self.calibrate_with(lambda arid: {"agent_run_id": arid}, check=check)
                self.assertEqual(check.call_args.kwargs["leaf_runner"], leaf_runner)

    def test_the_calibration_is_handed_the_nodes_certified_interface(self) -> None:
        """A language's interface header is rendered from it: without the id, the header of a
        CUDA node declared nothing and no control compiled (issue #921)."""
        seen: list[Any] = []
        with mock.patch("tools.orchestration_runtime._certified_interface_candidate",
                        return_value="n1"), \
                mock.patch.object(wc.Conductor, "_private_suite_checked",
                                  side_effect=lambda refs: seen.append(refs) or (None, None)):
            self.calibrate_with(lambda arid: {"agent_run_id": arid})
        self.assertEqual([refs.interface_id for refs in seen], ["n1"])

    def test_a_record_read_back_is_marked_kept(self) -> None:
        self.assertFalse(self.calibrate_with(lambda arid: {"agent_run_id": arid})["kept"])
        self.assertTrue(self.calibrate_with(
            lambda arid: {"agent_run_id": "calibrate_earlier"})["kept"])

    def test_a_host_failure_to_keep_the_record_is_a_refusal(self) -> None:
        from tools import calibrate_suite

        def fail(arid):
            raise OSError("no space left on device")

        with self.assertRaises(calibrate_suite.CalibrationRefused) as caught:
            self.calibrate_with(fail)
        self.assertEqual(caught.exception.reason, "private_suite_error")

    def test_the_exit_status_and_the_printed_status(self) -> None:
        import contextlib
        import io

        from tools import calibrate_suite

        def record(ok: bool) -> dict[str, Any]:
            return {"ok": ok, "kept": not ok, "node_key": NODE, "target_id": "fortran_cpu",
                    "calibration_key": "k", "findings": [] if ok else ["f"],
                    "controls": [{"id": "correct", "stage": "tests", "unmet": []}]}

        for ok, rc, status in ((True, 0, "calibrated"), (False, 1, "not_calibrated")):
            with self.subTest(ok=ok):
                out = io.StringIO()
                with mock.patch.object(calibrate_suite, "calibrate",
                                       return_value=record(ok)), \
                        contextlib.redirect_stdout(out):
                    self.assertEqual(calibrate_suite.main([self.NODE, "--repo-root",
                                                           str(SAMPLE_ROOT)]), rc)
                printed = json.loads(out.getvalue())
                self.assertEqual((printed["status"], printed["kept"]), (status, not ok))
        out = io.StringIO()
        with mock.patch.object(calibrate_suite, "calibrate", side_effect=(
                calibrate_suite.CalibrationRefused("r", "d"))), \
                contextlib.redirect_stdout(out):
            self.assertEqual(calibrate_suite.main([self.NODE]), 2)
        self.assertEqual(json.loads(out.getvalue())["status"], "refused")


#: The finding of a defective control whose `p_u` failed with no value judged.
_UNOBSERVED = ("control 'short' fails the private tests ['p_u'] with no value judged, on a "
               "target case its run wrote no record for")
#: A defective control's scoring whose `p_u` failed by value.
_CAUGHT = {"stage": "tests", "unmet": ["p_u"], "tests": [
    {"test_id": "p_u", "expected": "pass", "status": "fail",
     "evaluated": [{"case": "d0", "value": 1.0, "rhs": 0, "satisfied": False}]}]}


class CalibrationFindingsTests(unittest.TestCase):
    """`private_suite.calibration_findings` over outcomes built by hand."""

    def suite(self, *, fails: tuple[str, ...] = ("p_u",),
              targets: tuple[str, ...] = ("d0",)) -> ps.Suite:
        return mock.Mock(controls=[mock.Mock(control_id="correct", fails=()),
                                   mock.Mock(control_id="short", fails=fails)],
                         tests=[{"test_id": "p_u", "target_cases": list(targets)}])

    def test_a_control_caught_by_a_value_calibrates(self) -> None:
        self.assertEqual(ps.calibration_findings(self.suite(), {
            "correct": {"stage": "tests", "unmet": []}, "short": _CAUGHT}), [])

    def test_a_control_with_no_outcome_is_a_finding(self) -> None:
        findings = ps.calibration_findings(self.suite(), {"short": _CAUGHT})
        self.assertEqual(findings, ["control 'correct' was not scored"])

    def test_a_test_failed_only_on_cases_the_run_wrote_no_record_for_is_no_catch(
            self) -> None:
        """A predicate that could not be evaluated (`primary_evidence`: `reason:
        evaluation_error`) is a catch on a case the run wrote a final record for — the record
        is the control's output and the suite refused it — and none on any other."""
        unobserved = copy.deepcopy(_CAUGHT)
        unobserved["tests"][0]["evaluated"] = [
            {"case": "d0", "satisfied": False, "reason": "evaluation_error", "error": "x"}]
        correct = {"stage": "tests", "unmet": []}
        findings = ps.calibration_findings(self.suite(), {"correct": correct,
                                                          "short": unobserved})
        self.assertEqual(findings, [_UNOBSERVED])
        unobserved["captured"] = ["d1"]
        self.assertEqual(ps.calibration_findings(self.suite(), {
            "correct": correct, "short": unobserved}), [_UNOBSERVED])
        # A record the run wrote for the case, whatever it held, is a catch.
        unobserved["captured"] = ["d0"]
        self.assertEqual(ps.calibration_findings(self.suite(), {
            "correct": correct, "short": unobserved}), [])
        # Not when the test targets a case the run wrote nothing for, though the error is
        # reported against the one it did (the evaluation loads every target's record).
        self.assertEqual(ps.calibration_findings(self.suite(targets=("d0", "d1")), {
            "correct": correct, "short": unobserved}), [_UNOBSERVED])
        unobserved["captured"] = ["d0", "d1"]
        self.assertEqual(ps.calibration_findings(self.suite(targets=("d0", "d1")), {
            "correct": correct, "short": unobserved}), [])
        unobserved["captured"] = ["d0"]
        # So is one value that did not hold beside an unwritten case.
        unobserved["captured"] = []
        unobserved["tests"][0]["evaluated"].append(_CAUGHT["tests"][0]["evaluated"][0])
        self.assertEqual(ps.calibration_findings(self.suite(), {
            "correct": correct, "short": unobserved}), [])

    def test_a_suite_with_no_control_meant_to_fail_is_a_finding(self) -> None:
        findings = ps.calibration_findings(self.suite(fails=()), {
            "correct": {"stage": "tests", "unmet": []},
            "short": {"stage": "tests", "unmet": []}})
        self.assertEqual(findings, [(
            "no control is declared to fail a private test: the suite is shown to detect "
            "nothing")])

    def test_a_correct_control_stopped_before_its_tests_is_a_finding(self) -> None:
        for stage in ("assemble", "contract", "build", "run", "evaluate"):
            with self.subTest(stage=stage):
                findings = ps.calibration_findings(self.suite(), {
                    "correct": {"stage": stage, "ok": False, "findings": "x"},
                    "short": _CAUGHT})
                self.assertEqual(len(findings), 1, findings)
                self.assertIn(f"'correct' did not reach its tests (stage {stage})",
                              findings[0])


RUNNER = "x_runner.f90"


class _LeafRunner(_Calibrating):
    """A node whose runner the leaf writes, as a harness's is: each bundle holds a model and a
    runner, and the suite declares the driver the scoring builds in place of the runner. The
    replaced build makes the binary from the tree's runner, one step short when the model
    says SHORT; each bundle's own runner exits 3 (`_CRASH`), so a scoring that built it would
    not reach its tests."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(self.conductor, "_conductor_authors_runner",
                                    return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def compile_project(self, args: dict[str, Any]) -> dict[str, Any]:
        self.builds.append(dict(args))
        src = Path(args["project_dir"])
        runner = (src / RUNNER).read_text()
        if "SHORT" in (src / MODEL).read_text():
            runner = runner.replace('n, dt, t0, every = d["inputs.n_step"]',
                                    'n, dt, t0, every = d["inputs.n_step"] - 1')
        bin_dir = next(Path(a.split("=", 1)[1]) for a in args["extra_args"]
                       if a.startswith("BINDIR="))
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / f"{self.refs.spec_id}_runner").write_text(runner)
        return {"ok": True, "return_code": 0, "stdout": "", "stderr": "",
                "command_id": f"build-{len(self.builds)}"}

    def write_suite(self, doc: dict[str, Any] | None = None,
                    controls: dict[str, str] | None = None, *,
                    roles: tuple[str, ...] = ("model", "runner")) -> Path:
        doc = doc or _suite_doc()
        doc.setdefault("drivers", {LANG: "driver.py"})
        doc["controls"] = {LANG: [
            {"id": "correct", "sources": [f"correct/{n}" for n in ("bundle.yaml", MODEL, RUNNER)]},
            {"id": "short", "sources": [f"short/{n}" for n in ("bundle.yaml", MODEL, RUNNER)],
             "fails": ["p_u"]}]}
        directory = self.repo / SPEC / ps.SUITE_DIR
        directory.mkdir(parents=True, exist_ok=True)
        (directory / ps.SUITE_FILE).write_text(yaml.safe_dump(doc))
        (directory / "driver.py").write_text(_LOOP_RUNNER)
        manifest = yaml.safe_dump({"files": [{"logical_path": name, "role": role} for name, role
                                             in zip((MODEL, RUNNER), roles)]})
        for cid, model in (controls or {"correct": "model", "short": "SHORT"}).items():
            (directory / cid).mkdir(exist_ok=True)
            (directory / cid / "bundle.yaml").write_text(manifest)
            (directory / cid / MODEL).write_text(model)
            (directory / cid / RUNNER).write_text(_CRASH)
        return directory

    def private(self) -> tuple[ps.Suite, ps.PrivateCases]:
        suite = ps.load(self.repo, SPEC, LANG)
        return suite, ps.check(suite, self.ir, spec_kind="problem", leaf_runner=True)


class LeafRunnerCalibrateTests(_LeafRunner):
    """`calibrate_private_suite` on a node whose runner the leaf writes (#788 decision
    2026-12-09, PR-4): each control's model is built with the suite's driver."""

    def test_each_control_is_built_with_the_driver_in_place_of_its_runner(self) -> None:
        self.write_suite()
        record = self.calibrate()
        self.assertEqual((record["ok"], record["findings"]), (True, []), record)
        self.assertEqual([(c["id"], c["stage"], c["unmet"]) for c in record["controls"]],
                         [("correct", "tests", []), ("short", "tests", ["p_u"])])

    def test_a_control_with_no_runner_to_replace_does_not_lay_out(self) -> None:
        self.write_suite(roles=("model", "helper"))
        record = self.calibrate()
        self.assertEqual([c["stage"] for c in record["controls"]], ["assemble", "assemble"])
        self.assertIn("the bundle holds 0 files of role 'runner'",
                      record["controls"][0]["findings"])
        self.assertEqual(self.builds, [])

    def test_the_conductor_asks_whether_the_leaf_writes_the_runner(self) -> None:
        """`_private_suite_checked` hands `check` the conductor's own answer."""
        self.write_suite()
        ir_dir = self.repo / self.refs.ir_ref
        with mock.patch.object(ps, "check", return_value="checked") as check:
            self.conductor._private_suite_checked(self.refs)
        self.assertIs(check.call_args.kwargs["leaf_runner"], True)
        self.assertTrue((ir_dir / "spec.ir.yaml").is_file())
        with mock.patch.object(self.conductor, "_conductor_authors_runner",
                               return_value=True), \
                mock.patch.object(ps, "check", return_value="checked") as check:
            self.conductor._private_suite_checked(self.refs)
        self.assertIs(check.call_args.kwargs["leaf_runner"], False)


class PrivateSuiteTreeTests(unittest.TestCase):
    """`_private_suite_tree` lays out the bundle's files and what the host renders beside them,
    the runner from the run IR it is handed."""

    def tree(self, *, authors_runner: bool) -> tuple[Path, list[Any]]:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        conductor = wc.Conductor(repo_root=Path(td.name), orchestration_id="o",
                                 orchestration_agent_run_id="o", env={},
                                 target_profile=FORTRAN_CPU)
        refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                           target_id=FORTRAN_CPU.target_id)
        conductor._phase_closure_bindings[(NODE, conductor.PRIVATE_SUITE_PHASE)] = [
            {"node_key": "component/h@1", "interface_header_ref": "x/h_api.h",
             "interface_header_sha256": "s"}, {"node_key": "component/g@1"}]
        copied: list[Any] = []
        run_ir = {"marker": "run-ir"}

        def copy_bound(refs_, phase, nk, ref, sha, dest):
            copied.append((phase, nk, ref, dest.name))
            dest.write_text("dep")

        with mock.patch.object(conductor, "_conductor_authors_runner",
                               return_value=authors_runner), \
                mock.patch.object(conductor, "_runner_basename", return_value="x_runner.f90"), \
                mock.patch.object(conductor, "_runner_text",
                                  side_effect=lambda r, ir: f"RUNNER {ir['marker']}"), \
                mock.patch.object(conductor, "_interface_header_text",
                                  return_value=("x_api.h", "HEADER")), \
                mock.patch.object(conductor, "_copy_bound_file", side_effect=copy_bound), \
                mock.patch.object(conductor, "_build_leaf_bundle_graph",
                                  return_value="graph"), \
                mock.patch.object(conductor, "_render_leaf_makefile_from_graph",
                                  side_effect=lambda r, g: f"CONTROL {g}"), \
                mock.patch.object(conductor, "_control_file_basename",
                                  return_value="Makefile"):
            src = Path(td.name) / "src"
            conductor._private_suite_tree(refs, {"files": [
                {"logical_path": MODEL, "content": "MODEL"}]}, run_ir, src)
        return src, copied

    def test_the_host_rendered_files_sit_beside_the_bundle(self) -> None:
        src, copied = self.tree(authors_runner=True)
        self.assertEqual({p.name: p.read_text() for p in src.iterdir()}, {
            MODEL: "MODEL", "x_runner.f90": "RUNNER run-ir", "x_api.h": "HEADER",
            "h_api.h": "dep", "Makefile": "CONTROL graph"})
        self.assertEqual(copied, [(wc.Conductor.PRIVATE_SUITE_PHASE, "component/h@1",
                                   "x/h_api.h", "h_api.h")])

    def test_a_leaf_authored_runner_is_not_rendered(self) -> None:
        src, _ = self.tree(authors_runner=False)
        self.assertNotIn("x_runner.f90", {p.name for p in src.iterdir()})


if __name__ == "__main__":
    unittest.main()

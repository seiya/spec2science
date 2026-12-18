#!/usr/bin/env python3
"""`Validate.execute` at an execution site (issue #293, PR-3): the conductor's wiring of
`tools/remote_execution.py`.

The rows drive the production entry point — `Conductor._execute_inproc`, and
`_run_deterministic_substep` where the routing of a failure is the subject — end to end through
the same `ssh` / `scp` shims `tools/tests/test_remote_execution.py` uses: the "site" is a
directory under the test's temporary tree, reached by running the command string locally. What is
mocked is the post-execute gate's process (every other `subprocess.run` is the real one, the
shims' included) and, in two rows, the device probe the `hardware` package names — the local-site
row also mocks `_control_file_module`, to observe that no build control file is shipped.
"""

from __future__ import annotations

import itertools
import json
import os
import platform
import re
import stat
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path
from unittest import mock

import tools.workflow_conductor as wc
from tools.backends import registry
from tools.execution_sites import Site
from tools.framework_root import framework_tool
from tools.host_execution import LOCAL_SITE, launch_shape, serial_execution_env
from tools.primary_evidence import PrimaryEvidenceError
from tools.tests.llm_samples import sample_config_with as _cfg
from tools.tests.target_fixtures import TARGET_ID, profile_with
from tools.tests.test_remote_execution import (
    _SBATCH_SHIM,
    _SCONTROL_SHIM,
    _SCP_SHIM,
    _SSH_SHIM,
    _reap_shim_jobs,
)
from tools.tests.test_workflow_conductor import _build_runtime, _TargetedConductor

#: The shipped runner: writes the evidence the execute body reads into its working directory,
#: records its argv and cwd, and exits with `$RUNNER_RC`.
_RUNNER = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    # A confined local run is declared no variable of the test's (issue #764): its knobs come
    # in a file beside the binary, which the run is bound.
    _knobs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knobs.json")
    if os.path.exists(_knobs):
        os.environ.update(json.load(open(_knobs)))
    spec = sys.argv[sys.argv.index("--cases") + 1]
    cases = sys.argv[sys.argv.index("--cases") + 2:]
    # What the host laid out for this run, read before the runner writes anything of its own:
    # the case files beside the IR it was handed, and the directories below its snapshots.
    seen_inputs = {}
    for c in cases:
        path = os.path.join(os.path.dirname(spec), "case_inputs", c + ".json")
        seen_inputs[c] = open(path).read() if os.path.exists(path) else None
    seen_dirs = sorted(os.listdir("raw/state_snapshots")) if os.path.isdir(
        "raw/state_snapshots") else []
    # The quality check's run comes from this file's own control file, which creates nothing.
    os.makedirs("raw/state_snapshots/series", exist_ok=True)
    # `SECRET_FAIL=<where>:<case>`: in the run `<where>` names (`checked`, `qc`, or
    # `threads=<n>`), print every case's inputs to stderr, then exit 4 in `<case>` before its
    # final capture — a candidate carrying hidden inputs back to its repair.
    _where, _, _stop = os.environ.get("SECRET_FAIL", "").partition(":")
    _here = ("checked" if os.path.basename(os.path.dirname(os.path.abspath(__file__)))
             == "bin_checked" else "qc" if os.environ.get("RUNDIR")
             else "threads=" + str(os.environ.get("OMP_NUM_THREADS")))
    _leak = bool(_stop) and _where == _here
    if _leak:
        for c in cases:
            print("SECRET-" + c + " " + str(seen_inputs.get(c)), file=sys.stderr)
    for c in cases:
        if _leak and c == _stop:
            sys.exit(4)
        json.dump({"v": 0.0, "step": 1, "t": 1.0},
                  open("raw/state_snapshots/" + c + ".json", "w"))
        # Every case's series chunk 0, on every node, loop or not (issue #644 P4), unless a row
        # about a missing series withholds it.
        if not os.environ.get("NO_SERIES"):
            json.dump({"step": [], "t": []},
                      open("raw/state_snapshots/series/" + c + "__0.json", "w"))
        # The host-rendered driver's other captures (issue #589), when a row asks for them: a
        # state record, or a series chunk of lists (issue #644 P4).
        if os.environ.get("DRIVER_FILES"):
            for name in os.environ["DRIVER_FILES"].split(","):
                sub, _, stem = name.partition(":")
                doc = ({"step": [1], "t": [1.0]} if sub == "series"
                       else {"v": 0.0, "step": 1, "t": 1.0})
                json.dump(doc, open("raw/state_snapshots/" + sub + "/" + c + stem + ".json", "w"))
    # An honest harness reports the thread count the run was launched with (issue #512).
    threads = os.environ.get("OMP_NUM_THREADS")
    json.dump({} if threads is None else {"parallelism": {"threads_per_rank": int(threads)}},
              open("perf.json", "w"))
    json.dump({"argv": sys.argv, "cwd": os.getcwd(),
               "omp_num_threads": os.environ.get("OMP_NUM_THREADS"),
               "case_inputs": seen_inputs, "snapshot_dirs": seen_dirs}, open("argv.json", "w"))
    print("runner out")
    print("runner err", file=sys.stderr)
    if os.environ.get("FAIL_THREADS") and \
            os.environ.get("OMP_NUM_THREADS") == os.environ["FAIL_THREADS"]:
        print("boom under " + os.environ["FAIL_THREADS"] + " threads", file=sys.stderr)
        for i in range(60):
            print("frame %02d " % i + "x" * 300, file=sys.stderr)
        print("launcher summary: one process exited", file=sys.stderr)
        sys.exit(3)
    # A run that leaves a symbolic link among its captures (issue #764): every run, or the one
    # `LINK_CAPTURE` names as `SECRET_FAIL` does.
    if os.environ.get("LINK_CAPTURE") in ("1", _here):
        os.symlink(cases[0] + ".json", "raw/state_snapshots/linked.json")
    sys.exit(int(os.environ.get("RUNNER_RC") or 0))
''')

#: The build control file the quality check runs: its test target runs the shipped runner the
#: way the conductor's variables say to, in `RUNDIR`.
_MAKEFILE = textwrap.dedent('''\
    BIN ?= spec_x_runner
    test:
    \tcd $(RUNDIR) && $(BINDIR)/$(BIN) --cases $(SPEC) $(CASES)
''')


#: One test over both cases, judged from the capture the runner writes: the host verdict of each
#: shape's run is what the quality check compares (issue #582).
_IR = textwrap.dedent('''\
    case:
      test_case_set:
        - case_id: c_alpha
        - case_id: c_beta
    io_contract:
      raw_requirements:
        required_evidence:
          - artifact: state_snapshots
            required: true
            schema:
              variables:
                - {name: v, shape_expr: scalar}
              time_variable: t
              time_shape_expr: scalar
      tests:
        - test_id: t_v
          expected_outcome: pass
          target_cases: [c_alpha, c_beta]
          quantities: [v_bound]
      predicates:
        - {test_id: t_v, quantity: v_bound, target_cases: [c_alpha, c_beta], expr: final.v,
           op: le, value: 1.0, per_case: true}
''')


def _real_gate_free_run(real):
    """`subprocess.run` with the post-execute gate answered 0 and every other call real."""

    def run(cmd, *args, **kwargs):
        if isinstance(cmd, list) and framework_tool("validate_pipeline_semantics.py") in cmd:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real(cmd, *args, **kwargs)

    return run


class _Node:
    """A scratch repository with one built node, a shim-reached site and a conductor for it."""

    def __init__(self, tmp: str, *, target=None, site: Site | None = None) -> None:
        self.root = Path(tmp)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.shims = self.root / "shims"
        self.shims.mkdir()
        for name, body in (("ssh", _SSH_SHIM), ("scp", _SCP_SHIM)):
            p = self.shims / name
            p.write_text(body)
            p.chmod(p.stat().st_mode | stat.S_IXUSR)
        self.log = self.root / "shim.log"
        self.log.touch()
        self.workdir = self.root / "remote" / "jobs"
        self.workdir.mkdir(parents=True)
        self.site = site if site is not None else Site(
            site_id="box", executes=("cpu",), host="box", workdir=str(self.workdir))
        self.target = target if target is not None else profile_with()
        self.conductor = _TargetedConductor(
            repo_root=self.repo, orchestration_id="orch_1", orchestration_agent_run_id="x",
            llm_config=_cfg("claude"), env={}, target_profile=self.target, site=self.site)
        self.refs = wc.NodeRefs(
            target_id=TARGET_ID, node_key="component/spec_x@0.1.0",
            spec_path="spec/component/spec_x", ir_id="x_1", pipeline_id="x_1",
            source_id="src_1", binary_id="bin_1", run_id="run_1", source_binary_id="bin_1")
        ir = self.repo / self.refs.ir_ref
        ir.mkdir(parents=True)
        (ir / "spec.ir.yaml").write_text(_IR, encoding="utf-8")
        self.src = self.repo / self.refs.source_dir() / "src"
        self.src.mkdir(parents=True)
        # The tree Build compiled: the control file the quality check runs, and a source file
        # it does not need, which must not be shipped.
        self.tree = self.repo / self.refs.binary_dir() / "src"
        self.tree.mkdir(parents=True)
        (self.tree / "Makefile").write_text(_MAKEFILE, encoding="utf-8")
        (self.tree / "kernel.f90").write_text("! not shipped\n", encoding="utf-8")
        bin_dir = self.repo / self.refs.binary_dir() / "bin"
        bin_dir.mkdir(parents=True)
        self.binary = bin_dir / "spec_x_runner"
        self.binary.write_text(_RUNNER, encoding="utf-8")
        self.binary.chmod(0o755)
        # The bounds-checked binary Build makes beside it (issue #589 PR-0): the same runner.
        self.checked_binary = bin_dir.parent / "bin_checked" / "spec_x_runner"
        self.checked_binary.parent.mkdir(parents=True)
        self.checked_binary.write_text(_RUNNER, encoding="utf-8")
        self.checked_binary.chmod(0o755)
        self.built_at(self.site.site_id)
        self.node_dir = self.repo / self.refs.run_node_dir()

    def built_at(self, site_id: str | None, host: str | None = "same",
                 machine: str | None = "same") -> None:
        """Record where the binary was built (`binary_meta.json#environment.build_site`, issue
        #333) — by default the site it runs at and that site's host, which `Validate.execute`
        requires; None writes a record with no `environment`, as a build-1 record has none.
        `machine` is the building machine's `uname -m`, by default the shim site's (this
        host's); None leaves it out."""
        if machine == "same":
            machine = platform.machine()
        if host == "same":
            host = self.site.host if site_id == self.site.site_id else None
        meta: dict = {"binary_id": self.refs.binary_id}
        if site_id is not None:
            meta["environment"] = {"platform": {"site": site_id,
                                                **({} if machine is None else
                                                   {"machine": machine})},
                                   "build_site": {"site": site_id, "host": host},
                                   "compiler_version": None}
        (self.repo / self.refs.binary_dir() / "binary_meta.json").write_text(
            json.dumps(meta), encoding="utf-8")

    def env(self, **knobs: str):
        env = {"PATH": f"{self.shims}{os.pathsep}{os.environ['PATH']}",
               "SHIM_LOG": str(self.log)}
        env.update(knobs)
        # A local run is confined and declared the wrapper's base environment alone (issue
        # #764), so the runner reads its knobs from a file beside each binary as well.
        for directory in (self.binary.parent, self.checked_binary.parent):
            (directory / "knobs.json").write_text(json.dumps(knobs), encoding="utf-8")
        return mock.patch.dict(os.environ, env)

    def execute(self, **knobs: str) -> dict:
        with self.env(**knobs), mock.patch.object(
                subprocess, "run", side_effect=_real_gate_free_run(subprocess.run)):
            return self.conductor._execute_inproc(self.refs, "arid-1")

    def substep(self, **knobs: str):
        with self.env(**knobs), mock.patch.object(
                subprocess, "run", side_effect=_real_gate_free_run(subprocess.run)):
            return self.conductor._run_deterministic_substep(
                self.refs, "validate", "execute", "arid-1", {})

    def log_entries(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]


class ExecuteAtARemoteSiteTests(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.n = _Node(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_the_quality_check_at_a_site_is_the_build_system_s(self) -> None:
        """The site runs the build system's preset (`build_execute.QUALITY_CHECK_PRESET`, issue
        #424 PR-2), not one spelled in the conductor: moving the backend's preset moves the
        command the job runs and the one its log records."""
        from tools.backends.build_system.make import execute
        n = self.n
        with mock.patch.object(execute, "QUALITY_CHECK_PRESET", "make_check"):
            n.execute()
        qc_log = n.log_entries(n.src / "command_log.jsonl")
        self.assertEqual([e["command"] for e in qc_log], [["make", "check"]])

    def test_the_evidence_and_the_records_are_the_local_paths_own(self) -> None:
        n = self.n
        # The "site" answers `hostname` with a name of its own, so the platform record can only
        # be the site's answer: the shim runs on this machine, and without this the host's
        # own record would satisfy every assertion below.
        fake = n.root / "site_bin"
        fake.mkdir()
        (fake / "hostname").write_text("#!/bin/sh\necho site-node-zz\n")
        (fake / "hostname").chmod(0o755)
        out = n.execute(SHIM_SSH_PATH=f"{fake}{os.pathsep}{os.environ['PATH']}")
        self.assertEqual(out["returncode"], 0, out)
        job = f"{n.workdir}/orch_1/arid-1"

        # What ran at the site: the shipped runner, by its remote path, in the job's run
        # directory, with both case ids.
        run_tmp = n.repo / "workspace" / "tmp" / "arid-1" / "run"
        argv = json.loads((run_tmp / "argv.json").read_text())
        self.assertEqual(argv["argv"][1:], ["--cases", f"{job}/cases/cases",
                                            "c_alpha", "c_beta"])
        self.assertEqual(argv["argv"][0], f"{job}/bin/spec_x_runner")
        self.assertEqual(argv["cwd"], f"{job}/run")
        # The quality check ran the same runner in its own directory, and its output came back.
        qc_tmp = n.repo / "workspace" / "tmp" / "arid-1" / "qc_run"
        self.assertEqual(json.loads((qc_tmp / "argv.json").read_text())["cwd"], f"{job}/qc_run")
        # The job directory carries the store's directories below `raw/state_snapshots/`, the
        # runner being the node's own (the IR names no host-rendered kind) or not: every runner
        # writes through the harness (issue #644 P4, reversing issue #368's rule).
        for sub in ("initial", "history", "restart_point", "series"):
            self.assertTrue((run_tmp / "raw" / "state_snapshots" / sub).is_dir(), sub)
        # Promoted from the collected run directory, as the local path promotes its own.
        self.assertTrue((n.node_dir / "raw" / "state_snapshots" / "c_alpha.json").is_file())
        self.assertEqual(json.loads((n.node_dir / "quality_check.json").read_text())["status"],
                         "pass")
        self.assertEqual((n.node_dir / "stdout.log").read_text(), "runner out\n")
        self.assertEqual((n.node_dir / "stderr.log").read_text(), "runner err\n")

        # Shipped: the binary, the IR, its case files and the build control file — nothing else
        # of src/.
        shipped = {str(p.relative_to(n.root / "repo" / "workspace" / "tmp" / "arid-1" / "site"
                                     / "stage")) for p in
                   (n.repo / "workspace" / "tmp" / "arid-1" / "site" / "stage").rglob("*")
                   if p.is_file()}
        # ... and the bounds-checked binary beside the certified one (issue #589 PR-0).
        self.assertEqual(shipped, {"bin/spec_x_runner", "bin_checked/spec_x_runner",
                                   "cases/case_inputs/c_alpha.json",
                                   "cases/case_inputs/c_beta.json", "src/Makefile"})
        # And the job directory is gone from the site.
        self.assertFalse(Path(job).exists())

        # One log entry per command, at the canonical placements, naming LOCAL artifacts.
        run_log = n.log_entries(n.node_dir / "command_log.jsonl")
        qc_log = n.log_entries(n.src / "command_log.jsonl")
        # The run, then one run per sweep shape of the target (issue #512), each in a job
        # directory of its own and recorded at the local directory it came home to.
        shapes = n.target.execution_shapes
        self.assertGreater(len(shapes), 1, "the fixture target declares no sweep; this row "
                                           "would not see a sweep run at a site")
        # ... then the bounds-checked binary, last (issue #589 PR-0).
        self.assertEqual([e["tool_name"] for e in run_log],
                         ["run_program"] * (len(shapes) + 1))
        self.assertEqual([e["tool_name"] for e in qc_log], ["run_quality_checks"])
        sweep_tmp = n.repo / "workspace" / "tmp" / "arid-1" / "sweep"
        checked = run_log[-1]
        self.assertEqual(checked["command"],
                         [str(n.checked_binary.resolve()), *run_log[0]["command"][1:]])
        self.assertEqual(checked["site"]["remote_command"][0],
                         f"{job}/bin_checked/spec_x_runner")
        self.assertEqual((checked["cwd"], checked["site"]["remote_cwd"]),
                         (str(sweep_tmp / "checked"), f"{job}/sweep/checked"))
        self.assertEqual(checked["env_override_keys"],
                         sorted(serial_execution_env(n.target.parallel_backend)))
        self.assertTrue((sweep_tmp / "checked" / "argv.json").is_file())
        run_log = run_log[:-1]
        for shape, entry in zip(shapes[1:], run_log[1:]):
            with self.subTest(shape=shape.label):
                self.assertEqual(entry["cwd"], str(sweep_tmp / shape.label))
                self.assertEqual(entry["site"]["remote_cwd"], f"{job}/sweep/{shape.label}")
                self.assertEqual(entry["command"], run_log[0]["command"])
                self.assertEqual(entry["env_override_keys"],
                                 sorted(launch_shape(n.target, n.site, shape).env))
                self.assertTrue((sweep_tmp / shape.label / "argv.json").is_file())
        quality = json.loads((n.node_dir / "quality_check.json").read_text())
        self.assertEqual([r["label"] for r in quality["shapes"]],
                         [*(s.label for s in shapes), "checked"])
        self.assertTrue(all(r["status"] == "pass" for r in quality["shapes"]))
        self.assertEqual(run_log[0]["command"][0], str(n.binary.resolve()))
        self.assertEqual(run_log[0]["cwd"], str(run_tmp))
        self.assertEqual(qc_log[0]["command"], ["make", "test"])
        self.assertEqual(qc_log[0]["cwd"], str(n.tree))
        self.assertEqual(run_log[0]["site"]["remote_cwd"], f"{job}/run")
        self.assertEqual(qc_log[0]["site"]["remote_cwd"], f"{job}/src")
        # The server's own bounds, passed because no server applies them at a site.
        server = _build_runtime()
        self.assertEqual(run_log[0]["timeout_sec"], server.RUN_PROGRAM_TIMEOUT_SEC)
        self.assertEqual(qc_log[0]["timeout_sec"], server.QUALITY_CHECKS_TIMEOUT_SEC)
        self.assertEqual(run_log[0]["capture_limit"], wc._FULL_CAPTURE_LIMIT)
        self.assertEqual(sorted(qc_log[0]["env_override_keys"]), sorted(
            ["BIN", "BINDIR", "CASES", "OBJDIR", "RUNDIR", "SPEC",
             *serial_execution_env(n.target.parallel_backend)]))
        launch_env = launch_shape(n.target, n.site).env
        self.assertTrue(launch_env, "the fixture target's model sets no env; this row would not "
                                    "tell a passed env from a dropped one")
        self.assertEqual(run_log[0]["env_override_keys"], sorted(launch_env))
        for entry in (*run_log, *qc_log):
            self.assertEqual((entry["orchestration_id"], entry["agent_run_id"]),
                             ("orch_1", "arid-1"))

        trial = json.loads((n.node_dir / "trial_meta.json").read_text())
        refs = trial["source_command_ref"]
        self.assertEqual(refs["run_program"]["command_id"], run_log[0]["command_id"])
        self.assertEqual(refs["run_quality_checks"]["command_id"], qc_log[0]["command_id"])
        env = trial["environment"]
        self.assertEqual(env["platform"]["site"], "box")
        # The site's own answers.
        self.assertEqual((env["platform"]["machine"], env["platform"]["node"]),
                         (platform.machine(), "site-node-zz"))
        self.assertNotEqual(platform.node(), "site-node-zz")
        self.assertIsNone(env["platform"]["gpu"])
        self.assertEqual(env["execution_site"], {
            "site": "box", "host": "box", "scheduler": "none", "job_id": None,
            "remote_dir": job, "queue_wait_ms": 0})

    def test_each_shape_runs_with_its_own_thread_count_and_the_reference_with_one(
            self) -> None:
        """Issue #512: at a site, the certified run takes the profile's thread count, each sweep
        shape its own, and the quality check's serial reference one — the values the runner
        read, not only the variable names the log records."""
        n = self.n
        self.assertEqual(n.execute()["returncode"], 0)
        tmp = n.repo / "workspace" / "tmp" / "arid-1"

        def threads(d: Path) -> str:
            return json.loads((d / "argv.json").read_text())["omp_num_threads"]

        self.assertEqual(threads(tmp / "run"), str(n.target.threads_per_rank))
        self.assertEqual(threads(tmp / "qc_run"), "1")
        self.assertGreater(n.target.threads_per_rank, 1)
        for shape in n.target.sweep_shapes:
            with self.subTest(shape=shape.label):
                self.assertEqual(threads(tmp / "sweep" / shape.label),
                                 str(shape.threads_per_rank))

    def test_a_failing_shape_names_its_cause_and_the_later_ones_do_not_run(self) -> None:
        """Issue #512: a shape whose run fails is recorded with its exit status; at a site the
        job then runs no later command, and the later shape's row names the shape that stopped
        it — not the serial reference, which passed. The local path stops the same way (a
        kernel that hangs under one shape would otherwise hold the run for a timeout per later
        shape). On a harness-shape node the record keeps the end of its stderr, which the repair
        excerpt quotes; on a node whose runner the host renders it keeps none, and the excerpt
        names the first case with no final record instead (here none: every case wrote one)."""
        shapes = self.n.target.sweep_shapes
        self.assertGreaterEqual(len(shapes), 2)
        fail = str(shapes[0].threads_per_rank)
        for where, harness in (("site", True), ("local", True), ("site", False),
                               ("local", False)):
            with self.subTest(where=where, harness=harness), \
                    tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                                      return_value=not harness):
                n = _Node(tmp, site=None if where == "site" else Site(LOCAL_SITE, ("cpu",)))
                self.assertEqual(n.execute(FAIL_THREADS=fail)["returncode"], 0)
                quality = json.loads((n.node_dir / "quality_check.json").read_text())
                rows = {r["label"]: r for r in quality["shapes"]}
                failed = rows[shapes[0].label]
                self.assertFalse(failed["run_ok"])
                record = failed["run_failure"]
                self.assertEqual(record["return_code"], 3)
                later = rows[shapes[1].label]
                self.assertEqual(later["run_failure"],
                                 {"not_run": f"shape {shapes[0].label} failed first"})
                self.assertFalse((n.repo / "workspace" / "tmp" / "arid-1" / "sweep"
                                  / shapes[1].label / "argv.json").exists())
                trial = json.loads((n.node_dir / "trial_meta.json").read_text())
                excerpt = trial["failure_excerpt"]
                self.assertEqual(trial["status"], "fail")
                self.assertIn("the run failed (rc=3)", excerpt)
                self.assertNotIn("serial reference re-run failed", excerpt)
                if not harness:
                    self.assertEqual(record, {"return_code": 3, "error": None,
                                              "case_id": None})
                    self.assertNotIn("boom under", excerpt)
                    self.assertNotIn("runner err", excerpt)
                    self.assertIn("    every case the run was given wrote its final record "
                                  "before it ended", excerpt)
                    continue
                # No case line on a harness-shape node: today's quote, and nothing added.
                self.assertNotIn("case_id", record)
                self.assertNotIn("first case with no final record", excerpt)
                # The cause is at the top of a long stderr and a summary at the bottom: the
                # record keeps both ends, each bounded (`_SHAPE_STDERR_LINES` / `_CHARS`).
                head, tail = record["stderr_head"], record["stderr_tail"]
                self.assertIn(f"boom under {fail} threads", head.splitlines()[:2])
                self.assertTrue(tail.endswith("launcher summary: one process exited"), tail)
                for part in (head, tail):
                    self.assertLessEqual(len(part.splitlines()), wc._SHAPE_STDERR_LINES)
                    self.assertLessEqual(len(part), wc._SHAPE_STDERR_CHARS)
                self.assertNotIn("frame 30 ", head + tail)
                self.assertIn(f"boom under {fail} threads", excerpt)
                self.assertIn("launcher summary: one process exited", excerpt)
                self.assertFalse(any(len(ln) > wc._EXCERPT_LINE_CHARS + 4
                                     for ln in excerpt.splitlines()
                                     if ln.startswith("    ")))

    def test_no_failed_run_s_stderr_reaches_a_repair_where_the_host_renders_the_runner(
            self) -> None:
        """A run of the quality check that prints every case's inputs to stderr and exits in
        one of them — a sweep shape, the checked row, the serial reference re-run — tells the
        repair the case it stopped in and what the contract evaluates that case from, and
        nothing it printed: the generator of a node whose runner the host renders is not shown
        the test set, and every one of these runs is handed all of it. The operator still reads
        it in the node's `stderr.log`. A harness-shape node, whose generator is seeded every case
        the run is handed, keeps the quote."""
        shapes = self.n.target.sweep_shapes
        knobs = {"sweep shape": f"threads={shapes[0].threads_per_rank}:c_beta",
                 "checked row": "checked:c_beta",
                 "serial reference": "qc:c_beta"}
        for (what, knob), harness in itertools.product(knobs.items(), (False, True)):
            with self.subTest(what=what, harness=harness), \
                    tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                                      return_value=not harness):
                n = _Node(tmp, site=Site(LOCAL_SITE, ("cpu",)))
                self.assertEqual(n.execute(SECRET_FAIL=knob)["returncode"], 0)
                trial = json.loads((n.node_dir / "trial_meta.json").read_text())
                self.assertEqual(trial["status"], "fail")
                excerpt = trial["failure_excerpt"]
                self.assertIn("(rc=" + ("2" if what == "serial reference" else "4"), excerpt)
                quality = (n.node_dir / "quality_check.json").read_text()
                # The operator keeps the run's stderr, in a file no repair is handed.
                self.assertIn("SECRET-c_alpha", (n.node_dir / "stderr.log").read_text())
                if harness:
                    self.assertIn("SECRET-c_alpha", excerpt)
                    self.assertNotIn("first case with no final record", excerpt)
                    continue
                self.assertNotIn("SECRET-", excerpt)
                self.assertNotIn("SECRET-", quality)
                self.assertIn("    the first case with no final record was c_beta: inputs ",
                              excerpt)

    def test_a_shape_whose_directory_is_refused_names_no_case_and_no_entry(self) -> None:
        """A sweep shape that leaves a symbolic link among its captures (issue #764) fails, and
        the host reads nothing in its directory: on a node whose runner the host renders its
        row records that the case is not known (`case_known: false`) rather than reading the
        store through the link, and the excerpt names neither a case nor the entry, whose path
        the operator reads in `stderr.log`."""
        shape = self.n.target.sweep_shapes[0]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                wc.Conductor, "_conductor_authors_runner", return_value=True):
            n = _Node(tmp, site=Site(LOCAL_SITE, ("cpu",)))
            self.assertEqual(n.execute(LINK_CAPTURE=f"threads={shape.threads_per_rank}")
                             ["returncode"], 0)
            quality = json.loads((n.node_dir / "quality_check.json").read_text())
            record = {r["label"]: r for r in quality["shapes"]}[shape.label]["run_failure"]
            self.assertIs(record["case_known"], False)
            self.assertNotIn("case_id", record)
            self.assertTrue(record["error"].startswith(wc.RUN_DIR_ENTRY_REFUSED), record)
            excerpt = json.loads((n.node_dir / "trial_meta.json").read_text())[
                "failure_excerpt"]
            self.assertIn("    the first case with no final record is not known: the host did "
                          "not read the run's directory", excerpt)
            self.assertNotIn("linked.json", excerpt)
            self.assertIn("linked.json", (n.node_dir / "stderr.log").read_text())

    def test_a_reference_that_exits_non_zero_fails_with_no_further_shape(self) -> None:
        """Issue #674: on a target with neither a sweep shape nor a checked row, a quality-check
        re-run that writes complete captures and then exits non-zero agrees with the certified
        run on every row; the conductor fails it on the re-run's own exit and names the return
        code and the re-run's stderr in the excerpt. The post-execute gate is answered 0, so
        this observes the conductor's decision alone. The same target exiting 0 passes."""
        target = profile_with(execution={"threads_per_rank": 1})
        self.assertEqual(list(target.sweep_shapes), [])
        for where in ("site", "local"):
            for rc in (1, 0):
                with self.subTest(where=where, rc=rc), tempfile.TemporaryDirectory() as tmp:
                    n = _Node(tmp, target=target,
                              site=None if where == "site" else Site(LOCAL_SITE, ("cpu",)))
                    (n.tree / "Makefile").write_text(
                        _MAKEFILE + "\techo 'qc reference boom' >&2\n"
                        + "".join(f"\techo 'qc frame {i}' >&2\n" for i in range(1, 41))
                        + f"\texit {rc}\n",
                        encoding="utf-8")
                    # The runner here writes no initial capture: a node whose runner the host
                    # does not render (the kind is read off the node key since issue #816 W-2c).
                    with mock.patch("tools.checked_build.checked_shape", return_value=None), \
                            mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                                              return_value=False):
                        self.assertEqual(n.execute()["returncode"], 0)
                    qc_log = [e for e in n.log_entries(n.src / "command_log.jsonl")
                              if e["tool_name"] == "run_quality_checks"]
                    self.assertEqual([(e["ok"], e["return_code"] != 0) for e in qc_log],
                                     [(rc == 0, rc != 0)])
                    quality = json.loads((n.node_dir / "quality_check.json").read_text())
                    # The re-run captured every case: the one row agrees with it.
                    self.assertEqual([r["status"] for r in quality["shapes"]], ["pass"])
                    self.assertTrue(quality["checks"]["verdict_match"])
                    trial = json.loads((n.node_dir / "trial_meta.json").read_text())
                    # The entry the conductor writes names that record at the canonical
                    # placement, the source's own `src/` log (COMMAND_LOG_PLACEMENT.md); no gate
                    # re-checks it since issue #674, so this row pins it.
                    self.assertEqual(trial["source_command_ref"]["run_quality_checks"], {
                        "tool_name": "run_quality_checks",
                        "command_id": qc_log[0]["command_id"],
                        "command_log_ref": (n.src / "command_log.jsonl").relative_to(
                            n.repo).as_posix()})
                    if rc == 0:
                        self.assertEqual(quality["status"], "pass")
                        self.assertEqual(trial["status"], "pass")
                        continue
                    self.assertEqual(quality["status"], "fail")
                    self.assertEqual(trial["status"], "fail")
                    self.assertEqual(trial["failure_category"], "quality_check_mismatch")
                    excerpt = trial["failure_excerpt"]
                    self.assertIn("re-run (the serial reference) failed (rc="
                                  f"{qc_log[0]['return_code']!r}); its stderr:", excerpt)
                    # The re-run's stderr (the runner's line, the boom, 40 frames, make's report) is
                    # longer than `_stderr_head_and_tail` keeps whole: the quote is its head and tail —
                    # the cause at the top, make's report of the failed target last — and not
                    # its middle.
                    self.assertGreater(43, 2 * wc._SHAPE_STDERR_LINES)
                    lines = excerpt.splitlines()
                    self.assertIn("    qc reference boom", lines)
                    self.assertIn("    qc frame 8", lines)
                    self.assertNotIn("    qc frame 20", lines)
                    self.assertIn("    qc frame 40", lines)
                    # and the cut is marked, as the first failed shape's quote marks its own
                    self.assertEqual(lines[lines.index("    qc frame 8") + 1], "    ...")
                    self.assertTrue(lines[-1].startswith("    make: ***"), lines[-1])

    def _job_request(self, n: _Node, **knobs: str):
        """Execute, and hand back the `JobRequest` the job really ran from."""
        from tools import remote_execution
        requests = []
        real = remote_execution.execute_job

        def spy(request, *args, **kwargs):
            requests.append(request)
            return real(request, *args, **kwargs)

        with mock.patch.object(remote_execution, "execute_job", side_effect=spy):
            n.execute(**knobs)
        self.assertEqual(len(requests), 1)
        return requests[0]

    def test_the_job_pre_creates_each_capture_dir_for_a_host_rendered_runner(self) -> None:
        # What is on disk is what the job script's `mkdir -p` made at the site: the collected
        # run directory comes home as is. The harness opens a file in each of the store's
        # directories relatively, so the job directory carries them, for the run, every sweep
        # shape and the checked one (issue #589, issue #644 P4).
        n = self.n
        subs = ("initial", "history", "restart_point", "series")
        with mock.patch.object(wc.Conductor, "_conductor_authors_runner", return_value=True):
            request = self._job_request(n)
        tmp = n.repo / "workspace" / "tmp" / "arid-1"
        shapes = [*(s.label for s in n.target.sweep_shapes), "checked"]
        self.assertGreater(len(shapes), 1)
        for prefix in ("run", *(f"sweep/{label}" for label in shapes)):
            for sub in subs:
                with self.subTest(prefix=prefix, sub=sub):
                    self.assertIn(f"{prefix}/raw/state_snapshots/{sub}", request.dirs)
                    self.assertTrue((tmp / prefix / "raw" / "state_snapshots" / sub).is_dir())
            # ...before the binary started, which is what the host-rendered runner relies on.
            self.assertEqual(json.loads((tmp / prefix / "argv.json").read_text())["snapshot_dirs"],
                             sorted(subs), prefix)
        self.assertEqual(len(request.dirs), 2 + (1 + len(shapes)) * len(subs))

    def test_a_harness_s_own_job_pre_creates_them_too(self) -> None:
        # Issue #644 P4 reversed issue #368's rule (a node whose runner is its own got the bare
        # capture directory alone): a harness self-test writes through its own capture
        # interface, which creates no directory, so its job carries the same set.
        n = self.n
        subs = ("initial", "history", "restart_point", "series")
        request = self._job_request(n)
        tmp = n.repo / "workspace" / "tmp" / "arid-1"
        shapes = [*(s.label for s in n.target.sweep_shapes), "checked"]
        self.assertEqual(
            sorted(request.dirs),
            sorted(["qc_run", "build",
                    *(f"{prefix}/raw/state_snapshots/{sub}"
                      for prefix in ("run", *(f"sweep/{label}" for label in shapes))
                      for sub in subs)]))
        for prefix in ("run", *(f"sweep/{label}" for label in shapes)):
            self.assertEqual(json.loads((tmp / prefix / "argv.json").read_text())["snapshot_dirs"],
                             sorted(subs), prefix)

    def test_the_job_ships_each_case_file_the_run_then_reads(self) -> None:
        n = self.n
        ir_path = n.repo / n.refs.ir_ref / "spec.ir.yaml"
        ir_path.write_text(_IR.replace("- case_id: c_alpha\n",
                                       "- case_id: c_alpha\n      inputs: {mode: 3}\n"),
                           encoding="utf-8")
        request = self._job_request(n)
        written = n.repo / "workspace" / "tmp" / "arid-1" / "cases" / "case_inputs"
        self.assertEqual({k: v for k, v in request.ship.items() if "case_inputs" in k},
                         {f"cases/case_inputs/{c}.json": written / f"{c}.json"
                          for c in ("c_alpha", "c_beta")})
        tmp = n.repo / "workspace" / "tmp" / "arid-1"
        for prefix in ("run", *(f"sweep/{s.label}" for s in n.target.sweep_shapes),
                       "sweep/checked", "qc_run"):
            with self.subTest(prefix=prefix):
                seen = json.loads((tmp / prefix / "argv.json").read_text())["case_inputs"]
                self.assertEqual(seen["c_alpha"], '{"inputs.mode":3}\n')
                self.assertEqual(seen["c_beta"], (written / "c_beta.json").read_text())

    def test_a_failing_runner_is_the_kernels_failure_and_the_check_does_not_run(self) -> None:
        n = self.n
        out = n.execute(RUNNER_RC="3")
        self.assertEqual(out["returncode"], 0)
        self.assertIn("[run_program failed: runtime_error]", out["stderr"])
        self.assertIn("runner err", out["stderr"])
        # The repair is told the exit (`runtime_error`), and not the run's own standard error,
        # which the operator reads above (`_runtime_error_notice`).
        trial = json.loads((n.node_dir / "trial_meta.json").read_text())
        self.assertEqual((trial["status"], trial["failure_category"]), ("fail", "runtime_error"))
        self.assertTrue(trial["failure_excerpt"].endswith("\n  exit status 3"))
        self.assertNotIn("runner err", trial["failure_excerpt"])
        run_log = n.log_entries(n.node_dir / "command_log.jsonl")
        self.assertEqual([(e["tool_name"], e["return_code"]) for e in run_log],
                         [("run_program", 3)])
        self.assertEqual(n.log_entries(n.src / "command_log.jsonl"), [])

    def test_a_transport_failure_is_a_deterministic_validate_error_with_no_evidence(
            self) -> None:
        for knobs in ({"SHIM_SSH_FAIL": "spec2science-status"}, {"SHIM_SCP_FAIL": "down"},
                      {"SHIM_SCP_FAIL": "up"}):
            with self.subTest(**knobs), tempfile.TemporaryDirectory() as tmp:
                n = _Node(tmp)
                result = n.substep(**knobs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("deterministic_validate_error", result.stderr)
                self.assertFalse((n.node_dir / "trial_meta.json").exists())
                self.assertEqual(n.log_entries(n.node_dir / "command_log.jsonl"), [])
                self.assertEqual(n.log_entries(n.src / "command_log.jsonl"), [])

    def test_a_stale_job_directory_is_refused_and_left(self) -> None:
        n = self.n
        stale = n.workdir / "orch_1" / "arid-1"
        stale.mkdir(parents=True)
        (stale / "old").write_text("x")
        result = n.substep()
        self.assertIn("deterministic_validate_error", result.stderr)
        self.assertIn("stale job directory", result.stderr)
        self.assertTrue((stale / "old").exists())

    def test_a_binary_built_at_another_site_is_not_run_here(self) -> None:
        """Issue #333: a binary runs at the site that built it. A target mapped elsewhere since
        its Build reuses that Build (the site is in no key), and its binary is refused before
        anything is shipped — as is a record that names no build site (a build-1 record)."""
        n = self.n
        # The site id and its ssh destination: a site whose `host` changed in `sites.yaml` is
        # another machine under the same id (round 2, Codex).
        for (built_at, host), named in (
                (("elsewhere", "elsewhere"), "elsewhere (host elsewhere)"),
                ((LOCAL_SITE, None), LOCAL_SITE),
                (("box", "another-host"), "box (host another-host)"),
                ((None, None), "(none recorded)")):
            with self.subTest(built_at=built_at, host=host):
                n.built_at(built_at, host)
                result = n.substep()
                self.assertEqual(result.returncode, 1, result)
                self.assertIn("deterministic_validate_error", result.stderr)
                self.assertIn(f"was built at site {named} and target {TARGET_ID} now runs at "
                              f"site box (host box)", result.stderr)
                # Both phases: a rebuild that reproduces the bytes leaves the validate key
                # where it was, and `build` alone would adopt the old site's Validate.
                self.assertIn("--rederive build,validate", result.stderr)
                self.assertEqual(n.calls(), [])
                self.assertFalse((n.node_dir / "trial_meta.json").exists())
        # The site it was built at runs it.
        n.built_at("box")
        self.assertEqual(n.execute()["returncode"], 0)
        self.assertTrue(n.calls())

    def test_the_job_asks_for_the_machine_the_binary_was_built_on(self) -> None:
        """PR-3 round 1: a batch site's same site and host can run the job on a node of another
        architecture than the build's; the job script refuses it before anything runs (a
        transport failure, not the kernel's exit 2 from `sh` reading the binary). A remote
        record that names no building machine is refused before anything is contacted."""
        n = self.n
        n.built_at("box", machine="zz_arch")
        result = n.substep()
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("deterministic_validate_error", result.stderr)
        self.assertIn("the machine is not zz_arch", result.stderr)
        self.assertFalse((n.node_dir / "trial_meta.json").exists())
        for machine in (None, ""):
            with self.subTest(machine=machine):
                n.log.write_text("")
                n.built_at("box", machine=machine)
                result = n.substep()
                self.assertEqual(result.returncode, 1, result)
                self.assertIn("records no machine it was built on", result.stderr)
                self.assertEqual(n.calls(), [])

    def test_the_site_must_execute_the_class_before_anything_is_contacted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gpu = profile_with(hardware={"class": "gpu", "architecture": "sm_90"})
            n = _Node(tmp, target=gpu)  # the default site executes cpu only
            result = n.substep()
            self.assertIn("deterministic_validate_error", result.stderr)
            self.assertIn("gpu is not executed at site box", result.stderr)
            self.assertEqual(n.calls(), [])

    def test_the_device_probe_the_class_names_runs_at_the_site(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gpu = profile_with(hardware={"class": "gpu", "architecture": "sm_90"})
            site = Site(site_id="gpu_box", executes=("gpu",), host="box",
                        workdir=str(Path(tmp) / "remote" / "jobs"))
            n = _Node(tmp, target=gpu, site=site)
            fake = types.SimpleNamespace(PLATFORM_PROBE=(
                sys.executable, "-c", "print('Device Z, 9.9'); print('second')"))
            real = registry.capability_module
            with mock.patch.object(registry, "capability_module", side_effect=lambda a, b, c: (
                    fake if (a, c) == ("hardware", "execution") else real(a, b, c))):
                out = n.execute()
            self.assertEqual(out["returncode"], 0, out)
            env = json.loads((n.node_dir / "trial_meta.json").read_text())["environment"]
            self.assertEqual(env["platform"]["gpu"], "Device Z, 9.9")
            self.assertEqual(env["platform"]["site"], "gpu_box")


#: A stand-in for the device trace's program at the site (issue #307), installed under the name
#: the backend's `EXECUTABLES` gives it. Its profiling form runs the rest of its argv after the
#: first `FAKE_TRACE_PREFIX_LEN` arguments (the prefix minus the program) and returns its status;
#: its summary form writes `$FAKE_TRACE_CSV` to `$FAKE_TRACE_SUMMARY` in its cwd, and the export
#: database the stats run writes for a readable report (the last argument's stem + `.sqlite`),
#: and exits `$FAKE_TRACE_RC`.
_FAKE_TRACER = textwrap.dedent('''\
    #!/usr/bin/env python3
    import os, subprocess, sys
    args = sys.argv[1:]
    n = int(os.environ["FAKE_TRACE_PREFIX_LEN"])
    if args[:1] == [os.environ["FAKE_TRACE_PROFILE_WORD"]]:
        sys.exit(subprocess.run(args[n:]).returncode)
    with open(os.environ["FAKE_TRACE_SUMMARY"], "w") as f:
        f.write(os.environ.get("FAKE_TRACE_CSV", ""))
    with open(os.path.splitext(args[-1])[0] + ".sqlite", "w") as f:
        f.write("db")
    sys.exit(int(os.environ.get("FAKE_TRACE_RC") or 0))
''')


class ExecuteLauncherTargetAtARemoteSiteTests(unittest.TestCase):
    """Issue #337 (issue #700 PR-3): a launcher target's `Validate.execute` at a remote site
    composes its job as the local path composes its launches — the run and each sweep shape
    under the launcher with the shape's environment, the serial reference and the checked row
    bare under `serial_execution_env` — for a `none` and a batch site alike. The request is the
    subject: it is captured and the job is not run."""

    class _Captured(Exception):
        pass

    def _request(self, scheduler: str):
        import dataclasses

        import tools.remote_execution as rx

        target = profile_with(parallel={"backend": "mpi"},
                              execution={"threads_per_rank": 1, "ranks": 4,
                                         "process_grid": [2, 2],
                                         "sweep": {"grids": [[4, 1]]}})
        with tempfile.TemporaryDirectory() as tmp:
            n = _Node(tmp, target=target)
            n.conductor.site = n.site = dataclasses.replace(n.site, scheduler=scheduler)
            n.built_at(n.site.site_id)
            seen = {}

            def capture(request_for, **kw):
                seen["request"] = request_for(kw["fresh_dir"])
                raise self._Captured

            with mock.patch.object(rx, "execute_or_adopt_job", side_effect=capture), \
                    self.assertRaises(self._Captured):
                n.execute()
            return target, seen["request"]

    def test_the_runs_are_launched_and_the_references_are_bare(self) -> None:
        launcher = registry.capability_module("parallel", "mpi", "launcher")
        for scheduler in ("none", "slurm"):
            with self.subTest(scheduler=scheduler):
                target, request = self._request(scheduler)
                by_tag = {c.tag: c for c in request.commands}
                local = launch_shape(target)
                run = by_tag["run"]
                self.assertEqual(run.argv[:len(local.argv_prefix)],
                                 launcher.argv_prefix(4))
                for k, v in local.env.items():
                    self.assertEqual(run.env.get(k), v, k)
                self.assertEqual(run.env.get("SPEC2SCIENCE_PROCESS_GRID"), "2,2")
                sweeps = [c for t, c in by_tag.items() if t.startswith("sweep")]
                self.assertEqual(len(sweeps), 1, list(by_tag))
                self.assertEqual(sweeps[0].argv[:3], launcher.argv_prefix(4))
                self.assertEqual(sweeps[0].env.get("SPEC2SCIENCE_PROCESS_GRID"), "4,1")
                serial = serial_execution_env(target.parallel_backend)
                self.assertIn("qc", by_tag)
                self.assertIn("checked", by_tag)
                for tag in ("qc", "checked"):
                    self.assertNotEqual(by_tag[tag].argv[0], launcher.EXECUTABLE, tag)
                    for k, v in serial.items():
                        self.assertEqual(by_tag[tag].env.get(k), v, (tag, k))


class ExecuteTracedAtARemoteSiteTests(unittest.TestCase):
    """The device trace in the remote job (issue #307): the binary runs under the trace's prefix,
    the summary is the job's second command, in the run directory, and its file comes home with
    the collected run directory to be promoted."""

    CSV = "Instances,Name\n3,k(double *, long)\n"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.n = _Node(self._tmp.name, target=profile_with(parallel={"backend": "cuda"}))
        self.shape = launch_shape(self.n.target, self.n.site)
        self.assertIsNotNone(self.shape.trace)
        trace = registry.capability_module("parallel", "cuda", "device_trace")
        self.site_bin = self.n.root / "site_bin"
        self.site_bin.mkdir()
        tracer = self.site_bin / trace.EXECUTABLES[0]
        tracer.write_text(_FAKE_TRACER)
        tracer.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def knobs(self, **extra: str) -> dict[str, str]:
        return {"SHIM_SSH_PATH": f"{self.site_bin}{os.pathsep}{os.environ['PATH']}",
                "FAKE_TRACE_PREFIX_LEN": str(len(self.shape.argv_prefix) - 1),
                "FAKE_TRACE_PROFILE_WORD": self.shape.argv_prefix[1],
                "FAKE_TRACE_SUMMARY": self.shape.trace.summary_file,
                "FAKE_TRACE_CSV": self.CSV, **extra}

    def test_the_trace_is_the_second_command_of_the_job_and_its_summary_comes_home(
            self) -> None:
        n = self.n
        out = n.execute(**self.knobs())
        self.assertEqual(out["returncode"], 0, out)
        job = f"{n.workdir}/orch_1/arid-1"
        run_tmp = n.repo / "workspace" / "tmp" / "arid-1" / "run"
        # The runner ran, under the prefix, in the job's run directory.
        self.assertEqual(json.loads((run_tmp / "argv.json").read_text())["cwd"], f"{job}/run")
        run_log = n.log_entries(n.node_dir / "command_log.jsonl")
        # The run, its trace summary, then the bounds-checked binary bare (issue #589 PR-0).
        self.assertEqual([e["tool_name"] for e in run_log], ["run_program"] * 3)
        binary_run, summary, checked = run_log
        self.assertEqual(checked["command"][0], str(n.checked_binary.resolve()))
        prefix = list(self.shape.argv_prefix)
        self.assertEqual(binary_run["command"][:len(prefix)], prefix)
        self.assertEqual(binary_run["command"][len(prefix)], str(n.binary.resolve()))
        self.assertEqual(summary["command"], list(self.shape.trace.summary_argv))
        self.assertEqual((summary["cwd"], summary["site"]["remote_cwd"]),
                         (str(run_tmp), f"{job}/run"))
        self.assertEqual(summary["env_override_keys"], [])
        self.assertEqual([e["tool_name"] for e in n.log_entries(n.src / "command_log.jsonl")],
                         ["run_quality_checks"])
        # Promoted under its neutral name, and recorded apart from the binary's run.
        self.assertEqual((n.node_dir / "kernel_trace.csv").read_text(), self.CSV)
        trial = json.loads((n.node_dir / "trial_meta.json").read_text())
        self.assertEqual(trial["kernel_trace"]["command_id"], summary["command_id"])
        self.assertEqual(trial["source_command_ref"]["run_program"]["command_id"],
                         binary_run["command_id"])
        self.assertEqual(trial["environment"]["launch"]["argv_prefix"], prefix)

    def test_a_failing_summary_is_a_deterministic_validate_error_and_the_check_does_not_run(
            self) -> None:
        n = self.n
        result = n.substep(**self.knobs(FAKE_TRACE_RC="2"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("deterministic_validate_error", result.stderr)
        self.assertIn("kernel_trace_summary_failed: rc=2", result.stderr)
        self.assertEqual(n.log_entries(n.src / "command_log.jsonl"), [])
        self.assertFalse((n.node_dir / "trial_meta.json").exists())
        self.assertFalse((n.node_dir / "kernel_trace.csv").exists())

    def test_a_failing_runner_under_the_trace_runs_no_summary(self) -> None:
        n = self.n
        out = n.execute(**self.knobs(RUNNER_RC="3"))
        self.assertEqual(out["returncode"], 0)
        self.assertIn("[run_program failed: runtime_error]", out["stderr"])
        run_log = n.log_entries(n.node_dir / "command_log.jsonl")
        self.assertEqual([(e["tool_name"], e["return_code"]) for e in run_log],
                         [("run_program", 3)])


class ExecuteAtTheLocalSiteTests(unittest.TestCase):
    """A local site — the default with no `sites.yaml`, or one that lists more classes — runs
    in-process through the server and contacts nothing."""

    def test_a_local_site_that_executes_the_class_runs_here_and_probes_the_device(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gpu = profile_with(hardware={"class": "gpu", "architecture": "sm_90"})
            n = _Node(tmp, target=gpu, site=Site(LOCAL_SITE, ("cpu", "gpu")))
            fake = types.SimpleNamespace(PLATFORM_PROBE=(sys.executable, "-c", "print('Dev L')"))
            real = registry.capability_module
            with mock.patch.object(registry, "capability_module", side_effect=lambda a, b, c: (
                    fake if (a, c) == ("hardware", "execution") else real(a, b, c))), \
                    mock.patch.object(wc.Conductor, "_control_file_module",
                                      side_effect=AssertionError("no control file is shipped")):
                out = n.execute()
            self.assertEqual(out["returncode"], 0, out)
            self.assertEqual(n.calls(), [], "a local site is reached by no transport")
            env = json.loads((n.node_dir / "trial_meta.json").read_text())["environment"]
            self.assertEqual(env["platform"]["gpu"], "Dev L")
            self.assertEqual(env["platform"]["site"], LOCAL_SITE)
            self.assertEqual(env["execution_site"]["host"], None)
            run_log = n.log_entries(n.node_dir / "command_log.jsonl")
            self.assertNotIn("site", run_log[0])
            self.assertEqual(run_log[0]["cwd"],
                             str(n.repo / "workspace" / "tmp" / "arid-1" / "run"))

    def test_a_binary_a_remote_site_built_is_not_run_here(self) -> None:
        """The where-built check (issue #333) at the local site: a target mapped back to
        `local` after a Build at a remote site does not run that binary on this host."""
        with tempfile.TemporaryDirectory() as tmp:
            n = _Node(tmp, site=Site(LOCAL_SITE, ("cpu",)))
            n.built_at("box")
            with mock.patch.object(_build_runtime(), "tool_run_program",
                                   side_effect=AssertionError("nothing runs")):
                result = n.substep()
            self.assertEqual(result.returncode, 1, result)
            self.assertIn(f"was built at site box and target {TARGET_ID} now runs at site "
                          f"{LOCAL_SITE}", result.stderr)


#: `_IR` with an input the case-file writer refuses (`primary_evidence.evaluate_case_inputs`).
_NON_FINITE_IR = _IR.replace("- case_id: c_alpha\n",
                             "- case_id: c_alpha\n      inputs: {mode: .nan}\n")
assert _NON_FINITE_IR != _IR


class CaseFilesAtExecuteTests(unittest.TestCase):
    """Issue #589 D2: `Validate.execute` writes the case files at every run, for every node, before
    any command — in a directory of its launch, the one thing beside the binary a run is handed
    (issue #816). Driven through `_execute_inproc` at the local site."""

    def _node(self, tmp: str) -> _Node:
        return _Node(tmp, site=Site(LOCAL_SITE, ("cpu",)))

    def _ir(self, n: _Node, mode: int) -> None:
        (n.repo / n.refs.ir_ref / "spec.ir.yaml").write_text(
            _IR.replace("- case_id: c_alpha\n",
                        f"- case_id: c_alpha\n      inputs: {{mode: {mode}}}\n"),
            encoding="utf-8")

    def _case_inputs(self, n: _Node) -> Path:
        return n.repo / "workspace" / "tmp" / "arid-1" / "cases" / "case_inputs"

    def _seen(self, n: _Node) -> dict:
        return json.loads((n.repo / "workspace" / "tmp" / "arid-1" / "run" / "argv.json")
                          .read_text())["case_inputs"]

    def test_a_run_that_leaves_a_symbolic_link_fails_as_the_kernel_s_failure(self) -> None:
        """Issue #764: a local run whose directory holds an entry that is neither a regular
        file nor a directory fails as a run that exited non-zero does — routed to Generate as
        the source's failure — with the entry named, and nothing of it is promoted."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            out = n.execute(LINK_CAPTURE="1")
            self.assertEqual(out["returncode"], 0)
            self.assertIn("[run_program failed: runtime_error]", out["stderr"])
            self.assertIn(wc.RUN_DIR_ENTRY_REFUSED, out["stderr"])
            self.assertIn("linked.json", out["stderr"])
            trial = json.loads((n.node_dir / "trial_meta.json").read_text())
            self.assertEqual(trial["failure_category"], "runtime_error")
            self.assertIn(wc.RUN_DIR_ENTRY_REFUSED, trial["failure_excerpt"])
            # The path the run chose is the operator's (its stderr), not the repair's.
            self.assertNotIn("linked.json", trial["failure_excerpt"])

    def test_the_ir_directory_is_neither_written_nor_handed_to_a_run(self) -> None:
        """The IR holds the judging values (issue #816, C1): no run is given its path, and the
        directory each one is given holds the case files alone."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            self._ir(n, 3)
            ir_dir = n.repo / n.refs.ir_ref
            before = sorted(p.name for p in ir_dir.iterdir())
            heads: list[list[str]] = []
            real = wc.Conductor._host_run

            def spy(self_, tool, payload, **kwargs):
                heads.append([str(p) for p in (*kwargs["rw"], *kwargs["ro"])])
                return real(self_, tool, payload, **kwargs)

            with mock.patch.object(wc.Conductor, "_host_run", spy):
                n.execute()
            self.assertTrue(heads)
            self.assertEqual(sorted(p.name for p in ir_dir.iterdir()), before)
            entries = [*n.log_entries(n.node_dir / "command_log.jsonl"),
                       *n.log_entries(n.src / "command_log.jsonl")]
            self.assertTrue(entries)
            for entry in entries:
                self.assertNotIn(str(ir_dir), json.dumps(entry))
            self.assertNotIn(str(ir_dir), json.dumps(heads))
            case_dir = self._case_inputs(n).parent
            self.assertEqual([p.name for p in case_dir.iterdir()], ["case_inputs"])
            self.assertEqual(sorted(p.name for p in self._case_inputs(n).iterdir()),
                             ["c_alpha.json", "c_beta.json"])

    def test_a_repaired_ir_s_values_reach_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            for mode in (3, 8):
                with self.subTest(mode=mode):
                    self._ir(n, mode)
                    n.execute()
                    text = f'{{"inputs.mode":{mode}}}\n'
                    self.assertEqual(
                        (self._case_inputs(n) / "c_alpha.json").read_text(),
                        text)
                    self.assertEqual(self._seen(n)["c_alpha"], text)

    def test_every_node_gets_its_files_whatever_authors_its_runner(self) -> None:
        for authored in (True, False):
            with self.subTest(authored=authored), tempfile.TemporaryDirectory() as tmp:
                n = self._node(tmp)
                with mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                                       return_value=authored):
                    n.execute()
                self.assertTrue((self._case_inputs(n) / "c_beta.json").is_file())

    def test_a_writer_refusal_raises_and_runs_nothing(self) -> None:
        # A real refusal, the writer's own: an input it cannot evaluate to a finite number.
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            (n.repo / n.refs.ir_ref / "spec.ir.yaml").write_text(_NON_FINITE_IR, encoding="utf-8")
            with mock.patch.object(_build_runtime(), "tool_run_program",
                                   side_effect=AssertionError("nothing runs")), \
                    mock.patch.object(_build_runtime(), "tool_run_quality_checks",
                                      side_effect=AssertionError("nothing runs")), \
                    self.assertRaises(PrimaryEvidenceError) as caught:
                n.execute()
            self.assertIn("inputs.mode produced a non-finite value", str(caught.exception))
            self.assertFalse(self._case_inputs(n).exists())

    def test_the_refusal_routes_as_a_deterministic_failure(self) -> None:
        # Through the substep: the raise is the host's inconsistency, not the kernel's.
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            (n.repo / n.refs.ir_ref / "spec.ir.yaml").write_text(_NON_FINITE_IR, encoding="utf-8")
            result = n.substep()
            self.assertEqual(result.returncode, 1, result)
            self.assertIn("inputs.mode produced a non-finite value", result.stderr)


class DriverEvidencePromotionTests(unittest.TestCase):
    """Issue #589: what the host-rendered driver writes under `raw/state_snapshots/` comes home to
    the canonical node directory flat, and is recorded. Through `_execute_inproc` at the local
    site, with the runner writing what a driver does; the driver is exercised for real in
    `tools/tests/test_driver_render.py`."""

    def _node(self, tmp: str, *, step_series: bool) -> _Node:
        n = _Node(tmp, site=Site(LOCAL_SITE, ("cpu",)))
        if step_series:
            text = _IR.replace("      - artifact: state_snapshots\n",
                               "      - artifact: step_series\n        required: true\n"
                               "        names: [step]\n"
                               "      - artifact: state_snapshots\n")
            assert text != _IR
            (n.repo / n.refs.ir_ref / "spec.ir.yaml").write_text(text, encoding="utf-8")
        return n

    def _driver(self, n: _Node, files: str, **knobs: str):
        with mock.patch.object(wc.Conductor, "_conductor_authors_runner", return_value=True):
            return n.execute(DRIVER_FILES=files, **knobs)

    def test_a_sample_of_an_earlier_attempt_is_not_promoted_as_this_run_s(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=True)
            stale = n.node_dir / "raw" / "state_snapshots" / "history" / "c_alpha__9.json"
            stale.parent.mkdir(parents=True)
            stale.write_text("{}", encoding="utf-8")
            out = self._driver(n, "initial:,history:__1,series:__0")
            self.assertEqual(out["returncode"], 0, out)
            self.assertFalse(stale.exists())
            self.assertTrue((stale.parent / "c_alpha__1.json").is_file())

    def test_history_and_series_are_promoted_flat_and_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=True)
            out = self._driver(n, "initial:,history:__1,history:__3,series:__0")
            self.assertEqual(out["returncode"], 0, out)
            snapshots = n.node_dir / "raw" / "state_snapshots"
            expected = ["initial/c_alpha.json", "history/c_alpha__1.json",
                        "history/c_alpha__3.json", "series/c_alpha__0.json",
                        "initial/c_beta.json", "history/c_beta__1.json",
                        "history/c_beta__3.json", "series/c_beta__0.json"]
            for rel in expected:
                with self.subTest(rel=rel):
                    self.assertTrue((snapshots / rel).is_file())
            refs = json.loads((n.node_dir / "trial_meta.json").read_text())["raw_artifact_refs"]
            node_ref = n.refs.run_node_dir()
            for rel in expected:
                self.assertIn(f"{node_ref}/raw/state_snapshots/{rel}", refs)

    def test_a_harness_s_own_runner_leaves_no_empty_directory(self) -> None:
        # The run directory carries the store's directories for every node (issue #644 P4,
        # reversing issue #368's rule); promotion copies files, so the node holds only the
        # directory a file was written in: every case's series chunk 0.
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=False)
            out = n.execute()
            self.assertEqual(out["returncode"], 0, out)
            snapshots = n.node_dir / "raw" / "state_snapshots"
            self.assertEqual([p.name for p in snapshots.iterdir() if p.is_dir()], ["series"],
                             snapshots)
            self.assertEqual(sorted(p.name for p in (snapshots / "series").iterdir()),
                             ["c_alpha__0.json", "c_beta__0.json"])
            run = n.repo / "workspace" / "tmp" / "arid-1" / "run" / "raw" / "state_snapshots"
            self.assertEqual(sorted(p.name for p in run.iterdir() if p.is_dir()),
                             ["history", "initial", "restart_point", "series"], run)

    def test_a_driver_that_wrote_no_sample_leaves_no_empty_directory_in_the_node(self) -> None:
        # The run directory carries every group directory (the runner needs them); promotion copies files.
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=False)
            self._driver(n, "initial:")
            snapshots = n.node_dir / "raw" / "state_snapshots"
            self.assertEqual(sorted(p.name for p in snapshots.iterdir() if p.is_dir()),
                             ["initial", "series"])

    def test_the_deliverable_gap_names_a_missing_series_on_a_step_series_node(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=True)
            out = self._driver(n, "initial:", NO_SERIES="1")
            self.assertIn("snapshot deliverable mismatch", out["stderr"])
            self.assertIn("series/c_alpha__0.json", out["stderr"])
            self.assertIn("series/c_beta__0.json", out["stderr"])
            self.assertIn("one raw/state_snapshots/series/<case_id>__0.json", out["stderr"])

    def test_the_deliverable_gap_does_not_ask_for_a_series_on_a_node_without_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=False)
            out = self._driver(n, "initial:")
            self.assertEqual(out["returncode"], 0, out)
            self.assertNotIn("snapshot deliverable mismatch", out["stderr"])
            self.assertNotIn("series/", out["stderr"])

    def test_one_case_s_missing_series_is_named_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, step_series=True)

            def after(snapshots: Path) -> None:
                (snapshots / "series" / "c_beta__0.json").unlink()

            real = wc.Conductor._promote_run_evidence

            def drop(self_, run_tmp, node_dir, artifacts):
                after(run_tmp / "raw" / "state_snapshots")
                return real(self_, run_tmp, node_dir, artifacts)

            with mock.patch.object(wc.Conductor, "_promote_run_evidence", drop):
                out = self._driver(n, "initial:,series:__0")
            self.assertIn("missing=['series/c_beta__0.json']", out["stderr"])


#: A loop driver in miniature (issue #632): the toy loop of `test_driver_render.loop_ir` (`u += dt`,
#: `w = u`), reading each case's file as the host-rendered driver does — `restart.step` and, when
#: it is positive, `restart.u` / `restart.w` — and writing the initial, history, restart point,
#: series and final captures as the rendered driver over the json harness does (issue #644 P4b):
#: `loop_ir` samples every variable and commits its restart points (the restart variables `u`,
#: `w`) at the one stride `inputs.every`, and a restart point closes the series chunk before it. `IGNORE_RESTART` makes it read `restart.step` as 0 (the instrument control: a
#: continuation that re-runs its base); `FAIL_CASE` exits 3 after that case.
_LOOP_RUNNER = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    # A confined local run is declared no variable of the test's (issue #764): its knobs come
    # in a file beside the binary, which the run is bound.
    _knobs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knobs.json")
    if os.path.exists(_knobs):
        os.environ.update(json.load(open(_knobs)))
    spec = sys.argv[sys.argv.index("--cases") + 1]
    cases = sys.argv[sys.argv.index("--cases") + 2:]
    steps = 0
    def dump(name, doc):
        os.makedirs(os.path.dirname("raw/state_snapshots/" + name) or ".", exist_ok=True)
        json.dump(doc, open("raw/state_snapshots/" + name + ".json", "w"))
    for c in cases:
        d = json.load(open(os.path.join(os.path.dirname(spec), "case_inputs", c + ".json")))
        u, w, ok = list(d["u"]), list(d["w"]), 0.0
        n, dt, t0, every = d["inputs.n_step"], d["derived.dt"], d["inputs.t_start"], d["inputs.every"]
        ignore = (os.environ.get("IGNORE_RESTART")
                  or os.environ.get("IGNORE_RESTART_CASE") == c
                  or os.environ.get("IGNORE_RESTART_THREADS", "unset") == os.environ.get("OMP_NUM_THREADS"))
        k0 = 0 if ignore else d["restart.step"]
        if k0 > 0:
            u, w = list(d["restart.u"]), list(d["restart.w"])
        cap = lambda k: {"u": u, "w": w, "ok": ok, "step": k, "t": t0 + k * dt}
        dump("initial/" + c, cap(k0))
        fresh = lambda: {"step": [], "t": [], "u_min": [], "u_max": [], "w_min": [], "w_max": []}
        series, chunk = fresh(), 0
        scale = (int(os.environ.get("OMP_NUM_THREADS") or 1)
                 if os.environ.get("STEP_BY_THREADS") else 1)
        for k in range(k0 + 1, n + 1):
            u = [x + dt * scale for x in u]
            w, ok = list(u), 1.0
            for name, col in (("step", [k]), ("t", [t0 + k * dt]), ("u_min", [min(u)]),
                              ("u_max", [max(u)]), ("w_min", [min(w)]), ("w_max", [max(w)])):
                series[name] += col
            if every and k % every == 0:
                dump("history/" + c + "__" + str(k), cap(k))
                dump("series/" + c + "__" + str(chunk), series)
                series, chunk = fresh(), chunk + 1
                dump("restart_point/" + c + "__" + str(k),
                     {"u": u, "w": w, "step": k, "t": t0 + k * dt})
        dump(c, cap(n))
        if series["step"] or chunk == 0:
            dump("series/" + c + "__" + str(chunk), series)
        steps += n - k0
        if k0 == 0 and os.environ.get("FAIL_BASE_THREADS", "unset") == os.environ.get("OMP_NUM_THREADS"):
            sys.exit(5)
        if os.environ.get("FAIL_CASE") == c:
            sys.exit(3)
        if k0 > 0 and os.environ.get("FAIL_CONT_THREADS", "unset") == os.environ.get("OMP_NUM_THREADS"):
            print("bounds error at step " + str(k0 + 1), file=sys.stderr)
            sys.exit(4)
    threads = os.environ.get("OMP_NUM_THREADS")
    json.dump({"steps": steps, **({} if threads is None else
                                  {"parallelism": {"threads_per_rank": int(threads)}})},
              open("perf.json", "w"))
''')


# A first pass that writes every capture of continuation `m0_cont` but its initial record — a
# copy of its base's — beside a continuation process that writes only that initial record: the
# move alone collides with nothing, and the forged final record reads as the continuation's.
_FORGED_FINAL_RUNNER = _LOOP_RUNNER.replace(
    'threads = os.environ.get("OMP_NUM_THREADS")\n',
    "import glob, shutil\n"
    "for p in glob.glob('raw/state_snapshots/**/m0*.json', recursive=True):\n"
    "    if 'm0' in cases and 'm0_cont' not in p and '/initial/' not in p:\n"
    "        shutil.copy(p, p.replace('/m0', '/m0_cont', 1))\n"
    "    if 'm0_cont' in cases and 'm0_cont' in p and '/initial/' not in p:\n"
    "        os.remove(p)\n"
    'threads = os.environ.get("OMP_NUM_THREADS")\n')

# A continuation process that writes only its initial record, after a first pass that copied its
# base's other records into `restart/` under the continuation's name: the second pass must start
# from an empty `restart/`, or the move takes the planted files as the continuation's own.
_PLANTED_RESTART_RUNNER = _LOOP_RUNNER.replace(
    'def dump(name, doc):\n',
    "def dump(name, doc):\n"
    "    if globals().get('k0', 0) > 0 and not name.startswith('initial/'):\n"
    "        return\n").replace(
    'threads = os.environ.get("OMP_NUM_THREADS")\n',
    "import glob, shutil\n"
    "for p in glob.glob('raw/state_snapshots/**/m0*.json', recursive=True):\n"
    "    if 'm0' in cases and 'm0_cont' not in p and '/initial/' not in p:\n"
    "        q = 'restart/' + p.replace('/m0', '/m0_cont', 1)\n"
    "        os.makedirs(os.path.dirname(q), exist_ok=True)\n"
    "        shutil.copy(p, q)\n"
    'threads = os.environ.get("OMP_NUM_THREADS")\n')

class ContinuationAtExecuteTests(unittest.TestCase):
    """The second pass of `Validate.execute` (issue #632), driven through `_execute_inproc` with
    the post-execute gate answered 0: the first pass runs the base cases, then each shape runs
    each continuation in a process of its own from that shape's own restart point, the host checks
    where it started, and only then are its captures merged."""

    def _node(self, tmp: str, *, remote: bool = False) -> _Node:
        import yaml

        from tools import primary_evidence as pe
        from tools.tests.test_driver_render import loop_ir
        # `_Node`'s own default is the shim-reached remote site `box`
        n = _Node(tmp) if remote else _Node(tmp, site=Site(LOCAL_SITE, ("cpu",)))
        ir = loop_ir(0, every=1, n_step=4)
        cont = {**{k: v for k, v in ir["case"]["test_case_set"][0].items()
                   if k != "initial_state"}, "case_id": "m0_cont",
                "restart": {"from": "m0", "step": 2}}
        ir["case"]["test_case_set"].append(cont)
        ir["io_contract"]["tests"] = [{"test_id": "t_restart", "expected_outcome": "pass",
                                       "target_cases": ["m0", "m0_cont"],
                                       "quantities": ["restart.u", "restart.w"]}]
        ir["io_contract"]["predicates"] = [
            {"test_id": "t_restart", "quantity": f"restart.{v}", "target_cases": ["m0", "m0_cont"],
             "case": "m0_cont", "expr": pe.restart_judgment_expr(v, "m0"), "op": "le",
             "value": 0.0} for v in ("u", "w")]
        ir["io_contract"]["raw_requirements"]["required_evidence"] += [
            {"artifact": "state_history", "required": True},
            {"artifact": "restart_points", "required": True},
            {"artifact": "step_series", "required": True,
             "names": ["step", "u_min", "u_max", "w_min", "w_max"]}]
        (n.repo / n.refs.ir_ref / "spec.ir.yaml").write_text(yaml.safe_dump(ir))
        for b in (n.binary, n.checked_binary):
            b.write_text(_LOOP_RUNNER, encoding="utf-8")
        return n

    def _execute(self, n: _Node, *, harness: bool = False, **knobs: str) -> dict:
        with mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                               return_value=not harness):
            return n.execute(**knobs)

    def _assert_second_pass_named(self, n: _Node, out: dict, where: str,
                                  harness: bool) -> None:
        """The repair excerpt names the continuation and the exit status of the second pass
        that failed (round 2, Codex P2); its stderr is quoted on a harness-shape node alone
        (round 3), and elsewhere the excerpt names the continuation the failed process ran, and
        `stderr.log` keeps its stderr for the operator."""
        excerpt = json.loads((n.node_dir / "trial_meta.json").read_text())["failure_excerpt"]
        line = next(ln for ln in excerpt.splitlines()
                    if where in ln and "[execute fail: quality_check]" in ln)
        self.assertIn("continuation 'm0_cont'", line)
        self.assertIn("rc=4", line)
        if harness:
            self.assertIn("bounds error at step 3", excerpt)
            self.assertNotIn("first case with no final record", excerpt)
            return
        self.assertNotIn("bounds error", excerpt)
        self.assertIn("    the failed process ran continuation m0_cont alone: ", excerpt)
        # The operator keeps that process's stderr, in a file no repair is handed.
        self.assertIn("bounds error at step 3", (n.node_dir / "stderr.log").read_text())

    def _assert_continued(self, n: _Node, out: dict) -> None:
        self.assertEqual(out["returncode"], 0, out)
        self.assertNotIn("snapshot deliverable mismatch", out["stderr"])
        snaps = n.node_dir / "raw" / "state_snapshots"
        final, base = (json.loads((snaps / f"{c}.json").read_text()) for c in ("m0_cont", "m0"))
        self.assertEqual(final, base)
        initial = json.loads((snaps / "initial" / "m0_cont.json").read_text())
        self.assertEqual((initial["step"], initial["t"]), (2.0, 1.5))
        self.assertEqual(sorted(p.name for p in (snaps / "history").glob("m0_cont__*")),
                         ["m0_cont__3.json", "m0_cont__4.json"])
        # the continuation's own restart points after its start, merged beside its base's
        self.assertEqual(sorted(p.name for p in (snaps / "restart_point").glob("m0_cont__*")),
                         ["m0_cont__3.json", "m0_cont__4.json"])
        meta = json.loads((n.node_dir / "trial_meta.json").read_text())
        self.assertTrue(meta["runner_command"].endswith(" m0"), meta["runner_command"])
        record = meta["restart_pass"]
        self.assertEqual(sorted(record),
                         sorted(["run", "qc_run", "checked", "threads_2", "threads_3"]))
        for label, entry in record.items():
            self.assertEqual(entry["refused"], {}, label)
            (row,) = entry["continuations"]
            self.assertEqual((row["case_id"], row["base"], row["step"], row["ok"]),
                             ("m0_cont", "m0", 2, True), label)
            self.assertNotIn("start_check", row, label)
            self.assertIsNotNone(row["command_id"], label)
        # each continuation is a command of its own: one case, the shape's restart IR
        runs = [e for e in n.log_entries(n.node_dir / "command_log.jsonl")
                if e.get("tool_name") == "run_program"]
        conts = [e["command"] for e in runs if "m0_cont" in e["command"]]
        self.assertEqual(len(conts), 4)   # the run's, each sweep shape's, the checked one's
        for argv in conts:
            self.assertEqual(argv[-1], "m0_cont")
            self.assertTrue(argv[-2].endswith("/restart/cases"), argv)
        for e in runs:
            if "m0_cont" not in e["command"]:
                self.assertEqual(e["command"][-1], "m0")
        qc = n.log_entries(n.src / "command_log.jsonl")
        self.assertEqual(len(qc), 2)
        # each shape's second pass ran under that shape's own environment (round 2, X4-X7)
        tmp_root = n.repo / "workspace" / "tmp" / "arid-1"
        threads = {"run": n.target.threads_per_rank, "qc_run": 1, "threads_2": 2,
                   "threads_3": 3, "checked": 1}
        dirs = {"run": tmp_root / "run", "qc_run": tmp_root / "qc_run",
                **{k: tmp_root / "sweep" / k for k in ("threads_2", "threads_3", "checked")}}
        for label, want in threads.items():
            perf = json.loads((dirs[label] / "restart" / "perf.json").read_text())
            self.assertEqual(perf["parallelism"]["threads_per_rank"], want, label)
        # the host verdict over the promoted captures judges the continuation against its base
        import yaml

        from tools import primary_evidence as pe
        from tools.verdict_evaluator import evaluate_verdict
        ir = yaml.safe_load((n.repo / n.refs.ir_ref / "spec.ir.yaml").read_text())
        verdict = evaluate_verdict(ir["io_contract"]["tests"],
                                   pe.evaluate_primary_predicates(ir, n.node_dir,
                                                                  output_format="json"))
        self.assertEqual([(r["test_id"], r["status"]) for r in verdict["per_test"]],
                         [("t_restart", "pass")])
        quality = json.loads((n.node_dir / "quality_check.json").read_text())
        self.assertEqual(quality["status"], "pass",
                         [(s["label"], s["status"], s.get("verdict_match"),
                           s.get("state_agreement")) for s in quality["shapes"]])

    def test_a_continuation_runs_in_its_own_process_and_its_captures_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            self._assert_continued(n, self._execute(n))
            perf = json.loads((n.node_dir / "perf.json").read_text())
            self.assertEqual(perf["steps"], 4)   # the first pass's: the base alone
            # Each second-pass command is bound its shape's `restart/` alone (issue #764): its
            # own IR copy and case files are there, and a continuation that read its base's
            # end state from the parent would pass the restart test without restarting.
            from tools.tests.test_workflow_conductor import _head_binds
            tmp_root = (n.repo / "workspace" / "tmp" / "arid-1").resolve()
            binary = (n.repo / n.refs.binary_dir()).resolve()
            restart = {(tmp_root / "run" / "restart"): binary / "bin",
                       (tmp_root / "qc_run" / "restart"): binary / "bin",
                       **{(tmp_root / "sweep" / k / "restart"): binary / "bin"
                          for k in ("threads_2", "threads_3")},
                       (tmp_root / "sweep" / "checked" / "restart"): binary / "bin_checked"}
            entries = [e for e in (*n.log_entries(n.node_dir / "command_log.jsonl"),
                                   *n.log_entries(n.src / "command_log.jsonl"))
                       if "m0_cont" in e["command"] or "m0_cont" in json.dumps(
                           e.get("sandbox_argv_prefix", []))]
            self.assertEqual(len(entries), len(restart))
            binds = {}
            for e in entries:
                rw, ro = _head_binds(e["sandbox_argv_prefix"])
                (rdir,) = rw
                binds[Path(rdir)] = ro
            self.assertEqual(binds, {
                rdir: ({str(bin_ro), str(n.tree.resolve())}
                       if rdir.parent.name == "qc_run" else {str(bin_ro)})
                for rdir, bin_ro in restart.items()})

    def test_a_continuation_at_a_site_runs_in_a_second_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, remote=True)
            self.assertFalse(n.conductor.site.is_local)
            self._assert_continued(n, self._execute(n))
            jobs = [json.loads(line) for line in n.log.read_text().splitlines()]
            self.assertTrue(any("arid-1.restart" in " ".join(map(str, call)) for call in jobs))
            jobs = sorted(p.name for p in n.workdir.joinpath("orch_1").iterdir()) \
                if n.workdir.joinpath("orch_1").exists() else []
            self.assertEqual(jobs, [])   # both jobs removed their directories

    def test_a_second_job_on_another_machine_fails_the_run(self) -> None:
        """Round 1 (axis A, M5): a continuation is compared with a base run on the first job's
        machine, so a second job that reports another platform is refused."""
        from tools import remote_execution
        real = remote_execution.execute_job
        calls: list[int] = []

        machines: list[object] = []

        def elsewhere(request, *, local_tmp):
            result = real(request, local_tmp=local_tmp)
            calls.append(1)
            machines.append(request.machine)
            if len(calls) == 2:
                return result._replace(platform={**result.platform, "machine": "other"}) \
                    if hasattr(result, "_replace") else type(result)(
                        results=result.results,
                        platform={**result.platform, "machine": "other"},
                        site_record=result.site_record, collected=result.collected,
                        toolchain_version=result.toolchain_version)
            return result

        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, remote=True)
            with mock.patch.object(remote_execution, "execute_job", elsewhere), \
                    self.assertRaisesRegex(RuntimeError, "ran on another kind of machine"):
                self._execute(n)
            self.assertEqual(len(calls), 2)
            # both jobs ask the site for the machine the binary was built on (round 2, C18)
            self.assertEqual(machines, [platform.machine()] * 2)

    def test_each_shape_continues_from_its_own_sample(self) -> None:
        """Round 2 (axis A, X1 / C17): the state a step commits depends on the shape (here on
        its thread count), so a shape continuing from another shape's restart point would end apart
        from its own base; each continuing from its own, every shape agrees with itself and the
        quality check passes. Locally and at a site, whose second job brings each shape's
        `restart/` home to that shape."""
        for remote in (False, True):
            with self.subTest(remote=remote), tempfile.TemporaryDirectory() as tmp:
                n = self._node(tmp, remote=remote)
                self._assert_continued(n, self._execute(n, STEP_BY_THREADS="1"))

    def test_a_shape_whose_first_pass_failed_runs_no_second_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            self._execute(n, FAIL_BASE_THREADS="2")
            record = json.loads((n.node_dir / "trial_meta.json").read_text())["restart_pass"]
            # the run and the reference passed their first pass; threads_2 failed it, and the
            # shapes after it did not run at all
            self.assertEqual(sorted(record), ["qc_run", "run"])
            self.assertFalse((n.repo / "workspace" / "tmp" / "arid-1" / "sweep" / "threads_2"
                              / "restart").exists())

    def test_a_second_job_on_another_node_of_the_same_kind_runs(self) -> None:
        """Round 3 (D1 F1): a batch site's second job lands on another node; only its host
        name differs, and the run continues."""
        from tools import remote_execution
        real = remote_execution.execute_job
        calls: list[int] = []

        def other_node(request, *, local_tmp):
            result = real(request, local_tmp=local_tmp)
            calls.append(1)
            if len(calls) == 2:
                return type(result)(
                    results=result.results, platform={**result.platform, "node": "compute-002"},
                    site_record=result.site_record, collected=result.collected,
                    toolchain_version=result.toolchain_version)
            return result

        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp, remote=True)
            with mock.patch.object(remote_execution, "execute_job", other_node):
                self._assert_continued(n, self._execute(n))
            self.assertEqual(len(calls), 2)

    def test_a_continuation_that_re_ran_its_base_has_no_captures_and_says_why(self) -> None:
        """The instrument control: a driver that reads `restart.step` as 0 passes every equality
        the judgment asks; the start check refuses its captures, and the run fails closed on the
        continuation's own cause, not on a misnamed file."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            out = self._execute(n, IGNORE_RESTART="1")
            snaps = n.node_dir / "raw" / "state_snapshots"
            self.assertFalse((snaps / "m0_cont.json").exists())
            self.assertIn("[execute fail: continuation] continuation 'm0_cont' has no captures",
                          out["stderr"])
            self.assertIn("did not start at step 2", out["stderr"])
            meta = json.loads((n.node_dir / "trial_meta.json").read_text())
            row = meta["restart_pass"]["run"]["continuations"][0]
            self.assertIn("did not start at step 2", row["start_check"])
            # round 3 (D2 F2): its own cause INSTEAD of the generic rename remedy, and the
            # same failure category (the route is unchanged)
            self.assertNotIn("Commit each case's record", out["stderr"])
            self.assertNotIn("snapshot deliverable mismatch", out["stderr"])
            self.assertEqual(meta["failure_category"], "snapshot_deliverable_gap")

    def test_a_first_pass_capture_of_a_continuation_fails_the_run(self) -> None:
        """Issue #788 §1 (round 3): a first pass that forges the continuation's final, history,
        series and restart-point records, beside a continuation that writes only its initial
        record, is refused at the merge, though no name the merge moves collides."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            for b in (n.binary, n.checked_binary):
                b.write_text(_FORGED_FINAL_RUNNER, encoding="utf-8")
            out = self._execute(n)
            self.assertIn("[execute fail: continuation] continuation 'm0_cont' has no captures: "
                          "the first pass wrote a capture of continuation 'm0_cont'",
                          out["stderr"])
            meta = json.loads((n.node_dir / "trial_meta.json").read_text())
            self.assertEqual(meta["failure_category"], "snapshot_deliverable_gap")

    def test_captures_the_first_pass_left_in_restart_are_not_the_continuation_s(self) -> None:
        """Issue #788 §1 (round 4): the first pass's run directory is read-write, so it can
        leave the continuation's final, history, series and restart-point records in
        `restart/`; the second pass starts from an empty `restart/`, and a continuation that
        wrote only its initial record has no final record to merge."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            for b in (n.binary, n.checked_binary):
                b.write_text(_PLANTED_RESTART_RUNNER, encoding="utf-8")
            out = self._execute(n)
            self.assertFalse((n.node_dir / "raw" / "state_snapshots" / "m0_cont.json").exists())
            meta = json.loads((n.node_dir / "trial_meta.json").read_text())
            self.assertEqual(meta["failure_category"], "snapshot_deliverable_gap", out)

    def test_a_first_pass_series_chunk_of_a_continuation_is_refused(self) -> None:
        """The merge's refusal reads every capture of the continuation, a series chunk or a
        history sample as much as its final and initial records (round 4, F3)."""
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ("series/c__0.json", "history/c__3.json"):
                with self.subTest(rel):
                    shape = Path(tmp) / rel.replace("/", "_")
                    src = shape / "restart" / "raw" / "state_snapshots"
                    dst = shape / "raw" / "state_snapshots"
                    for f in (src / "c.json", src / "initial" / "c.json", dst / rel):
                        f.parent.mkdir(parents=True, exist_ok=True)
                        f.write_text("{}")
                    why = wc.Conductor._merge_continuation_captures(shape / "restart", shape,
                                                                     "c", "json")
                    self.assertEqual(why, "the first pass wrote a capture of continuation "
                                          f"'c' ({rel})")
                    self.assertTrue((src / "c.json").exists())          # nothing moved

    def test_of_two_continuations_only_the_one_that_started_right_counts(self) -> None:
        """Round 1 (axis A, F1): the start check's refusal of one continuation holds while
        another continuation of the same shape is merged — its captures stay behind."""
        import yaml
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            ir_path = n.repo / n.refs.ir_ref / "spec.ir.yaml"
            ir = yaml.safe_load(ir_path.read_text())
            second = {**ir["case"]["test_case_set"][1], "case_id": "m0_cont2",
                      "restart": {"from": "m0", "step": 3}}
            ir["case"]["test_case_set"].append(second)
            ir_path.write_text(yaml.safe_dump(ir))
            out = self._execute(n, IGNORE_RESTART_CASE="m0_cont2")
            snaps = n.node_dir / "raw" / "state_snapshots"
            self.assertTrue((snaps / "m0_cont.json").is_file())
            for rel in ("m0_cont2.json", "initial/m0_cont2.json", "series/m0_cont2__0.json"):
                self.assertFalse((snaps / rel).exists(), rel)
            self.assertEqual(list((snaps / "history").glob("m0_cont2__*")), [])
            self.assertEqual(list((snaps / "restart_point").glob("m0_cont2__*")), [])
            self.assertIn("continuation 'm0_cont2' has no captures", out["stderr"])
            self.assertNotIn("continuation 'm0_cont' has no captures", out["stderr"])

    def test_a_sweep_shape_s_continuation_that_re_ran_its_base_fails_that_shape(self) -> None:
        """Round 1 (axis A, F2): the start check runs in every shape, not in the run's alone. A
        continuation that re-ran its base under one sweep shape is not merged there, and that
        shape's verdict then differs from the reference's."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            self._execute(n, IGNORE_RESTART_THREADS="2")
            record = json.loads((n.node_dir / "trial_meta.json").read_text())["restart_pass"]
            self.assertIn("did not start at step 2",
                          record["threads_2"]["continuations"][0]["start_check"])
            for label in ("run", "qc_run", "threads_3", "checked"):
                self.assertNotIn("start_check", record[label]["continuations"][0], label)
            shape = n.repo / "workspace" / "tmp" / "arid-1" / "sweep" / "threads_2"
            self.assertFalse((shape / "raw" / "state_snapshots" / "m0_cont.json").exists())
            quality = json.loads((n.node_dir / "quality_check.json").read_text())
            rows = {s["label"]: s for s in quality["shapes"]}
            self.assertFalse(rows["threads_2"]["verdict_match"])
            self.assertEqual(quality["status"], "fail")

    def test_a_start_check_refusal_in_any_shape_reaches_the_repair_excerpt(self) -> None:
        """Round 2 (axis A F1): a continuation that re-ran its base in the quality check's
        re-run, or under the checked binary, fails the quality check; the excerpt says which
        continuation, where, and why — the comparison alone names only a verdict mismatch."""
        for where, text in (("qc_run", "in the quality check's re-run (the serial reference)"),
                            ("checked", "in shape checked")):
            with self.subTest(where), tempfile.TemporaryDirectory() as tmp:
                n = self._node(tmp)
                for b in (n.binary, n.checked_binary):
                    b.write_text(_LOOP_RUNNER.replace(
                        'or os.environ.get("IGNORE_RESTART_CASE") == c',
                        f'or "{where}" in os.getcwd()'), encoding="utf-8")
                out = self._execute(n)
                record = json.loads((n.node_dir / "trial_meta.json").read_text())
                self.assertIn("did not start at step 2",
                              record["restart_pass"][where]["continuations"][0]["start_check"])
                self.assertIn(f"[execute fail: continuation] {text}: continuation 'm0_cont' "
                              "has no captures: continuation 'm0_cont' did not start at step 2",
                              out["stderr"])

    def test_the_merge_moves_exactly_the_continuation_s_names(self) -> None:
        """Round 1 (axis A): `<C>.json` and `history/<C>__<k>.json`, and not the captures of a
        case whose id starts with `<C>__`; and a name the first pass wrote is refused, moving
        nothing."""
        with tempfile.TemporaryDirectory() as tmp:
            shape = Path(tmp) / "shape"
            rdir = shape / "restart"
            src = rdir / "raw" / "state_snapshots"
            names = ["c.json", "initial/c.json", "series/c__0.json", "history/c__3.json",
                     "series/c__1.json", "restart_point/c__3.json",
                     "c__x.json", "initial/c__x.json", "history/c__x__3.json",
                     "history/c__3b.json", "series/c__x__0.json", "restart_point/c__x__3.json"]
            for rel in names:
                (src / rel).parent.mkdir(parents=True, exist_ok=True)
                (src / rel).write_text("{}")
            self.assertIsNone(wc.Conductor._merge_continuation_captures(rdir, shape, "c", "json"))
            dst = shape / "raw" / "state_snapshots"
            moved = sorted(str(p.relative_to(dst)) for p in dst.rglob("*.json"))
            self.assertEqual(moved, sorted(names[:6]))
            # the existing-name refusal: the next continuation's final capture collides
            (src / "d.json").write_text("{}")
            (src / "initial" / "d.json").write_text("{}")
            (dst / "initial" / "d.json").write_text("{\"first\": 1}")
            why = wc.Conductor._merge_continuation_captures(rdir, shape, "d", "json")
            self.assertIn("initial/d.json", why)
            self.assertTrue((src / "d.json").exists())          # nothing moved
            self.assertFalse((dst / "d.json").exists())

    def test_a_refused_restart_point_writes_no_file_and_says_why(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            ir_path = n.repo / n.refs.ir_ref / "spec.ir.yaml"
            import yaml
            ir = yaml.safe_load(ir_path.read_text())
            ir["case"]["test_case_set"][1]["restart"]["step"] = 3
            ir["case"]["test_case_set"][0]["inputs"]["every"] = 2
            ir["case"]["test_case_set"][1]["inputs"]["every"] = 2
            ir_path.write_text(yaml.safe_dump(ir))
            out = self._execute(n)
            self.assertIn("continuation 'm0_cont' has no captures: no restart point",
                          out["stderr"])
            self.assertIn("a multiple of the base's restart_points.every", out["stderr"])

    def test_a_second_pass_process_that_fails_fails_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            out = self._execute(n, FAIL_CASE="m0_cont")
            self.assertIn("[run_program failed: runtime_error]", out["stderr"])
            self.assertIn("second pass: continuation 'm0_cont' failed", out["stderr"])
            # The case the repair is told is the continuation's, named as the one the failed
            # process ran: it wrote its final record before it exited 3, so "no final record"
            # would be false.
            trial = json.loads((n.node_dir / "trial_meta.json").read_text())
            self.assertEqual(trial["failure_category"], "runtime_error")
            self.assertIn("  the failed process ran continuation m0_cont alone: ",
                          trial["failure_excerpt"])
            self.assertNotIn("no final record", trial["failure_excerpt"])

    def test_a_failing_continuation_in_the_quality_check_s_re_run_fails_the_run(self) -> None:
        """Round 1 (axis B, F2): the quality check's re-run is the reference, so its second pass
        failing is the binary's runtime failure, named, as the run's own shape's is — the run's
        own `run_program` having exited 0."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            runner = _LOOP_RUNNER.replace(
                'os.environ.get("FAIL_CONT_THREADS", "unset") == os.environ.get("OMP_NUM_THREADS")',
                '"qc_run" in os.getcwd()')
            n.binary.write_text(runner, encoding="utf-8")
            out = self._execute(n)
            self.assertIn("[run_program failed: runtime_error]", out["stderr"])
            self.assertIn("second pass: continuation 'm0_cont' failed", out["stderr"])
            # Its stderr is the operator's (the returned stderr), and not the repair's.
            self.assertIn("bounds error at step 3", out["stderr"])
            self.assertNotIn("bounds error", json.loads(
                (n.node_dir / "trial_meta.json").read_text())["failure_excerpt"])
            runs = [e for e in n.log_entries(n.node_dir / "command_log.jsonl")
                    if e.get("tool_name") == "run_program"]
            self.assertTrue(runs and all(e["return_code"] == 0 for e in runs))

    def test_every_failed_second_pass_s_stderr_is_kept_when_the_run_s_own_fails(self) -> None:
        """Round 3 (correctness F1): the run's own second pass failing returns before the
        quality check's failed runs are written to `stderr.log`, so the returned stderr keeps
        every failed second-pass process's stderr, each under its label, and the excerpt none."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            runner = _LOOP_RUNNER.replace(
                'os.environ.get("FAIL_CONT_THREADS", "unset") == os.environ.get("OMP_NUM_THREADS")',
                'True').replace('print("bounds error at step "',
                                'print("bounds error in " + os.getcwd() + " at step "')
            n.binary.write_text(runner, encoding="utf-8")
            out = self._execute(n)
            self.assertIn("second pass: continuation 'm0_cont' failed", out["stderr"])
            labels = re.findall(r"\n\[(\S+) second pass failed; its stderr follows\]\n"
                                r"bounds error in ", out["stderr"])
            self.assertIn("run", labels)
            self.assertIn("qc_run", labels)
            self.assertGreater(len(labels), 2, labels)
            self.assertNotIn("bounds error", json.loads(
                (n.node_dir / "trial_meta.json").read_text())["failure_excerpt"])

    def test_the_build_control_file_s_default_lists_the_base_cases(self) -> None:
        """The control file defaults `CASES` to the base cases: a hand-run quality check then runs."""
        with tempfile.TemporaryDirectory() as tmp:
            n = self._node(tmp)
            self.assertEqual(n.conductor.read_base_case_ids(n.refs), ("m0",))
            self.assertEqual(n.conductor.read_case_ids(n.refs), ("m0", "m0_cont"))
            _render, inputs = n.conductor._control_file_render_inputs(n.refs)
            self.assertEqual(inputs["cases_default"], "m0")

    def test_a_sweep_shape_s_failing_continuation_fails_that_shape(self) -> None:
        """The second pass of a sweep shape exits non-zero: that shape's row is not `ok`,
        records the second pass's failure, and the quality check fails; the run's own shape,
        whose continuation passed, is unaffected."""
        for harness in (False, True):
            with self.subTest(harness=harness), tempfile.TemporaryDirectory() as tmp:
                n = self._node(tmp)
                out = self._execute(n, harness=harness, FAIL_CONT_THREADS="2")
                self.assertEqual(out["returncode"], 0, out)
                quality = json.loads((n.node_dir / "quality_check.json").read_text())
                rows = {s["label"]: s for s in quality["shapes"]}
                self.assertFalse(rows["threads_2"]["run_ok"])
                failure = rows["threads_2"]["run_failure"]
                self.assertEqual((failure["continuation"], failure["return_code"]),
                                 ("m0_cont", 4))
                self.assertEqual("stderr_head" in failure, harness)
                self.assertEqual("case_id" in failure, not harness)
                self.assertTrue(rows["threads_3"]["run_ok"])
                self.assertEqual(quality["status"], "fail")
                self._assert_second_pass_named(n, out, "shape threads_2", harness)

    def test_the_checked_binary_s_failing_continuation_fails_its_row(self) -> None:
        for harness in (False, True):
            with self.subTest(harness=harness), tempfile.TemporaryDirectory() as tmp:
                n = self._node(tmp)
                n.checked_binary.write_text(_LOOP_RUNNER.replace(
                    'os.environ.get("FAIL_CONT_THREADS", "unset") == '
                    'os.environ.get("OMP_NUM_THREADS")', "True"), encoding="utf-8")
                out = self._execute(n, harness=harness)
                self.assertEqual(out["returncode"], 0, out)
                quality = json.loads((n.node_dir / "quality_check.json").read_text())
                row = {s["label"]: s for s in quality["shapes"]}["checked"]
                self.assertFalse(row["run_ok"])
                self.assertEqual(row["run_failure"]["continuation"], "m0_cont")
                self.assertEqual(quality["status"], "fail")
                self._assert_second_pass_named(n, out, "the checked row", harness)



def _at_a_batch_site(n: _Node) -> Path:
    """`n`'s site as a `slurm` site reached through the scheduler shims; the shims' state
    directory, which `SHIM_SLURM_DIR` names. The conductor's events are kept in `n.events`."""
    import dataclasses
    n.conductor.site = n.site = dataclasses.replace(n.site, scheduler="slurm")
    n.events = []
    n.conductor.emit = lambda event, **fields: n.events.append((event, fields))
    for name, body in (("sbatch", _SBATCH_SHIM), ("scontrol", _SCONTROL_SHIM)):
        path = n.shims / name
        path.write_text(body)
        path.chmod(0o755)
    slurm = n.root / "slurm"
    slurm.mkdir()
    return slurm


def _execute_interrupting(n: _Node, arid: str, slurm: Path, *, interrupt_wait: int | None,
                          authors_runner: bool = False) -> dict:
    """`_execute_inproc` under agent run `arid` at the batch site, the `interrupt_wait`-th wait
    for a job (1-based) interrupted as a `Ctrl-C` or the driver's `SIGTERM` converter does."""
    import tools.remote_execution as rx

    real_wait = rx.wait_job
    waits = []

    def wait(*a, **k):
        waits.append(1)
        if len(waits) == interrupt_wait:
            raise KeyboardInterrupt
        return real_wait(*a, **k)

    with n.env(SHIM_SLURM_DIR=str(slurm)), mock.patch.object(
            subprocess, "run", side_effect=_real_gate_free_run(subprocess.run)), \
            mock.patch.object(rx, "wait_job", side_effect=wait), \
            mock.patch.object(rx, "POLL_FIRST_SEC", 0.05), \
            mock.patch.object(rx, "POLL_MAX_SEC", 0.2), \
            mock.patch.object(wc.Conductor, "_conductor_authors_runner",
                              return_value=authors_runner):
        return n.conductor._execute_inproc(n.refs, arid)


class ExecuteAdoptedAtABatchSiteTests(unittest.TestCase):
    """Issue #696 §6.6: a `Validate.execute` whose first attempt was interrupted while its batch
    job waited is adopted by the next `_execute_inproc` under another `agent_run_id`."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def test_the_resumed_execute_adopts_the_first_attempts_job(self) -> None:
        n = _Node(self._tmp.name)
        slurm = _at_a_batch_site(n)
        with self.assertRaises(KeyboardInterrupt):
            _execute_interrupting(n, "arid-1", slurm, interrupt_wait=1)
        record = n.repo / "workspace" / "orchestrations" / "orch_1" / "site_jobs" / \
            "validate_execute.json"
        first_dir = json.loads(record.read_text())["remote_dir"]
        self.assertEqual(first_dir, f"{n.workdir}/orch_1/arid-1")
        out = _execute_interrupting(n, "arid-2", slurm, interrupt_wait=None)
        self.assertEqual(out["returncode"], 0, out)
        self.assertEqual([c[0] for c in n.calls()].count("sbatch"), 1)
        self.assertFalse(record.exists())
        # The operator finds the adopted job by the conductor's event.
        adopted = [f for e, f in n.events if e == "site_job_adopted"]
        self.assertEqual([(f["job_id"], f["remote_dir"]) for f in adopted],
                         [("4242", first_dir)])
        meta = json.loads((n.node_dir / "trial_meta.json").read_text())
        self.assertEqual(meta["environment"]["execution_site"]["job_id"], "4242")
        self.assertEqual(meta["environment"]["execution_site"]["remote_dir"], first_dir)
        runs = n.log_entries(n.node_dir / "command_log.jsonl")
        self.assertTrue(runs)
        for entry in [*runs, *n.log_entries(n.src / "command_log.jsonl")]:
            self.assertEqual(entry["agent_run_id"], "arid-2")
            self.assertEqual(entry["site"]["job_id"], "4242")
            self.assertTrue(entry["site"]["remote_cwd"].startswith(first_dir + "/"), entry)
        # The evidence is this attempt's local directories'.
        self.assertTrue((n.repo / "workspace" / "tmp" / "arid-2" / "run").is_dir())

    def test_the_second_pass_is_adopted_after_the_first_job_runs_again(self) -> None:
        """The first job's record went when it was accepted, so the resumed attempt submits the
        first job again; the second job's request, composed from the new first job's samples
        for the recorded directory, is unchanged, and that job is adopted."""
        n = ContinuationAtExecuteTests()._node(self._tmp.name, remote=True)
        slurm = _at_a_batch_site(n)
        with self.assertRaises(KeyboardInterrupt):
            _execute_interrupting(n, "arid-1", slurm, interrupt_wait=2, authors_runner=True)
        record = n.repo / "workspace" / "orchestrations" / "orch_1" / "site_jobs"
        self.assertEqual(sorted(p.name for p in record.iterdir()),
                         ["validate_execute_restart.json"])
        restart = json.loads((record / "validate_execute_restart.json").read_text())
        self.assertEqual(restart["remote_dir"], f"{n.workdir}/orch_1/arid-1.restart")
        out = _execute_interrupting(n, "arid-2", slurm, interrupt_wait=None,
                                    authors_runner=True)
        self.assertEqual(out["returncode"], 0, out)
        names = [next(a for a in c if a.startswith("--job-name="))
                 for c in n.calls() if c[0] == "sbatch"]
        self.assertEqual(names, ["--job-name=spec2science-arid-1",
                                 "--job-name=spec2science-arid-1.restart",
                                 "--job-name=spec2science-arid-2"])
        self.assertEqual(sorted(p.name for p in record.iterdir()), [])
        # The operator finds the adopted restart job by the conductor's event.
        adopted = [f for e, f in n.events if e == "site_job_adopted"]
        self.assertEqual([(f["job_id"], f["remote_dir"]) for f in adopted],
                         [(restart["job_id"], restart["remote_dir"])])
        meta = json.loads((n.node_dir / "trial_meta.json").read_text())
        for label, entry in meta["restart_pass"].items():
            (row,) = entry["continuations"]
            self.assertTrue(row["ok"], (label, row))
        conts = [e for e in n.log_entries(n.node_dir / "command_log.jsonl")
                 if "m0_cont" in e["command"]]
        self.assertEqual(len(conts), 4)
        for entry in conts:
            self.assertEqual(entry["site"]["job_id"], restart["job_id"])
            self.assertEqual(entry["agent_run_id"], "arid-2")


if __name__ == "__main__":
    unittest.main()

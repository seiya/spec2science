"""Build writes the driver and the control file into its own tree, and a run of the program is
handed its case inputs alone (issue #816 W-2b).

Judging values — the predicates, the expected outcomes, a `derived` value only a predicate
reads — are planted in an IR and traced: they reach neither the driver's text nor a case file
(C1). What the execution itself hands a run is `test_execute_at_site.CaseFilesAtExecuteTests`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import tools.orchestration_runtime as ort
import tools.workflow_conductor as wc
from tools import primary_evidence as pe
from tools.tests import test_leaf_producer as lp
from tools.tests import test_build_at_site as site
from tools.tests.target_fixtures import provides_for
from tools.tests.yaml_fixtures import load_yaml_fixture
from tools.backends.language.fortran.runner import render_runner

_DATA = Path(__file__).resolve().parent / "data"
_CORIOLIS = _DATA / "drive_ir" / "coriolis_0.2.0.spec.ir.yaml"
_PLANTED = "zz_planted_judging_value"


def _render(ir: dict, spec_id: str = "drv") -> str:
    return render_runner(ir, spec_id, lp._HARNESS_SPEC_ID, target=lp._TARGET_PROFILE.doc,
                         harness_provides=provides_for(lp._HARNESS_SPEC_ID))


def _rendered_from_the_ir():
    """`node_runner_text` without a certified harness: the real render of the IR it is given."""
    return mock.patch(
        "tools.host_render.node_runner_text",
        side_effect=lambda root, *, node_key, ir, target, resolver: _render(ir, lp._SPEC_ID))


def _with_judging_values(ir: dict) -> dict:
    """`ir` with every predicate, test and scope replaced by planted text, and a predicate-only
    `derived` value in each case."""
    planted = copy.deepcopy(ir)
    planted["io_contract"]["predicates"] = [{"predicate_id": _PLANTED, "bound": 8.675309e-7}]
    planted["io_contract"]["tests"] = [{"test_id": _PLANTED, "expected_outcome": "xfail"}]
    return planted


class JudgingValuesTest(unittest.TestCase):

    def test_the_driver_reads_no_predicate_test_or_expected_outcome(self) -> None:
        ir = load_yaml_fixture(_CORIOLIS)
        self.assertTrue(ir["io_contract"]["predicates"] and ir["io_contract"]["tests"])
        self.assertEqual(_render(_with_judging_values(ir)), _render(ir))

    def test_a_derived_value_no_drive_binding_reads_is_in_no_case_file(self) -> None:
        ir = load_yaml_fixture(_CORIOLIS)
        for case in ir["case"]["test_case_set"]:
            case.setdefault("derived", {})[_PLANTED] = "inputs.coriolis.f_0 * 8675309.0"
        evaluated = pe.evaluate_case_inputs(ir)
        files = pe.case_file_payloads(ir)
        self.assertEqual(set(files), set(evaluated))
        for cid, payload in files.items():
            self.assertIn(f"derived.{_PLANTED}", evaluated[cid])
            # That one key is gone, and nothing else the driver may ask for.
            self.assertEqual(set(evaluated[cid]) - set(payload), {f"derived.{_PLANTED}"})
            self.assertIn("derived.f", payload)
        with tempfile.TemporaryDirectory() as tmp:
            written = pe.write_case_inputs(ir, Path(tmp))
            self.assertTrue(written)
            for path in written:
                self.assertNotIn(_PLANTED, path.read_text())

    def test_every_derived_name_a_driver_reads_is_in_its_case_s_file(self) -> None:
        """The filter (`_derived_names`) and the renderer read one `drive` block: a name the
        renderer reads and the filter drops would stop the program at the read."""
        ir = load_yaml_fixture(_CORIOLIS)
        read = set(re.findall(r"derived\.\w+", _render(ir)))
        self.assertEqual(read, {"derived.f"})
        for payload in pe.case_file_payloads(ir).values():
            self.assertLessEqual(read, set(payload))

    def test_a_loop_s_and_a_procedure_s_derived_names_are_kept(self) -> None:
        """The two bindings other than an operation's argument."""
        def binding(kind, ref):
            return mock.Mock(kind=kind, ref=ref)
        entry = mock.Mock(arguments={"a": binding("derived", "arg"), "b": binding("state", "s"),
                                     "c": binding("procedure", "derived.proc * 2.0")})
        block = mock.Mock(loop={"dt": binding("derived", "step")})
        self.assertEqual(pe._derived_names(block, [entry]), {"arg", "proc", "step"})


    def test_a_case_s_file_holds_the_derived_names_of_its_own_bindings(self) -> None:
        def entry(name):
            return mock.Mock(arguments={"a": mock.Mock(kind="derived", ref=name)})
        block = mock.Mock(loop=None, entries_for=lambda cid: [entry(cid)])
        values = {"inputs.n": 1, "derived.c1": 1.0, "derived.c2": 2.0}
        with mock.patch.object(pe, "drive_model", return_value=mock.Mock(block=block)), \
                mock.patch.object(pe, "evaluate_case_inputs",
                                  return_value={"c1": values, "c2": values}):
            self.assertEqual(pe.case_file_payloads({"drive": {}}),
                             {"c1": {"inputs.n": 1, "derived.c1": 1.0},
                              "c2": {"inputs.n": 1, "derived.c2": 2.0}})


_ROTATING = _DATA / "drive_ir" / "pr3_evidence" / "ir" / "shallow_water2d_rotating.yaml"


class RotatingConsumerJudgingValuesTest(unittest.TestCase):
    """C1 (issue #816 stage D, row 1.1) over the sample's rotating consumer, a problem with a
    time loop, histories and a continuation. Every execution shape of a Validate (the ordinary
    run, the checked build's and each thread count's) runs the one driver over the same case
    files, and the continuation pass adds its own: a planted judging value reaches none of
    them, and the host still evaluates it."""

    def test_no_judging_value_reaches_the_driver_or_a_case_file_of_any_pass(self) -> None:
        ir = load_yaml_fixture(_ROTATING)
        self.assertTrue(pe.continuation_cases(ir))
        # Its tests stay (a refusal case is evaluated as the tests' xfail subject); a planted
        # predicate is added, and a value only that predicate would read.
        # Each planted value is traced by a digit string it holds in every spelling a file
        # could give it (`json` writes `8.6753094213e-13`, `repr` too, a formatter
        # `8.6753094213000005E-13`), long enough that no hash or time stamp holds it.
        bound, token = 8.6753094213e-13, "6753094213"
        derived, derived_token = 3.4213867539, "4213867539"
        for value, digits in [(bound, token), (derived, derived_token)]:
            self.assertIn(digits, json.dumps(value))
            self.assertIn(digits, repr(value))
        planted = copy.deepcopy(ir)
        planted["io_contract"]["predicates"].append({"predicate_id": _PLANTED,
                                                     "bound": bound})
        for case in planted["case"]["test_case_set"]:
            case.setdefault("derived", {})[_PLANTED] = repr(derived)
        self.assertEqual(_render(planted, "shallow_water2d_rotating"),
                         _render(ir, "shallow_water2d_rotating"))
        evaluated = pe.evaluate_case_inputs(planted)
        with tempfile.TemporaryDirectory() as tmp:
            shape = Path(tmp)
            written = pe.write_case_inputs(planted, shape)
            # The restart point the base's run would have committed: zeros of its extents.
            shapes = {cid: v.shapes for cid, v in pe._evaluate_cases(planted).items()}
            time = pe.snapshot_schema(planted)["time_variable"]
            files, refused = pe.write_continuation_inputs(
                planted, shape, lambda base, step: ("synthetic", {
                    pe.STEP_CAPTURE: step, time: 0.0,
                    **{v: np.zeros(shapes[base][v]).tolist()
                       for v in pe.restart_variables(planted)}}))
            self.assertEqual(refused, {})
            self.assertTrue(written and files)
            for path in [*written, *(f.path for f in files)]:
                with self.subTest(path=path.name):
                    text = path.read_text(encoding="utf-8")
                    self.assertNotIn(_PLANTED, text)
                    self.assertNotIn(token, text)
                    self.assertNotIn(derived_token, text)
        # ... and the host's own evaluation of the case holds it.
        for values in evaluated.values():
            self.assertEqual(values[f"derived.{_PLANTED}"], derived)


class BuildTreeTest(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.refs = lp._write_node(self.repo)
        self.refs.binary_id = "bin_20260715_001"
        self.c = lp._conductor(self.repo)
        self.src = self.repo / self.refs.source_dir() / "src"
        self.model = f"{lp._SPEC_ID}_model.f90"
        self.driver = f"{lp._SPEC_ID}_runner.f90"
        patch = _rendered_from_the_ir()
        patch.start()
        self.addCleanup(patch.stop)

    def test_generate_writes_the_bundle_alone(self) -> None:
        self.c._write_leaf_bundle_artifacts(self.refs, lp._valid_bundle())
        self.assertEqual(sorted(p.name for p in self.src.iterdir()), [self.model])

    def test_the_tree_is_the_sources_with_the_host_s_driver_and_control_file(self) -> None:
        self.c._write_leaf_bundle_artifacts(self.refs, lp._valid_bundle())
        (self.src / "command_log.jsonl").write_text("{}\n")
        tree = self.c._lay_out_build_tree(self.refs)
        self.assertEqual(tree, self.repo / self.refs.binary_dir() / "src")
        self.assertEqual(sorted(p.name for p in tree.iterdir()),
                         ["Makefile", self.model, self.driver])
        self.assertEqual((tree / self.driver).read_text(),
                         _render(self.c._node_ir(self.refs), lp._SPEC_ID))
        # The certified source gained nothing.
        self.assertEqual(sorted(p.name for p in self.src.iterdir()),
                         ["command_log.jsonl", self.model])

    def test_a_source_that_carries_its_own_is_built_with_the_host_s(self) -> None:
        """A source certified before W-2b holds a driver and a Makefile; and a tree of an
        earlier layout is replaced."""
        self.c._write_leaf_bundle_artifacts(self.refs, lp._valid_bundle())
        for name in (self.driver, "Makefile"):
            (self.src / name).write_text("stale\n")
        stray = self.c._lay_out_build_tree(self.refs) / "stray.f90"
        stray.write_text("! left by an earlier layout\n")
        tree = self.c._lay_out_build_tree(self.refs)
        self.assertFalse(stray.exists())
        for name in (self.driver, "Makefile"):
            self.assertNotIn("stale", (tree / name).read_text())
            self.assertEqual((self.src / name).read_text(), "stale\n")

    def test_a_source_with_no_readable_bundle_is_the_host_s_failure(self) -> None:
        self.src.mkdir(parents=True, exist_ok=True)
        with self.assertRaisesRegex(RuntimeError, "codegen_bundle.json does not read"):
            self.c._lay_out_build_tree(self.refs)

    def test_no_planted_value_is_in_the_tree(self) -> None:
        import yaml
        self.c._write_leaf_bundle_artifacts(self.refs, lp._valid_bundle())
        ir_path = self.repo / self.refs.ir_ref / "spec.ir.yaml"
        before = {p.name: p.read_text() for p in self.c._lay_out_build_tree(self.refs).iterdir()}
        ir_path.write_text(yaml.safe_dump(_with_judging_values(self.c._node_ir(self.refs))))
        after = {p.name: p.read_text() for p in self.c._lay_out_build_tree(self.refs).iterdir()}
        self.assertEqual(after, before)


class DriverInTheBuildKeyTest(unittest.TestCase):
    DRIVER_MUST_RENDER = True   # the rows patch the render themselves

    def _member(self, repo: Path, refs: wc.NodeRefs, node_key: str = lp._NODE):
        return ort._driver_member(repo, node_key, refs.ir_ref, lp._TARGET_PROFILE, mock.Mock())

    def test_the_member_is_the_driver_s_hash_and_a_predicate_does_not_move_it(self) -> None:
        import yaml
        with tempfile.TemporaryDirectory() as tmp, _rendered_from_the_ir():
            repo = Path(tmp)
            refs = lp._write_node(repo)
            path = repo / refs.ir_ref / "spec.ir.yaml"
            ir = yaml.safe_load(path.read_text())
            member = self._member(repo, refs)
            self.assertEqual(member, "sha256:" + hashlib.sha256(
                _render(ir, lp._SPEC_ID).encode()).hexdigest())
            path.write_text(yaml.safe_dump(_with_judging_values(ir)))
            self.assertEqual(self._member(repo, refs), member)
            # ... and what the driver does read moves it.
            ir["drive"]["step"]["arguments"]["ny"] = "inputs.grid.nx"
            path.write_text(yaml.safe_dump(ir))
            self.assertNotEqual(self._member(repo, refs), member)

    def test_a_leaf_authored_runner_has_no_member(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            refs = lp._write_node(Path(tmp))
            self.assertIsNone(self._member(Path(tmp), refs, lp._HARNESS))

    def test_a_driver_that_does_not_render_is_an_unresolvable_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch(
                "tools.host_render.node_runner_text", side_effect=RuntimeError("no harness")):
            refs = lp._write_node(Path(tmp))
            with self.assertRaisesRegex(ort.DerivationInputsUnresolvable, "no harness"):
                self._member(Path(tmp), refs)


class HostBuildFilesAreTheHostsTest(unittest.TestCase):

    def test_a_post_build_violation_ends_the_phase_without_a_generate_retry(self) -> None:
        """C4. The stage refuses a file the host wrote, before a compile whose failure would go
        to Generate: a transport failure, which no retry follows, whose reason survives the tail
        cut."""
        with tempfile.TemporaryDirectory() as tmp:
            n = site._Node(tmp)
            real = subprocess.run

            def run(argv, *a, **k):
                if any("validate_pipeline_semantics" in str(w) for w in argv):
                    self.assertEqual(argv[argv.index("--stage") + 1:],
                                     ["post_build", "--pipeline-root", n.refs.pipeline_ref,
                                      "--binary-id", n.refs.binary_id])
                    # Rc 1, what the stage answers for a host-authored violation since issue
                    # #816 W-6 deleted the dedicated code 5.
                    return subprocess.CompletedProcess(argv, 1, "x" * 2000 + "\n", "")
                return real(argv, *a, **k)

            with n.env(), mock.patch.object(subprocess, "run", run):
                result = n.conductor._run_deterministic_substep(
                    n.refs, "build", None, "arid-1", {})
            self.assertFalse(n.exe.is_file())
            # A non-zero return code: `run_phase` fails closed on it and routes nothing.
            self.assertEqual(result.returncode, 1)
            self.assertIn("deterministic_build_error", result.stderr)
            self.assertIn("host_build_files_invalid", n.conductor._leaf_failure_summary(result))
            self.assertNotIn("host_build_files_invalid", wc.BUILD_FAILURE_ROUTING)


if __name__ == "__main__":
    unittest.main()

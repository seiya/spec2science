"""`tools/case_execution.py` driven directly (issue #788 §1): the per-shape second-pass set-up
and outcome and the shape verdict, which `Validate.execute` reaches through
`Conductor._execute_inproc` (`test_execute_at_site.py::ContinuationAtExecuteTests` drives that
path) and the producer's self-test will reach without it. These rows pin what that path's fakes
and run record do not show: the restart layout on every output format, the order in which a
failed continuation is chosen, the cause of one whose process did not exit 0, and a result that
never arrived."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools import case_execution
from tools.primary_evidence import ContinuationFile


def _file(case_id: str, base: str = "b", step: int = 2) -> ContinuationFile:
    return ContinuationFile(case_id, base, step, {}, Path(f"/nonexistent/{case_id}.json"))


class PrepareRestartTests(unittest.TestCase):
    def test_the_restart_directory_holds_the_ir_and_every_capture_directory(self) -> None:
        """A continuation runs in `<shape>/restart/` and the harness opens its capture files
        there, so the layout is laid out whatever continuation is written: for every store, each
        of its run directories and the IR copy, even when the IR declares no continuation."""
        from tools import capture_store
        from tools.backends import registry
        for fmt in registry.implemented_backend_ids("output_format"):
            with self.subTest(output_format=fmt), tempfile.TemporaryDirectory() as tmp:
                shape, ir_spec = Path(tmp) / "run", Path(tmp) / "spec.ir.yaml"
                shape.mkdir()
                ir_spec.write_text("ir: copy\n", encoding="utf-8")
                raw_dirs = capture_store.run_dirs(fmt)
                self.assertTrue(raw_dirs)
                files, refused = case_execution.prepare_restart(
                    {}, ir_spec, shape, raw_dirs, fmt)
                self.assertEqual((files, refused), ([], {}))
                rdir = shape / "restart"
                self.assertEqual((rdir / "spec.ir.yaml").read_text(encoding="utf-8"), "ir: copy\n")
                for parts in raw_dirs:
                    self.assertTrue(rdir.joinpath(*parts).is_dir(), parts)


class FoldContinuationTests(unittest.TestCase):
    """Continuations whose process did not exit 0: no capture is read or moved for them, so the
    fold needs no shape directory content."""

    def _fold(self, files, refused, results):
        with tempfile.TemporaryDirectory() as tmp:
            return case_execution.fold_continuation({}, Path(tmp), files, refused, results,
                                                    "json")

    def test_the_first_continuation_that_did_not_exit_0_is_the_failed_one(self) -> None:
        first = {"ok": False, "command_id": "c1", "return_code": 3}
        second = {"ok": False, "command_id": "c2", "return_code": 4}
        out = self._fold([_file("x"), _file("y")], {}, [first, second])
        self.assertEqual(out.failed, ("x", first))
        self.assertEqual(out.causes, {"x": "its process did not exit 0",
                                      "y": "its process did not exit 0"})
        self.assertEqual([(r["case_id"], r["command_id"], r["ok"]) for r in out.rows],
                         [("x", "c1", False), ("y", "c2", False)])
        self.assertNotIn("start_check", out.rows[0])

    def test_a_result_that_never_arrived_is_a_failure_that_did_not_run(self) -> None:
        out = self._fold([_file("x"), _file("y")], {}, [{"ok": False, "command_id": "c1"}])
        self.assertEqual(out.failed[0], "x")
        self.assertEqual(out.rows[1], {"case_id": "y", "base": "b", "step": 2,
                                       "command_id": None, "ok": False})
        self.assertEqual(out.causes["y"], "its process did not exit 0")
        only_missing = self._fold([_file("y")], {}, [])
        self.assertEqual(only_missing.failed, ("y", None))

    def test_a_refused_restart_point_keeps_its_reason_beside_the_failures(self) -> None:
        refused = {"z": "no restart point at step 2"}
        out = self._fold([_file("x")], refused, [{"ok": False}])
        self.assertEqual(out.causes, {"z": "no restart point at step 2",
                                      "x": "its process did not exit 0"})
        self.assertEqual(refused, {"z": "no restart point at step 2"})

    def test_nothing_failed_when_there_is_nothing_to_fold(self) -> None:
        out = self._fold([], {"z": "refused"}, [])
        self.assertEqual((out.rows, out.causes, out.failed), ([], {"z": "refused"}, None))


class ShapeVerdictTests(unittest.TestCase):
    def test_an_ir_with_no_test_has_no_verdict(self) -> None:
        """The evaluator answers a structural failure with an empty `per_test` for an IR that
        declares no test; the shape verdict is then None (unevaluable), not a verdict with no
        test in it."""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(case_execution.shape_verdict(
                {"io_contract": {"tests": [], "predicates": []}}, Path(tmp), "json"))


if __name__ == "__main__":
    unittest.main()

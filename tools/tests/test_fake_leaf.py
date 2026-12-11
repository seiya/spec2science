"""The workflow end to end over the sample Coriolis component, with scripted leaves and no model
(issue #816; `tools/tests/fake_leaf.py`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import yaml

from tools.tests import fake_leaf

HARNESS = "infrastructure/infra/harness/harness_fortran_cpu"
NODE = "dynamics_shallow_water_source_2d_coriolis"
CORIOLIS = f"component/dynamics/shallow_water/{NODE}"
SAFE = f"component__{NODE}__0.2.0"


class FakeLeafTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = fake_leaf.make_project(Path(tmp.name), HARNESS, CORIOLIS)

    def _one(self, pattern: str) -> Path:
        found = sorted((self.project / "workspace").glob(pattern))
        self.assertEqual(len(found), 1, (pattern, found))
        return found[0]

    def test_compile_to_validate(self) -> None:
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "validate",
                             "--target", "fortran_cpu", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        leaves = [line for line in done.stdout.splitlines() if line.startswith("[fake leaf]")]
        # Every operation a leaf called passed (`check_ir` judges the merged IR), and the launch
        # of the test contract's author alone asked for a shell (the launch's `shell` argument;
        # the argv it becomes is not composed here).
        self.assertTrue(leaves)
        self.assertEqual([line for line in leaves if "False" in line], [])
        for line in leaves:
            self.assertEqual(line.endswith(" shell"), "test_contract.generate" in line, line)
        interface = yaml.safe_load(
            self._one(f"interface/{SAFE}/*/interface.yaml").read_text(encoding="utf-8"))
        ir = yaml.safe_load(
            self._one(f"ir/{SAFE}/*/spec.ir.yaml").read_text(encoding="utf-8"))
        # The host's sections, and the author's, in the one IR every later phase read.
        for section in ("meta", "dependency", "public_api"):
            self.assertEqual(ir[section], interface[section], section)
        contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(ir["io_contract"], contract["io_contract"])
        verdict = json.loads(self._one(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json").read_text(
                encoding="utf-8"))
        status = {t["test_id"]: t["status"] for t in verdict["per_test"]}
        self.assertEqual(set(status), {t["test_id"] for t in ir["io_contract"]["tests"]})
        self.assertEqual(status["derived_invalid_ncomp_single_xfail"], "xfail")
        # The component's private suite was calibrated and scored.
        record = json.loads(self._one(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/private_verify.json").read_text(
                encoding="utf-8"))
        self.assertEqual(record["status"], "pass", record)

    def test_a_run_that_ends_at_compile_passes(self) -> None:
        """Compile is certified on its own: no leaf, and no IR."""
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "compile",
                             "--target", "fortran_cpu", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertNotIn("[fake leaf]", done.stdout)
        meta = json.loads(self._one(f"interface/{SAFE}/*/interface_meta.json").read_text(
            encoding="utf-8"))
        self.assertEqual(meta["verification_status"], "pass", meta)
        self.assertEqual(sorted((self.project / "workspace").glob(f"ir/{SAFE}/*/spec.ir.yaml")), [])

    def test_a_spec_with_no_readable_interface_stops_at_compile(self) -> None:
        """Compile fails closed, for the operator: no leaf is launched, the one the next phase
        of this run would have launched included."""
        path = self.project / "spec" / CORIOLIS / "controlled_spec.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("### 5.1 ", "### 5.9 "), encoding="utf-8")
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "test_contract",
                             "--target", "fortran_cpu", "--with-deps")
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("[fake leaf]", done.stdout)
        self.assertIn("compile_interface_violation", done.stdout)
        meta = json.loads(self._one(f"interface/{SAFE}/*/interface_meta.json").read_text(
            encoding="utf-8"))
        self.assertEqual(meta["verification_status"], "fail", meta)


if __name__ == "__main__":
    unittest.main()

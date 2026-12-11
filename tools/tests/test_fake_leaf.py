"""The workflow end to end over the sample Coriolis component, with scripted leaves and no model
(issue #816; `tools/tests/fake_leaf.py`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import yaml

from tools import orchestration_runtime as ort
from tools.target_profile import load_target_profile
from tools.tests import fake_leaf

HARNESS = "infrastructure/infra/harness/harness_fortran_cpu"
HARNESS_KEY = "infrastructure/harness_fortran_cpu@0.11.0"
NODE = "dynamics_shallow_water_source_2d_coriolis"
CORIOLIS = f"component/dynamics/shallow_water/{NODE}"
SAFE = f"component__{NODE}__0.2.0"
NODE_KEY = f"component/{NODE}@0.2.0"


def _fail(severity: str) -> str:
    return json.dumps({"verification_status": "fail", "issue_severity": severity,
                       "last_fail_reason": "the sign of one term", "findings": [
                           {"summary": "the sign of the v term is reversed"}]})


class FakeLeafTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = fake_leaf.make_project(Path(tmp.name), HARNESS, CORIOLIS)

    def _one(self, pattern: str) -> Path:
        found = sorted((self.project / "workspace").glob(pattern))
        self.assertEqual(len(found), 1, (pattern, found))
        return found[0]

    def _run(self, until: str, *args: str, **script: object) -> tuple[int, list[str], str]:
        """The run's return code, the leaves launched for the component, and its output."""
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", until, "--target", "fortran_cpu",
                             "--with-deps", *args, script=script)
        return done.returncode, [line.split()[3] for line in done.stdout.splitlines()
                                 if line.startswith(f"[fake leaf] {NODE_KEY} ")], done.stdout

    def _metas(self, pattern: str) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"pipelines/{SAFE}/fortran_cpu/*/{pattern}"))]

    def _requests(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in
                (self.project / "workspace").glob("orchestrations/*/launches/*.request.json")]

    def _repairs(self) -> list[dict]:
        """The launch requests that carried findings."""
        return [request for request in self._requests() if request.get("repair_findings")]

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
        (review,) = self._metas("review/*/review_meta.json")
        (source,) = self._metas("source/*/source_meta.json")
        self.assertEqual((review["verification_status"], review["source_id"]),
                         ("pass", source["source_id"]))
        self.assertEqual(review["derivation_inputs"]["source"], source["output_hash"])

        # A second run of the certified node launches nothing.
        again = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "validate",
                              "--target", "fortran_cpu", "--with-deps")
        self.assertEqual(again.returncode, 0, again.stdout[-8000:])
        self.assertNotIn("[fake leaf]", again.stdout)

        # With no review that passed, neither the build nor the validation is certified.
        path = self._one(f"pipelines/{SAFE}/fortran_cpu/*/review/*/review_meta.json")
        path.write_text(json.dumps({**review, "verification_status": "fail"}), encoding="utf-8")
        profile = load_target_profile(self.project, "fortran_cpu")
        for step, certified in (("generate", True), ("source_review", False),
                                ("build", False), ("validate", False)):
            with self.subTest(step=step):
                self.assertEqual(ort._phase_certified(self.project, "none", NODE_KEY, step,
                                                      target=profile)[0], certified)

        # A review under another contract of the reviewer: the standing source is reviewed again,
        # nothing is generated, and the build and the validation stand, keyed on the outcome.
        path.write_text(json.dumps({
            **review, "derivation_key": "sha256:" + "0" * 64,
            "derivation_transformation": ["another-contract"]}), encoding="utf-8")
        code, leaves, out = self._run("validate")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify"])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        self.assertEqual(len(self._metas("source/*/source_meta.json")), 1)

    def test_a_minor_finding_repairs_the_source_and_reviews_it_again(self) -> None:
        """In `dev`, whose other reopens of an earlier phase end the run."""
        code, leaves, out = self._run("build", reviews={NODE_KEY: [_fail("minor")]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, [
            "test_contract.generate", "test_contract.verify", "generate.generate",
            "source_review.verify", "generate.generate", "source_review.verify"])
        self.assertEqual([m["verification_status"]
                          for m in self._metas("review/*/review_meta.json")], ["fail", "pass"])
        first, second = self._metas("source/*/source_meta.json")
        self.assertEqual((first["verification_status"], second["verification_status"]),
                         ("revoked", "pass"))
        self.assertIn("1. the sign of the v term is reversed", first["last_fail_reason"])

    def test_a_major_finding_ends_the_run_and_revokes_the_source(self) -> None:
        code, leaves, out = self._run("build", reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertEqual(leaves[-1], "source_review.verify")
        self.assertIn("dev_verify_major", out)
        (source,) = self._metas("source/*/source_meta.json")
        self.assertEqual(source["verification_status"], "revoked")
        self.assertIn("1. the sign of the v term is reversed", source["last_fail_reason"])
        self.assertEqual(self._metas("binary/*/binary_meta.json"), [])
        # A resume repairs the source with the finding; nothing puts the rejected one to a
        # second reviewer.
        code, leaves, out = self._run("build", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        (repair,) = self._repairs()
        self.assertIn("1. the sign of the v term is reversed", repair["repair_findings"])

    def test_a_resume_repairs_the_finding_that_stopped_the_run(self) -> None:
        """A `minor` and then a `major`: the resume carries the second, not the first, which
        the revocation of the first source still names."""
        other = _fail("major").replace("the sign of the v term is reversed", "the factor is doubled")
        code, _, out = self._run("build", reviews={NODE_KEY: [_fail("minor"), other]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        code, _, out = self._run("build", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        _first, last = sorted(self._repairs(), key=lambda r: r["source_id"])
        self.assertIn("the factor is doubled", last["repair_findings"])
        self.assertNotIn("the sign of the v term", last["repair_findings"])

    def test_a_remeasured_source_is_reviewed(self) -> None:
        """The harness is generated again to other bytes under the same surface: Generate
        re-measures the source it certified, with no producer, and the review runs."""
        code, _, out = self._run("generate")
        self.assertEqual(code, 0, out[-8000:])
        done = fake_leaf.run(self.project, f"spec/{HARNESS}", "validate", "--target",
                             "fortran_cpu", "--rederive", "generate",
                             script={"append": {HARNESS_KEY: "! regenerated\n"}})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        code, leaves, out = self._run("build")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("generate_remeasured", out)
        self.assertEqual(leaves, ["source_review.verify"])

    def test_a_finding_about_an_earlier_run_s_source_reaches_the_producer(self) -> None:
        """The review stands on a source another orchestration generated, so the repair has no
        producer session to continue; the findings ride a cold launch."""
        code, _, out = self._run("generate")
        self.assertEqual(code, 0, out[-8000:])
        code, leaves, out = self._run("build", reviews={NODE_KEY: [_fail("minor")]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify", "generate.generate",
                                  "source_review.verify"])
        # The reviewer is told of the dependencies the producer is told of.
        facts = {r["step"]: r.get("resolved_dependencies") for r in self._requests()
                 if r["node_key"] == NODE_KEY and r.get("substep") in ("generate", "verify")}
        self.assertTrue(facts["source_review"])
        self.assertEqual(facts["source_review"], facts["generate"])
        repairs = self._repairs()
        self.assertEqual([(r["node_key"], r["step"], r["substep"]) for r in repairs],
                         [(NODE_KEY, "generate", "generate")])
        self.assertIn("1. the sign of the v term is reversed", repairs[0]["repair_findings"])

    def test_a_malformed_verdict_reviews_the_same_source_again(self) -> None:
        from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
        malformed = ["not a document"] * (MAX_BUNDLE_REPAIR_TURNS + 1)
        code, leaves, out = self._run("source_review", reviews={NODE_KEY: malformed})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[2:], ["generate.generate"]
                         + ["source_review.verify"] * (len(malformed) + 1))
        (source,) = self._metas("source/*/source_meta.json")
        self.assertEqual(source["verification_status"], "pass")
        # The exhausted review left its record and no verdict.
        self.assertEqual([m["result"] for m in self._metas("review/*/verdict_meta.json")],
                         ["fail", "pass"])
        (review,) = self._metas("review/*/review_meta.json")
        self.assertEqual(review["source_id"], source["source_id"])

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

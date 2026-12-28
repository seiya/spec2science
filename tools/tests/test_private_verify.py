"""`Validate.private_verify` and what binds a certification to the private suite and to the
dependencies' current Validate (issue #788 §2 PR-3).

- `KeyMemberTests`: the Validate key's `source`, `private_suite`, `private_scoring` and
  `dependencies` members over a certified fixture chain (`certify_node`), and what each does to
  an earlier certification: normal adoption and `--resume` ask the same predicate
  (`_phase_certified`), and readiness (`_verify_dep_stage_detail`) is pinned beside it. That a
  moved Validate key of another target does not hold a cross-target comparison (Q8 b) is
  `test_orchestration_runtime.CrossTargetAgreementTests`' row.
- `PrivateVerifyRecordTests`: the substep's record over the scoring fixture of
  `test_private_suite_scoring` (a Python loop driver standing for the binary), each category.
- `BlockerTests`: `post_judge`'s three conditions (`_private_verify_blocker`).
- `RunPhaseTests`: the real `run_phase("validate")` routing a failed record, and the aggregate
  blocked by a suite edited during the attempt.
- `CalibrationStopTests`, `StartupCheckTests`: the stop right after TestContract and the
  `run_workflow` check before any phase.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

import tools.orchestration_runtime as ort
import tools.tests.test_private_suite_scoring as pss
import tools.workflow_conductor as wc
from tools import private_suite as ps
from tools.tests.orchestration_fixtures import (
    accept_any_certified_ir,
    certify_node,
    ensure_target_harness_certified,
)
from tools.tests.target_fixtures import FORTRAN_CPU
from tools.tests.test_execute_at_site import _LOOP_RUNNER
from tools.tests.test_private_suite_scoring import (
    _CRASH,
    _SHORT,
    MODEL,
    NODE,
    SECRET,
    SPEC,
    _suite_doc,
)

_KEY_NODE = "component/spec_x@0.1.0"
_KEY_SPEC = "spec/component/spec_x"


def _write_suite(repo: Path, spec_ref: str, text: str = "cases: []\n") -> Path:
    directory = repo / spec_ref / ps.SUITE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ps.SUITE_FILE).write_text(text)
    return directory


class KeyMemberTests(unittest.TestCase):
    """The members, read off `phase_derivation_inputs`, and the certification they unseat."""

    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.repo = Path(td.name)
        patcher = accept_any_certified_ir()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.refs = certify_node(self.repo, "o1", _KEY_NODE)
        self.harness = ensure_target_harness_certified(self.repo, "o1")

    def inputs(self) -> dict[str, Any]:
        return ort.phase_derivation_inputs(
            self.repo, node_key=_KEY_NODE, step="validate", spec_ref=_KEY_SPEC,
            ir_ref=self.refs["ir_ref"], review_ref=self.refs["review_ref"],
            binary_ref=f"{self.refs['pipeline_ref']}/binary/{self.refs['binary_id']}",
            resolver=ort.DerivationResolver(self.repo, target=FORTRAN_CPU))

    def certified(self, node_key: str = _KEY_NODE) -> tuple[bool, dict[str, Any]]:
        return ort._phase_certified(self.repo, "o1", node_key, "validate",
                                    target=FORTRAN_CPU)

    def test_a_node_without_a_suite_binds_its_source_and_no_dependency_member(self) -> None:
        """Each direct dependency's current certified Validate is required, not hashed (issue
        #816 W-2c): the key has no `dependencies` member."""
        inputs = self.inputs()
        self.assertNotIn("private_suite", inputs)
        self.assertNotIn("private_scoring", inputs)
        self.assertNotIn("dependencies", inputs)
        stamp = json.loads((self.repo / self.refs["binary_meta"]).read_text())
        self.assertEqual(inputs["source"], stamp["derivation_inputs"]["source"])
        harness_key = ort.DerivationResolver(self.repo, target=FORTRAN_CPU).select(
            self.harness, "validate").derivation_key
        self.assertTrue(harness_key)
        self.assertTrue(self.certified()[0])

    def test_the_source_member_moves_the_key(self) -> None:
        """A Validate certified over one submitted source is not adopted for another: the
        member is the Build stamp's, so a rebuilt source the stamp names moves the key."""
        before = ort._derivation_key("validate", self.inputs())
        path = self.repo / self.refs["binary_meta"]
        meta = json.loads(path.read_text())
        meta["derivation_inputs"]["source"] = "sha256:" + "1" * 64
        path.write_text(json.dumps(meta))
        self.assertNotEqual(ort._derivation_key("validate", self.inputs()), before)

    def test_a_dependency_s_implementation_alone_re_validates_the_parent(self) -> None:
        """The harness re-certified over another source, its suite and surface unchanged: the
        node's certification is not adopted. The Build key's closure `source` names the change
        (the Validate key itself holds no `dependencies` member since issue #816 W-2c)."""
        slug = self.harness.split("/", 1)[1].split("@", 1)[0].replace("_", "-")
        certify_node(self.repo, "o1", self.harness, ir_id=f"{slug}_20260101_001",
                     pipeline_id=f"{slug}_20260101_001", source_id="src_20260102_001",
                     binary_id="bin_20260102_001", run_id="run_20260102_001",
                     model_text="module other_impl\nend module\n",
                     reserve=False, spec_entry=False)
        self.assertTrue(self.certified(self.harness)[0])
        ok, detail = self.certified()
        self.assertFalse(ok)
        self.assertEqual(detail.get("reason"), "derivation_key_mismatch:closure[0].source")

    def test_a_build_stamp_without_a_source_is_unresolvable(self) -> None:
        path = self.repo / self.refs["binary_meta"]
        meta = json.loads(path.read_text())
        del meta["derivation_inputs"]["source"]
        path.write_text(json.dumps(meta))
        with self.assertRaisesRegex(ort.DerivationInputsUnresolvable, "records no source"):
            self.inputs()

    def test_declaring_a_suite_unseats_the_certification(self) -> None:
        _write_suite(self.repo, _KEY_SPEC)
        inputs = self.inputs()
        self.assertEqual(inputs["private_suite"],
                         ps.suite_digest(ps.suite_dir(self.repo, _KEY_SPEC)))
        ok, detail = self.certified()
        self.assertFalse(ok)
        # The first member that differs is named: a declaration adds two.
        self.assertIn(str(detail.get("reason")), {"derivation_key_mismatch:private_scoring",
                                                  "derivation_key_mismatch:private_suite"})

    def test_a_suite_binds_the_versions_its_scoring_runs(self) -> None:
        """`private_verify` re-renders and rebuilds, so while a suite is declared the render,
        build, self-test and calibration versions are a member: a change that leaves the public
        binary's bytes as they were still moves the key. Patching the first three re-keys the
        fixture's whole chain, so they are read off the member; the calibration version, which
        nothing else reads, is moved."""
        from tools import self_test
        from tools.derivation import transformation_tuple
        _write_suite(self.repo, _KEY_SPEC)
        before = self.inputs()
        self.assertEqual(before["private_scoring"], [
            *transformation_tuple("build"),
            f"self-test-{self_test.SELF_TEST_VERSION}", f"calibration-{ps.CALIBRATION_VERSION}"])
        with mock.patch.object(ps, "CALIBRATION_VERSION", ps.CALIBRATION_VERSION + 1):
            moved = self.inputs()
        self.assertNotEqual(moved["private_scoring"], before["private_scoring"])
        self.assertEqual({k: v for k, v in moved.items() if k != "private_scoring"},
                         {k: v for k, v in before.items() if k != "private_scoring"})

    def test_a_tolerance_edit_moves_the_member(self) -> None:
        _write_suite(self.repo, _KEY_SPEC, yaml.safe_dump(_suite_doc(cap=1.0)))
        before = self.inputs()["private_suite"]
        _write_suite(self.repo, _KEY_SPEC, yaml.safe_dump(_suite_doc(cap=1.5)))
        self.assertNotEqual(self.inputs()["private_suite"], before)

    def test_a_declaration_that_does_not_load_is_still_a_member(self) -> None:
        """Declared is the directory's existence: a suite broken on purpose still moves the
        key, so no certification from before it is adopted (`private_verify` then holds the run
        as `private_suite_invalid`)."""
        directory = _write_suite(self.repo, _KEY_SPEC, "{not: [yaml")
        with self.assertRaises(ps.PrivateSuiteError):
            ps.load(self.repo, _KEY_SPEC, "fortran")
        self.assertIn("private_suite", self.inputs())
        self.assertFalse(self.certified()[0])
        # Emptied: still declared, still a member (of an empty directory).
        (directory / ps.SUITE_FILE).unlink()
        self.assertIn("private_suite", self.inputs())
        self.assertFalse(self.certified()[0])

    def test_an_unreadable_declaration_is_unresolvable(self) -> None:
        (self.repo / _KEY_SPEC / ps.SUITE_DIR).symlink_to(self.repo / "nowhere")
        with self.assertRaisesRegex(ort.DerivationInputsUnresolvable, "cannot be read"):
            self.inputs()

    def test_a_dependency_re_validated_under_another_key_holds_then_re_validates(self) -> None:
        """The harness's suite alone is edited. Until the harness is re-certified, the node's
        key does not resolve — so normal adoption and `--resume` (`_phase_certified`) and
        readiness refuse it, rather than adopting the node over a harness Validate no longer
        current. Once the harness passes under its new key, the node's certification stands
        again: the dependency's Validate is required, not hashed (issue #816 W-2c), and a
        suite-only edit moves none of the node's own inputs."""
        harness_spec = ort.DerivationResolver(self.repo, target=FORTRAN_CPU).spec_ref(
            self.harness)
        _write_suite(self.repo, str(harness_spec))
        ok, detail = self.certified(self.harness)
        self.assertFalse(ok)
        ok, detail = self.certified()
        self.assertFalse(ok)
        self.assertIn(f"dependency {self.harness} has no current certified validate output",
                      str(detail.get("reason")))
        kind, spec_id, version = ort._parse_node_key_strict(_KEY_NODE)
        ready, _why = ort._verify_dep_stage_detail(self.repo, kind, spec_id, version,
                                                  "aggregate_verdict", target=FORTRAN_CPU)
        self.assertFalse(ready)
        # The harness re-validated under its new key (a run of its own).
        slug = self.harness.split("/", 1)[1].split("@", 1)[0].replace("_", "-")
        certify_node(self.repo, "o1", self.harness, ir_id=f"{slug}_20260101_001",
                     pipeline_id=f"{slug}_20260101_001", run_id="run_20260102_001",
                     reserve=False, spec_entry=False)
        self.assertTrue(self.certified(self.harness)[0])
        ok, detail = self.certified()
        self.assertTrue(ok, detail)


class PrivateVerifyRecordTests(pss._Calibrating):
    """`_private_verify_record` / `_private_verify_inproc` on the scoring fixture: the candidate
    is the certified source's bundle (`codegen_bundle.json`), laid out by the replaced tree and
    built and run by the replaced library, on the calibration `_Calibrating` computes."""

    def setUp(self) -> None:
        super().setUp()
        self.refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                                target_id=FORTRAN_CPU.target_id, source_id="s1",
                                binary_id="b1", run_id="r1")

    def candidate(self, model: str, *, bundled: str | None = None) -> None:
        """The certified source: `model` at `src/<MODEL>`, and the bundle document naming it,
        whose stored content is `bundled` (default: the same text)."""
        directory = self.repo / self.refs.source_dir()
        (directory / "src").mkdir(parents=True, exist_ok=True)
        (directory / "src" / MODEL).write_text(model)
        (directory / "codegen_bundle.json").write_text(json.dumps(
            {"files": [{"logical_path": MODEL,
                        "content": model if bundled is None else bundled}]}))

    def record(self, model: str = _LOOP_RUNNER) -> dict[str, Any]:
        self.candidate(model)
        return self.conductor._private_verify_record(self.refs, "a2")

    def assert_failed(self, record: dict[str, Any], category: str) -> None:
        self.assertEqual((record["status"], record["failure_category"]), ("fail", category),
                         record)

    def test_a_node_without_a_suite_passes_and_says_so(self) -> None:
        record = self.record()
        self.assertEqual((record["declared"], record["status"], record["suite_digest"]),
                         (False, "pass", None))
        self.assertEqual(self.builds, [])

    def test_the_certified_source_is_scored_on_the_kept_calibration(self) -> None:
        self.write_suite()
        suite, _private = self.private()
        record = self.record()
        self.assertEqual((record["status"], record["suite_digest"], record["unmet"]),
                         ("pass", suite.digest, []), record)
        self.assertEqual(record["tests"], [{"test_id": "p_u", "status": "pass",
                                            "expected": "pass"}])
        # Two controls calibrated, then the candidate; a second verdict reads the kept
        # calibration and builds the candidate alone.
        self.assertEqual(len(self.builds), 3)
        self.conductor._private_verify_record(self.refs, "a3")
        self.assertEqual(len(self.builds), 4)
        # The record names no reference value.
        self.assertNotIn(str(SECRET), json.dumps(record))

    def test_a_kept_calibration_read_back_still_binds_the_closure(self) -> None:
        """On a second run or a `--resume`, `calibrate_private_suite` reads the kept record back
        and binds nothing; the scoring's tree and build read the closure under the suite's
        phase, so `private_verify` binds the closure the calibration named itself."""
        self.write_suite()
        suite, private = self.private()
        self.assertTrue(self.conductor.calibrate_private_suite(
            self.refs, "c1", suite, private)["ok"])
        self.bound.clear()
        self.conductor._phase_closure_bindings.clear()
        self.assertEqual(self.record()["status"], "pass")
        self.assertEqual(self.bound, [(wc.Conductor.PRIVATE_SUITE_PHASE, [])])
        self.assertEqual(self.conductor._phase_closure_bindings[
            (NODE, wc.Conductor.PRIVATE_SUITE_PHASE)], [{"node_key": "component/h@1"}])

    def test_a_candidate_that_misses_a_private_test_fails(self) -> None:
        self.write_suite()
        record = self.record(_SHORT)
        self.assert_failed(record, "private_suite_fail")
        self.assertEqual(record["unmet"], ["p_u"])

    def test_the_scored_content_is_the_certified_file_not_the_bundle_document(self) -> None:
        """Generate hashes `src/` and not `codegen_bundle.json`: a bundle document whose stored
        content passes while the certified file misses a private test is scored on the file."""
        self.write_suite()
        self.candidate(_SHORT, bundled=_LOOP_RUNNER)
        record = self.conductor._private_verify_record(self.refs, "a2")
        self.assert_failed(record, "private_suite_fail")
        self.assertEqual(record["unmet"], ["p_u"])

    def test_the_certified_file_is_laid_out_byte_for_byte(self) -> None:
        """What Build compiled, carriage returns included: a universal-newline read would lay
        out other bytes than the certified file holds."""
        self.write_suite()
        suite, private = self.private()
        self.assertTrue(self.conductor.calibrate_private_suite(
            self.refs, "c1", suite, private)["ok"])
        text = _LOOP_RUNNER.replace("\n", "\r\n", 1)
        self.candidate(text)
        laid: list[str] = []
        with mock.patch.object(self.conductor, "_private_suite_tree",
                               side_effect=lambda refs, doc, run_ir, src: laid.append(
                                   doc["files"][0]["content"])):
            self.conductor._private_verify_record(self.refs, "a2")
        self.assertEqual(laid, [text])

    def test_a_certified_file_the_bundle_names_and_src_lacks_is_the_host_s(self) -> None:
        self.write_suite()
        self.candidate(_LOOP_RUNNER)
        (self.repo / self.refs.source_dir() / "src" / MODEL).unlink()
        record = self.conductor._private_verify_record(self.refs, "a2")
        self.assert_failed(record, "private_suite_error")
        self.assertIn("certified source", record["failure_excerpt"])

    def test_a_candidate_that_does_not_run_fails(self) -> None:
        self.write_suite()
        self.assert_failed(self.record(_CRASH), "private_suite_fail")

    def test_a_certified_source_that_does_not_build_here_is_the_host_s(self) -> None:
        self.write_suite()
        self.assert_failed(self.record("BROKEN"), "private_suite_error")

    def test_a_missing_bundle_is_the_host_s(self) -> None:
        self.write_suite()
        record = self.conductor._private_verify_record(self.refs, "a2")
        self.assert_failed(record, "private_suite_error")
        self.assertIn("codegen_bundle.json", record["failure_excerpt"])

    def test_a_suite_that_does_not_load_is_invalid(self) -> None:
        directory = self.write_suite()
        (directory / ps.SUITE_FILE).write_text("{not: [yaml")
        record = self.record()
        self.assert_failed(record, "private_suite_invalid")
        self.assertIsNone(record["suite_digest"])
        self.assertEqual(self.builds, [])

    def test_a_suite_that_does_not_calibrate_holds_the_run(self) -> None:
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _LOOP_RUNNER})
        record = self.record()
        self.assert_failed(record, "private_suite_calibration_failed")
        self.assertIn("'short' passes the private tests", record["failure_excerpt"])

    def test_a_calibration_the_host_cannot_compute_is_the_host_s(self) -> None:
        self.write_suite()
        with mock.patch.object(self.conductor, "calibrate_private_suite",
                               side_effect=RuntimeError("closure unbound")):
            record = self.record()
        self.assert_failed(record, "private_suite_error")
        self.assertIn("closure unbound", record["failure_excerpt"])

    def test_an_unconfined_run_is_held_before_the_suite_is_read(self) -> None:
        self.write_suite()
        with mock.patch.object(self.conductor, "_private_suite_unconfined",
                               return_value="a remote site"), \
                mock.patch.object(self.conductor, "_private_suite_checked") as checked:
            record = self.record()
        self.assert_failed(record, "private_suite_unconfined")
        checked.assert_not_called()
        self.assertEqual(self.builds, [])

    def test_the_excerpt_keeps_the_tail_of_a_long_finding(self) -> None:
        self.write_suite()
        detail = "HEAD" + "x" * (2 * wc._PRIVATE_VERIFY_EXCERPT_MAX_CHARS) + "TAIL"
        with mock.patch.object(self.conductor, "_private_suite_unconfined", return_value=detail):
            excerpt = self.record()["failure_excerpt"]
        self.assertGreater(len(detail), wc._PRIVATE_VERIFY_EXCERPT_MAX_CHARS)
        self.assertEqual(excerpt, detail[-wc._PRIVATE_VERIFY_EXCERPT_MAX_CHARS:])

    def test_the_substep_writes_the_record_and_names_the_category(self) -> None:
        self.write_suite()
        self.candidate(_SHORT)
        out = self.conductor._private_verify_inproc(self.refs, "a2")
        self.assertEqual(out["returncode"], 0)
        self.assertTrue(out["stderr"].startswith("[private_verify private_suite_fail]"))
        kept = json.loads((self.repo / self.refs.run_node_dir()
                           / wc.PRIVATE_VERIFY_RECORD).read_text())
        self.assertEqual(kept["failure_category"], "private_suite_fail")


class LeafRunnerVerifyTests(pss._LeafRunner):
    """`_private_verify_record` on a node whose runner the leaf writes: the certified model is
    scored with the suite's driver, never the certified runner (which exits 3 here)."""

    def setUp(self) -> None:
        super().setUp()
        self.refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                                target_id=FORTRAN_CPU.target_id, source_id="s1",
                                binary_id="b1", run_id="r1")

    def record(self, model: str, *, roles: tuple[str, ...] = ("model", "runner")) -> dict:
        directory = self.repo / self.refs.source_dir()
        (directory / "src").mkdir(parents=True, exist_ok=True)
        (directory / "src" / MODEL).write_text(model)
        (directory / "src" / pss.RUNNER).write_text(pss._CRASH)
        (directory / "codegen_bundle.json").write_text(json.dumps({"files": [
            {"logical_path": name, "role": role, "content": ""}
            for name, role in zip((MODEL, pss.RUNNER), roles)]}))
        return self.conductor._private_verify_record(self.refs, "a2")

    def test_the_certified_model_is_scored_with_the_driver(self) -> None:
        self.write_suite()
        self.assertEqual(self.record("model")["status"], "pass")
        record = self.record("SHORT")
        self.assertEqual((record["status"], record["failure_category"], record["unmet"]),
                         ("fail", "private_suite_fail", ["p_u"]), record)

    def test_a_certified_bundle_with_no_runner_to_replace_is_the_host_s(self) -> None:
        self.write_suite()
        self.assertTrue(self.calibrate()["ok"])
        record = self.record("model", roles=("model", "helper"))
        self.assertEqual((record["status"], record["failure_category"]),
                         ("fail", "private_suite_error"), record)
        self.assertIn("files of role 'runner'", record["failure_excerpt"])


class RunPhaseTests(unittest.TestCase):
    """The real `run_phase(refs, "validate")` over `test_workflow_conductor`'s fake conductor:
    `execute` writes a clean verdict, `private_verify` writes the record the row names, and
    `post_judge` runs the real `_post_judge_inproc` (so the real
    `_author_derived_validate_artifacts`), the `--stage pre_judge` gate answering rc 0."""

    def run_validate(self, record: dict[str, Any], *,
                     bound: str | None = None) -> tuple[Any, Any, Path]:
        from tools.tests import test_workflow_conductor as twc

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        repo = Path(td.name)
        refs = wc.NodeRefs(target_id=twc._TARGET_ID, node_key="component/spec_x@0.1.0",
                           spec_path="spec/component/spec_x", ir_id="x_1_001",
                           pipeline_id="x_1_001", source_id="src_1_001",
                           binary_id="bin_1_001", run_id="run_1_001",
                           source_binary_id="bin_1_001")
        twc._register_target_harness(repo)
        rn = repo / refs.run_node_dir()

        class _C(twc._FakeConductor):
            def _write_lineage(self, r):  # type: ignore[override]
                return []

            def _ensure_fresh_producer_id(self, r, phase):  # type: ignore[override]
                return None

            def _phase_derivation(self, r, phase):  # type: ignore[override]
                doc = super()._phase_derivation(r, phase)
                if bound is not None:
                    doc["derivation_inputs"]["private_suite"] = bound
                return doc

            def _run_deterministic_substep(self, r, phase, substep, child_arid,  # type: ignore[override]
                                           request):
                if (phase, substep) == ("validate", "execute"):
                    rn.mkdir(parents=True, exist_ok=True)
                    (rn / "verdict.json").write_text(json.dumps(
                        {"per_test": [{"test_id": "t1", "status": "pass"}],
                         "failure_class": "pass"}), encoding="utf-8")
                    return wc.ProcResult(0, "", "")
                if (phase, substep) == ("validate", "private_verify"):
                    self._write_run_node_meta(r, wc.PRIVATE_VERIFY_RECORD,
                                              {"declared": True, **record})
                    return wc.ProcResult(0, "", "")
                return wc.Conductor._run_deterministic_substep(
                    self, r, phase, substep, child_arid, request)

            def determine_substep_status(self, r, phase, substep, allowed,  # type: ignore[override]
                                         min_mtime=0.0):
                if (phase, substep) in (("validate", "private_verify"),
                                        ("validate", "post_judge")):
                    return wc.Conductor.determine_substep_status(
                        self, r, phase, substep, allowed, min_mtime)
                return "pass", ["out.json"]

        c = _C(repo_root=repo, orchestration_id="orch_x", orchestration_agent_run_id="ORCH",
               llm_config=twc._cfg("claude"), env={})
        c.calls = []

        def gate(cmd, **_k):
            return wc.subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch("tools.orchestration_runtime._resolve_dependency_facts",
                        autospec=True, return_value=[]), \
                mock.patch.object(wc.subprocess, "run", gate):
            outcome = c.run_phase(refs, "validate")
        return outcome, c, rn

    def launched(self, c: Any) -> list[str]:
        return [cap["--request-json"].get("substep") for sub, cap in c.calls
                if sub == "record-launch"]

    def test_a_failed_record_is_held_under_its_category(self) -> None:
        outcome, c, rn = self.run_validate({"status": "fail", "suite_digest": "sha256:a",
                                            "failure_category": "private_suite_fail",
                                            "failure_excerpt": "p_u"}, bound="sha256:a")
        self.assertEqual((outcome.status, outcome.decision.action,
                          outcome.decision.reason),
                         ("fail", "fail_closed", "validate_private_suite_fail"))
        self.assertEqual(self.launched(c), ["execute", "private_verify"])
        self.assertNotIn("write-step-result", [sub for sub, _ in c.calls])
        self.assertFalse((rn / "aggregate_verdict.json").exists())

    def test_each_category_names_the_hold(self) -> None:
        for category in ("private_suite_unconfined", "private_suite_invalid",
                         "private_suite_error", "private_suite_calibration_failed"):
            with self.subTest(category=category):
                outcome, _c, _rn = self.run_validate(
                    {"status": "fail", "suite_digest": None, "failure_category": category,
                     "failure_excerpt": "x"}, bound="sha256:a")
                self.assertEqual(outcome.decision.reason, f"validate_{category}")

    def test_a_suite_edited_during_the_run_blocks_the_aggregate(self) -> None:
        outcome, c, rn = self.run_validate(
            {"status": "pass", "suite_digest": "sha256:old", "failure_category": None,
             "failure_excerpt": None}, bound="sha256:new")
        self.assertNotEqual(outcome.decision.action, "advance")
        self.assertEqual(self.launched(c), ["execute", "private_verify", "post_judge"])
        aggregate = json.loads((rn / "aggregate_verdict.json").read_text())
        self.assertEqual((aggregate["aggregate_verdict"], aggregate["blocked"]),
                         ("blocked", True), aggregate)
        self.assertIn("the suite changed during the run", aggregate["blocked_reason"])
        self.assertEqual(json.loads((rn / "post_judge_meta.json").read_text())[
            "failure_category"], "aggregate_blocked")
        self.assertEqual(outcome.decision.reason, "validate_aggregate_blocked")

    def test_a_pass_under_the_bound_suite_advances(self) -> None:
        outcome, _c, _rn = self.run_validate(
            {"status": "pass", "suite_digest": "sha256:a", "failure_category": None,
             "failure_excerpt": None}, bound="sha256:a")
        self.assertEqual((outcome.status, outcome.decision.action), ("pass", "advance"))


class BlockerTests(unittest.TestCase):
    """`_private_verify_blocker`'s conditions, on a conductor whose attempt bound `bound`."""

    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.repo = Path(td.name)
        self.c = wc.Conductor(repo_root=self.repo, orchestration_id="o",
                              orchestration_agent_run_id="o", env={},
                              target_profile=FORTRAN_CPU)
        self.refs = wc.NodeRefs(node_key=NODE, spec_path=SPEC, ir_id="i1", pipeline_id="p1",
                                target_id=FORTRAN_CPU.target_id, source_id="s1",
                                binary_id="b1", run_id="r1")

    def bind(self, digest: str | None) -> None:
        inputs = {} if digest is None else {"private_suite": digest}
        self.c._phase_derivations[(NODE, "validate")] = {"derivation_inputs": inputs}

    def write(self, **record: Any) -> None:
        self.c._write_run_node_meta(self.refs, wc.PRIVATE_VERIFY_RECORD, record)

    def test_the_conditions(self) -> None:
        self.bind(None)
        self.assertIsNone(self.c._private_verify_blocker(self.refs))
        self.bind("sha256:a")
        self.assertIn("holds no", self.c._private_verify_blocker(self.refs))
        self.write(status="fail", suite_digest="sha256:a")
        self.assertIn("not a pass", self.c._private_verify_blocker(self.refs))
        self.write(status="pass", suite_digest="sha256:b")
        self.assertIn("the suite changed during the run",
                      self.c._private_verify_blocker(self.refs))
        self.write(status="pass", suite_digest="sha256:a")
        self.assertIsNone(self.c._private_verify_blocker(self.refs))
        # A suite declared after the key was computed: the record names one, the key none.
        self.bind(None)
        self.assertIsNotNone(self.c._private_verify_blocker(self.refs))

    def test_outside_run_phase_the_suite_as_it_is_now_is_held(self) -> None:
        directory = _write_suite(self.repo, SPEC)
        now = ps.suite_digest(directory)
        self.write(status="pass", suite_digest=now)
        self.assertIsNone(self.c._private_verify_blocker(self.refs))
        (directory / ps.SUITE_FILE).write_text("cases: [1]\n")
        self.assertIn("the suite changed", self.c._private_verify_blocker(self.refs))


class CalibrationStopTests(pss._Calibrating):
    """`_private_suite_calibration_stop`, asked right after a passing TestContract."""

    def stop(self) -> tuple[str, str] | None:
        return self.conductor._private_suite_calibration_stop(self.refs, "c1")

    def test_each_stop(self) -> None:
        self.assertIsNone(self.stop())  # no suite declared
        directory = self.write_suite()
        self.assertIsNone(self.stop())
        # Kept: `private_verify` reads it back rather than calibrating again.
        suite, private = self.private()
        built = len(self.builds)
        self.assertTrue(self.conductor.calibrate_private_suite(
            self.refs, "c2", suite, private)["ok"])
        self.assertEqual(len(self.builds), built)
        with mock.patch.object(self.conductor, "_private_suite_unconfined",
                               return_value="a remote site"):
            self.assertEqual(self.stop(), ("private_suite_unconfined", "a remote site"))
        self.write_suite(controls={"correct": _LOOP_RUNNER, "short": _LOOP_RUNNER})
        category, detail = self.stop()
        self.assertEqual(category, "private_suite_calibration_failed")
        self.assertIn("'short' passes", detail)
        (directory / ps.SUITE_FILE).write_text("{not: [yaml")
        self.assertEqual(self.stop()[0], "private_suite_invalid")
        self.write_suite()
        with mock.patch.object(self.conductor, "calibrate_private_suite",
                               side_effect=OSError("disk")):
            self.assertEqual(self.stop()[0], "private_suite_error")


class ConductStopTests(unittest.TestCase):
    """`_conduct_phases` holds the run right after TestContract, before Generate is launched, when
    the stop answers; a run that does not reach Validate does not ask."""

    def conduct(self, until: str, stop: tuple[str, str] | None) -> tuple[str, Any, list]:
        from tools.tests import test_workflow_conductor as twc

        c = twc._FakeConductor(repo_root=twc._SHARED_REPO_ROOT, orchestration_id="orch_x",
                               orchestration_agent_run_id="ORCH", llm_config=twc._cfg("claude"),
                               env={})
        c.calls = []
        asked: list = []

        def answer(refs, arid):
            asked.append(arid)
            return stop

        refs = wc.NodeRefs(target_id=twc._TARGET_ID, node_key="component/spec_x@0.1.0",
                           spec_path="spec/component/spec_x", ir_id="x_20260101_001",
                           pipeline_id="x_20260101_001", source_id="src_20260101_001",
                           binary_id="bin_20260101_001", run_id="run_20260101_001",
                           source_binary_id="bin_20260101_001")
        c.stop_events = []  # type: ignore[attr-defined]
        emit = c.emit

        def recording(event: str, **fields: Any) -> Any:
            if event == "private_suite_stop":
                c.stop_events.append(fields)  # type: ignore[attr-defined]
            return emit(event, **fields)

        with mock.patch.object(c, "_private_suite_calibration_stop", side_effect=answer), \
                mock.patch.object(c, "emit", side_effect=recording):
            status = c.conduct(refs, until)
        return status, c, asked

    def test_a_stop_holds_the_run_before_generate(self) -> None:
        status, c, asked = self.conduct("validate", ("private_suite_invalid", "bad case"))
        self.assertEqual(status, "fail_closed")
        self.assertEqual(len(asked), 1)
        steps = [cap["--request-json"]["step"] for sub, cap in c.calls
                 if sub == "record-launch"]
        self.assertEqual(set(steps), {"compile", "test_contract"})
        terminal = [cap for sub, cap in c.calls if sub == "set-status"][-1]
        self.assertEqual(terminal["--reason-code"], "conductor_phase_fail_closed")
        self.assertEqual(terminal["--reason-detail"], "validate_private_suite_invalid: bad case")
        # The event RUNBOOK §3-1 and phase_04 §4-3 send the operator to.
        self.assertEqual(c.stop_events, [{"node_key": "component/spec_x@0.1.0",
                                          "category": "private_suite_invalid",
                                          "detail": "bad case"}])

    def test_no_stop_runs_on(self) -> None:
        status, c, asked = self.conduct("validate", None)
        self.assertEqual((status, len(asked)), ("pass", 1))
        self.assertEqual(c.stop_events, [])

    def test_a_run_short_of_validate_does_not_ask(self) -> None:
        status, _c, asked = self.conduct("build", ("private_suite_invalid", "x"))
        self.assertEqual((status, asked), ("pass", []))


class StartupCheckTests(unittest.TestCase):
    """`run_workflow._private_suite_verdict`: a declared suite that does not load refuses a
    run that reaches Validate; nothing else is asked before the IR exists."""

    def test_the_verdict(self) -> None:
        from tools import run_workflow

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / SPEC).mkdir(parents=True)

            def verdict(until: str = "validate", target: Any = FORTRAN_CPU) -> Any:
                return run_workflow._private_suite_verdict(repo, SPEC, target, until, None)

            self.assertIsNone(verdict())  # no suite declared
            directory = _write_suite(repo, SPEC, yaml.safe_dump(_suite_doc()))
            for cid in ("correct", "short"):
                (directory / cid).mkdir()
                for name in ("bundle.yaml", MODEL):
                    (directory / cid / name).write_text("x\n")
            self.assertIsNone(verdict())
            _write_suite(repo, SPEC, "{not: [yaml")
            refused = verdict()
            self.assertEqual((refused["status"], refused["reason"], refused["spec_ref"]),
                             ("fail", "private_suite_invalid", SPEC))
            self.assertTrue(refused["detail"])
            for until in ("compile", "test_contract", "generate", "build"):
                with self.subTest(until=until):
                    self.assertIsNone(verdict(until))
            self.assertIsNotNone(verdict("Validate"))
            self.assertIsNone(verdict(target=None))

    def test_an_unconfined_target_is_refused_before_the_suite_loads(self) -> None:
        """Issue #813: a target whose runs are not confined is refused as
        `private_suite_unconfined` whether or not the suite loads for its language, so the
        reason never sends the operator to write controls that cannot be scored there."""
        from tools import run_workflow
        from tools.execution_sites import LOCAL_SITE, Site, SitesConfig
        from tools.target_profile import load_target_profile
        from tools.tests.target_fixtures import SAMPLE_ROOT

        gpu = load_target_profile(SAMPLE_ROOT, "cpp_gpu")
        # A local site that executes the device class, whose launch probes the device.
        local_gpu = SitesConfig(sites={LOCAL_SITE: Site(LOCAL_SITE, ("cpu", "gpu"))})
        # Both targets at a remote site. `cpp_gpu` there is the re-validate's case (#788
        # c-7558268200): `sample/sites.yaml` maps it to a remote site.
        far = SitesConfig(sites={LOCAL_SITE: Site(LOCAL_SITE, ("cpu",)),
                                 "far": Site("far", ("cpu", "gpu"), host="h", workdir="/w")},
                          targets={FORTRAN_CPU.target_id: "far", gpu.target_id: "far"})
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / SPEC).mkdir(parents=True)

            def verdict(target: Any, sites: Any = None) -> Any:
                return run_workflow._private_suite_verdict(repo, SPEC, target, "validate",
                                                           sites)

            self.assertIsNone(verdict(gpu))  # no suite declared: nothing is asked
            # Controls for `fortran` alone: the suite does not load for `cuda_cpp`.
            directory = _write_suite(repo, SPEC, yaml.safe_dump(_suite_doc()))
            for cid in ("correct", "short"):
                (directory / cid).mkdir()
                for name in ("bundle.yaml", MODEL):
                    (directory / cid / name).write_text("x\n")
            self.assertIsNone(verdict(FORTRAN_CPU))
            self.assertIsNone(verdict(FORTRAN_CPU, local_gpu))
            # A remote site that declares it can confine a run (issue #921): the target passes
            # the confinement question, and the load is asked next.
            confining = SitesConfig(
                sites={LOCAL_SITE: Site(LOCAL_SITE, ("cpu",)),
                       "far": Site("far", ("cpu", "gpu"), host="h", workdir="/w",
                                   confine_ro_roots=())},
                targets={FORTRAN_CPU.target_id: "far", gpu.target_id: "far"})
            self.assertIsNone(verdict(FORTRAN_CPU, confining))
            self.assertEqual(verdict(gpu, confining)["reason"], "private_suite_invalid")
            unconfined = ((gpu, local_gpu, "not confined"),
                          (gpu, None, "cannot run"),
                          (gpu, far, "site far"),
                          (FORTRAN_CPU, far, "site far"))
            # Each unconfined case with the fortran-only suite, then with one that does not
            # parse at all: still `private_suite_unconfined`, never `private_suite_invalid`.
            for suite in ("fortran-only", "unparsable"):
                if suite == "unparsable":
                    _write_suite(repo, SPEC, "{not: [yaml")
                for target, sites, said in unconfined:
                    with self.subTest(suite=suite, target=target.target_id, said=said):
                        refused = verdict(target, sites)
                        self.assertEqual(
                            (refused["status"], refused["reason"], refused["spec_ref"]),
                            ("fail", "private_suite_unconfined", SPEC))
                        self.assertIn(said, refused["detail"])
            self.assertEqual(verdict(FORTRAN_CPU)["reason"], "private_suite_invalid")


if __name__ == "__main__":
    unittest.main()

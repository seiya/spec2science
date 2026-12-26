"""The dispute of a failed test (issue #816 W-4b): the host's checks of the generator's
`dispute.yaml` and of the decider's `decisions.json`, the key of a decision's record, the one
route a dispute of several tests takes, and where the contract's author reads the reason. The
workflow around them is `test_fake_leaf.py`'s rows."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

from tools import orchestration_runtime as ort
from tools import workflow_conductor as wc
from tools.leaf_contract import (
    dispute_decisions_violations,
    dispute_document_violations,
)

_ENTRY = {"test_id": "t1", "clause": "§3, S_3 = -f hu", "reading": "S_3 is -f hu"}


class DisputeDocumentTests(unittest.TestCase):
    def test_a_well_formed_dispute_of_failed_tests_is_taken(self) -> None:
        doc = {"disputes": [_ENTRY, {**_ENTRY, "test_id": "t2"}]}
        self.assertEqual(dispute_document_violations(doc, ["t1", "t2"]), [])

    def test_a_key_nothing_reads_is_ignored(self) -> None:
        """Round 1 U5: an extra key is read by nothing, so it is not refused."""
        doc = {"disputes": [{**_ENTRY, "why": 1}], "bundle": 1}
        self.assertEqual(dispute_document_violations(doc, ["t1"]), [])

    def test_each_check_names_what_it_refuses(self) -> None:
        cases = {
            "a test that did not fail": ({"disputes": [_ENTRY]}, ["t2"], "'t1' is not one of the tests your source failed: t2"),
            "an empty reading": ({"disputes": [{**_ENTRY, "reading": " "}]}, ["t1"],
                                 "reading must be a non-empty string"),
            "an empty clause": ({"disputes": [{**_ENTRY, "clause": ""}]}, ["t1"],
                                "clause must be a non-empty string"),
            # Round 2 V5: what the decider's seed write could not encode is the generator's.
            "a lone surrogate": ({"disputes": [{**_ENTRY, "reading": "S is \ud800"}]}, ["t1"],
                                 "reading must be text that encodes as UTF-8"),
            "a test named twice": ({"disputes": [_ENTRY, _ENTRY]}, ["t1"],
                                   "disputed more than once: t1"),
            "no dispute": ({"disputes": []}, ["t1"], "non-empty array"),
            "not a mapping": ([_ENTRY], ["t1"], "must be a mapping"),
            "an entry not a mapping": ({"disputes": ["t1"]}, ["t1"],
                                       "disputes[0] must be a mapping"),
        }
        for name, (doc, failed, words) in cases.items():
            with self.subTest(name):
                violations = dispute_document_violations(doc, failed)
                self.assertTrue(any(words in v for v in violations), violations)


class DisputeDecisionsTests(unittest.TestCase):
    def _decision(self, **over: str) -> dict:
        return {"test_id": "t1", "decision": "test_correct", "clause": "§3", "reason": "r",
                **over}

    def test_a_key_nothing_reads_is_ignored(self) -> None:
        """Round 2 V10: as in `dispute.yaml`, an extra key is read by nothing and not refused."""
        doc = {"decisions": [{**self._decision(), "why": 1}], "x": 1}
        self.assertEqual(dispute_decisions_violations(doc, ["t1"]), [])

    def test_one_decision_per_disputed_test_is_taken(self) -> None:
        doc = {"decisions": [self._decision(), self._decision(test_id="t2",
                                                              decision="translation_error")]}
        self.assertEqual(dispute_decisions_violations(doc, ["t1", "t2"]), [])

    def test_each_check_names_what_it_refuses(self) -> None:
        cases = {
            "a missing decision": ({"decisions": [self._decision()]}, ["t1", "t2"],
                                   "no decision for disputed test(s) ['t2']"),
            "two decisions": ({"decisions": [self._decision(), self._decision()]}, ["t1"],
                              "more than one decision"),
            "an unknown decision": ({"decisions": [self._decision(decision="maybe")]}, ["t1"],
                                    "decision must be one of"),
            "an empty reason": ({"decisions": [self._decision(reason="")]}, ["t1"],
                                "reason must be a non-empty string"),
            "a test not disputed": ({"decisions": [self._decision(test_id="t9")]}, ["t1"],
                                    "test_id must be one of"),
            # Round 1 U12: the remaining branches of the decider's schema.
            "not an object": ([self._decision()], ["t1"], "must be a JSON object"),
            "not an array": ({"decisions": {}}, ["t1"], "decisions must be an array"),
            "an entry not an object": ({"decisions": ["t1"]}, ["t1"],
                                       "decisions[0] must be an object"),
            "an empty clause": ({"decisions": [self._decision(clause=" ")]}, ["t1"],
                                "clause must be a non-empty string"),
        }
        for name, (doc, ids, words) in cases.items():
            with self.subTest(name):
                violations = dispute_decisions_violations(doc, ids)
                self.assertTrue(any(words in v for v in violations), violations)


class DisputeKeyTests(unittest.TestCase):
    """The key is the decider's inputs other than the generator's words (plan §2.5)."""

    CONTRACT: ClassVar[dict] = {
        "io_contract": {
            "raw_requirements": {
                "required_evidence": [{"artifact": "state_snapshots", "schema": {
                    "variables": [{"name": "S", "shape_expr": "[ncomp, nx, ny]"}],
                    "coordinates": [{"name": "x", "expr": "i + 0.5"}]}}]},
            "tests": [{"test_id": "t1", "target_cases": ["c1"]},
                      {"test_id": "t2", "target_cases": ["c2"]}],
            "predicates": [{"test_id": "t1", "expr": "maxabs(final.S + f * hu)", "op": "le",
                            "value": 1e-12},
                           {"test_id": "t2", "expr": "final.x", "op": "eq", "value": 1}]},
        "case": {"test_case_set": [{"case_id": "c1", "inputs": {"f": 1}},
                                   {"case_id": "c2", "inputs": {"f": 0}}]},
        "drive": {"step": {"operation": "x__step", "times": 1}},
    }

    def _key(self, root: Path, contract: dict, test_id: str = "t1") -> str:
        refs = SimpleNamespace(spec_path="spec/x", interface_ref="workspace/interface/x/i",
                               safe="x")
        stub = SimpleNamespace(repo_root=root, _review_finding=lambda *a: None)
        return wc._dispute_key(wc.Conductor._dispute_item(
            stub, refs, contract, "workspace/ir/x/c", test_id))  # type: ignore[arg-type]

    def test_what_moves_the_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "spec/x").mkdir(parents=True)
            (root / "workspace/interface/x/i").mkdir(parents=True)
            for name in ("controlled_spec.md", "tests.md"):
                (root / "spec/x" / name).write_text("text\n", encoding="utf-8")
            (root / "workspace/interface/x/i/interface.yaml").write_text("meta: {}\n")
            base = self._key(root, self.CONTRACT)
            # The item's key reads no reading: the generator's words are not a member, so
            # disputing the same test again in other words finds the same record.
            self.assertNotIn("reading", json.dumps(wc.Conductor._dispute_item(
                SimpleNamespace(repo_root=root, _review_finding=lambda *a: None),
                SimpleNamespace(spec_path="spec/x", interface_ref="workspace/interface/x/i",
                                safe="x"),
                self.CONTRACT, "workspace/ir/x/c", "t1")))  # type: ignore[arg-type]
            self.assertEqual(self._key(root, json.loads(json.dumps(self.CONTRACT))), base)
            # Another test's predicate or case is not this test's item.
            other = json.loads(json.dumps(self.CONTRACT))
            other["io_contract"]["predicates"][1]["value"] = 2
            other["case"]["test_case_set"][1]["inputs"]["f"] = 5
            self.assertEqual(self._key(root, other), base)
            # The test's own predicate, its case and tests.md each move it.
            fixed = json.loads(json.dumps(self.CONTRACT))
            fixed["io_contract"]["predicates"][0]["expr"] = "maxabs(final.S - f * hu)"
            self.assertNotEqual(self._key(root, fixed), base)
            case = json.loads(json.dumps(self.CONTRACT))
            case["case"]["test_case_set"][0]["inputs"]["f"] = 2
            self.assertNotEqual(self._key(root, case), base)
            # What gives the predicates' names their meaning (round 1 U3): the drive and the
            # captured variables and coordinates.
            drive = json.loads(json.dumps(self.CONTRACT))
            drive["drive"]["step"]["times"] = 2
            self.assertNotEqual(self._key(root, drive), base)
            coord = json.loads(json.dumps(self.CONTRACT))
            coord["io_contract"]["raw_requirements"]["required_evidence"][0]["schema"][
                "coordinates"][0]["expr"] = "i"
            self.assertNotEqual(self._key(root, coord), base)
            # Each digested document, and the decider's contract version (round 1 U4).
            for rel in ("spec/x/controlled_spec.md", "workspace/interface/x/i/interface.yaml"):
                with self.subTest(document=rel):
                    before = (root / rel).read_bytes()
                    (root / rel).write_text("edited\n", encoding="utf-8")
                    self.assertNotEqual(self._key(root, self.CONTRACT), base)
                    (root / rel).write_bytes(before)
            self.assertEqual(self._key(root, self.CONTRACT), base)
            from unittest import mock
            with mock.patch("tools.leaf_contract.DISPUTE_CONTRACT_VERSION", "test-contract-x"):
                self.assertNotEqual(self._key(root, self.CONTRACT), base)
            (root / "spec/x/tests.md").write_text("edited\n", encoding="utf-8")
            self.assertNotEqual(self._key(root, self.CONTRACT), base)

    def test_a_continuation_case_s_base_moves_the_key(self) -> None:
        """Round 2 V3: a test of a continuation case reads the state its base's restart point
        carries, so the base's initial state, through a chain of bases, is in the item."""
        chain = json.loads(json.dumps(self.CONTRACT))
        chain["case"]["test_case_set"] = [
            {"case_id": "c0", "initial_state": {"U": 1}},
            {"case_id": "cb", "restart": {"from": "c0", "step": 2}},
            {"case_id": "c1", "restart": {"from": "cb", "step": 4}},
            {"case_id": "c2", "inputs": {"f": 0}}]
        with tempfile.TemporaryDirectory() as tmp:
            base = self._key(Path(tmp), chain)
            moved = json.loads(json.dumps(chain))
            moved["case"]["test_case_set"][0]["initial_state"]["U"] = 2
            self.assertNotEqual(self._key(Path(tmp), moved), base)
            other = json.loads(json.dumps(chain))
            other["case"]["test_case_set"][3]["inputs"]["f"] = 3
            self.assertEqual(self._key(Path(tmp), other), base)

    def test_a_review_test_s_finding_moves_the_key(self) -> None:
        """A `review` test carries the finding that added it: another finding over the same
        test is another dispute (round 1 U4)."""
        review = json.loads(json.dumps(self.CONTRACT))
        review["io_contract"]["tests"][0]["origin"] = "review"
        refs = SimpleNamespace(spec_path="spec/x", interface_ref="workspace/interface/x/i",
                               safe="x")
        with tempfile.TemporaryDirectory() as tmp:
            def key(finding: dict) -> str:
                stub = SimpleNamespace(repo_root=Path(tmp),
                                       _review_finding=lambda *a: finding)
                return wc._dispute_key(wc.Conductor._dispute_item(
                    stub, refs, review, "workspace/ir/x/c", "t1"))  # type: ignore[arg-type]

            finding = {"clause": "§3", "input_condition": "f > 0", "affected_output": "S",
                       "predicted_observation": "S_3 = +f hu"}
            self.assertEqual(key(dict(finding)), key(dict(finding)))
            self.assertNotEqual(key({**finding, "predicted_observation": "S_3 = 0"}),
                                key(finding))


class MergedFindingsKeyTests(unittest.TestCase):
    """Issue #816 W-5a round 2 (A3): a test a base kept for two carried findings is disputed
    against both, and both are in the key; a test with one finding keeps the key it had."""

    def test_every_finding_of_a_merged_test_is_shown_and_keyed(self) -> None:
        finding = {"clause": "§3", "input_condition": "f > 0", "affected_output": "S",
                   "predicted_observation": "S_3 = +f hu"}
        other = {**finding, "predicted_observation": "S_3 = 0"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ir = root / "workspace/ir/x/c"
            ir.mkdir(parents=True)

            def finding_of(carried: list) -> object:
                (ir / "ir_meta.json").write_text(json.dumps({"carried": carried}))
                stub = SimpleNamespace(repo_root=root)
                stub._review_provenance = (  # type: ignore[attr-defined]
                    lambda *a: wc.Conductor._review_provenance(stub, *a))
                return wc.Conductor._review_finding(
                    stub, SimpleNamespace(safe="x"), "workspace/ir/x/c", "t1")  # type: ignore[arg-type]

            one = finding_of([{**finding, "kept": "t1"}])
            two = finding_of([{**finding, "kept": "t1"}, {**other, "kept": "t1"}])
        self.assertEqual(one, finding)
        self.assertEqual(two, [finding, other])
        review = json.loads(json.dumps(DisputeKeyTests.CONTRACT))
        review["io_contract"]["tests"][0]["origin"] = "review"
        refs = SimpleNamespace(spec_path="spec/x", interface_ref="workspace/interface/x/i",
                               safe="x")

        def key(found: object) -> str:
            stub = SimpleNamespace(repo_root=Path("/nonexistent"),
                                   _review_finding=lambda *a: found)
            return wc._dispute_key(wc.Conductor._dispute_item(
                stub, refs, review, "workspace/ir/x/c", "t1"))  # type: ignore[arg-type]

        self.assertNotEqual(key(two), key(one))
        self.assertNotEqual(key(two), key([finding, {**other, "clause": "§4"}]))


class DisputeRecordTests(unittest.TestCase):
    def test_the_first_decision_finalized_stands(self) -> None:
        """Two runs record a decision for one key: the second finds the first and returns it,
        and the file keeps the first (round 1 U4; a rename would replace it)."""
        with tempfile.TemporaryDirectory() as tmp:
            stub = SimpleNamespace(repo_root=Path(tmp))
            stub._dispute_decision_path = (  # type: ignore[attr-defined]
                lambda refs, key: wc.Conductor._dispute_decision_path(stub, refs, key))
            refs = SimpleNamespace(safe="x")
            first = {"decision": "test_correct", "reason": "first"}
            second = {"decision": "translation_error", "reason": "second"}
            self.assertEqual(wc.Conductor._record_dispute_decision(
                stub, refs, "k", first), first)  # type: ignore[arg-type]
            self.assertEqual(wc.Conductor._record_dispute_decision(
                stub, refs, "k", second), first)  # type: ignore[arg-type]
            path = Path(tmp) / "workspace/disputes/x/k/decision.json"
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), first)
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["decision.json"])


class DisputeRouteTests(unittest.TestCase):
    def test_the_heaviest_decision_names_the_route(self) -> None:
        def route(*decisions: str) -> str:
            return wc._dispute_route([{"decision": d} for d in decisions])

        self.assertEqual(route("test_correct"), "test_correct")
        self.assertEqual(route("test_correct", "translation_error"),
                         wc.DISPUTE_TRANSLATION_ERROR)
        self.assertEqual(route("translation_error", "spec_ambiguous"),
                         wc.DISPUTE_SPEC_AMBIGUOUS)
        self.assertEqual(route("spec_ambiguous", "tests_md_error", "test_correct"),
                         wc.DISPUTE_TESTS_MD_CONFLICT)
        with self.assertRaises(ValueError):
            route()


    def test_a_recorded_translation_error_is_stale_over_another_derived_base_alone(self) -> None:
        """Issue #914: a revision of the contract decided over, or a contract it revises, is no
        re-derivation, so the decision is acted on; over another base the author kept the
        test, and the run stops."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for ir_id, parent in (("c_1", None), ("c_2", "c_1"), ("c_3", "c_2"), ("d_1", None)):
                (root / "workspace/ir/x" / ir_id).mkdir(parents=True)
                (root / "workspace/ir/x" / ir_id / "ir_meta.json").write_text(
                    json.dumps({"revision_of": parent} if parent else {}))
            stub = SimpleNamespace(repo_root=root, emit=lambda *a, **k: None,
                                   _DisputeOutcome=wc.Conductor._DisputeOutcome)

            def route(decided_over: str, selected: str) -> object:
                refs = SimpleNamespace(node_key="n", safe="x", ir_id=selected,
                                       ir_ref=f"workspace/ir/x/{selected}")
                return wc.Conductor._dispute_routed(
                    stub, refs, ["t1"], {"t1": {  # type: ignore[arg-type]
                        "test_id": "t1", "decision": "translation_error",
                        "ir_id": decided_over}}, {"t1": "k"}, ["t1"])

            for decided_over, selected in (("c_1", "c_1"), ("c_1", "c_2"), ("c_2", "c_2"),
                                           ("c_2", "c_3"), ("c_3", "c_1")):
                with self.subTest(decided_over=decided_over, selected=selected):
                    self.assertEqual(route(decided_over, selected).kind, "translation_error")
            for decided_over in ("c_1", "c_2"):
                with self.subTest(decided_over=decided_over, selected="d_1"):
                    self.assertEqual(route(decided_over, "d_1").category,
                                     wc.DISPUTE_CORRECTION_NOT_APPLIED)


class DisputeFindingsTests(unittest.TestCase):
    def test_the_contract_s_author_reads_the_decision_s_reason(self) -> None:
        """`dispute_translation_error` reads the reason the dispute recorded in the generator's
        `bundle_meta.json`, as a bundle category's route does."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src/bundle_meta.json").write_text(json.dumps({
                "failure_category": wc.DISPUTE_TRANSLATION_ERROR,
                "failure_excerpt": "- test t1 (translation_error; clause: §3): the sign"}))
            stub = SimpleNamespace(repo_root=root)
            refs = SimpleNamespace(source_dir=lambda: "src")
            text = wc.Conductor._read_repair_findings(
                stub, refs, wc.DISPUTE_TRANSLATION_ERROR)  # type: ignore[arg-type]
        self.assertEqual(text, "- test t1 (translation_error; clause: §3): the sign")


class HarnessShapeTests(unittest.TestCase):
    """Row (j), the harness half: the harness generator is offered no dispute."""

    def test_the_harness_repair_turn_keeps_its_own_template(self) -> None:
        self.assertEqual(ort._leaf_repair_template_name({
            "step": "generate", "substep": "generate", "pure_shape": "harness",
            "repair_reason": ort.FAILED_TEST_REPAIR_REASON}), "workshop bundle repair.harness")
        self.assertEqual(ort._leaf_repair_template_name({
            "step": "generate", "substep": "generate",
            "repair_reason": ort.FAILED_TEST_REPAIR_REASON}),
            "workshop bundle repair.failed_test")
        harness = (Path(ort.__file__).resolve().parent / "prompt_templates"
                   / ort._PROMPT_TEMPLATE_FILES["workshop bundle repair.harness"])
        self.assertNotIn("dispute", harness.read_text(encoding="utf-8"))

    def test_only_the_default_shape_names_a_dispute_document(self) -> None:
        from unittest import mock
        stub = mock.MagicMock()
        stub._LeafProducerSpec = wc.Conductor._LeafProducerSpec
        self.assertEqual(wc.Conductor._LeafProducerSpec._field_defaults["dispute_document"], "")
        for shape, name in (("harness", ""), ("default", "dispute.yaml")):
            with self.subTest(shape=shape):
                spec = wc.Conductor._leaf_producer_spec(stub, "generate", shape)
                self.assertEqual(spec.dispute_document, name)
                self.assertEqual("dispute.yaml" in spec.workshop_outputs, bool(name))
        spec = wc.Conductor._leaf_producer_spec(stub, "test_contract")
        self.assertEqual(spec.dispute_document, "")


if __name__ == "__main__":
    unittest.main()

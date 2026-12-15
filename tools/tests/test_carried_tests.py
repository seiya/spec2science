"""Carrying a source review's tests into a new base of the test contract (issue #816 W-5a):
which contract the host carries from, what it carries, what the base's `ir_meta.json` records,
and the static check of the author's answer. The workflow around them is
`test_fake_leaf.py`'s rows (a)-(g)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import yaml

from tools import workflow_conductor as wc
from tools import workshop_tree
from tools.validate_pipeline_semantics import _validate_carried

_SAFE = "component__a__0.1.0"
_FINDING = {"clause": "§3, S_3 = -f hu", "input_condition": "f > 0",
            "affected_output": "S", "predicted_observation": "S_3 = +f hu"}
_CONTRACT: dict[str, Any] = {
    "io_contract": {
        "tests": [{"test_id": "t1", "target_cases": ["c1"]},
                  {"test_id": "review_r", "target_cases": ["c2"], "origin": "review",
                   "clause": "§3"}],
        "predicates": [{"test_id": "review_r", "quantity": "q2", "expr": "final.S",
                        "op": "le", "value": 1},
                       {"test_id": "t1", "quantity": "q", "expr": "final.x", "op": "eq",
                        "value": 1},
                       {"test_id": "review_r", "quantity": "q1", "expr": "final.S",
                        "op": "ge", "value": 0}]},
    "case": {"test_case_set": [{"case_id": "c1"}, {"case_id": "c2"},
                               {"case_id": "c3", "restart": {"from": "c2"}}]},
}


class _Host:
    """The conductor's carried-test methods over a temporary workspace."""

    CARRIED_TESTS_NAME = wc.Conductor.CARRIED_TESTS_NAME
    _previous_contract = wc.Conductor._previous_contract
    _carried_tests = wc.Conductor._carried_tests
    _carried_record = wc.Conductor._carried_record
    _review_provenance = wc.Conductor._review_provenance
    _review_finding = wc.Conductor._review_finding
    _dispute_item = wc.Conductor._dispute_item
    _dispute_decision_path = wc.Conductor._dispute_decision_path

    def __init__(self, root: Path) -> None:
        self.repo_root = root


class _Workspace(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host = _Host(self.root)
        (self.root / "spec/a").mkdir(parents=True)
        for name in ("controlled_spec.md", "tests.md"):
            (self.root / "spec/a" / name).write_text("text\n", encoding="utf-8")
        (self.root / "workspace/interface/a/i").mkdir(parents=True)
        (self.root / "workspace/interface/a/i/interface.yaml").write_text("meta: {}\n")

    def refs(self, ir_id: str = "a_20261214_009",
             version: str = "0.1.0") -> SimpleNamespace:
        safe = f"component__a__{version}"
        return SimpleNamespace(node_key=f"component/a@{version}", safe=safe, ir_id=ir_id,
                               ir_ref=f"workspace/ir/{safe}/{ir_id}", spec_path="spec/a",
                               interface_ref="workspace/interface/a/i")

    def contract(self, ir_id: str, meta: dict[str, Any],
                 contract: dict[str, Any] | None = None, node: str = _SAFE) -> None:
        ir_dir = self.root / "workspace/ir" / node / ir_id
        ir_dir.mkdir(parents=True)
        (ir_dir / "spec.ir.yaml").write_text(yaml.safe_dump(contract or _CONTRACT))
        (ir_dir / "ir_meta.json").write_text(json.dumps(meta))

    def decide(self, name: str, ir_id: str, decision: str, test_id: str = "review_r") -> None:
        path = self.root / "workspace/disputes" / _SAFE / name / "decision.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"decision": decision, "clause": "§3", "test_id": test_id,
                                    "reason": "the sign is reversed",
                                    "ir_ref": f"workspace/ir/{_SAFE}/{ir_id}"}))


_STAMPED = {"derivation_key": "k", "verification_status": "pass"}
_REVIEW = {**_FINDING, "test_id": "review_r", "review_ref": "review/r1", "source": "s1"}


class PreviousContractTests(_Workspace):
    def test_the_latest_ever_certified_contract_is_chosen_whatever_its_key(self) -> None:
        self.contract("a_20261214_001", _STAMPED)
        self.contract("a_20261214_002", {**_STAMPED, "derivation_key": "other",
                                         "verification_status": "revoked"})
        self.assertEqual(self.host._previous_contract(self.refs()),
                         f"workspace/ir/{_SAFE}/a_20261214_002")

    def test_an_uncertified_contract_and_the_base_itself_are_not_chosen(self) -> None:
        """A contract never stamped (a failed derivation, a pending one) carries nothing a
        review admitted over a certified one; the base being derived is not its own past."""
        self.contract("a_20261214_001", _STAMPED)
        self.contract("a_20261214_002", {"verification_status": "fail"})
        self.contract("a_20261214_003", {"verification_status": "revoked"})
        self.contract("a_20261214_009", _STAMPED)
        self.assertEqual(self.host._previous_contract(self.refs()),
                         f"workspace/ir/{_SAFE}/a_20261214_001")

    def test_an_earlier_version_s_contract_is_carried_across_a_bump(self) -> None:
        """Q2: a version bump is a change of the specification like any other. Within the
        versions, the highest one with a certified contract is the latest, whatever the ids
        (they are minted per version directory)."""
        self.contract("a_20261214_005", _STAMPED)
        self.contract("a_20261214_001", {**_STAMPED, "review_tests": [_REVIEW]},
                      node="component__a__0.0.9")
        bumped = self.refs(version="0.2.0")
        self.assertEqual(self.host._previous_contract(bumped),
                         f"workspace/ir/{_SAFE}/a_20261214_005")
        self.contract("a_20261214_007", _STAMPED, node="component__a__0.3.0")
        self.contract("a_20261214_001", _STAMPED, node="component__a__0.1.1")
        self.assertEqual(self.host._previous_contract(bumped),
                         "workspace/ir/component__a__0.1.1/a_20261214_001")

    def test_a_bump_carries_the_tests_with_their_findings(self) -> None:
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**_CONTRACT["io_contract"], "tests": [
                _CONTRACT["io_contract"]["tests"][0]]}})
        self.contract("a_20261214_002", {**_STAMPED, "revision_of": "a_20261214_001",
                                         "review_tests": [_REVIEW]})
        self.decide("k1", "a_20261214_002", "translation_error")
        (item,) = self.host._carried_tests(self.refs(version="0.2.0"))["tests"]  # type: ignore[index]
        self.assertEqual((item["test_id"], item["finding"]), ("review_r", _FINDING))
        self.assertEqual(item["correction"]["decision"], "translation_error")

    def test_a_bump_walks_the_revision_chain_in_the_previous_version_s_directory(self) -> None:
        """Round 2 L3: P is a revision of a revision at the earlier version; the walk to the
        revision that added the test stays in P's directory, or the finding is lost."""
        io = _CONTRACT["io_contract"]
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**io, "tests": [io["tests"][0]]}})
        self.contract("a_20261214_002", {**_STAMPED, "revision_of": "a_20261214_001",
                                         "review_tests": [_REVIEW]})
        self.contract("a_20261214_003", {**_STAMPED, "revision_of": "a_20261214_002",
                                         "review_tests": []})
        (item,) = self.host._carried_tests(self.refs(version="0.2.0"))["tests"]  # type: ignore[index]
        self.assertEqual(item["finding"], _FINDING)

    def test_only_this_run_s_own_contract_is_excluded(self) -> None:
        """Round 2 L3: ids are minted per version directory, so an earlier version's contract
        may bear this run's own id; it is still a previous contract."""
        self.contract("a_20261214_009", _STAMPED, node="component__a__0.0.9")
        self.assertEqual(self.host._previous_contract(self.refs("a_20261214_009")),
                         "workspace/ir/component__a__0.0.9/a_20261214_009")

    def test_another_spec_s_contract_is_not_carried(self) -> None:
        self.contract("a_20261214_001", {**_STAMPED, "review_tests": [_REVIEW]},
                      node="component__ab__0.1.0")
        self.contract("a_20261214_002", {**_STAMPED, "review_tests": [_REVIEW]},
                      node="problem__a__0.1.0")
        self.assertIsNone(self.host._previous_contract(self.refs()))

    def test_an_empty_workspace_has_none(self) -> None:
        self.assertIsNone(self.host._previous_contract(self.refs()))
        self.assertIsNone(self.host._carried_tests(self.refs()))
        # The derivation's start is recorded, with no predecessor and nothing carried
        # (stage D-2 round 2, P-2).
        self.assertEqual(yaml.safe_load((self.root / self.refs().ir_ref
                                         / self.host.CARRIED_TESTS_NAME).read_text()),
                         {"carried_from": None, "tests": []})


class CarriedSetTests(_Workspace):
    def test_a_revision_s_tests_are_carried_with_their_finding_in_contract_order(self) -> None:
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**_CONTRACT["io_contract"], "tests": [
                _CONTRACT["io_contract"]["tests"][0]]}})
        self.contract("a_20261214_002", {**_STAMPED, "revision_of": "a_20261214_001",
                                         "review_tests": [_REVIEW]})
        carried = self.host._carried_tests(self.refs())
        assert carried is not None
        self.assertEqual(carried["carried_from"], f"workspace/ir/{_SAFE}/a_20261214_002")
        (item,) = carried["tests"]
        self.assertEqual(item["test_id"], "review_r")
        self.assertEqual(item["finding"], _FINDING)
        self.assertEqual((item["review_ref"], item["source"]), ("review/r1", "s1"))
        # The predicates keep the contract's order, which a review's `cases` key reads.
        self.assertEqual([p["quantity"] for p in item["predicates"]], ["q2", "q1"])
        # A continuation case of the test's case is not the test's; its base case is.
        self.assertEqual([c["case_id"] for c in item["cases"]], ["c2"])
        self.assertNotIn("correction", item)
        # Written once beside the base and read back: the seed, the gate and the record agree.
        path = self.root / self.refs().ir_ref / "carried_tests.yaml"
        self.assertEqual(yaml.safe_load(path.read_text()), carried)
        self.contract("a_20261214_003", _STAMPED)
        self.assertEqual(self.host._carried_tests(self.refs()), carried)

    def test_a_base_passes_on_what_it_carried(self) -> None:
        """A base that carried a test forward is the record of the finding for the test it kept
        it as; carried again, the test keeps that finding under its id now."""
        self.contract("a_20261214_001", {**_STAMPED, "verification_status": "revoked",
                                         "carried_from": "a_20261214_000",
                                         "carried": [{**_REVIEW, "test_id": "review_old",
                                                      "kept": "review_r"}]})
        (item,) = self.host._carried_tests(self.refs())["tests"]  # type: ignore[index]
        self.assertEqual((item["carry_id"], item["test_id"], item["finding"],
                          item["review_ref"]), ("carry_1", "review_r", _FINDING, "review/r1"))
        self.assertEqual(item["test"]["test_id"], "review_r")

    def test_every_review_test_of_the_contract_is_carried(self) -> None:
        """Round 1 U4: two review tests, each with its own finding and correction."""
        io = _CONTRACT["io_contract"]
        second = {"test_id": "review_s", "target_cases": ["c1"], "origin": "review",
                  "clause": "§4"}
        self.contract("a_20261214_001", {**_STAMPED, "review_tests": [
            _REVIEW, {**_REVIEW, "test_id": "review_s", "review_ref": "review/r2"}]}, {
            **_CONTRACT, "io_contract": {**io, "tests": [*io["tests"], second], "predicates": [
                *io["predicates"], {"test_id": "review_s", "quantity": "q", "expr": "final.x",
                                    "op": "eq", "value": 2}]}})
        self.decide("k1", "a_20261214_001", "translation_error", test_id="review_s")
        items = self.host._carried_tests(self.refs())["tests"]  # type: ignore[index]
        self.assertEqual([(i["test_id"], i["review_ref"], "correction" in i) for i in items],
                         [("review_r", "review/r1", False), ("review_s", "review/r2", True)])
        self.assertEqual([[c["case_id"] for c in i["cases"]] for i in items], [["c2"], ["c1"]])

    def test_a_test_kept_for_two_carried_tests_carries_both_findings(self) -> None:
        """Merging two findings into one test is legitimate, and the next base is handed both,
        one item each, under its own `carry_id` (round 2: the answer is keyed per finding)."""
        other = {**_FINDING, "predicted_observation": "S_3 = 0"}
        self.contract("a_20261214_001", {
            **_STAMPED, "carried_from": "a_20261214_000",
            "carried": [{**_REVIEW, "test_id": "review_a", "kept": "review_r"},
                        {**other, "test_id": "review_b", "review_ref": "review/r2",
                         "source": "s2", "kept": "review_r"}]})
        items = self.host._carried_tests(self.refs())["tests"]  # type: ignore[index]
        self.assertEqual([(i["carry_id"], i["test_id"], i["finding"], i["review_ref"])
                          for i in items],
                         [("carry_1", "review_r", _FINDING, "review/r1"),
                          ("carry_2", "review_r", other, "review/r2")])
        self.assertEqual({i["test"]["test_id"] for i in items}, {"review_r"})

    def test_a_translation_error_over_the_contract_is_its_correction(self) -> None:
        """Found by the contract the record names, not by its key, which digests the
        specification the dispute was decided under."""
        self.contract("a_20261214_001", {**_STAMPED, "review_tests": [_REVIEW]})
        self.decide("k1", "a_20261214_001", "translation_error")
        (item,) = self.host._carried_tests(self.refs())["tests"]  # type: ignore[index]
        self.assertEqual(item["correction"], {"decision": "translation_error", "clause": "§3",
                                              "reason": "the sign is reversed"})
        # Written beside the base, and the record left as it was.
        self.assertTrue((self.root / self.refs().ir_ref / "carried_tests.yaml").is_file())
        record = self.root / "workspace/disputes" / _SAFE / "k1" / "decision.json"
        self.assertEqual(json.loads(record.read_text())["decision"], "translation_error")

    def test_a_translation_error_over_a_contract_the_previous_one_revises_counts(self) -> None:
        """Round 2 B1: another target's review published R2 over R1 after a dispute decided
        the test over R1; the previous contract is R2, and the correction still comes."""
        io = _CONTRACT["io_contract"]
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**io, "tests": [io["tests"][0]]}})
        self.contract("a_20261214_002", {**_STAMPED, "revision_of": "a_20261214_001",
                                         "review_tests": [_REVIEW]})
        self.contract("a_20261214_003", {**_STAMPED, "revision_of": "a_20261214_002",
                                         "review_tests": []})
        self.decide("k1", "a_20261214_002", "translation_error")
        (item,) = self.host._carried_tests(self.refs())["tests"]  # type: ignore[index]
        self.assertEqual(item["correction"]["decision"], "translation_error")

    def carrying_base(self, kept: dict[str, Any] | None = None) -> None:
        """B2 (pass): a base that was handed `review_r` with a correction over the revoked
        revision 002 and kept it as `kept` (the test as handed when None)."""
        io = _CONTRACT["io_contract"]
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**io, "tests": [io["tests"][0]]}})
        self.contract("a_20261214_002", {**_STAMPED, "verification_status": "revoked",
                                         "revision_of": "a_20261214_001",
                                         "review_tests": [_REVIEW]})
        self.decide("k1", "a_20261214_002", "translation_error")
        b2 = self.refs("a_20261214_003")
        (handed,) = self.host._carried_tests(b2)["tests"]  # type: ignore[index]
        contract = json.loads(json.dumps(_CONTRACT))
        if kept is not None:
            contract["io_contract"]["predicates"][0].update(kept)
        ir_dir = self.root / b2.ir_ref
        (ir_dir / "spec.ir.yaml").write_text(yaml.safe_dump(contract))
        (ir_dir / "ir_meta.json").write_text(json.dumps({
            **_STAMPED, "carried_from": f"workspace/ir/{_SAFE}/a_20261214_002", "carried": [
                {**_REVIEW, "carry_id": "carry_1", "kept": "review_r",
                 "correction": handed["correction"]}]}))

    def test_a_correction_the_author_did_not_apply_is_handed_on(self) -> None:
        """Round 2 B2: the operator edits the spec after dispute_correction_not_applied, and
        the next base is derived from B2, which kept the test unchanged: the correction B2
        recorded on its `carried[]` entry is handed on (RUNBOOK's entry for that stop says
        so)."""
        self.carrying_base()
        (item,) = self.host._carried_tests(self.refs("a_20261214_004"))["tests"]  # type: ignore[index]
        self.assertEqual(item["correction"]["reason"], "the sign is reversed")

    def test_a_test_kept_under_another_name_still_holds_the_correction(self) -> None:
        """Round 3 V3: B2 kept `review_r` as `review_s`; the correction is found by the id
        the test was kept as."""
        self.carrying_base()
        b2 = self.root / self.refs("a_20261214_003").ir_ref
        text = (b2 / "spec.ir.yaml").read_text().replace("review_r", "review_s")
        (b2 / "spec.ir.yaml").write_text(text)
        meta = json.loads((b2 / "ir_meta.json").read_text())
        meta["carried"][0]["kept"] = "review_s"
        (b2 / "ir_meta.json").write_text(json.dumps(meta))
        (item,) = self.host._carried_tests(self.refs("a_20261214_004"))["tests"]  # type: ignore[index]
        self.assertEqual(item["test_id"], "review_s")
        self.assertIn("correction", item)

    def test_a_revision_over_a_carrying_base_hands_on_its_correction(self) -> None:
        """Round 3 V3: a review published R2 over B2 and added nothing; the previous
        contract is R2, whose test B2 carried, and B2's recorded correction still comes."""
        self.carrying_base()
        self.contract("a_20261214_004", {**_STAMPED, "revision_of": "a_20261214_003",
                                         "review_tests": []})
        (item,) = self.host._carried_tests(self.refs("a_20261214_005"))["tests"]  # type: ignore[index]
        self.assertEqual(item["correction"]["reason"], "the sign is reversed")

    def test_a_correction_the_author_applied_is_handed_on_too(self) -> None:
        """Round 4 Y1: B2 applied the correction; the next base is still handed it, or its
        author, shown the finding alone, would turn the test back to the finding's reading."""
        self.carrying_base({"expr": "final.S + 1"})
        (item,) = self.host._carried_tests(self.refs("a_20261214_004"))["tests"]  # type: ignore[index]
        self.assertEqual(item["correction"]["reason"], "the sign is reversed")

    def test_a_newer_decision_over_the_carrying_base_wins(self) -> None:
        """Round 5 Z1: B2 applied the correction, and a dispute over B2 decided the applied
        test a translation error again; the next base is handed the newer decision, the one
        about the test it holds, not the correction B2 recorded."""
        self.carrying_base({"expr": "final.S + 1"})
        path = self.root / "workspace/disputes" / _SAFE / "k2" / "decision.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"decision": "translation_error", "clause": "§3",
                                    "test_id": "review_r", "reason": "the offset is wrong",
                                    "ir_ref": f"workspace/ir/{_SAFE}/a_20261214_003"}))
        (item,) = self.host._carried_tests(self.refs("a_20261214_004"))["tests"]  # type: ignore[index]
        self.assertEqual(item["correction"]["reason"], "the offset is wrong")

    def test_a_correction_the_decider_reversed_is_not_handed_on(self) -> None:
        """Round 5 Z2: B2 kept the test as handed; the operator deleted the record and the
        decider, asked again over B2, decided the test correct. That decision stands for the
        next base too: the correction B2 recorded is not handed on."""
        self.carrying_base()
        self.decide("k2", "a_20261214_003", "test_correct")
        (item,) = self.host._carried_tests(self.refs("a_20261214_004"))["tests"]  # type: ignore[index]
        self.assertNotIn("correction", item)

    def test_no_correction_from_another_decision_contract_or_test(self) -> None:
        self.contract("a_20261214_001", {**_STAMPED, "review_tests": [_REVIEW]})
        self.decide("k1", "a_20261214_001", "test_correct")
        self.decide("k2", "a_20261214_000", "translation_error")
        self.decide("k3", "a_20261214_001", "translation_error", test_id="t1")
        (item,) = self.host._carried_tests(self.refs())["tests"]  # type: ignore[index]
        self.assertNotIn("correction", item)

    def test_a_contract_without_review_tests_carries_nothing(self) -> None:
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**_CONTRACT["io_contract"], "tests": [
                _CONTRACT["io_contract"]["tests"][0]]}})
        self.assertIsNone(self.host._carried_tests(self.refs()))
        # Nothing is carried, but the base still records the contract it replaces (stage D-2,
        # DN: a new base records its predecessor): no `carried[]`, and a seed file that carries
        # no test, which no leaf is seeded (`_carried_tests` answers None on it).
        self.assertEqual(self.host._carried_record(self.refs()),
                         {"carried_from": f"workspace/ir/{_SAFE}/a_20261214_001"})
        self.assertEqual(yaml.safe_load((self.root / self.refs().ir_ref
                                         / self.host.CARRIED_TESTS_NAME).read_text()),
                         {"carried_from": f"workspace/ir/{_SAFE}/a_20261214_001", "tests": []})
        self.assertIsNone(self.host._carried_tests(self.refs()))

    def test_the_predecessor_is_the_one_at_the_derivation_s_start(self) -> None:
        """Stage D-2 round 2 P-2: B0 certified with no review test; B1's derivation starts
        (`_carried_tests`, which the author's context asks first); a peer then publishes a
        revision R over B0, which is now the latest certified contract; B1's meta, written when
        it passes, still names B0. Recomputed at the meta write it would name R, whose tests B1
        does not hold."""
        self.contract("a_20261214_001", _STAMPED, {
            **_CONTRACT, "io_contract": {**_CONTRACT["io_contract"], "tests": [
                _CONTRACT["io_contract"]["tests"][0]]}})
        self.assertIsNone(self.host._carried_tests(self.refs()))
        self.contract("a_20261214_002", {**_STAMPED, "revision_of": "a_20261214_001",
                                         "review_tests": [_REVIEW]})
        self.assertEqual(self.host._previous_contract(self.refs()),
                         f"workspace/ir/{_SAFE}/a_20261214_002")
        self.assertEqual(self.host._carried_record(self.refs()),
                         {"carried_from": f"workspace/ir/{_SAFE}/a_20261214_001"})

    def test_the_node_s_first_contract_records_no_predecessor(self) -> None:
        self.assertIsNone(self.host._carried_tests(self.refs()))
        self.assertEqual(self.host._carried_record(self.refs()), {})


class CarriedRecordTests(_Workspace):
    def test_the_record_holds_each_test_s_finding_provenance_and_answer(self) -> None:
        self.contract("a_20261214_001", {**_STAMPED, "review_tests": [_REVIEW]})
        refs = self.refs()
        self.host._carried_tests(refs)
        (self.root / refs.ir_ref / workshop_tree.CARRIED_DOCUMENT_NAME).write_text(
            "carry_1: {kept: review_r2}\n")
        record = self.host._carried_record(refs)
        self.assertEqual(record, {"carried_from": f"workspace/ir/{_SAFE}/a_20261214_001",
                                  "carried": [
            {"carry_id": "carry_1", "test_id": "review_r", **_FINDING, "review_ref": "review/r1",
             "source": "s1", "kept": "review_r2"}]})
        # Written into the base's meta, the kept entry is the finding's record of `review_r2`.
        (self.root / refs.ir_ref / "ir_meta.json").write_text(json.dumps(record))
        self.assertEqual(self.host._review_finding(refs, refs.ir_ref, "review_r2"), _FINDING)
        self.assertIsNone(self.host._review_finding(refs, refs.ir_ref, "review_r"))


class CarriedAnswerCheckTests(unittest.TestCase):
    """`_validate_carried`, the part of `TestContract.static` that reads `carried.yaml`."""

    IR: ClassVar[dict[str, Any]] = {"io_contract": {"tests": [
        {"test_id": "review_r", "origin": "review"}, {"test_id": "t1"}]}}

    def check(self, answers: str | None, seed: str | None = "tests: [{carry_id: carry_1, test_id: review_c}]\n",
              ) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            ir_dir = Path(tmp)
            (ir_dir / "spec.ir.yaml").write_text(yaml.safe_dump(self.IR))
            if seed is not None:
                (ir_dir / "carried_tests.yaml").write_text(seed)
            if answers is not None:
                (ir_dir / "carried.yaml").write_text(answers)
            violations: list[str] = []
            _validate_carried(ir_dir, violations)
            return [v.replace(f"{tmp}/", "") for v in violations]

    def test_a_kept_or_retired_test_passes(self) -> None:
        self.assertEqual(self.check("carry_1: {kept: review_r}\n"), [])
        # Round 2 A2: a retired finding's test leaves the IR.
        self.IR = {"io_contract": {"tests": [{"test_id": "t1"}]}}
        self.assertEqual(self.check("carry_1: {retired: {clause: §3, change: removed}}\n"), [])

    def test_a_malformed_test_list_is_a_violation_not_a_crash(self) -> None:
        """Round 2 C6: a test_id that is a list or a mapping, or tests that are no list, is
        the author's malformed IR, which a repair turn fixes; it must not raise."""
        for tests in ([{"test_id": [1, 2], "origin": "review"}],
                      [{"test_id": {"a": 1}, "origin": "review"}], {"x": 1}, "t"):
            with self.subTest(tests=tests):
                self.IR = {"io_contract": {"tests": tests}}
                violations = self.check("carry_1: {kept: review_r}\n")
                self.assertTrue(any("which is no test of `origin: review`" in v
                                    for v in violations), violations)

    def test_no_seed_no_check(self) -> None:
        self.assertEqual(self.check("anything: 1\n", seed=None), [])
        self.assertEqual(self.check(None, seed="tests: []\n"), [])

    def test_each_check_names_what_it_refuses(self) -> None:
        cases = {
            "no answer file": (None, "carried.yaml: missing: carried_tests.yaml carries 1"),
            "not a mapping": ("[carry_1]\n", "must be a mapping"),
            "a carried test unanswered": ("{}\n", "carried finding 'carry_1' has no answer"),
            "a key not carried": ("carry_1: {kept: review_r}\nreview_x: {kept: review_r}\n",
                                  "'review_x' is not a carry_id carried_tests.yaml carries"),
            "both answers": ("carry_1: {kept: review_r, retired: {clause: a, change: b}}\n",
                             "must be EXACTLY one of"),
            "an unknown answer": ("carry_1: {moved: review_r}\n", "must be EXACTLY one of"),
            "kept as a test of tests.md": ("carry_1: {kept: t1}\n",
                                           "which is no test of `origin: review`"),
            "kept as no test": ("carry_1: {kept: review_nope}\n",
                                "which is no test of `origin: review`"),
            "a retirement without a change": ("carry_1: {retired: {clause: §3, change: ' '}}\n",
                                              "change"),
            "a retired test left in the IR": ("carry_1: {retired: {clause: §3, change: x}}\n",
                                              ("'review_r' with `origin: review`, which no "
                                               "answer keeps")),
            "a review test no answer keeps": ("carry_1: {retired: {clause: §3, change: x}}\n",
                                              "remove a retired test"),
            "a clause given as a list": ("carry_1: {retired: {clause: [§3, §4], change: x}}\n",
                                         "needs `clause` as one non-empty string"),
            "a retirement without a clause": ("carry_1: {retired: {change: removed}}\n",
                                              "clause"),
        }
        for name, (answers, words) in cases.items():
            with self.subTest(name):
                violations = self.check(answers)
                self.assertTrue(any(words in v for v in violations), violations)


class AssemblerTests(unittest.TestCase):
    def test_the_answer_rides_with_the_ir_only_when_written(self) -> None:
        """`workshop_tree` reads `carried.yaml` beside `spec.ir.yaml`; the host's IR document
        holds `carried` only when the author wrote it (W-5a)."""
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp)
            (snapshot / "spec.ir.yaml").write_text("case: {}\n")
            doc = workshop_tree._assemble_ir(snapshot)
            assert isinstance(doc, dict)
            self.assertNotIn("carried", doc)
            (snapshot / "carried.yaml").write_text("review_c: {kept: review_r}\n")
            doc = workshop_tree._assemble_ir(snapshot)
            assert isinstance(doc, dict)
            self.assertEqual(doc["carried"], {"review_c": {"kept": "review_r"}})


if __name__ == "__main__":
    unittest.main()

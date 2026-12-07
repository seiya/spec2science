"""`tools/self_test.py` (issue #788 §1) on its own: what `parse_dev_cases` refuses — each
through the checker that refuses it — and how `run_ir` adds development cases to an IR. The
operation that runs them is `test_workshop_tree.WrapperSelfTestTests`'."""
from __future__ import annotations

import copy
import unittest

import yaml

from tools import self_test
from tools.tests.test_workshop_tree import _dev_cases, _self_test_ir


def _variant(change) -> str:
    doc = yaml.safe_load(_dev_cases())
    change(doc)
    return yaml.safe_dump(doc, sort_keys=False)


def _retarget(doc: dict, cases: list[str]) -> None:
    for entry in (*doc["tests"], *doc["predicates"]):
        entry["target_cases"] = list(cases)


class ParseDevCasesTests(unittest.TestCase):
    def parse(self, text: str, ir: dict | None = None):
        return self_test.parse_dev_cases(text, _self_test_ir() if ir is None else ir,
                                         spec_kind="problem")

    def test_the_fixture_s_development_cases_are_accepted(self) -> None:
        dev = self.parse(_dev_cases())
        self.assertIsInstance(dev, self_test.DevCases, dev)
        self.assertEqual(dev.case_ids, ["d0"])
        self.assertEqual(dev.drive_as, {"d0": "m0"})

    def test_each_refusal_names_what_it_refuses(self) -> None:
        def public_id(d):
            d["cases"][0]["case_id"] = "m0"
            _retarget(d, ["m0"])

        def test_id_clash(d):
            for entry in (*d["tests"], *d["predicates"]):
                entry["test_id"] = "t_u"

        probes = {
            "duplicate case_id": public_id,
            "unknown case_id ('m0')": lambda d: _retarget(d, ["m0"]),
            "io_contract.tests must be a non-empty list":
                lambda d: d.update(tests=[], predicates=[]),
            "are public tests'": test_id_clash,
            "expected_outcome must be one of":
                lambda d: d["tests"][0].update(expected_outcome="maybe"),
            "op must be one of": lambda d: d["predicates"][0].update(op="~"),
            "(e) drive.loop.n_step (inputs.n_step): in case 'd0': inputs.n_step is str":
                lambda d: d["cases"][0]["inputs"].update(n_step="many"),
            "no predicate (one that is not cross-target) judges ['extra_q']":
                lambda d: d["tests"][0]["quantities"].append("extra_q"),
            "must be a mapping of ['cases', 'predicates', 'tests']":
                lambda d: d.update(test=d.pop("tests")),
            "cases, tests and predicates must each be a list":
                lambda d: d.update(cases={c["case_id"]: c for c in d["cases"]}),
            "drive_as must name a public case":
                lambda d: d["cases"][0].update(drive_as="m0_cont"),
        }
        for needle, change in probes.items():
            with self.subTest(needle=needle):
                findings = self.parse(_variant(change))
                self.assertIsInstance(findings, list, needle)
                self.assertTrue(any(needle in f for f in findings), findings)

    def test_a_development_continuation_is_refused_even_well_formed(self) -> None:
        """A continuation of a development case that gate (p) accepts — no initial state, its
        base's inputs, a restart test — is still refused: the development cases run in one
        first pass, which writes no case file for a continuation."""
        from tools import primary_evidence as pe

        def add_continuation(d):
            base = d["cases"][0]
            d["cases"].append({**{k: copy.deepcopy(v) for k, v in base.items()
                                  if k not in ("case_id", "initial_state")},
                               "case_id": "d0_cont", "restart": {"from": "d0", "step": 2}})
            d["tests"].append({"test_id": "d_restart", "expected_outcome": "pass",
                               "target_cases": ["d0", "d0_cont"],
                               "quantities": ["restart.u", "restart.w", "run.n_step"]})
            d["predicates"] += [
                *({"test_id": "d_restart", "quantity": f"restart.{v}",
                   "target_cases": ["d0", "d0_cont"], "case": "d0_cont",
                   "expr": pe.restart_judgment_expr(v, "d0"), "op": "le", "value": 0.0}
                  for v in ("u", "w")),
                {"test_id": "d_restart", "quantity": "run.n_step",
                 "target_cases": ["d0", "d0_cont"], "expr": "final.step - inputs.n_step",
                 "op": "eq", "value": 0, "per_case": True}]

        findings = self.parse(_variant(add_continuation))
        self.assertEqual(findings, [("dev_cases.yaml: cases[1] (d0_cont): a development case "
                                     "is no continuation case (the development cases run in "
                                     "the first pass only)")])

    def test_a_list_form_drive_needs_drive_as_and_the_scalar_form_does_not(self) -> None:
        def drop(d):
            del d["cases"][0]["drive_as"]

        findings = self.parse(_variant(drop), _self_test_ir(list_form=True))
        self.assertIsInstance(findings, list)
        self.assertTrue(any("drive_as" in f for f in findings), findings)
        dev = self.parse(_variant(drop))
        self.assertIsInstance(dev, self_test.DevCases, dev)
        self.assertEqual(dev.drive_as, {})


class RunIrTests(unittest.TestCase):
    def test_a_development_case_joins_the_list_entry_drive_as_names_alone(self) -> None:
        ir = _self_test_ir(list_form=True)
        first = ir["drive"]["step"][0]
        second = {**copy.deepcopy(first), "cases": ["m1"]}
        ir["drive"]["step"].append(second)
        dev = self_test.DevCases([{"case_id": "d0"}, {"case_id": "d1"}],
                                 {"d0": "m1", "d1": "m0"}, [], [])
        out = self_test.run_ir(ir, dev)
        self.assertEqual([e["cases"] for e in out["drive"]["step"]],
                         [["m0", "m0_cont", "d1"], ["m1", "d0"]])
        # The public IR is not edited.
        self.assertEqual([e["cases"] for e in ir["drive"]["step"]], [["m0", "m0_cont"], ["m1"]])


if __name__ == "__main__":
    unittest.main()

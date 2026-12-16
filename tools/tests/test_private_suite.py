"""`tools/private_suite.py` (issue #788 §2 PR-1): what `load` and `check` refuse, the run IR
a candidate is scored with (no reference value reaches it, nor any case input file derived
from it), the judging IR (a predicate reads a reference value there), and `suite_digest`."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
import yaml

from tools import primary_evidence as pe
from tools import private_suite as ps
from tools import self_test
from tools.tests.test_primary_evidence import _BENCH_DIR, _RunDir, _case, _field, _ir
from tools.tests.yaml_fixtures import load_yaml_fixture

LANG = "lang_a"
#: Values no fixture input holds, so finding one in a serialized IR or a case file is a leak.
SECRET = [7.0001234567, -3.0007654321, 11.000246813, 0.0009753197, 5.0003141593]


def _flux_ir() -> dict:
    return load_yaml_fixture(_BENCH_DIR / "dynamics_advdiff_flux_1d_upwind_center2.yaml")


def _pred(test: str, quantity: str, case: str, expr: str, op: str, value: float) -> dict:
    return {"test_id": test, "quantity": quantity, "target_cases": [case], "per_case": True,
            "expr": expr, "op": op, "value": value}


def _rk4_ir() -> dict:
    return load_yaml_fixture(_BENCH_DIR / "dynamics_shallow_water_time_update_2d_rk4.yaml")


def _rk4_suite() -> dict:
    """A negative-`dt` refusal case of rk4, judged by an xfail guard test."""
    by_id = {c["case_id"]: c for c in _rk4_ir()["case"]["test_case_set"]}
    return {
        "cases": [{**copy.deepcopy(by_id["l0_invalid_dt_negative"]), "case_id": "p_neg"}],
        "tests": [{"test_id": "p_neg_xfail", "expected_outcome": "xfail",
                   "target_cases": ["p_neg"], "quantities": ["guard_pass"]}],
        "predicates": [_pred("p_neg_xfail", "guard_pass", "p_neg", "final.guard_pass",
                             "eq", 0)],
        "controls": {LANG: [{"id": "correct", "sources": ["c.txt"]}]},
    }


def _flux_suite() -> dict:
    """The prior trial's flux suite in miniature: the face-formula case judged against
    reference arrays, and two refusal cases (no ghost cell, a zero `dt`) only xfail tests
    target."""
    by_id = {c["case_id"]: c for c in _flux_ir()["case"]["test_case_set"]}
    face = copy.deepcopy(by_id["l0_face_formula"])
    expected = face["inputs"].pop("expected")
    face["case_id"] = "p_face"
    no_ghost = {**copy.deepcopy(by_id["l0_invalid_ng"]), "case_id": "p_no_ghost"}
    zero_dt = {**copy.deepcopy(by_id["l0_invalid_dt_zero"]), "case_id": "p_zero_dt"}
    return {
        "cases": [face, no_ghost, zero_dt],
        "tests": [
            {"test_id": "p_face_pass", "expected_outcome": "pass", "target_cases": ["p_face"],
             "quantities": ["guard_pass", "adv", "dif"]},
            {"test_id": "p_no_ghost_xfail", "expected_outcome": "xfail",
             "target_cases": ["p_no_ghost"], "quantities": ["guard_pass"]},
            {"test_id": "p_zero_dt_xfail", "expected_outcome": "xfail",
             "target_cases": ["p_zero_dt"], "quantities": ["guard_pass"]}],
        "predicates": [
            _pred("p_face_pass", "guard_pass", "p_face", "final.guard_pass", "eq", 1),
            _pred("p_face_pass", "adv", "p_face",
                  "maxabs(final.flux_adv - inputs.ref.flux_adv)", "le", 1e-12),
            _pred("p_face_pass", "dif", "p_face",
                  "maxabs(final.flux_dif - inputs.ref.flux_dif)", "le", 1e-12),
            _pred("p_no_ghost_xfail", "guard_pass", "p_no_ghost", "final.guard_pass", "eq", 0),
            _pred("p_zero_dt_xfail", "guard_pass", "p_zero_dt", "final.guard_pass", "eq", 0)],
        "reference": {"p_face": {"ref": expected}},
        "controls": {LANG: [{"id": "correct", "sources": ["src/correct.txt"]},
                            {"id": "no_guard", "sources": ["src/no_guard.txt"],
                             "fails": ["p_no_ghost_xfail"]}]},
    }


#: The no-drive fixture's (`test_primary_evidence._ir`) private case: every numeric input of
#: such an IR is written to the case file (`_infrastructure_payload`), so a reference value
#: there would reach the candidate.
_HMAX = _pred("p_h", "h_err", "p0", "maxabs(final.h - inputs.h_ref)", "le", 1e-12)


def _plain_suite() -> dict:
    return {"cases": [_case("p0")],
            "tests": [{"test_id": "p_h", "expected_outcome": "pass", "target_cases": ["p0"],
                       "quantities": ["h_err"]}],
            "predicates": [_HMAX],
            "reference": {"p0": {"h_ref": _field(3).tolist()}},
            "controls": {LANG: [{"id": "correct", "sources": ["c.txt"]}]}}


class _SuiteDir(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = Path(self._td.name)
        self.spec_ref = "spec/component/x"
        self.dir = self.root / self.spec_ref / ps.SUITE_DIR

    def write(self, doc: dict | str, sources: tuple[str, ...] = (
            "src/correct.txt", "src/no_guard.txt", "c.txt")) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        for source in sources:
            (self.dir / source).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / source).write_text(f"{source}\n")
        text = doc if isinstance(doc, str) else yaml.safe_dump(doc, sort_keys=False)
        (self.dir / ps.SUITE_FILE).write_text(text)

    def load(self) -> ps.Suite:
        return ps.load(self.root, self.spec_ref, LANG)


class DeclaredTests(_SuiteDir):
    def test_the_directory_s_existence_alone_declares_a_suite(self) -> None:
        spec = self.root / self.spec_ref
        spec.mkdir(parents=True)
        self.assertFalse(ps.declared(spec))
        (spec / ps.SUITE_DIR).symlink_to(self.root / "missing")   # dangling
        self.assertTrue(ps.declared(spec))
        with self.assertRaises(ps.PrivateSuiteError):
            self.load()
        (spec / ps.SUITE_DIR).unlink()
        (spec / ps.SUITE_DIR).mkdir()                              # empty
        self.assertTrue(ps.declared(spec))
        with self.assertRaises(ps.PrivateSuiteError) as cm:
            self.load()
        self.assertIn("cannot be read", str(cm.exception))


class LoadTests(_SuiteDir):
    def test_the_flux_suite_loads_with_the_correct_control_first(self) -> None:
        doc = _flux_suite()
        doc["controls"][LANG].reverse()
        self.write(doc)
        suite = self.load()
        self.assertEqual([c.control_id for c in suite.controls], ["correct", "no_guard"])
        self.assertEqual(suite.controls[1].fails, ("p_no_ghost_xfail",))
        self.assertEqual(suite.digest, ps.suite_digest(self.dir))
        self.assertEqual(set(suite.reference), {"p_face"})

    def test_each_refusal_names_what_it_refuses(self) -> None:
        def control(d, **over):
            d["controls"][LANG][1].update(over)

        probes = {
            "must be a mapping of": lambda d: d.update(extra=1),
            "cases, tests and predicates must each be a list":
                lambda d: d.update(tests={"a": 1}),
            "declares no control for language 'lang_a'":
                lambda d: d.update(controls={"lang_b": d["controls"][LANG]}),
            "must be a mapping of language": lambda d: d.update(controls=[1]),
            "must be a mapping with id, sources":
                lambda d: control(d, source=["x"]),
            "id must match": lambda d: control(d, id="No-Guard"),
            "are not distinct": lambda d: control(d, id="correct"),
            "(the correct one), got ['correct', 'no_guard']":
                lambda d: control(d, fails=[]),
            "(the correct one), got []":
                lambda d: d["controls"][LANG][0].update(fails=["p_face_pass"]),
            "declares no control for language 'lang_a' (declared: ['lang_a'])":
                lambda d: d["controls"].update({LANG: []}),
            "which are no test of the suite": lambda d: control(d, fails=["l0_invalid_ng_xfail"]),
            "sources must be a list of non-empty strings with at least one entry":
                lambda d: control(d, sources=[]),
            "strings with at least one entry, got [1]":
                lambda d: control(d, sources=[1]),
            "reference must be a mapping of case_id -> a mapping":
                lambda d: d["reference"].update(p_face=[1.0]),
            "(declared: ['7', 'lang_b'])":
                lambda d: d.update(controls={"lang_b": [], 7: []}),
            "'src/missing.txt' is not a file in the suite directory": lambda d: control(
                d, sources=["src/missing.txt"]),
            "'../verification/src/correct.txt' must be a path relative to the suite directory, "
            "with no '..'": lambda d: control(d, sources=["../verification/src/correct.txt"]),
            "'/etc/hostname' must be a path relative": lambda d: control(
                d, sources=["/etc/hostname"]),
            "reference must be a mapping of case_id": lambda d: d.update(reference=[1]),
            "the names ['not-a-name'] are not identifiers":
                lambda d: d["reference"]["p_face"].update({"not-a-name": 1.0}),
            "drivers must be a mapping of language -> a path":
                lambda d: d.update(drivers=["c.txt"]),
            # A path that is not a string (or is empty) is the same finding, not a TypeError
            # escaping `load` to the operator as a traceback (round 1).
            "drivers must be a mapping of language ":
                lambda d: d.update(drivers={LANG: 3}),
            "drivers must be a mapping of language":
                lambda d: d.update(drivers={LANG: ""}),
            "drivers.lang_a: 'missing.txt' is not a file in the suite directory":
                lambda d: d.update(drivers={LANG: "missing.txt"}),
            "drivers.lang_a: '../x' must be a path relative":
                lambda d: d.update(drivers={LANG: "../x"}),
        }
        for needle, change in probes.items():
            with self.subTest(needle=needle):
                doc = _flux_suite()
                change(doc)
                self.write(doc)
                with self.assertRaises(ps.PrivateSuiteError) as cm:
                    self.load()
                self.assertTrue(any(needle in f for f in cm.exception.findings),
                                cm.exception.findings)

    def test_a_source_under_a_directory_link_is_refused_and_a_file_link_is_hashed(self) -> None:
        """The digest walks no directory link (a loop would never end), so a source under
        one is refused: an edit of it would not move the digest. A file link is hashed by
        what it reads."""
        doc = _flux_suite()
        self.write(doc)
        elsewhere = self.root / "elsewhere"
        (self.dir / "src").rename(elsewhere)
        (self.dir / "src").symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaises(ps.PrivateSuiteError) as cm:
            self.load()
        self.assertIn("'src/correct.txt' lies under a directory link", str(cm.exception))
        (self.dir / "src").unlink()
        (self.dir / "src").mkdir()
        (self.dir / "src" / "correct.txt").write_text("c\n")
        (self.dir / "src" / "no_guard.txt").symlink_to(elsewhere / "no_guard.txt")
        suite = self.load()
        (elsewhere / "no_guard.txt").write_text("edited\n")
        self.assertNotEqual(ps.suite_digest(self.dir), suite.digest)

    def test_a_directory_link_loop_does_not_hang_the_digest(self) -> None:
        self.write(_flux_suite())
        (self.dir / "loop_a").symlink_to(self.dir, target_is_directory=True)
        (self.dir / "loop_b").symlink_to(self.dir, target_is_directory=True)
        # In a child process, so a walk that follows the links is a red row, not a hang.
        import multiprocessing
        child = multiprocessing.get_context("fork").Process(
            target=ps.suite_digest, args=(self.dir,))
        child.start()
        child.join(20)
        ended = not child.is_alive()
        if not ended:
            child.kill()
            child.join()
        self.assertTrue(ended, "suite_digest did not end within 20 s on a link loop")
        self.assertEqual(child.exitcode, 0)
        self.assertEqual(len(ps.suite_digest(self.dir)), 64)
        self.assertEqual(self.load().controls[0].control_id, "correct")

    def test_the_driver_of_the_target_s_language_is_read_and_another_s_is_not(self) -> None:
        doc = _flux_suite()
        doc["drivers"] = {LANG: "c.txt", "lang_b": "missing.txt"}
        self.write(doc)
        self.assertEqual(self.load().driver, "c.txt")
        doc["drivers"] = {"lang_b": "c.txt"}
        self.write(doc)
        self.assertIsNone(self.load().driver)
        del doc["drivers"]
        self.write(doc)
        self.assertIsNone(self.load().driver)

    def test_an_empty_reference_of_a_case_loads(self) -> None:
        """Nothing downstream needs a case's reference mapping to hold a name."""
        doc = _flux_suite()
        doc["reference"]["p_no_ghost"] = {}
        self.write(doc)
        self.assertEqual(self.load().reference["p_no_ghost"], {})

    def test_unparsable_yaml_is_refused(self) -> None:
        self.write("cases: [\n")
        with self.assertRaises(ps.PrivateSuiteError) as cm:
            self.load()
        self.assertIn("cannot be read", str(cm.exception))


class CheckTests(_SuiteDir):
    def check(self, doc: dict, ir: dict | None = None,
              kind: str = "component") -> ps.PrivateCases:
        self.write(doc)
        return ps.check(self.load(), _flux_ir() if ir is None else ir, spec_kind=kind,
                        leaf_runner=False)

    def test_the_flux_suite_checks_and_its_refusal_cases_evaluate(self) -> None:
        """The prior trial's two refusal cases (no ghost cell, a zero `dt`) pass the host's
        input evaluation on the run IR, so the suite can judge the guard on them."""
        private = self.check(_flux_suite())
        run = ps.private_run_ir(_flux_ir(), private)
        payloads = pe.evaluate_case_inputs(run)
        self.assertEqual(payloads["p_no_ghost"]["inputs.ng"], 0)
        self.assertEqual(payloads["p_zero_dt"]["inputs.time.dt"], 0.0)

    def test_a_negative_dt_is_spared_only_on_a_case_only_xfail_tests_target(self) -> None:
        """On rk4 the host refuses a negative `dt` unless only `xfail` tests target the case
        (`_xfail_only_cases`): the suite's own tests decide that for a suite case."""
        doc = _rk4_suite()
        private = self.check(doc, _rk4_ir())
        self.assertEqual(private.cases.case_ids, ["p_neg"])
        doc["tests"][0]["expected_outcome"] = "pass"
        with self.assertRaises(ps.PrivateSuiteError) as cm:
            self.check(doc, _rk4_ir())
        self.assertTrue(any("p_neg" in f and "dt" in f for f in cm.exception.findings),
                        cm.exception.findings)

    def test_each_refusal_names_what_it_refuses(self) -> None:
        def clash_case(d):
            d["cases"][0]["case_id"] = "l0_face_formula"
            d["reference"] = {"l0_face_formula": d["reference"]["p_face"]}
            for entry in (*d["tests"][:1], *d["predicates"][:3]):
                entry["target_cases"] = ["l0_face_formula"]

        def clash_test(d):
            for entry in (*d["tests"][:1], *d["predicates"][:3]):
                entry["test_id"] = "l0_face_formula_flux_pass"
            d["controls"][LANG][1]["fails"] = ["l0_face_formula_flux_pass"]

        probes = {
            "'p_missing' is no case of the suite":
                lambda d: d["reference"].update(p_missing={"r": 1.0}),
            "the names ['dx'] are inputs of the case":
                lambda d: d["reference"]["p_face"].update(dx=1.0),
            "inputs.ref.flux_adv is a list holding something other than numbers":
                lambda d: d["reference"]["p_face"]["ref"].update(flux_adv=["a"]),
            "inputs.ref.note is str": lambda d: d["reference"]["p_face"]["ref"].update(note="x"),
            "duplicate case_id": clash_case,
            "are public tests'; a private test needs an id of its own": clash_test,
            "unknown case_id ('l0_face_formula')":
                lambda d: d["tests"][0].update(target_cases=["l0_face_formula"]),
            "predicates[1] reads comparand.*": lambda d: d["predicates"].insert(1, _pred(
                "p_face_pass", "cross_target_state_agreement", "p_face",
                "maxabs(final.flux_adv - comparand.final.flux_adv)", "le", 1e-12)),
            "predicates[2] reads comparand.*": lambda d: d["predicates"].insert(2, {
                **_pred("p_face_pass", "cross_target_state_agreement", "p_face",
                        "maxabs(final.flux_adv - c)", "le", 1e-12),
                "bind": {"c": "comparand.final.flux_adv"}}),
            "inputs.nope": lambda d: d["predicates"][1].update(
                expr="maxabs(final.flux_adv - inputs.nope)"),
            "cases[0] (p_face): a private case is no continuation case (the private cases":
                lambda d: d["cases"][0].update(restart={"from": "l0_face_formula", "step": 1}),
            # Issue #816 W-3: the ids a source review adds to the contract are reserved.
            "cases 'review_face': the prefix `review_` is reserved":
                lambda d: d["cases"][0].update(case_id="review_face"),
            "tests 'review_face_pass': the prefix `review_` is reserved":
                lambda d: d["tests"][0].update(test_id="review_face_pass"),
        }
        for needle, change in probes.items():
            with self.subTest(needle=needle):
                doc = _flux_suite()
                change(doc)
                with self.assertRaises(ps.PrivateSuiteError) as cm:
                    self.check(doc)
                self.assertTrue(any(needle in f for f in cm.exception.findings),
                                cm.exception.findings)
                # A finding of the shared check names the suite's file, not dev_cases.yaml.
                found = [f for f in cm.exception.findings if needle in f]
                self.assertTrue(found[0].startswith(("verification/suite.yaml: ",
                                                     "suite.yaml: ")), found)
                self.assertNotIn("dev_cases.yaml", " ".join(cm.exception.findings))

    def test_an_undriven_case_input_that_does_not_evaluate_is_refused(self) -> None:
        doc = _plain_suite()
        doc["cases"][0]["inputs"]["bad"] = float("inf")
        with self.assertRaises(ps.PrivateSuiteError) as cm:
            self.check(doc, _ir([]), kind="infrastructure")
        self.assertTrue(any(f.startswith("verification/suite.yaml: the case inputs do not "
                                         "evaluate") and "inputs.bad" in f
                            for f in cm.exception.findings), cm.exception.findings)

    def test_a_predicate_reads_an_input_of_the_case_beside_its_reference(self) -> None:
        """The reference is merged into the case's inputs for the predicate check, not put in
        their place."""
        doc = _flux_suite()
        doc["predicates"][1]["expr"] = (
            "maxabs(final.flux_adv - inputs.ref.flux_adv) / inputs.dx")
        self.assertEqual(self.check(doc).cases.case_ids, ["p_face", "p_no_ghost", "p_zero_dt"])

    def test_a_predicate_reads_a_reference_value_only_through_the_judging_inputs(self) -> None:
        """The same suite without the reference in the predicates' view of the cases is
        refused: the run IR's cases do not hold it, and it is the judging inputs that do."""
        suite = _flux_suite()
        findings = self_test.check_case_subset(
            suite["cases"], suite["tests"], suite["predicates"], _flux_ir(),
            spec_kind="component", name="x")
        self.assertIsInstance(findings, list)
        self.assertTrue(any("inputs.ref.flux_adv" in f for f in findings), findings)

    def assert_no_leak(self, ir: dict, private: ps.PrivateCases, secret: list[float]) -> None:
        run = ps.private_run_ir(ir, private)
        texts = [yaml.safe_dump(run), json.dumps(run)]
        with tempfile.TemporaryDirectory() as td:
            for path in pe.write_case_inputs(run, Path(td)):
                texts.append(path.read_text())
        for value in secret:
            for text in texts:
                self.assertNotIn(repr(value)[:10], text)
        for case in run["case"]["test_case_set"]:
            names = set((case.get("inputs") or {}))
            self.assertFalse(names & set(private.reference.get(case["case_id"], {})), case)

    def test_no_reference_value_reaches_the_run_ir_or_a_case_file_on_a_driven_ir(self) -> None:
        doc = _flux_suite()
        doc["reference"]["p_face"]["ref"] = {"flux_adv": SECRET, "flux_dif": SECRET[::-1]}
        private = self.check(doc)
        self.assert_no_leak(_flux_ir(), private, SECRET)
        judging = ps.private_judging_ir(ps.private_run_ir(_flux_ir(), private), private)
        face = next(c for c in judging["case"]["test_case_set"] if c["case_id"] == "p_face")
        self.assertEqual(face["inputs"]["ref"]["flux_adv"], SECRET)
        # Merged beside the case's own inputs, not in their place.
        run_face = next(c for c in ps.private_run_ir(_flux_ir(), private)["case"]["test_case_set"]
                        if c["case_id"] == "p_face")
        self.assertEqual({k: v for k, v in face["inputs"].items() if k != "ref"},
                         run_face["inputs"])

    def test_no_reference_value_reaches_the_run_ir_or_a_case_file_on_an_undriven_ir(self) -> None:
        public = _ir([])
        doc = _plain_suite()
        doc["reference"]["p0"]["h_ref"] = [SECRET[:4]] * 8
        doc["reference"]["p0"]["h_scale"] = SECRET[4]
        private = self.check(doc, public, kind="infrastructure")
        self.assert_no_leak(public, private, SECRET)
        # The control: the value placed in the case's inputs does reach the case file.
        exposed = copy.deepcopy(ps.private_run_ir(public, private))
        exposed["case"]["test_case_set"][-1]["inputs"]["h_scale"] = SECRET[4]
        with tempfile.TemporaryDirectory() as td:
            text = (pe.write_case_inputs(exposed, Path(td))[-1]).read_text()
        self.assertIn(repr(SECRET[4])[:10], text)

    def test_the_judging_ir_judges_the_suite_s_tests_with_the_reference(self) -> None:
        public = _ir([])
        private = self.check(_plain_suite(), public, kind="infrastructure")
        run = ps.private_run_ir(public, private)
        judging = ps.private_judging_ir(run, private)
        self.assertEqual([t["test_id"] for t in judging["io_contract"]["tests"]], ["p_h"])
        expected = np.asarray(_plain_suite()["reference"]["p0"]["h_ref"])
        for final, status in ((expected, "pass"), (expected + 1e-6, "fail")):
            with self.subTest(status=status):
                rd = _RunDir()
                self.addCleanup(rd.cleanup)
                rd.write_state("p0", expected, final)
                rows, why = self_test.evaluate(judging, rd.root, "json", "private")
                self.assertIsNone(why)
                self.assertEqual([(r["test_id"], r["status"]) for r in rows], [("p_h", status)])
        # The run IR's own view of the case has no reference: the predicate cannot evaluate.
        rd = _RunDir()
        self.addCleanup(rd.cleanup)
        rd.write_state("p0", expected, expected)
        rows, why = self_test.evaluate(self_test.dev_judging_ir(run, private.cases), rd.root,
                                       "json", "private")
        self.assertTrue(why is not None or rows[0]["status"] != "pass", (rows, why))


class DriverTests(_SuiteDir):
    """A suite declares a driver exactly on a node whose runner the leaf writes (`check`), and
    the driver replaces the text of the bundle's runner (`driven`)."""

    def suite(self, *, driver: bool) -> ps.Suite:
        doc = _flux_suite()
        if driver:
            doc["drivers"] = {LANG: "c.txt"}
        self.write(doc)
        return self.load()

    def test_a_driver_is_declared_exactly_where_the_leaf_writes_the_runner(self) -> None:
        for leaf_runner, driver, needle in (
                (True, False, "drivers.lang_a is not declared, and this node's runner is the "
                              "leaf's"),
                (False, True, "drivers.lang_a is declared, and this node's runner is rendered "
                              "by the host")):
            with self.subTest(leaf_runner=leaf_runner):
                with self.assertRaises(ps.PrivateSuiteError) as cm:
                    ps.check(self.suite(driver=driver), _flux_ir(), spec_kind="component",
                             leaf_runner=leaf_runner)
                self.assertTrue(any(needle in f for f in cm.exception.findings),
                                cm.exception.findings)
        for leaf_runner in (True, False):
            with self.subTest(leaf_runner=leaf_runner, matched=True):
                ps.check(self.suite(driver=leaf_runner), _flux_ir(), spec_kind="component",
                         leaf_runner=leaf_runner)

    def test_the_driver_replaces_the_runner_s_text_and_nothing_else(self) -> None:
        doc = {"bundle_schema_version": "2.0.0", "files": [
            {"logical_path": "m.f", "role": "model", "content": "model"},
            {"logical_path": "r.f", "role": "runner", "content": "the leaf's runner"}]}
        driven = ps.driven(self.suite(driver=True), doc)
        self.assertEqual([(f["logical_path"], f["role"], f["content"]) for f in driven["files"]],
                         [("m.f", "model", "model"), ("r.f", "runner", "c.txt\n")])
        self.assertEqual(doc["files"][1]["content"], "the leaf's runner")
        self.assertEqual(driven["bundle_schema_version"], "2.0.0")
        self.assertEqual(ps.driven(self.suite(driver=False), doc), doc)

    def test_a_bundle_without_one_runner_is_not_driven(self) -> None:
        suite = self.suite(driver=True)
        model = {"logical_path": "m.f", "role": "model", "content": "model"}
        runner = {"logical_path": "r.f", "role": "runner", "content": "r"}
        for files, count in (([model], 0), ([model, runner, {**runner, "logical_path": "s.f"}],
                                            2)):
            with self.subTest(count=count):
                self.assertEqual(ps.driven(suite, {"files": files}),
                                 f"the bundle holds {count} files of role 'runner'; the "
                                 f"suite's driver replaces exactly one")

    def test_a_driver_that_does_not_decode_is_not_driven(self) -> None:
        suite = self.suite(driver=True)
        (self.dir / "c.txt").write_bytes(b"\xff\xfe")
        why = ps.driven(suite, {"files": [{"logical_path": "r.f", "role": "runner",
                                           "content": "r"}]})
        self.assertIn("the driver 'c.txt' does not read (UnicodeDecodeError", why)


class SampleSuitesTests(unittest.TestCase):
    """The suites the sample Project declares (#788 §2 PR-4) load for every language their
    controls name. Checking them needs the certified IR, which is the operator's workspace;
    their calibration on the real toolchain is the PR's record."""

    def test_each_sample_suite_loads(self) -> None:
        from tools.tests.target_fixtures import SAMPLE_ROOT
        found = sorted(p.parent.relative_to(SAMPLE_ROOT).as_posix()
                       for p in (SAMPLE_ROOT / "spec").rglob(ps.SUITE_DIR) if p.is_dir())
        self.assertEqual([f.rsplit("/", 1)[1] for f in found], [
            "dynamics_advdiff_flux_1d_upwind_center2",
            "dynamics_shallow_water_source_2d_coriolis", "harness_fortran_cpu"])
        for spec_ref in found:
            languages = yaml.safe_load(
                (SAMPLE_ROOT / spec_ref / ps.SUITE_DIR / ps.SUITE_FILE).read_text())["controls"]
            for language in languages:
                with self.subTest(spec_ref=spec_ref, language=language):
                    suite = ps.load(SAMPLE_ROOT, spec_ref, language)
                    self.assertEqual(suite.driver is not None,
                                     spec_ref.startswith("spec/infrastructure/"))
                    if suite.driver is None:
                        # A TestContract may write a drive-bearing node's `drive.step` as a list,
                        # and `check_case_subset` then refuses a case with no `drive_as`.
                        self.assertTrue(all(c.get("drive_as") for c in suite.cases),
                                        spec_ref)


class JudgingPublicRefusalTests(unittest.TestCase):
    """The judging IR drops the public cases with the public tests: kept, a public
    negative-`dt` case of shallow_water2d_rotating would lose the xfail tests that spare it,
    and a suite predicate reading `derived.*` (evaluated for every case of the IR at once)
    would be structural on a correct run."""

    def test_a_derived_read_is_judged_on_an_ir_with_a_public_refusal_case(self) -> None:
        ir = load_yaml_fixture(_BENCH_DIR / "shallow_water2d_rotating.yaml")
        base = next(c for c in ir["case"]["test_case_set"]
                    if not pe.is_continuation(c) and "dtneg" not in c["case_id"])
        self.assertTrue(any("dtneg" in c["case_id"] for c in ir["case"]["test_case_set"]))
        dev = self_test.DevCases(
            [{**copy.deepcopy(base), "case_id": "pv0"}], {},
            [{"test_id": "pv_t", "expected_outcome": "pass", "target_cases": ["pv0"],
              "quantities": ["dtq", "hq"]}],
            [_pred("pv_t", "dtq", "pv0", "derived.dt", "gt", 0),
             _pred("pv_t", "hq", "pv0", "maxabs(final.h - initial.h)", "le", 0)])
        private = ps.PrivateCases(dev, {})
        run = ps.private_run_ir(ir, private)
        judging = ps.private_judging_ir(run, private)
        self.assertEqual([c["case_id"] for c in judging["case"]["test_case_set"]], ["pv0"])
        payload = pe.evaluate_case_inputs(run)["pv0"]
        state = {v: payload.get(v, 0.0) for v in pe.schema_variables(pe.snapshot_schema(run))}
        with tempfile.TemporaryDirectory() as td:
            snaps = Path(td) / "raw" / "state_snapshots"
            (snaps / "initial").mkdir(parents=True)
            (snaps / "initial" / "pv0.json").write_text(json.dumps({**state, "t": 0.0, "step": 0}))
            (snaps / "pv0.json").write_text(json.dumps({**state, "t": 0.1, "step": 1}))
            rows, why = self_test.evaluate(judging, Path(td), "json", "private")
            self.assertIsNone(why)
            self.assertEqual([(r["test_id"], r["status"]) for r in rows], [("pv_t", "pass")])
            # The control: the public cases kept beside the suite's tests alone.
            kept = self_test.dev_judging_ir(run, dev)
            rows, why = self_test.evaluate(kept, Path(td), "json", "private")
            self.assertNotEqual([(r["test_id"], r["status"]) for r in rows], [("pv_t", "pass")])


class DigestTests(_SuiteDir):
    def test_a_tolerance_change_alone_moves_the_digest(self) -> None:
        doc = _flux_suite()
        self.write(doc)
        before = ps.suite_digest(self.dir)
        doc["predicates"][1]["value"] = 1e-11
        self.write(doc)
        self.assertNotEqual(ps.suite_digest(self.dir), before)

    @unittest.skipIf(os.geteuid() == 0, "root lists a directory whatever its mode")
    def test_a_directory_it_cannot_list_fails_the_digest_and_the_load(self) -> None:
        self.write(_flux_suite())
        src = self.dir / "src"
        src.chmod(0o311)   # searchable, so a named source is still a file; not listable
        self.addCleanup(src.chmod, 0o755)
        self.assertTrue((src / "correct.txt").is_file())
        with self.assertRaises(PermissionError):
            ps.suite_digest(self.dir)
        with self.assertRaises(ps.PrivateSuiteError) as cm:
            self.load()
        self.assertIn("cannot be read", str(cm.exception))

    def test_swapping_two_files_of_one_name_in_two_directories_moves_the_digest(self) -> None:
        """Controls in directories of their own hold sources of one name: a digest by file
        name would not see the correct and a wrong control swap their contents."""
        self.write(_flux_suite())
        for sub, text in (("a", "correct\n"), ("b", "wrong\n")):
            (self.dir / sub).mkdir()
            (self.dir / sub / "model.src").write_text(text)
        before = ps.suite_digest(self.dir)
        (self.dir / "a" / "model.src").write_text("wrong\n")
        (self.dir / "b" / "model.src").write_text("correct\n")
        self.assertNotEqual(ps.suite_digest(self.dir), before)

    def test_a_control_source_and_a_file_s_path_are_members(self) -> None:
        self.write(_flux_suite())
        before = ps.suite_digest(self.dir)
        source = self.dir / "src" / "no_guard.txt"
        source.write_text("changed\n")
        changed = ps.suite_digest(self.dir)
        self.assertNotEqual(changed, before)
        source.rename(self.dir / "src" / "no_guard2.txt")
        self.assertNotEqual(ps.suite_digest(self.dir), changed)
        self.assertEqual(ps.suite_digest(self.dir), ps.suite_digest(self.dir))


if __name__ == "__main__":
    unittest.main()

"""Physics revisions and method nodes (issue #865, Part 1): the pin, the catalog list, the key
members, the assembled seeds, the dispute digests, the `experiment_cases:` gate and the
spec-input refusal."""

from __future__ import annotations

import tempfile
import types
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from tools import physics
from tools.tests.target_fixtures import FORTRAN_CPU

_NK = "problem/m@0.1.0"
_SPEC = "spec/problem/d/f/m"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class _Repo(unittest.TestCase):
    """A repository with physics `p` revision 1 in the catalog and a method node `m` that pins
    it (`pin=None` writes a node that pins none)."""

    def setUp(self) -> None:
        from tools.orchestration_runtime import _load_spec_catalog
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        # The Project root is a subdirectory, so a path that escapes it stays in the temp dir.
        self.repo = Path(self._td.name) / "project"
        _write(self.repo / "spec/physics/d/f/p/r1/physics.md", "# P\n\nThe equations.\n")
        _write(self.repo / "spec/physics/d/f/p/r1/tests.md", "# Shared\n\nexperiment e1.\n")
        self.catalog(
            "physics:\n  - {physics_id: p, revision: 1,"
            " physics_path: spec/physics/d/f/p/r1/physics.md,"
            " tests_path: spec/physics/d/f/p/r1/tests.md}\n")
        _write(self.repo / _SPEC / "controlled_spec.md", "## §0 Method\n")
        _write(self.repo / _SPEC / "tests.md", "## §4 Method tests\n")
        self.pin("{physics_id: p, revision: 1}")
        _load_spec_catalog.cache_clear()

    def catalog(self, physics_block: str) -> None:
        from tools.orchestration_runtime import _load_spec_catalog
        _write(self.repo / "spec/registry/spec_catalog.yaml",
               "specs:\n  - {spec_kind: problem, spec_id: m, spec_version: 0.1.0,"
               f" deps_path: {_SPEC}/deps.yaml}}\n" + physics_block)
        _load_spec_catalog.cache_clear()

    def pin(self, value: str | None) -> None:
        _write(self.repo / _SPEC / "deps.yaml",
               "dependencies:\n  components: []\n  profiles: []\n"
               + (f"  physics: {value}\n" if value is not None else ""))


class PinTests(_Repo):

    def test_a_node_without_the_key_is_not_split(self) -> None:
        self.pin(None)
        self.assertIsNone(physics.resolve(self.repo, _SPEC))

    def test_a_pin_resolves_to_the_catalog_entry_s_files(self) -> None:
        self.assertEqual(physics.resolve(self.repo, _SPEC), physics.Pin(
            "p", 1, "spec/physics/d/f/p/r1/physics.md", "spec/physics/d/f/p/r1/tests.md"))

    def test_a_malformed_pin_is_refused(self) -> None:
        for value in ("p", "{physics_id: p}", "{physics_id: p, revision: 0}",
                      "{physics_id: p, revision: true}", "{physics_id: p, revision: '1'}",
                      "{physics_id: '', revision: 1}",
                      "{physics_id: p, revision: 1, extra: 1}"):
            with self.subTest(value=value):
                self.pin(value)
                with self.assertRaisesRegex(physics.PhysicsPinError, "dependencies.physics"):
                    physics.resolve(self.repo, _SPEC)

    def test_a_pin_the_catalog_does_not_list_once_is_refused(self) -> None:
        self.pin("{physics_id: p, revision: 2}")
        with self.assertRaisesRegex(physics.PhysicsPinError, "lists 0 such entries"):
            physics.resolve(self.repo, _SPEC)
        self.pin("{physics_id: p, revision: 1}")
        entry = ("  - {physics_id: p, revision: 1, physics_path: spec/physics/d/f/p/r1/"
                 "physics.md, tests_path: spec/physics/d/f/p/r1/tests.md}\n")
        self.catalog("physics:\n" + entry + entry)
        with self.assertRaisesRegex(physics.PhysicsPinError, "lists 2 such entries"):
            physics.resolve(self.repo, _SPEC)

    def test_a_catalog_entry_whose_file_is_missing_or_outside_is_refused(self) -> None:
        for path in ("spec/physics/d/f/p/r1/absent.md", "../outside.md"):
            with self.subTest(path=path):
                _write(self.repo.parent / "outside.md", "x\n")
                self.assertEqual(self.repo.parent, Path(self._td.name))
                self.catalog(f"physics:\n  - {{physics_id: p, revision: 1, physics_path: "
                             f"{path}, tests_path: spec/physics/d/f/p/r1/tests.md}}\n")
                with self.assertRaisesRegex(physics.PhysicsPinError, "physics_path"):
                    physics.resolve(self.repo, _SPEC)

    def test_a_catalog_that_does_not_parse_is_corruption(self) -> None:
        from tools.orchestration_runtime import SpecCatalogCorruption
        _write(self.repo / "spec/registry/spec_catalog.yaml", "specs: [\n")
        with self.assertRaisesRegex(SpecCatalogCorruption, "could not be parsed"):
            physics.resolve(self.repo, _SPEC)

    def test_a_catalog_list_of_another_shape_is_refused(self) -> None:
        entry = ("physics_id: p, revision: 1, physics_path: spec/physics/d/f/p/r1/physics.md,"
                 " tests_path: spec/physics/d/f/p/r1/tests.md")
        for block, needle in (
                ("physics: {}\n", "must be a list"),
                ("physics:\n  - {physics_id: p, revision: 1}\n", "is not a mapping of exactly"),
                (f"physics:\n  - {{{entry}, sha256: x}}\n", "is not a mapping of exactly"),
                (f"physics:\n  - {{{entry.replace('physics_path: ', 'physics_path: [')}]}}\n",
                 "with string paths"),
                (f"physics:\n  - {{{entry.replace('tests_path: ', 'tests_path: [')}]}}\n",
                 "with string paths"),
                (f"physics:\n  - {{{entry.replace('revision: 1', 'revision: true')}}}\n",
                 "is not a mapping of exactly")):
            with self.subTest(block=block):
                self.catalog(block)
                with self.assertRaisesRegex(physics.PhysicsPinError, needle):
                    physics.resolve(self.repo, _SPEC)

    def test_another_revision_s_defect_does_not_stop_this_one(self) -> None:
        entry = ("physics_id: p, revision: 1, physics_path: spec/physics/d/f/p/r1/physics.md,"
                 " tests_path: spec/physics/d/f/p/r1/tests.md")
        self.catalog(f"physics:\n  - {{{entry}}}\n  - {{physics_id: q, revision: 2}}\n  - 7\n")
        self.assertEqual(physics.resolve(self.repo, _SPEC).physics_id, "p")

    def test_the_key_names_no_closure_node(self) -> None:
        from tools.orchestration_runtime import _parse_dep_entries, _read_deps_yaml
        entries, well_formed = _parse_dep_entries(_read_deps_yaml(self.repo, _SPEC))
        self.assertEqual((entries, well_formed), ([], True))


class KeyMemberTests(_Repo):
    """`phase_derivation_inputs` adds `physics` / `physics_tests` where the leaf is seeded
    them, and only for a node that pins a revision."""

    def _inputs(self, step: str, node_key: str = _NK) -> dict:
        import tools.orchestration_runtime as ort
        _write(self.repo / "workspace/s/codegen_bundle.json", "{}\n")
        resolver = ort.DerivationResolver(self.repo, target=FORTRAN_CPU,
                                          spec_refs={node_key: _SPEC})
        with mock.patch.object(ort, "_derived_closure_graph", return_value={}), \
                mock.patch.object(ort, "_closure_signature", return_value=[]), \
                mock.patch.object(ort, "_component_direct_deps", return_value=[]), \
                mock.patch.object(ort, "_certified_output_hash", return_value="h"), \
                mock.patch.object(ort, "_pipeline_closure_for_key", return_value=[]), \
                mock.patch.object(ort, "_contract_cases_digest", return_value="c"), \
                mock.patch.object(ort, "_generate_target_members", return_value={}):
            return ort.phase_derivation_inputs(
                self.repo, node_key=node_key, step=step, spec_ref=_SPEC,
                interface_ref="workspace/f", ir_ref="workspace/i", source_ref="workspace/s",
                resolver=resolver)

    def test_each_phase_carries_what_its_leaf_is_seeded(self) -> None:
        from tools.orchestration_runtime import _compute_sha256
        sha_p = _compute_sha256(self.repo / "spec/physics/d/f/p/r1/physics.md")
        sha_t = _compute_sha256(self.repo / "spec/physics/d/f/p/r1/tests.md")
        def member(tests: bool) -> dict:
            return {"physics_id": "p", "revision": 1, "sha256": sha_p,
                    "seed": physics.seed_text_digest(tests=tests)}
        want = {"compile": {},
                "test_contract": {"physics": member(True), "physics_tests": sha_t},
                "generate": {"physics": member(False)},
                "source_review": {"physics": member(True), "physics_tests": sha_t}}
        for step, expected in want.items():
            with self.subTest(step=step):
                got = self._inputs(step)
                self.assertEqual({k: got[k] for k in ("physics", "physics_tests") if k in got},
                                 expected)

    def test_the_harness_generate_is_seeded_tests_too(self) -> None:
        got = self._inputs("generate", "infrastructure/m@0.1.0")
        self.assertIn("physics", got)
        self.assertIn("physics_tests", got)

    def test_a_node_that_pins_none_has_neither_member(self) -> None:
        self.pin(None)
        for step in ("compile", "test_contract", "generate", "source_review"):
            with self.subTest(step=step):
                got = self._inputs(step)
                self.assertNotIn("physics", got)
                self.assertNotIn("physics_tests", got)

    def test_an_edit_of_either_file_under_the_same_revision_moves_the_key(self) -> None:
        from tools.derivation import derivation_key
        before = derivation_key("test_contract", self._inputs("test_contract"))
        for name in ("physics.md", "tests.md"):
            with self.subTest(name=name):
                path = self.repo / "spec/physics/d/f/p/r1" / name
                path.write_text(path.read_text() + "edited\n")
                after = derivation_key("test_contract", self._inputs("test_contract"))
                self.assertNotEqual(before, after)
                before = after

    def test_the_host_s_seed_text_moves_the_key(self) -> None:
        from tools.derivation import derivation_key
        before = derivation_key("test_contract", self._inputs("test_contract"))
        for name in ("ASSEMBLED_PHYSICS_HEADING", "ASSEMBLED_METHOD_HEADING",
                     "ASSEMBLED_SPEC_PREAMBLE", "ASSEMBLED_TESTS_PREAMBLE"):
            with self.subTest(name=name), \
                    mock.patch.object(physics, name, getattr(physics, name) + " x"):
                self.assertNotEqual(derivation_key("test_contract", self._inputs("test_contract")),
                                    before)

    def test_a_pin_that_does_not_resolve_is_unresolvable(self) -> None:
        from tools.orchestration_runtime import DerivationInputsUnresolvable
        self.pin("{physics_id: p, revision: 9}")
        with self.assertRaisesRegex(DerivationInputsUnresolvable, "physics of problem/m"):
            self._inputs("test_contract")


def _fake_conductor(repo: Path) -> types.SimpleNamespace:
    from tools.workflow_conductor import Conductor
    fake = types.SimpleNamespace(repo_root=repo)
    fake._leaf_repo_document = lambda rel, name, **kw: Conductor._leaf_repo_document(
        fake, rel, name, **kw)
    fake._review_finding = lambda *a: None
    return fake


class SeedTests(_Repo):

    def _doc(self, file_name: str) -> str:
        from tools.workflow_conductor import Conductor
        return Conductor._leaf_node_document(_fake_conductor(self.repo), f"{_SPEC}/{file_name}",
                                             file_name.split(".")[0])

    def test_a_method_s_seed_puts_the_physics_part_first(self) -> None:
        for file_name, shared, preamble in (
                ("controlled_spec.md", "The equations.", physics.ASSEMBLED_SPEC_PREAMBLE),
                ("tests.md", "experiment e1.", physics.ASSEMBLED_TESTS_PREAMBLE)):
            with self.subTest(file_name=file_name):
                text = self._doc(file_name)
                own = (self.repo / _SPEC / file_name).read_text()
                self.assertTrue(text.startswith(preamble), text)
                self.assertLess(text.index("# Physics `p` revision 1"), text.index(shared))
                self.assertLess(text.index(shared), text.index("# Method `m`"))
                self.assertTrue(text.endswith("# Method `m`\n" + own), text)
                # A finding's line N of the method's file is line N below the heading.
                below = text.split("# Method `m`\n", 1)[1].splitlines()
                self.assertEqual(below[0], own.splitlines()[0])

    def test_a_node_that_pins_none_gets_its_file_unchanged(self) -> None:
        self.pin(None)
        for file_name in ("controlled_spec.md", "tests.md", "deps.yaml"):
            with self.subTest(file_name=file_name):
                self.assertEqual(self._doc(file_name),
                                 (self.repo / _SPEC / file_name).read_text())

    def test_another_document_of_a_method_is_not_assembled(self) -> None:
        self.assertEqual(self._doc("deps.yaml"), (self.repo / _SPEC / "deps.yaml").read_text())

    def test_a_pin_that_does_not_resolve_is_a_missing_document(self) -> None:
        self.pin("{physics_id: p, revision: 9}")
        with self.assertRaisesRegex(RuntimeError, "pure_controlled_spec_document_missing"):
            self._doc("controlled_spec.md")


class DisputeDigestTests(_Repo):

    def _item(self) -> dict:
        from tools.workflow_conductor import Conductor
        refs = types.SimpleNamespace(spec_path=_SPEC, interface_ref="workspace/f")
        return Conductor._dispute_item(_fake_conductor(self.repo), refs, {}, "workspace/i",
                                       "t1")

    def test_a_method_s_item_digests_both_physics_files(self) -> None:
        import hashlib
        item = self._item()
        def sha(rel: str) -> str:
            return hashlib.sha256(
                (self.repo / "spec/physics/d/f/p/r1" / rel).read_bytes()).hexdigest()
        self.assertEqual(item["physics"], ["p", 1, sha("physics.md")])
        self.assertEqual(item["physics_tests"], sha("tests.md"))

    def test_the_host_s_seed_text_moves_the_item(self) -> None:
        before = self._item()
        self.assertEqual(before["physics_seed"], physics.seed_text_digest(tests=True))
        with mock.patch.object(physics, "ASSEMBLED_SPEC_PREAMBLE", "other"):
            self.assertNotEqual(self._item()["physics_seed"], before["physics_seed"])

    def test_a_node_that_pins_none_has_no_such_item(self) -> None:
        self.pin(None)
        item = self._item()
        self.assertNotIn("physics", item)
        self.assertNotIn("physics_tests", item)
        self.assertNotIn("physics_seed", item)


class ExperimentCasesGateTests(unittest.TestCase):

    IR: ClassVar[dict] = {"case": {"test_case_set": [
        {"case_id": "a"}, {"case_id": "b"}, {"case_id": "x"},
        {"case_id": "c", "restart": {"from": "a", "step": 2}}]},
        "io_contract": {"tests": [
            {"test_id": "t1", "expected_outcome": "pass", "target_cases": ["a", "b", "c"]},
            {"test_id": "t2", "expected_outcome": "xfail", "target_cases": ["x"]}]}}

    def _violations(self, lines: str) -> list[str]:
        from tools.validate_pipeline_semantics import _experiment_cases_line_violations
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tests.md"
            path.write_text(lines, encoding="utf-8")
            return _experiment_cases_line_violations(path, self.IR)

    def test_a_line_mapping_pass_cases_is_admitted(self) -> None:
        self.assertEqual(self._violations(
            "- `experiment_cases: e1 = a, b`\nexperiment_cases: e2 = b\n"), [])
        self.assertEqual(self._violations("no such line\n"), [])

    def test_each_refusal(self) -> None:
        for lines, needle in (
                ("experiment_cases: e1 = z\n", "which no test of tests.md targets as a case"),
                ("experiment_cases: e1 = c\n", "a continuation case"),
                ("experiment_cases: e1 = x\n", "no test of tests.md with expected_outcome pass"),
                ("experiment_cases: e1 = a\nexperiment_cases: e1 = b\n",
                 "has another `experiment_cases:` line"),
                ("experiment_cases: e1 a\n", "is not `<experiment_id> ="),
                ("experiment_cases: e1 = a, a\n", "is not `<experiment_id> ="),
                ("experiment_cases: e1 = \n", "is not `<experiment_id> ="),
                ("experiment_cases: = a\n", "is not `<experiment_id> =")):
            with self.subTest(lines=lines):
                got = self._violations(lines)
                self.assertEqual(len(got), 1, got)
                self.assertIn(needle, got[0])

    def test_a_case_id_ending_in_a_period_is_taken_whole(self) -> None:
        ir = {"case": {"test_case_set": [{"case_id": "a"}, {"case_id": "a."}]},
              "io_contract": {"tests": [
                  {"test_id": "t1", "expected_outcome": "pass", "target_cases": ["a"]},
                  {"test_id": "t2", "expected_outcome": "xfail", "target_cases": ["a."]}]}}
        from tools.validate_pipeline_semantics import _experiment_cases_line_violations
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tests.md"
            path.write_text("experiment_cases: e1 = a.\n", encoding="utf-8")
            (msg,) = _experiment_cases_line_violations(path, ir)
        self.assertIn("'a.', which no test of tests.md with expected_outcome pass", msg)

    def test_a_case_only_an_added_test_targets_is_named_as_such(self) -> None:
        from tools.validate_pipeline_semantics import (
            _authored_view,
            _experiment_cases_line_violations,
        )
        ir = {"case": {"test_case_set": [{"case_id": "a"}, {"case_id": "exp"}]},
              "io_contract": {"tests": [
                  {"test_id": "t1", "expected_outcome": "pass", "target_cases": ["a"]},
                  {"test_id": "d1", "origin": "derived", "expected_outcome": "pass",
                   "target_cases": ["exp"]}]}}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tests.md"
            path.write_text("experiment_cases: e1 = exp\n", encoding="utf-8")
            (msg,) = _experiment_cases_line_violations(path, _authored_view(ir))
        self.assertIn("which no test of tests.md targets as a case", msg)
        self.assertIn("does not count", msg)

    def test_a_malformed_target_cases_is_not_this_gate_s_to_report(self) -> None:
        from tools.validate_pipeline_semantics import _experiment_cases_line_violations
        ir = {"case": {"test_case_set": [{"case_id": "a"}]}, "io_contract": {"tests": [
            {"test_id": "t1", "expected_outcome": "pass", "target_cases": 7}]}}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tests.md"
            path.write_text("nothing\n", encoding="utf-8")
            self.assertEqual(_experiment_cases_line_violations(path, ir), [])

    def test_a_test_the_leaf_adds_does_not_satisfy_the_gate(self) -> None:
        """Through the stage: the mapped case is targeted only by an xfail test of tests.md and
        by a `derived` pass test the leaf added; the authored view leaves the latter out."""
        import copy

        from tools.tests.test_validate_pipeline_semantics import (
            _coriolis_tests_md,
            _drive_stage,
        )

        def add_derived(ir: dict) -> None:
            tests = ir["io_contract"]["tests"]
            src = copy.deepcopy(next(t for t in tests if t["test_id"] == "l0_zero_f_gives_zero_source_pass"))
            src.update(test_id="derived_nx0_pass", origin="derived", target_cases=["l0_nx0"])
            tests.append(src)
        found = [f for f in _drive_stage("coriolis", add_derived, tests_md=_coriolis_tests_md()
                                         + "\nexperiment_cases: e1 = l0_nx0\n")
                 if f.startswith("<ir>:(t) ")]
        self.assertEqual(len(found), 1, found)
        self.assertIn("no test of tests.md with expected_outcome pass", found[0])

    def test_the_test_contract_stage_runs_the_gate(self) -> None:
        """Through the stage over the coriolis fixture (`_drive_stage`): a pass test's case is
        admitted, an xfail test's case is refused, and nothing else moves."""
        from tools.tests.test_validate_pipeline_semantics import (
            _coriolis_tests_md,
            _drive_stage,
        )
        self.assertEqual(_drive_stage("coriolis", tests_md=_coriolis_tests_md()
                                      + "\nexperiment_cases: e1 = l0_general_f\n"), [])
        found = _drive_stage("coriolis", tests_md=_coriolis_tests_md()
                             + "\nexperiment_cases: e1 = l0_nx0\n")
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith("<ir>:(t) tests.md line "), found)
        self.assertIn("no test of tests.md with expected_outcome pass", found[0])


class SpecInputTests(_Repo):

    def test_a_pin_that_does_not_resolve_is_refused_before_any_phase(self) -> None:
        from tools import run_workflow
        self.pin("{physics_id: p, revision: 9}")
        _ordered, error = run_workflow._resolve_dependency_closure(self.repo, _SPEC, None)
        self.assertEqual(error["reason"], "physics_pin_invalid", error)
        self.pin("{physics_id: p, revision: 1}")
        _ordered, error = run_workflow._resolve_dependency_closure(self.repo, _SPEC, None)
        self.assertIsNone(error)

    def test_the_refusal_stops_every_run(self) -> None:
        from tools import run_workflow
        with mock.patch.object(run_workflow, "_resolve_dependency_closure", return_value=(
                [], {"reason": "physics_pin_invalid", "detail": "d"})):
            for until in ("Test_contract", "Validate"):
                with self.subTest(until=until):
                    verdict = run_workflow._library_verdict(self.repo, _SPEC, FORTRAN_CPU,
                                                            until)
                    self.assertEqual((verdict["status"], verdict["reason"]),
                                     ("fail", "physics_pin_invalid"))



_ASM = "spec/problem/d/f/a"


class RoleTests(_Repo):
    """The coupled model (issue #865 Part 3): assembly `a` pins physics `c` revision 1, whose
    catalog entry binds role `dyn` to `p` revision 1; its member `m` pins `p` revision 1."""

    _P1 = ("  - {physics_id: p, revision: 1, physics_path: spec/physics/d/f/p/r1/physics.md,"
           " tests_path: spec/physics/d/f/p/r1/tests.md}\n")

    def setUp(self) -> None:
        super().setUp()
        _write(self.repo / "spec/physics/d/f/c/r1/physics.md", "# C\n")
        _write(self.repo / "spec/physics/d/f/c/r1/tests.md", "# Shared\n")
        self.roles("{dyn: {physics_id: p, revision: 1}}")
        self.members("[{problem_id: m, role: dyn}]")

    def roles(self, value: str | None) -> None:
        from tools.orchestration_runtime import _load_spec_catalog
        roles = f", roles: {value}" if value is not None else ""
        _write(self.repo / "spec/registry/spec_catalog.yaml",
               "specs:\n  - {spec_kind: problem, spec_id: m, spec_version: 0.1.0,"
               f" deps_path: {_SPEC}/deps.yaml}}\n"
               "  - {spec_kind: problem, spec_id: a, spec_version: 0.1.0,"
               f" deps_path: {_ASM}/deps.yaml}}\n"
               "  - {spec_kind: problem, spec_id: t, spec_version: 0.1.0,"
               " deps_path: spec/problem/d/f/t/deps.yaml}\n"
               "physics:\n" + self._P1 + "  - {physics_id: c, revision: 1, physics_path: "
               "spec/physics/d/f/c/r1/physics.md, tests_path: spec/physics/d/f/c/r1/tests.md"
               + roles + "}\n")
        _load_spec_catalog.cache_clear()

    def members(self, problems: str, pin: str | None = "{physics_id: c, revision: 1}") -> None:
        _write(self.repo / _ASM / "deps.yaml",
               f"dependencies:\n  components: []\n  profiles: []\n  problems: {problems}\n"
               + (f"  physics: {pin}\n" if pin is not None else ""))

    def test_a_member_bound_to_its_role_s_revision_passes(self) -> None:
        self.assertEqual(physics.role_violations(self.repo, _ASM), [])

    def test_a_member_without_a_role_is_not_checked(self) -> None:
        self.members("[{problem_id: m}]", pin=None)
        self.assertEqual(physics.role_violations(self.repo, _ASM), [])
        self.roles(None)
        self.members("[{problem_id: m}]")
        self.assertEqual(physics.role_violations(self.repo, _ASM), [])

    def test_a_member_without_a_role_beside_a_bound_one_is_not_checked(self) -> None:
        """`a` (no `role:`) pins `c`, not the role's revision; only `m` is compared."""
        self.members("[{problem_id: m, role: dyn}, {problem_id: a}]")
        self.assertEqual(physics.role_violations(self.repo, _ASM), [])

    def test_a_role_needs_a_pin_whose_revision_declares_roles(self) -> None:
        self.members("[{problem_id: m, role: dyn}]", pin=None)
        self.assertRegex(physics.role_violations(self.repo, _ASM)[0], "pins no physics")
        self.members("[{problem_id: m, role: dyn}]")
        self.roles(None)
        self.assertRegex(physics.role_violations(self.repo, _ASM)[0], "declares no `roles:`")

    def test_the_binding_is_one_member_per_declared_role(self) -> None:
        for problems, roles, needle in (
                ("[{problem_id: m, role: ''}]", None, "not a non-empty string"),
                ("[{problem_id: m, role: dyn}, {problem_id: a, role: dyn}]", None,
                 "bound to both"),
                ("[{problem_id: m, role: dyn}, {problem_id: m, role: phy}]",
                 "{dyn: {physics_id: p, revision: 1}, phy: {physics_id: p, revision: 1}}",
                 "bound to two roles"),
                ("[{problem_id: m, role: phy}]", None, r"roles \['phy'\].*roles \['dyn'\]"),
                ("[{problem_id: m, role: dyn}, {problem_id: a, role: phy}]", None,
                 r"roles \['dyn', 'phy'\].*roles \['dyn'\]"),
                ("[{problem_id: m, role: dyn}]",
                 "{dyn: {physics_id: p, revision: 1}, phy: {physics_id: p, revision: 1}}",
                 r"roles \['dyn'\].*roles \['dyn', 'phy'\]"),
                ("[{problem_id: m, role: dyn}]", "{}", r"roles \['dyn'\].*roles \[\]"),
                ("[{problem_id: m, role: dyn}]", "{'': {physics_id: p, revision: 1}}",
                 r"roles \['dyn'\].*roles \[''\]")):
            with self.subTest(problems=problems):
                self.roles(roles or "{dyn: {physics_id: p, revision: 1}}")
                self.members(problems)
                found = physics.role_violations(self.repo, _ASM)
                self.assertEqual(len(found), 1, found)
                self.assertRegex(found[0], needle)

    def test_a_member_must_pin_the_revision_its_role_names(self) -> None:
        for member_pin, needle in (
                ("{physics_id: p, revision: 2}",
                 "pins physics 'p' revision 2.*bind a method of that revision"),
                ("{physics_id: c, revision: 1}", "pins physics 'c' revision 1"),
                (None, "pins no physics revision"),
                ("p", "dependencies.physics")):
            with self.subTest(member_pin=member_pin):
                self.pin(member_pin)
                found = physics.role_violations(self.repo, _ASM)
                self.assertEqual(len(found), 1, found)
                self.assertRegex(found[0], needle)
        (self.repo / _SPEC / "deps.yaml").unlink()
        self.assertRegex(physics.role_violations(self.repo, _ASM)[0], "pins no physics")
        self.members("[{problem_id: z, role: dyn}]")
        self.assertRegex(physics.role_violations(self.repo, _ASM)[0], "no one spec directory")

    def test_a_malformed_roles_entry_is_refused_by_resolve(self) -> None:
        for value in ("[dyn]", "{dyn: {physics_id: p}}", "{dyn: {physics_id: p, revision: 0}}",
                      "{1: {physics_id: p, revision: 1}}"):
            with self.subTest(value=value):
                self.roles(value)
                with self.assertRaisesRegex(physics.PhysicsPinError, "`roles` is not"):
                    physics.resolve(self.repo, _ASM)

    def test_the_walk_refuses_a_role_defect_with_and_without_with_deps(self) -> None:
        from tools import run_workflow
        self.pin("{physics_id: p, revision: 2}")
        _ordered, error = run_workflow._resolve_dependency_closure(self.repo, _ASM, None)
        self.assertEqual(error["reason"], "physics_pin_invalid", error)
        self.assertIn("role 'dyn': member 'm' pins physics 'p' revision 2", error["detail"])
        verdict = run_workflow._library_verdict(self.repo, _ASM, FORTRAN_CPU, "Test_contract")
        self.assertEqual((verdict["status"], verdict["reason"]), ("fail", "physics_pin_invalid"))
        # A closure member that is the assembly is checked too, not the target alone.
        _write(self.repo / "spec/problem/d/f/t/deps.yaml",
               "dependencies:\n  components: []\n  profiles: []\n  problems: [{problem_id: a}]\n")
        with mock.patch("tools.spec_input_gates.problem_member_violation", return_value=None):
            _ordered, error = run_workflow._resolve_dependency_closure(
                self.repo, "spec/problem/d/f/t", None)
        self.assertEqual(error["reason"], "physics_pin_invalid", error)
        self.assertIn(f"{_ASM}: role 'dyn'", error["detail"])
        self.pin("{physics_id: p, revision: 1}")
        with mock.patch("tools.spec_input_gates.problem_member_violation", return_value=None):
            ordered, error = run_workflow._resolve_dependency_closure(self.repo, _ASM, None)
        self.assertIsNone(error)
        self.assertEqual([n["spec_ref"] for n in ordered], [_SPEC])


class ExperimentBlockTests(unittest.TestCase):
    """The shared `tests.md` experiments block (issue #865 Part 2): `physics.
    experiment_observations`."""

    def test_the_block_of_the_experiments_section_is_read(self) -> None:
        text = ("# Shared\n\n## Experiments\nprose\n```yaml\nexperiments:\n"
                "  e1: {observe_at: [\"0.1\", \" 0.25\"]}\n```\n## Comparisons\n"
                "```yaml\nexperiments: {e2: {observe_at: [\"9\"]}}\n```\n")
        self.assertEqual(physics.experiment_observations(text), {"e1": ("0.1", "0.25")})
        self.assertEqual(physics.experiment_observations("## Experiments\nprose only\n"), {})
        self.assertEqual(physics.experiment_observations("# Shared\n"), {})
        # other keys and an empty list are the operator's, not refused
        self.assertEqual(physics.experiment_observations(
            "## Experiments\n```yaml\nexperiments:\n  e1: {observe_at: [], note: x}\n"
            "revision: 1\n```\n"), {"e1": ()})
        # a YAML comment inside the block is no heading that ends the section
        self.assertEqual(physics.experiment_observations(
            "## Experiments\n```yaml\n# observed besides t_end\nexperiments:\n"
            "  e1: {observe_at: [\"0.1\"]}\n```\n"), {"e1": ("0.1",)})

    def test_a_malformed_block_is_refused(self) -> None:
        for body, needle in (
                ("experiments:\n  e1: {observe_at: [0.1]}\n", "decimal strings"),
                ("experiments:\n  e1: {observe_at: [\"1/10\"]}\n", "decimal strings"),
                ("experiments:\n  e1: {at: [\"0.1\"]}\n", "decimal strings"),
                ("experiments: [e1]\n", "not one mapping"),
                ("experiments:\n  on: {observe_at: [\"0.1\"]}\n", "experiments.True: not"),
                ("experiments: [\n", "not YAML")):
            with self.subTest(body=body), self.assertRaisesRegex(
                    physics.ExperimentBlockError, needle):
                physics.experiment_observations(f"## Experiments\n```yaml\n{body}```\n")
        with self.assertRaisesRegex(physics.ExperimentBlockError, "2 fenced blocks"):
            physics.experiment_observations("## Experiments\n```\na\n```\n```\nb\n```\n")


_ADVDIFF_IR = Path(__file__).parent / "data/drive_ir/pr3_evidence/ir/advdiff1d_linear.yaml"
#: The step rule of the advdiff1d fixture's `derived` entries (`dt_raw`, `n_step`), as Step rules.
_ADVDIFF_RULES = (
    "intermediates:\n  dx: \"inputs.grid.L / inputs.grid.nx\"\n"
    "dt_max: \"inputs.dt_rule.dt_scale * min(inputs.dt_rule.cfl_adv * derived.dx / "
    "abs(inputs.physics.a), inputs.dt_rule.cfl_dif * derived.dx * derived.dx / "
    "inputs.constants.nu)\"\n")
_BASE = "advdiff1d_ref_nx064_shift000_dts100"


class StepPlanGateTests(_Repo):
    """Gate (u) (issue #865 Part 2) on the advdiff1d fixture IR, whose `n_step` the Step rules
    above reproduce on every case they give a plan for (the xfail-only `_a000` and `_dtneg`
    have none)."""

    def setUp(self) -> None:
        import yaml
        super().setUp()
        self.ir = yaml.safe_load(_ADVDIFF_IR.read_text(encoding="utf-8"))
        self.ir["meta"]["source_refs"] = {"controlled_spec": f"{_SPEC}/controlled_spec.md",
                                          "tests": f"{_SPEC}/tests.md"}
        self.rules(_ADVDIFF_RULES)

    def rules(self, body: str | None) -> None:
        block = "" if body is None else f"### 6.2 Step rules\n```yaml\n{body}```\n"
        _write(self.repo / _SPEC / "controlled_spec.md",
               f"## 6. Model parameters\n### 6.1 Other\ntext\n{block}## 7. Prohibitions\n")

    def observe(self, times: str, cases: str = _BASE) -> None:
        _write(self.repo / "spec/physics/d/f/p/r1/tests.md",
               f"# Shared\n\n## Experiments\n```yaml\nexperiments:\n  e1: {{observe_at: "
               f"[{times}]}}\n```\n")
        _write(self.repo / _SPEC / "tests.md", f"## §4\n- experiment_cases: e1 = {cases}\n")

    def case(self, cid: str) -> dict:
        return next(c for c in self.ir["case"]["test_case_set"] if c["case_id"] == cid)

    def violations(self) -> list[str]:
        from tools.validate_pipeline_semantics import _step_plan_violations
        return _step_plan_violations(self.repo, self.ir, self.repo / _SPEC / "tests.md")

    def test_a_contract_that_runs_by_the_plan_is_admitted(self) -> None:
        self.assertEqual(self.violations(), [])
        self.observe('"0.25"')   # 82 steps of 0.5: step 41 lands on 0.25
        self.assertEqual(self.violations(), [])

    def test_a_node_without_step_rules_is_not_asked(self) -> None:
        self.rules(None)
        self.case(_BASE)["derived"]["n_step"] = 7
        self.assertEqual(self.violations(), [])

    def test_a_step_count_other_than_the_plan_s_is_refused(self) -> None:
        self.case("advdiff1d_ref_nx128_shift000_dts100")["derived"]["n_step"] = (
            "ceil(inputs.time.t_end / derived.dt_raw) + 1")
        self.case("advdiff1d_ref_nx128_shift000_dts100")["derived"]["dt"] = (
            "inputs.time.t_end / derived.n_step")
        (msg,) = self.violations()
        self.assertIn("'advdiff1d_ref_nx128_shift000_dts100': drive.loop.n_step is 329", msg)
        self.assertIn("gives 328", msg)

    def test_an_observation_moves_the_mapped_case_and_its_continuation(self) -> None:
        """0.1 is a fifth of 0.5: the plan of the base case is the next multiple of 5 above 82,
        and its continuation `_cont` is its base's configuration."""
        self.observe('"0.1"')
        got = self.violations()
        self.assertEqual(len(got), 2, got)
        for msg, cid in zip(got, (_BASE, f"{_BASE}_cont")):
            self.assertIn(f"case {cid!r}: drive.loop.n_step is 82", msg)
            self.assertIn("landing on t = 0.1, 0.5, gives 85 (dt = 1/170): write 85, as a "
                          "number or as an expression that gives it", msg)
        self.case(_BASE)["derived"]["n_step"] = 85
        self.assertEqual(self.violations(), [])

    def test_a_plan_refused_on_a_case_a_pass_test_targets_is_a_violation(self) -> None:
        self.observe('"0.75"')   # past the t_end 0.5
        (msg,) = [m for m in self.violations() if f"{_BASE}'" in m]
        self.assertIn("admits no step: event times ['3/4 (0.75)'] are outside", msg)
        self.rules(_ADVDIFF_RULES.replace("inputs.dt_rule.dt_scale", "inputs.dt_scale"))
        self.observe('"0.25"')
        got = self.violations()
        self.assertEqual(len(got), 9, got)   # every case but the four xfail-only ones
        self.assertIn("inputs.dt_scale", got[0])

    def test_an_xfail_only_case_with_a_plan_is_held_to_it(self) -> None:
        self.case("advdiff1d_guard_nx064_shift000_dts120")["derived"]["n_step"] = 70
        self.case("advdiff1d_guard_nx064_shift000_dts120")["derived"].pop("dt_raw", None)
        got = self.violations()
        self.assertEqual(len(got), 1, got)
        self.assertIn("'advdiff1d_guard_nx064_shift000_dts120': drive.loop.n_step is 70", got[0])

    def test_a_case_with_a_later_t_start_is_planned_over_its_span(self) -> None:
        case = self.case(_BASE)
        case["inputs"]["time"] = {"t_start": 1.0, "t_end": 1.5}
        case["derived"]["n_step"] = (
            "ceil((inputs.time.t_end - inputs.time.t_start) / derived.dt_raw)")
        case["derived"]["dt"] = "(inputs.time.t_end - inputs.time.t_start) / derived.n_step"
        self.assertEqual(self.violations(), [])
        case["derived"]["n_step"] = 83
        got = self.violations()   # the base and its continuation `_cont`
        self.assertEqual(len(got), 2, got)
        self.assertIn(f"{_BASE!r}: drive.loop.n_step is 83", got[0])
        self.assertIn("landing on t = 1.5, gives 82", got[0])

    def test_an_xfail_only_case_with_a_negative_count_leaves_the_others_judged(self) -> None:
        """An xfail-only case may carry a negative coordinate count (the kernel's guard is the
        subject): the plan of the other cases is still asked."""
        guard = self.case("advdiff1d_refuse_nx001_shift000_dts100")
        guard["inputs"]["grid"]["nx"] = -1
        guard["derived"].update(n_step=1, dt=0.5)
        self.case("advdiff1d_ref_nx128_shift000_dts100")["derived"]["n_step"] = 329
        self.case("advdiff1d_ref_nx128_shift000_dts100")["derived"]["dt"] = (
            "inputs.time.t_end / derived.n_step")
        (msg,) = self.violations()
        self.assertIn("'advdiff1d_ref_nx128_shift000_dts100': drive.loop.n_step is 329", msg)

    def test_a_case_that_does_not_evaluate_is_drive_violations_finding(self) -> None:
        self.case(_BASE)["derived"]["dx"] = "inputs.grid.absent / inputs.grid.nx"
        self.assertEqual(self.violations(), [])

    def test_a_loop_in_state_or_no_loop_is_refused(self) -> None:
        self.ir["drive"]["loop"]["t_end"] = "state.t_end"
        (msg,) = self.violations()
        self.assertIn("drive.loop ['t_end'] bound to state.*", msg)
        del self.ir["drive"]["loop"]
        (msg,) = self.violations()
        self.assertIn("declares no loop", msg)
        del self.ir["drive"]
        (msg,) = self.violations()
        self.assertIn("declares no loop", msg)

    def test_a_malformed_drive_is_left_to_drive_violations(self) -> None:
        """A loop that is present but malformed is `drive_violations`' finding, not a missing
        loop."""
        self.ir["drive"]["loop"]["n_step"] = 5
        self.assertEqual(self.violations(), [])

    def test_the_test_contract_stage_runs_the_gate(self) -> None:
        import yaml

        from tools.validate_pipeline_semantics import validate_test_contract_ir_dir
        self.observe('"0.1"')
        ir_dir = self.repo / "workspace/ir/m"
        _write(ir_dir / "spec.ir.yaml", yaml.safe_dump(self.ir, sort_keys=False))
        got = [m for m in validate_test_contract_ir_dir(self.repo, ir_dir) if ":(u) " in m]
        self.assertEqual(len(got), 2, got)
        self.assertTrue(got[0].startswith(f"{ir_dir / 'spec.ir.yaml'}:(u) case {_BASE!r}"))

    def test_a_malformed_block_is_the_operator_s(self) -> None:
        _write(self.repo / "spec/physics/d/f/p/r1/tests.md",
               "## Experiments\n```yaml\nexperiments: [e1]\n```\n")
        (msg,) = self.violations()
        self.assertIn("(u) the shared tests.md experiments block: the experiments block is not",
                      msg)
        self.rules("dt_max: 1\n")
        (msg,) = self.violations()
        self.assertIn("(u) controlled_spec.md §6 Step rules:", msg)

    def exchanges(self, body: str) -> None:
        cs = self.repo / _SPEC / "controlled_spec.md"
        cs.write_text(cs.read_text(encoding="utf-8").replace(
            "## 7.", f"### 6.3 Exchanges\n```yaml\n{body}```\n## 7."), encoding="utf-8")

    def test_an_exchange_interval_enters_the_plan(self) -> None:
        """Part 3: the plan lands on the interval the exchange's argument is bound to (`a`,
        1.0 here, a whole number of steps on every case but `_tend200`'s 1311 over 2.0); an
        interval that is no number > 0 is refused unless the case is xfail-only (`_a000`)."""
        self.exchanges("exchanges:\n  - id: e\n    argument: a\n    sampling: mean\n"
                       "  - id: every_step\n")
        got = self.violations()
        self.assertEqual(len(got), 2, got)
        self.assertIn("'advdiff1d_ref_nx128_shift000_dts100_amir': the step plan of the Step "
                      "rules (controlled_spec.md §6) admits no step: exchange e: the interval "
                      "inputs.physics.a is -1.0, not a number > 0", got[0])
        self.assertIn("_tend200': drive.loop.n_step is 1311, and the step plan of the Step "
                      "rules (controlled_spec.md §6), landing on t = 2.0 and on the exchange "
                      "intervals [1.0], gives 1312", got[1])
        self.case(_BASE)["inputs"]["physics"]["a"] = 0.1   # a fifth of the span: 82 -> 85
        got = [m for m in self.violations() if "landing on t = 0.5" in m]
        self.assertEqual(len(got), 2, got)   # the base and its continuation `_cont`
        self.assertIn("gives 85 (dt = 1/170)", got[0])

    def test_an_exchange_argument_not_bound_to_an_input_is_refused(self) -> None:
        self.exchanges("exchanges:\n  - id: e\n    argument: dx\n")
        (msg,) = self.violations()
        self.assertIn("(u) drive.step: the dx argument is the interval of exchange 'e' "
                      "(controlled_spec.md §6 Exchanges)", msg)
        self.assertIn("`dx: inputs.<path>`", msg)
        # an input the plan writes is the step itself, which every plan lands on
        self.ir["drive"]["loop"]["dt"] = "inputs.time.dt"
        self.ir["drive"]["step"]["arguments"]["dx"] = "inputs.time.dt"
        (msg,) = self.violations()
        self.assertIn("the dx argument is the interval of exchange 'e'", msg)
        self.assertIn("(not the input drive.loop binds n_step or dt to)", msg)
        self.ir["drive"]["loop"]["n_step"] = "inputs.time.n"
        self.ir["drive"]["step"]["arguments"]["dx"] = "inputs.time.n"
        (msg,) = self.violations()
        self.assertIn("the dx argument is the interval of exchange 'e'", msg)

    def test_a_malformed_exchanges_block_is_the_operator_s(self) -> None:
        self.exchanges("exchanges: {e: 1}\n")
        (msg,) = self.violations()
        self.assertIn("(u) controlled_spec.md §6 Exchanges: the block is not", msg)


if __name__ == "__main__":
    unittest.main()

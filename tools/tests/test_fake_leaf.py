"""The workflow end to end over the sample Coriolis component, with scripted leaves and no model
(issue #816; `tools/tests/fake_leaf.py`)."""

from __future__ import annotations

import fcntl
import itertools
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pytest
import yaml

from tools import orchestration_runtime as ort
from tools import workflow_conductor as wc
from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
from tools.target_profile import load_target_profile
from tools.tests import fake_leaf, object_cache

HARNESS = "infrastructure/infra/harness/harness_fortran_cpu"
HARNESS_KEY = "infrastructure/harness_fortran_cpu@0.11.0"
NODE = "dynamics_shallow_water_source_2d_coriolis"
CORIOLIS = f"component/dynamics/shallow_water/{NODE}"
SAFE = f"component__{NODE}__0.2.1"
NODE_KEY = f"component/{NODE}@0.2.1"


def _fail(severity: str) -> str:
    return json.dumps({"verification_status": "fail", "issue_severity": severity,
                       "last_fail_reason": "the sign of one term", "findings": [
                           {"summary": "the sign of the v term is reversed"}]})


#: A case the review adds: `l0_general_f`'s inputs with a stronger rotation.
_REVIEW_CASE = {
    "case_id": "review_strong_f",
    "inputs": {"grid": {"ncomp": 3, "nx": 4, "ny": 3}, "f_0": 0.002, "f_j": 1.0e-4,
               "f_i": -3.0e-4, "test_profile_id": "dynamics_shallow_water_source_2d_coriolis_l0",
               "test_profile_version": "0.5.1"},
    "initial_state": {
        "U": ("max(0, 1 - abs(c - 0.5)) * (1 + 0.1 * (x + 0.5) + 0.05 * (y + 0.5)) + max(0, "
              "1 - abs(c - 1.5)) * (0.1 * (x + 0.5) - 0.2 * (y + 0.5)) + max(0, 1 - abs(c - "
              "2.5)) * (0.3 * (y + 0.5) - 0.05 * (x + 0.5))"),
        "S": -999},
    "derived": {"f": "take(inputs.f_0 + inputs.f_j * (y - 0.5) + inputs.f_i * (x - 0.5), 0, 0)"},
}


def _review_test(expr: str = "maxabs(is_hv * (final.S + f_cell * roll(initial.U, 1, 0, 0)))",
                 *, case: bool = True, test_id: str = "review_hv_source_sign_pass") -> dict:
    """A contract-form test of the `hv` source's sign on the case above: `S_3 = -f hu`."""
    return {
        **({"case": _REVIEW_CASE} if case else {}),
        "test": {"test_id": test_id, "expected_outcome": "pass",
                 "target_cases": ["review_strong_f" if case else "l0_general_f"],
                 "quantities": ["guard_pass", "hv_source_dev"]},
        "predicates": [
            {"test_id": test_id, "quantity": "guard_pass",
             "target_cases": ["review_strong_f" if case else "l0_general_f"], "per_case": True,
             "expr": "final.guard_pass", "op": "eq", "value": 1},
            {"test_id": test_id, "quantity": "hv_source_dev",
             "target_cases": ["review_strong_f" if case else "l0_general_f"], "per_case": True,
             "bind": {"f_cell": "inputs.f_0 + inputs.f_j * (y - 0.5) + inputs.f_i * (x - 0.5)",
                      "is_hv": "max(0, 1 - abs(c - 2.5))"},
             "expr": expr, "op": "le", "value": 1.0e-12}],
    }


def _tested(*tests: dict, **finding: str) -> str:
    """A review whose every finding carries a test: a `pass`, with `tested_findings`. `finding`
    replaces fields of the finding the tests are attached to."""
    return json.dumps({
        "verification_status": "pass", "issue_severity": "none", "last_fail_reason": None,
        "findings": [], "tested_findings": [{
            "summary": "the hv source takes the sign of the hu source",
            "clause": "controlled_spec.md §3, S_3 = -f hu",
            "input_condition": "a nonzero f and a nonzero hu",
            "affected_output": "the hv component of S",
            "predicted_observation": "S_3 = +f hu",
            **finding,
            "test": test} for test in tests]})


#: The test the sign fixtures fail, and a dispute of it (issue #816 W-4b).
_DISPUTE_TEST = "l0_pointwise_formula_pass"
_DISPUTE = [{"test_id": _DISPUTE_TEST, "clause": "controlled_spec.md §3, S_3 = -f hu",
             "reading": "the hv component of S is -f times hu"}]


#: Another finding than `_tested`'s (review round 3): the hu component, on a zero f.
_OTHER_FINDING = {"summary": "the hu source is nonzero where f is zero",
                  "clause": "controlled_spec.md §3, S_2 = f hv",
                  "input_condition": "f = 0 and a nonzero hv",
                  "affected_output": "the hu component of S",
                  "predicted_observation": "S_2 = hv"}


def _component_project(root: Path) -> Path:
    """A component test runs the repair and reuse scenarios with one thread.

    The full sample thread sweep runs in test_compile_to_validate. The seeded
    harness and its consumers must use the same profile for certification.
    """
    project = fake_leaf.make_project(root, HARNESS, CORIOLIS)
    # These scenarios exercise public judgments and repair routing. The full
    # chain, admitted-review-test and dispute-repair scenarios exercise the private suite.
    for spec in (HARNESS, CORIOLIS):
        shutil.rmtree(project / "spec" / spec / "verification")
    target = project / "spec/targets/fortran_cpu.yaml"
    profile = yaml.safe_load(target.read_text(encoding="utf-8"))
    profile["execution"] = {"threads_per_rank": 1}
    target.write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
    return project


def _certified_workspace(stage: str) -> Path:
    """Share only completed setup. Each test mutates its own workspace copy.

    All stages are built by the real CLI during this suite run. The reviewed
    fixture includes one admitted predicate on an existing case.
    """
    root = object_cache._root()
    entry = root / f"fake_leaf_{stage}_workspace"
    if entry.is_dir():
        return entry
    with open(entry.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not entry.is_dir():
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                project = _component_project(Path(tmp))
                script = {"fixture_cache": str(root / "fake-leaf-builds")}
                if stage == "harness":
                    spec, phase, extra = HARNESS, "validate", []
                else:
                    # Validate starts with the pristine component so its seed has a
                    # single pipeline, as after one uninterrupted run.
                    parent = {"source_review": "generate", "generate": "test_contract"}.get(
                        stage, "harness")
                    shutil.copytree(_certified_workspace(parent), project / "workspace")
                    spec, phase, extra = CORIOLIS, stage, ["--with-deps"]
                    if stage == "source_review":
                        script["reviews"] = {NODE_KEY: [_tested(_review_test(case=False))]}
                done = fake_leaf.run(project, f"spec/{spec}", phase, "--target", "fortran_cpu",
                                     *extra, script=script)
                if done.returncode != 0:
                    raise AssertionError(f"{spec} failed at {phase}:\n{done.stdout[-8000:]}")
                (project / "workspace").rename(entry)
    return entry


def _starts_after(stage: str, *, native_builds: bool = False):
    def mark(method):
        method.certified_workspace = stage
        method.native_builds = native_builds
        return method
    return mark


@pytest.mark.workflow_e2e
class FakeLeafTests(unittest.TestCase):
    #: The rows that run the harness's own chain: they assert on its leaves or its trees, or
    #: stop before Generate, where a closure reads its dependencies' interfaces alone. Every
    #: other row starts from a certified workspace.
    HARNESS_CHAIN_ROWS = frozenset({
        "test_compile_to_validate",
        "test_the_generator_is_shown_neither_the_test_contract_nor_tests_md",
        "test_a_harness_source_is_not_accepted_without_its_self_test",
        "test_a_run_that_ends_at_compile_passes",
        "test_a_spec_with_no_readable_interface_stops_at_compile"})

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if self._testMethodName in self.HARNESS_CHAIN_ROWS:
            self.project = fake_leaf.make_project(Path(tmp.name), HARNESS, CORIOLIS)
        else:
            self.project = _component_project(Path(tmp.name))
            method = getattr(self, self._testMethodName)
            seed = _certified_workspace(getattr(method, "certified_workspace", "harness"))
            shutil.copytree(seed, self.project / "workspace")
        # The rows that recompute a key in this process (`_phase_certified`,
        # `DerivationResolver`) ask the compiler's version through a per-process cache, which a
        # row of another file run earlier in the same worker may have filled under a mocked
        # `subprocess.run` (`test_build_runtime.RunSyntaxCheckTests`): the key then moves at
        # `toolchain.compiler_version` against what the workflow's own process stamped.
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    def _one(self, pattern: str) -> Path:
        found = sorted((self.project / "workspace").glob(pattern))
        self.assertEqual(len(found), 1, (pattern, found))
        return found[0]

    def _run(self, until: str, *args: str, **script: object) -> tuple[int, list[str], str]:
        """The run's return code, the leaves launched for the component, and its output."""
        method = getattr(self, self._testMethodName)
        if getattr(method, "native_builds", False):
            script["reuse_host_interpreter"] = True
        elif hasattr(method, "certified_workspace"):
            script["fixture_cache"] = str(object_cache._root() / "fake-leaf-builds")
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

    def _full_chain(self) -> str:
        """The default-profile run supplies both its certification and leaf-tree checks."""
        root = object_cache._root()
        entry = root / "sample-full-chain"
        with (root / "sample-full-chain.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not entry.exists():
                with tempfile.TemporaryDirectory(dir=root) as tmp:
                    project = fake_leaf.make_project(Path(tmp), HARNESS, CORIOLIS)
                    done = fake_leaf.run(project, f"spec/{CORIOLIS}", "validate",
                                         "--target", "fortran_cpu", "--with-deps")
                    self.assertEqual(done.returncode, 0, done.stdout[-8000:])
                    (project / "output").write_text(done.stdout, encoding="utf-8")
                    project.rename(entry)
        shutil.copytree(entry / "workspace", self.project / "workspace")
        return (entry / "output").read_text(encoding="utf-8")

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_compile_to_validate(self) -> None:
        out = self._full_chain()
        leaves = [line for line in out.splitlines() if line.startswith("[fake leaf]")]
        # Every operation a leaf called passed (`check_ir` judges the merged IR), and the launches
        # of the two producers alone asked for a shell (the launch's `shell` argument; the argv
        # it becomes is not composed here): the source's author tests it itself (W-2c).
        self.assertIn(f"[fake leaf] {NODE_KEY} generate.generate [True, True, True] shell", leaves)
        self.assertEqual([line for line in leaves if "False" in line], [])
        for line in leaves:
            self.assertEqual(line.endswith(" shell"),
                             "test_contract.generate" in line or "generate.generate" in line,
                             line)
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
        (harness_check,) = (self.project / "workspace").glob(
            "pipelines/infrastructure__harness_fortran_cpu__*/fortran_cpu/*/runs/*/*/private_verify.json")
        harness_record = json.loads(harness_check.read_text(encoding="utf-8"))
        self.assertTrue(harness_record["declared"])
        self.assertEqual(harness_record["status"], "pass")
        (review,) = self._metas("review/*/review_meta.json")
        (source,) = self._metas("source/*/source_meta.json")
        self.assertEqual((review["verification_status"], review["source_id"]),
                         ("pass", source["source_id"]))
        self.assertEqual(review["derivation_inputs"]["source"], source["output_hash"])

        # A second run of the certified node launches nothing.
        again = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "validate",
                              "--target", "fortran_cpu", "--with-deps",
                              script={"reuse_host_interpreter": True})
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
        code, leaves, out = self._run("validate", reuse_host_interpreter=True)
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify"])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        self.assertEqual(len(self._metas("source/*/source_meta.json")), 1)

    def _tree(self, out: str, node_key: str = NODE_KEY,
              step: str = "generate.generate") -> list[str]:
        """The files the first `step` launch of `node_key` found in its tree."""
        prefix = f"[fake tree] {node_key} {step} "
        return json.loads(next(line for line in out.splitlines()
                               if line.startswith(prefix))[len(prefix):])

    def test_the_generator_is_shown_neither_the_test_contract_nor_tests_md(self) -> None:
        """Row (e) of issue #816 W-2c: the default generator's tree holds the interface, the
        Controlled Spec and the dependency's compiled artifacts, and none of `tests.md`, the IR,
        the driver or an exemplar; its answer carries no development cases."""
        out = self._full_chain()
        tree = self._tree(out)
        for name in ("interface.yaml", "controlled_spec.md", "target_profile.json",
                     "harness_capabilities.json", "CONTRACT.md",
                     "deps/harness_fortran_cpu_model.o", "deps/harness_fortran_cpu_model.mod"):
            self.assertIn(name, tree)
        for name in tree:
            self.assertNotIn(name, ("tests.md", "spec.ir.yaml", "EXEMPLAR.md", "dev_cases.yaml"))
            self.assertNotIn("_runner", name)
            # The dependency's compiled artifacts, not its source.
            self.assertFalse(name.startswith("deps/") and name.endswith(".f90"), name)
        (source,) = sorted((self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/source/*"))
        self.assertFalse((source / "dev_cases.yaml").exists())
        meta = json.loads((source / "bundle_meta.json").read_text(encoding="utf-8"))
        self.assertNotIn("dev_cases", json.dumps(meta))
        # The harness producer is shown its IR and tests, and holds no `deps/` (it has no
        # dependency).
        harness_tree = self._tree(out, HARNESS_KEY)
        self.assertIn("spec.ir.yaml", harness_tree)
        self.assertFalse([name for name in harness_tree if name.startswith("deps/")])
        # Nor does any file's TEXT name a case of the contract: the control files `derive`
        # writes at the tree root and the host placed in `deps/` among them (review round 2,
        # B F1: a control file rendered with the contract's cases says `CASES ?= <ids>`).
        prefix = f"[fake tree text] {NODE_KEY} generate.generate "
        texts = json.loads(next(line for line in out.splitlines()
                                if line.startswith(prefix))[len(prefix):])
        self.assertIn("Makefile", texts)
        self.assertIn("deps/Makefile", texts)
        ir = yaml.safe_load(self._one(f"ir/{SAFE}/*/spec.ir.yaml").read_text(encoding="utf-8"))
        cases = [case["case_id"] for case in ir["case"]["test_case_set"]]
        self.assertTrue(cases)
        for name, text in texts.items():
            for case in cases:
                self.assertNotIn(case, text, name)

    @_starts_after("validate")
    def test_a_tests_md_edit_reuses_the_certified_source(self) -> None:
        """Row (b): an edit of `tests.md` re-derives the test contract, reviews the standing
        source against it and validates it again; no generator is launched."""
        tests = self.project / "spec" / CORIOLIS / "tests.md"
        tests.write_text(tests.read_text(encoding="utf-8") + "\n<!-- edited -->\n",
                         encoding="utf-8")
        # The default Generate binds the interface, not the test contract: it stays certified
        # while the contract is not (review round 1, R1-5).
        resolver = ort.DerivationResolver(
            self.project, target=load_target_profile(self.project, "fortran_cpu"))
        self.assertEqual([resolver.select(NODE_KEY, step).ok
                          for step in ("compile", "test_contract", "generate")],
                         [True, False, True])
        code, leaves, out = self._run("validate")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "source_review.verify"])
        self.assertEqual(len(self._metas("source/*/source_meta.json")), 1)
        self.assertEqual(len(self._metas("review/*/review_meta.json")), 2)
        self.assertEqual(len(sorted((self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json"))), 2)

    @_starts_after("validate")
    def test_a_run_over_another_contract_s_pipeline_records_its_own_lineage(self) -> None:
        """A `tests.md` edit and its revert: each run re-points to the pipeline the source was
        certified in, and that pipeline's `lineage.json` names the run's own IR, review and run
        even when every phase is skipped (the revert), so a revocation resolves this run's
        metas; and no pipeline it minted and never used is left (review round 1, R1-2)."""
        import re
        tests = self.project / "spec" / CORIOLIS / "tests.md"
        original = tests.read_text(encoding="utf-8")
        profile = load_target_profile(self.project, "fortran_cpu")
        for text, launched in ((original + "\n<!-- edited -->\n", True), (original, False)):
            tests.write_text(text, encoding="utf-8")
            code, leaves, out = self._run("validate")
            self.assertEqual(code, 0, out[-8000:])
            self.assertEqual(bool(leaves), launched, leaves)
            orch = re.findall(rf"spec=spec/{CORIOLIS} \S+ orch=(\S+)", out)[-1]
            (pipe,) = sorted((self.project / "workspace").glob(f"pipelines/{SAFE}/fortran_cpu/*"))
            ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "validate",
                                            target=profile)
            self.assertTrue(ok, cert)
            lineage = json.loads((pipe / "lineage.json").read_text(encoding="utf-8"))
            self.assertEqual({k: lineage[k] for k in ("ir_ref", "review_ref", "run_id")},
                             {k: cert[k] for k in ("ir_ref", "review_ref", "run_id")})
            # The run records the contract it was executed against: the lineage names only
            # the last (review round 2, Cluster 1).
            trial = json.loads((pipe / "runs" / cert["run_id"] / SAFE / "trial_meta.json")
                               .read_text(encoding="utf-8"))
            self.assertEqual(trial["ir_ref"], cert["ir_ref"])
            for step, meta in (
                    ("source_review", self.project / cert["review_ref"] / "review_meta.json"),
                    ("validate", pipe / "runs" / cert["run_id"] / SAFE / "validate_meta.json")):
                self.assertEqual(ort._revocable_stage_meta_path(
                    self.project, orch, node_key=NODE_KEY, step=step), meta)

    @_starts_after("validate")
    def test_a_source_regenerated_byte_identical_keeps_its_build(self) -> None:
        """A certified node's `tests.md` is edited and the review of the standing source finds a
        `major`: the resume regenerates the same bytes. The standing build's key binds those
        bytes, so Build is skipped onto it and the validation launches over it: the chain binds
        by output hash, and a source id the build does not name refuses nothing (review round
        2, Cluster 1)."""
        tests = self.project / "spec" / CORIOLIS / "tests.md"
        tests.write_text(tests.read_text(encoding="utf-8") + "\n<!-- edited -->\n",
                         encoding="utf-8")
        code, _, out = self._run("validate", reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        first, second = self._metas("source/*/source_meta.json")
        self.assertEqual(first["output_hash"], second["output_hash"])
        (binary,) = self._metas("binary/*/binary_meta.json")
        profile = load_target_profile(self.project, "fortran_cpu")
        ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "build", target=profile)
        self.assertTrue(ok, cert)
        self.assertEqual(cert["binary_id"], binary["binary_id"])

    @_starts_after("validate")
    def test_a_rederive_into_a_fresh_pipeline_validates_over_the_standing_build(self) -> None:
        """A byte-identical source regenerated into the certified pipeline (`--rederive
        generate`), then a rederive of the contract, the source and the validation into a
        fresh pipeline: the standing build is skipped onto, and the validation launches over it
        although the source it was built from has another id (review round 2, Cluster 1)."""
        code, _, out = self._run("generate", "--rederive", "generate")
        self.assertEqual(code, 0, out[-8000:])
        code, _, out = self._run("validate", "--rederive", "test_contract,generate,validate")
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("conductor_error", out)
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)

    @_starts_after("validate")
    def test_a_run_stopped_before_build_names_no_other_contract_s_binary(self) -> None:
        """A certified node's `tests.md` is edited and the run stops at `source_review`: it
        re-points to the pipeline the source was certified in, and that pipeline's lineage
        names no binary and no run, because both are the other contract's; so a revocation of
        the validation resolves nothing (review round 2, Cluster 1)."""
        import re
        tests = self.project / "spec" / CORIOLIS / "tests.md"
        tests.write_text(tests.read_text(encoding="utf-8") + "\n<!-- edited -->\n",
                         encoding="utf-8")
        code, _, out = self._run("source_review")
        self.assertEqual(code, 0, out[-8000:])
        orch = re.findall(rf"spec=spec/{CORIOLIS} \S+ orch=(\S+)", out)[-1]
        (pipe,) = sorted((self.project / "workspace").glob(f"pipelines/{SAFE}/fortran_cpu/*"))
        lineage = json.loads((pipe / "lineage.json").read_text(encoding="utf-8"))
        self.assertEqual((lineage.get("binary_id"), lineage.get("run_id")), (None, None),
                         lineage)
        self.assertIsNone(ort._revocable_stage_meta_path(
            self.project, orch, node_key=NODE_KEY, step="validate"))

    @_starts_after("validate")
    def test_a_re_point_drops_the_ids_of_the_pipeline_it_leaves(self) -> None:
        """A run adopts the certified IR and its pipeline P with all its ids (`prepare_node`),
        then Generate selects a newer byte-identical source in another pipeline Q, whose build
        and run were made for another contract, and re-points there: the binary and run ids P
        gave the run are not carried into Q's `lineage.json`, so a revocation of this run's
        build or validation resolves nothing rather than the other contract's (issue #816
        W-2c, review round 3: the id reset of `_adopt_certified_refs`)."""
        import re
        tests = self.project / "spec" / CORIOLIS / "tests.md"
        original = tests.read_text(encoding="utf-8")
        tests.write_text(original + "\n<!-- edited -->\n", encoding="utf-8")
        # Another contract, and other source bytes in a fresh pipeline Q, built and run there.
        code, _, out = self._run("validate", "--rederive", "generate",
                                 append={NODE_KEY: "\n! another source\n"})
        self.assertEqual(code, 0, out[-8000:])
        tests.write_text(original, encoding="utf-8")
        code, _, out = self._run("source_review")
        self.assertEqual(code, 0, out[-8000:])
        orch = re.findall(rf"spec=spec/{CORIOLIS} \S+ orch=(\S+)", out)[-1]
        profile = load_target_profile(self.project, "fortran_cpu")
        ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "generate",
                                        target=profile)
        self.assertTrue(ok, cert)
        pipe = self.project / cert["pipeline_ref"]
        self.assertEqual(len(list(pipe.parent.iterdir())), 2)
        lineage = json.loads((pipe / "lineage.json").read_text(encoding="utf-8"))
        self.assertEqual(lineage["source_id"], cert["source_id"])
        self.assertEqual((lineage.get("binary_id"), lineage.get("run_id")), (None, None),
                         lineage)
        for step in ("build", "validate"):
            self.assertIsNone(ort._revocable_stage_meta_path(
                self.project, orch, node_key=NODE_KEY, step=step), step)

    @_starts_after("test_contract")
    def test_a_generator_on_a_host_that_cannot_run_the_target_is_asked_to_build_alone(
            self) -> None:
        """A `generate` rederive on a host whose `sites.yaml` says its local site does not run
        the target's class: the wrapper context freezes why, and the conductor puts that
        reason on the generator's launch request, whose prompt then asks for a build and a
        link alone (issue #816 W-2c, review round 3). The first run certifies the closure
        under the default site: a run that reaches Validate is refused before any phase on such
        a host (`target_profile_invalid`: the class is not executed at the site)."""
        code, _, out = self._run("generate")
        self.assertEqual(code, 0, out[-8000:])
        (self.project / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1, "sites": {"local": {"executes": ["gpu"]}}}), encoding="utf-8")
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "generate",
                             "--target", "fortran_cpu", "--rederive", "generate")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        (request,) = [r for r in self._requests() if r.get("node_key") == NODE_KEY
                      and (r.get("step"), r.get("substep")) == ("generate", "generate")
                      and r.get("run_unavailable")]
        self.assertIn("is not executed at site local", request["run_unavailable"])
        (prompt,) = (self.project / "workspace").glob(
            f"orchestrations/*/launches/{request['agent_run_id']}.prompt.txt")
        text = prompt.read_text(encoding="utf-8")
        self.assertIn(f"do not run them: {request['run_unavailable']}.", text)
        # ... and its finish condition asks for tests that build and link, not that pass.
        self.assertIn("return ok and your own tests build and link — end your turn", text)
        self.assertNotIn("your own tests pass", text)

    @_starts_after("validate", native_builds=True)
    def test_a_regenerated_dependency_rebuilds_its_consumer_without_regenerating_it(self) -> None:
        """Row (c): the harness's source is regenerated (its `tests.md` moved, and its producer
        writes other bytes); the component is built and validated again, and no leaf of the
        component is launched."""
        tests = self.project / "spec" / HARNESS / "tests.md"
        tests.write_text(tests.read_text(encoding="utf-8") + "\n<!-- edited -->\n",
                         encoding="utf-8")
        code, leaves, out = self._run("validate", append={HARNESS_KEY: "\n! regenerated\n"})
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn(f"[fake leaf] {HARNESS_KEY} generate.generate", out)
        self.assertEqual(leaves, [])
        self.assertEqual(len(self._metas("source/*/source_meta.json")), 1)
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 2)
        self.assertEqual(len(sorted((self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json"))), 2)

    @_starts_after("test_contract", native_builds=True)
    def test_the_wrapper_s_compile_compiles_the_model(self) -> None:
        """The default-shape wrapper's `compile` builds the bundle's model to objects, so a
        model that does not compile is not ok there (review round 1, R1-5)."""
        code, _, out = self._run("generate", append={NODE_KEY: "\nthis is not a statement\n"})
        self.assertNotEqual(code, 0)
        prefix = f"[fake leaf] {NODE_KEY} generate.generate "
        first = next(line for line in out.splitlines() if line.startswith(prefix))
        self.assertEqual(json.loads(first[len(prefix):].split("]")[0].lower() + "]")[1], False,
                         first)

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_a_harness_source_is_not_accepted_without_its_self_test(self) -> None:
        """Row (d): the harness shape still self-tests, and a producer that never ran
        `self_test` is refused (`self_test_unmet`)."""
        code, _, out = self._run("generate", no_self_test=[HARNESS_KEY], reuse_host_interpreter=True)
        self.assertNotEqual(code, 0)
        self.assertIn("self_test_unmet", out)
        self.assertIn(f"[fake leaf] {HARNESS_KEY} generate.generate [True, True, True]", out)
        self.assertNotIn(f"[fake leaf] {NODE_KEY} generate.generate", out)

    @_starts_after("harness")
    def test_a_minor_finding_repairs_the_source_and_reviews_it_again(self) -> None:
        """In `dev`, whose other reopens of an earlier phase end the run. The reviewed source
        is not revoked (issue #816 W-4a): its review's record asks for the repair, and the
        repair names it as its parent."""
        code, leaves, out = self._run("build", reviews={NODE_KEY: [_fail("minor")]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, [
            "test_contract.generate", "test_contract.verify", "generate.generate",
            "source_review.verify", "generate.generate", "source_review.verify"])
        reviews = self._metas("review/*/review_meta.json")
        self.assertEqual([m["verification_status"] for m in reviews], ["fail", "pass"])
        self.assertIn("1. the sign of the v term is reversed", reviews[0]["last_fail_reason"])
        first, second = self._metas("source/*/source_meta.json")
        self.assertEqual((first["verification_status"], second["verification_status"]),
                         ("pass", "pass"))
        self.assertEqual([m["source"] for m in reviews],
                         [first["output_hash"], second["output_hash"]])
        self.assertEqual(second["repair_of"]["source_id"], first["source_id"])
        self.assertEqual(second["repair_of"]["output_hash"], first["output_hash"])
        self.assertIn("/review/", second["repair_of"]["record"])

    @_starts_after("test_contract")
    def test_a_major_finding_ends_the_run_and_its_record_asks_the_repair(self) -> None:
        code, leaves, out = self._run("build", reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertEqual(leaves[-1], "source_review.verify")
        self.assertIn("dev_verify_major", out)
        (source,) = self._metas("source/*/source_meta.json")
        self.assertEqual(source["verification_status"], "pass")
        (review,) = self._metas("review/*/review_meta.json")
        self.assertIn("1. the sign of the v term is reversed", review["last_fail_reason"])
        self.assertEqual(review["source"], source["output_hash"])
        self.assertEqual(self._metas("binary/*/binary_meta.json"), [])
        # A resume repairs the source with the finding; nothing puts the rejected one to a
        # second reviewer.
        code, leaves, out = self._run("build", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        (repair,) = self._repairs()
        self.assertIn("1. the sign of the v term is reversed", repair["repair_findings"])
        _parent, repaired = self._metas("source/*/source_meta.json")
        self.assertEqual(repaired["repair_of"]["source_id"], source["source_id"])

    @_starts_after("test_contract")
    def test_a_resume_repairs_the_finding_that_stopped_the_run(self) -> None:
        """A `minor` and then a `major`: the resume carries the second, not the first, which
        the review of the first source still names."""
        other = _fail("major").replace("the sign of the v term is reversed", "the factor is doubled")
        code, _, out = self._run("build", reviews={NODE_KEY: [_fail("minor"), other]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        code, _, out = self._run("build", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        _first, last = sorted(self._repairs(), key=lambda r: r["source_id"])
        self.assertIn("the factor is doubled", last["repair_findings"])
        self.assertNotIn("the sign of the v term", last["repair_findings"])

    @_starts_after("harness")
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

    # --- issue #816 W-4a: a failure's record asks for the repair -------------------------

    def _sources(self) -> list[dict]:
        return self._metas("source/*/source_meta.json")

    def _chain(self, source_id: str) -> int:
        """The length of the `repair_of` chain ending at `source_id`, as the budget counts it
        (`Conductor._repair_chain_length`, which reads nothing of the conductor)."""
        (path,) = (self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/source/{source_id}/source_meta.json")
        return wc.Conductor._repair_chain_length(None, path)  # type: ignore[arg-type]

    def _verdicts(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(
                f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json"))]

    def _assert_repair_of(self, repaired: dict, parent: dict, findings: str) -> None:
        import hashlib
        self.assertEqual((repaired["repair_of"]["source_id"], repaired["repair_of"]["output_hash"]),
                         (parent["source_id"], parent["output_hash"]))
        self.assertEqual(repaired["repair_of"]["feedback_sha256"],
                         hashlib.sha256(findings.encode("utf-8")).hexdigest())

    @_starts_after("test_contract")
    def test_a_source_that_fails_a_test_is_repaired_from_the_failed_cases(self) -> None:
        """Row (a): a source with the sign of one term reversed fails Validate's tests; in
        `dev` too, the failure routes to Generate's repair, told the failed tests' cases, their
        inputs, predicates and values and nothing of the tests that passed. The parent is not
        revoked, and the repair names it."""
        code, leaves, out = self._run("validate", bundles={NODE_KEY: ["bundle_sign.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 2)
        failed, passed = self._verdicts()
        self.assertEqual((failed["self_verdict"], passed["self_verdict"]), ("fail", "pass"))
        (repair,) = self._repairs()
        notice = repair["repair_findings"]
        self.assertTrue(notice.startswith("[execute fail: verdict]"), notice)
        for test in failed["per_test"]:
            line = f"- test {test['test_id']}\n"
            if test["status"] == "fail":
                self.assertIn(line, notice)
            else:
                self.assertNotIn(line, notice)
                self.assertNotIn(test["test_id"], notice)
        self.assertIn('  case l0_row_f: inputs {"f_0": 0.0001, ', notice)
        self.assertIn("    pointwise_max_dev: maxabs(final.S - f_cell", notice)
        self.assertIn("; actual ", notice)
        parent, repaired = self._sources()
        self.assertEqual(parent["verification_status"], "pass")
        self.assertNotIn("repair_of", parent)
        self._assert_repair_of(repaired, parent, notice)
        self.assertIn("/runs/", repaired["repair_of"]["record"])
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([t["source"] for t in trial],
                         [parent["output_hash"], repaired["output_hash"]])
        self.assertEqual(len({t["contract"] for t in trial}), 1)

    @_starts_after("test_contract")
    def test_a_resume_after_a_failed_run_repairs_the_same_parent(self) -> None:
        """Row (b): the driver dies right after the run records the failure; a `--resume`
        repairs the same parent with the same notice, and the chain is one repair long."""
        code, _, out = self._run("validate", bundles={NODE_KEY: ["bundle_sign.json"]},
                                 die_after={NODE_KEY: "validate_fail"})
        self.assertNotEqual(code, 0)
        self.assertIn("driver dies after a failed run", out)
        self.assertEqual(self._repairs(), [])
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 1)
        (repair,) = self._repairs()
        (trial, *_rest) = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual(repair["repair_findings"], trial["failure_excerpt"])
        parent, repaired = self._sources()
        self._assert_repair_of(repaired, parent, repair["repair_findings"])
        # One repair long: the resume neither added a link nor started a new chain (U4e).
        self.assertEqual((self._chain(parent["source_id"]), self._chain(repaired["source_id"])),
                         (0, 1))

    @_starts_after("test_contract")
    def test_a_resume_after_a_failed_review_repairs_each_finding_once(self) -> None:
        """Row (c): the same over a review's finding without a test. The resume repairs the
        parent the stopped run reviewed; a second finding on the repair is repaired from the
        repair, and each repair holds the digest of its own findings."""
        other = _fail("minor").replace("the sign of the v term is reversed",
                                       "the factor is doubled")
        code, _, out = self._run("build", reviews={NODE_KEY: [_fail("minor")]},
                                 die_after={NODE_KEY: "review_fail"})
        self.assertNotEqual(code, 0)
        self.assertIn("driver dies after a failed review", out)
        code, leaves, out = self._run("build", "--resume", reviews={NODE_KEY: [other]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 2)
        first, second = sorted(self._repairs(), key=lambda r: r["source_id"])
        self.assertIn("the sign of the v term", first["repair_findings"])
        self.assertIn("the factor is doubled", second["repair_findings"])
        parent, repaired, again = self._sources()
        self._assert_repair_of(repaired, parent, first["repair_findings"])
        self._assert_repair_of(again, repaired, second["repair_findings"])
        self.assertNotEqual(repaired["repair_of"]["feedback_sha256"],
                            again["repair_of"]["feedback_sha256"])

    @_starts_after("test_contract")
    def test_a_source_failing_every_repair_spends_the_budget_and_a_resume_runs_nothing(
            self) -> None:
        """Row (d): a source repaired three times fails each time; the run stops with
        `retry_budget_exhausted`, and a `--resume` stops the same way without a launch."""
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"] * (1 + wc.MAX_ATTEMPTS_PER_PHASE)})
        self.assertNotEqual(code, 0)
        self.assertIn("retry_budget_exhausted", out)
        self.assertEqual(leaves.count("generate.generate"), 1 + wc.MAX_ATTEMPTS_PER_PHASE)
        sources = self._sources()
        for parent, repaired in itertools.pairwise(sources):
            self.assertEqual(repaired["repair_of"]["source_id"], parent["source_id"])
        code, leaves, out = self._run("validate", "--resume")
        self.assertNotEqual(code, 0)
        self.assertIn("retry_budget_exhausted", out)
        self.assertEqual(leaves, [])
        self.assertEqual(len(self._sources()), 1 + wc.MAX_ATTEMPTS_PER_PHASE)

    @_starts_after("harness")
    def test_a_contract_fixed_after_the_budget_certifies_the_same_source(self) -> None:
        """Row (e): the contract states the opposite sign, so the correct source fails until
        the budget is spent; the contract re-derived with the predicate fixed validates the
        same source under its own key, with no launch of the generator."""
        code, _, out = self._run(
            "validate", contracts={NODE_KEY: ["contract_sign.yaml"]})
        self.assertNotEqual(code, 0)
        self.assertIn("retry_budget_exhausted", out)
        last = self._sources()[-1]
        code, leaves, out = self._run("validate", "--rederive", "test_contract")
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("generate.generate", leaves)
        self.assertIn("test_contract.generate", leaves)
        self.assertEqual(self._sources()[-1]["source_id"], last["source_id"])
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual((trial[-1]["status"], trial[-1]["source"]),
                         ("pass", last["output_hash"]))
        self.assertNotEqual(trial[-1]["contract"], trial[0]["contract"])

    @_starts_after("test_contract")
    def test_a_source_failing_a_review_s_test_is_repaired_under_the_same_revision(self) -> None:
        """Row (f): the review's test is admitted and published, the wrong-sign source fails
        it, and the repair passes it under the same revision, which stands."""
        code, leaves, out = self._run("validate", reviews={NODE_KEY: [_tested(_review_test())]},
                                      bundles={NODE_KEY: ["bundle_sign.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 2)
        _ir, meta = self._revision()
        self.assertNotEqual(meta.get("verification_status"), "revoked")
        failed, passed = self._verdicts()
        self.assertEqual(
            [{t["test_id"]: t["status"] for t in v["per_test"]}["review_hv_source_sign_pass"]
             for v in (failed, passed)], ["fail", "pass"])
        (repair,) = self._repairs()
        self.assertIn("- test review_hv_source_sign_pass (clause: controlled_spec.md §3, "
                      "S_3 = -f hu)\n", repair["repair_findings"])
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual({t["contract"] for t in trial}, {meta["output_hash"]})

    @_starts_after("test_contract")
    def test_a_repair_revoked_by_its_run_is_resumed_as_the_same_repair(self) -> None:
        """Round 2 (V3): a source fails a test; its repair crashes at run time, which revokes
        it (with no findings) and stops the run. A `--resume` re-attempts the same repair: the
        source it writes names the first source as its parent, so the chain is one repair
        long, as the crashed repair's was — the real resolver's answer carries the revoked
        source's `repair_of`."""
        code, _, out = self._run("validate",
                                 bundles={NODE_KEY: ["bundle_sign.json", "bundle_crash.json"]})
        self.assertNotEqual(code, 0)
        code, _, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        first, crashed, resumed = self._sources()
        self.assertEqual(crashed["verification_status"], "revoked")
        for repair in (crashed, resumed):
            self.assertEqual(repair["repair_of"]["source_id"], first["source_id"])
        self.assertEqual(self._chain(resumed["source_id"]), 1)

    @_starts_after("validate")
    def test_a_validation_whose_latest_run_failed_runs_again(self) -> None:
        """Round 3 (W1), the Validate half of V2: a validation passed, and a later run of the
        same source and contract failed its tests (planted: the newest run copied under the
        next id with its record turned into a test failure and its `validate_meta.json`
        dropped). The next run does not skip on the older `pass`: Validate runs again
        (`phase_failed_record_rerun` for `validate`), and the run after that skips."""
        last = max((self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*"))
        stem, seq = last.name.rsplit("_", 1)
        planted = last.parent / f"{stem}_{int(seq) + 1:03d}"
        shutil.copytree(last, planted)
        node = planted / SAFE
        for f in node.iterdir():
            if f.name not in ("trial_meta.json", "verdict.json"):
                shutil.rmtree(f) if f.is_dir() else f.unlink()
        for name, update in (("trial_meta.json", {"status": "fail",
                                                  "failure_excerpt": "a planted notice"}),
                             ("verdict.json", {"self_verdict": "fail",
                                               "failure_class": "physics_fail"})):
            doc = json.loads((node / name).read_text(encoding="utf-8"))
            (node / name).write_text(json.dumps({**doc, **update}), encoding="utf-8")
        code, _, out = self._run("validate")
        self.assertEqual(code, 0, out[-8000:])
        reruns = [line for line in out.splitlines() if "phase_failed_record_rerun" in line]
        self.assertTrue(any('"phase": "validate"' in line for line in reruns), reruns)
        code, leaves, out = self._run("validate")
        self.assertEqual((code, leaves), (0, []), out[-8000:])

    @_starts_after("validate")
    def test_a_repair_returning_the_same_bytes_is_reviewed_again(self) -> None:
        """Round 2 (V2): a forced review of a certified source fails and stops the run; the next
        run repairs it, and the repair returns the same bytes, so the review's key is the one
        an older `pass` certified. The latest record of the pair is the `fail`, so the review
        runs again rather than skip on the older pass and certify an unrepaired source."""
        code, _, out = self._run("validate", "--rederive", "source_review",
                                 reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        code, leaves, out = self._run("validate")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        first, repaired = self._sources()
        self.assertEqual(first["output_hash"], repaired["output_hash"])
        self.assertIn("phase_failed_record_rerun", out)

    def _revision(self) -> tuple[dict, dict]:
        """The contract revision of the run: its `spec.ir.yaml` and its `ir_meta.json`."""
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        (meta,) = [m for m in metas if m.get("revision_of")]
        ir = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / meta["ir_id"]
                             / "spec.ir.yaml").read_text(encoding="utf-8"))
        return ir, meta

    @_starts_after("test_contract")
    def test_a_tested_finding_is_published_as_a_revision_that_validate_runs(self) -> None:
        """Rows (a) and (g) of issue #816 W-3: the test is admitted, the revision published under
        the base's key, Validate runs it, and the correct source passes it; a second run launches
        nothing and stands on the revision."""
        private = Path("spec") / CORIOLIS / "verification"
        shutil.copytree(fake_leaf.FRAMEWORK / "sample" / private, self.project / private)
        code, leaves, out = self._run("validate", reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[-3:], ["generate.generate", "source_review.verify",
                                       "source_review.confirm"])
        ir, meta = self._revision()
        base = json.loads((self.project / "workspace" / "ir" / SAFE / meta["revision_of"]
                           / "ir_meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["derivation_key"], base["derivation_key"])
        self.assertNotEqual(meta["output_hash"], base["output_hash"])
        (test,) = [t for t in ir["io_contract"]["tests"] if t.get("origin") == "review"]
        self.assertEqual((test["test_id"], test["clause"]),
                         ("review_hv_source_sign_pass", "controlled_spec.md §3, S_3 = -f hu"))
        self.assertIn("review_strong_f", [c["case_id"] for c in ir["case"]["test_case_set"]])
        (provenance,) = meta["review_tests"]
        self.assertEqual(provenance["predicted_observation"], "S_3 = +f hu")
        verdict = json.loads(self._one(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json").read_text(
                encoding="utf-8"))
        status = {t["test_id"]: t["status"] for t in verdict["per_test"]}
        self.assertEqual(status["review_hv_source_sign_pass"], "pass")
        # The private suite is calibrated and scored against the revision. Row (i), that a
        # suite id can never take the `review_` prefix, is `private_suite.check`'s refusal,
        # pinned in `test_private_suite` (no suite of the corpus holds such an id, so a run
        # cannot show it).
        record = json.loads(self._one(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/private_verify.json").read_text(
                encoding="utf-8"))
        self.assertEqual(record["status"], "pass", record)
        (review,) = self._metas("review/*/review_meta.json")
        self.assertEqual(review["contract_revision"], meta["ir_id"])
        # The review's key holds the revision's cases, its own test's case among them.
        self.assertEqual(review["derivation_inputs"]["cases"], ort._contract_cases_digest(
            self.project, f"workspace/ir/{SAFE}/{meta['ir_id']}", NODE_KEY))
        # (g) The same inputs again: the review and the revision are reused, nothing launched.
        again = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "validate",
                              "--target", "fortran_cpu", "--with-deps")
        self.assertEqual(again.returncode, 0, again.stdout[-8000:])
        self.assertNotIn("[fake leaf]", again.stdout)

    @_starts_after("test_contract")
    def test_a_source_that_fails_an_admitted_test_fails_validate(self) -> None:
        """Row (b): the test is admitted and published, and the source does not meet it (here
        the predicate states the opposite sign, so the correct source fails): `Validate` judges
        it as any other test of the contract. Its failure asks for a repair of the source
        (issue #816 W-4a), which fails the same way until the budget of repairs is spent."""
        wrong = _review_test("maxabs(is_hv * (final.S - f_cell * roll(initial.U, 1, 0, 0)))")
        code, leaves, out = self._run("validate", reviews={NODE_KEY: [_tested(wrong)]})
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertIn("source_review.confirm", leaves)
        self.assertIn("retry_budget_exhausted", out)
        self.assertEqual(leaves.count("generate.generate"), 1 + wc.MAX_ATTEMPTS_PER_PHASE)
        self._revision()
        verdicts = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(
                f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json"))]
        self.assertEqual(len(verdicts), 1 + wc.MAX_ATTEMPTS_PER_PHASE)
        for verdict in verdicts:
            status = {t["test_id"]: t["status"] for t in verdict["per_test"]}
            self.assertEqual(status["review_hv_source_sign_pass"], "fail")

    @_starts_after("generate")
    def test_a_refused_test_is_revised_and_then_admitted(self) -> None:
        """Row (c): the test reviewer refuses, the reviewer's warm turn carries the reason, and
        the revised test is admitted and published."""
        code, leaves, out = self._run(
            "source_review", reviews={NODE_KEY: [_tested(_review_test()),
                                                 _tested(_review_test())]},
            confirms={NODE_KEY: [["refuse"], ["accept"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[-4:], ["source_review.verify", "source_review.confirm",
                                       "source_review.verify", "source_review.confirm"])
        (turn,) = [r for r in self._requests()
                   if r.get("repair_reason") == ort.SOURCE_REVIEW_PROPOSAL_REPAIR_REASON]
        # The reason the test reviewer gave reaches the reviewer, under the revision turn's
        # own scope paragraph, not the schema repair's.
        self.assertIn("scripted refuse", turn["repair_findings"])
        self.assertIn(ort.WORKSHOP_PROPOSAL_SCOPE_PARAGRAPH, turn["launch_prompt_full"])
        self.assertNotIn(ort.PURE_REPAIR_SCOPE_PARAGRAPH, turn["launch_prompt_full"])
        # And the proposal turn's own instruction slot (review round 4).
        self.assertIn(ort.WORKSHOP_VERDICT_REPAIR_PROPOSAL_SLOTS["repair_instruction"],
                      turn["launch_prompt_full"])
        # The test reviewer is not shown the finding's summary (Q3), which quotes the source.
        confirms = [r for r in self._requests() if r.get("substep") == "confirm"]
        self.assertEqual(len(confirms), 2)
        for request in confirms:
            proposals = json.loads(request["pure_context"]["proposals_document"])
            self.assertEqual([sorted(p) for p in proposals],
                             [["affected_output", "clause", "finding", "input_condition",
                               "predicted_observation", "test"]])
        self._revision()
        (confirm,) = self._metas("review/*/confirm_meta.json")
        self.assertEqual([d["decision"] for d in confirm["decisions"]],
                         ["accept"])
        self.assertEqual([d["decision"] for d in confirm["earlier"][0]["decisions"]],
                         ["refuse"])

    @_starts_after("test_contract")
    def test_a_test_refused_on_every_submission_reopens_its_finding(self) -> None:
        """Row (d): the test refused on each of its three submissions (two revisions,
        decision 6) exhausts the reviewer's revisions; the finding stays open as a
        blocking `minor` one and goes to the generator, and no revision is published. Row (e)
        is the same path seen from the host's side (C3): a sign finding whose predicate reads
        the magnitude alone is the test reviewer's to refuse, and the finding stays open."""
        magnitude = _review_test("maxabs(is_hv * (abs(final.S) - abs(f_cell * roll(initial.U, 1, "
                                 "0, 0))))")
        _, leaves, out = self._run(
            "source_review", reviews={NODE_KEY: [_tested(magnitude)] * 3},
            confirms={NODE_KEY: [["refuse"]] * 3})
        self.assertEqual(leaves.count("source_review.confirm"), 3, out[-8000:])
        repairs = [r for r in self._repairs() if r["substep"] == "generate"]
        self.assertTrue(repairs, out[-8000:])
        self.assertIn("the hv source takes the sign of the hu source",
                      json.dumps(repairs[0]["repair_findings"]))
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual([m for m in metas if m.get("revision_of")], [])

    @_starts_after("test_contract")
    def test_a_finding_dropped_on_the_revision_turn_stands_open(self) -> None:
        """Review round 1: after its test is refused, the reviewer answers with a bare `pass`.
        The finding of its earlier verdict is put back as an open finding, so the review fails
        `minor` and the source is repaired; nothing is published."""
        passing = json.dumps({"verification_status": "pass", "issue_severity": "none",
                              "last_fail_reason": None, "findings": []})
        _, leaves, out = self._run(
            "source_review", reviews={NODE_KEY: [_tested(_review_test()), passing]},
            confirms={NODE_KEY: [["refuse"]]})
        self.assertEqual(leaves.count("source_review.confirm"), 1, out[-8000:])
        repairs = [r for r in self._repairs() if r["substep"] == "generate"]
        self.assertTrue(repairs, out[-8000:])
        self.assertIn("the hv source takes the sign of the hu source",
                      json.dumps(repairs[0]["repair_findings"]))
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual([m for m in metas if m.get("revision_of")], [])

    @_starts_after("generate")
    def test_a_test_reviewer_with_no_valid_decisions_reviews_the_source_again(self) -> None:
        """The test reviewer's document never passes its schema: the review is not concluded,
        its record says `source_review_verdict_schema_violation`, and the review runs again
        (that category's route) rather than publishing or passing."""
        code, leaves, out = self._run(
            "source_review", reviews={NODE_KEY: [_tested(_review_test())]},
            confirms={NODE_KEY: ["not a decisions document"] * 8})
        self.assertEqual(code, 0, out[-8000:])
        first = leaves.index("source_review.confirm")
        self.assertIn("source_review.verify", leaves[first:])
        # The failed review's record names the category whose route runs the review again.
        self.assertEqual(
            [(m["result"], m["failure_category"])
             for m in self._metas("review/*/verdict_meta.json")],
            [("fail", wc.SOURCE_REVIEW_VERDICT_SCHEMA_VIOLATION), ("pass", None)])
        self.assertIn("[phase   ] source_review (attempt 2)", out)
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual([m for m in metas if m.get("revision_of")], [])

    @_starts_after("generate")
    def test_a_test_the_contract_refuses_is_returned_without_a_test_review(self) -> None:
        """Row (f): a proposal the static gate refuses (here its test id lacks the reserved
        prefix) returns to the reviewer in a warm turn before any test reviewer is launched."""
        bad = _review_test(test_id="hv_source_sign_pass")
        code, leaves, out = self._run(
            "source_review", reviews={NODE_KEY: [_tested(bad), _tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[-3:], ["source_review.verify", "source_review.verify",
                                       "source_review.confirm"])
        (turn,) = [r for r in self._requests()
                   if r.get("repair_reason") == ort.SOURCE_REVIEW_PROPOSAL_REPAIR_REASON]
        self.assertIn("review_", turn["repair_findings"])

    @_starts_after("source_review")
    def test_a_revision_of_predicates_alone_keeps_the_review_s_key(self) -> None:
        """Row (h): a test over a case the contract has adds predicates and no case. The
        review is stamped with the revision's `cases` member, and a second run reuses it."""
        ir, meta = self._revision()
        base = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / meta["revision_of"]
                               / "spec.ir.yaml").read_text(encoding="utf-8"))
        self.assertEqual(ir["case"], base["case"])
        self.assertNotEqual(ir["io_contract"]["predicates"], base["io_contract"]["predicates"])
        (review,) = self._metas("review/*/review_meta.json")
        self.assertEqual(review["derivation_inputs"]["cases"], ort._contract_cases_digest(
            self.project, f"workspace/ir/{SAFE}/{meta['ir_id']}", NODE_KEY))
        again = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "source_review",
                              "--target", "fortran_cpu", "--with-deps")
        self.assertEqual(again.returncode, 0, again.stdout[-8000:])
        self.assertNotIn("[fake leaf]", again.stdout)

    @_starts_after("source_review")
    def test_a_contract_re_derived_without_the_review_s_tests_reviews_the_source_again(
            self) -> None:
        """A TestContract re-derived under its own key (here `--rederive test_contract`; a
        framework bump does the same) is the base again, without the review's tests. The
        review's key holds those tests, so it moves: the review runs again and its test is put
        back, rather than Validate certifying without it."""
        code, leaves, out = self._run("validate", "--rederive", "test_contract",
                                      reviews={NODE_KEY: [_tested(_review_test(case=False))]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("source_review.verify", leaves)
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual(len([m for m in metas if m.get("revision_of")]), 2)
        verdict = json.loads(self._one(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json").read_text(
                encoding="utf-8"))
        self.assertIn("review_hv_source_sign_pass",
                      {t["test_id"] for t in verdict["per_test"]})

    @_starts_after("test_contract")
    def test_a_review_resumed_after_its_tests_were_published_keeps_them(self) -> None:
        """Review round 2 (U1): the driver dies right after the revision is published and
        before the review is recorded. The resumed review, over the revision, proposes the same
        test; the contract already holds it, so it is not published again, and the source it
        already passes is not sent to repair."""
        test = _review_test(case=False)
        code, _, out = self._run("source_review", die_after_publication=True,
                                 reviews={NODE_KEY: [_tested(test)]})
        self.assertEqual(code, 17, out[-8000:])
        self.assertIn("driver dies after publishing", out)
        code, leaves, out = self._run("validate", "--resume",
                                      reviews={NODE_KEY: [_tested(test)]})
        self.assertEqual(code, 0, out[-8000:])
        # The held test is decided again for the finding it is attached to (review round 3);
        # the test reviewer admits it, and nothing else runs.
        self.assertEqual(leaves, ["source_review.verify", "source_review.confirm"])
        self.assertEqual(self._repairs(), [])
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual(len([m for m in metas if m.get("revision_of")]), 1)
        verdict = json.loads(self._one(
            f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json").read_text(
                encoding="utf-8"))
        self.assertIn("review_hv_source_sign_pass",
                      {t["test_id"] for t in verdict["per_test"]})

    @_starts_after("test_contract")
    def test_a_revision_published_by_another_run_stops_the_chain_named(self) -> None:
        """Review round 2 (U3): another run publishes a contract revision while this chain is
        past its TestContract. On the default shape the revision moves Validate's `cases`
        first, not `ir`, and the pre-pass ask read only `derivation_key_mismatch:ir`, so the run
        ended `conductor_error` at `set-status`. Asked as TestContract's selection, with the
        real runtime's answers, it ends `ir_superseded` with its remedy."""
        code, _, out = self._run("validate",
                                 supersede_before_pass={
                                     NODE_KEY: _tested(_review_test(case=False))})
        self.assertIn("another run published", out)
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertNotIn("conductor_error", out)
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in (
            self.project / "workspace" / "orchestrations").glob("*/orchestration_meta.json")]
        superseded = [m for m in metas if m.get("reason_code") == "ir_superseded"]
        self.assertEqual(len(superseded), 1, [
            (m.get("status"), m.get("reason_code"), m.get("reason_detail")) for m in metas])
        (meta,) = superseded
        self.assertEqual(meta.get("status"), "fail", meta)
        self.assertTrue(str(meta.get("reason_detail")).startswith(
            "--resume re-derives what the newer IR moves"), meta)

    @_starts_after("source_review")
    def test_an_admitted_test_on_another_finding_is_decided_for_it(self) -> None:
        """Review round 3: a test the contract holds for one finding, attached to another, is
        put to the test reviewer with that finding. Without that the review passed with no
        decision and Validate ran a test that does not show the second finding. Here the test
        reviewer refuses it on every submission, so the finding reopens and the source is
        repaired."""
        from tools.leaf_contract import MAX_PROPOSAL_REVISIONS
        test = _review_test(case=False)
        turns = MAX_PROPOSAL_REVISIONS + 1
        code, leaves, out = self._run(
            "validate", "--rederive", "source_review",
            reviews={NODE_KEY: [_tested(test, **_OTHER_FINDING)] * turns},
            confirms={NODE_KEY: [["refuse"]] * turns})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify", "source_review.confirm"] * turns
                         + ["generate.generate", "source_review.verify"])
        self.assertTrue([r for r in self._repairs() if "the hu source is nonzero" in json.dumps(r)],
                        self._repairs())

    @_starts_after("source_review")
    def test_a_refused_test_replaced_by_an_admitted_one_is_decided_again(self) -> None:
        """Review round 3: the second finding's own test is refused, and its revision attaches
        the test the contract already holds for the first finding; that is put to the test
        reviewer too."""
        from tools.leaf_contract import MAX_PROPOSAL_REVISIONS
        held = _review_test(case=False)
        own = _review_test(case=False, test_id="review_hu_source_pass")
        turns = MAX_PROPOSAL_REVISIONS + 1
        code, leaves, out = self._run(
            "validate", "--rederive", "source_review",
            reviews={NODE_KEY: [_tested(own, **_OTHER_FINDING)]
                     + [_tested(held, **_OTHER_FINDING)] * (turns - 1)},
            confirms={NODE_KEY: [["refuse"]] * turns})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify", "source_review.confirm"] * turns
                         + ["generate.generate", "source_review.verify"])
        self.assertTrue(self._repairs())

    @_starts_after("harness")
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

    # --- the dispute of a failed test (issue #816 W-4b) ---------------------------------

    def _decisions(self) -> list[dict]:
        """The dispute decisions recorded for the component, oldest key first."""
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"disputes/{SAFE}/*/decision.json"))]

    def _launches(self, out: str, step: str) -> list[str]:
        return [line for line in out.splitlines()
                if line.startswith(f"[fake leaf] {NODE_KEY} {step} ")]

    @_starts_after("harness")
    def test_a_mistranslated_test_is_disputed_and_the_contract_corrected(self) -> None:
        """Row (a): the contract states the opposite sign, so the correct source fails; its
        repair disputes the test, the decider finds a translation error, the contract is
        revoked with the reason and derived again, and the same source is certified over it
        with no second bundle and no repair chain."""
        code, leaves, out = self._run(
            "validate", contracts={NODE_KEY: ["contract_sign.yaml"]},
            disputes={NODE_KEY: [_DISPUTE]},
            dispute_decisions={NODE_KEY: [["translation_error"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("test_contract.generate"), 2)
        (source,) = self._sources()
        self.assertNotIn("repair_of", source)
        self.assertEqual(source["verification_status"], "pass")
        (decision,) = self._decisions()
        self.assertEqual((decision["test_id"], decision["decision"]),
                         (_DISPUTE_TEST, "translation_error"))
        first, _second = sorted((self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))
        revoked = json.loads(first.read_text(encoding="utf-8"))
        self.assertEqual(revoked["verification_status"], "revoked")
        author = [r for r in self._requests() if r.get("repair_findings")
                  and "mistranslate" in r["repair_findings"]]
        self.assertEqual(len(author), 1)
        self.assertIn(f"- test {_DISPUTE_TEST} (translation_error; clause: ",
                      author[0]["repair_findings"])
        self.assertIn("scripted translation_error", author[0]["repair_findings"])
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([t["status"] for t in trial], ["fail", "pass"])
        # The decider's record names the orchestration that launched it (round 2 V4).
        (record,) = (self.project / "workspace").glob(f"ir/{SAFE}/*/dispute_meta.json")
        self.assertEqual(json.loads(record.read_text(encoding="utf-8"))["orchestration_id"],
                         self._status()["orchestration_id"])
        self.assertEqual({t["source"] for t in trial}, {source["output_hash"]})

    @_starts_after("test_contract", native_builds=True)
    def test_a_test_decided_correct_is_repaired_on_the_same_lineage(self) -> None:
        """Row (b): the wrong-sign source disputes a correct test; the decider decides it
        correct, and the same lineage's next turn repairs the source, told the reason."""
        private = Path("spec") / CORIOLIS / "verification"
        shutil.copytree(fake_leaf.FRAMEWORK / "sample" / private, self.project / private)
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]})
        self.assertEqual(code, 0, out[-8000:])
        private_results = self._metas(f"runs/*/{SAFE}/private_verify.json")
        self.assertEqual(private_results[-1]["status"], "pass")
        self.assertTrue(private_results[-1]["declared"])

        self.assertEqual(leaves.count("generate.generate"), 3)
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        (decision,) = self._decisions()
        self.assertEqual(decision["decision"], "test_correct")
        parent, repaired = self._sources()
        self.assertEqual(repaired["repair_of"]["source_id"], parent["source_id"])
        self.assertEqual(self._chain(repaired["source_id"]), 1)
        (meta,) = [m for m in self._metas("source/*/bundle_meta.json")
                   if any(a.get("dispute") for a in m.get("per_attempt", []))]
        self.assertEqual(meta["result"], "pass")
        self.assertEqual(meta["per_attempt"][0]["dispute"]["outcome"], "test_correct")
        turn = [r for r in self._requests()
                if "cannot be disputed again" in (r.get("repair_findings") or "")]
        self.assertEqual(len(turn), 1)
        self.assertIn("scripted test_correct", turn[0]["repair_findings"])
        self.assertIn("[execute fail: verdict]", turn[0]["repair_findings"])

    @_starts_after("test_contract")
    def test_a_test_decided_correct_cannot_be_disputed_again(self) -> None:
        """Row (c): the turn after the decision disputes the same test again; its record
        answers, the decider is not launched again, and the next turn repairs the source."""
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE, _DISPUTE]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("generate.generate"), 4)
        (meta,) = [m for m in self._metas("source/*/bundle_meta.json")
                   if any(a.get("dispute") for a in m.get("per_attempt", []))]
        rows = [a["dispute"] for a in meta["per_attempt"] if a.get("dispute")]
        self.assertEqual([(r["outcome"], r["tests"][0]["recorded"]) for r in rows],
                         [("test_correct", False), ("test_correct", True)])
        self.assertEqual(len(self._decisions()), 1)

    @_starts_after("test_contract")
    def test_a_decision_recorded_by_another_run_is_reused(self) -> None:
        """Row (d): the driver dies right after the decision is recorded; a run of another
        orchestration repairs the same failure, disputes the same test, and reads the decision
        from its record without launching the decider."""
        code, _, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]}, die_after={NODE_KEY: "dispute_decided"})
        self.assertNotEqual(code, 0)
        self.assertIn("driver dies after a dispute's decision", out)
        (decision,) = self._decisions()
        self.assertEqual(decision["decision"], "test_correct")
        before = {p.name for p in (self.project / "workspace/orchestrations").iterdir()}
        code, leaves, out = self._run("validate", disputes={NODE_KEY: [_DISPUTE]})
        self.assertEqual(code, 0, out[-8000:])
        after = {p.name for p in (self.project / "workspace/orchestrations").iterdir()}
        self.assertTrue(after - before, "the second run is another orchestration")
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(self._decisions(), [decision])

    def _status(self) -> dict:
        """The latest orchestration's `orchestration_meta.json`."""
        return json.loads(max((self.project / "workspace").glob(
            "orchestrations/*/orchestration_meta.json")).read_text(encoding="utf-8"))

    @_starts_after("test_contract")
    def test_repair_turns_spent_on_disputes_stop_for_the_operator(self) -> None:
        """Round 1 (U2, the operator's decision of 2026-12-13): every turn of the repair
        disputes a test decided correct; when the lineage's repair turns are spent, the run
        stops `dispute_turns_exhausted` instead of starting another attempt. A `--resume` runs
        the repair again from the record, and a repaired source is certified."""
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE] * (1 + MAX_BUNDLE_REPAIR_TURNS)})
        self.assertNotEqual(code, 0)
        self.assertEqual(self._status()["reason_code"], wc.DISPUTE_TURNS_EXHAUSTED)
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("generate.generate"), 2 + MAX_BUNDLE_REPAIR_TURNS)
        self.assertEqual(leaves[-1], "generate.generate", leaves)
        self.assertNotIn("write dispute.yaml again", self._status().get("reason_detail") or "")
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(leaves.count("generate.generate"), 1)

    @_starts_after("test_contract")
    def test_repair_turns_spent_on_refused_disputes_stop_for_the_operator(self) -> None:
        """Round 2 V11: every turn writes a dispute the host refuses; the turns run out on
        refusals, the run stops `dispute_turns_exhausted` without a decider, and the operator's
        detail does not tell the generator's words ("write dispute.yaml again")."""
        empty = [{**_DISPUTE[0], "reading": ""}]
        code, leaves, _ = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [empty] * (1 + MAX_BUNDLE_REPAIR_TURNS)})
        self.assertNotEqual(code, 0)
        self.assertEqual(self._status()["reason_code"], wc.DISPUTE_TURNS_EXHAUSTED)
        self.assertNotIn("test_contract.dispute", leaves)
        (meta,) = [m for m in self._metas("source/*/bundle_meta.json")
                   if m.get("failure_category") == wc.DISPUTE_TURNS_EXHAUSTED]
        self.assertIn("did not accept your dispute.yaml", meta["failure_excerpt"])
        self.assertNotIn("write dispute.yaml again", meta["failure_excerpt"])
        self.assertEqual([a["dispute"]["outcome"] for a in meta["per_attempt"]],
                         ["refused"] * (1 + MAX_BUNDLE_REPAIR_TURNS))

    def _assert_dispute_stops(self, decision: str, reason: str) -> None:
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]}, dispute_decisions={NODE_KEY: [[decision]]})
        self.assertNotEqual(code, 0)
        self.assertIn(reason, out)
        # Nothing after the decider: no generator, no contract author.
        self.assertEqual(leaves[-1], "test_contract.dispute", leaves)
        self.assertEqual(leaves.count("test_contract.generate"), 1)
        # The stop's own code, not the token somewhere in the detail (round 1 U4).
        self.assertEqual(self._status()["reason_code"], reason)
        # The test it is about, within the detail's 200 characters (round 4 X1).
        self.assertIn(f"test(s) {_DISPUTE_TEST}: ", self._status()["reason_detail"])

    @_starts_after("harness")
    def test_a_test_against_tests_md_stops_for_the_operator(self) -> None:
        """Row (e), `tests_md_error`: the run stops `dispute_tests_md_conflict`."""
        self._assert_dispute_stops("tests_md_error", "dispute_tests_md_conflict")

    @_starts_after("harness")
    def test_a_decision_deleted_by_the_operator_is_asked_again(self) -> None:
        """Round 1 U7, the RUNBOOK's procedure: an operator who disagrees with a stop deletes
        the decision's record and resumes; the generator's dispute of the same test then asks
        the decider again, whose new decision stands, and the run goes on from it."""
        self._assert_dispute_stops("tests_md_error", "dispute_tests_md_conflict")
        # While the record stands, a resume meets it before any launch (round 2 V1): the same
        # stop, no decider, and no generator, whose repair would otherwise pass the test.
        code, leaves, _ = self._run("validate", "--resume")
        self.assertNotEqual(code, 0)
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertNotIn("generate.generate", leaves)
        self.assertEqual(self._status()["reason_code"], "dispute_tests_md_conflict")
        (record,) = (self.project / "workspace").glob(f"disputes/{SAFE}/*/decision.json")
        record.unlink()
        code, leaves, out = self._run(
            "validate", "--resume", disputes={NODE_KEY: [_DISPUTE]},
            dispute_decisions={NODE_KEY: [["test_correct"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        (decision,) = self._decisions()
        self.assertEqual(decision["decision"], "test_correct")

    @_starts_after("harness")
    def test_an_ambiguous_clause_stops_for_the_operator(self) -> None:
        """Row (e), `spec_ambiguous`: the run stops `dispute_spec_ambiguous`."""
        self._assert_dispute_stops("spec_ambiguous", "dispute_spec_ambiguous")

    @_starts_after("test_contract")
    def test_a_decider_with_no_valid_decisions_stops_the_run(self) -> None:
        """Round 2 V7: the decider returns a document the host refuses on every turn it has;
        the dispute is not decided, nothing is recorded, and the run stops for the operator
        (`dispute_decision_failed`) instead of starting Generate again."""
        code, leaves, _ = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]},
            dispute_decisions={NODE_KEY: ["not a document"] * (1 + MAX_BUNDLE_REPAIR_TURNS)})
        self.assertNotEqual(code, 0)
        status = self._status()
        self.assertEqual(status["reason_code"], "conductor_phase_fail_closed")
        self.assertTrue(status["reason_detail"].startswith(f"{wc.DISPUTE_DECISION_FAILED}: "),
                        status)
        self.assertEqual(leaves[-1], "test_contract.dispute", leaves)
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertEqual(self._decisions(), [])

    @_starts_after("test_contract")
    def test_a_decider_that_dies_stops_on_its_own_transport_tag(self) -> None:
        """Round 2 V8: the decider dies of a usage limit; the run stops on the decider's
        transport failure with its tag, not on the dispute's `dispute_decision_failed`."""
        code, leaves, _ = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]}, dies={NODE_KEY: ["test_contract.dispute"]})
        self.assertNotEqual(code, 0)
        status = self._status()
        self.assertEqual(status["reason_code"], "leaf_transport_error", status)
        self.assertIn("llm_usage_limit", status["reason_detail"])
        self.assertEqual(leaves[-1], "test_contract.dispute", leaves)
        self.assertEqual(self._decisions(), [])

    @_starts_after("test_contract")
    def test_a_dead_generator_s_dispute_is_not_read(self) -> None:
        """Round 2 V8: the generator writes `dispute.yaml` on a turn offered the dispute and
        dies; a dead leaf left no answer, so no decider is launched and nothing is decided."""
        _, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]}, dies={NODE_KEY: ["generate.generate offered"]})
        self.assertIn(f"[fake leaf] dies {NODE_KEY} generate.generate", out)
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertEqual(self._status()["reason_code"], "leaf_transport_error")
        self.assertEqual(self._decisions(), [])

    @_starts_after("test_contract")
    def test_a_dispute_the_host_refuses_is_repaired_on_the_same_lineage(self) -> None:
        """Row (f): a dispute of a test the source passed, then one with an empty reading; the
        host refuses each without a decider, and the next turn repairs the source."""
        passed = [{**_DISPUTE[0], "test_id": "l0_zero_f_gives_zero_source_pass"}]
        empty = [{**_DISPUTE[0], "reading": ""}]
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [passed, empty]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(self._decisions(), [])
        turns = [r["repair_findings"] for r in self._requests()
                 if "did not accept your dispute.yaml" in (r.get("repair_findings") or "")]
        self.assertEqual(len(turns), 2)
        self.assertTrue(any("l0_zero_f_gives_zero_source_pass" in t for t in turns), turns)
        self.assertTrue(any("reading" in t for t in turns), turns)

    @_starts_after("harness")
    def test_a_correction_the_author_did_not_apply_stops(self) -> None:
        """Row (g): the contract is derived again with the same mistranslated test; the
        generator disputes it again, its record is a translation error over another contract,
        and the run stops `dispute_correction_not_applied` rather than revoke again."""
        code, leaves, out = self._run(
            "validate", contracts={NODE_KEY: ["contract_sign.yaml", "contract_sign.yaml"]},
            disputes={NODE_KEY: [_DISPUTE, _DISPUTE]},
            dispute_decisions={NODE_KEY: [["translation_error"]]})
        self.assertNotEqual(code, 0)
        self.assertIn("dispute_correction_not_applied", out)
        # The remedy the detail gives is the RUNBOOK's (round 2 V6): not a hand edit.
        self.assertIn("correct tests.md or the Controlled Spec",
                      self._status()["reason_detail"])
        # And the test it is about, ahead of the remedy (round 4 X1): this stop is met before
        # any launch, so no bundle_meta.json holds its full text.
        self.assertIn(f"test(s) {_DISPUTE_TEST}: ", self._status()["reason_detail"])
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("test_contract.generate"), 2)
        metas = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual([m.get("verification_status") for m in metas], ["revoked", "pass"])

    @_starts_after("harness")
    def test_a_resume_after_the_decision_acts_on_its_record(self) -> None:
        """Row (h): the driver dies right after a translation error is recorded, before the
        contract is revoked; the `--resume` reads the decision from its record before any
        launch (round 2 V1), launches neither the decider nor the generator — whose repair here
        would make the source pass the mistranslated test — and corrects the contract."""
        code, _, out = self._run(
            "validate", contracts={NODE_KEY: ["contract_sign.yaml"]},
            disputes={NODE_KEY: [_DISPUTE]},
            dispute_decisions={NODE_KEY: [["translation_error"]]},
            die_after={NODE_KEY: "dispute_decided"})
        self.assertNotEqual(code, 0)
        self.assertIn("driver dies after a dispute's decision", out)
        code, leaves, out = self._run("validate", "--resume",
                                      bundles={NODE_KEY: ["bundle_sign.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertNotIn("generate.generate", leaves)
        self.assertIn("test_contract.generate", leaves)
        # The contract's author is told the recorded decision: no attempt wrote it anywhere.
        author = [r for r in self._requests()
                  if "mistranslate" in (r.get("repair_findings") or "")]
        self.assertEqual(len(author), 1)
        self.assertIn("scripted translation_error", author[0]["repair_findings"])
        (decision,) = self._decisions()
        self.assertEqual(decision["decision"], "translation_error")
        (source,) = self._sources()
        self.assertEqual(source["verification_status"], "pass")

    @_starts_after("test_contract")
    def test_the_decider_of_a_review_s_test_is_shown_its_finding(self) -> None:
        """Row (i): a review's test with the opposite sign is admitted, the correct source
        fails it and disputes it; the decider's `disputes.json` carries the finding's four
        fields beside the generator's clause and reading."""
        wrong = _review_test("maxabs(is_hv * (final.S - f_cell * roll(initial.U, 1, 0, 0)))")
        dispute = [{**_DISPUTE[0], "test_id": "review_hv_source_sign_pass"}]
        code, _, out = self._run(
            "validate", reviews={NODE_KEY: [_tested(wrong)]},
            disputes={NODE_KEY: [dispute]}, die_after={NODE_KEY: "dispute_decided"})
        self.assertNotEqual(code, 0)
        (line,) = [line for line in out.splitlines()
                   if line.startswith(f"[fake disputes] {NODE_KEY} ")]
        (shown,) = json.loads(line.split(" ", 3)[3])
        self.assertEqual(shown["test_id"], "review_hv_source_sign_pass")
        self.assertEqual(shown["finding"], {
            "clause": "controlled_spec.md §3, S_3 = -f hu",
            "input_condition": "a nonzero f and a nonzero hu",
            "affected_output": "the hv component of S",
            "predicted_observation": "S_3 = +f hu"})
        self.assertEqual(shown["reading"], dispute[0]["reading"])
        (decision,) = self._decisions()
        self.assertEqual(decision["decision"], "test_correct")

    @_starts_after("harness")
    def test_a_review_s_test_decided_a_translation_error_stops(self) -> None:
        """Round 2 V2 (the operator's decision of 2026-12-14): a review's test decided a
        translation error is not the contract author's to correct; the run stops
        `dispute_review_test_error`, with the test, the reason and the finding in its detail,
        and no contract author is launched."""
        wrong = _review_test("maxabs(is_hv * (final.S - f_cell * roll(initial.U, 1, 0, 0)))")
        dispute = [{**_DISPUTE[0], "test_id": "review_hv_source_sign_pass"}]
        code, leaves, _ = self._run(
            "validate", reviews={NODE_KEY: [_tested(wrong)] * 3},
            disputes={NODE_KEY: [dispute] * 3},
            dispute_decisions={NODE_KEY: [["translation_error"]] * 2})
        self.assertNotEqual(code, 0)
        self.assertEqual(self._status()["reason_code"], wc.DISPUTE_REVIEW_TEST_ERROR)
        self.assertIn("test(s) review_hv_source_sign_pass: ", self._status()["reason_detail"])
        self.assertEqual(leaves[-1], "test_contract.dispute", leaves)
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("test_contract.generate"), 1)
        (meta,) = [m for m in self._metas("source/*/bundle_meta.json")
                   if m.get("failure_category") == wc.DISPUTE_REVIEW_TEST_ERROR]
        self.assertIn("- test review_hv_source_sign_pass (clause: ", meta["failure_excerpt"])
        self.assertIn("scripted translation_error", meta["failure_excerpt"])
        self.assertIn("S_3 = +f hu", meta["failure_excerpt"])
        (decision,) = self._decisions()
        self.assertEqual(decision["decision"], "translation_error")

    @_starts_after("test_contract")
    def test_a_review_finding_s_repair_is_offered_no_dispute(self) -> None:
        """Row (j), the review half: the repair of a review's finding without a test is not
        offered the dispute, and a `dispute.yaml` its generator writes beside the bundle is not
        read (the harness half is `test_dispute.HarnessShapeTests`)."""
        code, leaves, out = self._run(
            "build", reviews={NODE_KEY: [_fail("minor")]},
            unoffered_disputes={NODE_KEY: [None, _DISPUTE]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(leaves.count("generate.generate"), 2)
        (repair,) = self._repairs()
        self.assertNotEqual(repair.get("repair_reason"), ort.FAILED_TEST_REPAIR_REASON)
        prompts = [path.read_text(encoding="utf-8") for path in
                   (self.project / "workspace").glob("orchestrations/*/launches/*.prompt.txt")]
        self.assertTrue(prompts)
        self.assertFalse(any("dispute.yaml" in text for text in prompts))
        self.assertEqual(self._decisions(), [])

    @_starts_after("test_contract")
    def test_a_turn_over_a_defective_bundle_is_offered_no_dispute(self) -> None:
        """Round 1 U8: the repair of a failed test writes a bundle the host refuses; the turn
        over that bundle is about the document, so it is not offered the dispute, and the
        `dispute.yaml` it writes beside its bundle is not read: the bundle is certified and no
        decider is launched."""
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json", "bundle_bad.json", "bundle.json"]},
            disputes={NODE_KEY: [None, _DISPUTE]},
            unoffered_disputes={NODE_KEY: [None, _DISPUTE]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(leaves.count("generate.generate"), 3)
        reasons = [r.get("repair_reason") for r in self._repairs()
                   if r.get("step") == "generate"]
        self.assertEqual(sorted(reasons), sorted([ort.FAILED_TEST_REPAIR_REASON,
                                                  "pure_bundle_repair"]), reasons)

    @_starts_after("test_contract")
    def test_a_dispute_written_on_a_turn_not_offered_one_is_never_read(self) -> None:
        """Round 1 (U1): the first launch writes `dispute.yaml` beside its wrong-sign bundle; the
        repair of the failed test is offered the dispute and writes the correct bundle. The
        stale file was taken out after the turn that wrote it, so the repair's bundle is read
        and certified, and no decider is launched."""
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json", "bundle.json"]},
            unoffered_disputes={NODE_KEY: [_DISPUTE]}, disputes={NODE_KEY: [None]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("test_contract.dispute", leaves)
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertEqual(self._decisions(), [])
        parent, repaired = self._sources()
        self.assertEqual(repaired["verification_status"], "pass")
        self.assertEqual(repaired["repair_of"]["source_id"], parent["source_id"])



@pytest.mark.workflow_e2e
class NetcdfTargetFakeLeafTests(unittest.TestCase):
    """The Coriolis component on `fortran_cpu_netcdf`, whose harness declares the netcdf-fortran
    library, located by the Project's `sites.yaml` in a directory outside the system ones
    (a copy of the system's files): what the default generator is handed to build its own
    tests with (issue #816 W-2c, review round 2, Cluster 2)."""

    NETCDF_HARNESS = "infrastructure/infra/harness/harness_fortran_cpu_netcdf"

    def setUp(self) -> None:
        # Both tests inspect the same generate run and only read its products.
        cache = object_cache._root()
        root = cache / "netcdf-generator"
        self.project = root / "project"
        self.include, self.lib = root / "netcdf" / "include", root / "netcdf" / "lib"
        log = root / "generate.out"
        with (cache / "netcdf-generator.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not log.exists():
                # A failed generation may have left a partial Project.
                if root.exists():
                    shutil.rmtree(root)
                fake_leaf.make_project(root, self.NETCDF_HARNESS, CORIOLIS)
                self._install_library()
                done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "generate",
                                     "--target", "fortran_cpu_netcdf", "--with-deps",
                                     script={"reuse_host_interpreter": True})
                self.assertEqual(done.returncode, 0, done.stdout[-8000:])
                staged = root / "generate.tmp"
                staged.write_text(done.stdout, encoding="utf-8")
                staged.replace(log)
        self.output = log.read_text(encoding="utf-8")

    def _install_library(self):
        self.include.mkdir(parents=True)
        self.lib.mkdir()
        shutil.copy("/usr/include/netcdf.mod", self.include)
        # Every `libnetcdff.so*` the host has, links kept as links: the version suffix is the
        # distribution's (CI's runner has another one than this machine).
        libs = sorted(Path("/usr/lib/x86_64-linux-gnu").glob("libnetcdff.so*"))
        self.assertTrue(any(p.name == "libnetcdff.so" for p in libs), libs)
        for path in libs:
            shutil.copy(path, self.lib, follow_symlinks=False)
        (self.project / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1, "sites": {"local": {"executes": ["cpu"], "libraries": {
                "netcdf_fortran": {"include": str(self.include), "lib": str(self.lib)}}}}}),
            encoding="utf-8")

    def _generator_request(self) -> dict:
        (request,) = [r for r in (
            json.loads(path.read_text(encoding="utf-8")) for path in
            (self.project / "workspace").glob("orchestrations/*/launches/*.request.json"))
            if r.get("node_key") == NODE_KEY
            and (r.get("step"), r.get("substep")) == ("generate", "generate")]
        return request

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_the_generator_s_sandbox_binds_the_library_roots(self) -> None:
        """The directories the library is linked and its module read from are bound into the
        generator's own sandbox read-only, as into its wrapper's runs."""
        request = self._generator_request()
        profile = json.loads((self.project / request["sandbox_profile_ref"]).read_text(
            encoding="utf-8"))
        # This class's binaries run where the leaf runs: no build-only sentence.
        self.assertIsNone(request["run_unavailable"])
        for root in (self.include, self.lib):
            self.assertIn(str(root), request["toolchain_ro_roots"])
            self.assertIn(str(root), profile["runtime_ro_bind_paths"])


    def test_deps_holds_the_control_file_with_the_library_words(self) -> None:
        """`deps/` holds, beside the harness's objects, the control file the host built them
        with, whose library variables default to the include and link words of the closure's
        library, and the prompt points the generator at it rather than at a command of its own
        (review round 2, Cluster 2: B F4)."""
        prefix = f"[fake tree text] {NODE_KEY} generate.generate "
        texts = json.loads(next(line for line in self.output.splitlines()
                                if line.startswith(prefix))[len(prefix):])
        lines = texts["deps/Makefile"].splitlines()
        libinc = next(line for line in lines if line.startswith("LIBINC"))
        libs = next(line for line in lines if line.startswith("LIBS"))
        self.assertIn(f"-I{self.include}", libinc)
        self.assertIn(str(self.lib / "libnetcdff.so"), libs)
        self.assertIn("-fopenmp", next(line for line in lines if line.startswith("FFLAGS")))
        self.assertIn("the control file the host built them with", texts["CONTRACT.md"])


class DependencyArtifactsFragmentTests(unittest.TestCase):
    def test_no_fragment_spells_a_build_command(self) -> None:
        """The words a generator builds its tests with are the `deps/` control file's, which
        the host resolves for the target; a fragment gives no command line of its own, whose
        flags it could not know (review round 2, Cluster 2: B F4)."""
        backends = fake_leaf.FRAMEWORK / "tools/prompt_templates/backends/language"
        for language in ("fortran", "cuda_cpp"):
            with self.subTest(language=language):
                text = (backends / language / "generate_generate.txt").read_text(
                    encoding="utf-8")
                fragment = text.split("@@ dependency_artifacts_use\n", 1)[1].split("\n@@", 1)[0]
                self.assertIn("the control file the host built them with", fragment)
                for spelling in ("gfortran ", "nvcc ", "-o build/", "for example"):
                    self.assertNotIn(spelling, fragment)

if __name__ == "__main__":
    unittest.main()

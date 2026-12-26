"""The workflow end to end over the sample Coriolis component, with scripted leaves and no model
(issue #816; `tools/tests/fake_leaf.py`)."""

from __future__ import annotations

import fcntl
import itertools
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

import pytest
import yaml

from tools import leaf_contract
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


def _contract_without(where: Path, case_id: str) -> Path:
    """The Coriolis contract fixture with `case_id` removed, with it every test and predicate
    that targets that case alone, written under `where` (issue #816 stage D-2: a case is removed
    by re-deriving the base, since a revision only adds, W-5 Q5)."""
    contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
        encoding="utf-8"))
    contract["case"]["test_case_set"] = [
        c for c in contract["case"]["test_case_set"] if c["case_id"] != case_id]
    io = contract["io_contract"]
    for entry in (*io["tests"], *io["predicates"]):
        entry["target_cases"] = [c for c in entry["target_cases"] if c != case_id]
    io["tests"] = [t for t in io["tests"] if t["target_cases"]]
    io["predicates"] = [p for p in io["predicates"] if p["target_cases"]]
    path = where / f"contract_without_{case_id}.yaml"
    path.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
    return path


def _case_test(n: int) -> dict:
    """`_review_test()` on a case of its own, `review_strong_f_<n>` (another `f_0`), under the
    test id `review_hv_source_sign_<n>_pass`: each adds a case no other one adds."""
    case_id = f"review_strong_f_{n}"
    test = _review_test(test_id=f"review_hv_source_sign_{n}_pass")
    test["case"] = {**_REVIEW_CASE, "case_id": case_id,
                    "inputs": {**_REVIEW_CASE["inputs"], "f_0": 0.002 + 0.001 * (n + 1)}}
    for entry in (test["test"], *test["predicates"]):
        entry["target_cases"] = [case_id]
    return test


def _cases(project: Path, ir_ref: str) -> list[str]:
    """The case ids of the contract at `ir_ref`."""
    ir = yaml.safe_load((project / ir_ref / "spec.ir.yaml").read_text(encoding="utf-8"))
    return [c["case_id"] for c in ir["case"]["test_case_set"]]


def _rewrite_section51(project: Path, edit) -> Path:  # type: ignore[no-untyped-def]
    """The Project's copy of the Coriolis `controlled_spec.md` with its §5.1 block rewritten by
    `edit(block)` (issue #816 stage D-2: an isolated revision of the complete §5.1 fixture, kept
    in the test's own Project). Returns the file."""
    spec = project / "spec" / CORIOLIS / "controlled_spec.md"
    head, rest = spec.read_text(encoding="utf-8").split("### 5.1 Canonical interface block", 1)
    lead, rest = rest.split("```yaml\n", 1)
    body, tail = rest.split("\n```\n", 1)
    block = yaml.safe_load(body)
    edit(block)
    spec.write_text(f"{head}### 5.1 Canonical interface block{lead}```yaml\n"
                    f"{yaml.safe_dump(block, sort_keys=False).rstrip()}\n```\n{tail}",
                    encoding="utf-8")
    return spec


def _replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, (path, old)
    path.write_text(text.replace(old, new), encoding="utf-8")


def _put_u_before_f(project: Path) -> None:
    """C5 trial 6's call-signature change: `U` before `f` in the published argument list, the
    scientific requirements unchanged (`bundle_u_first*.json` are the sources of it)."""
    def swap(block: dict) -> None:
        args = block["procedures"][0]["args"]
        names = [a["name"] for a in args]
        i, j = names.index("f"), names.index("U")
        args[i], args[j] = args[j], args[i]
    spec = _rewrite_section51(project, swap)
    _replace_once(spec, "`ncomp`, `nx`, `ny`, `f`, `U`, `S`, `guard_pass`",
                  "`ncomp`, `nx`, `ny`, `U`, `f`, `S`, `guard_pass`")


def _add_uniform_operation(project: Path) -> None:
    """C5 trial 7's dependency change: a second operation, `..._apply_uniform`, one `f0` for
    every cell, added to §3, §5 and §5.1 with `..._apply` kept as it was
    (`bundle_two_operations.json` is a source of both)."""
    def add(block: dict) -> None:
        (apply,) = block["procedures"]
        uniform = yaml.safe_load(yaml.safe_dump(apply, sort_keys=False))
        uniform["name"] = f"{NODE}__apply_uniform"
        (f,) = [a for a in uniform["args"] if a["name"] == "f"]
        f.update(name="f0", rank=0)
        del f["dims"]
        block["procedures"].append(uniform)
    spec = _rewrite_section51(project, add)
    _replace_once(spec, f"The only published `operation_id` is `{NODE}__apply`.",
                  f"The published `operation_id`s are `{NODE}__apply` and "
                  f"`{NODE}__apply_uniform`.")
    _replace_once(spec, "The evaluation is pointwise:",
                  f"`{NODE}__apply_uniform` takes one value `f0` in place of `f` and returns "
                  f"the source `{NODE}__apply` returns for `f` equal to `f0` at every cell. "
                  "The evaluation is pointwise:")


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
                    spec, phase = HARNESS, "validate"
                else:
                    # Validate starts with the pristine component so its seed has a
                    # single pipeline, as after one uninterrupted run.
                    parent = {"source_review": "generate", "generate": "test_contract"}.get(
                        stage, "harness")
                    shutil.copytree(_certified_workspace(parent), project / "workspace")
                    spec, phase = CORIOLIS, stage
                    if stage == "source_review":
                        script["reviews"] = {NODE_KEY: [_tested(_review_test(case=False))]}
                done = fake_leaf.run(project, f"spec/{spec}", phase, "--target", "fortran_cpu",
                                     script=script)
                if done.returncode != 0:
                    raise AssertionError(f"{spec} failed at {phase}:\n{done.stdout[-8000:]}")
                (project / "workspace").rename(entry)
    return entry


def _trace_judging_value(case: unittest.TestCase, project: Path, spec: str, node_key: str,
                         safe: str, predicate_key: tuple[str, str], value: float, digits: str,
                         judging: tuple[str, ...] = ()) -> list[dict]:
    """C1 (issue #816 stage D, row 1.1): `node_key`'s Validate, run `--with-deps` on the
    Project's full profile with the predicate `predicate_key` (test id, quantity) of its
    contract fixture planted with `value` (`le`) and every build-runtime process traced
    (`trace_runs`). `digits` are the value's in any spelling; they, the predicate's expression
    and `judging` are in no traced run (argv, confinement, whole environment and every file
    under a directory it is handed), each traced run is confined with the Project hidden, they
    are in none of the node's drivers, and the host's
    verdict evaluates the planted value. Each execution shape of the node ran and was traced:
    the thread sweep's counts and the certifying one, the checked build's run, the quality
    check. Returns every traced run."""
    node = node_key.split("/", 1)[1].split("@", 1)[0]
    contract = yaml.safe_load((fake_leaf.DOCUMENTS / node / "contract.yaml").read_text(
        encoding="utf-8"))
    (predicate,) = [p for p in contract["io_contract"]["predicates"]
                    if (p["test_id"], p["quantity"]) == predicate_key]
    predicate.update(op="le", value=value)
    case.assertIn(digits, repr(value))
    planted = project.parent / "contract_planted.yaml"
    planted.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
    trace = project.parent / "runs.jsonl"
    done = fake_leaf.run(project, f"spec/{spec}", "validate", "--target", "fortran_cpu",
                         "--with-deps", script={"contracts": {node_key: [str(planted)]},
                                                "trace_runs": str(trace)})
    case.assertEqual(done.returncode, 0, done.stdout[-8000:])
    judging = [digits, predicate["expr"], *judging]
    runs = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    pipelines = project / "workspace" / "pipelines" / safe / "fortran_cpu"
    shapes = {(r["tool_name"], r["env"].get("OMP_NUM_THREADS"),
               "bin_checked" in json.dumps(r["command"]))
              for r in runs if r["tool_name"] != "compile_project"
              and str(pipelines) in json.dumps([r["cwd"], r["command"]])}
    for shape in [("run_program", "2", False), ("run_program", "3", False),
                  ("run_program", "4", False), ("run_program", "1", True),
                  ("run_quality_checks", "1", False)]:
        case.assertIn(shape, shapes, sorted({(r["tool_name"], r["cwd"], *r["command"][:1])
                                             for r in runs}))
    for record in runs:
        text = json.dumps(record)
        for token in judging:
            case.assertNotIn(token, text, (token, record["cwd"], record["command"]))
    # And every traced run of a built binary — the certifying run, each sweep shape, the
    # checked build's, the quality check's, the private suite's — was confined with the Project
    # hidden under an empty tmpfs: an unconfined run would see the whole Project, contract and
    # private suite included, with none of it among the directories it is handed above. (A
    # build and the syntax check run no generated code.)
    hidden = ["--tmpfs", str(project.resolve())]
    executed = [r for r in runs if r["tool_name"] in ("run_program", "run_quality_checks")]
    for record in executed:
        prefix = record["sandbox_argv_prefix"]
        where = (record["tool_name"], record["cwd"], record["command"][:1])
        case.assertTrue(prefix and Path(prefix[0]).name == "bwrap", where)
        case.assertIn(hidden, [prefix[i:i + 2] for i in range(len(prefix) - 1)], where)
    drivers = list(pipelines.glob(f"*/binary/*/src/{node}_runner.*"))
    case.assertTrue(drivers)
    for driver in drivers:
        for token in judging:
            case.assertNotIn(token, driver.read_text(encoding="utf-8"), driver)
    # The host evaluates the planted value.
    (verdict,) = sorted(pipelines.glob(f"*/runs/*/{safe}/verdict.json"))
    evaluated = [p for t in json.loads(verdict.read_text(encoding="utf-8"))["per_test"]
                 for p in t["basis"]["predicates"]
                 if (p["test_id"], p["quantity"]) == predicate_key]
    case.assertEqual(len(evaluated), 1)
    case.assertEqual((evaluated[0]["expr"], evaluated[0]["satisfied"]),
                     (predicate["expr"], True))
    case.assertEqual({e["rhs"] for e in evaluated[0]["evaluated"]}, {value})
    return runs


def _starts_after(stage: str, *, native_builds: bool = False):
    def mark(method):
        method.certified_workspace = stage
        method.native_builds = native_builds
        return method
    return mark


@pytest.mark.workflow_e2e
class FakeLeafTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        method = getattr(self, self._testMethodName)
        stage = getattr(method, "certified_workspace", None)
        if stage is None:
            self.project = fake_leaf.make_project(Path(tmp.name), HARNESS, CORIOLIS)
        else:
            self.project = _component_project(Path(tmp.name))
            shutil.copytree(_certified_workspace(stage), self.project / "workspace")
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
                             *args, script=script)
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

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_compile_to_validate(self) -> None:
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "validate",
                             "--target", "fortran_cpu", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        out = done.stdout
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
        self._assert_generator_tree(out, ir)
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
        harness_bundle = self._one(
            "pipelines/infrastructure__harness_fortran_cpu__*/fortran_cpu/*/source/*/bundle_meta.json")
        self.assertTrue(json.loads(harness_bundle.read_text(encoding="utf-8"))["self_test"]["applied"])
        harness_record = json.loads(harness_check.read_text(encoding="utf-8"))
        self.assertTrue(harness_record["declared"])
        self.assertEqual(harness_record["status"], "pass")
        (review,) = self._metas("review/*/review_meta.json")
        (source,) = self._metas("source/*/source_meta.json")
        self.assertEqual((review["verification_status"], review["source_id"]),
                         ("pass", source["source_id"]))
        self.assertEqual(review["derivation_inputs"]["source"], source["output_hash"])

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
        code, leaves, out = self._run("validate", "--with-deps", reuse_host_interpreter=True)
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn(f"[fake leaf] {HARNESS_KEY} ", out)
        self.assertEqual(leaves, ["source_review.verify"])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        self.assertEqual(len(self._metas("source/*/source_meta.json")), 1)

    def _tree(self, out: str, node_key: str = NODE_KEY,
              step: str = "generate.generate") -> list[str]:
        """The files the first `step` launch of `node_key` found in its tree."""
        prefix = f"[fake tree] {node_key} {step} "
        return json.loads(next(line for line in out.splitlines()
                               if line.startswith(prefix))[len(prefix):])

    def _assert_generator_tree(self, out: str, ir: dict) -> None:
        """Row (e) of issue #816 W-2c: the default generator's tree holds the interface, the
        Controlled Spec and the dependency's compiled artifacts, and none of `tests.md`, the IR,
        the driver or an exemplar; its answer carries no development cases."""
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
        cases = [case["case_id"] for case in ir["case"]["test_case_set"]]
        self.assertTrue(cases)
        for name, text in texts.items():
            for case in cases:
                self.assertNotIn(case, text, name)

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
        for text, expected_leaves in (
                (original + "\n<!-- edited -->\n",
                 ["test_contract.generate", "test_contract.verify", "source_review.verify"]),
                (original, [])):
            tests.write_text(text, encoding="utf-8")
            if expected_leaves:
                resolver = ort.DerivationResolver(self.project, target=profile)
                self.assertEqual([resolver.select(NODE_KEY, step).ok
                                  for step in ("compile", "test_contract", "generate")],
                                 [True, False, True])
            code, leaves, out = self._run("validate")
            self.assertEqual(code, 0, out[-8000:])
            self.assertEqual(leaves, expected_leaves)
            self.assertEqual(len(self._sources()), 1)
            self.assertEqual(len(self._metas("review/*/review_meta.json")), 2)
            self.assertEqual(len(self._verdicts()), 2)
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

    @_starts_after("generate")
    def test_a_generator_on_a_host_that_cannot_run_the_target_is_asked_to_build_alone(
            self) -> None:
        """A `generate` rederive on a host whose `sites.yaml` says its local site does not run
        the target's class: the wrapper context freezes why, and the conductor puts that
        reason on the generator's launch request, whose prompt then asks for a build and a
        link alone (issue #816 W-2c, review round 3). The first run certifies the closure
        under the default site: a run that reaches Validate is refused before any phase on such
        a host (`target_profile_invalid`: the class is not executed at the site)."""
        (self.project / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1, "sites": {"local": {"executes": ["gpu"]}}}), encoding="utf-8")
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "generate",
                             "--target", "fortran_cpu", "--rederive", "generate",
                             script={"reuse_host_interpreter": True})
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
        code, leaves, out = self._run("validate", "--with-deps", append={HARNESS_KEY: "\n! regenerated\n"})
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

    @_starts_after("harness")
    def test_a_minor_finding_repairs_the_source_and_a_major_stops_until_resume(self) -> None:
        """A minor finding is repaired immediately. A major finding on that repair stops
        Build until a resume and sends its own findings to the next generator."""
        minor = "the sign of the v term is reversed"
        major = "the factor is doubled"
        reviews = [_fail("minor"), _fail("major").replace(minor, major)]
        code, leaves, out = self._run("build", reviews={NODE_KEY: reviews})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        self.assertEqual(leaves, [
            "test_contract.generate", "test_contract.verify", "generate.generate",
            "source_review.verify", "generate.generate", "source_review.verify"])
        self.assertEqual(self._metas("binary/*/binary_meta.json"), [])
        self.assertEqual(len(self._sources()), 2)

        code, leaves, out = self._run("build", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        sources = self._sources()
        reviews = self._metas("review/*/review_meta.json")
        self.assertEqual([r["verification_status"] for r in reviews], ["fail", "fail", "pass"])
        self.assertEqual([s["verification_status"] for s in sources], ["pass"] * 3)
        self.assertEqual([r["source"] for r in reviews], [s["output_hash"] for s in sources])
        requests = sorted(self._repairs(), key=lambda req: req["source_id"])
        self.assertEqual(len(requests), 2)
        self.assertNotEqual(requests[0]["repair_reason"], wc.FAILED_TEST_REPAIR_REASON)
        for parent, repaired, review, request, finding in zip(
                sources, sources[1:], reviews, requests, (minor, major)):
            self.assertIn("1. " + finding, review["last_fail_reason"])
            self.assertIn("1. " + finding, request["repair_findings"])
            self._assert_repair_of(repaired, parent, request["repair_findings"])
            self.assertIn("/review/", repaired["repair_of"]["record"])
        self.assertNotIn(minor, requests[1]["repair_findings"])

    @_starts_after("generate")
    def test_a_finding_about_an_earlier_run_s_source_reaches_the_producer(self) -> None:
        """The review stands on a source another orchestration generated, so the repair has no
        producer session to continue; the findings ride a cold launch."""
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
    def test_a_resume_after_a_failed_run_repairs_the_same_parent(self) -> None:
        """Row (b): the driver dies right after the run records the failure; a `--resume`
        repairs the same parent with the same notice, and the chain is one repair long."""
        code, _, out = self._run("validate", "--with-deps", bundles={NODE_KEY: ["bundle_sign.json"]},
                                 die_after={NODE_KEY: "validate_fail"})
        self.assertNotEqual(code, 0)
        self.assertIn("driver dies after a failed run", out)
        self.assertEqual(self._repairs(), [])
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 1)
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
        self.assertEqual(notice, trial[0]["failure_excerpt"])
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

    @_starts_after("harness")
    def test_a_contract_fixed_after_the_budget_certifies_the_same_source(self) -> None:
        """Row (e): the contract states the opposite sign, so the correct source fails until
        the budget is spent; the contract re-derived with the predicate fixed validates the
        same source under its own key, with no launch of the generator."""
        code, leaves, out = self._run(
            "validate", contracts={NODE_KEY: ["contract_sign.yaml"]})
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
        it and stops the run. A `--resume` re-attempts the same repair: the source it writes
        names the first source as its parent, so the chain is one repair long, as the crashed
        repair's was — the real resolver's answer carries the revoked source's `repair_of`.
        What the revocation records and the resume's repair is told of the crash (its notice)
        is not asserted here; the 4.6 dev row
        (`test_a_crash_in_dev_mode_is_repaired_on_resume_and_told_the_crash`) observes it."""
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
    def test_a_repair_returning_the_same_bytes_is_reviewed_again(self) -> None:
        """Round 2 (V2): a forced review of a certified source fails and stops the run; the next
        run repairs it, and the repair returns the same bytes, so the review's key is the one
        an older `pass` certified but for its notice. The review runs again rather than skip on
        the older pass and certify an unrepaired source: since issue #865 Part 4 because the
        repair's notice (`repair_notice.md`, the review's failure and an empty diff) is a member
        of its key, so no older review stands for it; the latest-record rerun
        (`phase_failed_record_rerun`) that used to carry this row is pinned in
        `test_workflow_conductor.py`."""
        code, _, out = self._run("validate", "--rederive", "source_review",
                                 reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        code, leaves, out = self._run("validate")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        first, repaired = self._sources()
        self.assertEqual(first["output_hash"], repaired["output_hash"])
        (notice,) = (self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/source/{repaired['source_id']}/repair_notice.md")
        self.assertIn("The diff is empty", notice.read_text(encoding="utf-8"))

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
                              "--target", "fortran_cpu", "--with-deps",
                              script={"reuse_host_interpreter": True})
        self.assertEqual(again.returncode, 0, again.stdout[-8000:])
        self.assertNotIn("[fake leaf]", again.stdout)

    @_starts_after("generate")
    def test_static_and_reviewer_refusals_return_to_the_proposal_before_admission(self) -> None:
        """The static refusal gets no confirm turn. The next proposal reaches confirm,
        whose refusal returns to the reviewer; the last submission publishes the revision."""
        bad = _review_test(test_id="hv_source_sign_pass")
        good = _tested(_review_test())
        code, leaves, out = self._run(
            "source_review", reviews={NODE_KEY: [_tested(bad), good, good]},
            confirms={NODE_KEY: [["refuse"], ["accept"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[-5:], ["source_review.verify", "source_review.verify",
                                       "source_review.confirm", "source_review.verify",
                                       "source_review.confirm"])
        turns = [r for r in self._requests()
                 if r.get("repair_reason") == ort.SOURCE_REVIEW_PROPOSAL_REPAIR_REASON]
        self.assertEqual(len(turns), 2)
        self.assertTrue(any("review_" in t["repair_findings"] and
                            "scripted refuse" not in t["repair_findings"] for t in turns))
        (turn,) = [t for t in turns if "scripted refuse" in t["repair_findings"]]
        self.assertIn(ort.WORKSHOP_PROPOSAL_SCOPE_PARAGRAPH, turn["launch_prompt_full"])
        self.assertNotIn(ort.PURE_REPAIR_SCOPE_PARAGRAPH, turn["launch_prompt_full"])
        self.assertIn(ort.WORKSHOP_VERDICT_REPAIR_PROPOSAL_SLOTS["repair_instruction"],
                      turn["launch_prompt_full"])
        confirms = [r for r in self._requests() if r.get("substep") == "confirm"]
        self.assertEqual(len(confirms), 2)
        for request in confirms:
            proposals = json.loads(request["pure_context"]["proposals_document"])
            self.assertEqual([sorted(p) for p in proposals],
                             [["affected_output", "clause", "finding", "input_condition",
                               "predicted_observation", "test"]])
        self._revision()
        (confirm,) = self._metas("review/*/confirm_meta.json")
        self.assertEqual([d["decision"] for d in confirm["decisions"]], ["accept"])
        self.assertEqual([d["decision"] for d in confirm["earlier"][0]["decisions"]], ["refuse"])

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

    @_starts_after("source_review")
    def test_a_predicate_only_revision_is_reused_and_carried_into_a_rederived_base(self) -> None:
        """Row (h) of W-3 and row (a) of issue #816 W-5a: a test over a case the contract has
        adds predicates and no case, and the revision is reused. Re-deriving the base carries
        the review's test forward: the author and the reviewer are seeded it, the author keeps
        it, the new base holds it under `origin: review` and records where it came from, the
        source review is reused over the new base (its `cases` key does not move), and Validate
        runs the test."""
        ir, meta = self._revision()
        base = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / meta["revision_of"]
                               / "spec.ir.yaml").read_text(encoding="utf-8"))
        self.assertEqual(ir["case"], base["case"])
        self.assertNotEqual(ir["io_contract"]["predicates"], base["io_contract"]["predicates"])
        (review,) = self._metas("review/*/review_meta.json")
        self.assertEqual(review["derivation_inputs"]["cases"], ort._contract_cases_digest(
            self.project, f"workspace/ir/{SAFE}/{meta['ir_id']}", NODE_KEY))
        reused, _, out = self._run("source_review")
        self.assertEqual(reused, 0, out[-8000:])
        self.assertNotIn("[fake leaf]", out)
        code, leaves, out = self._run("validate", "--rederive", "test_contract")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        self.assertIn("carried_tests.yaml", self._tree(out, step="test_contract.generate"))
        self.assertTrue({"carried_tests.yaml", "carried.yaml"}
                        <= set(self._tree(out, step="test_contract.verify")))
        new = self._carrying_base()
        self.assertEqual(new["carried_from"], f"workspace/ir/{SAFE}/{meta['ir_id']}")
        (carried,) = new["carried"]
        self.assertEqual((carried["carry_id"], carried["test_id"], carried["kept"]),
                         ("carry_1", "review_hv_source_sign_pass", "review_hv_source_sign_pass"))
        self.assertEqual(carried["predicted_observation"], "S_3 = +f hu")
        self.assertEqual(carried["review_ref"], review_ref := meta["review_tests"][0]["review_ref"])
        self.assertTrue(review_ref)
        self.assertNotIn("correction", carried)
        contract = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / new["ir_id"]
                                   / "spec.ir.yaml").read_text(encoding="utf-8"))
        (test,) = [t for t in contract["io_contract"]["tests"]
                   if t["test_id"] == "review_hv_source_sign_pass"]
        self.assertEqual(test["origin"], "review")
        # The same source review stands over the new base; no revision is published again.
        self.assertEqual(len(self._metas("review/*/review_meta.json")), 1)
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        self.assertEqual(len([m for m in metas if m.get("revision_of")]), 1)
        verdict = self._verdicts()[-1]
        self.assertEqual(verdict["self_verdict"], "pass")
        self.assertIn("review_hv_source_sign_pass",
                      {t["test_id"] for t in verdict["per_test"]})
        # Round 1 U6: a review of the carrying base publishes a revision of it, whose meta does
        # not repeat the base's record of what it carried; the revision's chain reaches it.
        code, leaves, out = self._run(
            "source_review", "--rederive", "source_review", reviews={NODE_KEY: [_tested(
                _review_test(case=False, test_id="review_hu_source_pass"), **_OTHER_FINDING)]})
        self.assertEqual(code, 0, out[-8000:])
        (revised,) = [m for m in (json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json")))
            if m.get("revision_of") == new["ir_id"]]
        self.assertEqual([t["test_id"] for t in revised["review_tests"]],
                         ["review_hu_source_pass"])
        self.assertFalse({"carried_from", "carried"} & set(revised), revised)

    def _carrying_base(self) -> dict:
        """The `ir_meta.json` of the latest base that carried tests forward."""
        metas = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        return [m for m in metas if m.get("carried")][-1]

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

    def _orchestration_metas(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in (
            self.project / "workspace" / "orchestrations").glob("*/orchestration_meta.json")]

    def _reserved_ir_id(self, out: str) -> str:
        """The contract the run of `out` has reserved: what a `--resume` of it reads back."""
        oid = re.search(r"\borch=(\S+)", out).group(1)
        return json.loads((self.project / "workspace" / "orchestrations" / oid / "reservations"
                           / SAFE / "test_contract.json").read_text(encoding="utf-8"))[
                               "reserved_ir_id"]

    def _ir_metas(self) -> dict[str, dict]:
        """Every contract of the node: its `ir_meta.json` by `ir_id`."""
        return {path.parent.name: json.loads(path.read_text(encoding="utf-8")) for path in
                sorted((self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))}

    @_starts_after("test_contract")
    def test_a_revision_published_by_another_run_is_adopted_in_flight(self) -> None:
        """Row (k) of issue #816 W-5b (replacing the W-3 row that pinned `ir_superseded`):
        another run publishes a revision over the contract this chain stands on while it is past
        its TestContract. Just before `pass` the chain adopts it and goes on in the same run:
        Generate and Build stand (their keys do not move), the source review and Validate run
        again over the revision, and the run passes on it."""
        code, leaves, out = self._run("validate",
                                      supersede_before_pass={
                                          NODE_KEY: _tested(_review_test(case=False))})
        self.assertIn("another run published", out)
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn('"event": "contract_revision_adopted"', out)
        self.assertNotIn("ir_superseded", out)
        self.assertEqual(leaves, ["generate.generate", "source_review.verify",
                                  "source_review.verify"])
        _, revision = self._revision()
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        first, last = self._verdicts()
        self.assertEqual(last["ir_hash"], revision["output_hash"])
        self.assertNotEqual(first["ir_hash"], last["ir_hash"])
        self.assertEqual({t["test_id"]: t["status"] for t in last["per_test"]}[
            "review_hv_source_sign_pass"], "pass")
        reviews = self._metas("review/*/review_meta.json")
        self.assertEqual(len(reviews), 2)
        self.assertEqual(reviews[-1]["derivation_inputs"]["cases"], ort._contract_cases_digest(
            self.project, f"workspace/ir/{SAFE}/{revision['ir_id']}", NODE_KEY))
        # The run's reservation names the revision it adopted, which a `--resume` of this run
        # reads back as its contract (round 2 U8).
        self.assertEqual(self._reserved_ir_id(out), revision["ir_id"])

    @_starts_after("test_contract")
    def test_a_revision_published_before_build_starts_is_adopted_before_pass(self) -> None:
        """Row (k), mid-chain (round 1 T1): another run publishes a revision over this chain's
        contract after its source review passed, before its Build starts. Build and Validate
        run on the contract the review was keyed on; just before `pass` the chain adopts the
        revision and goes back, so the review runs again over it and Validate runs it. A
        phase-start adoption here keyed Build and Validate on a revision no review of this
        chain had passed, and the run ended `conductor_error` at the completion vouch."""
        code, leaves, out = self._run("validate", act_before_phase={
            NODE_KEY: ["build", _tested(_review_test(case=False))]})
        self.assertIn("another run published", out)
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("conductor_error", out)
        self.assertEqual(out.count('"event": "contract_revision_adopted"'), 1)
        self.assertEqual(leaves, ["generate.generate", "source_review.verify",
                                  "source_review.verify"])
        _, revision = self._revision()
        first, last = self._verdicts()
        self.assertEqual(last["ir_hash"], revision["output_hash"])
        self.assertNotEqual(first["ir_hash"], last["ir_hash"])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)

    @_starts_after("validate")
    def test_an_adoption_does_not_force_a_rederived_phase_again(self) -> None:
        """Round 1 T3: a `--rederive generate` run adopts another run's revision before pass and
        goes back over its phases; Generate, already derived in this run, is not forced again:
        one generator launch, and the review runs again over the revision."""
        code, leaves, out = self._run("validate", "--rederive", "generate",
                                      supersede_before_pass={
                                          NODE_KEY: _tested(_review_test(case=False))})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(out.count('"event": "contract_revision_adopted"'), 1)
        self.assertEqual(leaves.count("generate.generate"), 1)
        self.assertEqual(leaves[-1], "source_review.verify")

    @_starts_after("test_contract")
    def test_a_re_derived_base_before_pass_stops_the_chain_named(self) -> None:
        """Round 4 (the narrowing at the pre-pass): another run re-derives the base this chain
        stands on before it passes. A re-derived base is not a revision over this chain's
        contract, so nothing is adopted and the run ends `fail` `ir_superseded`, as before
        W-5b."""
        code, _, out = self._run("validate", supersede_before_pass={NODE_KEY: "rederive"})
        self.assertIn("another run re-derived", out)
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertNotIn('"event": "contract_revision_adopted"', out)
        (meta,) = [m for m in self._orchestration_metas() if m.get("status") == "fail"]
        self.assertEqual(meta.get("reason_code"), "ir_superseded", meta)

    @_starts_after("test_contract")
    def test_a_revision_over_a_revoked_contract_is_not_adopted(self) -> None:
        """Row (k), the other half: the contract the revision was published over is revoked
        meanwhile, and the revision falls with it (issue #914); the run ends `ir_superseded`
        with its remedy, as before W-5b."""
        code, _, out = self._run("validate", supersede_before_pass={NODE_KEY: {
            "verdict": _tested(_review_test(case=False)), "revoke_base": True}})
        self.assertIn("another run revoked", out)
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertNotIn("conductor_error", out)
        self.assertNotIn('"event": "contract_revision_adopted"', out)
        superseded = [m for m in self._orchestration_metas()
                      if m.get("reason_code") == "ir_superseded"]
        self.assertEqual(len(superseded), 1, [
            (m.get("status"), m.get("reason_code"), m.get("reason_detail"))
            for m in self._orchestration_metas()])
        (meta,) = superseded
        self.assertEqual(meta.get("status"), "fail", meta)
        self.assertTrue(str(meta.get("reason_detail")).startswith(
            "--resume re-derives from TestContract"), meta)

    @_starts_after("generate")
    def test_a_review_whose_tests_another_run_published_stands_on_that_revision(self) -> None:
        """Round 2 U7 (departure 3): another run publishes, over the same base, exactly the
        test this run's review admitted. Nothing is added: no second revision, and this run
        stands on the other run's, so the review is not run again at the pre-pass and Validate
        runs the revision."""
        code, leaves, out = self._run(
            "validate", reviews={NODE_KEY: [_tested(_review_test())]},
            publish_before_claim={NODE_KEY: _tested(_review_test())})
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("another run published", out)
        self.assertNotIn('"event": "contract_revision_adopted"', out)
        self.assertEqual(leaves.count("source_review.verify"), 1)
        (revision,) = [m for m in self._ir_metas().values() if m.get("revision_of")]
        self.assertEqual(self._verdicts()[-1]["ir_hash"], revision["output_hash"])
        self.assertEqual(self._reserved_ir_id(out), revision["ir_id"])  # round 3 V4

    @_starts_after("generate")
    def test_two_publications_from_one_base_keep_both_tests(self) -> None:
        """Row (i) of issue #816 W-5b: another run publishes a revision R1 over the base just
        before this run's review publishes its own test. This run's test is added on top of R1
        (R2 = R1 + own), with no second test-reviewer launch. The other run's test holds this
        test's id and its case's id with other bodies, so both of this run's ids take `_r2`;
        both tests stay and Validate runs both. A walk of R2's chain finds each test's finding,
        and a re-derived base carries both forward."""
        other_case = {**_REVIEW_CASE, "inputs": {**_REVIEW_CASE["inputs"], "f_0": 0.003}}
        other = _review_test()
        other["case"] = other_case
        other["predicates"][1]["value"] = 2.0e-12
        code, leaves, out = self._run(
            "validate", reviews={NODE_KEY: [_tested(_review_test())]},
            publish_before_claim={NODE_KEY: _tested(other, **_OTHER_FINDING)})
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("another run published", out)
        self.assertEqual(leaves.count("source_review.confirm"), 1)
        (rebased,) = [json.loads(line) for line in out.splitlines()
                      if '"event": "test_contract_rebased"' in line]
        self.assertEqual(rebased["renamed"], sorted(["review_hv_source_sign_pass_r2",
                                                     f"{_REVIEW_CASE['case_id']}_r2"]))
        metas = self._ir_metas()
        (r2,) = [m for m in metas.values() if m.get("revision_of")
                 and metas[m["revision_of"]].get("revision_of")]
        r1 = metas[r2["revision_of"]]
        self.assertEqual(r2["revision_of_hash"], r1["output_hash"])
        self.assertEqual(r1["revision_of_hash"], metas[r1["revision_of"]]["output_hash"])
        self.assertEqual(r2["derivation_key"], r1["derivation_key"])
        self.assertEqual([t["test_id"] for t in r1["review_tests"]],
                         ["review_hv_source_sign_pass"])
        self.assertEqual([t["test_id"] for t in r2["review_tests"]],
                         ["review_hv_source_sign_pass_r2"])
        contract = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / r2["ir_id"]
                                   / "spec.ir.yaml").read_text(encoding="utf-8"))
        cases = {c["case_id"]: c for c in contract["case"]["test_case_set"]}
        self.assertEqual(cases["review_strong_f"], other_case)
        self.assertEqual(cases["review_strong_f_r2"]["inputs"], _REVIEW_CASE["inputs"])
        own = [p for p in contract["io_contract"]["predicates"]
               if p["test_id"] == "review_hv_source_sign_pass_r2"]
        self.assertEqual({tuple(p["target_cases"]) for p in own}, {("review_strong_f_r2",)})
        (review,) = self._metas("review/*/review_meta.json")
        self.assertEqual(review["contract_revision"], r2["ir_id"])
        status = {t["test_id"]: t["status"] for t in self._verdicts()[-1]["per_test"]}
        self.assertEqual((status["review_hv_source_sign_pass"],
                          status["review_hv_source_sign_pass_r2"]), ("pass", "pass"))
        # The dispute's and the carry's walk of R2's chain finds each test's finding.
        conductor = type("C", (), {"repo_root": self.project})()
        ref = f"workspace/ir/{SAFE}/{r2['ir_id']}"
        for test_id, predicted in (("review_hv_source_sign_pass",
                                    _OTHER_FINDING["predicted_observation"]),
                                   ("review_hv_source_sign_pass_r2", "S_3 = +f hu")):
            (record,) = wc.Conductor._review_provenance(conductor, None, ref, test_id)
            self.assertEqual(record["predicted_observation"], predicted)
        code, leaves, out = self._run("validate", "--rederive", "test_contract")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(sorted(c["test_id"] for c in self._carrying_base()["carried"]),
                         ["review_hv_source_sign_pass", "review_hv_source_sign_pass_r2"])

    @_starts_after("generate")
    def test_a_publication_over_a_re_derived_base_stops_as_before(self) -> None:
        """Row (j) of issue #816 W-5b: another run certifies a re-derived base under the same
        key just before this run's review publishes. That base is no revision of the one the
        test was admitted on, so the run stops `test_revision_superseded` as before W-5b, and
        nothing of it is published."""
        code, _, out = self._run("validate", reviews={NODE_KEY: [_tested(_review_test())]},
                                 publish_before_claim={NODE_KEY: "rederive"})
        self.assertIn("another run re-derived", out)
        self.assertNotEqual(code, 0, out[-8000:])
        (meta,) = [m for m in self._orchestration_metas() if m.get("status") == "fail_closed"]
        self.assertTrue(str(meta.get("reason_detail")).startswith("test_revision_superseded"),
                        meta)
        self.assertEqual([m for m in self._ir_metas().values() if m.get("revision_of")], [])

    @_starts_after("generate")
    def test_a_rebase_the_static_gate_refuses_stops_unpublished(self) -> None:
        """Round 1 T6: the tests rebased onto another run's revision go through the static
        gate again; a refusal there stops the run `test_revision_superseded` naming the
        finding, and nothing of this run is published over the revision."""
        code, _, out = self._run("validate", reviews={NODE_KEY: [_tested(_review_test())]},
                                 publish_before_claim={NODE_KEY: {
                                     "verdict": _tested(_review_test(case=False),
                                                        **_OTHER_FINDING),
                                     "refuse_rebase": "scripted static finding"}})
        self.assertIn("another run published", out)
        self.assertNotEqual(code, 0, out[-8000:])
        (meta,) = [m for m in self._orchestration_metas() if m.get("status") == "fail_closed"]
        self.assertTrue(str(meta.get("reason_detail")).startswith("test_revision_superseded"),
                        meta)
        self.assertIn("which another run published over", out)
        self.assertEqual(len([m for m in self._ir_metas().values() if m.get("revision_of")]), 1)

    @_starts_after("validate")
    def test_a_prediction_reruns_validate_alone_and_a_new_case_keeps_the_binary(self) -> None:
        """Row (m) of issue #816 W-5b (C5 re-execution): a contract whose only change is a
        predicate of a test the source review does not key reuses the review and the build —
        no binary is added — and Validate alone runs; a revision the (forced) review publishes
        adding a case is run by Validate over the same binary (round 2 U9: the name said the
        case re-ran the review, which `--rederive` forced here)."""
        contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
            encoding="utf-8"))
        (predicate,) = [p for p in contract["io_contract"]["predicates"]
                        if (p["test_id"], p["quantity"])
                        == ("l0_zero_f_gives_zero_source_pass", "max_abs_s")]
        predicate.update(op="le", value=0)
        changed = self.project.parent / "contract_predicate.yaml"
        changed.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
        code, leaves, out = self._run("validate", "--rederive", "test_contract",
                                      contracts={NODE_KEY: [str(changed)]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        self.assertEqual(len(self._metas("review/*/review_meta.json")), 1)
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        self.assertEqual(len(self._verdicts()), 2)
        code, leaves, out = self._run("validate", "--rederive", "source_review",
                                      reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify", "source_review.confirm"])
        revision, meta = self._revision()
        self.assertIn("review_strong_f", [c["case_id"] for c in revision["case"][
            "test_case_set"]])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        self.assertEqual(len(self._verdicts()), 3)
        self.assertEqual(self._verdicts()[-1]["ir_hash"], meta["output_hash"])

    @_starts_after("source_review")
    def test_a_held_test_is_decided_on_the_new_finding_and_on_its_revision(self) -> None:
        """A finding borrows an admitted test, proposes its own, then goes back to
        the borrowed one. Confirm refuses each submission, so the finding reopens
        and the generator repairs the source without publishing another revision."""
        held = _tested(_review_test(case=False), **_OTHER_FINDING)
        own = _tested(_review_test(case=False, test_id="review_hu_source_pass"), **_OTHER_FINDING)
        _, before = self._revision()
        code, leaves, out = self._run(
            "source_review", "--rederive", "source_review",
            reviews={NODE_KEY: [held, own, held]},
            confirms={NODE_KEY: [["refuse"], ["refuse"], ["refuse"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["source_review.verify", "source_review.confirm"] * 3
                         + ["generate.generate", "source_review.verify"])
        (repair,) = [r for r in self._repairs() if r["node_key"] == NODE_KEY
                     and (r["step"], r["substep"]) == ("generate", "generate")]
        self.assertIn(_OTHER_FINDING["summary"], repair["repair_findings"])
        _, after = self._revision()
        self.assertEqual(after["ir_id"], before["ir_id"])

    def test_a_run_that_ends_at_compile_passes(self) -> None:
        """Compile is certified on its own: no leaf, and no IR."""
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "compile",
                             "--target", "fortran_cpu", "--with-deps",
                             script={"reuse_host_interpreter": True})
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
                             "--target", "fortran_cpu", "--with-deps",
                             script={"reuse_host_interpreter": True})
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

    @_starts_after("harness")
    def test_a_decision_deleted_by_the_operator_is_asked_again(self) -> None:
        """Round 1 U7, the RUNBOOK's procedure: an operator who disagrees with a stop deletes
        the decision's record and resumes; the generator's dispute of the same test then asks
        the decider again, whose new decision stands, and the run goes on from it."""
        code, leaves, out = self._run(
            "validate", bundles={NODE_KEY: ["bundle_sign.json"]},
            disputes={NODE_KEY: [_DISPUTE]}, dispute_decisions={NODE_KEY: [["tests_md_error"]]})
        self.assertNotEqual(code, 0)
        self.assertIn("dispute_tests_md_conflict", out)
        # Nothing after the decider: no generator, no contract author.
        self.assertEqual(leaves[-1], "test_contract.dispute", leaves)
        self.assertEqual(leaves.count("test_contract.generate"), 1)
        # The stop's own code, not the token somewhere in the detail (round 1 U4).
        self.assertEqual(self._status()["reason_code"], "dispute_tests_md_conflict")
        # The test it is about, within the detail's 200 characters (round 4 X1).
        self.assertIn(f"test(s) {_DISPUTE_TEST}: ", self._status()["reason_detail"])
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

    def _disputed_under_a_revision(self, **script: object) -> tuple[int, list[str], str]:
        """The contract states the opposite sign; another run publishes a revision over it just
        before Validate; the correct source fails, and the dispute finds a translation error."""
        added = _review_test("maxabs(is_hv * (abs(final.S) - abs(f_cell * roll(initial.U, 1, 0, "
                             "0))))", case=False, test_id="review_hv_source_magnitude_pass")
        return self._run(
            "validate", contracts={NODE_KEY: ["contract_sign.yaml"]},
            act_before_phase={NODE_KEY: ["validate", _tested(added)]},
            disputes={NODE_KEY: [_DISPUTE]},
            dispute_decisions={NODE_KEY: [["translation_error"]]}, **script)

    def _assert_corrected_with_the_added_test(self, out: str) -> None:
        metas = self._ir_metas()
        base, revision, corrected = sorted(metas)
        self.assertEqual(metas[revision]["revision_of"], base)
        self.assertNotIn("revision_of", metas[corrected])
        self.assertEqual(self._reserved_ir_id(out), corrected)
        self.assertEqual({t["test_id"]: t["status"] for t in self._verdicts()[-1]["per_test"]
                          if t["test_id"] in (_DISPUTE_TEST, "review_hv_source_magnitude_pass")},
                         {_DISPUTE_TEST: "pass", "review_hv_source_magnitude_pass": "pass"})
        (source,) = self._sources()
        self.assertNotIn("repair_of", source)

    @_starts_after("harness")
    def test_a_correction_reaches_the_contract_a_revision_was_published_over(self) -> None:
        """Issue #914: the revision holds the mistranslated test too, so the revocation of the
        contract it was published over takes it out as well: the author is launched again, and
        the test the other run added is carried forward."""
        code, leaves, out = self._disputed_under_a_revision()
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("test_contract.generate"), 2)
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self._assert_corrected_with_the_added_test(out)

    @_starts_after("harness")
    def test_a_decision_over_the_contract_a_revision_was_published_over_corrects_it(self) -> None:
        """Issue #914: the driver dies between the decision and the revocation, so the resume
        stands on the revision. The decision over the contract under it is no sign that an
        author kept the test: the contract is revoked and derived again."""
        code, _, out = self._disputed_under_a_revision(die_after={NODE_KEY: "dispute_decided"})
        self.assertNotEqual(code, 0)
        self.assertNotIn("revoked", {m["verification_status"] for m in self._ir_metas().values()})
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("test_contract.generate"), 1)
        self.assertEqual(leaves.count("test_contract.dispute"), 0)
        self._assert_corrected_with_the_added_test(out)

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

    # --- carrying a review's tests forward (issue #816 W-5a) ------------------------------

    _WRONG_SIGN = "maxabs(is_hv * (final.S - f_cell * roll(initial.U, 1, 0, 0)))"
    _RIGHT_SIGN = "maxabs(is_hv * (final.S + f_cell * roll(initial.U, 1, 0, 0)))"
    #: A predicate over magnitudes alone: it accepts the predicted `S_3 = +f hu` (C3, C4).
    _MAGNITUDE = "maxabs(is_hv * (abs(final.S) - abs(f_cell * roll(initial.U, 1, 0, 0))))"

    @staticmethod
    def _verify(severity: str, summary: str) -> str:
        return json.dumps({"verification_status": "fail", "issue_severity": severity,
                           "last_fail_reason": summary, "findings": [{"summary": summary}]})

    def _ir(self, ir_id: str) -> dict:
        return yaml.safe_load((self.project / "workspace" / "ir" / SAFE / ir_id
                               / "spec.ir.yaml").read_text(encoding="utf-8"))

    def _predicate(self, contract: dict, quantity: str = "hv_source_dev") -> str:
        (predicate,) = [p for p in contract["io_contract"]["predicates"]
                        if p["test_id"] == "review_hv_source_sign_pass"
                        and p["quantity"] == quantity]
        return predicate["expr"]

    @_starts_after("source_review")
    def test_an_answer_that_does_not_cover_the_carried_tests_is_repaired(self) -> None:
        """Row (b): the author's `carried.yaml` leaves the carried test unanswered, then keeps
        it under an id the IR does not hold; `TestContract.static` refuses each, the author is
        told why, and its third answer keeps the test."""
        code, leaves, out = self._run(
            "validate", "--rederive", "test_contract", contracts={NODE_KEY: [
                {"carried": "{}\n"},
                {"carried": "carry_1: {kept: review_no_such_test}\n"}]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("test_contract.generate"), 3)
        findings = [r["repair_findings"] for r in self._repairs()
                    if (r["step"], r["substep"]) == ("test_contract", "generate")]
        self.assertEqual(len(findings), 2, findings)
        for words in ("carried finding 'carry_1' has no answer",
                      "'review_no_such_test', which is no test of `origin: review`"):
            self.assertEqual(len([f for f in findings if words in f]), 1, (words, findings))
        self.assertEqual(self._carrying_base()["carried"][0]["kept"],
                         "review_hv_source_sign_pass")

    @_starts_after("source_review")
    def test_a_retirement_the_reviewer_finds_unsupported_stops(self) -> None:
        """Row (c): the author retires the carried test; the reviewer finds the retirement
        unsupported (`major`, scripted: whether a reviewer does is the role's judgment), and the
        run stops for the operator in `dev`. What this row pins is the route of that grade."""
        retired = ("carry_1:\n  retired:\n    clause: controlled_spec.md §3\n"
                   "    change: the hv source term was removed\n")
        code, leaves, out = self._run(
            "validate", "--rederive", "test_contract",
            contracts={NODE_KEY: [{"carried": retired}]},
            verifies={NODE_KEY: [self._verify(
                "major", "the retirement of review_hv_source_sign_pass is not supported: "
                "controlled_spec.md §3 still states S_3 = -f hu")]})
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        (meta,) = [m for m in (json.loads(p.read_text(encoding="utf-8")) for p in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json")))
            if m.get("carried")]
        self.assertEqual((meta["verification_status"], meta["issue_severity"]), ("fail", "major"))
        self.assertEqual(meta["carried"][0]["retired"]["change"],
                         "the hv source term was removed")
        status = self._status()
        self.assertEqual(status["status"], "fail_closed", status)

    @_starts_after("source_review")
    def test_a_carried_test_that_accepts_the_predicted_error_is_rewritten(self) -> None:
        """Rows (d) and (h): the author keeps the carried test with a predicate over magnitudes
        alone, which accepts the predicted `S_3 = +f hu` (the C3 and C4 sign trial's fixture);
        the reviewer finds it (`minor`, scripted: whether a reviewer does is the role's
        judgment), the author's repair is told the finding and keeps the test as it was, and
        the new base is certified with it."""
        summary = ("review_hv_source_sign_pass compares magnitudes and accepts the predicted "
                   "S_3 = +f hu")
        code, leaves, out = self._run(
            "validate", "--rederive", "test_contract",
            contracts={NODE_KEY: [{"expr": {"review_hv_source_sign_pass": {"hv_source_dev": self._MAGNITUDE}}}]},
            verifies={NODE_KEY: [self._verify("minor", summary)]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[:4], ["test_contract.generate", "test_contract.verify"] * 2)
        first, second = [m for m in (json.loads(p.read_text(encoding="utf-8")) for p in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))) if m.get("carried")]
        self.assertEqual(self._predicate(self._ir(first["ir_id"])), self._MAGNITUDE)
        self.assertEqual(first["issue_severity"], "minor")
        self.assertEqual(self._predicate(self._ir(second["ir_id"])), self._RIGHT_SIGN)
        self.assertEqual(second["verification_status"], "pass")
        self.assertEqual(first["carried_from"], second["carried_from"])
        (repair,) = [r for r in self._repairs()
                     if (r["step"], r["substep"]) == ("test_contract", "generate")]
        self.assertIn(summary, repair["repair_findings"])

    @_starts_after("test_contract")
    def test_a_translation_error_over_a_revision_carries_its_review_tests(self) -> None:
        """Row (e): a `tests.md` test of a revision is decided a translation error; the
        revision is revoked and the base derived again carries the review's test forward from
        it, so the source review is not run again and Validate runs the test over the same
        source."""
        code, leaves, out = self._run(
            "validate", "--rederive", "test_contract",
            contracts={NODE_KEY: ["contract_sign.yaml", "contract.yaml"]},
            reviews={NODE_KEY: [_tested(_review_test(case=False))]},
            disputes={NODE_KEY: [_DISPUTE]},
            dispute_decisions={NODE_KEY: [["translation_error"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("source_review.verify"), 1)
        self.assertEqual(leaves.count("test_contract.generate"), 2)
        _, revision = self._revision()
        revoked = json.loads((self.project / "workspace" / "ir" / SAFE / revision["ir_id"]
                              / "ir_meta.json").read_text(encoding="utf-8"))
        self.assertEqual(revoked["verification_status"], "revoked")
        new = self._carrying_base()
        self.assertEqual((new["carried_from"], new["verification_status"]),
                         (f"workspace/ir/{SAFE}/{revision['ir_id']}", "pass"))
        self.assertEqual(new["carried"][0]["kept"], "review_hv_source_sign_pass")
        self.assertNotIn("correction", new["carried"][0])
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([t["status"] for t in trial], ["fail", "pass"])
        self.assertEqual(len({t["source"] for t in trial}), 1)
        self.assertIn("review_hv_source_sign_pass",
                      {t["test_id"] for t in self._verdicts()[-1]["per_test"]})

    def _correction_run(self, contracts: list, disputes: int) -> tuple[int, list[str], str]:
        """A review's test with the sign reversed, which the correct source fails, disputed and
        decided a translation error (the decider's one launch)."""
        wrong = _review_test(self._WRONG_SIGN)
        dispute = [{**_DISPUTE[0], "test_id": "review_hv_source_sign_pass"}]
        return self._run(
            "validate", reviews={NODE_KEY: [_tested(wrong)]},
            contracts={NODE_KEY: contracts}, disputes={NODE_KEY: [dispute] * disputes},
            dispute_decisions={NODE_KEY: [["translation_error"]]})

    @_starts_after("harness")
    def test_a_review_s_test_decided_a_translation_error_is_corrected(self) -> None:
        """Row (f), which replaces W-4b's stop (Q4): a review's test decided a translation error
        takes the route of any other. The revision is revoked, the base derived again is seeded
        the test with the decision as its `correction`, the author rewrites the predicate, and
        the same source is certified over it with no second bundle; the rewritten test rejects
        the source with the sign reversed (C4)."""
        code, leaves, out = self._correction_run(
            ["contract.yaml", {"expr": {"review_hv_source_sign_pass": {"hv_source_dev": self._RIGHT_SIGN}}}], 1)
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("test_contract.generate"), 2)
        self.assertEqual(leaves.count("generate.generate"), 2)
        (decision,) = self._decisions()
        self.assertEqual((decision["test_id"], decision["decision"]),
                         ("review_hv_source_sign_pass", "translation_error"))
        _, revision = self._revision()
        new = self._carrying_base()
        self.assertEqual((new["carried_from"], new["verification_status"]),
                         (f"workspace/ir/{SAFE}/{revision['ir_id']}", "pass"))
        (carried,) = new["carried"]
        self.assertEqual(carried["correction"], {"decision": "translation_error",
                                                 "clause": decision["clause"],
                                                 "reason": "scripted translation_error"})
        self.assertEqual(carried["predicted_observation"], "S_3 = +f hu")
        seed = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / new["ir_id"]
                               / "carried_tests.yaml").read_text(encoding="utf-8"))
        self.assertEqual(seed["tests"][0]["correction"]["decision"], "translation_error")
        self.assertEqual(self._predicate(self._ir(new["ir_id"])), self._RIGHT_SIGN)
        (source,) = self._sources()
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([t["status"] for t in trial], ["fail", "pass"])
        self.assertEqual({t["source"] for t in trial}, {source["output_hash"]})
        # C4: the corrected test rejects the source whose hv source takes the predicted sign.
        code, _, out = self._run("validate", "--rederive", "generate",
                                 bundles={NODE_KEY: ["bundle_sign.json"]})
        self.assertEqual(code, 0, out[-8000:])
        signed = [v for v in self._verdicts() if v["self_verdict"] == "fail"][-1]
        self.assertIn("review_hv_source_sign_pass",
                      {t["test_id"] for t in signed["per_test"] if t["status"] == "fail"})

    @_starts_after("harness")
    def test_a_review_s_test_the_author_did_not_correct_stops(self) -> None:
        """Row (g): the author keeps the review's test as it was despite its `correction`; the
        source fails it again, its record is a translation error over the revoked revision,
        and the run stops `dispute_correction_not_applied`."""
        code, leaves, out = self._correction_run(["contract.yaml", "contract.yaml"], 2)
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertEqual(self._status()["reason_code"], wc.DISPUTE_CORRECTION_NOT_APPLIED)
        self.assertIn("test(s) review_hv_source_sign_pass: ", self._status()["reason_detail"])
        self.assertEqual(leaves.count("test_contract.dispute"), 1)
        self.assertEqual(leaves.count("test_contract.generate"), 2)
        self.assertEqual(self._carrying_base()["carried"][0]["correction"]["decision"],
                         "translation_error")

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_a_judging_value_reaches_no_run_and_the_host_evaluates_it(self) -> None:
        """C1 (issue #816 stage D, row 1.1), end to end on the sample's full profile: the
        ordinary run, the checked build's, the thread sweep and the private suite's. A distinct
        judging-only value (a predicate's threshold) and that predicate's expression, and the
        private suite's reference input (`S_ref`) and its predicates, are traced through every
        process Validate starts (`trace_runs`: argv, confinement, whole environment and every
        Project file under a directory it is handed): none of them is there, nor in the
        driver, and the host's verdict evaluates the planted one."""
        suite = yaml.safe_load((self.project / "spec" / CORIOLIS / "verification"
                                / "suite.yaml").read_text(encoding="utf-8"))
        private = sorted({p["expr"] for p in suite["predicates"] if "S_ref" in p["expr"]})
        self.assertTrue(private)
        # `6753094213`: the value's digits in any spelling (`8.6753094213e-13`,
        # `8.6753094213000005E-13`), long enough that no hash or time stamp holds them.
        runs = _trace_judging_value(
            self, self.project, CORIOLIS, NODE_KEY, SAFE,
            ("l0_zero_f_gives_zero_source_pass", "max_abs_s"), 8.6753094213e-13, "6753094213",
            ("S_ref", *private))
        # The private suite's runs were traced (their work tree is `private_verify/`), and the
        # host scored the suite.
        self.assertTrue(any("private_verify" in r["cwd"] for r in runs))
        (scored,) = self._metas_paths("runs/*/" + SAFE + "/private_verify.json")
        scored = json.loads(scored.read_text(encoding="utf-8"))
        self.assertEqual((scored["declared"], scored["status"]), (True, "pass"))

    def _metas_paths(self, pattern: str) -> list[Path]:
        return sorted((self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/{pattern}"))

    @_starts_after("harness")
    def test_a_leaf_s_run_row_spans_its_launch(self) -> None:
        """A leaf's `agent_runs` row starts when its launch did and finishes after it (issue
        #816 stage D): a row stamped twice at its finish reads every wall time as zero."""
        code, leaves, out = self._run("test_contract")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        # This run's orchestration: the certified workspace holds the earlier ones.
        runs = max((self.project / "workspace").glob("orchestrations/*/agent_runs.jsonl"),
                   key=lambda path: path.stat().st_mtime)
        rows = {}
        for line in runs.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("finished_at"):
                rows[row["agent_run_id"]] = row
        launched = 0
        for arid, row in rows.items():
            response = runs.parent / "launches" / f"{arid}.response.json"
            if not response.is_file():
                continue
            launched += 1
            started = json.loads(response.read_text(encoding="utf-8"))["started_at"]
            self.assertEqual(row["started_at"], started, arid)
            self.assertLess(row["started_at"], row["finished_at"], arid)
        self.assertGreaterEqual(launched, 2)


    # --- issue #816 stage D-1: the C4 routes the design note's §Decision Criteria names -----
    # A row in `prod` mode takes the route in the run: `dev` stops on every cross-phase route
    # its records do not carry (a build or a no-verdict run going back to Generate) and repairs
    # it on `--resume` (`conduct`, F1).

    def _generate_requests(self) -> list[dict]:
        """The component's `generate.generate` launch requests, oldest first."""
        return sorted((r for r in self._requests() if r.get("node_key") == NODE_KEY
                       and (r.get("step"), r.get("substep")) == ("generate", "generate")),
                      key=lambda r: r["source_id"])

    @_starts_after("test_contract")
    def test_a_candidate_that_does_not_link_is_repaired_by_generate(self) -> None:
        """C4 (4.5): the candidate calls a procedure nothing defines. The wrapper's compile
        builds objects and passes; the certification build's link fails, and the route takes the
        source back to Generate, whose repair is told the link diagnostic and passes."""
        code, leaves, out = self._run("validate", "--mode", "prod",
                                      bundles={NODE_KEY: ["bundle_link.json"]})
        self.assertEqual(code, 0, out[-8000:])
        first = next(line for line in out.splitlines()
                     if line.startswith(f"[fake leaf] {NODE_KEY} generate.generate "))
        self.assertIn("[True, True, True]", first)
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertIn("build.step fail", out)
        _, repair = self._generate_requests()
        self.assertIn("undefined reference to "
                      "`dynamics_shallow_water_source_2d_coriolis_no_such_routine_'",
                      repair["repair_findings"])
        _, repaired = self._sources()
        (verdict,) = self._verdicts()
        self.assertEqual(verdict["self_verdict"], "pass")
        (trial,) = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual(trial["source"], repaired["output_hash"])

    def _crash_run(self) -> tuple[int, list[str], str]:
        """The first candidate stops the run (`error stop`) on every case; prod routes it."""
        return self._run("validate", "--mode", "prod", bundles={NODE_KEY: ["bundle_crash.json"]})

    @_starts_after("test_contract")
    def test_a_candidate_that_crashes_is_repaired_in_the_run(self) -> None:
        """C4 (4.6): the first, cold candidate crashes on a valid case; the run, with no
        verdict, goes back to Generate in the same run as a warm repair of the producer's
        session (`runtime_error` -> reuse), and the repaired source passes."""
        code, leaves, out = self._crash_run()
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertIn("validate.execute fail", out)
        crashed, repaired = self._sources()
        (verdict,) = self._verdicts()
        self.assertEqual(verdict["self_verdict"], "pass")
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([(t["source"], t["status"]) for t in trial],
                         [(crashed["output_hash"], "fail"), (repaired["output_hash"], "pass")])
        self.assertEqual(trial[0]["failure_category"], "runtime_error")
        first, second = self._generate_requests()
        self.assertEqual(second["repair_strategy"], "reuse")
        self.assertEqual(second["repair_target_agent_run_id"], first["agent_run_id"])

    @_starts_after("test_contract")
    def test_a_crashed_candidate_s_repair_is_told_the_crash(self) -> None:
        """C4 (4.6), the design note's §Repair and routes: the repair of a crash is told it —
        the first case with no final record, with its inputs as a failed test's notice shows a
        case, that no predicate was evaluated, and the exit — and no more of the contract than a
        test finding discloses: no test, no predicate, no threshold (`_runtime_error_notice`; its
        disclosure control is `test_workflow_conductor.RuntimeErrorNoticeTests`). Nor the run's
        own standard error: the crashing candidate prints another case's input there before it
        stops, and the repair is not handed it."""
        code, _, out = self._crash_run()
        self.assertEqual(code, 0, out[-8000:])
        _, repair = self._generate_requests()
        notice = repair["repair_findings"]
        (trial, _) = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual(notice, trial["failure_excerpt"])
        self.assertTrue(notice.startswith(
            "[execute fail: runtime_error] the run ended before any predicate could be "
            "evaluated.\n"), notice)
        # The model stops (`error stop 3`) on the first case it is given that it does not
        # refuse: the run is given the cases in id order, and it refuses `derived_ncomp1`.
        self.assertIn('  the first case with no final record was l0_general_f: inputs '
                      '{"f_0": 0.0001, ', notice)
        self.assertTrue(notice.endswith("\n  exit status 3"), notice)
        self.assertNotIn("ERROR STOP", notice)
        self.assertNotIn("-0.00014", notice)
        contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
            encoding="utf-8"))
        for test in contract["io_contract"]["tests"]:
            self.assertNotIn(test["test_id"], notice)
        for predicate in contract["io_contract"]["predicates"]:
            self.assertNotIn(predicate["expr"], notice)
            self.assertNotIn(predicate["quantity"], notice)
        # Another case is not shown.
        for case in contract["case"]["test_case_set"]:
            if case["case_id"] != "l0_general_f":
                self.assertNotIn(f"case {case['case_id']}:", notice)

    @_starts_after("test_contract")
    def test_a_crash_in_dev_mode_is_repaired_on_resume_and_told_the_crash(self) -> None:
        """C4 (4.6) in `dev`, the default mode: the first, cold candidate's crash stops the run
        (no record carries the route back to Generate), and the `--resume` repairs it, told the
        same crash notice the run recorded."""
        code, leaves, out = self._run("validate", bundles={NODE_KEY: ["bundle_crash.json"]})
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 1)
        self.assertIn("validate.execute fail", out)
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves.count("generate.generate"), 1)
        crashed, repaired = self._sources()
        (verdict,) = self._verdicts()
        self.assertEqual(verdict["self_verdict"], "pass")
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([(t["source"], t["status"]) for t in trial],
                         [(crashed["output_hash"], "fail"), (repaired["output_hash"], "pass")])
        self.assertEqual(trial[0]["failure_category"], "runtime_error")
        _, repair = self._generate_requests()
        self.assertEqual(repair["repair_findings"], trial[0]["failure_excerpt"])
        self.assertTrue(repair["repair_findings"].startswith(
            "[execute fail: runtime_error] the run ended before any predicate could be "
            "evaluated.\n"), repair["repair_findings"])

    #: The driver defect the 4.7 rows inject: the driver rendered from a contract that holds
    #: the marker `1.25e-13` stops before its first capture.
    _FAULTY_DRIVER: ClassVar[dict] = {"text": "error stop 9",
                                      "before": "call capture_state('initial')",
                                      "when": "1.25e-13"}

    def _faulty_driver_contract(self) -> Path:
        """The fixture's contract with one harmless predicate change (`1.25e-13`), which marks
        it for `_FAULTY_DRIVER`."""
        contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
            encoding="utf-8"))
        (predicate,) = [p for p in contract["io_contract"]["predicates"]
                        if (p["test_id"], p["quantity"])
                        == ("l0_zero_f_gives_zero_source_pass", "max_abs_s")]
        predicate.update(op="le", value=1.25e-13)
        faulty = self.project.parent / "contract_callseq.yaml"
        faulty.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
        return faulty

    @_starts_after("source_review")
    def test_a_faulty_call_sequence_reopens_the_test_contract_on_its_second_failure(
            self) -> None:
        """C4 (4.7), as implemented (Q5 of stage D): a contract whose driver fails before any
        predicate is judged spends one Generate retry; the second such run reopens the test
        contract (the C2 backstop), whose author's corrected contract runs the same source.

        A call-sequence or binding defect of this one-operation node does not reach a run:
        `TestContract.static` refuses each that the contract can express (swapped extents,
        swapped state arguments, a real bound to an integer, a missing input — measured while
        writing this row) and returns it to the test author before any Generate. So the faulty
        contract here is the fixture with one harmless predicate change (`1.25e-13`, which
        marks it), and the driver rendered from it crashes (`driver_defect`): what is observed
        is the route a driver failure of that contract takes."""
        faulty = self._faulty_driver_contract()
        (source,) = self._sources()
        code, leaves, out = self._run(
            "validate", "--mode", "prod", "--rederive", "test_contract",
            contracts={NODE_KEY: [str(faulty), "contract.yaml"]},
            driver_defect=self._FAULTY_DRIVER)
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "generate.generate", "test_contract.generate",
                                  "test_contract.verify"])
        self.assertEqual(out.count("validate.execute fail"), 2)
        # The Generate retry regenerated the same bytes; after the reopen nothing is generated,
        # and the corrected contract runs the source the retry left.
        first, retried = self._sources()
        self.assertEqual(first["source_id"], source["source_id"])
        self.assertEqual(retried["output_hash"], source["output_hash"])
        verdict = self._verdicts()[-1]
        self.assertEqual(verdict["self_verdict"], "pass")
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")[-1]
        self.assertEqual(trial["source"], retried["output_hash"])
        good = [m for m in self._ir_metas().values() if m.get("verification_status") == "pass"]
        self.assertEqual(trial["contract"], good[-1]["output_hash"])

    @_starts_after("source_review")
    def test_a_faulty_driver_contract_reopens_the_test_contract_across_dev_resumes(
            self) -> None:
        """C4 (4.7) in `dev`, the default mode, which stops at each failure: the C2 count is
        read from the run records, so the second no-verdict failure under the faulty contract
        reopens the test contract though it happens in a `--resume` (a new conductor), and the
        corrected contract runs the source (the same bytes) the repair left."""
        faulty = self._faulty_driver_contract()
        (source,) = self._sources()
        script = {"contracts": {NODE_KEY: [str(faulty), "contract.yaml"]},
                  "driver_defect": self._FAULTY_DRIVER}
        code, leaves, out = self._run("validate", "--rederive", "test_contract", **script)
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        code, leaves, out = self._run("validate", "--resume", **script)
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate"])
        self.assertIn("validate_execute_fail_ir", out)
        # The test author's corrected contract (each run's script starts its lists afresh).
        script["contracts"] = {NODE_KEY: ["contract.yaml"]}
        code, leaves, out = self._run("validate", "--resume", **script)
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves[:2], ["test_contract.generate", "test_contract.verify"])
        self.assertNotIn("generate.generate", leaves)
        verdict = self._verdicts()[-1]
        self.assertEqual(verdict["self_verdict"], "pass")
        # As in `prod`: the Generate repair regenerated the same bytes, nothing is generated
        # after the reopen, and the corrected contract runs that source.
        first, repaired = self._sources()
        self.assertEqual(first["source_id"], source["source_id"])
        self.assertEqual(repaired["output_hash"], source["output_hash"])
        trial = self._metas(f"runs/*/{SAFE}/trial_meta.json")[-1]
        self.assertEqual(trial["source"], source["output_hash"])
        good = [m for m in self._ir_metas().values() if m.get("verification_status") == "pass"]
        self.assertEqual(trial["contract"], good[-1]["output_hash"])

    @_starts_after("source_review")
    def test_two_structural_failures_reopen_the_test_contract(self) -> None:
        """C2 (4.7) on a structural failure: the driver rendered from the marked contract ends
        normally before its first capture, so the run exits 0 with no captures and the host's
        own checks fail it with no verdict (not `runtime_error`). The record `_execute_inproc`
        writes for such a failure is what the count reads, so the second one reopens the test
        contract, and the corrected contract runs the source the retry left."""
        faulty = self._faulty_driver_contract()
        (source,) = self._sources()
        code, leaves, out = self._run(
            "validate", "--mode", "prod", "--rederive", "test_contract",
            contracts={NODE_KEY: [str(faulty), "contract.yaml"]},
            driver_defect={**self._FAULTY_DRIVER, "text": "stop"})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "generate.generate", "test_contract.generate",
                                  "test_contract.verify"])
        trials = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([t["status"] for t in trials[-3:]], ["fail", "fail", "pass"])
        for failed in trials[-3:-1]:
            self.assertIn(failed["failure_category"], {
                "post_execute_violation", "snapshot_deliverable_gap", "quality_check_mismatch"})
        self.assertEqual(self._verdicts()[-1]["self_verdict"], "pass")
        self.assertEqual(trials[-1]["source"], source["output_hash"])

    @_starts_after("test_contract")
    def test_after_a_c2_reopen_an_identical_contract_counts_afresh(self) -> None:
        """C2 (4.7): the reopen's test author may republish the contract byte for byte. The
        count starts afresh at the reopen all the same, so the crash that follows it gets a
        Generate repair instead of a second reopen, and the repaired source certifies."""
        code, leaves, out = self._run("validate", "--mode", "prod", bundles={NODE_KEY: [
            "bundle_crash.json", "bundle_crash.json", "bundle.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify",
                                  "generate.generate", "test_contract.generate",
                                  "test_contract.verify", "generate.generate",
                                  "source_review.verify"])
        trials = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual([t["status"] for t in trials], ["fail", "fail", "fail", "pass"])
        # The republished contract is the one the two failures before the reopen ran, under
        # the new test contract the reopen published.
        self.assertEqual(len({t["contract"] for t in trials}), 1)
        self.assertEqual(trials[0]["ir_ref"], trials[1]["ir_ref"])
        self.assertNotEqual(trials[1]["ir_ref"], trials[2]["ir_ref"])
        self.assertEqual(self._verdicts()[-1]["self_verdict"], "pass")

    @_starts_after("test_contract")
    def test_a_fresh_orchestration_counts_no_earlier_orchestration_failure(self) -> None:
        """C2: the count is of the failures this orchestration recorded, its `--resume`s
        included. A fresh run after a `dev` stop on a crash, whose own (repaired) source
        crashes again under the same contract, counts that crash as its first, so it gets a
        Generate repair, not the test contract's reopen."""
        code, leaves, out = self._run("validate", bundles={NODE_KEY: ["bundle_crash.json"]})
        self.assertNotEqual(code, 0, out[-8000:])
        self.assertIn("validate.execute fail", out)
        code, leaves, out = self._run("validate", "--mode", "prod", bundles={NODE_KEY: [
            "bundle_crash.json", "bundle.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(out.count("validate.execute fail"), 1, out[-8000:])
        self.assertNotIn("test_contract.generate", leaves)
        self.assertEqual(leaves.count("generate.generate"), 2)
        self.assertEqual(self._verdicts()[-1]["self_verdict"], "pass")

    @_starts_after("source_review")
    def test_an_unavailable_execution_site_stops_without_a_leaf_and_resumes(self) -> None:
        """C4 (4.8): the Project's `sites.yaml` says the local site does not run the target's
        class. The run stops on the environment route before any phase, with no leaf; once the
        operator restores the site, `--resume` validates the standing source with no Generate
        launch."""
        sites = self.project / "sites.yaml"
        sites.write_text(yaml.safe_dump({"sites_version": 1, "sites": {
            "local": {"executes": ["gpu"]}}}), encoding="utf-8")
        code, leaves, out = self._run("validate")
        self.assertNotEqual(code, 0)
        self.assertIn("target_profile_invalid", out)
        self.assertIn("cpu is not executed at the site target fortran_cpu runs at", out)
        self.assertNotIn("[fake leaf]", out)
        self.assertEqual(self._verdicts(), [])
        sites.unlink()
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, [])
        (source,) = self._sources()
        (verdict,) = self._verdicts()
        self.assertEqual(verdict["self_verdict"], "pass")
        (trial,) = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual(trial["source"], source["output_hash"])

    @_starts_after("source_review")
    def test_a_renderer_defect_stops_without_a_generate_retry(self) -> None:
        """C4 (4.10), the post-build half (a driver that fails to COMPILE goes to Generate by
        decision W-4a Q7): the host's driver renderer writes a line the post-build check
        refuses. Build stops naming the host's artifact, with no Generate launch; with the
        renderer fixed, `--resume` builds and validates the same source."""
        (source,) = self._sources()
        code, leaves, out = self._run("validate", driver_defect={"text": "! writes verdict.json"})
        self.assertNotEqual(code, 0)
        self.assertEqual(leaves, [])
        self.assertEqual(self._status()["status"], "fail_closed")
        # The build's record names the host's renderer and the rule its driver breaks.
        (text,) = [text for text in (path.read_text(encoding="utf-8") for path in (
            self.project / "workspace").glob(
                "orchestrations/*/agents/*/dialogs/deterministic.stderr.log"))
            if "host_build_files_invalid" in text]
        self.assertIn("forbidden runner output write detected (verdict.json)", text)
        self.assertIn("tools/host_render.render_runner", text)
        self.assertEqual(self._metas("binary/*/binary_meta.json"), [])
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, [])
        self.assertEqual([s["source_id"] for s in self._sources()], [source["source_id"]])
        (trial,) = self._metas(f"runs/*/{SAFE}/trial_meta.json")
        self.assertEqual((trial["status"], trial["source"]), ("pass", source["output_hash"]))

    # --- issue #816 stage D-2: the C5 test-contract trials ---------------------------------

    def _review_requests(self, out: str) -> list[dict]:
        """The source reviewer's launch requests of the component's run in `out`, in launch
        order."""
        orch = re.findall(rf"spec=spec/{CORIOLIS} \S+ orch=(\S+)", out)[-1]
        paths = (self.project / "workspace" / "orchestrations" / orch / "launches").glob(
            "*.request.json")
        requests = [json.loads(path.read_text(encoding="utf-8"))
                    for path in sorted(paths, key=lambda path: path.stat().st_mtime_ns)]
        return [r for r in requests if r.get("node_key") == NODE_KEY
                and (r.get("step"), r.get("substep")) == ("source_review", "verify")]

    @_starts_after("validate")
    def test_a_removed_case_reopens_the_review_and_its_restoration_clears_it(self) -> None:
        """C5 trial 1 (issue #816 stage D-2, 5.6). The certified contract has one case whose
        `f` varies by row alone, `l0_row_f`. A base re-derived without it (a revision only
        adds, so a removal is a re-derived base) moves the source review's `cases` key: the
        review runs again, over the same source and the new base, and its blocking finding
        (`major`, scripted: that the reviewer finds the comparison no longer exercised is the
        role's judgment, outside the host) stops the run before Build, with no Generate launch
        and the node not certified. The base re-derived with the case back holds the cases the
        certified review was keyed on, so that review clears the finding on the same source: it
        is reused rather than run again, no repair is dispatched, and Validate stands on it. A
        predicate-only change that keeps the review is row 5.4's
        (`test_a_prediction_reruns_validate_alone_and_a_new_case_keeps_the_binary`)."""
        (source,) = self._sources()
        profile = load_target_profile(self.project, "fortran_cpu")
        code, leaves, out = self._run(
            "validate", "--rederive", "test_contract",
            contracts={NODE_KEY: [str(_contract_without(self.project.parent, "l0_row_f"))]},
            reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "source_review.verify"])
        (request,) = self._review_requests(out)
        self.assertEqual(request["source_id"], source["source_id"])
        self.assertNotIn("l0_row_f", _cases(self.project, request["ir_ref"]))
        reviews = sorted((self.project / "workspace").glob(
            f"pipelines/{SAFE}/fortran_cpu/*/review/*/review_meta.json"))
        self.assertEqual([json.loads(path.read_text(encoding="utf-8"))["verification_status"]
                          for path in reviews], ["pass", "fail"])
        self.assertFalse(ort._phase_certified(self.project, "none", NODE_KEY, "validate",
                                              target=profile)[0])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)
        self.assertEqual(len(self._verdicts()), 1)

        code, leaves, out = self._run("validate", "--rederive", "test_contract")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        self.assertEqual([s["source_id"] for s in self._sources()], [source["source_id"]])
        self.assertEqual([r for r in self._repairs() if r.get("node_key") == NODE_KEY], [])
        ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "validate",
                                        target=profile)
        self.assertTrue(ok, cert)
        self.assertIn("l0_row_f", _cases(self.project, cert["ir_ref"]))
        self.assertEqual(self.project / cert["review_ref"] / "review_meta.json", reviews[0])

    @_starts_after("validate")
    def test_a_spec_change_with_the_same_bytes_is_reviewed_again_over_the_standing_build(
            self) -> None:
        """C5 trial 3 (5.8). The certified node's `controlled_spec.md` is edited (standing for
        a new requirement that an operation reset its state). Its producers are launched again
        (the spec is a member of both keys) and the generator returns the same bytes; the source
        review runs again in full over the new spec and its finding (`major`, scripted: that the
        reviewer names the missing reset is the role's judgment) stops the run before Build. The
        resume's repair returns the same bytes again (a scripted producer writes no reset), the
        review passes, and Build is skipped onto the standing binary.

        Then the target profile changes on otherwise identical inputs. A target's review rule
        exists on the host only as the profile's hash in the review key (no rule document is
        rendered for a reviewer), so the change here is a profile field that names no toolchain
        (the harness's version constraint, widened). The profile is a member of the generate key
        too, so the generator is launched again besides the review (the plan's "review relaunch
        only" is not the host's reading): the same bytes, the review runs again and its finding
        stops the run, and the resume builds nothing new."""
        (source,) = self._sources()
        (binary,) = self._metas("binary/*/binary_meta.json")
        spec = self.project / "spec" / CORIOLIS / "controlled_spec.md"
        spec.write_text(spec.read_text(encoding="utf-8")
                        + "\n<!-- the operation resets S before it accumulates -->\n",
                        encoding="utf-8")
        code, leaves, out = self._run("validate", reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "generate.generate", "source_review.verify"])
        code, leaves, out = self._run("validate", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        self.assertEqual({s["output_hash"] for s in self._sources()}, {source["output_hash"]})
        self.assertEqual(len(self._sources()), 3)
        profile = load_target_profile(self.project, "fortran_cpu")
        ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "build", target=profile)
        self.assertTrue(ok, cert)
        self.assertEqual(cert["binary_id"], binary["binary_id"])
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)

        target = self.project / "spec/targets/fortran_cpu.yaml"
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
        document["harness"]["version_constraint"] = ">=0.3.0 <2.0.0"
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
        code, leaves, out = self._run("validate", "--with-deps",
                                      reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        code, leaves, out = self._run("validate", "--with-deps", "--resume")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["generate.generate", "source_review.verify"])
        self.assertEqual({s["output_hash"] for s in self._sources()}, {source["output_hash"]})
        self.assertEqual(len(self._metas("binary/*/binary_meta.json")), 1)

    @_starts_after("validate")
    def test_reviews_reopened_by_added_cases_are_bounded_by_the_run_s_budget(self) -> None:
        """C5 trial 2 (5.7), the budget half. While this run is in flight, another target's
        review publishes a revision adding a case of its own just before each of this run's
        pre-pass asks (the in-process hook of row 5.3, `supersede_before_pass` as a list; the
        publication is the host's own `_publish_contract_revision`). Each adoption reopens this
        run's source review over the new revision in full (its `cases` key moved; the launch
        stands on the whole revision). `MAX_ATTEMPTS_PER_PHASE` adoptions are the budget: the
        next revision ends the run unresolved, `ir_superseded`, with no further review. On the
        host the reopened reviews of a run are counted by its adoptions, not by
        `source_review`'s attempt counter, which stays at 1."""
        added = [_tested(_case_test(n)) for n in range(wc.MAX_ATTEMPTS_PER_PHASE + 1)]
        code, leaves, out = self._run("validate", "--rederive", "source_review",
                                      supersede_before_pass={NODE_KEY: added})
        self.assertNotEqual(code, 0)
        self.assertEqual(out.count("another run published"), wc.MAX_ATTEMPTS_PER_PHASE + 1)
        self.assertEqual(leaves, ["source_review.verify"] * (1 + wc.MAX_ATTEMPTS_PER_PHASE))
        self.assertEqual(out.count('"event": "contract_revision_adopted"'),
                         wc.MAX_ATTEMPTS_PER_PHASE)
        self.assertNotIn("[phase   ] source_review (attempt 2)", out)
        status = self._status()
        self.assertEqual((status["status"], status["reason_code"]), ("fail", "ir_superseded"))
        # Each review stands on the revision adopted before it, every case of it seeded.
        self.assertEqual([sorted(c for c in _cases(self.project, r["ir_ref"])
                                 if c.startswith("review_strong_f_"))
                          for r in self._review_requests(out)],
                         [[f"review_strong_f_{n}" for n in range(k)]
                          for k in range(1 + wc.MAX_ATTEMPTS_PER_PHASE)])


    @_starts_after("source_review")
    def test_a_call_signature_change_re_derives_the_base_and_runs_the_carried_test(
            self) -> None:
        """C5 trial 6 (5.11). The node is certified with a review's test on its contract (the
        revision of the `source_review` workspace), its binary built for `f` before `U`. The
        published signature then puts `U` before `f` (an isolated revision of §5.1 in this
        Project, the scientific requirements unchanged). The base is re-derived and the
        author is seeded the review's test (`carried_tests.yaml`): a contract test names no
        argument (the host renders the call from the interface), so porting it is keeping it,
        which the scripted author does, and the reviewer passes it (scripted: confirming the
        same input condition and observation is its judgment). The source for the new
        signature is built anew (the old binary is not reused: its call no longer matches),
        and the host runs the carried test on it: the correct source passes it, a source with
        the original sign defect fails it. Then the requirement the test exercises is removed
        from the specification: the author retires the test citing that change (scripted),
        which the base records, and the test is gone from it."""
        code, _, out = self._run("validate")
        self.assertEqual(code, 0, out[-8000:])
        _, revision = self._revision()
        _put_u_before_f(self.project)
        code, leaves, out = self._run("validate", bundles={NODE_KEY: ["bundle_u_first.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "generate.generate", "source_review.verify"])
        self.assertIn("carried_tests.yaml", self._tree(out, step="test_contract.generate"))
        new = self._carrying_base()
        self.assertEqual(new["carried_from"], f"workspace/ir/{SAFE}/{revision['ir_id']}")
        self.assertEqual([(c["test_id"], c["kept"]) for c in new["carried"]],
                         [("review_hv_source_sign_pass", "review_hv_source_sign_pass")])
        binaries = self._metas("binary/*/binary_meta.json")
        self.assertEqual(len(binaries), 2)
        profile = load_target_profile(self.project, "fortran_cpu")
        ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "validate",
                                        target=profile)
        self.assertTrue(ok, cert)
        # The host's driver calls the operation with `U` (the state, `st_U`) before `f` (a
        # derived input, `h4`) in the new binary and the other way round in the old one.
        orders = {}
        for runner in (self.project / "workspace").glob(
                f"pipelines/{SAFE}/fortran_cpu/*/binary/*/src/{NODE}_runner.*"):
            text = runner.read_text(encoding="utf-8")
            call = text[text.index(f"call {NODE}__apply("):].split(")", 1)[0]
            orders[runner.parents[3] == self.project / cert["pipeline_ref"]] = (
                call.index("st_U") < call.index("h4"))
        self.assertEqual(orders, {True: True, False: False})
        self.assertEqual(len({b["output_hash"] for b in binaries}), 2)
        verdict = self._verdicts()[-1]
        self.assertEqual(verdict["ir_hash"], new["output_hash"])
        self.assertEqual({t["test_id"]: t["status"] for t in verdict["per_test"]}[
            "review_hv_source_sign_pass"], "pass")

        code, leaves, out = self._run("validate", "--rederive", "generate", bundles={
            NODE_KEY: ["bundle_u_first_sign.json", "bundle_u_first.json"]})
        self.assertEqual(code, 0, out[-8000:])
        (failed,) = [v for v in self._verdicts() if v["self_verdict"] == "fail"]
        self.assertEqual({t["test_id"]: t["status"] for t in failed["per_test"]}[
            "review_hv_source_sign_pass"], "fail")

        spec = self.project / "spec" / CORIOLIS / "controlled_spec.md"
        _replace_once(spec, r"S_{3,i,j}=-f_{i,j}\,(hu)_{i,j}", "S_{3,i,j}=0")
        change = "controlled_spec.md §3 now states S_3 = 0: the hv source term was removed"
        code, leaves, out = self._run("test_contract", contracts={NODE_KEY: [{
            "carried": f"carry_1:\n  retired:\n    clause: controlled_spec.md §3\n"
                       f"    change: '{change}'\n"}]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify"])
        retiring = self._carrying_base()
        self.assertEqual(retiring["verification_status"], "pass")
        self.assertEqual(retiring["carried"][0]["retired"], {
            "clause": "controlled_spec.md §3", "change": change})
        self.assertNotIn("review_hv_source_sign_pass", [
            t["test_id"] for t in self._ir(retiring["ir_id"])["io_contract"]["tests"]])


#: The harness of `fortran_cpu_netcdf`, which declares the netcdf-fortran library. A module
#: constant, so that another test module reads it without importing a TestCase (pytest collects
#: an imported TestCase in the importing module too).
NETCDF_HARNESS = "infrastructure/infra/harness/harness_fortran_cpu_netcdf"


@pytest.mark.workflow_e2e
class NetcdfTargetFakeLeafTests(unittest.TestCase):
    """The Coriolis component on `fortran_cpu_netcdf`, whose harness declares the netcdf-fortran
    library, located by the Project's `sites.yaml` in a directory outside the system ones
    (a copy of the system's files): what the default generator is handed to build its own
    tests with (issue #816 W-2c, review round 2, Cluster 2)."""

    NETCDF_HARNESS = NETCDF_HARNESS

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.project = fake_leaf.make_project(root, self.NETCDF_HARNESS, CORIOLIS)
        self.include, self.lib = root / "netcdf" / "include", root / "netcdf" / "lib"
        self._install_library()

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
    def test_the_generator_receives_the_external_library_and_its_build_flags(self) -> None:
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "generate",
                             "--target", "fortran_cpu_netcdf", "--with-deps",
                             script={"reuse_host_interpreter": True})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        request = self._generator_request()
        profile = json.loads((self.project / request["sandbox_profile_ref"]).read_text(
            encoding="utf-8"))
        # This class's binaries run where the leaf runs: no build-only sentence.
        self.assertIsNone(request["run_unavailable"])
        for root in (self.include, self.lib):
            self.assertIn(str(root), request["toolchain_ro_roots"])
            self.assertIn(str(root), profile["runtime_ro_bind_paths"])

        prefix = f"[fake tree text] {NODE_KEY} generate.generate "
        texts = json.loads(next(line for line in done.stdout.splitlines()
                                if line.startswith(prefix))[len(prefix):])
        lines = texts["deps/Makefile"].splitlines()
        libinc = next(line for line in lines if line.startswith("LIBINC"))
        libs = next(line for line in lines if line.startswith("LIBS"))
        self.assertIn(f"-I{self.include}", libinc)
        self.assertIn(str(self.lib / "libnetcdff.so"), libs)
        self.assertIn("-fopenmp", next(line for line in lines if line.startswith("FFLAGS")))
        self.assertIn("the control file the host built them with", texts["CONTRACT.md"])


_NETCDF_LIBS = sorted(Path("/usr/lib/x86_64-linux-gnu").glob("libnetcdff.so*"))


@pytest.mark.workflow_e2e
@unittest.skipUnless(any(p.name == "libnetcdff.so" for p in _NETCDF_LIBS)
                     and Path("/usr/include/netcdf.mod").is_file(),
                     "the host has no netcdf-fortran library")
class TwoTargetFakeLeafTests(unittest.TestCase):
    """The Coriolis component on two targets, `fortran_cpu` and `fortran_cpu_netcdf`, whose
    contract is shared and whose agreement is compared (issue #816 W-5b, row (l))."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.project = _component_project(root)
        shutil.copytree(fake_leaf.FRAMEWORK / "sample" / "spec"
                        / NetcdfTargetFakeLeafTests.NETCDF_HARNESS,
                        self.project / "spec" / NetcdfTargetFakeLeafTests.NETCDF_HARNESS)
        target = self.project / "spec/targets/fortran_cpu_netcdf.yaml"
        profile = yaml.safe_load(target.read_text(encoding="utf-8"))
        profile["execution"] = {"threads_per_rank": 1}
        target.write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
        include, lib = root / "netcdf" / "include", root / "netcdf" / "lib"
        include.mkdir(parents=True)
        lib.mkdir()
        shutil.copy("/usr/include/netcdf.mod", include)
        for path in _NETCDF_LIBS:
            shutil.copy(path, lib, follow_symlinks=False)
        (self.project / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1, "sites": {"local": {"executes": ["cpu"], "libraries": {
                "netcdf_fortran": {"include": str(include), "lib": str(lib)}}}}}),
            encoding="utf-8")
        shutil.copytree(_certified_workspace("validate"), self.project / "workspace")
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    def _run(self, target: str, *args: str, **script: object) -> tuple[int, str]:
        script["reuse_host_interpreter"] = True
        done = fake_leaf.run(self.project, f"spec/{CORIOLIS}", "validate", "--target", target,
                             "--with-deps", *args, script=script)
        return done.returncode, done.stdout

    def _readiness(self, target: str) -> tuple[bool, str | None]:
        return ort._verify_dep_stage_detail(
            self.project, "component", NODE, "0.2.1", "aggregate_verdict",
            target=load_target_profile(self.project, target))

    def test_a_target_with_evidence_only_on_the_earlier_revision_holds_agreement(self) -> None:
        """Both targets agree on the base. A review on `fortran_cpu` publishes a revision and
        that run passes on it; `fortran_cpu_netcdf` holds evidence only over the base, so the
        node's agreement is `pending` and the node is not ready as a dependency (on either
        target), though the run itself passed. Once `fortran_cpu_netcdf` runs the revision,
        the two agree and the node is ready."""
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        self.assertEqual(self._readiness("fortran_cpu"), (True, None))
        code, out = self._run("fortran_cpu", "--rederive", "source_review",
                              reviews={NODE_KEY: [_tested(_review_test(case=False))]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn('"event": "test_contract_revised"', out)
        # The event names the target it waits on, and the operator's line shows it (round 1
        # T7: an event without its pending list printed `pending on ?`).
        self.assertIn("cross-target pending on fortran_cpu_netcdf (compared with: none)", out)
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                ready, reason = self._readiness(target)
                self.assertFalse(ready)
                self.assertIn(
                    "cross_target_pending:fortran_cpu_netcdf" if target == "fortran_cpu"
                    else "validate", str(reason))
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._readiness(target), (True, None))

    def test_a_base_re_derived_over_a_contract_without_review_tests_holds_the_peer_pending(
            self) -> None:
        """C5 (stage D-2, DN: a new base records the revision it replaces): both targets agree
        on the base B0, which holds no test of `origin: review`. The node's `tests.md` changes
        and only `fortran_cpu` runs: it derives a new base B1 (its contract states one
        tolerance otherwise), which carries nothing and still records B0 as its predecessor.
        `fortran_cpu_netcdf`'s evidence is over B0 only, so the agreement is pending and
        `fortran_cpu` is not ready alone; once `fortran_cpu_netcdf` runs B1 the two agree and
        both are ready."""
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        (b0,) = self._ir_metas()
        tests_md = self.project / "spec" / CORIOLIS / "tests.md"
        tests_md.write_text(tests_md.read_text(encoding="utf-8")
                            + "\nThe tolerances above are absolute.\n", encoding="utf-8")
        loosened = {"replace": [["    value: 1.0e-12\n  - test_id: l0_pointwise_formula_pass",
                                 "    value: 2.0e-12\n  - test_id: l0_pointwise_formula_pass"]]}
        code, out = self._run("fortran_cpu", contracts={NODE_KEY: [loosened]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out)[:2], ["test_contract.generate", "test_contract.verify"])
        metas = self._ir_metas()
        (b1,) = [i for i in metas if i != b0]
        self.assertNotEqual(metas[b1]["output_hash"], metas[b0]["output_hash"])
        self.assertEqual(metas[b1]["carried_from"], f"workspace/ir/{SAFE}/{b0}")
        self.assertNotIn("carried", metas[b1])
        self.assertFalse((self.project / "workspace" / "ir" / SAFE / b1
                          / "carried_tests.yaml").exists())
        self.assertIn("cross-target pending on fortran_cpu_netcdf", out)
        ready, reason = self._readiness("fortran_cpu")
        self.assertFalse(ready)
        self.assertIn("cross_target_pending:fortran_cpu_netcdf", str(reason))
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._readiness(target), (True, None))

    def test_a_target_disputing_a_test_it_fails_holds_the_peer_pending(self) -> None:
        """Round 2 P-1 (operator decision of 2026-12-16): both targets agree on the base B0.
        `fortran_cpu` re-derives the contract as B0', which states the opposite sign; its
        standing source fails it, its repair disputes the test, the decider finds a
        translation error, B0' is revoked and B1 is derived over it (`carried_from` B0', a
        revoked contract). `fortran_cpu_netcdf`'s evidence is over B0, which B0' replaced: the
        walk passes the revoked B0' and reaches it, so the peer is pending and `fortran_cpu`
        is not ready with `no_comparand`. Once the peer runs B1, the two agree."""
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        (b0,) = self._ir_metas()
        # B1 states one tolerance otherwise, so its bytes are not B0's (a B1 identical to B0
        # would find the peer's run over B0 a comparand outright).
        loosened = {"replace": [["    value: 1.0e-12\n  - test_id: l0_pointwise_formula_pass",
                                 "    value: 2.0e-12\n  - test_id: l0_pointwise_formula_pass"]]}
        code, out = self._run("fortran_cpu", "--rederive", "test_contract",
                              contracts={NODE_KEY: ["contract_sign.yaml", loosened]},
                              disputes={NODE_KEY: [_DISPUTE]},
                              dispute_decisions={NODE_KEY: [["translation_error"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out).count("test_contract.dispute"), 1)
        metas = self._ir_metas()
        (sign,) = [i for i, m in metas.items() if m["verification_status"] == "revoked"]
        (b1,) = [i for i in metas if i not in (b0, sign)]
        self.assertEqual(metas[sign]["carried_from"], f"workspace/ir/{SAFE}/{b0}")
        self.assertEqual(metas[b1]["carried_from"], f"workspace/ir/{SAFE}/{sign}")
        self.assertEqual(metas[b1]["verification_status"], "pass")
        self.assertNotEqual(metas[b1]["output_hash"], metas[b0]["output_hash"])
        self.assertIn("cross-target pending on fortran_cpu_netcdf", out)
        ready, reason = self._readiness("fortran_cpu")
        self.assertFalse(ready)
        self.assertIn("cross_target_pending:fortran_cpu_netcdf", str(reason))
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._readiness(target), (True, None))

    # --- issue #816 stage D-1: the two-target C4 routes ------------------------------------

    def _files(self, target: str, pattern: str) -> dict[Path, str]:
        """The text of each file of `target`'s pipelines that `pattern` names, oldest first."""
        return {path: path.read_text(encoding="utf-8") for path in sorted(
            (self.project / "workspace").glob(f"pipelines/{SAFE}/{target}/*/{pattern}"),
            key=lambda path: path.stat().st_mtime_ns)}

    def _generations(self, out: str) -> int:
        return out.count(f"[fake leaf] {NODE_KEY} generate.generate ")

    def test_a_repair_on_one_target_leaves_the_peer_s_verdict_standing(self) -> None:
        """C4 (4.3): both targets pass a revision holding a review's test. A source on
        `fortran_cpu` then fails that test and is repaired under the same revision; the peer's
        verdict is not made pending by it: its records are untouched, and the node stays ready
        on both targets. (Both sources of the repair end with a comment the first source has
        not, so the repair is built and run rather than skipped onto that source's run.)"""
        code, out = self._run("fortran_cpu", "--rederive", "source_review",
                              reviews={NODE_KEY: [_tested(_review_test(case=False))]})
        self.assertEqual(code, 0, out[-8000:])
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        peer = self._files("fortran_cpu_netcdf", f"runs/*/{SAFE}/*.json")
        revisions = [p for p in (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json")
                     if json.loads(p.read_text(encoding="utf-8")).get("revision_of")]
        self.assertEqual(len(revisions), 1)
        code, out = self._run("fortran_cpu", "--rederive", "generate",
                              bundles={NODE_KEY: ["bundle_sign.json", "bundle.json"]},
                              append={NODE_KEY: "\n! repaired\n"})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._generations(out), 2)
        failed, passed = [json.loads(text) for text in self._files(
            "fortran_cpu", f"runs/*/{SAFE}/verdict.json").values()][-2:]
        self.assertEqual([{t["test_id"]: t["status"] for t in v["per_test"]}[
            "review_hv_source_sign_pass"] for v in (failed, passed)], ["fail", "pass"])
        self.assertEqual(failed["ir_hash"], passed["ir_hash"])
        (revision,) = revisions
        meta = json.loads(revision.read_text(encoding="utf-8"))
        self.assertEqual((passed["ir_hash"], meta["verification_status"]),
                         (meta["output_hash"], "pass"))
        self.assertEqual(self._files("fortran_cpu_netcdf", f"runs/*/{SAFE}/*.json"), peer)
        self.assertNotIn("cross-target pending", out)
        for target in ("fortran_cpu_netcdf", "fortran_cpu"):
            with self.subTest(target=target):
                self.assertEqual(self._readiness(target), (True, None))

    def _stop_at_the_budget_then_correct_on_the_peer(self, last: str) -> dict:
        """`fortran_cpu`'s contract states the opposite sign: its source fails until the retry
        budget is spent, the last repair writing `last`. `fortran_cpu_netcdf`'s generator then
        disputes the test, the decider finds a translation error, and the peer passes the
        corrected contract, which its author writes other than the first contract (one
        predicate is written `le 1.25e-13` for `eq 0`), so no run over that one answers for it.
        The stopped target's last source, and its orchestration."""
        contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
            encoding="utf-8"))
        (predicate,) = [p for p in contract["io_contract"]["predicates"]
                        if (p["test_id"], p["quantity"])
                        == ("l0_zero_f_gives_zero_source_pass", "max_abs_s")]
        predicate.update(op="le", value=1.25e-13)
        corrected = self.project.parent / "contract_corrected.yaml"
        corrected.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
        repairs = ["bundle.json"] * (wc.MAX_ATTEMPTS_PER_PHASE - 1) + [last]
        # B1 states one tolerance otherwise, so its bytes are not B0's (a B1 identical to B0
        # would find the peer's run over B0 a comparand outright).
        loosened = {"replace": [["    value: 1.0e-12\n  - test_id: l0_pointwise_formula_pass",
                                 "    value: 2.0e-12\n  - test_id: l0_pointwise_formula_pass"]]}
        code, out = self._run("fortran_cpu", "--rederive", "test_contract",
                              contracts={NODE_KEY: ["contract_sign.yaml", loosened]},
                              bundles={NODE_KEY: repairs})
        self.assertNotEqual(code, 0)
        self.assertIn("retry_budget_exhausted", out)
        self.assertEqual(self._generations(out), wc.MAX_ATTEMPTS_PER_PHASE)
        orchestration = re.search(r"\borch=(\S+)", out).group(1)
        stopped = [json.loads(text) for text in self._files(
            "fortran_cpu", "source/*/source_meta.json").values()]
        code, out = self._run("fortran_cpu_netcdf", disputes={NODE_KEY: [_DISPUTE]},
                              contracts={NODE_KEY: [str(corrected)]},
                              dispute_decisions={NODE_KEY: [["translation_error"]]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(out.count(f"[fake leaf] {NODE_KEY} test_contract.dispute"), 1)
        self.assertEqual(out.count(f"[fake leaf] {NODE_KEY} test_contract.generate"), 1)
        return max(stopped, key=lambda s: s["source_id"]), orchestration

    def _corrected_contract(self) -> dict:
        metas = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(
            (self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))]
        return [m for m in metas if m.get("verification_status") == "pass"][-1]

    def test_a_peer_s_correction_clears_a_target_stopped_at_its_budget(self) -> None:
        """C4 (4.12): a target stopped at its retry budget on a mistranslated test; the peer's
        dispute corrects the predicate. `--resume` of the stopped target runs Validate on the
        same source under the corrected contract, and it passes with no Generate launch."""
        last, stopped = self._stop_at_the_budget_then_correct_on_the_peer("bundle.json")
        code, out = self._run("fortran_cpu", "--resume", "--orchestration-id", stopped)
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._generations(out), 0)
        trial = json.loads(list(self._files(
            "fortran_cpu", f"runs/*/{SAFE}/trial_meta.json").values())[-1])
        self.assertEqual((trial["status"], trial["source"], trial["contract"]),
                         ("pass", last["output_hash"], self._corrected_contract()["output_hash"]))

    def test_a_target_still_failing_the_corrected_contract_is_routed_on_its_run(self) -> None:
        """C4 (4.12), the other half: the stopped target's last source is wrong under both
        contracts (`bundle_hu.json` doubles the hu source). Its `--resume` runs that source
        under the corrected contract, which it fails, and the route reads that run: the
        failed-test route, whose budget the stopped target has spent, so the run stops again,
        naming the run over the corrected contract, with no Generate launch."""
        last, stopped = self._stop_at_the_budget_then_correct_on_the_peer("bundle_hu.json")
        code, out = self._run("fortran_cpu", "--resume", "--orchestration-id", stopped)
        self.assertNotEqual(code, 0)
        self.assertEqual(self._generations(out), 0)
        corrected = self._corrected_contract()["output_hash"]
        runs = [(path.parts[-3], json.loads(text)) for path, text in self._files(
            "fortran_cpu", f"runs/*/{SAFE}/trial_meta.json").items()]
        ((run_id, trial),) = [(r, t) for r, t in runs if t["contract"] == corrected]
        self.assertEqual((trial["status"], trial["source"]), ("fail", last["output_hash"]))
        # The stop is the failed-test route's, read from that run: its budget is spent.
        status = json.loads((self.project / "workspace" / "orchestrations" / stopped
                             / "orchestration_meta.json").read_text(encoding="utf-8"))
        self.assertIn("retry_budget_exhausted", status["reason_detail"])
        self.assertIn(f"asked by {run_id}", status["reason_detail"])

    # --- issue #816 stage D-2: the two-target C5 trials ------------------------------------

    def _leaves(self, out: str) -> list[str]:
        return [line.split()[3] for line in out.splitlines()
                if line.startswith(f"[fake leaf] {NODE_KEY} ")]

    def _review_requests(self, out: str) -> list[dict]:
        return FakeLeafTests._review_requests(self, out)  # type: ignore[arg-type]

    def _ir_metas(self) -> dict[str, dict]:
        return {path.parent.name: json.loads(path.read_text(encoding="utf-8")) for path in
                sorted((self.project / "workspace").glob(f"ir/{SAFE}/*/ir_meta.json"))}

    def test_a_case_one_target_s_review_adds_reopens_the_peer_s_review_in_full(self) -> None:
        """C5 trial 2 (5.7) on two targets. Both certify the base and agree. `fortran_cpu`'s
        review adds a `review` case (a revision), and `fortran_cpu_netcdf` is pending. Its next
        run reviews again, once, in full: the launch stands on the whole revision, and its key
        on the revision's cases. That review adds no case, which ends the exchange: the next
        `fortran_cpu` run launches nothing, and the two agree and are ready. The bound on
        reopened reviews is `FakeLeafTests.test_reviews_reopened_by_added_cases_are_bounded_by_
        the_run_s_budget`."""
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        self.assertEqual(self._leaves(out).count("source_review.verify"), 1)
        code, out = self._run("fortran_cpu", "--rederive", "source_review",
                              reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target pending on fortran_cpu_netcdf", out)
        (revision,) = [m for m in self._ir_metas().values() if m.get("revision_of")]
        ref = f"workspace/ir/{SAFE}/{revision['ir_id']}"
        self.assertIn("review_strong_f", _cases(self.project, ref))
        code, out = self._run("fortran_cpu_netcdf")
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out), ["source_review.verify"])
        (request,) = self._review_requests(out)
        self.assertEqual(request["ir_ref"], ref)
        (review,) = [json.loads(text) for text in self._files(
            "fortran_cpu_netcdf", "review/*/review_meta.json").values()][-1:]
        self.assertEqual(review["derivation_inputs"]["cases"],
                         ort._contract_cases_digest(self.project, ref, NODE_KEY))
        self.assertIn("cross-target agree", out)
        self.assertEqual([m for m in self._ir_metas().values() if m.get("revision_of")],
                         [revision])
        code, out = self._run("fortran_cpu")
        self.assertEqual(code, 0, out[-8000:])
        self.assertNotIn("[fake leaf]", out)
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._readiness(target), (True, None))

    def test_a_target_resumed_over_a_removed_and_an_added_case_reviews_the_revision_in_full(
            self) -> None:
        """C5 trial 4 (5.9). `fortran_cpu_netcdf` (B) completes its source review on R1, the
        certified base, whose `l0_row_f` alone has `f` vary by row, and is stopped (the driver
        dies before Build). `fortran_cpu` (A) then re-derives the base without that case (R2;
        a removal is a re-derived base, W-5 Q5) and its review adds a case that does not vary
        `f` by row (R3, a revision of R2). B's `--resume` stands directly on R3 (TestContract
        selects it; R3 is no revision of R1's, so nothing is adopted) and its review runs again
        over R3 in full, the launch standing on R3, whose every case is seeded, and its blocking
        finding (`major`, scripted: naming the comparison the removed case exercised is the
        reviewer's judgment) stops it before Build. No review is incremental on the host: a
        reopened review is always over the whole current contract (DN §Not verified, W-5b)."""
        code, out = self._run("fortran_cpu_netcdf", die_before_phase={NODE_KEY: "build"})
        self.assertEqual(code, 17, out[-8000:])
        self.assertEqual(self._leaves(out), ["generate.generate", "source_review.verify"])
        stopped = re.findall(rf"spec=spec/{CORIOLIS} \S+ orch=(\S+)", out)[-1]
        (r1,) = self._ir_metas()
        code, out = self._run(
            "fortran_cpu", "--rederive", "test_contract",
            contracts={NODE_KEY: [str(_contract_without(self.project.parent, "l0_row_f"))]},
            reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        metas = self._ir_metas()
        (r3,) = [i for i, m in metas.items() if m.get("revision_of")]
        r2 = metas[r3]["revision_of"]
        self.assertEqual(sorted(metas), sorted([r1, r2, r3]))
        self.assertNotIn("revision_of", metas[r2])
        cases = {i: _cases(self.project, f"workspace/ir/{SAFE}/{i}") for i in (r1, r2, r3)}
        self.assertIn("l0_row_f", cases[r1])
        self.assertEqual(set(cases[r1]) - set(cases[r2]), {"l0_row_f"})
        self.assertEqual(set(cases[r3]) - set(cases[r2]), {"review_strong_f"})

        code, out = self._run("fortran_cpu_netcdf", "--resume", "--orchestration-id", stopped,
                              reviews={NODE_KEY: [_fail("major")]})
        self.assertNotEqual(code, 0)
        self.assertIn("dev_verify_major", out)
        self.assertNotIn('"event": "contract_revision_adopted"', out)
        self.assertEqual(self._leaves(out), ["source_review.verify"])
        # The stopped run's review and the resume's, in the one orchestration.
        self.assertEqual([r["ir_ref"] for r in self._review_requests(out)],
                         [f"workspace/ir/{SAFE}/{r}" for r in (r1, r3)])
        first, again = [json.loads(text) for text in self._files(
            "fortran_cpu_netcdf", "review/*/review_meta.json").values()]
        self.assertEqual((first["verification_status"], again["verification_status"]),
                         ("pass", "fail"))
        self.assertEqual(first["derivation_inputs"]["cases"], ort._contract_cases_digest(
            self.project, f"workspace/ir/{SAFE}/{r1}", NODE_KEY))
        self.assertEqual(again["source"], first["source"])
        self.assertEqual(self._files("fortran_cpu_netcdf", "binary/*/binary_meta.json"), {})
        self.assertFalse(self._readiness("fortran_cpu_netcdf")[0])

    def test_three_targets_disagree_or_agree_and_the_third_stays_absent(self) -> None:
        """C5 three targets (5.14). A third target, `fortran_cpu_c`, a test-only copy of the
        `fortran_cpu` profile, is declared and never run. The contract's cross-target tolerance
        is tightened to 1e-15 (a re-derived base), and `fortran_cpu_netcdf`'s source scales
        `S` by 1 + 1e-11, which each target's own tests accept and the comparison does not:
        A and B disagree, neither is ready, and C is absent (`source_not_found`), not pending.
        `fortran_cpu_netcdf` regenerated with the shared source then agrees with `fortran_cpu`:
        both are ready, recorded with C still absent and never started (no pipeline, no
        leaf)."""
        profile = yaml.safe_load((self.project / "spec/targets/fortran_cpu.yaml").read_text(
            encoding="utf-8"))
        profile["target_id"] = "fortran_cpu_c"
        (self.project / "spec/targets/fortran_cpu_c.yaml").write_text(
            yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
        contract = yaml.safe_load((fake_leaf.DOCUMENTS / NODE / "contract.yaml").read_text(
            encoding="utf-8"))
        for predicate in contract["io_contract"]["predicates"]:
            if predicate["quantity"] == "cross_target_state_agreement":
                predicate["value"] = 1.0e-15
        tight = self.project.parent / "contract_tight.yaml"
        tight.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
        bundle = json.loads((fake_leaf.DOCUMENTS / NODE / "bundle.json").read_text(
            encoding="utf-8"))
        (model,) = [f for f in bundle["files"] if f["role"] == "model"]
        for term in ("* U(3, i, j)", "* U(2, i, j)"):
            self.assertIn(term, model["content"])
            model["content"] = model["content"].replace(term, f"{term} * (1.0_dp + 1.0e-11_dp)")
        scaled = self.project.parent / "bundle_scaled.json"
        scaled.write_text(json.dumps(bundle), encoding="utf-8")
        code, out = self._run("fortran_cpu", "--rederive", "test_contract",
                              contracts={NODE_KEY: [str(tight)]})
        self.assertEqual(code, 0, out[-8000:])
        code, out = self._run("fortran_cpu_netcdf", bundles={NODE_KEY: [str(scaled)]})
        self.assertNotEqual(code, 0)
        self.assertIn("cross-target disagree with fortran_cpu", out)
        (verdict,) = [json.loads(text) for text in self._files(
            "fortran_cpu_netcdf", f"runs/*/{SAFE}/verdict.json").values()]
        self.assertEqual(verdict["self_verdict"], "pass")

        def agreement(target: str):  # type: ignore[no-untyped-def]
            return ort.cross_target_agreement(self.project, NODE_KEY, resolver=(
                ort.DerivationResolver(self.project,
                                       target=load_target_profile(self.project, target))))

        for target, peer in (("fortran_cpu", "fortran_cpu_netcdf"),
                             ("fortran_cpu_netcdf", "fortran_cpu")):
            with self.subTest(target=target):
                ready, reason = self._readiness(target)
                self.assertFalse(ready)
                self.assertIn(f"cross_target_disagreement:{peer}", str(reason))
                found = agreement(target)
                self.assertEqual((found.status, found.pending), ("disagree", []))
                self.assertIn({"target_id": "fortran_cpu_c", "reason": "source_not_found"},
                              found.absent)
        self.assertIn("source_not_found", str(self._readiness("fortran_cpu_c")[1]))
        code, out = self._run("fortran_cpu_netcdf", "--rederive", "generate")
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree (compared with: fortran_cpu)", out)
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._readiness(target), (True, None))
                found = agreement(target)
                self.assertEqual((found.status, found.pending), ("agree", []))
                self.assertIn({"target_id": "fortran_cpu_c", "reason": "source_not_found"},
                              found.absent)
        self.assertFalse((self.project / "workspace" / "pipelines" / SAFE
                          / "fortran_cpu_c").exists())
        self.assertFalse(self._readiness("fortran_cpu_c")[0])

    #: A changed test-reviewer transformation (C5 trial 8), as the run's `versions` sets it.
    _BUMP: ClassVar[dict[str, str]] = {"TEST_CONTRACT_VERIFY_CONTRACT_VERSION":
                                       f"{leaf_contract.TEST_CONTRACT_VERIFY_CONTRACT_VERSION}"
                                       "-trial-8"}

    def _bumped_readiness(self, target: str) -> tuple[bool, str | None]:
        """`_readiness` with the changed transformation the runs had."""
        from unittest import mock
        (name, value), = self._BUMP.items()
        with mock.patch.object(leaf_contract, name, value):
            return self._readiness(target)

    def _rejects_the_sign_defect(self) -> None:
        """`fortran_cpu`'s source with the hv source's sign reversed fails the review's test
        `review_hv_source_sign_pass` (the regression), and the certified run of its repair
        passes it."""
        before = set(self._files("fortran_cpu", f"runs/*/{SAFE}/verdict.json"))
        code, out = self._run("fortran_cpu", "--rederive", "generate", versions=self._BUMP,
                              bundles={NODE_KEY: ["bundle_sign.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out).count("generate.generate"), 2)
        (failed,) = [verdict for verdict in (json.loads(text) for path, text in self._files(
            "fortran_cpu", f"runs/*/{SAFE}/verdict.json").items() if path not in before)
            if verdict["self_verdict"] == "fail"]
        self.assertEqual([t["status"] for t in failed["per_test"]
                          if t["test_id"] == "review_hv_source_sign_pass"], ["fail"])
        # The repair is the first source's bytes again, so it may stand on that source's run.
        from unittest import mock
        (name, value), = self._BUMP.items()
        with mock.patch.object(leaf_contract, name, value):
            ok, cert = ort._phase_certified(self.project, "none", NODE_KEY, "validate",
                                            target=load_target_profile(self.project,
                                                                       "fortran_cpu"))
        self.assertTrue(ok, cert)
        (verdict,) = (self.project / "workspace" / "pipelines" / SAFE / "fortran_cpu").glob(
            f"*/runs/{cert['run_id']}/{SAFE}/verdict.json")
        self.assertEqual([t["status"] for t in json.loads(verdict.read_text(
            encoding="utf-8"))["per_test"] if t["test_id"] == "review_hv_source_sign_pass"],
            ["pass"])

    def test_a_regression_published_before_a_rebase_reaches_the_successor_once(self) -> None:
        """C5 trial 8 (5.13), order 1: `fortran_cpu_netcdf`'s review publishes a regression
        (a `review` test and its case) as a revision R1 of the base B0. Then the test
        reviewer's transformation changes (`versions`: an upgrade), which moves the contract's
        key: `fortran_cpu`'s run derives a new base B1, seeded R1's review tests, and B1 carries
        the regression exactly once, recording R1 as where it came from. A source with the
        defect fails it on B1, and the repaired source passes it. Until `fortran_cpu_netcdf`
        has evidence on B1 the comparison is pending (its evidence is over R1, which B1 carried
        from, `evidence_predecessors`), so `fortran_cpu` is not ready alone; re-run on B1 it
        agrees, and both are ready."""
        code, out = self._run("fortran_cpu_netcdf", reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        (r1,) = [i for i, m in self._ir_metas().items() if m.get("revision_of")]
        b0 = self._ir_metas()[r1]["revision_of"]
        code, out = self._run("fortran_cpu", versions=self._BUMP)
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out)[:2], ["test_contract.generate", "test_contract.verify"])
        metas = self._ir_metas()
        (b1,) = [i for i in metas if i not in (b0, r1)]
        self.assertNotEqual(metas[b1]["derivation_key"], metas[b0]["derivation_key"])
        self.assertEqual(metas[b1]["carried_from"], f"workspace/ir/{SAFE}/{r1}")
        self.assertEqual([c["test_id"] for c in metas[b1]["carried"]],
                         ["review_hv_source_sign_pass"])
        contract = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / b1
                                   / "spec.ir.yaml").read_text(encoding="utf-8"))
        self.assertEqual([t["test_id"] for t in contract["io_contract"]["tests"]].count(
            "review_hv_source_sign_pass"), 1)
        self.assertEqual(_cases(self.project, f"workspace/ir/{SAFE}/{b1}").count(
            "review_strong_f"), 1)
        self.assertIn("cross-target pending on fortran_cpu_netcdf", out)
        self._rejects_the_sign_defect()
        ready, reason = self._bumped_readiness("fortran_cpu")
        self.assertFalse(ready)
        self.assertIn("cross_target_pending:fortran_cpu_netcdf", str(reason))
        code, out = self._run("fortran_cpu_netcdf", versions=self._BUMP)
        self.assertEqual(code, 0, out[-8000:])
        self.assertIn("cross-target agree", out)
        self.assertEqual([m for m in self._ir_metas().values() if m.get("revision_of")],
                         [metas[r1]])
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._bumped_readiness(target), (True, None))

    def test_a_regression_proposed_before_a_rebase_is_published_on_the_successor_once(
            self) -> None:
        """C5 trial 8 (5.13), order 2: `fortran_cpu_netcdf`'s review proposes the regression
        against the base B0 and its test reviewer admits it, but the driver dies before the
        publication. The test reviewer's transformation then changes and `fortran_cpu` derives
        the new base B1 (nothing to carry: B0 has no review test). `fortran_cpu_netcdf`,
        resumed under the change (its harness first certified under it), stands on B1, reviews
        again and publishes the regression once, as a revision R of B1; nothing is published
        over B0. The host keeps nothing of the admitted, unpublished proposal across the
        driver's death (round 2 P-6): the admissions are the review substep's in-process state,
        no revision and no certified review is written, and the resumed run reviews B1 afresh.
        The regression reaches R in this order only because the resumed review proposes it
        again, which is scripted (the reviewer's re-finding, a model judgment): carrying it is
        not observed as a host carry here. Its
        agreement is pending on `fortran_cpu`, whose evidence is over B1 only, until
        `fortran_cpu` runs R: there a source with the defect fails the regression, the repaired
        one passes it, and the two agree."""
        code, out = self._run("fortran_cpu_netcdf", reviews={NODE_KEY: [_tested(_review_test())]},
                              publish_before_claim={NODE_KEY: "die"})
        self.assertEqual(code, 17, out[-8000:])
        self.assertIn("driver dies before publishing", out)
        self.assertEqual(self._leaves(out)[-1], "source_review.confirm")
        stopped = re.findall(rf"spec=spec/{CORIOLIS} \S+ orch=(\S+)", out)[-1]
        # Nothing of the admitted proposal is published: B0 is the node's one contract.
        (b0,) = self._ir_metas()
        code, out = self._run("fortran_cpu", versions=self._BUMP)
        self.assertEqual(code, 0, out[-8000:])
        (b1,) = [i for i in self._ir_metas() if i != b0]
        # B1 carries nothing (B0 holds no review test) and records B0 as its predecessor.
        self.assertEqual(self._ir_metas()[b1]["carried_from"], f"workspace/ir/{SAFE}/{b0}")
        self.assertNotIn("carried", self._ir_metas()[b1])
        done = fake_leaf.run(self.project, f"spec/{NetcdfTargetFakeLeafTests.NETCDF_HARNESS}",
                             "validate", "--target", "fortran_cpu_netcdf",
                             script={"versions": self._BUMP, "reuse_host_interpreter": True})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        code, out = self._run("fortran_cpu_netcdf", "--resume", "--orchestration-id", stopped,
                              versions=self._BUMP, reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out), ["source_review.verify", "source_review.confirm"])
        self.assertEqual(self._review_requests(out)[-1]["ir_ref"], f"workspace/ir/{SAFE}/{b1}")
        metas = self._ir_metas()
        (r,) = [i for i, m in metas.items() if m.get("revision_of")]
        self.assertEqual(metas[r]["revision_of"], b1)
        self.assertEqual([t["test_id"] for t in metas[r]["review_tests"]],
                         ["review_hv_source_sign_pass"])
        self.assertIn("cross-target pending on fortran_cpu", out)
        ready, reason = self._bumped_readiness("fortran_cpu_netcdf")
        self.assertFalse(ready)
        self.assertIn("cross_target_pending:fortran_cpu", str(reason))
        self._rejects_the_sign_defect()
        self.assertEqual(sorted(self._ir_metas()), sorted([b0, b1, r]))
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._bumped_readiness(target), (True, None))

    def test_a_crash_on_netcdf_names_the_case_its_file_left_incomplete(self) -> None:
        """C4 (4.6) on `fortran_cpu_netcdf`: the driver opens a case's file before it calls the
        model, so the crash in `l0_general_f` leaves that case's file without its final record.
        The notice names that case, decided by a read of the final record that succeeds (the
        store's `case_ids` lists an incomplete file too), not the next one."""
        code, out = self._run("fortran_cpu_netcdf", "--mode", "prod",
                              bundles={NODE_KEY: ["bundle_crash.json"]})
        self.assertEqual(code, 0, out[-8000:])
        (trial,) = [json.loads(text) for text in self._files(
            "fortran_cpu_netcdf", f"runs/*/{SAFE}/trial_meta.json").values()
            if json.loads(text)["status"] == "fail"]
        notice = trial["failure_excerpt"]
        self.assertIn("\n  the first case with no final record was l0_general_f: inputs ", notice)
        repairs = [json.loads(path.read_text(encoding="utf-8")) for path in
                   (self.project / "workspace").glob("orchestrations/*/launches/*.request.json")]
        self.assertEqual([r["repair_findings"] for r in repairs if r.get("repair_findings")],
                         [notice])


if __name__ == "__main__":
    unittest.main()

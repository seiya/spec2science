"""A component that consumes another component, end to end with scripted leaves (issue #816
W-5b, row (n)): what a change of the dependency does to its certified consumer.

The consumer is the test-only fixture spec
`tools/tests/fixtures/fake_leaf/specs/component/.../dynamics_shallow_water_source_2d_coriolis_doubled`,
whose one operation calls the Coriolis component's once and doubles its result."""

from __future__ import annotations

import fcntl
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pytest
import yaml

from tools import orchestration_runtime as ort
from tools.target_profile import load_target_profile
from tools.tests import fake_leaf, object_cache
from tools.tests.test_fake_leaf import (
    _NETCDF_LIBS,
    CORIOLIS,
    HARNESS,
    NETCDF_HARNESS,
    NODE_KEY,
    SAFE,
    _add_uniform_operation,
    _certified_workspace,
    _replace_once,
    _review_test,
    _tested,
    _trace_judging_value,
)

# Whole-workflow runs: kept out of the default suite (`--e2e`, docs/DEVELOPMENT.md §Test suite budget).
pytestmark = pytest.mark.e2e

CONSUMER_ID = "dynamics_shallow_water_source_2d_coriolis_doubled"
CONSUMER = f"component/dynamics/shallow_water/{CONSUMER_ID}"
CONSUMER_KEY = f"component/{CONSUMER_ID}@0.1.0"
CONSUMER_SAFE = f"component__{CONSUMER_ID}__0.1.0"


def _consumer_project(root: Path) -> Path:
    """`test_fake_leaf._component_project` with the consumer spec added, so the certified
    workspace of that file's rows is current here too."""
    project = fake_leaf.make_project(root, HARNESS, CORIOLIS, CONSUMER)
    for spec in (HARNESS, CORIOLIS):
        shutil.rmtree(project / "spec" / spec / "verification")
    target = project / "spec/targets/fortran_cpu.yaml"
    profile = yaml.safe_load(target.read_text(encoding="utf-8"))
    profile["execution"] = {"threads_per_rank": 1}
    target.write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
    return project


def _run(project: Path, spec: str, until: str, *args: str, **script: object):
    script["fixture_cache"] = str(object_cache._root() / "fake-leaf-builds")
    return fake_leaf.run(project, f"spec/{spec}", until, "--target", "fortran_cpu", *args,
                         script=script)


def _consumer_workspace() -> Path:
    """The workspace in which the consumer is certified through Validate over the certified
    Coriolis component (`--with-deps`, which launches no leaf of the dependency)."""
    root = object_cache._root()
    entry = root / "fake_leaf_consumer_validate_workspace"
    if entry.is_dir():
        return entry
    with open(entry.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not entry.is_dir():
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                project = _consumer_project(Path(tmp))
                shutil.copytree(_certified_workspace("validate"), project / "workspace")
                done = _run(project, CONSUMER, "validate", "--with-deps")
                if done.returncode != 0 or f"[fake leaf] {NODE_KEY} " in done.stdout:
                    raise AssertionError(f"the consumer's first run:\n{done.stdout[-8000:]}")
                (project / "workspace").rename(entry)
    return entry


@pytest.mark.workflow_e2e
class ConsumerFakeLeafTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = _consumer_project(Path(tmp.name))
        shutil.copytree(_consumer_workspace(), self.project / "workspace")
        self.profile = load_target_profile(self.project, "fortran_cpu")
        # As `test_fake_leaf.FakeLeafTests.setUp`: a key recomputed here asks the compiler's
        # version through a per-process cache another file's row may have filled under a mock.
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    def _certified(self, node_key: str, step: str) -> tuple[bool, object]:
        ok, detail = ort._phase_certified(self.project, "none", node_key, step,
                                          target=self.profile)
        return ok, detail

    def _consumer_outputs(self) -> tuple[int, int]:
        """The consumer's binaries and its runs' verdicts."""
        pipelines = self.project / "workspace" / "pipelines" / CONSUMER_SAFE / "fortran_cpu"
        return (len(list(pipelines.glob("*/binary/*/binary_meta.json"))),
                len(list(pipelines.glob(f"*/runs/*/{CONSUMER_SAFE}/verdict.json"))))

    def _leaves(self, out: str, node_key: str) -> list[str]:
        return [line.split()[3] for line in out.splitlines()
                if line.startswith(f"[fake leaf] {node_key} ")]

    def test_a_case_added_to_the_dependency_withholds_the_consumer_until_it_passes(self) -> None:
        """(n1) The dependency's source review publishes a contract revision that adds a case.
        While the dependency's Validate is not current the consumer is not certified; once the
        dependency passes it, the consumer is certified again on its standing build and run:
        no consumer leaf, build or run."""
        self.assertTrue(self._certified(CONSUMER_KEY, "validate")[0])
        self.assertEqual(self._consumer_outputs(), (1, 1))
        done = _run(self.project, CORIOLIS, "source_review", "--rederive", "source_review",
                    reviews={NODE_KEY: [_tested(_review_test())]})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertEqual(self._leaves(done.stdout, NODE_KEY),
                         ["source_review.verify", "source_review.confirm"])
        (revision,) = [meta for meta in (
            json.loads(path.read_text(encoding="utf-8")) for path in
            (self.project / "workspace" / "ir" / SAFE).glob("*/ir_meta.json"))
            if meta.get("revision_of")]
        contract = yaml.safe_load((self.project / "workspace" / "ir" / SAFE / revision["ir_id"]
                                   / "spec.ir.yaml").read_text(encoding="utf-8"))
        self.assertIn("review_strong_f",
                      [case["case_id"] for case in contract["case"]["test_case_set"]])

        # The dependency's Validate is not current, so the consumer is not certified; its build
        # binds the dependency's source alone, which did not move.
        self.assertFalse(self._certified(NODE_KEY, "validate")[0])
        ok, detail = self._certified(CONSUMER_KEY, "validate")
        self.assertFalse(ok)
        self.assertIn("derivation_inputs_unresolvable", str(detail))
        self.assertTrue(self._certified(CONSUMER_KEY, "build")[0])

        done = _run(self.project, CORIOLIS, "validate")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        ok, detail = self._certified(NODE_KEY, "validate")
        self.assertTrue(ok, detail)
        (path,) = (self.project / "workspace" / "pipelines" / SAFE / "fortran_cpu").glob(
            f"*/runs/{detail['run_id']}/{SAFE}/verdict.json")
        verdict = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn(("review_hv_source_sign_pass", "pass"),
                      [(t["test_id"], t["status"]) for t in verdict["per_test"]])
        ok, detail = self._certified(CONSUMER_KEY, "validate")
        self.assertTrue(ok, detail)
        self.assertEqual(self._consumer_outputs(), (1, 1))

        done = _run(self.project, CONSUMER, "validate", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertNotIn("[fake leaf]", done.stdout)
        self.assertEqual(self._consumer_outputs(), (1, 1))

    def test_a_regenerated_dependency_rebuilds_its_consumer_without_regenerating_it(
            self) -> None:
        """(n2) The dependency's model source changes: the consumer is built and validated
        again over it, and no consumer leaf is launched (`test_fake_leaf` row (c), with a
        component as the dependency)."""
        done = _run(self.project, CORIOLIS, "validate", "--rederive", "generate",
                    append={NODE_KEY: "\n! regenerated\n"})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertIn("generate.generate", self._leaves(done.stdout, NODE_KEY))
        self.assertFalse(self._certified(CONSUMER_KEY, "build")[0])

        done = _run(self.project, CONSUMER, "validate", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertEqual(self._leaves(done.stdout, CONSUMER_KEY), [])
        self.assertEqual(self._leaves(done.stdout, NODE_KEY), [])
        self.assertEqual(self._consumer_outputs(), (2, 2))
        ok, detail = self._certified(CONSUMER_KEY, "validate")
        self.assertTrue(ok, detail)


    # --- issue #816 stage D-2: C5 trial 7, the dependency's published surface ----------------

    def _consumer_ir_metas(self) -> dict[str, dict]:
        return {path.parent.name: json.loads(path.read_text(encoding="utf-8")) for path in
                sorted((self.project / "workspace" / "ir" / CONSUMER_SAFE).glob(
                    "*/ir_meta.json"))}

    def test_a_dependency_text_change_outside_its_surface_leaves_the_consumer_eligible(
            self) -> None:
        """C5 trial 7 (5.12), the second half. The dependency's `controlled_spec.md` changes
        outside its published surface (a sentence added to §6). The dependency's own
        producers run again on it; its consumer's base and source stay eligible (their keys
        bind the dependency's surface, which did not move), and the consumer's next run
        launches nothing and is certified."""
        spec = self.project / "spec" / CORIOLIS / "controlled_spec.md"
        _replace_once(spec, "## 7. Traceability",
                      "Forbid a source that reads `U` outside the cell it writes.\n\n"
                      "## 7. Traceability")
        done = _run(self.project, CORIOLIS, "validate")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertIn("generate.generate", self._leaves(done.stdout, NODE_KEY))
        for step in ("test_contract", "generate"):
            with self.subTest(step=step):
                self.assertTrue(self._certified(CONSUMER_KEY, step)[0])
        done = _run(self.project, CONSUMER, "validate", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertEqual(self._leaves(done.stdout, CONSUMER_KEY), [])
        self.assertEqual(self._leaves(done.stdout, NODE_KEY), [])
        self.assertEqual(len(self._consumer_ir_metas()), 1)
        ok, detail = self._certified(CONSUMER_KEY, "validate")
        self.assertTrue(ok, detail)

    def test_an_operation_added_to_the_dependency_re_derives_the_consumer_s_base(
            self) -> None:
        """C5 trial 7 (5.12). The consumer holds a review's test (a revision of its base). The
        dependency then adds a second operation to its §5.1 (`..._apply_uniform`), keeping the
        one the consumer calls as it was, and is certified with a source of both. The
        published surface, which the consumer binds whole, moved: the consumer's run derives
        a new base, its author seeded the review's test and keeping it (scripted), generates
        and reviews again, and certifies on that base, which holds the test, with no launch
        of the dependency's leaves."""
        test = _review_test("maxabs(is_hv * (final.S + 2 * f_cell * roll(initial.U, 1, 0, 0)))",
                            case=False, test_id="review_doubled_hv_sign_pass")
        done = _run(self.project, CONSUMER, "validate", "--rederive", "source_review",
                    reviews={CONSUMER_KEY: [_tested(test)]})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        (revision,) = [i for i, m in self._consumer_ir_metas().items() if m.get("revision_of")]
        _add_uniform_operation(self.project)
        done = _run(self.project, CORIOLIS, "validate",
                    bundles={NODE_KEY: ["bundle_two_operations.json"]})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertIn("generate.generate", self._leaves(done.stdout, NODE_KEY))
        self.assertFalse(self._certified(CONSUMER_KEY, "test_contract")[0])
        done = _run(self.project, CONSUMER, "validate", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertEqual(self._leaves(done.stdout, NODE_KEY), [])
        self.assertEqual(self._leaves(done.stdout, CONSUMER_KEY), [
            "test_contract.generate", "test_contract.verify", "generate.generate",
            "source_review.verify"])
        self.assertIn('carried_tests.yaml"', next(
            line for line in done.stdout.splitlines()
            if line.startswith(f"[fake tree] {CONSUMER_KEY} test_contract.generate ")))
        (base,) = [m for m in self._consumer_ir_metas().values() if m.get("carried")]
        self.assertEqual(base["carried_from"], f"workspace/ir/{CONSUMER_SAFE}/{revision}")
        self.assertEqual([(c["test_id"], c["kept"]) for c in base["carried"]],
                         [("review_doubled_hv_sign_pass", "review_doubled_hv_sign_pass")])
        ok, detail = self._certified(CONSUMER_KEY, "validate")
        self.assertTrue(ok, detail)
        self.assertEqual(detail["ir_ref"], f"workspace/ir/{CONSUMER_SAFE}/{base['ir_id']}")
        path = (self.project / detail["pipeline_ref"] / "runs" / detail["run_id"]
                / CONSUMER_SAFE / "verdict.json")
        verdict = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn(("review_doubled_hv_sign_pass", "pass"),
                      [(t["test_id"], t["status"]) for t in verdict["per_test"]])


@pytest.mark.workflow_e2e
class ConsumerJudgingValueTests(unittest.TestCase):
    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_a_consumer_s_judging_value_reaches_no_run_and_the_host_evaluates_it(self) -> None:
        """C1 (issue #816 stage D, row 1.1) over the consumer, end to end from a cold
        workspace on the sample's full profile: its ordinary run, its checked build's, its
        thread sweep and its quality check are traced, as are its dependencies' (the private
        suite's runs among them: the consumer declares none). A planted threshold and its
        predicate's expression reach none of them nor the consumer's driver, and the host's
        verdict evaluates the threshold (`test_fake_leaf._trace_judging_value`). The consumer
        has no continuation case, and no fake-leaf fixture does: the continuation run's
        environment is observed at unit level alone (`test_build_tree`)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = fake_leaf.make_project(Path(tmp.name), HARNESS, CORIOLIS, CONSUMER)
        self.assertFalse((project / "spec" / CONSUMER / "verification").exists())
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()
        # `1827364519`: the value's digits in any spelling, as in the component's row.
        runs = _trace_judging_value(
            self, project, CONSUMER, CONSUMER_KEY, CONSUMER_SAFE,
            ("l0_doubled_formula_pass", "pointwise_max_dev"), 9.1827364519e-13, "1827364519")
        # The dependency's private suite ran under the same trace.
        self.assertTrue(any("private_verify" in r["cwd"] for r in runs))


@pytest.mark.workflow_e2e
@unittest.skipUnless(any(p.name == "libnetcdff.so" for p in _NETCDF_LIBS)
                     and Path("/usr/include/netcdf.mod").is_file(),
                     "the host has no netcdf-fortran library")
class TwoTargetConsumerFakeLeafTests(unittest.TestCase):
    """The consumer and the Coriolis component on two targets, `fortran_cpu` (certified) and
    `fortran_cpu_netcdf`, as `test_fake_leaf.TwoTargetFakeLeafTests` sets them up (issue #816
    stage D-2, row 5.17)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.project = _consumer_project(root)
        harness = NETCDF_HARNESS
        shutil.copytree(fake_leaf.FRAMEWORK / "sample" / "spec" / harness,
                        self.project / "spec" / harness)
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
        shutil.copytree(_consumer_workspace(), self.project / "workspace")
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    def _run(self, spec: str, target: str, *args: str, **script: object):
        script["reuse_host_interpreter"] = True
        return fake_leaf.run(self.project, f"spec/{spec}", "validate", "--target", target,
                             *args, script=script)

    def _ready(self, target: str) -> tuple[bool, object]:
        return ort._verify_dep_stage_detail(
            self.project, "component", CONSUMER_ID, "0.1.0", "aggregate_verdict",
            target=load_target_profile(self.project, target))

    def test_the_consumer_on_two_targets_is_repaired_and_follows_its_dependency(self) -> None:
        """Row 5.17: the consumer of the C4 and C5 rows on two targets. The sample's consumer
        `shallow_water2d_rotating` is not a host fixture (its closure is about six nodes, which
        the W-5 plan rejected as heavy); the test-only consumer `coriolis_doubled` stands in.
        On `fortran_cpu_netcdf` the consumer's first source triples the dependency's result,
        fails its own test, and is repaired by its generator (a C4 route); the dependency's two
        targets agree, and the consumer is ready on both (its contract declares no cross-target
        predicate, so its own comparison is not applicable). The dependency's source is then
        regenerated on `fortran_cpu` (a C5 dependency change), still agreeing with its peer:
        the consumer there is built and validated again with no leaf of its own, and stays
        ready on both targets."""
        bundle = json.loads((fake_leaf.DOCUMENTS / CONSUMER_ID / "bundle.json").read_text(
            encoding="utf-8"))
        (model,) = bundle["files"]
        assert model["content"].count("S = 2.0_dp * S") == 1
        model["content"] = model["content"].replace("S = 2.0_dp * S", "S = 3.0_dp * S")
        tripled = self.project.parent / "bundle_tripled.json"
        tripled.write_text(json.dumps(bundle), encoding="utf-8")
        done = self._run(CONSUMER, "fortran_cpu_netcdf", "--with-deps",
                         bundles={CONSUMER_KEY: [str(tripled)]})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        leaves = ConsumerFakeLeafTests._leaves
        self.assertEqual(leaves(self, done.stdout, CONSUMER_KEY).count(  # type: ignore[arg-type]
            "generate.generate"), 2)
        self.assertIn("generate.generate",
                      leaves(self, done.stdout, NODE_KEY))  # type: ignore[arg-type]
        verdicts = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(
            (self.project / "workspace" / "pipelines" / CONSUMER_SAFE / "fortran_cpu_netcdf")
            .glob(f"*/runs/*/{CONSUMER_SAFE}/verdict.json"))]
        self.assertEqual(sorted(v["self_verdict"] for v in verdicts), ["fail", "pass"])
        (failed,) = [v for v in verdicts if v["self_verdict"] == "fail"]
        self.assertEqual({t["test_id"]: t["status"] for t in failed["per_test"]}[
            "l0_doubled_formula_pass"], "fail")
        # The dependency's two targets agree; the consumer's contract declares no cross-target
        # predicate, so its own comparison is not applicable.
        self.assertEqual(done.stdout.count("cross-target agree (compared with: fortran_cpu)"), 1)
        self.assertEqual(ort.cross_target_agreement(
            self.project, CONSUMER_KEY, resolver=ort.DerivationResolver(
                self.project, target=load_target_profile(self.project, "fortran_cpu_netcdf"))
        ).status, "not_applicable")
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._ready(target), (True, None))

        done = self._run(CORIOLIS, "fortran_cpu", "--rederive", "generate",
                         append={NODE_KEY: "\n! regenerated\n"})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertIn("cross-target agree (compared with: fortran_cpu_netcdf)", done.stdout)
        done = self._run(CONSUMER, "fortran_cpu", "--with-deps")
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        self.assertNotIn(f"[fake leaf] {CONSUMER_KEY} ", done.stdout)
        cpu = self.project / "workspace" / "pipelines" / CONSUMER_SAFE / "fortran_cpu"
        self.assertEqual((len(list(cpu.glob("*/binary/*/binary_meta.json"))),
                          len(list(cpu.glob(f"*/runs/*/{CONSUMER_SAFE}/verdict.json")))), (2, 2))
        for target in ("fortran_cpu", "fortran_cpu_netcdf"):
            with self.subTest(target=target):
                self.assertEqual(self._ready(target), (True, None))

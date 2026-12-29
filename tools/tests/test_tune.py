"""`tools/tune.py` and the package it writes (issue #926): the comparison and the timing of a
tuner's source against the certified one.

The node is `test_driver_render`'s toy loop node with its extent free, laid out as Build leaves a
certified binary; the selection of a certified output is `run_configuration`'s and is replaced
here (`test_run_configuration` runs it). The package is written, built and run for real, and its
rows run it as a tuner does: `run.py` in a process of its own, with no path to this repository.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from tools import run_configuration as rc
from tools import tune
from tools.backends.language.fortran import runner as f_runner
from tools.tests.object_cache import compile_cached
from tools.tests.orchestration_fixtures import certify_node
from tools.tests.target_fixtures import FORTRAN_CPU, provides_for
from tools.tests.test_driver_render import CPU, DATA, loop_ir

MODEL = (DATA / "drv_toy_model.f90").read_text()
STEP = "    u = u + dt\n"
SOURCE = "drv_toy_model.f90"
HARNESS = "harness_fortran_cpu_model.f90"
MAKEFILE = """FFLAGS ?= -std=f2008 -O0 -fopenmp -J$(OBJDIR) -I$(OBJDIR)
all: ; cd $(OBJDIR) && gfortran $(FFLAGS) harness_fortran_cpu_model.f90 $(CURDIR)/drv_toy_model.f90 \
$(CURDIR)/drv_toy_runner.f90 -o $(BINDIR)/$(BIN)
"""
CONFIG = {"compare": {"extents": ["grid.nx"], "set": {"every": 0}, "vary": {"amp": [2.0, 3.0]}},
          "bench": {"base_case": "m0", "inputs": {"grid.nx": 100}, "repeats": 2}}


def toy_ir() -> dict[str, Any]:
    """Case `m0`, `twin` (the same but for its extent), `other` (another amplitude)."""
    ir = loop_ir(0)
    first = ir["case"]["test_case_set"][0]
    first["inputs"]["amp"] = 1.0
    first["initial_state"]["u"] = "inputs.amp"
    twin, other = copy.deepcopy(first), copy.deepcopy(first)
    twin["case_id"], twin["inputs"]["grid"]["nx"] = "twin", 5
    other["case_id"], other["inputs"]["amp"] = "other", 4.0
    cases = ir["case"]["test_case_set"] = [first, twin, other]
    ids = [c["case_id"] for c in cases]
    ir["io_contract"]["predicates"] = [{
        "test_id": "agree", "quantity": "cross_target_state_agreement", "target_cases": ids,
        "per_case": True, "expr": "maxabs(final.u - comparand.final.u)", "op": "le",
        "value": 1e-10}]
    ir["io_contract"]["tests"] = [{
        "test_id": "agree", "expected_outcome": "pass", "target_cases": ids,
        "quantities": ["cross_target_state_agreement"]}]
    return ir


def variant(line: str) -> str:
    """The certified source with ``line`` after its update of the state."""
    assert MODEL.count(STEP) == 1
    return MODEL.replace(STEP, STEP + f"    {line}\n")


class TuneTest(unittest.TestCase):
    _binary: bytes

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            runner = f_runner.render_runner(toy_ir(), "drv_toy", "harness_fortran_cpu", target=CPU,
                                            harness_provides=provides_for("harness_fortran_cpu"))
            for name, text in ((HARNESS, (DATA / HARNESS).read_text()), (SOURCE, MODEL),
                               ("drv_toy_runner.f90", runner)):
                (work / name).write_text(text)
            compile_cached(["gfortran", "-std=f2008", "-O0", "-fopenmp", HARNESS, SOURCE,
                            "drv_toy_runner.f90", "-o", "bin"], work)
            cls._runner, cls._binary = runner, (work / "bin").read_bytes()

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.pipeline = self.repo / "workspace/pipelines/component__drv_toy__0.1.0/fortran_cpu/p"
        binary = self.pipeline / "binary/b"
        (binary / "src").mkdir(parents=True)
        (binary / "bin").mkdir()
        for name, text in (("Makefile", MAKEFILE), (SOURCE, MODEL),
                           ("drv_toy_runner.f90", self._runner)):
            (binary / "src" / name).write_text(text)
        (binary / "bin/drv_toy_runner").write_bytes(self._binary)
        (binary / "bin/drv_toy_runner").chmod(0o755)
        shutil.copy(DATA / HARNESS, self.repo / HARNESS)
        (binary / "binary_meta.json").write_text(json.dumps({
            "source_source_id": "s", "compiler": "gfortran", "compiler_version": "v",
            "dependency_check": {"closure_bindings": [{"model_source_ref": HARNESS}]}}))
        (self.pipeline / "source/s").mkdir(parents=True)
        self.bundle([SOURCE])
        self.ir = toy_ir()
        (self.repo / "ir").mkdir()
        (self.repo / "spec").mkdir()
        (self.repo / "spec/controlled_spec.md").write_text("# toy\n")
        self.selection = rc.Selection(
            "component/drv_toy@0.1.0", FORTRAN_CPU, "ir",
            self.pipeline.relative_to(self.repo).as_posix(), "b", "r",
            binary / "bin/drv_toy_runner", "spec")
        for target, value in ((tune.rc, "select_certified"), (tune, "gate_findings")):
            patch = mock.patch.object(
                target, value, return_value=self.selection if target is tune.rc else ["noted"])
            patch.start()
            self.addCleanup(patch.stop)
        # fewer sets than a real package has: a row that runs them does not need every remainder
        patch = mock.patch.object(tune, "EXTENT_SETS", 8)
        patch.start()
        self.addCleanup(patch.stop)

    def bundle(self, names: list[str]) -> None:
        (self.pipeline / "source/s/codegen_bundle.json").write_text(
            json.dumps({"files": [{"logical_path": n} for n in names]}))

    def args(self, config: dict[str, Any] | None = None, **kw: Any) -> argparse.Namespace:
        path = self.tmp / "config.yaml"
        path.write_text(yaml.safe_dump(config or CONFIG))
        (self.repo / "ir/spec.ir.yaml").write_text(yaml.safe_dump(self.ir))
        return argparse.Namespace(spec_ref="toy", target="fortran_cpu", config=path, **kw)

    def export(self, config: dict[str, Any] | None = None) -> Path:
        out = self.tmp / "out"
        self.assertEqual(tune.export(self.repo, self.args(config, out=out)), 0)
        return out / "BaseCode"

    def refused(self, text: str, config: dict[str, Any] | None = None) -> None:
        with self.assertRaisesRegex(tune.Refused, text):
            tune.export(self.repo, self.args(config, out=self.tmp / "out"))
        self.assertFalse((self.tmp / "out").exists())

    def run_package(self, package: Path, command: str, source: str) -> tuple[int, Any]:
        (package / "src" / SOURCE).write_text(source)
        other = self.tmp / "other"   # another package named `tools` on the tuner's machine
        (other / "tools").mkdir(parents=True, exist_ok=True)
        (other / "tools/__init__.py").touch()
        env = {**os.environ, "PYTHONPATH": str(other)}
        done = subprocess.run([sys.executable, str(package / "run.py"), command], cwd="/",
                              env=env, capture_output=True, text=True, check=False)
        return done.returncode, json.loads(done.stdout) if done.stdout else done.stderr

    def check(self, source: str, seed: int | None = None) -> tuple[int, Path, dict[str, Any]]:
        path = self.tmp / "returned.f90"
        path.write_text(source)
        rc_ = tune.check(self.repo, self.args(variant=path, seed=seed))
        trial = max((self.pipeline / "tune").iterdir())
        return rc_, trial, json.loads((trial / tune.RECORD).read_text())

    # ------------------------------------------------------------------ the package

    def test_the_package_compares_alone(self) -> None:
        package = self.export()
        rc_, result = self.run_package(package, "test", MODEL)
        # `twin` is `m0` at the set's extent, so each set runs two of the three cases
        self.assertEqual((rc_, result), (0, {"cases": 16, "disagree": {}, "largest": 0.0}))
        # wrong between the contract's amplitudes 1 and 4, where the inputs the other sets draw
        # are, and in the first set at its first extent, which one of its two cases has
        rc_, result = self.run_package(package, "test", variant(
            "if ((u(1) < 1.3_dp .and. nx == 8) .or. (u(1) > 2.05_dp .and. u(1) < 4.05_dp)) &\n"
            "      u(1) = 0.0_dp"))
        self.assertEqual(rc_, 1)
        # (a predicate names its first failing case)
        self.assertEqual({tuple(k.split()[1:]) for k in result["disagree"]},
                         {(f"s{n}", "m0") for n in range(8)})
        self.assertGreater(result["largest"], 1.0)
        rc_, result = self.run_package(
            package, "test", variant("if (nx == 12) u(nx + 1) = u(nx + 1)"))
        self.assertEqual(rc_, 2)
        self.assertIn("variant_checked: the run on set s3", result)

    def test_what_one_process_of_one_size_and_shape_does_not_show(self) -> None:
        package = self.export()
        # a work array that keeps its first size
        rc_, result = self.run_package(package, "test", variant(
            "block\n real(dp), allocatable, save :: kept(:)\n"
            " if (.not. allocated(kept)) allocate(kept(nx))\n"
            " if (size(kept) /= nx) u(1) = 0.0_dp\n end block"))
        self.assertEqual((rc_, len({k.split()[1] for k in result["disagree"]})), (1, 8))
        # a loop split for the certified thread count: the profile's sweep names 2 and 3 as well
        rc_, result = self.run_package(package, "test", variant(
            "block\n integer, external :: omp_get_max_threads\n"
            " if (omp_get_max_threads() == 3) u(1) = 0.0_dp\n end block"))
        self.assertEqual((rc_, {k.split()[1] for k in result["disagree"]}), (1, {"s1", "s4", "s7"}))

    def test_a_kernel_that_says_it_failed_disagrees(self) -> None:
        # a contract whose comparison does not see the state a refused last step leaves
        self.ir["io_contract"]["predicates"][0]["expr"] = (
            "0.0 * maxabs(final.u - comparand.final.u)")
        source = MODEL.replace("    if (mode == 1 .and. stepno == 2) then\n",
                               "    if (stepno == 3) ok = .false.\n"
                               "    if (mode == 1 .and. stepno == 2) then\n")
        self.assertNotEqual(source, MODEL)
        rc_, result = self.run_package(self.export(), "test", source)
        self.assertEqual((rc_, len(result["disagree"]), result["largest"]), (1, 32, 0.0))
        self.assertEqual(set(result["disagree"].values()), {"ok not true in the final capture"})

    def test_a_source_that_cuts_the_timing_case_short_has_no_speedup(self) -> None:
        package = self.export()
        rc_, result = self.run_package(package, "bench", MODEL)
        self.assertEqual((rc_, result["disagree"]), (0, {}))
        median = result["median"]
        self.assertEqual({label: len(t) for label, t in result["seconds"].items()},
                         {"certified": 2, "variant": 2})
        self.assertEqual(result["speedup"], median["certified"] / median["variant"])
        rc_, result = self.run_package(package, "bench", variant("if (nx == 100) return"))
        self.assertEqual((rc_, list(result["disagree"]), result["speedup"]), (1, ["m0"], None))

    def test_a_case_nothing_compares_disagrees(self) -> None:
        package = self.export()
        for path in (package / "sets").glob("*/ir.json"):
            ir = json.loads(path.read_text())
            ir["io_contract"]["predicates"][0]["target_cases"] = ["m0"]
            path.write_text(json.dumps(ir))
        rc_, result = self.run_package(package, "test", MODEL)
        self.assertEqual(rc_, 1)
        self.assertEqual({(k.split()[2], v) for k, v in result["disagree"].items()},
                         {("other", "nothing was compared")})

    # ------------------------------------------------------------------ the cases

    def sets(self, ranges: list[list[int]], extents: list[str]) -> Any:
        config = copy.deepcopy(CONFIG)
        config["compare"]["extents"] = extents
        for case in self.ir["case"]["test_case_set"]:
            case["inputs"]["grid"]["ny"] = 7
        read = tune.read_config(self.args(config).config)
        with mock.patch.object(tune, "EXTENT_SETS", 32):
            return tune.comparison_sets(self.ir, read, ranges, random.Random(1))

    def test_every_remainder_occurs_and_the_directions_do_not_move_together(self) -> None:
        sets = self.sets([[8, 8], [40, 50]], ["grid.nx", "grid.ny"])
        self.assertEqual(len(sets), 64)
        for case in range(2):
            grids = [cases[case]["inputs"]["grid"] for cases in sets.values()]
            for path, second in (("nx", 40), ("ny", 50)):
                self.assertEqual(sorted(g[path] for g in grids),
                                 [*range(8, 40), *range(second, second + 32)])
            self.assertGreater(len({g["nx"] - g["ny"] for g in grids[:32]}), 8)
        for cases in sets.values():   # one process meets more than one size
            self.assertGreater(len({c["inputs"]["grid"]["nx"] for c in cases}), 1)
        self.assertGreaterEqual(tune.PRIVATE_START[0], tune.PUBLIC_START + tune.EXTENT_SETS)

    def test_the_first_set_keeps_the_contract_s_values(self) -> None:
        sets = self.sets([[8]], ["grid.nx"])
        amps = [[c["inputs"]["amp"] for c in cases] for cases in sets.values()]
        self.assertEqual(amps[0], [1.0, 4.0])
        self.assertEqual({c["inputs"]["every"] for cases in sets.values() for c in cases}, {0})
        drawn = [a for row in amps[1:] for a in row]
        self.assertTrue(all(2.0 <= a <= 3.0 for a in drawn))
        self.assertEqual(len(set(drawn)), len(drawn))

    def test_two_cases_judged_apart_are_two(self) -> None:
        predicates = self.ir["io_contract"]["predicates"]
        predicates[0]["target_cases"] = ["m0", "other"]
        predicates.append({**predicates[0], "target_cases": ["twin"],
                           "expr": "maxabs(final.w - comparand.final.w)"})
        cases = self.sets([[8]], ["grid.nx"])["s0"]
        self.assertEqual([c["case_id"] for c in cases], ["m0", "twin", "other"])

    def test_a_planned_case_is_not_mapped_onto_observation_times(self) -> None:
        step = rc.StepInputs(*[{"x": 1}] * len(rc.StepInputs._fields))
        with mock.patch.object(tune.rc, "plan_case", side_effect=lambda ir, *_a: (ir, None)) as plan:
            tune.write_set(self.ir, self.ir["case"]["test_case_set"][:1], step, self.tmp / "set")
        (_ir, case, given, _dt), _kw = plan.call_args
        self.assertEqual((case, given.mapped, given.observations), ("m0", {}, {}))

    def test_a_real_input_written_as_an_integer_varies(self) -> None:
        for case in self.ir["case"]["test_case_set"]:
            case["inputs"]["amp"] = int(case["inputs"]["amp"])
        amps = [c["inputs"]["amp"] for cases in self.sets([[8]], ["grid.nx"]).values()
                for c in cases]
        self.assertEqual(amps[:2], [1, 4])
        self.assertTrue(all(2.0 <= a <= 3.0 for a in amps[2:]))

    def test_refusals(self) -> None:
        def config(section: str, **kw: Any) -> dict[str, Any]:
            return {**CONFIG, section: {**CONFIG[section], **kw}}
        self.refused("not the shape", config("compare", sizes=[]))
        self.refused("not the shape", config("bench", repeats=0))
        self.refused("not the shape", config("bench", repeats=2.5))
        self.refused("no case of the IR holds .*grid.nz", config("compare", extents=["grid.nz"]))
        self.refused("not a case the contract", config("bench", base_case="m9"))
        self.bundle([SOURCE, "more.f90"])
        self.refused("is 2 files")
        self.bundle([SOURCE])
        launch = mock.Mock(argv_prefix=("run",))
        with mock.patch.object(tune.rc, "_launch", return_value=launch):
            self.refused("under a launcher")
        with mock.patch("tools.external_library.built_library_dirs", return_value=("/lib",)):
            self.refused("links an external library")
        # mode 1 refuses its third step: both sources would stop at once and agree
        self.refused("does not finish case m0 of set bench", config("bench", inputs={"mode": 1}))
        self.ir["case"]["test_case_set"][2]["inputs"]["mode"] = 1
        self.refused("does not finish case other of set s0")

    def test_a_refusal_ends_with_status_2(self) -> None:
        with mock.patch("sys.stderr"):
            self.assertEqual(tune.main(["export", "toy", "--target", "fortran_cpu", "--config",
                                        str(self.tmp / "none.yaml"), "--out",
                                        str(self.tmp / "out")]), 2)

    # ------------------------------------------------------------------ the check

    def test_the_check_records_what_it_found(self) -> None:
        rc_, trial, record = self.check(MODEL, seed=5)
        self.assertEqual((rc_, record["status"], record["gate_findings"]),
                         (0, "agree", ["noted"]))
        self.assertGreater(record["timing"]["speedup"], 0)
        self.assertEqual((trial / SOURCE).read_text(), MODEL)
        self.assertEqual(record["variant"]["sha256"], record["certified_sha256"])
        sizes = [n for s, cases in record["extents"].items() if s != "bench"
                 for (n,) in cases.values()]
        self.assertEqual(min(sizes), tune.PUBLIC_START)
        self.assertGreaterEqual(max(sizes), tune.PRIVATE_START[0])
        self.assertEqual({env["OMP_NUM_THREADS"] for env in record["launch_env"].values()},
                         {"2", "3", "4"})
        self.assertEqual(record["launch_env"]["bench"]["OMP_NUM_THREADS"], "4")
        # the same seed is the same cases, and a wrong source is not timed
        rc_, second, wrong = self.check(variant("if (mod(nx, 8) == 1) u(nx) = 0.0_dp"), seed=5)
        self.assertEqual((rc_, wrong["status"], wrong["timing"]), (1, "disagree", None))
        self.assertEqual(wrong["extents"], record["extents"])
        self.assertNotEqual(second, trial)

    def test_the_check_sees_a_source_wrong_on_the_timing_case_alone(self) -> None:
        rc_, _trial, record = self.check(variant("if (nx == 100) u = 0.0_dp"))
        self.assertEqual((rc_, record["status"], record["comparison"]["disagree"]),
                         (1, "disagree", {}))

    def test_a_source_that_does_not_build_is_recorded(self) -> None:
        rc_, _trial, record = self.check(variant("u = "))
        self.assertEqual((rc_, record["status"]), (2, "failed"))
        self.assertIn("the build failed", record["error"])


class GateFindingsTest(unittest.TestCase):
    """The gate reads the source it is given, in a copy, and the certified one stays."""

    def test_the_gate_reads_the_given_source(self) -> None:
        def gate(repo: Path, _root: str, pipeline: str, source_id: str) -> list[str]:
            source = Path(pipeline) / "source" / source_id
            bundle = json.loads((source / "codegen_bundle.json").read_text())
            return [(source / "src" / SOURCE).read_text(), bundle["files"][0]["content"],
                    str(Path(pipeline).is_relative_to(repo))]

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = certify_node(repo, "orch_seed", "component/drv_toy@0.1.0")
            bundle = (repo / refs["source_meta"]).parent / "codegen_bundle.json"
            bundle.write_text(json.dumps({"files": [{"logical_path": SOURCE, "content": "old"}]}))
            sel = rc.Selection("component/drv_toy@0.1.0", FORTRAN_CPU, refs["ir_ref"],
                               refs["pipeline_ref"], refs["binary_id"], "r",
                               (repo / refs["binary_meta"]).parent / "bin/drv_toy_runner")
            certified = (repo / refs["model_ref"]).read_text()
            with mock.patch("tools.validate_pipeline_semantics.validate_post_generate_stage", gate):
                self.assertEqual(tune.gate_findings(repo, sel, SOURCE, "new"),
                                 ["new", "new", "False"])
            self.assertEqual((repo / refs["model_ref"]).read_text(), certified)


if __name__ == "__main__":
    unittest.main()

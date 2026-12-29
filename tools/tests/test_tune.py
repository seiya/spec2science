"""`tools/tune.py` and the package it writes (issue #926): the comparison and the timing of a
tuner's source against the certified one.

The node is `test_driver_render`'s toy loop node with its extent free, laid out as Build leaves a
certified binary; the selection of a certified output is `run_configuration`'s and is replaced
here (`test_run_configuration` runs it). `PackageTest` and the `e2e` rows build and run the
package as a tuner does: `run.py` in a process of its own, with no path to this repository. The
other rows run the certified binary under both labels, in this process, and edit what the
variant's run left.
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

import pytest
import yaml

from tools import run_configuration as rc
from tools import tune
from tools import tune_package as tp
from tools.backends.language.fortran import runner as f_runner
from tools.tests.object_cache import compile_cached
from tools.tests.orchestration_fixtures import certify_node
from tools.tests.target_fixtures import FORTRAN_CPU, provides_for
from tools.tests.test_driver_render import CPU, DATA, loop_ir

MODEL = (DATA / "drv_toy_model.f90").read_text()
STEP = "    u = u + dt\n"
SOURCE = "drv_toy_model.f90"
RUN = tp.run
HARNESS = "harness_fortran_cpu_model.f90"
MAKEFILE = """FFLAGS ?= -std=f2008 -O0 -fopenmp -J$(OBJDIR) -I$(OBJDIR)
all: ; cd $(OBJDIR) && gfortran $(FFLAGS) harness_fortran_cpu_model.f90 $(CURDIR)/drv_toy_model.f90 \
$(CURDIR)/drv_toy_runner.f90 -o $(BINDIR)/$(BIN)
"""
CONFIG = {"compare": {"extents": ["grid.nx"], "set": {"every": 0}, "vary": {"amp": [2.0, 3.0]}},
          "bench": {"base_case": "m0", "inputs": {"grid.nx": 100}, "repeats": 2}}


def toy_ir() -> dict[str, Any]:
    """Case `m0`, `twin` (the same but for its extent), `other` and `third` (other amplitudes)."""
    ir = loop_ir(0)
    first = ir["case"]["test_case_set"][0]
    first["inputs"]["amp"] = 1.0
    first["initial_state"]["u"] = "inputs.amp"
    twin, other, third = (copy.deepcopy(first) for _ in range(3))
    twin["case_id"], twin["inputs"]["grid"]["nx"] = "twin", 5
    other["case_id"], other["inputs"]["amp"] = "other", 4.0
    third["case_id"], third["inputs"]["amp"] = "third", 8.0
    cases = ir["case"]["test_case_set"] = [first, twin, other, third]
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


class _Toy(unittest.TestCase):
    """The certified toy node and the ways a row runs it."""
    _binary: bytes
    sets_run = 4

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
        # fewer sets than a package has: a row that runs them does not need every remainder
        patch = mock.patch.object(tune, "EXTENT_SETS", self.sets_run)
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

    def in_process(self, edit: Any = None) -> None:
        """Every label is the certified binary, run in this process; ``edit(run directory, set)``
        is applied to what a run of the variant left."""
        def ran(root: Path, package: Any, label: str, binary: Path, set_id: str) -> Path:
            out = RUN(root, package, label, binary, set_id)
            if edit is not None and label == tp.VARIANT:
                edit(out, set_id)
            return out
        for name, value in (("run", ran), ("build", lambda *_a: self.selection.binary),
                            ("over_sets", lambda work, sets, *a: [work(s, *a) for s in sets])):
            patch = mock.patch.object(tp, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def check(self, seed: int | None = None, source: str = MODEL
              ) -> tuple[int, Path, dict[str, Any]]:
        path = self.tmp / "returned.f90"
        path.write_text(source)
        rc_ = tune.check(self.repo, self.args(variant=path, seed=seed))
        trial = max((self.pipeline / "tune").iterdir())
        return rc_, trial, json.loads((trial / tune.RECORD).read_text())


def final(**values: Any) -> Any:
    """An edit of the final capture of case `other`."""
    def edit(out: Path, _set_id: str) -> None:
        path = tp.capture_store.snapshot_dir(out) / "other.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **values}))
    return edit


class PackageTest(_Toy):

    def test_the_package_compares_alone(self) -> None:
        """Builds and runs the package for real, which takes seconds: that it needs nothing of
        this repository, and that its two builds are of the two sources, no other row sees."""
        package = self.export()
        rc_, result = self.run_package(package, "test", MODEL)
        # `twin` is `m0` at the set's extent, so each set runs three of the four cases
        self.assertEqual((rc_, result), (0, {"cases": 12, "disagree": {}, "largest": 0.0}))
        # wrong between the contract's amplitudes 1 and 4, where the inputs the other sets draw are
        rc_, result = self.run_package(package, "test", variant(
            "if (u(1) > 2.05_dp .and. u(1) < 4.05_dp) u(1) = 0.0_dp"))
        self.assertEqual(rc_, 1)
        # (a predicate names its first failing case)
        self.assertEqual({tuple(k.split()[1:]) for k in result["disagree"]},
                         {(f"s{n}", "m0") for n in range(1, 4)})
        self.assertGreater(result["largest"], 1.0)


@pytest.mark.e2e
class SeededSourcesTest(_Toy):
    """Wrong sources, each built and run: what the cases of a package are arranged to show."""
    sets_run = 8

    def disagreeing(self, line: str, command: str = "test") -> set[str]:
        rc_, result = self.run_package(self.package, command, variant(line))
        self.assertEqual(rc_, 1, result)
        return {k.split()[-2] for k in result["disagree"]} if command == "test" else set(
            result["disagree"])

    def test_each_is_seen(self) -> None:
        self.package = self.export()
        everywhere = {f"s{n}" for n in range(8)}
        # a work array that keeps its first size
        self.assertEqual(self.disagreeing(
            "block\n real(dp), allocatable, save :: kept(:)\n"
            " if (.not. allocated(kept)) allocate(kept(nx))\n"
            " if (size(kept) /= nx) u(1) = 0.0_dp\n end block"), everywhere)
        # one filled once per size: the next case of that size has other inputs
        self.assertEqual(self.disagreeing(
            "block\n real(dp), save :: first = 0.0_dp\n integer, save :: size_of = 0\n"
            " if (stepno == 0 .and. size_of /= nx) first = u(1)\n"
            " if (stepno == 0) then\n size_of = nx\n u = first\n end if\n end block"), everywhere)
        # a loop split for the certified thread count: the profile's sweep names 2 and 3 as well
        self.assertEqual(self.disagreeing(
            "block\n integer, external :: omp_get_max_threads\n"
            " if (omp_get_max_threads() == 3) u(1) = 0.0_dp\n end block"), {"s1", "s4", "s7"})
        # the timing case cut short
        self.assertEqual(self.disagreeing("if (nx == 100) return", "bench"), {"m0"})
        rc_, result = self.run_package(self.package, "test",
                                       variant("if (nx == 12) u(nx + 1) = u(nx + 1)"))
        self.assertEqual(rc_, 2)
        self.assertIn("variant_checked: the run on set s3", result)
        rc_, result = self.run_package(self.package, "test", variant("u = "))
        self.assertEqual(rc_, 2)
        self.assertIn("variant: the build failed", result)


class TuneTest(_Toy):

    # ------------------------------------------------------------------ the judgments

    def test_what_the_variant_left_is_judged(self) -> None:
        package = self.export()
        self.in_process()
        self.assertEqual(tp.test(package)["disagree"], {})
        # the contract's comparison names `u` alone, not the state the result is
        for edit, why in ((final(ok=0), "ok not true in the final capture"),
                          (final(u=[0.0] * 8), "maxabs(final.u - comparand.final.u): "),
                          (lambda out, _s: (tp.capture_store.snapshot_dir(out) / "other.json"
                                            ).unlink(), "no readable final capture")):
            self.in_process(edit)
            found = tp.test(package)["disagree"]
            self.assertTrue(found["variant s0 other"].startswith(why), found)
        # the largest difference of all the sets, whichever has it
        def second_set(out: Path, set_id: str) -> None:
            if set_id == "s1":
                path = tp.capture_store.snapshot_dir(out) / "other.json"
                doc = json.loads(path.read_text())
                path.write_text(json.dumps({**doc, "u": [x + 5.0 for x in doc["u"]]}))
        self.in_process(second_set)
        self.assertAlmostEqual(tp.test(package)["largest"], 5.0)

    def test_a_failed_program_is_no_result(self) -> None:
        package = self.export()
        manifest = tp.load(package)
        program = self.tmp / "program"
        program.write_text("#!/bin/sh\necho $OMP_NUM_THREADS\nexit 3\n")
        program.chmod(0o755)
        with self.assertRaisesRegex(tp.PackageError, "variant: .* set s1 ended with status 3\n2"):
            tp.run(package, {**manifest, "env": {"s1": {"OMP_NUM_THREADS": "2"}}}, tp.VARIANT,
                   program, "s1")
        # a build that fails leaves no program, or one an earlier step wrote
        for argv in (["false"], ["sh", "-c", f"cp {program} {tp.BIN}/drv_toy_runner; exit 1"]):
            with self.assertRaisesRegex(tp.PackageError, "variant: the build failed"):
                tp.build(package, {**manifest, "build": argv}, tp.VARIANT)

    def test_every_timed_run_is_judged(self) -> None:
        package = self.export()

        def seconds(label_time: dict[str, float]) -> Any:
            def ran(root: Path, manifest: Any, label: str, *rest: Any) -> Path:
                out = RUN(root, manifest, label, *rest)
                (out / "perf.json").write_text(json.dumps({"walltime_sec": label_time[label]}))
                return out
            return ran
        self.in_process()
        with mock.patch.object(tp, "run", seconds({"certified": 3.0, "variant": 2.0})):
            result = tp.bench(package)
        self.assertEqual((result["speedup"], result["disagree"]), (1.5, {}))
        self.assertEqual(result["seconds"], {"certified": [3.0] * 2, "variant": [2.0] * 2})

        runs = []

        def first_run_stops(out: Path, _set_id: str) -> None:
            runs.append(out)
            if len(runs) == 1:
                path = tp.capture_store.snapshot_dir(out) / "m0.json"
                path.write_text(json.dumps({**json.loads(path.read_text()), "ok": 0}))
        self.in_process(first_run_stops)
        result = tp.bench(package)
        self.assertEqual((len(runs), list(result["disagree"]), result["speedup"]),
                         (2, ["m0"], None))
        self.in_process(lambda out, _s: (out / "perf.json").unlink())
        with self.assertRaisesRegex(tp.PackageError, "variant: the timed run left no time"):
            tp.bench(package)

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
        for case in range(3):
            grids = [cases[case]["inputs"]["grid"] for cases in sets.values()]
            for path, second in (("nx", 40), ("ny", 50)):
                self.assertEqual(sorted(g[path] for g in grids),
                                 [*range(8, 40), *range(second, second + 32)])
        grids = [[tuple(c["inputs"]["grid"][p] for p in ("nx", "ny")) for c in cases]
                 for cases in sets.values()]
        for first, second, third in grids:   # one process: one size twice, then another
            self.assertEqual(first, second)
            self.assertNotEqual(second, third)
        self.assertEqual({(nx % 2, ny % 2) for row in grids[:32] for nx, ny in row},
                         {(0, 0), (0, 1), (1, 0), (1, 1)})
        self.assertGreaterEqual(tune.PRIVATE_START[0], tune.PUBLIC_START + tune.EXTENT_SETS)

    def test_the_first_set_keeps_the_contract_s_values(self) -> None:
        sets = self.sets([[8]], ["grid.nx"])
        amps = [[c["inputs"]["amp"] for c in cases] for cases in sets.values()]
        self.assertEqual(amps[0], [1.0, 4.0, 8.0])
        self.assertEqual({c["inputs"]["every"] for cases in sets.values() for c in cases}, {0})
        drawn = [a for row in amps[1:] for a in row]
        self.assertTrue(all(2.0 <= a <= 3.0 for a in drawn))
        self.assertEqual(len(set(drawn)), len(drawn))

    def test_two_cases_judged_apart_are_two(self) -> None:
        predicates = self.ir["io_contract"]["predicates"]
        entry = predicates[0]
        ids = entry["target_cases"]

        def chosen() -> list[str]:
            return [c["case_id"] for c in self.sets([[8]], ["grid.nx"])["s0"]]
        self.assertNotIn("twin", chosen())
        entry["value"] = {"per_case": {c: 1e-12 if c == "twin" else 1e-5 for c in ids}}
        self.assertIn("twin", chosen())
        entry["value"], entry["target_cases"] = 1e-10, [c for c in ids if c != "twin"]
        predicates.append({**entry, "target_cases": ["twin"],
                           "expr": "maxabs(final.w - comparand.final.w)"})
        self.assertIn("twin", chosen())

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
        self.assertEqual(amps[:3], [1, 4, 8])
        self.assertTrue(all(2.0 <= a <= 3.0 for a in amps[3:]))
        self.in_process()
        package = self.export({**CONFIG, "bench": {**CONFIG["bench"], "inputs": {"amp": 1.5}}})
        ir = json.loads((package / "sets/bench/ir.json").read_text())
        self.assertEqual(ir["case"]["test_case_set"][0]["inputs"]["amp"], 1.5)

    def test_refusals(self) -> None:
        self.in_process()

        def config(section: str, **kw: Any) -> dict[str, Any]:
            return {**CONFIG, section: {**CONFIG[section], **kw}}
        self.refused("not the shape", config("compare", sizes=[]))
        self.refused("not the shape", config("bench", repeats=0))
        self.refused("not the shape", config("bench", repeats=2.5))
        self.refused("no compared case of the IR holds .*grid.nz", config("compare", extents=["grid.nz"]))
        self.refused("not a case the contract", config("bench", base_case="m9"))
        self.refused("no compared case .*evry", config("compare", set={"evry": 0}))
        self.refused("inputs.evry is not a key", config("bench", inputs={"evry": 0}))
        # an input that only a case nothing compares holds would vary nothing
        self.ir["case"]["test_case_set"].append({
            "case_id": "alone", "inputs": {"lone": 1.0}, "initial_state": {}})
        self.refused("no compared case .*lone", config("compare", vary={"lone": [0.0, 1.0]}))
        self.refused("not a case the contract", config("bench", base_case="alone"))
        self.ir["case"]["test_case_set"].pop()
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
        self.in_process()
        judged = []
        with mock.patch.object(tp, "build", lambda root, package, label: (
                judged.append((root / "src" / SOURCE).read_text()), self.selection.binary)[1]):
            rc_, trial, record = self.check(seed=5, source=variant("! tuned"))
        self.assertEqual(set(judged), {variant("! tuned")})
        self.assertEqual((rc_, record["status"], record["gate_findings"]),
                         (0, "agree", ["noted"]))
        self.assertGreater(record["timing"]["speedup"], 0)
        self.assertEqual((trial / SOURCE).read_text(), variant("! tuned"))
        self.assertNotEqual(record["variant"]["sha256"], record["certified_sha256"])
        self.assertEqual(set(record["inputs"]["s1"]["m0"]), {"grid.nx", "amp"})
        sizes = [case["grid.nx"] for s, cases in record["inputs"].items() if s != "bench"
                 for case in cases.values()]
        self.assertEqual(min(sizes), tune.PUBLIC_START)
        self.assertGreaterEqual(max(sizes), tune.PRIVATE_START[0])
        self.assertEqual({env["OMP_NUM_THREADS"] for env in record["launch_env"].values()},
                         {"2", "3", "4"})
        self.assertEqual(record["launch_env"]["bench"]["OMP_NUM_THREADS"], "4")
        # the same seed is the same cases, and a wrong source is not timed
        self.in_process(final(ok=0))
        rc_, second, wrong = self.check(seed=5)
        self.assertEqual((rc_, wrong["status"], wrong["timing"]), (1, "disagree", None))
        self.assertEqual(wrong["inputs"], record["inputs"])
        self.assertNotEqual(second, trial)
        # with none, the cases are new: their extents too
        with mock.patch.object(tune.secrets, "randbelow", return_value=6):
            _rc, _trial, other = self.check()
        self.assertEqual(other["seed"], 6)
        self.assertNotEqual(other["inputs"]["s4"]["m0"]["grid.nx"],
                            record["inputs"]["s4"]["m0"]["grid.nx"])

    def test_the_check_sees_a_source_wrong_on_the_timing_case_alone(self) -> None:
        def edit(out: Path, set_id: str) -> None:
            if set_id == tp.BENCH_SET:
                path = tp.capture_store.snapshot_dir(out) / "m0.json"
                path.write_text(json.dumps({**json.loads(path.read_text()), "u": [0.0] * 100}))
        self.in_process(edit)
        rc_, _trial, record = self.check()
        self.assertEqual((rc_, record["status"], record["comparison"]["disagree"]),
                         (1, "disagree", {}))

    def test_a_source_that_does_not_build_is_recorded(self) -> None:
        self.in_process()
        with mock.patch.object(tp, "build", side_effect=tp.PackageError("the build failed")):
            rc_, _trial, record = self.check()
        self.assertEqual((rc_, record["status"]), (2, "failed"))
        self.assertIn("the build failed", record["error"])


class GateFindingsTest(unittest.TestCase):
    """The gate reads the source it is given, in a copy, and the certified one stays."""

    def test_the_gate_reads_the_given_source(self) -> None:
        def gate(repo: Path, _root: str, pipeline: str, source_id: str) -> list[str]:
            source = Path(pipeline) / "source" / source_id
            bundle = json.loads((source / "codegen_bundle.json").read_text())
            return [(source / "src" / SOURCE).read_text(), bundle["files"][0]["content"],
                    str(Path(pipeline).is_relative_to(repo)), f"{source}/src: wrong"]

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
                                 ["new", "new", "False", f"{Path(refs['source_meta']).parent}/src: wrong"])
            self.assertEqual((repo / refs["model_ref"]).read_text(), certified)


if __name__ == "__main__":
    unittest.main()

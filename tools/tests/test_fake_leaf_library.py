"""The library-declaring component `dense_solve_lu` and a profile-adopting problem through the
workflow with scripted leaves and no model (issue #816 stage D, rows 5.15 and 5.16 of the design
note's C4 / C5 observations; `tools/tests/fake_leaf.py`)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import pytest
import yaml

from tools.tests import fake_leaf

# Whole-workflow runs: kept out of the default suite (`--e2e`, docs/DEVELOPMENT.md §Test suite budget).
pytestmark = pytest.mark.e2e

HARNESS = "infrastructure/infra/harness/harness_fortran_cpu"
HARNESS_SAFE = "infrastructure__harness_fortran_cpu__0.11.0"
DSL = "component/numerics/linear_algebra/dense_solve_lu"
DSL_KEY = "component/dense_solve_lu@0.1.0"
DSL_SAFE = "component__dense_solve_lu__0.1.0"
#: The library the host's distribution installs: the file its link name points at, which the
#: rows copy into a site directory of their own.
_LAPACK = Path("/usr/lib/x86_64-linux-gnu/liblapack.so.3")

#: The generator's own test of its source (the default shape tests its source itself, issue
#: #816 W-2c): the `l0_base3` system, whose solution is (1, -2, 3).
_OWN_DRIVER = """program own_driver
  use dense_solve_lu_model, only: dp, dense_solve_lu__solve
  implicit none
  real(dp) :: a(3, 3), b(3), x(3)
  logical :: solved
  a = reshape([4, 0, 2, 1, 5, 1, 2, 3, 6] * 1.0_dp, [3, 3])
  b = [8.0_dp, -1.0_dp, 18.0_dp]
  call dense_solve_lu__solve(3, a, b, x, solved)
  print '(a, l2, 3f8.3)', 'own driver', solved, x
end program own_driver
"""


def _lines(out: str, prefix: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith(prefix)]


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.workflow_e2e
@unittest.skipUnless(_LAPACK.exists() and _LAPACK.with_name("liblapack.so").exists(),
                     "the host has no lapack library")
class DenseSolveLuFakeLeafTests(unittest.TestCase):
    """`dense_solve_lu` on `fortran_cpu`, its declared `lapack` located by the Project's
    `sites.yaml` in a directory of the row's own (a copy of the host's library, its link name a
    link to its load name, as the distribution installs it)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.project = fake_leaf.make_project(root, HARNESS, DSL)
        self.lib = root / "lapack"
        self.lib.mkdir()
        shutil.copy(_LAPACK, self.lib / "liblapack.so.3")
        os.symlink("liblapack.so.3", self.lib / "liblapack.so")
        self._sites({"lapack": {"lib": str(self.lib)}})
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    def _sites(self, libraries: dict) -> None:
        (self.project / "sites.yaml").write_text(yaml.safe_dump({
            "sites_version": 1, "sites": {"local": {"executes": ["cpu"],
                                                    "libraries": libraries}}}),
            encoding="utf-8")

    def _run(self, *args: str, **script: object) -> tuple[int, str]:
        script.setdefault("reuse_host_interpreter", True)
        done = fake_leaf.run(self.project, f"spec/{DSL}", "validate", "--target", "fortran_cpu",
                             "--with-deps", *args, script=script)
        return done.returncode, done.stdout

    def _pipeline(self, safe: str = DSL_SAFE) -> Path:
        (pipeline,) = (self.project / "workspace/pipelines" / safe / "fortran_cpu").iterdir()
        return pipeline

    def _ids(self, kind: str, safe: str = DSL_SAFE) -> list[str]:
        return sorted(p.name for p in (self._pipeline(safe) / kind).iterdir())

    def _run_dir(self, run_id: str) -> Path:
        return self._pipeline() / "runs" / run_id / DSL_SAFE

    def _leaves(self, out: str) -> list[str]:
        return [line.split()[3] for line in _lines(out, f"[fake leaf] {DSL_KEY} ")]

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_the_generator_s_driver_and_both_certified_builds_run_confined_with_lapack(
            self) -> None:
        """C4/C5 (5.15): the generator builds and runs a driver of its own against the site's
        library in its own sandbox, and the host's normal and checked builds link it and pass,
        each run confined and loading the site's copy."""
        command = (
            # The checkout is hidden from the leaf's shell.
            f"test ! -e {self.project}/sites.yaml && mkdir -p own && "
            "gfortran -std=f2008 -O2 -fopenmp -Jown dense_solve_lu_model.f90 own_driver.f90 "
            "-o own/driver $(sed -n 's/^LIBS *?= *//p' deps/Makefile) && "
            f"LD_LIBRARY_PATH={self.lib} LD_DEBUG=libs ./own/driver 2>own/loader.txt && "
            "grep 'calling init: .*liblapack' own/loader.txt")
        code, out = self._run(own_driver={DSL_KEY: {
            "files": {"own_driver.f90": _OWN_DRIVER}, "command": command}})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out), ["test_contract.generate", "test_contract.verify",
                                             "generate.generate", "source_review.verify"])

        # The generator's own driver: built with the control file's library words and run in
        # the launch's sandbox, which binds the site's directory and loads its copy.
        (line,) = _lines(out, f"[fake own driver] {DSL_KEY} ")
        own = json.loads(line.split(" ", 4)[4])
        self.assertEqual(own["returncode"], 0, own["output"])
        self.assertIn("own driver T   1.000  -2.000   3.000", own["output"])
        self.assertIn(f"calling init: {self.lib}/liblapack.so.3", own["output"])
        (request,) = [r for r in (
            _json(p) for p in (self.project / "workspace").glob(
                "orchestrations/*/launches/*.request.json"))
            if r.get("node_key") == DSL_KEY
            and (r.get("step"), r.get("substep")) == ("generate", "generate")]
        self.assertIn(str(self.lib), request["toolchain_ro_roots"])
        profile = _json(self.project / request["sandbox_profile_ref"])
        self.assertIn(str(self.lib), profile["runtime_ro_bind_paths"])

        # The host's build: the library on the link line of both builds, the node's object
        # reaching it.
        (binary_id,) = self._ids("binary")
        meta = _json(self._pipeline() / "binary" / binary_id / "binary_meta.json")
        self.assertEqual(meta["verification_status"], "pass")
        self.assertEqual(meta["library_dirs"], [str(self.lib)])
        self.assertEqual(meta["library_check"], {
            "libraries": ["lapack"], "declared": ["lapack"],
            "objects": ["dense_solve_lu_model.o"], "violations": []})
        link = f"LIBS={self.lib}/liblapack.so -Wl,-rpath-link,{self.lib}"
        self.assertIn(link, meta["checked_build"]["argv"])
        self.assertEqual(meta["checked_build"]["flags"], ["-fcheck=bounds"])

        # The host's runs: the certified binary and the checked one, each confined, the site's
        # directory bound and on the loader path; the checked row agrees with the reference.
        (run_id,) = self._ids("runs")
        run = self._run_dir(run_id)
        self.assertEqual(_json(run / "verdict.json")["self_verdict"], "pass")
        commands = [json.loads(line) for line in
                    (run / "command_log.jsonl").read_text(encoding="utf-8").splitlines()]
        built = {Path(c["command"][0]).parent.name for c in commands
                 if c["tool_name"] == "run_program"}
        self.assertEqual(built, {"bin", "bin_checked"})
        for c in commands:
            prefix = c["sandbox_argv_prefix"]
            self.assertEqual(prefix[0], "bwrap", c["command"])
            self.assertIn(["--ro-bind", str(self.lib), str(self.lib)],
                          [prefix[i:i + 3] for i in range(len(prefix))])
            self.assertIn(["--setenv", "LD_LIBRARY_PATH", str(self.lib)],
                          [prefix[i:i + 3] for i in range(len(prefix))])
        (checked,) = [s for s in _json(run / "quality_check.json")["shapes"]
                      if s["label"] == "checked"]
        self.assertTrue(checked["run_ok"], checked)
        self.assertEqual(_json(run / "aggregate_verdict.json")["aggregate_verdict"], "pass")

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_a_changed_library_binary_rebuilds_the_reused_source_and_a_removed_one_stops(
            self) -> None:
        """C4/C5 (5.15): only the library's file changes, and the next run builds and validates
        the certified source afresh with no leaf; the site then lists no library, and the run
        stops on the environment route before any leaf or phase."""
        code, out = self._run()
        self.assertEqual(code, 0, out[-8000:])
        (source_id,) = self._ids("source")
        (binary_id,) = self._ids("binary")
        harness_binaries = self._ids("binary", HARNESS_SAFE)

        # The library's file, and nothing else, changes: bytes appended past the end of the
        # object, which the loader does not read.
        with open(self.lib / "liblapack.so.3", "ab") as handle:
            handle.write(b"\0issue 816 stage D\0")
        digest = hashlib.sha256((self.lib / "liblapack.so.3").read_bytes()).hexdigest()
        code, out = self._run()
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(_lines(out, "[fake leaf]"), [])
        self.assertIn("generate skipped", out)
        self.assertEqual(self._ids("source"), [source_id])
        binaries = self._ids("binary")
        self.assertEqual(len(binaries), 2)
        rebuilt = _json(self._pipeline() / "binary" / binaries[-1] / "binary_meta.json")
        old = _json(self._pipeline() / "binary" / binary_id / "binary_meta.json")
        self.assertEqual((rebuilt["verification_status"], rebuilt["source_source_id"]),
                         ("pass", source_id))
        self.assertNotEqual(rebuilt["derivation_key"], old["derivation_key"])
        self.assertIn(digest, json.dumps(rebuilt["derivation_inputs"]))
        self.assertNotIn(digest, json.dumps(old["derivation_inputs"]))
        runs = self._ids("runs")
        self.assertEqual(len(runs), 2)
        verdict = _json(self._run_dir(runs[-1]) / "verdict.json")
        self.assertEqual(verdict["self_verdict"], "pass")
        validate = _json(self._run_dir(runs[-1]) / "validate_meta.json")
        self.assertIn(rebuilt["output_hash"], json.dumps(validate["derivation_inputs"]))
        # The harness declares no library: its build stands.
        self.assertEqual(self._ids("binary", HARNESS_SAFE), harness_binaries)

        # The site no longer lists it: the environment route, decided before any phase.
        self._sites({})
        code, out = self._run()
        self.assertEqual(code, 5, out[-8000:])   # run_workflow.LIBRARY_UNAVAILABLE_EXIT
        self.assertIn("library_unavailable", out)
        self.assertIn("library_not_at_site", out)
        self.assertEqual(_lines(out, "[fake leaf]"), [])
        self.assertNotIn("[phase", out)
        self.assertEqual((self._ids("source"), self._ids("binary"), self._ids("runs")),
                         ([source_id], binaries, runs))

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_a_source_that_leaves_lapack_unused_or_replaces_it_returns_to_generate(
            self) -> None:
        """C4 (5.15): a source that computes the right result by its own elimination, and one
        that defines the library's `dgesv` itself, each fail the host's object check at Build
        and return to Generate (in `prod`, which routes a failure in the run), whose next
        source passes."""
        code, out = self._run("--mode", "prod", bundles={DSL_KEY: ["bundle_unused.json",
                                                 "bundle_interposed.json"]})
        self.assertEqual(code, 0, out[-8000:])
        self.assertEqual(self._leaves(out).count("generate.generate"), 3)
        metas = [_json(self._pipeline() / "binary" / b / "binary_meta.json")
                 for b in self._ids("binary")]
        self.assertEqual([m["verification_status"] for m in metas], ["fail", "fail", "pass"])
        unused, interposed, _ = (m["library_check"]["violations"] for m in metas)
        self.assertEqual([v.split(":")[0] for v in unused], ["library_declared_unused"])
        self.assertIn("library_symbol_interposed", interposed[0])
        self.assertIn("dgesv_", interposed[0])
        for meta in metas[:2]:
            self.assertEqual(meta["failure_category"], "validate_post_build_violation")
        # The route is a cold relaunch that carries nothing (`phase_03_build.md`, `restart`):
        # three lineages of the producer, none handed a finding.
        requests = [r for r in (
            _json(p) for p in (self.project / "workspace").glob(
                "orchestrations/*/launches/*.request.json"))
            if r.get("node_key") == DSL_KEY
            and (r.get("step"), r.get("substep")) == ("generate", "generate")]
        self.assertEqual(len({r["workshop_lineage_id"] for r in requests}), 3)
        self.assertEqual([r.get("repair_findings") for r in requests], [None] * 3)
        self.assertEqual(out.count("build.step fail"), 2)
        (run_id,) = self._ids("runs")
        self.assertEqual(_json(self._run_dir(run_id) / "verdict.json")["self_verdict"], "pass")


CORIOLIS = "component/dynamics/shallow_water/dynamics_shallow_water_source_2d_coriolis"
CORIOLIS_KEY = "component/dynamics_shallow_water_source_2d_coriolis@0.2.1"
CORIOLIS_SAFE = "component__dynamics_shallow_water_source_2d_coriolis__0.2.1"
NETCDF_HARNESS = "infrastructure/infra/harness/harness_fortran_cpu_netcdf"
_NETCDF_LIBS = sorted(Path("/usr/lib/x86_64-linux-gnu").glob("libnetcdff.so*"))


@pytest.mark.workflow_e2e
@unittest.skipUnless(any(p.name == "libnetcdff.so" for p in _NETCDF_LIBS)
                     and Path("/usr/include/netcdf.mod").is_file(),
                     "the host has no netcdf-fortran library")
class TransitiveLibraryFakeLeafTests(unittest.TestCase):
    """The Coriolis component on `fortran_cpu_netcdf`: a closure whose library the component
    does not declare and reaches transitively, through its target's harness, which declares
    netcdf-fortran (located as `NetcdfTargetFakeLeafTests` of `test_fake_leaf.py` locates it)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.project = fake_leaf.make_project(root, NETCDF_HARNESS, CORIOLIS)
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
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_an_undeclared_import_or_a_replaced_symbol_of_a_transitive_library_returns_to_generate(
            self) -> None:
        """C4 (5.15): a source that calls the harness's library, and one that defines one of
        its symbols, each fail the host's object check at Build and return to Generate; the
        harness's own objects, which reach the library, are not the component's."""
        done = fake_leaf.run(
            self.project, f"spec/{CORIOLIS}", "validate", "--target", "fortran_cpu_netcdf",
            "--with-deps", "--mode", "prod", script={
                "reuse_host_interpreter": True,
                "bundles": {CORIOLIS_KEY: ["bundle_netcdf_import.json",
                                           "bundle_netcdf_interposed.json"]}})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        leaves = [line.split()[3] for line in _lines(done.stdout, f"[fake leaf] {CORIOLIS_KEY} ")]
        self.assertEqual(leaves.count("generate.generate"), 3)
        (pipeline,) = (self.project / "workspace/pipelines" / CORIOLIS_SAFE
                       / "fortran_cpu_netcdf").iterdir()
        metas = [_json(b / "binary_meta.json") for b in sorted((pipeline / "binary").iterdir())]
        self.assertEqual([m["verification_status"] for m in metas], ["fail", "fail", "pass"])
        for meta in metas:
            self.assertEqual((meta["library_check"]["libraries"],
                              meta["library_check"]["declared"]), (["netcdf_fortran"], []))
            self.assertEqual(meta["library_check"]["objects"],
                             ["dynamics_shallow_water_source_2d_coriolis_model.o"])
        imported, interposed, passed = (m["library_check"]["violations"] for m in metas)
        self.assertEqual(len(imported), 1)
        self.assertTrue(imported[0].startswith("library_symbol_not_declared"), imported)
        self.assertIn("nf_inq_libvers_", imported[0])
        self.assertIn("'netcdf_fortran'", imported[0])
        self.assertEqual(len(interposed), 1)
        self.assertTrue(interposed[0].startswith("library_symbol_interposed"), interposed)
        self.assertIn("nf_inq_libvers_", interposed[0])
        self.assertEqual(passed, [])
        for meta in metas[:2]:
            self.assertEqual(meta["failure_category"], "validate_post_build_violation")


ADVDIFF = "dynamics/advection_diffusion"
PROFILE = f"profile/{ADVDIFF}/dynamics_advdiff_profile_1d_upwind_center2_euler1"
PROFILE_KEY = "profile/dynamics_advdiff_profile_1d_upwind_center2_euler1@0.2.0"
PROBLEM = f"problem/{ADVDIFF}/advdiff1d_linear"
PROBLEM_KEY = "problem/advdiff1d_linear@0.5.4"
PROBLEM_SAFE = "problem__advdiff1d_linear__0.5.4"
SELECTED = (f"component/{ADVDIFF}/dynamics_advdiff_flux_1d_upwind_center2",
            f"component/{ADVDIFF}/dynamics_advection_diffusion_boundary_1d_periodic_copy",
            f"component/{ADVDIFF}/dynamics_advection_diffusion_time_update_1d_euler1")
#: A parameter constraint of the profile's §3 that the problem's cases use.
_BOUND = ("- stability: a step that is to pass is taken at a combined Courant number "
          "$|C|+2D$ of at most {}\n")


#: The fixture's CFL evidence (sample `tests.md` 6: `max(|C|+2D, amplitude ratio)`, at most 1).
_CFL_EXPR = ("expr: max(abs(inputs.a * derived.dt / derived.dx) + 2 * inputs.constants.nu *\n"
             "      derived.dt / derived.dx ** 2, maxabs(final.u) / maxabs(initial.u))\n")
#: Its amplitude-ratio term, which the profile's stability bound does not change.
_AMPLITUDE = "maxabs(final.u) / maxabs(initial.u)"


def _contract_under(bound: str) -> dict:
    """The problem's contract as its producer writes it under the profile's stability bound
    `bound`: each case carries the bound as `inputs.cfl_bound` (a value only its tests compare
    against), and each CFL predicate judges the combined Courant number against the case's own
    bound (that term of the fixture's predicate divided by it). The amplitude-ratio term is
    the max-norm bound of the node's own `controlled_spec.md` §5, not the profile's
    constraint, and stays held to 1 (round 2 P-5: dividing the whole predicate held it to the
    bound too)."""
    return {"replace": [
        ["    inputs:\n      grid:\n", f"    inputs:\n      cfl_bound: {bound}\n      grid:\n"],
        [_CFL_EXPR, _CFL_EXPR.replace("max(abs(", "max((abs(").replace(
            f", {_AMPLITUDE})", f") / inputs.cfl_bound, {_AMPLITUDE})")]]}


@pytest.mark.workflow_e2e
class ProfileConstraintFakeLeafTests(unittest.TestCase):
    """`advdiff1d_linear` on `fortran_cpu`, a problem with a complete §5.1 that adopts the
    profile `dynamics_advdiff_profile_1d_upwind_center2_euler1`, with the three components the
    profile selects (row 5.16)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = fake_leaf.make_project(self.root, HARNESS, *SELECTED, PROFILE, PROBLEM)
        self.profile = self.project / "spec" / PROFILE / "controlled_spec.md"
        self._bound("1.0")
        from tools import build_runtime
        build_runtime._syntax_compiler_version.cache_clear()

    def _bound(self, value: str) -> None:
        """The profile's §3 with the stability constraint at `value`."""
        text = self.profile.read_text(encoding="utf-8")
        anchor = "- boundary condition: periodic mapping\n"
        head, _, tail = text.partition(anchor)
        tail = tail.split("\n", 1)[1] if tail.startswith("- stability:") else tail
        self.profile.write_text(head + anchor + _BOUND.format(value) + tail, encoding="utf-8")

    def _run(self, **script: object) -> tuple[int, str]:
        done = fake_leaf.run(self.project, f"spec/{PROBLEM}", "validate", "--target",
                             "fortran_cpu", "--with-deps",
                             script={"reuse_host_interpreter": True, **script})
        return done.returncode, done.stdout

    def _workspace(self) -> dict[str, list[str]]:
        """Every IR and pipeline stage directory of the closure, by node."""
        ws = self.project / "workspace"
        return {safe.name: sorted(
            str(p.relative_to(ws)) for p in (*(ws / "ir" / safe.name).glob("*"),
                                              *(ws / "pipelines" / safe.name).glob("*/*/*/*")))
                for safe in (ws / "ir").iterdir()}

    def _stage(self, kind: str) -> list[Path]:
        """The problem's `kind` stage directories over every pipeline, oldest first: a new
        source opens a pipeline, and a Build its bytes reproduce is reused from the old one."""
        root = self.project / "workspace/pipelines" / PROBLEM_SAFE / "fortran_cpu"
        return [d for pipeline in sorted(root.iterdir()) if (pipeline / kind).is_dir()
                for d in sorted((pipeline / kind).iterdir())]

    @pytest.mark.workflow_e2e(independent_setup=True)
    def test_a_changed_profile_constraint_rederives_the_contract_and_rejudges_the_source(
            self) -> None:
        """C5 (5.16): with the node text, the selected components and their interfaces fixed,
        only a parameter constraint of the adopted profile changes. The problem's test contract
        is derived again from it, its cases carry the changed constraint and the profile as
        their selection, and the source review and the run are made again over the new
        contract, the run judging each case by the changed constraint; no component is
        touched. The profile is part of the scientific specification the generator and the
        source reviewer read, so the source is generated again from the changed text and
        reviewed again under it."""
        code, out = self._run(contracts={PROBLEM_KEY: [_contract_under("1.0")]})
        self.assertEqual(code, 0, out[-8000:])
        before = self._workspace()
        (ir_dir,) = (self.project / "workspace/ir" / PROBLEM_SAFE).iterdir()
        old_ir = _json(ir_dir / "ir_meta.json")
        (old_profile,) = old_ir["derivation_inputs"]["profiles"]
        (old_run,) = self._stage("runs")
        old_values = self._cfl_values(old_run)
        (old_source,) = self._stage("source")

        self._bound("0.99")
        code, out = self._run(contracts={PROBLEM_KEY: [_contract_under("0.99")]})
        self.assertEqual(code, 0, out[-8000:])
        after = self._workspace()

        # No component is touched: no leaf, no stage of theirs.
        self.assertEqual({line.split()[2] for line in _lines(out, "[fake leaf]")},
                         {PROBLEM_KEY})
        for safe, entries in before.items():
            if safe != PROBLEM_SAFE:
                self.assertEqual(after[safe], entries, safe)

        # The test contract is derived again, from the changed profile: its key moved by the
        # profile's text alone, and the producer's tree held that text.
        leaves = [line.split()[3] for line in _lines(out, f"[fake leaf] {PROBLEM_KEY} ")]
        self.assertEqual(leaves, ["test_contract.generate", "test_contract.verify",
                                  "generate.generate", "source_review.verify"])
        irs = sorted((self.project / "workspace/ir" / PROBLEM_SAFE).iterdir())
        self.assertEqual(len(irs), 2)
        new_ir = _json(irs[-1] / "ir_meta.json")
        (new_profile,) = new_ir["derivation_inputs"]["profiles"]
        self.assertEqual((old_profile["node_key"], new_profile["node_key"]),
                         (PROFILE_KEY, PROFILE_KEY))
        digest = "sha256:" + hashlib.sha256(self.profile.read_bytes()).hexdigest()
        self.assertEqual(new_profile["controlled_spec"], digest)
        self.assertNotEqual(old_profile["controlled_spec"], digest)
        self.assertEqual({k: v for k, v in new_ir["derivation_inputs"].items() if k != "profiles"},
                         {k: v for k, v in old_ir["derivation_inputs"].items() if k != "profiles"})
        seeded = [p for p in (self.root / "homes").glob("**/tree/profile_spec.yaml")
                  if "of at most 0.99" in p.read_text(encoding="utf-8")]
        self.assertTrue(seeded)

        # The source is generated again, keyed on the changed profile text alone: a new source
        # (in a new pipeline) whose key differs from the old one's by `profiles` only, and the generator's
        # tree (the one seeded the harness manifest) and the reviewer's (the one seeded the
        # bundle) held the changed text.
        sources = self._stage("source")
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0], old_source)
        self.assertNotEqual(sources[-1].parent.parent, old_source.parent.parent)
        old_gen = _json(old_source / "source_meta.json")["derivation_inputs"]
        new_gen = _json(sources[-1] / "source_meta.json")["derivation_inputs"]
        self.assertEqual(new_gen["profiles"], [new_profile])
        self.assertEqual(old_gen["profiles"], [old_profile])
        self.assertEqual({k: v for k, v in new_gen.items() if k != "profiles"},
                         {k: v for k, v in old_gen.items() if k != "profiles"})
        for marker in ("harness_capabilities.json", "bundle_manifest.yaml"):
            self.assertTrue([p for p in seeded if (p.parent / marker).is_file()], marker)

        # Each case carries the changed constraint under the profile's selection.
        contract = yaml.safe_load((irs[-1] / "spec.ir.yaml").read_text(encoding="utf-8"))
        for case in contract["case"]["test_case_set"]:
            self.assertEqual((case["inputs"]["cfl_bound"], case["inputs"]["profile_selection"]),
                             (0.99, {"profile_id": PROFILE_KEY.split("/")[1].split("@")[0],
                                     "profile_version": "0.2.0"}), case["case_id"])

        # Each CFL predicate divides the Courant term alone by the case's bound: the amplitude
        # ratio stays held to 1, the threshold the node's own max-norm bound sets.
        cfl = [p for p in contract["io_contract"]["predicates"]
               if p["quantity"] == "cfl.combined_max"]
        self.assertTrue(cfl)
        for predicate in cfl:
            # 1.0 for both directions: `le` in a pass test, `gt` in the guard test (6-4).
            self.assertEqual(predicate["value"], 1.0, predicate["test_id"])
            self.assertIn(f") / inputs.cfl_bound, {_AMPLITUDE})", " ".join(
                predicate["expr"].split()), predicate["test_id"])

        # The source review and the run are made again over the new contract, and the run
        # judges each case by its changed bound: the same Courant term over 0.99 instead of
        # 1.0, where it is the larger term; where the amplitude ratio is, the value is the same.
        new_hash = new_ir["output_hash"]
        reviews, runs = self._stage("review"), self._stage("runs")
        self.assertEqual((len(reviews), len(runs)), (2, 2))
        new_review = _json(reviews[-1] / "review_meta.json")["derivation_inputs"]
        old_review = _json(reviews[0] / "review_meta.json")["derivation_inputs"]
        self.assertNotEqual(new_review["cases"], old_review["cases"])
        self.assertEqual((old_review["profiles"], new_review["profiles"]),
                         ([old_profile], [new_profile]))
        self.assertEqual(
            _json(runs[-1] / PROBLEM_SAFE / "validate_meta.json")["derivation_inputs"]["ir"],
            new_hash)
        self.assertEqual(_json(runs[-1] / PROBLEM_SAFE / "verdict.json")["self_verdict"], "pass")
        new_values = self._cfl_values(runs[-1])
        self.assertEqual(new_values.keys(), old_values.keys())
        self.assertTrue(new_values)
        scaled = 0
        for key, value in new_values.items():
            if abs(value * 0.99 - old_values[key]) <= 1e-12:
                scaled += 1
            else:
                self.assertAlmostEqual(value, old_values[key], places=12, msg=key)
                self.assertLessEqual(value, 1.0, key)
        self.assertTrue(scaled)

    def _cfl_values(self, run: Path) -> dict[tuple[str, str], float]:
        """Each CFL predicate's value per test and case in the run's verdict."""
        verdict = _json(run / PROBLEM_SAFE / "verdict.json")
        return {(t["test_id"], e["case"]): e["value"] for t in verdict["per_test"]
                for p in t["basis"]["predicates"] if p["quantity"] == "cfl.combined_max"
                for e in p["evaluated"]}

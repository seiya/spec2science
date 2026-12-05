"""The launch-time host probe: what it asks for, and that it cannot drift from what runs.

The value of this check is entirely in the second half. A probe that held its own list of tool
names would go stale the first time a gate's argv changed, and it would go stale SILENTLY — the
run would start, and fail where it failed before this check existed. So the tests below do not
assert the names; they assert that the names come from the tables that run them.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import build_runtime as server  # noqa: E402
from tools import host_prerequisites as hp  # noqa: E402
from tools import workflow_conductor as conductor  # noqa: E402
from tools.backends import registry as backend_registry  # noqa: E402
from tools.tests.target_fixtures import FORTRAN_CPU  # noqa: E402

#: The selection a `fortran_cpu` run probes: the checkout declares several profiles, and the probe
#: takes no default (issue #289, R4-b PR-5).
_SELECTION = hp.resolve_launch_axis_selection(FORTRAN_CPU)


class LaunchSelectionTests(unittest.TestCase):
    def test_the_selection_is_the_target_profiles(self) -> None:
        """Not a constant restated here. `resolve_launch_axis_selection` reads the target
        profile the run builds for (issue #284), which is what the conductor reads the same axes
        from; there is no default target to fall back on (issue #289, R4-b PR-5)."""
        from tools.tests.target_fixtures import second_target

        selection = hp.resolve_launch_axis_selection(FORTRAN_CPU)
        self.assertEqual(selection["language"], FORTRAN_CPU.toolchain["language"])
        self.assertEqual(selection["build_system"], FORTRAN_CPU.toolchain["build_system"])
        self.assertEqual(selection["compiler"], conductor.default_compiler(
            FORTRAN_CPU.toolchain["language"]))
        # And an explicit target is read, not the default: its own values come back.
        other = second_target()
        other.doc["toolchain"] = {**other.doc["toolchain"], "build_system": "no_such_bs"}
        self.assertEqual(hp.resolve_launch_axis_selection(other)["build_system"], "no_such_bs")

    def test_the_parallel_backend_decides_what_the_executing_machine_needs(self) -> None:
        """Issue #307: the selection carries the target's parallel backend, and the programs
        the executing machine needs beyond the binary are that backend's trace's — nothing for
        a backend that declares none. The host's build tools do not read it."""
        from tools.tests.target_fixtures import profile_with

        cuda = profile_with(parallel={"backend": "cuda"})
        selection = hp.resolve_launch_axis_selection(cuda)
        self.assertEqual(selection["parallel"], "cuda")
        self.assertEqual(hp.execution_executables(selection), tuple(
            backend_registry.capability_module("parallel", "cuda", "device_trace").EXECUTABLES))
        self.assertTrue(hp.execution_executables(selection))
        self.assertEqual(hp.execution_executables(_SELECTION), ())
        self.assertEqual(_SELECTION["parallel"], FORTRAN_CPU.parallel_backend)
        self.assertEqual(hp.required_host_executables(selection),
                         hp.required_host_executables(_SELECTION))

    def test_every_selected_axis_value_is_a_registered_implemented_member(self) -> None:
        """The probe asks the registry the question it means (`unimplemented_reason` — is this
        value runnable), so a value nothing implements refuses rather than being probed."""
        selection = hp.resolve_launch_axis_selection(FORTRAN_CPU)
        for axis in ("language", "build_system", "compiler"):
            self.assertIsNone(
                backend_registry.unimplemented_reason(axis, selection[axis]),
                f"{axis}={selection[axis]!r}",
            )

    def test_an_unregistered_axis_value_refuses_with_the_registrys_own_clause(self) -> None:
        """A build-tooling bug, not a host one — and the remedy is the registry's, not a second
        refusal written in the probe."""
        bogus = "no_such_backend_id"
        reason = backend_registry.unimplemented_reason("build_system", bogus)
        self.assertIsNotNone(reason)
        with self.assertRaises(RuntimeError) as caught:
            hp.required_host_executables(
                {**hp.resolve_launch_axis_selection(FORTRAN_CPU), "build_system": bogus}
            )
        self.assertIn(reason, str(caught.exception))


class NoDriftFromWhatActuallyRunsTests(unittest.TestCase):
    """The point of the whole module: the probe reads argv[0] out of the tables that run it."""

    def test_the_build_executable_is_argv0_of_the_command_compile_project_runs(self) -> None:
        for build_system in ("make",):
            self.assertEqual(
                server.build_system_executable(build_system),
                server.build_command(build_system, None, 1, [])[0],
            )

    def test_the_compiler_executable_is_the_registered_adapters_own_exe(self) -> None:
        """The same executable `tool_run_syntax_check` probes before it runs a stage: the
        adapter module's own, for every compiler that declares one."""
        compilers = server.syntax_check_compilers()
        self.assertTrue(compilers)
        for compiler in compilers:
            adapter = backend_registry.capability_module("compiler", compiler, "syntax_check")
            self.assertEqual(server.syntax_compiler_executable(compiler), str(adapter.EXECUTABLE))

    def test_the_build_compiler_default_equals_the_mandatory_syntax_stage(self) -> None:
        """Two readers, one language backend: the conductor's control-file `FC` default and the
        mandatory `Generate.gate` syntax stage. They must be the same value — the syntax gate
        CERTIFIES that stage and the build then RUNS this one, so a divergence would certify one
        compiler and build with another. It is also what lets the probe cover the build
        compiler by probing the mandatory syntax stage. Asked of every language that declares
        `bundle_facts`, and the stage must have an adapter that reads that language."""
        languages = [lang for lang in backend_registry.backend_ids("language")
                     if backend_registry.provides("language", lang, "bundle_facts")]
        self.assertTrue(languages)
        for language in languages:
            with self.subTest(language=language):
                facts = backend_registry.capability_module("language", language, "bundle_facts")
                self.assertEqual(conductor.default_compiler(language),
                                 facts.MANDATORY_SYNTAX_COMPILER)
                self.assertIn(facts.MANDATORY_SYNTAX_COMPILER, server.syntax_check_compilers())
                self.assertEqual(
                    server.syntax_adapter(facts.MANDATORY_SYNTAX_COMPILER).LANGUAGE, language)


class ProbeShapeTests(unittest.TestCase):
    def test_the_probe_covers_both_axes_and_repeats_nothing(self) -> None:
        items = hp.required_host_executables(_SELECTION)
        self.assertEqual(
            {item.axis for item in items}, {"build_system", "compiler"}
        )
        executables = [item.executable for item in items]
        self.assertEqual(len(executables), len(set(executables)))

    def test_missing_is_the_subset_of_required_that_is_not_on_path(self) -> None:
        import shutil

        required = hp.required_host_executables(_SELECTION)
        expected = tuple(
            item for item in required if shutil.which(item.executable) is None
        )
        self.assertEqual(hp.missing_host_executables(_SELECTION), expected)

    def test_this_development_host_satisfies_the_probe(self) -> None:
        """A sanity row of the same kind as `test_check_required_cli_tools_returns_empty_when_all_present`:
        if this fails, the machine running the suite could not run a workflow."""
        self.assertEqual(hp.missing_host_executables(_SELECTION), ())


class NeutralCoreTests(unittest.TestCase):
    def test_the_probe_module_spells_no_technology_token(self) -> None:
        """The acceptance criterion of issue #109, asserted directly rather than left to the
        ratchet's sample: no tool name is added to a `neutral core` file. The ratchet
        (`tools/tests/test_backend_boundary.py`) records the same fact as a count of 0 for this
        file; this row states WHY it must stay 0."""
        from tools.tests.test_backend_boundary import _COMPILED

        source = (REPO_ROOT / "tools" / "host_prerequisites.py").read_text()
        hits = {
            name: rx.findall(source) for name, rx in _COMPILED.items() if rx.search(source)
        }
        self.assertEqual(hits, {})


class ParallelToolchainTests(unittest.TestCase):
    """Issue #316: a parallel backend that declares `compiler_wrapper` adds its wrapper to what
    the host must have, and `parallel_toolchain_problems` asks what a resolved wrapper can still
    get wrong. Driven with real programs on a scratch PATH — the probe resolves and RUNS them, so
    a mocked `which` would say nothing about what production does on a host without them."""

    _MPI: ClassVar[dict[str, str]] = {**_SELECTION, "parallel": "mpi"}

    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wrapper = backend_registry.capability_module("parallel", "mpi", "compiler_wrapper")
        self.launcher = backend_registry.capability_module("parallel", "mpi", "launcher")

    def _program(self, directory: str, name: str, body: str) -> Path:
        path = self.root / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def _path(self, *directories: str):
        # Only the scratch directories: this host's own PATH may carry a real launcher or
        # wrapper (the development machine does), which would answer for the fake one.
        return mock.patch.dict("os.environ", {"PATH": ":".join(
            str(self.root / d) for d in directories)})

    def test_the_wrapper_is_a_host_requirement_of_a_wrapper_backend_only(self) -> None:
        required = hp.required_host_executables(self._MPI)
        self.assertIn(hp.HostExecutable("parallel", "mpi", self.wrapper.COMPILER_WRAPPER),
                      required)
        self.assertEqual([i for i in hp.required_host_executables(_SELECTION)
                          if i.axis == "parallel"], [])

    def test_a_backend_without_a_wrapper_has_no_problems_and_runs_nothing(self) -> None:
        import subprocess

        with mock.patch.object(subprocess, "run") as run:
            self.assertEqual(hp.parallel_toolchain_problems(_SELECTION, launches=True, ranks=2), [])
        run.assert_not_called()

    def test_an_unresolved_wrapper_is_left_to_the_missing_tools_refusal(self) -> None:
        with self._path("empty"):
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2), [])

    def _wrapper(self, directory: str = "inst", *, syntax_rc: int = 0, log: Path | None = None
                 ) -> None:
        """A wrapper that answers the binding canary with `syntax_rc` and "builds" the launch
        canary as a script printing the run size its launcher hands it (`FAKE_SIZE`)."""
        record = f'printf "%s\\n" "$@" >> {log}; ' if log else ""
        self._program(directory, self.wrapper.COMPILER_WRAPPER, (
            f'{record}case "$1" in -fsyntax-only) exit {syntax_rc};; esac; '
            f'printf \'#!/bin/sh\\necho "spec2science-mpi-size $FAKE_SIZE"\\n\' > "$4"; '
            '/bin/chmod +x "$4"'))

    def _launcher(self, directory: str, size: int, rc: int = 0) -> None:
        """A launcher `-n N exe` that runs the program N times, each told the run has `size`
        processes."""
        self._program(directory, self.launcher.EXECUTABLE, (
            f'n=$2; exe=$3; i=0; while [ $i -lt $n ]; do FAKE_SIZE={size} "$exe"; '
            f'i=$((i+1)); done; exit {rc}'))

    def test_one_installation_passes_and_is_asked_the_backends_own_argv(self) -> None:
        """The wrapper is handed the binding canary's argv over the canary written into a
        scratch directory, then the launch canary's build argv; the launcher is handed the
        backend's prefix for `LAUNCH_CANARY_RANKS` — all recorded by the programs themselves."""
        log = self.root / "argv.log"
        self._wrapper(log=log)
        ranks = self.launcher.LAUNCH_CANARY_RANKS
        self._launcher("inst", ranks)
        with self._path("inst"):
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2), [])
        argv = log.read_text(encoding="utf-8").splitlines()
        syntax = argv[:len(self.wrapper.BINDING_CANARY_ARGV)]
        build = argv[len(syntax):]
        self.assertEqual(syntax[:2], ["-fsyntax-only", "-J"])
        self.assertEqual(Path(syntax[3]).name, self.wrapper.BINDING_CANARY_FILENAME)
        self.assertEqual(Path(syntax[3]).parent, Path(syntax[2]))
        self.assertEqual(len(build), len(self.launcher.LAUNCH_CANARY_BUILD_ARGV))
        self.assertEqual(Path(build[-1]).name, self.launcher.LAUNCH_CANARY_FILENAME)
        self.assertEqual(build[2], "-o")

    def test_the_local_canary_runs_its_own_count_whatever_the_profiles(self) -> None:
        """The local startup probe starts `LAUNCH_CANARY_RANKS` processes for a profile of any
        rank count above one, and reads them against that count (issue #700 PR-3 gave
        `launch_canary_problem` the count it checks): a four-rank profile passes on an
        installation that starts the canary's two as one run."""
        ranks = self.launcher.LAUNCH_CANARY_RANKS
        self.assertNotEqual(ranks, 4)
        self._wrapper()
        self._launcher("inst", ranks)
        with self._path("inst"):
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=4), [])

    def test_a_wrapper_that_does_not_compile_the_canary_is_refused_with_its_output(self) -> None:
        self._program("inst", self.wrapper.COMPILER_WRAPPER,
                      'echo "Fatal Error: Reading module mpi_f08.mod: Unexpected EOF" >&2; exit 1')
        self._launcher("inst", self.launcher.LAUNCH_CANARY_RANKS)
        with self._path("inst"):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("does not compile the language binding", problems[0])
        self.assertIn("rc=1", problems[0])
        self.assertIn("Unexpected EOF", problems[0])

    def test_a_launcher_whose_processes_do_not_form_one_run_is_refused(self) -> None:
        """Each process reporting a run of one — the shape a launcher of another installation
        gives, exit 0 — is refused WHEREVER the two programs sit: in one directory (as
        Debian's alternatives place two installations) as well as in two."""
        ranks = self.launcher.LAUNCH_CANARY_RANKS
        for layout in (("inst", "inst"), ("one", "two")):
            with self.subTest(layout=layout):
                self._wrapper(layout[0])
                self._launcher(layout[1], 1)
                with self._path(*layout):
                    problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"with {ranks} processes did not run as one run", problems[0])
                self.assertIn(f"reported run sizes {['1'] * ranks}", problems[0])
        # Two directories that form one run are not refused.
        self._launcher("two", ranks)
        with self._path("one", "two"):
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2), [])

    def test_a_launch_that_fails_or_a_build_that_fails_is_refused(self) -> None:
        """A launch that does not complete is the LAUNCHER's refusal (too few slots, a user it
        will not run as): the problem carries its own message and does not blame the pairing,
        which a completed launch alone can show."""
        ranks = self.launcher.LAUNCH_CANARY_RANKS
        self._wrapper()
        self._program("inst", self.launcher.EXECUTABLE,
                      'echo "There are not enough slots available" >&2; exit 3')
        with self._path("inst"):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(f"with {ranks} processes did not complete (exit 3: There are not enough "
                      f"slots available)", problems[0])
        self.assertNotIn("one mpi installation", problems[0])
        # A long refusal keeps its HEAD, where a launcher states why (round 3: Open MPI's
        # slot refusal opens with the reason and closes with option advice).
        filler = "x" * (hp.LAUNCHER_MESSAGE_HEAD_CHARS * 2)
        self._program("inst", self.launcher.EXECUTABLE,
                      f'echo "There are not enough slots available" >&2; echo "{filler}" >&2; '
                      'exit 1')
        with self._path("inst"):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertGreater(len(filler), hp.LAUNCHER_MESSAGE_HEAD_CHARS)
        self.assertIn("(exit 1: There are not enough slots available", problems[0])
        self.assertIn("[...]", problems[0])
        self.assertLess(len(problems[0]), hp.LAUNCHER_MESSAGE_HEAD_CHARS + 600)
        self._program("inst", self.launcher.EXECUTABLE, "exec /usr/bin/tail -f /dev/null")
        with self._path("inst"), mock.patch.object(hp, "BINDING_CANARY_TIMEOUT_SEC", 1):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("did not complete (", problems[0])
        self.assertIn("timed out", problems[0])
        self.assertNotIn("one mpi installation", problems[0])
        self._program("inst", self.wrapper.COMPILER_WRAPPER,
                      'case "$1" in -fsyntax-only) exit 0;; esac; echo "link failed" >&2; exit 2')
        with self._path("inst"):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("does not build the launch canary (rc=2: link failed)", problems[0])

    def test_a_canary_command_that_hangs_is_refused_not_waited_on(self) -> None:
        """Each canary command is bounded (`BINDING_CANARY_TIMEOUT_SEC`); one that does not
        return within it, or that cannot be started, is a problem rather than a hang or a
        traceback."""
        self._program("inst", self.wrapper.COMPILER_WRAPPER, "exec /usr/bin/tail -f /dev/null")
        with self._path("inst"), mock.patch.object(hp, "BINDING_CANARY_TIMEOUT_SEC", 1):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("the binding canary could not be compiled", problems[0])
        self.assertIn("timed out after 1 second", problems[0])
        # And a wrapper that cannot be executed at all (no interpreter).
        path = self.root / "inst" / self.wrapper.COMPILER_WRAPPER
        path.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
        with self._path("inst"):
            problems = hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("the binding canary could not be compiled", problems[0])

    def test_the_launch_canary_is_asked_only_of_a_run_that_launches_more_than_one_rank(
            self) -> None:
        """A run that starts nothing under the launcher (it stops before Validate), and a
        one-rank run (one process whichever installation starts it), are asked the binding
        canary alone: a launcher of another installation — which the launch canary refuses —
        does not refuse them."""
        self._wrapper()
        self._launcher("inst", 1)
        with self._path("inst"):
            self.assertTrue(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2))
            self.assertTrue(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=4))
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=False, ranks=4),
                             [])
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=1),
                             [])
        # The binding canary is asked of them all.
        self._wrapper(syntax_rc=1)
        with self._path("inst"):
            for launches, ranks in ((False, 4), (True, 1)):
                with self.subTest(launches=launches, ranks=ranks):
                    self.assertIn("does not compile the language binding",
                                  hp.parallel_toolchain_problems(
                                      self._MPI, launches=launches, ranks=ranks)[0])

    def test_an_absent_launcher_leaves_the_canary_to_decide(self) -> None:
        """A Build-only run needs no launcher on this host; the local site's launch probe asks
        for it when the run executes (`run_workflow._sites_rejection`)."""
        self._wrapper()
        with self._path("inst"):
            self.assertEqual(hp.parallel_toolchain_problems(self._MPI, launches=True, ranks=2), [])


if __name__ == "__main__":
    unittest.main()

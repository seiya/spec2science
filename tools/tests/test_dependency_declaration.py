"""`requirements.txt` / `requirements-dev.txt`, and that they cannot drift from what runs.

This repository had no dependency declaration until this file's branch, and the reason it is safe
to add one is the same reason `test_host_prerequisites.py` gives for its own probe: the
declaration asserts nothing on its own authority. Every name and every version range below is
compared against a source in the code that already decides the question —

  * `tools/run_workflow.py:REQUIRED_PYTHON_MODULES` and each language backend's
    `source_reading.REQUIRED_PYTHON_MODULES` (`_launch_probed_modules`) — the launch probe that
    refuses a host missing a mid-run import, by distribution name;
  * `MEASURED_PACKAGE_VERSIONS` in `tools/backends/language/fortran/structure.py` (and each
    output format's capture store), which is what `MeasuredVersionTests` compares the pins
    against.

(Each `linter` backend's `SUPPORTED_VERSION_SPEC` held against `requirements-dev.txt` left with
the static lint in issue #769. The rows that compared `requirements.txt` with the package table
of `docs/RUNBOOK.md` §0-1, read that section's install commands and version statements, checked
`docs/DEVELOPMENT.md`'s setup block, and resolved this file's own `§` citations were deleted in
stage 3 of the test-suite trim, `docs/DEVELOPMENT.md` §Test suite budget: they only checked that
a document agrees with code.)

What is deliberately NOT checked here, and it is a FORWARD statement rather than a description of
this revision: the `apt-get` line of the CI workflow that PR-3 of GitHub issue #161 will add.
There is no `.github/` in this tree. When it exists, comparing its apt line to a document would
need a hand-written executable-name -> package-name map (`bwrap` -> `bubblewrap`) and a
pip-or-apt column (`fortitude` -> `fortitude-lint`), which is a third copy of a fact two documents
already carry — the thing `docs/DEVELOPMENT.md` §Design Policy forbids. What is meant to witness
that line instead is the suite itself, wherever it runs: `test_host_prerequisites` asserts the
derived executables are on PATH.
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import run_workflow  # noqa: E402
from tools.backends import registry as backend_registry  # noqa: E402
from tools.backends.language.fortran import structure as fortran_structure  # noqa: E402

#: The name-and-extras head of a requirement. NOT a full PEP 508 parser — these two files are
#: hand-written — but the decomposition below has to admit every shape a legitimate edit would use,
#: because refusing one is a check that makes ordinary work fail. Everything after the head is
#: taken off in STAGES rather than by one regex with optional tails, which is what the first two
#: versions did and what round 3 killed: `--?[A-Za-z][^\s]*` as an "options" tail matches
#: `-sitter==0.26.0`, so `tree-sitter==0.26.0 \` (the continuation form
#: `pip-compile --generate-hashes` emits) parsed as a distribution named `tree` with no specifier.
#: A misparse that names the wrong package is worse than the refusal it replaced.
_REQUIREMENT_HEAD_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)"
    r"(?P<extras>\[[^\]]*\])?"
    r"(?P<spec>.*)$")

#: An option token, at a whitespace boundary: `--word`, `--word=value`, or a single-letter `-X`.
#: The single-letter bound is what stops a hyphenated distribution name being read as an option.
_OPTION_RE = re.compile(r"(?:^|\s)(?:--[A-Za-z][A-Za-z0-9-]*|-[A-Za-z])(?=[\s=]|$)")

#: PEP 503 name normalization. `PyYAML`, `pyyaml` and `py_yaml` are one distribution to pip, so
#: they have to be one distribution to every comparison in this file; comparing the spellings
#: refused the normalized form an operator or a tool may legitimately write.
_NAME_SEPARATORS = re.compile(r"[-_.]+")

#: Trailing and leading punctuation a remedy wraps an argument in — backticks, a full stop, a
#: quote. `Install with \`pip install PyYAML\`.` is a real site of this rule and its argument came
#: out of a naive split as ``PyYAML`.`` , which canonicalizes to nothing this file declares.
_ARGUMENT_TRIM = "`'\".,;:)("


def _by_name_installs(text: str, declared: list[str]) -> list[str]:
    """Every `pip install <names>` in `text` that names one of `declared`.

    One predicate for the row that scans the tree and for the probe that witnesses it — the
    alternative is what round 3 found in the sibling boundary check, where a probe re-implemented
    the expression and so could not fail for any reason in the code it claimed to observe.
    """
    found = []
    for match in re.finditer(r"pip install ([^\n\"]*)", text):
        arguments = [a.strip(_ARGUMENT_TRIM) for a in match.group(1).split()]
        if arguments[:1] in (["-r"], ["--requirement"]):
            continue
        quoted = match.group(0).strip().strip(_ARGUMENT_TRIM)
        if any(_canonical(a) in declared for a in arguments if a and not a.startswith("-")):
            found.append(quoted)
        elif "{" in match.group(1):
            # An INTERPOLATED argument list is by-name by construction — the names are the very
            # distributions the caller found missing — and no literal scan can see them. That was
            # one of the five sites, and the one that mattered most: the launch refusal is the
            # only install instruction most operators meet. `-r <path>` is the legitimate
            # interpolation and is skipped above.
            found.append(quoted)
    return found


def _canonical(name: str) -> str:
    return _NAME_SEPARATORS.sub("-", name).lower()


def _effective_lines(path: Path) -> list[str]:
    """Every line of a requirements file that pip ACTS on, comments and blanks removed.

    One reader for both of the questions below, because the alternative is what the branch's own
    handwritten sweep killed: an `assertIn("-r requirements.txt", path.read_text())` is satisfied
    by a line reading `# -r requirements.txt`, so commenting the include out left the check green.
    A raw-text search cannot tell an instruction from a mention of one.

    A `#` opens a comment only at the start of a line or after whitespace, which is pip's own rule;
    splitting on every `#` truncates a legitimate URL fragment. No line in either file has one
    today, so this is a bound on what a later edit may write rather than a fix to a live defect.
    """
    lines: list[str] = []
    pending = ""
    for raw in path.read_text().splitlines():
        line = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].strip()
        # pip joins a line ending in a backslash with the next one. Not joining them is how a
        # `pip-compile --generate-hashes` block reads as one requirement plus several stray
        # `--hash=` lines.
        if line.endswith("\\"):
            pending += line[:-1].strip() + " "
            continue
        line = (pending + line).strip()
        pending = ""
        if line:
            lines.append(line)
    if pending.strip():
        lines.append(pending.strip())
    return lines


def _include_targets(path: Path) -> list[str]:
    """The files a requirements file pip-includes with `-r` / `--requirement`."""
    targets = []
    for line in _effective_lines(path):
        for flag in ("-r", "--requirement"):
            if line == flag or line.startswith(flag + " "):
                targets.append(line[len(flag):].strip())
            elif flag == "--requirement" and line.startswith("--requirement="):
                targets.append(line.split("=", 1)[1].strip())
    return targets


def _requirement_lines(path: Path) -> list[str]:
    """The lines of a requirements file that state a requirement.

    An option line — pip's `-r` include and anything else beginning with `-` — is not one. That
    case is called out because dropping it silently would make `requirements-dev.txt` look as
    though it declared the runtime set too.
    """
    return [line for line in _effective_lines(path) if not line.startswith("-")]


def _decompose(line: str) -> tuple[str, str]:
    """One requirement line -> (distribution name, version specifier).

    Peeled in stages, each of which removes exactly one thing:

      1. options (`--hash=...`, `--no-binary :all:`) — from the first token that IS an option;
      2. the environment marker, at the first `;`;
      3. extras, from the name;
      4. whitespace inside the specifier, so `tree-sitter == 0.26.0` and `tree-sitter==0.26.0`
         compare equal. Both are legal PEP 508 and the spaced form is what a hand edit produces;
         the previous reader refused it outright.

    Returns the specifier with its internal whitespace removed, so a comparison against a backend's
    `SUPPORTED_VERSION_SPEC` answers about the VERSION RANGE and nothing else.
    """
    option = _OPTION_RE.search(line)
    if option is not None:
        line = line[:option.start()]
    line = line.split(";", 1)[0].strip()
    match = _REQUIREMENT_HEAD_RE.match(line)
    if match is None:
        raise AssertionError(f"a line this reader cannot parse: {line!r}")
    return match.group("name"), "".join(match.group("spec").split())


def _parsed(path: Path) -> dict[str, str]:
    """canonical distribution name -> version specifier (possibly empty), for one requirements file.
    """
    found: dict[str, str] = {}
    for line in _requirement_lines(path):
        try:
            name, spec = _decompose(line)
        except AssertionError as exc:
            raise AssertionError(f"{path.name} carries {exc}") from None
        found[_canonical(name)] = spec
    return found


class RequirementReaderTests(unittest.TestCase):
    """The readers themselves, on synthetic input where the answer is not "nothing".

    Every comparison in the two classes below is only as good as these. They are driven on
    constructed files rather than on the repository's own two, because a rule whose answer on this
    tree is the empty set cannot be observed through the assertion that consumes it — and because
    the shapes that matter here are the ones the repository does NOT contain today: the extras, the
    environment marker and the normalized spelling that a later legitimate edit may write, and
    which an earlier version of this reader refused.
    """

    def _write(self, text: str) -> Path:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        path = Path(holder.name) / "requirements.txt"
        path.write_text(text)
        return path

    def test_the_specifier_excludes_extras_and_the_environment_marker(self) -> None:
        """The over-refusal probe for the character-for-character range comparison. All three of
        these are correct requirement lines for the SAME range, and refusing any of them makes a
        legitimate edit a test failure."""
        for line in (
                'ruff>=0.14,<0.17',
                'ruff[foo]>=0.14,<0.17',
                'ruff>=0.14,<0.17 ; python_version >= "3.10"',
                'ruff[foo]>=0.14,<0.17; sys_platform == "linux"'):
            with self.subTest(line=line):
                self.assertEqual(_parsed(self._write(line + "\n")), {"ruff": ">=0.14,<0.17"})

    def test_names_are_compared_the_way_pip_compares_them(self) -> None:
        """PEP 503 normalization, in both directions.

        Case folds and the three separators collapse to one, so `tree_sitter.fortran` and
        `Tree-Sitter-Fortran` are the same distribution — comparing spellings refused the
        normalized form, which is what pip itself and most tooling emit. What must NOT happen is
        the separator disappearing: `py_yaml` is a different distribution from `PyYAML`, and a
        normalization that merged them would make this file's set comparisons accept the wrong
        package.
        """
        for spelling in ("PyYAML", "pyyaml", "PYYAML"):
            with self.subTest(spelling=spelling):
                self.assertEqual(list(_parsed(self._write(spelling + ">=5.4\n"))), ["pyyaml"])
        for spelling in ("tree_sitter.fortran", "Tree-Sitter-Fortran", "tree.sitter_fortran"):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    list(_parsed(self._write(spelling + "==0.6.0\n"))), ["tree-sitter-fortran"])
        self.assertEqual(list(_parsed(self._write("py_yaml>=5.4\n"))), ["py-yaml"])

    def test_a_comment_needs_a_boundary_before_it(self) -> None:
        """pip's own rule. Splitting on every `#` truncates a URL fragment, which is a legitimate
        thing for a requirement line to carry."""
        self.assertEqual(
            _effective_lines(self._write("pytest  # the runner\n# whole line\nfoo#bar\n")),
            ["pytest", "foo#bar"])

    def test_the_reader_refuses_a_line_it_cannot_decompose(self) -> None:
        """A malformed line must say so rather than being silently dropped, or every set
        comparison in this file quietly loses a member."""
        with self.assertRaises(AssertionError):
            _parsed(self._write("!!!not a requirement\n"))


def _launch_probed_modules() -> tuple[tuple[str, str], ...]:
    """Every (import name, distribution) a launch can refuse a host for: the neutral tuple
    `tools/run_workflow.py` checks for every run, and each declared language backend's
    `source_reading.REQUIRED_PYTHON_MODULES`, checked for a target in that language (issue #469),
    and each declared output format's `capture_store.REQUIRED_PYTHON_MODULES`, checked for every
    target (issue #644).
    """
    from tools.backends import registry

    found = list(run_workflow.REQUIRED_PYTHON_MODULES)
    for language in registry.backend_ids("language"):
        if registry.provides("language", language, "source_reading"):
            found += registry.capability_module(
                "language", language, "source_reading").REQUIRED_PYTHON_MODULES
    for output_format in registry.backend_ids("output_format"):
        found += registry.capability_module(
            "output_format", output_format, "capture_store").REQUIRED_PYTHON_MODULES
    return tuple(dict.fromkeys(found))


class RuntimeRequirementsTests(unittest.TestCase):
    """`requirements.txt` against the two authorities that already decide what a host needs."""

    def test_every_module_the_launch_probe_refuses_a_host_for_is_declared(self) -> None:
        """The narrower authority, checked separately because it NAMES the missing member.

        `REQUIRED_PYTHON_MODULES` and every language backend's own tuple (`_launch_probed_modules`)
        are a subset of the table; a distribution the probe refuses a host for and this file does
        not install is a machine that passes `pip install -r` and then
        fails at launch.
        """
        declared = set(_parsed(REPO_ROOT / "requirements.txt"))
        for import_name, distribution in _launch_probed_modules():
            self.assertIn(
                _canonical(distribution), declared,
                f"tools/run_workflow.py refuses a host missing {import_name!r} (distribution "
                f"{distribution!r}), but requirements.txt does not install it")

    #: Modules the conductor imports on the verdict path of EVERY run (`_evaluate_execute_verdict`
    #: imports them at the first Validate.execute), read as the third-party top-level imports of
    #: each file. A distribution they need that the launch probe does not refuse a host for fails
    #: a billed run one phase after the probe said it could start.
    _RUNTIME_IMPORTERS = ("tools/primary_evidence.py", "tools/verdict_evaluator.py")

    def test_the_launch_probe_refuses_a_host_for_every_third_party_module_the_verdict_imports(
            self) -> None:
        """Derived from the code, not typed: the top-level `import X` / `from X import` names of
        `_RUNTIME_IMPORTERS`, minus the standard library and this repository, must each be an
        import name of `REQUIRED_PYTHON_MODULES` (Z6 PR-2, issue #255: numpy)."""
        import ast
        probed = {import_name for import_name, _ in run_workflow.REQUIRED_PYTHON_MODULES}
        stdlib = set(sys.stdlib_module_names)
        found: set[str] = set()
        for rel in self._RUNTIME_IMPORTERS:
            tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    found |= {alias.name.split(".")[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    found.add(node.module.split(".")[0])
        third_party = {m for m in found if m not in stdlib and m != "tools"}
        self.assertTrue(third_party, "the reader found no third-party import; it observes nothing")
        self.assertEqual(
            third_party - probed, set(),
            "a module the verdict author imports on every run is not refused at launch by "
            "REQUIRED_PYTHON_MODULES; a host without it fails at its first Validate.execute")


class LanguageModuleDeclarationTests(unittest.TestCase):
    """Each language backend's `REQUIRED_PYTHON_MODULES` is exactly what its package imports.

    Derived from the code: every `import X` / `from X import` anywhere in
    `tools/backends/language/<id>/` (function-level imports included — the structure front end
    imports lazily), minus the standard library and this repository. A module the package imports
    and does not declare is a launch that starts and then fails mid-run for a target in that
    language; one it declares and does not import refuses a host for nothing (issue #469)."""

    def test_each_language_declares_the_third_party_modules_its_package_imports(self) -> None:
        import ast
        stdlib = set(sys.stdlib_module_names)
        languages = [lang for lang in backend_registry.backend_ids("language")
                     if backend_registry.provides("language", lang, "source_reading")]
        self.assertGreaterEqual(len(languages), 2, languages)
        for language in languages:
            with self.subTest(language=language):
                found: set[str] = set()
                package = REPO_ROOT / "tools" / "backends" / "language" / language
                for path in sorted(package.rglob("*.py")):
                    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                        if isinstance(node, ast.Import):
                            found |= {alias.name.split(".")[0] for alias in node.names}
                        elif (isinstance(node, ast.ImportFrom) and node.module
                              and node.level == 0):
                            found.add(node.module.split(".")[0])
                third_party = {m for m in found if m not in stdlib and m != "tools"}
                declared = {m for m, _d in backend_registry.capability_module(
                    "language", language, "source_reading").REQUIRED_PYTHON_MODULES}
                self.assertEqual(declared, third_party)


class MeasuredVersionTests(unittest.TestCase):
    """The PINS, against the code that measured them.

    `fa1b4d6` declared `tree-sitter==0.26.0` and `tree-sitter-fortran==0.6.0` and checked neither.
    Round 1 measured the consequence: widening either to `>=`, or moving `tree-sitter-fortran` to
    `0.5.0` while three other places said 0.6.0, left the whole file green. The version half of
    `requirements.txt` was the half this branch exists to add, and it was the half nothing held.

    The authority is `tools/backends/language/fortran/structure.MEASURED_PACKAGE_VERSIONS` — the
    backend that depends on the packages, and the only place that can answer what was measured. The
    same fact used to be spelt in that module's docstring, in its refusal message, and in
    `docs/RUNBOOK.md`; the rows below couple the declaration and the refusal message to it (the
    runbook's statement is maintained by hand).
    """

    def _measured(self) -> dict[str, str]:
        """The Fortran structure front end's pins and each output format's capture store's
        (`netCDF4`, issue #644 P5)."""
        measured = dict(fortran_structure.MEASURED_PACKAGE_VERSIONS)
        for output_format in backend_registry.backend_ids("output_format"):
            measured.update(getattr(backend_registry.capability_module(
                "output_format", output_format, "capture_store"),
                "MEASURED_PACKAGE_VERSIONS", {}))
        return measured

    def test_every_measured_version_is_pinned_in_the_runtime_declaration(self) -> None:
        """`==` and the measured value, for each. A floor or a different value is a machine the
        `Generate.gate` structure read was never measured on, reached part-way into a billed run.
        """
        parsed = _parsed(REPO_ROOT / "requirements.txt")
        for distribution, version in sorted(self._measured().items()):
            name = _canonical(distribution)
            with self.subTest(distribution=distribution):
                self.assertIn(
                    name, parsed,
                    f"{distribution} is measured by "
                    f"tools/backends/language/fortran/structure.py but requirements.txt does not "
                    f"install it")
                self.assertEqual(
                    parsed[name], f"=={version}",
                    f"requirements.txt does not pin {distribution} at the measured version "
                    f"{version}; a host installing from this file runs the Fortran structure "
                    f"front end on a release nothing in this repository has measured")

    def test_the_refusal_message_renders_from_the_same_constant(self) -> None:
        """The third statement site: what a host with the wrong grammar is TOLD to pin.

        A message naming a version the declaration does not pin is a remedy that cannot converge —
        it sends the reader to a release `requirements.txt` refuses.

        WHAT THIS PINS AND WHAT IT DOES NOT. It pins that the raise site REFERENCES
        `MEASURED_PACKAGE_VERSIONS`, read out of the module's own source. It is not a behavioural
        witness: the raise needs an installed grammar missing a node type this front end reads, and
        this repository's own measurement records that no published `tree-sitter-fortran` from
        0.2.0 to 0.6.0 is such a grammar — so the branch is unreachable with anything installable
        today, and it is written to guard the NEXT release. A reader who changes that message must
        keep the reference; nothing here observes the rendered string.
        """
        source = REPO_ROOT / "tools" / "backends" / "language" / "fortran" / "structure.py"
        rendered = source.read_text()
        raise_site = rendered.split("FORTRAN_STRUCTURE_UNAVAILABLE_MARKER} the installed", 1)
        self.assertEqual(
            len(raise_site), 2,
            "the fortran structure module no longer carries the grammar refusal this row is "
            "about; it cannot check what that message tells a host to pin")
        self.assertIn(
            "MEASURED_PACKAGE_VERSIONS['tree-sitter-fortran']", raise_site[1][:800],
            "the grammar refusal in tools/backends/language/fortran/structure.py no longer renders "
            "its version from MEASURED_PACKAGE_VERSIONS, so the version it tells a host to pin can "
            "drift away from the one requirements.txt installs")


class RemedyTests(unittest.TestCase):
    """No remedy this repository PRINTS teaches a by-name install of a declared distribution.

    The rule `docs/RUNBOOK.md` §0-1 states — install from the file, because three of the four
    versions are measured — was stated in a document and enforced in a document, while FIVE places
    in the code told an operator the opposite. The worst of them is
    `tools/run_workflow.py`'s `missing_required_python_modules` detail: it is the ONLY install
    instruction most operators ever meet, because that refusal is what sends them to §0-1 in the
    first place, and it said `pip install tree-sitter tree-sitter-fortran`. It was pinned, too —
    `test_run_workflow.py` asserted the by-name string, and this branch edited that test's
    docstring without touching the assertion.

    Five statement sites of one rule is past the count at which
    `.claude/skills/spec2science-enforcement-change` rule 3-a says discipline has already lost and the
    sites must be COUPLED. This is that coupling, and it is written over the code rather than over
    the documents because the code is where the sites were.

    Bounded to what the runtime SHIPS: `tools/`, excluding `tools/tests/` (`mcp_servers/` was a
    second root until issue #444 moved its module into `tools/`). A
    test may quote a by-name install — several here quote the exact line the branch deleted, in
    order to describe it — and refusing that would make the rule unstatable.
    """

    #: Directories whose modules can print a remedy to an operator or a leaf.
    _REMEDY_ROOTS = ("tools",)

    #: `tools/tests/` quotes by-name installs deliberately, to describe the rule. Nothing else is
    #: excluded — an earlier draft of this row also skipped `tools/backends/`, which excluded the
    #: Fortran front end's own import-failure remedy, i.e. one of the five sites the rule exists
    #: for. Measured: restoring that remedy survived the check that was written to catch it.
    _REMEDY_EXCLUDED = ("tools/tests/",)

    def _sources(self) -> list[tuple[str, str]]:
        found = []
        for root in self._REMEDY_ROOTS:
            for path in sorted((REPO_ROOT / root).rglob("*.py")):
                rel = path.relative_to(REPO_ROOT).as_posix()
                if rel.startswith(self._REMEDY_EXCLUDED) or "__pycache__" in rel:
                    continue
                found.append((rel, path.read_text(encoding="utf-8", errors="replace")))
        return found

    def _declared(self) -> list[str]:
        return sorted(_parsed(REPO_ROOT / "requirements.txt"))

    def test_no_runtime_module_prints_a_by_name_install_of_a_declared_package(self) -> None:
        declared = self._declared()
        self.assertTrue(declared, "requirements.txt declares nothing; this row observes nothing")
        offenders = []
        for rel, text in self._sources():
            for quoted in _by_name_installs(text, declared):
                offenders.append(f"{rel}: {quoted}")
        self.assertEqual(
            [], offenders,
            "a module prints a remedy telling the reader to install a declared distribution BY "
            "NAME. Three of the four carry a version this repository measured, so following it "
            "lands on a release nothing here has driven — and a printed remedy outranks a "
            f"document, because it arrives at the moment of the failure: {offenders}")

    def test_the_remedy_scan_reaches_the_module_it_was_written_for(self) -> None:
        """The self-test. Every needle this row looks for is a common string, and the row's whole
        value is that it reads `tools/run_workflow.py` — so it asserts that it does, and that the
        scan is not silently empty."""
        scanned = {rel for rel, _ in self._sources()}
        self.assertIn("tools/run_workflow.py", scanned)
        self.assertIn("tools/orchestration_runtime.py", scanned)
        self.assertIn("tools/workflow_conductor.py", scanned)
        self.assertNotIn("tools/tests/test_dependency_declaration.py", scanned)
        self.assertGreater(len(scanned), 10, "the remedy scan reads almost nothing")

    def test_the_scan_would_notice_a_by_name_remedy(self) -> None:
        """The other direction, on synthetic text: the rule has to fire on the exact spellings the
        five real sites used, and not on the `-r` form or on a distribution nobody declares."""
        declared = self._declared()
        for line, expected in (
                ("Install it with: pip install tree-sitter tree-sitter-fortran", True),
                ("Install with `pip install PyYAML`.", True),
                ("The fix is `pip install tree-sitter tree-sitter-fortran` on the host", True),
                ("install with: pip install -r requirements.txt", False),
                ("pip install --requirement requirements.txt", False),
                ("pip install pytest", False),      # not a runtime declaration
                ("pip install some-other-thing", False),
                # the interpolated form, both directions
                ("f\"pip install {names}\"", True),
                ("f\"pip install -r {requirements_path}\"", False)):
            with self.subTest(line=line):
                self.assertEqual(bool(_by_name_installs(line, declared)), expected)


class DevRequirementsTests(unittest.TestCase):
    """`requirements-dev.txt`: what running the suite needs on top of `requirements.txt`."""

    def test_the_dev_file_installs_the_runner_the_suite_is_started_with(self) -> None:
        """The one line that makes this file's stated purpose true, and nothing read it.

        Round 1 measured it: deleting `pytest` from `requirements-dev.txt` left every row green.
        The authority is not a name written here — it is `pytest.ini` at the repository root, which
        is a pytest configuration file and is what decides that the suite is started with pytest
        (`testpaths`, `addopts`, the `slow` marker). While that file exists, a dev requirements
        file that does not install pytest describes a machine that cannot run the suite.
        """
        self.assertTrue(
            (REPO_ROOT / "pytest.ini").is_file(),
            "there is no pytest.ini at the repository root; this row's authority for requiring "
            "pytest is gone and the row has to be re-decided rather than left passing")
        self.assertIn(
            "pytest", _parsed(REPO_ROOT / "requirements-dev.txt"),
            "pytest.ini configures this repository's suite, but requirements-dev.txt does not "
            "install pytest — a machine built from this file cannot run the suite it is for")

    def test_the_dev_file_includes_the_runtime_file(self) -> None:
        """`pip install -r requirements-dev.txt` has to be sufficient to run the suite, which
        imports the runtime dependencies. Without the include it installs a set that cannot.

        Asked of the lines pip ACTS on, not of the file's text: the first version of this row
        searched the raw text, and the branch's handwritten sweep killed it by commenting the
        include out — `# -r requirements.txt` contains the string the assertion looked for.
        """
        self.assertIn(
            "requirements.txt", _include_targets(REPO_ROOT / "requirements-dev.txt"),
            "requirements-dev.txt no longer includes requirements.txt, so installing it alone "
            "leaves the suite without the runtime dependencies it imports")

    def test_the_include_reader_does_not_read_a_commented_out_include(self) -> None:
        """The self-test for `_include_targets`, which is the only thing standing between the row
        above and the false green it used to give. Both directions: a live include is found, and
        the same line commented out is not — so a later change that stops stripping comments turns
        this red rather than turning the row above vacuous."""
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        scratch = Path(holder.name)
        live = scratch / "live.txt"
        live.write_text("-r requirements.txt\npytest\n")
        self.assertEqual(_include_targets(live), ["requirements.txt"])
        dead = scratch / "dead.txt"
        dead.write_text("# -r requirements.txt\npytest\n")
        self.assertEqual(_include_targets(dead), [])
        long_form = scratch / "long.txt"
        long_form.write_text("--requirement requirements.txt\n")
        self.assertEqual(_include_targets(long_form), ["requirements.txt"])

    def test_the_reader_does_not_mistake_the_include_for_a_requirement(self) -> None:
        """The self-test for `_requirement_lines`: `-r requirements.txt` must not come back as a
        distribution named `-r`, and a comment-only line must not come back at all. Both are what
        every count in this file rests on."""
        self.assertNotIn("-r", _parsed(REPO_ROOT / "requirements-dev.txt"))
        self.assertNotIn("requirements.txt", _parsed(REPO_ROOT / "requirements-dev.txt"))
        self.assertTrue(_parsed(REPO_ROOT / "requirements-dev.txt"),
                        "the reader returned nothing at all, so every comparison above is vacuous")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

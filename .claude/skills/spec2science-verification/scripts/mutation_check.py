#!/usr/bin/env python3
"""Revert each hunk of a change and check that a test actually fails.

A fix that no test would notice is a fix nobody can keep. This walks the hunks of a
commit range, reverts them one at a time in a throwaway worktree, runs the given test
command there, and reports the hunks that SURVIVE — the ones where the suite stayed
green without them.

Known blind spot: a hunk can be killed and the test still be worthless, if the test passes
for a different reason than its name claims. Hunk-level reverting cannot see that — pair
this with a mechanism-level deletion and with checking that each fixture has only one path
to the outcome it asserts. See `spec2science-verification` §"The mutation check".

The worktrees are checked out at the range's END COMMIT, so this answers about the COMMIT and
not about your working tree: an uncommitted test is not there, and the hunk it pins reports
SURVIVED. Commit the tests before sweeping.

The checkout is never touched: every mutation happens in a `git worktree` under
`--workdir` (default `~/.cache/mutation-check`), with one scratch root per job under
`$TMPDIR` (default: the platform's).

**Both of those are paths the harness chooses, and a suite can be red because of them
rather than because of your change.** In Spec2Science a scratch root under `/dev/shm` once
reddened the two tests that reasoned about a write guard over `/dev/shm` (they went with the
leaf hook layer, issue #171). The default worktree location used to do the same through its
filesystem DEPTH, reddening the hook tests that resolve `..` and `~`; issue #84 closed that
on 2026-09-02 (the rows build their own `$HOME` and checkout now). Neither lever has a known
live instance in this repository today, and neither is retired.
The BASELINE RED message names both, and should: these are CLASSES, and the next test
that resolves `..` or `~` against the checkout re-arms the second without announcing
itself. What was measured is this repository at one commit, not the property. The rule behind
them: the harness's scratch paths must not be paths the suite makes assertions about, and
this script cannot know which those are — so when the baseline is red, suspect the harness
before the suite.

    python3 mutation_check.py --range HEAD~1..HEAD --paths tools \\
        --test-cmd "python3 -m pytest tools/tests/test_build_runtime.py -q -x"

When a pytest regression test is known, pass its command as `--witness-cmd`. Its green
baseline and reported test failures establish kills directly. Mutants it passes and
mutants on which pytest cannot find the selected node need the broader `--test-cmd`,
which gets its own baseline before checking them. A direct python -m unittest uses
its own exit status. For another command whose exit status is authoritative, pass
--test-runner command. Use --test-runner pytest to require a report from a wrapper
on the baseline as well as each mutant.
An inconclusive or skipped hunk still fails the sweep.

Each baseline and mutant gets a fresh worktree. Up to `--jobs` mutants run at the same time (default: min(cores - 2, 4)). Two more things cut the
wall clock, and both are the caller's to do: pass `-x` so a killed hunk stops at its
first failing test instead of finishing the suite, and keep `--test-cmd` narrowed to
the tests that could plausibly see the change. Measured on a 4-hunk Spec2Science range with
an 805-test file: 5m52s serially without `-x`, 43s with both (21s of that the baseline).

**`-x` is only safe once the baseline for THAT `--test-cmd` is green.** If the command
you pass already has a failure unrelated to the change, `-x` stops every mutant at it and
every mutant is recorded `killed` — a false green over the whole run. The baseline check
below is what protects you (red baseline, exit 2), so heed it rather than reaching for
`--skip-baseline`; and note the protection does NOT extend to a sweep you write by hand.
Spec2Science's standing instance was the path-depth-coupled `ForbidBackendCredentialReadTests` cases,
closed on 2026-09-02 (issue #84) by building the `$HOME`/checkout relationship in the fixture; the
CLASS stays open, so deselect whatever your `--test-cmd` already fails, or drop `-x`.

A baseline run (nothing reverted) goes first. Without it a suite that is already red
reports every hunk as "killed" — a false green, and the failure mode of this script that
reads most like success.

The other one is a hunk nothing can be tested for: one carrying a rename (reverting it
reverses the rename, so the suite answers about the file's absence), or one `git apply -R`
refuses. Those are reported as SKIPPED and counted as a failure, never folded into "pinned".
A change with no revertible hunk at all — a pure rename, a binary file, a mode change, an
empty new file — is listed by name and fails the run the same way, even when every hunk
beside it is pinned. (A symlink whose target changes is NOT such a case: it produces an
ordinary hunk and is scored normally.)

Exit code is 1 when an UNANNOTATED hunk survives (a docstring-only survivor is
expected and does not fail the run), or when any hunk is inconclusive or skipped; 2 when
the baseline is red, or when `--test-cmd` sets TMPDIR while several jobs run, which would
put them on one temp root, or the BASELINE hits `--timeout`.

A range with no hunks left to check — a wrong base that still resolves, `--paths` that
matches nothing, or everything filtered out as a test file — prints that and
exits 0. It is not a pass: nothing was tested. Read the hunk count the run prints, never the
exit code alone. A base that does not resolve at all, or a `--repo` that is not one, exits 2.

`--timeout` (default 1800s) applies to each test run; hitting it makes that hunk
INCONCLUSIVE, stops the test process group and retires that worktree.
"""

from __future__ import annotations

import argparse
import ast
import fcntl
import io
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import NamedTuple

_HUNK_START = "@@"


def _is_test_file(path: str) -> bool:
    name = Path(path).name
    return "/tests/" in f"/{path}" or name.startswith("test_") or name.endswith("_test.py")


#: Suffixes whose comments this script can recognise EXACTLY, by comparing parsed code rather
#: than by looking at the line. `#` is not a reliable marker on its own: it opens a heading in
#: Markdown (this repository pins `##` sections out of committed documents), a preprocessor
#: directive in the c/cpp families, a shebang in a shell script, a lint pragma such as
#: `noqa` or `type: ignore` — and inside a Python string literal or a YAML block scalar it is just text, which is
#: exactly the prompt-template and contract text Spec2Science pins. Two review rounds broke a
#: line-shaped predicate in two different shapes, so the predicate is not line-shaped any more:
#: only Python is classified, and only through its AST.
_PARSEABLE_SUFFIXES = frozenset({".py", ".pyi"})


_MISSING_NODE = re.compile(r"^ERROR: (?:not found|file or directory not found): ", re.MULTILINE)


def _docstring_only(repo: Path, head: str, path: str, patch: str) -> bool:
    """True when reverting this hunk changes only PROSE of a Python module: comments, docstrings.

    Such a hunk is a guaranteed survivor unless a test reads source text, so it is not run;
    it is still reported, labelled — an unlabelled guaranteed survivor is how a survivor list
    stops being read: measured on PR #67, 2 of 5 survivors were docstring edits reported
    exactly like the three real gaps beside them. Prompt templates and documents are not
    Python, so their hunks are run. Compared as ASTs with every docstring node
    emptied, which is exact rather than heuristic: comments are absent from an AST, so a
    comment-only edit compares equal, while a `#` line added INSIDE a string literal changes a
    Constant and does not. A hunk that also moves code fails the compare and keeps its
    unqualified SURVIVED.
    """
    if Path(path).suffix not in _PARSEABLE_SUFFIXES:
        return False

    def _stripped(source: str) -> str | None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        except ValueError:
            # A non-UTF-8 file arrives here carrying surrogates from `surrogateescape`, and
            # `compile()` refuses those with UnicodeEncodeError — a ValueError subclass, which
            # is why this arm is spelled at that width — not SyntaxError. Uncaught it
            # was a traceback and exit 1 — the code that means "hunks survived" — AFTER the
            # verdicts had been printed. Unclassifiable is the honest answer: not prose.
            return None
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Module, ast.ClassDef,
                                     ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                body[0].value.value = ""
        return ast.dump(tree)

    try:
        current = _run(["git", "show", f"{head}:{path}"], cwd=repo)
    except RuntimeError:
        return False  # the file is not at head (the change deleted it): not classifiable
    # Reverted in a scratch tree, never against the checkout: the caller's working tree is not
    # guaranteed to be at `head`, and this must not touch it in any case. `git apply` edits the
    # file in place (it has no `--stdout`), so the scratch copy is what gets read back.
    with tempfile.TemporaryDirectory() as scratch:
        target = Path(scratch) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(current.encode("utf-8", "surrogateescape"))
        reverted = subprocess.run(
            ["git", "apply", "-R", "--recount", "-"], cwd=scratch,
            input=patch.encode("utf-8", "surrogateescape"), capture_output=True)
        if reverted.returncode != 0:
            return False  # not provably prose; keep the unqualified SURVIVED
        try:
            after_source = target.read_bytes().decode("utf-8", "surrogateescape")
        except OSError:
            # Nothing is at `path` after the revert. The reachable case is a hunk that ADDS a
            # file: reverting it deletes the file. (A rename would do the same, but those are
            # SKIPped in `check()` before any classification, so that case cannot arrive here —
            # an earlier version of this comment named it as the reason.) Either way it is not
            # a prose change, and without this the OSError escaped as an exit-2 `cannot run:`
            # after the verdicts had already printed.
            return False
    if after_source == current:
        # The revert applied nothing (`git apply` skips a patch outside the scratch tree's
        # repository, e.g. a TMPDIR inside a checkout, and still exits 0): not provably prose.
        return False
    def _directives(source: str) -> list[str]:
        """A shebang and a coding declaration: lines the AST does not see and that still act."""
        return [line for line in source.splitlines()[:2]
                if line.startswith("#!") or _CODING_RE.match(line)]

    if _directives(after_source) != _directives(current):
        return False
    before, after = _stripped(current), _stripped(after_source)
    # `is not None` on BOTH sides. The left one has always been there; the right one is
    # defensive, not a fix — with `_stripped` returning None for an unparseable or non-UTF-8
    # file, the equality alone was already False. It is spelled out because the failure it
    # guards against is silent: any future `_stripped` that returns a falsy value instead of
    # None would make both sides compare equal and label a real change as expected prose.
    return before is not None and after is not None and before == after


def _run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> str:
    """Run git and return its stdout with line endings INTACT.

    Bytes, not `text=True`: text mode translates `\r\n` to `\n`, and `git apply -R` then
    refuses the patch it is handed. Measured before this: every hunk of a CRLF file came back
    `SKIP (cannot revert in isolation)` while the same patch written to a file applied fine.
    """
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True)
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"{' '.join(cmd)} failed: "
                           f"{detail[-1] if detail else '(no message)'}")
    # `surrogateescape`, not `replace`: a latin-1 source file must survive the round trip back
    # into `git apply`, which otherwise refuses the patch and every hunk of that file SKIPs.
    return proc.stdout.decode("utf-8", "surrogateescape")


#: A `VAR=value` assignment a shell applies to the command — only TMPDIR matters here.
#: Anything that is not a name character before `TMPDIR=` starts an assignment, which covers
#: the quoted and sub-shell forms (`sh -c "TMPDIR=… …"`, `(TMPDIR=… …)`) that an earlier
#: version — anchored on whitespace and `;&|` — read straight past. `=`, `/`, `:`, `-` and `.`
#: before it mean it is part of a path, a flag value or a test id, not an assignment.
_TMPDIR_ASSIGNMENT_RE = re.compile(r"(?<![\w=/:.\-])TMPDIR=")

#: PEP 263's coding declaration.
_CODING_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")

#: `git diff` marks a rename with these; a hunk carrying one cannot be reverted alone.
_RENAME_HEADER_RE = re.compile(r"^rename (from|to) ", re.MULTILINE)


def _diff_entry_path(header_line: str) -> str:
    """The post-image path of a `diff --git` line, for the paths git actually produces.

    Splitting on `" b/"` — the obvious reading — takes the LAST occurrence, so a file under a
    directory named `pkg b` came out as `lib.py b/pkg b/lib.py`: the test-file filter, the
    prose annotation and the printed name were all wrong for it, and the annotation failure
    surfaced as a false "unexplained survivor". A path with a space, a quote or a non-ASCII
    byte is quoted by git (`diff --git "a/…" "b/…"`), where `" b/"` does not appear at all.
    """
    rest = header_line[len("diff --git "):].strip()
    if rest.startswith('"'):
        # Two C-quoted paths; the post-image is the second. Escapes are git's own (\t, \337).
        parts = re.findall(r'"((?:[^"\\]|\\.)*)"', rest)
        if len(parts) == 2:
            raw = (parts[1].encode("latin-1", "backslashreplace")
                   .decode("unicode_escape").encode("latin-1")
                   .decode("utf-8", "surrogateescape"))
            return raw[2:] if raw.startswith("b/") else raw
    half = len(rest) // 2
    if rest[half:half + 1] == " " and rest[:half].startswith("a/") and rest[half + 1:].startswith("b/"):
        # Equal-length halves is what git emits for an ordinary path: `a/<p> b/<p>`.
        return rest[half + 3:]
    return rest.split(" b/", 1)[-1]


def _hunkless_files(diff_text: str) -> list[str]:
    """Files the diff names but gives no `@@` body for: pure renames, binaries, mode changes.

    They cannot be hunk-reverted, and before they were counted they fell into the same
    `no hunks in range — nothing to check` line as a wrong base, so a rename-only or
    binary-only round exited 0 having tested nothing.
    """
    named: list[str] = []
    current = ""
    saw_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            if current and not saw_hunk:
                named.append(current)
            current = _diff_entry_path(line)
            saw_hunk = False
        elif line.startswith(_HUNK_START):
            saw_hunk = True
    if current and not saw_hunk:
        named.append(current)
    return named


def _split_hunks(diff_text: str) -> list[tuple[str, str]]:
    """(file, one-hunk patch) for every hunk, each patch applying on its own."""
    hunks: list[tuple[str, str]] = []
    header: list[str] = []
    current_file = ""
    body: list[str] = []

    def flush() -> None:
        if body:
            hunks.append((current_file, "".join(header) + "".join(body)))

    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            flush()
            body = []
            header = [line]
            current_file = _diff_entry_path(line)
        elif not body and (
            line.startswith(("index ", "--- ", "+++ ", "old mode", "new mode",
                             "new file", "deleted file", "similarity", "rename "))
        ):
            header.append(line)
        elif line.startswith(_HUNK_START):
            flush()
            body = [line]
        elif body:
            body.append(line)
    flush()
    return hunks


class _TestRun(NamedTuple):
    returncode: int
    stdout: str
    stderr: str
    pytest_sessions: list[str]


def _direct_runner(cmd: str) -> tuple[str, int, int | None]:
    """Locate the executable and an isolated Python's -m option in the original shell text."""
    source = io.StringIO(cmd)
    words = shlex.shlex(source, posix=True, punctuation_chars=True)
    words.whitespace_split = True
    words.commenters = ""
    in_env = False
    try:
        while True:
            start = source.tell()
            word = words.get_token()
            if not word:
                break
            if re.match(r"[a-zA-Z_][a-zA-Z0-9_]*=", word):
                continue
            name = Path(word).name
            if name == "env":
                in_env = True
                continue
            if in_env and word in ("-u", "--unset", "-C", "--chdir"):
                words.get_token()
                continue
            if in_env and (word in ("--", "-i", "--ignore-environment")
                           or word.startswith(("--unset=", "--chdir="))):
                continue
            if name in ("pytest", "py.test"):
                return "pytest", start, None
            if re.fullmatch(r"python[\d.]*", name):
                isolated = False
                option_start = source.tell()
                option = words.get_token()
                while option and option != "-m":
                    if option == "--check-hash-based-pycs":
                        words.get_token()
                    else:
                        # -W and -X take the rest of their token or the next
                        # word. An E or I inside that value is not a flag.
                        flags = re.fullmatch(r"-([bBdEiIOPqRsuSvx]*)(?:([WX])(.*))?", option)
                        if not flags or option == "-":
                            break
                        isolated |= "E" in flags[1] or "I" in flags[1]
                        if flags[2] and not flags[3]:
                            words.get_token()
                    option_start = source.tell()
                    option = words.get_token()
                if option == "-m":
                    module = words.get_token()
                    if module == "pytest":
                        return module, start, option_start if isolated else None
                    if module == "unittest" and not re.search(r"[;&|`$()<>\n]", cmd):
                        return module, start, None
            break
    except ValueError:
        pass  # The shell interprets compound commands and reports its own syntax errors.
    return "auto", 0, None


def _run_tests(cmd: str, worktree: Path, tmp_base: str, timeout: int,
               cancelled: threading.Event, runner: str, prefix_end: int) -> _TestRun | None:
    with tempfile.TemporaryDirectory(prefix="m", dir=tmp_base) as tmpdir, \
            tempfile.TemporaryDirectory(dir=tmp_base) as reports:
        env = {**os.environ, "TMPDIR": tmpdir}
        if runner not in ("command", "unittest"):
            plugin_dir = str(Path(__file__).resolve().parent)
            # Shell lists can start several pytest sessions. Every component inherits
            # the report environment, including commands after && or a semicolon.
            env["MUTATION_CHECK_PYTEST_REPORTS"] = reports
            for key, prefix, sep in (("PYTEST_PLUGINS", "_mutation_check_report", ","),
                                     ("PYTHONPATH", plugin_dir, os.pathsep)):
                env[key] = prefix + (sep + env[key] if key in env else "")
            if prefix_end:
                # Expand the first command's explicit env/assignments against the
                # caller's environment, then install the reporter in that command.
                # Later commands continue to inherit the instrumented shell env.
                original = "; ".join(f"export {key}={shlex.quote(os.environ[key])}"
                                     if key in os.environ else f"unset {key}"
                                     for key in ("PYTHONPATH", "PYTEST_PLUGINS", "MUTATION_CHECK_PYTEST_REPORTS"))
                setup = (f"export MUTATION_CHECK_PYTEST_REPORTS={shlex.quote(reports)}; "
                         f'export PYTHONPATH={shlex.quote(plugin_dir)}${{PYTHONPATH+:"$PYTHONPATH"}}; '
                         'export PYTEST_PLUGINS=_mutation_check_report${PYTEST_PLUGINS+,"$PYTEST_PLUGINS"}; '
                         'exec "$@"')
                launch = shlex.join(["/bin/sh", "-c", setup, "report"])
                first = original + "; " + cmd[:prefix_end] + launch + ' "$@"'
                cmd = shlex.join(["/bin/sh", "-c", first, "report"]) + " " + cmd[prefix_end:]
        with subprocess.Popen(cmd, cwd=worktree, shell=True, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env, start_new_session=True) as proc:
            deadline = time.monotonic() + timeout
            try:
                while not cancelled.is_set():
                    remaining = deadline - time.monotonic()
                    try:
                        stdout, stderr = proc.communicate(timeout=min(0.5, max(0, remaining)))
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            return None
                        continue
                    break
                else:
                    raise KeyboardInterrupt
            finally:
                # A successful shell can leave a background service holding its cwd.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        sessions = [path.read_text() for path in Path(reports).iterdir()]
        return _TestRun(proc.returncode, stdout, stderr, sessions)


def _test_verdict(proc: _TestRun | None, witness: bool, runner: str) -> str:
    if proc is None:
        return "INCONCLUSIVE — the test command hit --timeout"
    if runner in ("command", "unittest"):
        if witness and proc.returncode:
            return "INCONCLUSIVE — the witness requires a failing pytest test body"
        return "killed" if proc.returncode else "SURVIVED — no test noticed this hunk"
    if proc.returncode == 4 and _MISSING_NODE.search(proc.stderr):
        if witness:
            return "witness node missing — queued for --test-cmd"
        return "INCONCLUSIVE — pytest could not find the selected test"
    if (runner == "pytest" and not proc.pytest_sessions) or "" in proc.pytest_sessions:
        return "INCONCLUSIVE — pytest did not finish reporting this run"
    if proc.returncode == 0:
        if any(status != "passed" for status in proc.pytest_sessions):
            return "INCONCLUSIVE — the command returned success after pytest failed"
        return "SURVIVED — no test noticed this hunk"
    if proc.pytest_sessions or witness:
        if "failed" in proc.pytest_sessions:
            return "killed"
        return "INCONCLUSIVE — pytest did not report a failing test call"
    return ("INCONCLUSIVE — no pytest report from this command; for an external check "
            "whose exit status decides the result, use --test-runner command")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--range", required=True,
                help="git range, two-dot or three-dot: HEAD~1..HEAD, origin/main...HEAD")
    ap.add_argument("--paths", nargs="*", default=[], help="restrict to these paths")
    ap.add_argument("--test-cmd", required=True,
                    help="run inside the worktree; pytest reports failing test calls directly. "
                         "Pass -x to stop at the first failure")
    ap.add_argument("--test-runner", choices=("auto", "pytest", "command"), default="auto",
                    help="verdict source for --test-cmd: detect pytest or unittest, require "
                         "pytest reports, or use the outer command's exit status")
    ap.add_argument("--witness-cmd",
                    help="try a focused pytest command first; retry survivors and missing "
                         "nodes with --test-cmd")
    ap.add_argument("--repo", default=".", help="repository (default: cwd)")
    ap.add_argument("--workdir", default=str(Path.home() / ".cache" / "mutation-check"),
                    help="where the throwaway worktrees go. The default keeps them under "
                         "$HOME, which matters for a test that resolves `~`; it does NOT "
                         "match your checkout's DEPTH, so a test that resolves `..` "
                         "against the checkout can turn the baseline red. Point this at a "
                         "directory at the same depth as your checkout when that happens — "
                         "no test in this repository needs it since 2026-09-02, so check "
                         "your own --test-cmd rather than reaching for it first")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--jobs", type=int, default=0,
                    help="hunks to test at once, each in its own worktree "
                         "(default: min(cores - 2, 4); 1 = serial)")
    ap.add_argument("--skip-baseline", action="store_true",
                    help="do not verify the suite is green before mutating (the check "
                         "that stops an already-red suite from reporting every hunk killed)")
    ap.add_argument("--include-tests", action="store_true",
                    help="also revert hunks in test files (reverting a test can only "
                         "remove assertions, so these always survive — off by default)")
    ap.add_argument("--keep", action="store_true", help="keep every baseline and mutant worktree for inspection")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    # `-c diff.noprefix=false` because with the caller's `diff.noprefix=true` the `--- `
    # header stops matching and EVERY hunk skips — measured. `--no-ext-diff`/`--no-color` are
    # belt and braces for the same class (a configured external differ, a forced color): git
    # emits no color through a pipe, so neither is witnessed by a scenario I could build.
    diff = _run(["git", "-c", "diff.noprefix=false", "diff", "--no-ext-diff", "--no-color",
                 args.range, "--", *args.paths], cwd=repo)
    hunks = _split_hunks(diff)
    hunkless = _hunkless_files(diff)
    if not args.include_tests:
        kept = [(f, p) for f, p in hunks if not _is_test_file(f)]
        if len(kept) != len(hunks):
            print(f"ignoring {len(hunks) - len(kept)} hunk(s) in test files "
                  f"(reverting a test only removes assertions); --include-tests to keep")
        hunks = kept
    if hunkless:
        print(f"{len(hunkless)} change(s) with no revertible hunk — a pure rename, a binary "
              f"file, a mode change, an empty new file. NOTHING was tested for these:")
        for name in hunkless:
            print(f"  {name}")
    if not hunks:
        print("no hunks in range — nothing to check"
              + (" beyond the change(s) above" if hunkless else ""))
        return 1 if hunkless else 0

    jobs = args.jobs if args.jobs > 0 else max(1, min((os.cpu_count() or 3) - 2, 4))
    jobs = min(jobs, len(hunks))
    # `--test-cmd` runs through a shell, so a `TMPDIR=...` prefix in it OVERRIDES the per-job
    # TMPDIR set below and every job shares one temp root. That is the configuration Spec2Science
    # has already been bitten by: two suite runs on one TMPDIR produce failures that belong to
    # neither, and here such a failure is recorded as `killed` — a hunk reported pinned that
    # nothing pins. It is the spelling this repository's own suite command has always carried
    # (the skill now tells you to drop it HERE, for this reason), so it is ordinary usage, not
    # a corner: refuse it rather than silently mismeasure.
    commands = [args.witness_cmd, args.test_cmd] if args.witness_cmd else [args.test_cmd]
    if any(_TMPDIR_ASSIGNMENT_RE.search(cmd) for cmd in commands):
        if jobs > 1:
            print("a test command sets TMPDIR, which overrides the per-job temp root and makes "
                  f"{jobs} jobs share one. Drop the TMPDIR= prefix (this script sets it per "
                  "job, under $TMPDIR), or pass --jobs 1 to accept one shared root.")
            return 2
        print("note: a test command sets TMPDIR, overriding the per-job temp root. Harmless at "
              "--jobs 1.")
    if "pytest" in args.test_cmd and not re.search(r"(?<![\w-])(-x|--exitfirst)(?![\w-])",
                                                   args.test_cmd):
        print("hint: adding -x to --test-cmd ends each "
              "killed hunk at its first failing test")

    # `rsplit`, not `split`: `origin/main...HEAD` is the spelling the skill names as the review
    # target, and `split("..")[-1]` turns it into `.HEAD`, which `rev-parse` refuses. `rsplit`
    # on the two-dot separator leaves the third dot on the LEFT half, so nothing needs stripping
    # (an earlier version added a `.lstrip(".")` that a census proved could never fire). Resolved here, before any worktree or temp dir exists, so a bad
    # range fails with nothing to clean up (it used to raise between the mkdtemps and the `try`
    # that owns cleanup, leaving both behind).
    head = _run(["git", "rev-parse", args.range.rsplit("..", 1)[-1] or "HEAD"],
                cwd=repo).strip()
    common_dir = repo / _run(["git", "rev-parse", "--git-common-dir"], cwd=repo).rstrip("\n")

    workdir = Path(args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    # Siblings, not `<root>/wt0` — a nested layout makes every checkout path a few
    # characters longer, and Spec2Science has at least one test whose budget the checkout
    # path feeds into and which sits 1 character from its limit. Each worktree keeps
    # exactly the path shape a single-job run has always had.
    worktrees: dict[Path, tempfile.TemporaryDirectory | None] = {}
    # One TMPDIR per job, since concurrent jobs would otherwise share the temp root.
    # Named as short as `mkdtemp` allows: a Spec2Science test asserts a budget on a message
    # that carries a temp path, and a long temp root alone can fail it.
    #
    # `gettempdir()`, which honours TMPDIR and falls back to the platform default. It used
    # to default to `/dev/shm`, and that default made this script UNUSABLE with a full-suite
    # `--test-cmd` in spec2science: two `DevShmWriteBlockTests` rows (since removed, issue #171)
    # reasoned about a write guard over `/dev/shm`, so putting the job's scratch root inside the path under test made the
    # BASELINE red on every run — and the message then told the operator to fix a suite that
    # is green in their own checkout. The general rule the episode teaches: **the harness's
    # own scratch root must not be a path the suite makes assertions about**, and there is no
    # way to know which path that is from here, so the default is the one the platform already
    # chose. `/dev/shm` bought nothing anyway where it was measured — `/tmp` was tmpfs there
    # too, and four alternating full-suite runs did not separate them (96.7 / 103.0 s against
    # 102.3 / 93.8 s). On a host where `/tmp` is disk-backed, point TMPDIR at a tmpfs of your
    # choosing rather than assuming this one.
    tmp_base = os.path.abspath(os.environ.get("TMPDIR") or tempfile.gettempdir())
    cancelled = threading.Event()
    runner = "auto"
    prefix_end = 0
    lock = threading.Lock()
    results: dict[int, tuple[str, str, str]] = {}
    started = time.monotonic()

    def git_worktree(*args: str, check: bool = True) -> None:
        # Git enumerates sibling registrations during add/remove and can see a
        # partially written commondir. Coordinate threads and concurrent sweeps,
        # including those launched from different linked checkouts.
        fd = os.open(common_dir, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _run(["git", "worktree", *args], cwd=repo, check=check)
        finally:
            os.close(fd)

    def new_worktree() -> Path:
        scratch = None if args.keep else tempfile.TemporaryDirectory(prefix="mut-", dir=workdir)
        wt = Path(scratch.name if scratch else tempfile.mkdtemp(prefix="mut-", dir=workdir))
        try:
            git_worktree("add", "--detach", str(wt), head)
        except BaseException:
            # An interrupted add may already have registered this path.
            if scratch:
                scratch.cleanup()
                git_worktree("remove", "--force", str(wt), check=False)
            else:
                with lock:
                    worktrees[wt] = None
            raise
        with lock:
            worktrees[wt] = scratch
        return wt

    def remove_worktree(wt: Path) -> None:
        with lock:
            scratch = worktrees[wt]
        assert scratch is not None
        # TemporaryDirectory also removes read-only test fixtures. Git can
        # unregister this exact checkout once its directory has been removed.
        scratch.cleanup()
        git_worktree("remove", "--force", str(wt))
        with lock:
            del worktrees[wt]

    def check(cmd: str, index: int, witness: bool) -> tuple[str, str, str]:
        """Revert one hunk in a fresh worktree and run this stage's tests."""
        path, patch = hunks[index - 1]
        first = next((ln for ln in patch.splitlines() if ln.startswith(_HUNK_START)), "")
        if cancelled.is_set():
            raise KeyboardInterrupt
        wt = new_worktree()
        timed_out = False
        try:
            if _RENAME_HEADER_RE.search(patch):
                # `git apply -R` reverses the rename along with the hunk, so the suite is
                # answering about the file's absence at its new path, not about this hunk.
                # Measured: a docstring-only edit inside a renamed module came back `killed`
                # when the failing import sat in a test body and INCONCLUSIVE when it sat at
                # module scope — a verdict decided by where someone wrote an import.
                verdict = ("SKIP (carries a rename — reverting it reverses the rename, so no "
                           "verdict here is about the hunk; check the content separately)")
            else:
                revert = subprocess.run(
                    ["git", "apply", "-R", "--recount", "-"], cwd=wt,
                    input=patch.encode("utf-8", "surrogateescape"), capture_output=True)
                if revert.returncode != 0:
                    verdict = "SKIP (cannot revert in isolation)"
                else:
                    proc = _run_tests(cmd, wt, tmp_base, args.timeout, cancelled, runner, prefix_end)
                    timed_out = proc is None
                    verdict = _test_verdict(proc, witness, runner)
        finally:
            if not (args.keep or timed_out):
                remove_worktree(wt)
        return path, first, verdict

    survivors: list[tuple[int, str, str]] = []
    inconclusive: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []

    def baseline_passes(cmd: str) -> bool:
        nonlocal runner
        start = time.monotonic()
        wt = new_worktree()
        base = _run_tests(cmd, wt, tmp_base, args.timeout, cancelled, runner, prefix_end)
        if base is None:
            print(f"BASELINE TIMED OUT after {args.timeout}s with nothing reverted. Every "
                  f"hunk would time out the same way, so nothing could be measured. Raise "
                  f"--timeout or narrow --test-cmd.")
            return False
        if base.returncode:
            print("BASELINE RED — the suite fails with nothing reverted, so every "
                  "hunk would report 'killed' for a reason that is not the hunk.\n"
                  "BEFORE fixing the suite, check whether THIS HARNESS caused it: a "
                  "suite green in your checkout and red here is reading a path this "
                  "run chose, not one your change made. Two levers, both this "
                  "script's:\n"
                  f"  * the per-job scratch root is {tmp_base} — if any test reasons "
                  "about that path, set TMPDIR to somewhere else and rerun;\n"
                  f"  * the worktrees are under {args.workdir}, so their filesystem "
                  "DEPTH differs from your checkout's — a test that resolves `..` or "
                  "`~` relative to the checkout answers differently. Pass --workdir "
                  "with a directory at your checkout's own depth.\n"
                  "If neither is it, fix the suite (or narrow --test-cmd) and rerun. "
                  "Last lines:\n")
            print("\n".join((base.stdout + base.stderr).splitlines()[-25:]))
            return False
        if (any(status != "passed" for status in base.pytest_sessions)
                or (runner == "pytest" and not base.pytest_sessions)):
            print("BASELINE INCONCLUSIVE — the command returned success without a green pytest run")
            return False
        if base.pytest_sessions:
            runner = "pytest"
        if not args.keep:
            remove_worktree(wt)
        print(f"baseline green in {time.monotonic() - start:.0f}s\n")
        return True

    try:
        print(f"{len(hunks)} hunk(s); {jobs} job(s) in {args.workdir}\n")
        pending = list(range(1, len(hunks) + 1))
        # A Python hunk whose revert leaves the AST unchanged (comments, docstrings) is not run:
        # it can only be seen by a test that reads source text, and running the suite for every
        # such hunk was most of a comment-heavy sweep's wall time.
        prose = {i for i in pending if not _RENAME_HEADER_RE.search(hunks[i - 1][1])
                 and _docstring_only(repo, head, hunks[i - 1][0], hunks[i - 1][1])}
        for i in sorted(prose):
            path, patch = hunks[i - 1]
            first = next((ln for ln in patch.splitlines() if ln.startswith(_HUNK_START)), "")
            results[i] = (path, first, "SURVIVED (prose-only — not run)")
        pending = [i for i in pending if i not in prose]
        if prose:
            print(f"{len(prose)} prose-only hunk(s) not run\n")
        for stage, cmd in enumerate(commands, 1):
            if not pending:
                break
            witness = stage < len(commands)
            if args.witness_cmd:
                label = "--witness-cmd" if witness else "--test-cmd"
                print(f"{label}: checking {len(pending)} hunk(s)", flush=True)
            direct, prefix_end, isolated_module = _direct_runner(cmd)
            if witness or args.test_runner == "auto":
                runner = direct
            else:
                runner = args.test_runner
            if isolated_module is not None and runner != "command":
                # -E/-I ignore PYTHONPATH. Keep the caller's interpreter and flags,
                # adding just the report module's directory before running pytest
                # as __main__. The original shell still expands all pytest arguments.
                plugin_dir = str(Path(__file__).resolve().parent)
                bootstrap = (f"import runpy, sys; sys.path.insert(0, {plugin_dir!r}); "
                             "del sys.argv[1:3]; "
                             "runpy.run_module('pytest', run_name='__main__', alter_sys=True)")
                cmd = cmd[:isolated_module] + "-c " + shlex.quote(bootstrap) + " " + cmd[isolated_module:]
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                try:
                    # Keep test process creation in workers. Ctrl+C is delivered to
                    # the main thread, including while a worker is starting a child.
                    if not args.skip_baseline and not pool.submit(baseline_passes, cmd).result():
                        return 2
                    futures = {pool.submit(check, cmd, i, witness): i for i in pending}
                    for done, future in enumerate(as_completed(futures), 1):
                        i = futures[future]
                        results[i] = future.result()
                        path, first, verdict = results[i]
                        if witness and verdict.startswith("SURVIVED"):
                            verdict = "witness passed — queued for --test-cmd"
                        print(f"[{done}/{len(pending)} done] {path} {first[:60]}\n"
                              f"    {verdict}", flush=True)
                except BaseException:
                    cancelled.set()
                    pool.shutdown(wait=True, cancel_futures=True)
                    raise
            pending = [i for i in pending
                       if results[i][2].startswith(("SURVIVED", "witness node missing"))]
        survivors = [(i, path, first) for i, (path, first, verdict) in
                     sorted(results.items()) if verdict.startswith("SURVIVED")]
        inconclusive = [(path, first) for _i, (path, first, verdict) in
                        sorted(results.items()) if verdict.startswith("INCONCLUSIVE")]
        skipped = [(path, first) for _i, (path, first, verdict) in
                   sorted(results.items()) if verdict.startswith("SKIP")]
    finally:
        if not args.keep and worktrees:
            errors = []
            for wt in list(worktrees):
                try:
                    remove_worktree(wt)
                except (OSError, RuntimeError) as exc:
                    errors.append(f"{wt}: {exc}")
            if errors:
                raise RuntimeError("worktree cleanup failed: " + ", ".join(errors))
        elif args.keep:
            print("\nworktrees kept at:\n  " + "\n  ".join(str(w) for w in worktrees))

    print(f"\n{len(hunks)} hunk(s) in {time.monotonic() - started:.0f}s")
    if skipped:
        print(f"{len(skipped)} SKIPPED hunk(s) — NOTHING was tested for these, for the reason "
              f"each line gives. Not a pass: revert them by hand, or narrow --range so the "
              f"content can be reverted without its rename:")
        for path, first in skipped:
            print(f"  {path} {first[:70]}")
    if inconclusive:
        print(f"{len(inconclusive)} INCONCLUSIVE hunk(s) — nothing observed them, for the reason "
              f"each line gives. For a collection error, rerun the affected command with "
              f"`--continue-on-collection-errors` and remove `-x`. For a timeout, raise "
              f"--timeout or narrow the affected command:")
        for path, first in inconclusive:
            print(f"  {path} {first[:70]}")
    if survivors:
        real = [s for s in survivors if s[0] not in prose]
        print(f"{len(survivors)} surviving hunk(s)"
              + (f", {len(prose)} of them prose-only:" if prose else ":"))
        for i, path, first in survivors:
            tag = "  [prose-only (comment/docstring) — expected]" if i in prose else ""
            print(f"  {path} {first[:70]}{tag}")
        if hunkless:
            print(f"\nAnd {len(hunkless)} change(s) listed at the top had no revertible hunk, "
                  f"so nothing above is a verdict about them.")
        if prose:
            print("\nA prose-only hunk — comments, docstrings — leaves the AST unchanged, so it "
                  "is not run and is labelled so it does not read as a finding. A test that reads "
                  "source text (the backend-boundary token ratchet, a digest over source, "
                  "`__doc__`) can still see one: when a hunk is there for such a test, run that "
                  "test by hand. Only Python is classified this way; in any other file type a "
                  "prose hunk is run and reported unlabelled.")
        if real:
            print(f"\n{len(real)} unexplained survivor(s). Either the behavior has no pin, or "
                  "an existing test kills it for a different reason. Both are worth knowing "
                  "before committing.\nOne expected survivor: half of a code MOTION. Reverting "
                  "the deletion while the moved copy remains changes nothing — read the pair "
                  "together.")
        return 1 if (real or inconclusive or skipped or hunkless) else 0
    if inconclusive or skipped or hunkless:
        if hunkless and not (inconclusive or skipped):
            print(f"\nEvery hunk is pinned, but {len(hunkless)} change(s) listed at the top had "
                  f"no revertible hunk and were never tested — this is not a clean run.")
        return 1
    print("every hunk is pinned")
    print("NOT the same as 'the tests are adequate'. Reverting a hunk cannot detect a test\n"
          "that passes for a DIFFERENT reason than its name claims: the hunk is live, just\n"
          "unobserved. In Spec2Science L128 the whole scope analysis could be replaced by a\n"
          "pass-through and the suite stayed green, while every individual hunk was 'pinned'.\n"
          "Also run: one MECHANISM-level deletion (stub the function out), and check that each\n"
          "fixture has no second path to the outcome it asserts.")
    return 0


if __name__ == "__main__":
    def terminate(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (RuntimeError, OSError) as exc:
        # A git invocation this script depends on failed: a range whose base does not resolve
        # (a stale `origin/main` is the common one), a `--repo` that is not a repository or
        # does not exist (that one surfaces as OSError from the spawn itself, not from git).
        # That is the instrument failing, not a finding, so it exits 2 like a red baseline —
        # exit 1 is documented as "hunks survived" and a traceback there reads as findings.
        print(f"cannot run: {exc}", file=sys.stderr)
        sys.exit(2)

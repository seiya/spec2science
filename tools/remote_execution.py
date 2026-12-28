#!/usr/bin/env python3
"""The remote executor: runs the commands of a `Build`, a `Validate.execute` and a private
suite's scoring at an execution site reached over ssh (issues #293, #333, #921).

The local path runs each command through the build-runtime library (`tools/build_runtime.py`)
in this process (`tool_run_program`, `tool_run_quality_checks`), and the library writes one
`command_log.jsonl` entry per command. No Python of this checkout runs at a remote site: the host
stages the files a job needs, renders ONE POSIX `sh` job script that runs the commands in order,
runs it — in the foreground of one ssh call at a site whose `scheduler` is `none`, as a batch job
the host submits, polls and collects at a site with a batch scheduler (below) — copies the job
directory back with scp, and then writes the same log entries itself — through the library's own
`_append_command_log`, so the log keeps one writer and one shape (`docs/ORCHESTRATION.md`
§Execution sites). An entry's `command` names each shipped file by its LOCAL source, because the
post-execute gate binds the binary — the argument after the recorded launch prefix — to the
node's own build `bin/`; the argv the site executed
is the entry's `site.remote_command`. Its `cwd` is the command's `record_cwd`, the local
directory it stands for (a quality check's is the node's source `src/`), and the site's is
`site.remote_cwd`.

What the executor knows is a SEQUENCE of commands (`CommandSpec`), each an argv, a working
directory, an environment override set and a timeout, and the files to ship. It does not know
what the commands are: the conductor composes them, and a build system's test target, its
variable names and the runner's argv reach this module only as values. The one piece of the
conductor's layout it asks for is the directories to create before the first command runs.
Three more values serve a command that is a BUILD (issue #333): the argv to record in local
paths (`CommandSpec.record_argv`), for an argv naming job directories no shipped file stands
for; the programs a command runs beyond its argv[0] (`JobRequest.required_programs`, checked
before any command, as an argv[0] is); and an argv whose answer is the toolchain's version
(`JobRequest.toolchain_probe`), reduced at the site to one line by the rule the library reads
this host's version by and returned as `JobResult.toolchain_version`.

Every way the evidence could be incomplete or not this job's is a refusal
(`RemoteExecutionError`), never a default:

- a job directory that already exists — a stale job's output — is refused rather than read: the
  first ssh call checks for it and names it, and creates it with `mkdir` and no `-p`, so one that
  appears between the check and the creation is refused too (that race is not pinned);
- the job script is never a file a running command can rewrite (bash executes a rewritten
  script file's rest): at a `none` site it is the ssh call's command string, held in the shell's
  memory; a batch scheduler runs a script FILE, so what the host submits is a two-line stub
  whose second line is `exec sh -c '<the job script>'` — the shell reads that one command whole
  before it runs anything, and after `exec` the job script is an argument of the new shell, held
  in its memory as at a `none` site (`render_stub`). Measured on Slurm 20.02 (issue #696 M-S3):
  Slurm keeps the script as a file the job's user owns and can write (a rewrite from inside an
  unstubbed job exited 0), and under the stub the shell holds no descriptor of it. That
  machine's `/bin/sh` is dash, which read the small unstubbed script whole, so the rewrite did
  not change what ran there either; under bash an offset-preserving rewrite of an unstubbed
  script does, and under the stub it does not (`StubTests`, over the shims);
- a command's exit status and times travel as one status line per command that ran
  (`STATUS_MARKER`), on one of TWO CHANNELS. At a `none` site the channel is the job script's own
  stdout, never a file: the command itself — leaf-authored code, for the runner — can write
  anything under the job directory, including a file planted before the script writes its own, but
  its stdout and stderr go to files and its stdin is `/dev/null`, so it holds no descriptor of the
  script's stdout. At a batch scheduler's site the channel is the job's output file
  (`<job_dir>/ctl/job.out`, the script's stdout; its stderr is `job.err`), which a command CAN
  rewrite, and the file is read only against the scheduler's own record of how the script ended:
  the script exits 0 when every command exited 0 and 1 when one ran and exited non-zero, and the
  host accepts "every command exited 0" only when the backend reads that record as "ran to its own
  exit, and that exit was 0" — by an allowlist of the record's fields, never by one integer, since
  a script whose shell a command killed has exit part 0 — and a file that shows a failed command
  as that failure under an own exit of 0 or 1 (`collect_job`). A command can kill the shell that
  started it, and the record then says so; it can make that shell exit with a status of its choice
  only by deliberately attaching to it with a debugger (ptrace, where the site allows it, then
  `_exit(0)`), which the pipe channel of a `none` site is equally open to — a deliberate attack
  with no ordinary spelling, outside the defended set. So a file that shows no failed command is
  accepted only under the scheduler's record of the script's own exit 0 (issue #696 §6.3's P1).
  Under an own exit of 1, which command failed, and which ran, are read from the file as it stands
  — a process a command left running can rewrite it to name another command as the failed one, and
  commands that did not run as having exited 0 — as are the times and the platform facts (not
  defended: every command's failure fails the attempt, so no verdict reads one as a pass). The
  rest of this bullet is the `none` channel's. A command's missing status line is a lost status
  and is refused, never read as 0; a second line for one command, a line for a command that should
  not have run (a command runs only when every earlier one exited 0), and a line that does not
  parse are refused too. A process that reaches the script's stdout anyway — through
  `/proc/<pid>/fd/1`, which the same user can open — and opens it for WRITING can add lines but
  cannot remove the script's own: an added line is a second one, and text written without a
  newline glues onto the script's next line, which then carries a marker somewhere other than at
  its start and is refused. NOT closed: opened for READING, the same path hands out the pipe's
  read end (measured on Linux), so a process a command left running could consume a later
  command's status line before the host reads it and print one of its own. It would have to know
  this module's line grammar, which no leaf is shown. The platform facts travel the same way
  (`PLATFORM_MARKER`), printed once each before the first command starts, and so does the
  toolchain version when the request carries a probe (`TOOLCHAIN_KEY`: exactly one line then, none
  otherwise);
- a shipped file that does not come back byte-identical to its local source is refused: the
  entries name each shipped file by its local source, so one a command rewrote before a later
  command ran it (the quality check's control file) would be recorded as unchanged;
- a transport failure (ssh or scp exits non-zero, or the job outlives its local bound), a job
  script that fails outside its commands (a line of the site's `setup` that exits non-zero, a
  directory it cannot make, a `timeout` that does not take `-k`, a machine other than the one the shipped binary was built on when the request names
  it, a program — a command's or one of `required_programs` — it cannot find or that is not an
  executable file), a command that exits 126 or 127 (`LAUNCH_CODES`),
  and a job directory that cannot be removed after collection are refused, with the stage and
  the remote path in the message. A refused job's directory, when one was made, is left at the
  site.

126 and 127 are refused because at a site they are the codes of a program that did not START:
`timeout` exits them when it cannot execute the program, a shell when the program's interpreter
is missing, the dynamic loader when a shared library the program links is missing at the site
(a non-interactive ssh login loads no module environment unless the site's `setup` does). The local library raises for the
first two and never meets the third, because the host that runs it is the host that built the
program. None of them is the kernel's result, and a Generate repair could not fix one. The cost
is a program that exits 126 or 127 on its own, which the local path records as its result; the
runner and the quality-check command the conductor runs exit neither. The loader's 127 arrives
under a launch prefix (a device trace's program) too (measured off-site,
`docs/backends/parallel/cuda/DEVICE_TRACE.md`; a site's was not). A library that lacks a symbol version the program needs is the loader's other failure, and
it exits 1, bare and under that prefix alike, so it is not refused: the command is recorded as
having run and failed (issue #330's run: `GLIBC_2.35` not found, `return_code` 1).
What keeps the loader's cases rare is where the binary comes from: the conductor builds it at the
site that runs it and runs it nowhere else (issue #333), so a shared library the build linked, at
the version it linked, is one the site had. A library or a version the building machine had and
the machine running the job lacks — another node of a batch site, or a site changed since the
build — is the case left.

A refusal is a host-side failure, not the kernel's: the conductor lets it propagate, and
`_run_deterministic_substep` turns it into `deterministic_validate_error` (transport
fail_closed). A command that RAN and exited non-zero is not a refusal; it is reported in its
result as the local library reports it — with one difference in the value: a command killed by a
signal N is recorded as `128 + N`, the shell's spelling, where the local library records `-N`
(and when the signal dumped core, `timeout` adds a line saying so to the command's stderr). Nothing on the Validate path reads
the number beyond `ok`. No log entry is written until every status and every output file has
been read (a missing output file is lost evidence, refused), so a refused job leaves no evidence
behind it.

`Build` and `Validate.execute` call `execute_or_adopt_job` (`execute_job` at a `none` site) for
a target the operator's `sites.yaml` maps to a remote site (`workflow_conductor._build_inproc`, issue #333, and `_execute_inproc`); a private suite's scoring calls `execute_job` at every site
(`_private_suite_site_job`, issue #921: it is not adopted). The
driver calls `probe_site` before a node that will reach `Build` runs — once at launch, and again
before each dependency member of a `--with-deps` run — so a site that cannot be reached, lacks a
program the job needs, or cannot hold or run it is refused before that node is billed
(`tools/run_workflow.py` `_sites_rejection`).

A site's `setup` lines (`execution_sites.Site.setup`) are the environment its commands run in:
the job script runs them first, in its own shell, so every check and command after them sees
what they set, and `probe_site` runs them before it asks for the job's programs. Under a batch
scheduler they run inside the job, on the node it runs on; the scheduler's own programs run on
the login, outside the job, where no setup line runs, so the probe asks for them before the
lines, and a line that fails on the login is not a problem the probe reports there. A change to
the lines moves no key.

A site's `scheduler` decides how the job script runs. A `none` site runs it in the foreground of
one ssh call, as above, and its job has no id. A batch scheduler's backend spells, through
`job_submit` (`_submission`), the command that submits a script read on its standard input and
returns at once, the job id in what it printed, the commands that state the job's condition, and
what their answer means (`job_state`, seven answers). `execute_job` composes three stages:

- `submit_job` creates the job directory, ships the files, and submits the stub in one ssh call
  that first prints the login's time (`SUBMIT_MARKER`, the job's `submitted_epoch`). The submit
  command's options put the time limit first, so that a directive may replace it, then the
  operator's `scheduler_directives`, then the job's name, its two files and the option that
  forbids the scheduler's own requeue (a job whose own command requeues it anyway is "ended
  otherwise" in the backend's `job_state`, which reads the record's restart count). The id is
  held to one path element.
- `wait_job` polls: the first poll `POLL_FIRST_SEC` after submission, the interval doubling to
  `POLL_MAX_SEC`. A poll whose ssh call fails, and one answered `no_answer`, are asked again; an
  id the scheduler says it does not know is refused (how the job ended is no longer stated). The
  bound is the site's `queue_timeout_sec` (default `QUEUE_TIMEOUT_DEFAULT_SEC`) while the job is
  queued and its time limit plus `TRANSPORT_GRACE_SEC` once it runs (`job_bounds`); past either
  the wait is refused and the job is LEFT as it is — nothing cancels it.
- `collect_job` copies the job directory back, refuses a job whose record says it ended other
  than by its own exit with 0 or 1 (quoting the tail of `job.err`), reads `job.out` against the
  record as above, and then reads, compares, removes and records as at a `none` site. The job
  prints its start (`START_MARKER`, before anything else it runs); its difference from
  `submitted_epoch` is the record's `queue_wait_ms` (0 when the two clocks put it below 0, when
  the file carries no start line in its shape, or when the login's time was not an integer: the
  record is not a refusal's subject).

A batch job is not cancelled when the host stops waiting: its time limit — the submit command's,
or a longer one a directive set — bounds it. `execute_or_adopt_job`, which `Build` and
`Validate.execute` call, keeps a site job record of the job from its submission until it is
collected or refused for itself (issue #696 §6.5), and a later attempt — a `--resume` runs the
phase again under a fresh `agent_run_id` — adopts the recorded job when the request it composes
for the recorded job directory is the one the job was submitted for, rather than submitting a
second. `execute_job` records nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import uuid
from collections.abc import Mapping, Sequence
import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from tools import build_runtime
from tools.backends import registry
from tools.execution_sites import DIRECT_SCHEDULER, Site

#: The local programs the transport runs, in the order it runs them.
TRANSPORT_EXECUTABLES: tuple[str, ...] = ("ssh", "scp")
#: The programs the job script needs at the site beyond the POSIX utilities; the script checks
#: for them before it runs anything and fails without writing a status when one is missing.
REMOTE_EXECUTABLES: tuple[str, ...] = ("timeout",)
#: The program a confined command runs under at a site (`render_site_sandbox_prefix`).
SANDBOX_EXECUTABLE = "bwrap"
#: The system directories a confined command is bound read-only at a site, each when it is there.
SANDBOX_SYSTEM_DIRS: tuple[str, ...] = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc")
#: ssh options every transport call carries: never prompt (a prompt would hang a run), and give
#: up on a host that does not answer.
SSH_OPTIONS: tuple[str, ...] = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=30")
#: Seconds the device probe may take; one that hangs answers "unknown".
PROBE_TIMEOUT_SEC = 60
#: Seconds a command is given to exit after its timeout sends TERM, before KILL.
KILL_AFTER_SEC = 30
#: Seconds the job's ssh call is allowed beyond the sum of its commands' bounds, and the bound on
#: every other transport call.
TRANSPORT_GRACE_SEC = 300
#: Seconds the host waits for a batch job to start when its site states no `queue_timeout_sec`;
#: past it, the job not seen running, the wait is refused and the job is left as it is.
QUEUE_TIMEOUT_DEFAULT_SEC = 3600
#: Seconds before the first poll of a batch job, and the cap the interval doubles to. A job that
#: runs for seconds is not kept a minute longer by a fixed interval of a minute.
POLL_FIRST_SEC = 2
POLL_MAX_SEC = 60
#: Each command's output lives in this subdirectory of the job directory, which no shipped file may enter.
CONTROL_DIR = "ctl"
#: A path element of a job directory or a shipped file: no separator, no shell-active character,
#: and not led by `.` (no `..`, no hidden name) or `-` (read as an option).
_ELEMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
_TAG = re.compile(r"[a-z][a-z0-9_]*")
#: The first word of a status line the job script prints: `<marker> <tag> <rc> <t0> <t1>`, the
#: exit status and the epoch seconds before and after.
STATUS_MARKER = "spec2science-status"
#: The first word of a platform line: `<marker> <key> <value>`, one for each of
#: `PLATFORM_KEYS`, plus `gpu` when the request carries a probe; an empty value is "unknown".
PLATFORM_MARKER = "spec2science-platform"
PLATFORM_KEYS = ("machine", "node", "cpu")
#: The platform line's key for the toolchain version, printed only when the request carries a
#: `toolchain_probe`; it is read into `JobResult.toolchain_version`, not into `platform`.
TOOLCHAIN_KEY = "toolchain"
#: A batch job only: `<marker> <epoch>`, printed by the job before anything else it runs.
START_MARKER = "spec2science-start"
#: The submit call only: `<marker> <epoch>`, printed by the login shell before the submit command
#: runs; what follows the line is the submit command's answer.
SUBMIT_MARKER = "spec2science-submitted"
#: A batch job's script's stdout and stderr, under the control directory.
JOB_OUT = "job.out"
JOB_ERR = "job.err"
#: The last line of a poll call's stdout: `<marker> <exit status of the state command>`.
_STATE_RC_MARKER = "spec2science-state-rc"
#: A line of the job's stdout that carries no marker — what a login shell's startup files print —
#: is not read; one that carries a marker must carry exactly one, at its start.
_MARKERS = (STATUS_MARKER, PLATFORM_MARKER, START_MARKER)
_STATUS_LINE = re.compile(rf"{STATUS_MARKER} (\S*) (\S*) (\S*) (\S*)")
_INT = re.compile(r"-?[0-9]+")
#: A `timeout` that fired exits 124, or 137 when the command ignored TERM and was killed.
_TIMEOUT_CODES = frozenset({124, 137})
#: The exit statuses of a program that did not start (see the module docstring).
LAUNCH_CODES = frozenset({126, 127})


class RemoteExecutionError(RuntimeError):
    """The job's evidence could not be produced or collected completely. The message names the
    stage and the remote path; a transport failure is a host-side failure, not the kernel's."""


class ForgottenJobError(RemoteExecutionError):
    """`wait_job`'s refusal of a job the scheduler no longer knows: a later attempt asks the
    scheduler again at adoption and, told the same, does not adopt the job, so a refusal that
    keeps the record must not say that it does."""


@dataclass(frozen=True)
class CommandSpec:
    """One command of a job, as the local path would hand it to the library.

    `tag` names the command's control files; `tool_name` is the tool its log entry is recorded
    under (the validator requires the names the local path records). `argv` and `cwd` are
    REMOTE paths, and `cwd` lies under the job directory. `record_cwd` is the LOCAL directory the
    command stands for — the `project_dir` the local path would have handed the library — and it
    is what the entry records as `cwd` (a quality check's is the build tree,
    `binary/<binary_id>/src`, holding the build control file). The remote
    `cwd` is the entry's `site.remote_cwd`. `env` is an override set whose names must be
    variable names (each word is rendered through `shlex.quote`). `timeout_sec` has
    no default: the local library's are 3600 for `run_program`, 1800 for `run_quality_checks`
    and 1800 for `compile_project`, and the same bound is kept only by passing them.

    `record_argv`, when given, is what the entry records as `command`: the argv the local
    library would have run, in LOCAL paths (issue #333). Without it the entry's `command` is
    `argv` with each shipped file's remote path written back to its local source, which is
    enough for a command whose only job paths are shipped files; a build's argv also names
    directories the job creates (its output directories under the job directory), for which
    no shipped file stands, so its caller states the local argv. `site.remote_command` is
    `argv` either way."""

    tag: str
    tool_name: str
    argv: tuple[str, ...]
    cwd: str
    record_cwd: str
    env: Mapping[str, str]
    timeout_sec: int
    command_log_path: Path
    capture_limit: int
    record_argv: tuple[str, ...] | None = None


@dataclass(frozen=True)
class JobRequest:
    """Everything one job needs. `ship` maps a path relative to the job directory to the local
    file copied there (the mode is kept, so an executable stays one); `dirs` are the directories,
    relative to the job directory, created before the first command. `platform_probe` is an argv
    whose first output line identifies the site's device, when the hardware class has one;
    `attribution` is recorded in each log entry exactly as the library records it: its
    `orchestration_id` and `agent_run_id`, and nothing else. `machine`, when given, is the
    `uname -m` of the machine that built the shipped binary, which the machine running the job
    must answer before anything runs: the binary is built at the site that runs it (issue #333),
    but a batch site's directives may select a node of another architecture for the run than
    for the build, and `timeout`'s `execvp` would hand a binary its loader cannot execute to
    `sh`, whose syntax error (exit 2) would read as the kernel's exit status. Nothing is asked
    of the C library: the build ran against the site's own.

    `required_programs` are programs a command runs beyond its own argv[0] — the compiler a
    build system invokes (issue #333). The script checks each one before any command, by the
    rule it checks an argv[0] by, and fails with no status when one is missing: a build system
    that cannot find its compiler exits with its own failure status and writes "not found" to its
    stderr, which would otherwise be recorded as the command having run and failed — a
    content failure of the source it built — rather than as the site lacking a program.
    `toolchain_probe` is an argv whose answer names the toolchain's version (the compiler's
    own version query); the script runs it once before the first command and prints the version
    line it selects as a fact (`JobResult.toolchain_version`)."""

    site: Site
    job_dir: str
    ship: Mapping[str, Path]
    commands: tuple[CommandSpec, ...]
    dirs: tuple[str, ...] = ()
    platform_probe: tuple[str, ...] | None = None
    attribution: Mapping[str, str] = field(default_factory=dict)
    machine: str | None = None
    required_programs: tuple[str, ...] = ()
    toolchain_probe: tuple[str, ...] | None = None


@dataclass(frozen=True)
class JobResult:
    """`results[i]` is `commands[i]`'s result in the local library's shape, or None when an
    earlier command failed and it did not run. `platform` is `{machine, node, cpu_model, gpu}`;
    `platform` carries no `site` key — the caller adds the site id where it records one.
    `site_record` is `{site, host, scheduler, job_id, remote_dir, queue_wait_ms}`. `collected` is
    the local copy of the job directory itself, so a command whose cwd was `<job_dir>/run` left
    its output under `collected/run/`. `toolchain_version` is the line the request's
    `toolchain_probe` selected (see `render_job_script`), or None when the request carries no
    probe or the probe answered nothing."""

    results: tuple[dict[str, Any] | None, ...]
    platform: dict[str, str | None]
    site_record: dict[str, Any]
    collected: Path
    toolchain_version: str | None = None


@dataclass(frozen=True)
class JobHandle:
    """A job a batch scheduler accepted: the site's id, host and scheduler, the id the submit
    command printed, the job directory, and the login's epoch seconds just before the submission
    (`submit_job`; None when the login's `date` printed no integer). It is what `wait_job`
    asks about and `collect_job` collects."""

    site: str
    host: str
    scheduler: str
    job_id: str
    remote_dir: str
    submitted_epoch: int | None


def job_dir(site: Site, orchestration_id: str, agent_run_id: str) -> str:
    """The remote directory one job runs in: `<workdir>/<orchestration_id>/<agent_run_id>`."""
    if site.is_local or not site.workdir or not site.host:
        raise ValueError(f"site {site.site_id!r} is not a remote site")
    for name, value in (("orchestration_id", orchestration_id), ("agent_run_id", agent_run_id)):
        if not _ELEMENT.fullmatch(str(value)):
            raise ValueError(f"{name} {value!r} is not a single path element")
    return f"{site.workdir.rstrip('/')}/{orchestration_id}/{agent_run_id}"


def render_site_sandbox_prefix(site: Site, *, cwd: str, rw: Sequence[str],
                               ro: Sequence[str]) -> list[str]:
    """The `bwrap ... --` head a command of a job runs under at `site`, which declares `confine`
    (issue #921): no network, a pid and an IPC namespace of its own, an empty `/tmp`, the system
    directories and the site's install roots read-only, then `rw` read-write and `ro` read-only,
    each at its own remote path, and `cwd` as the working directory. Nothing else of the site is
    in reach: not a home directory, another job, or the rest of this one.

    Two differences from the head of a command on this host
    (`orchestration_runtime._render_sandbox_prefix`). The whole `/dev` is bound, because the
    command may run on a device; access to a device node stays what the user's permissions give.
    `/dev/shm` and `/dev/mqueue` are empty: an unconfined run of the same binary (the public
    one) could leave in either what this one may not read. The environment is not cleared: what the site's `setup` lines and
    its scheduler set is how the command finds its toolchain and its device. `TMPDIR` alone is
    set, to the sandbox's `/tmp`: a site's own value names a directory that is not bound, where
    a compiler fails."""
    head = [SANDBOX_EXECUTABLE, "--die-with-parent", "--new-session", "--unshare-net",
            "--unshare-pid", "--unshare-ipc", "--proc", "/proc", "--dev-bind", "/dev", "/dev",
            "--tmpfs", "/dev/shm", "--tmpfs", "/dev/mqueue", "--tmpfs", "/tmp",
            "--setenv", "TMPDIR", "/tmp"]
    for path in SANDBOX_SYSTEM_DIRS:
        head += ["--ro-bind-try", path, path]
    for path in site.confine_ro_roots:
        head += ["--ro-bind", path, path]
    for path in rw:
        head += ["--bind", path, path]
    for path in ro:
        head += ["--ro-bind", path, path]
    return [*head, "--chdir", cwd, "--"]


def _relative(path: str, what: str) -> str:
    parts = path.split("/")
    if not path or not all(_ELEMENT.fullmatch(p) for p in parts):
        raise ValueError(f"{what} {path!r} is not a relative path of plain elements")
    if parts[0] == CONTROL_DIR:
        raise ValueError(f"{what} {path!r} enters the job's control directory {CONTROL_DIR}/")
    return path


def _under(path: str, root: str, what: str) -> None:
    """`path` is `root` or `root` followed by plain elements (no `..`, no empty element)."""
    rest = path[len(root):] if path.startswith(root) else None
    if rest is None or (rest and not (rest.startswith("/")
                                      and all(_ELEMENT.fullmatch(p) for p in rest[1:].split("/")))):
        raise ValueError(f"{what} {path!r} is not under {root} by plain path elements")


def _submission(scheduler: str) -> Any:
    """The `job_submit` module of `scheduler`'s backend package — a batch scheduler — or None
    for a scheduler whose `job_submit` the neutral core implements: any such record runs the job
    script in the foreground of the ssh call and records no job id (`none` is the one today). A
    scheduler that does not declare `job_submit` is refused (`ValueError`)."""
    reason = registry.missing_capability_reason("scheduler", scheduler, "job_submit")
    if reason is not None:
        raise ValueError(f"scheduler: {reason}")
    if "job_submit" not in registry.get("scheduler", scheduler).backend_provides:
        return None
    return registry.capability_module("scheduler", scheduler, "job_submit")


def scheduler_executables(scheduler: str) -> tuple[str, ...]:
    """The programs a site's non-interactive login must resolve to run a job through
    `scheduler`, beyond `REMOTE_EXECUTABLES`: its backend's, or none."""
    module = _submission(scheduler)
    return tuple(str(e) for e in module.REMOTE_EXECUTABLES) if module is not None else ()


def _program(name: object, what: str) -> None:
    """A program the job script looks up: a name `command -v` resolves on the site's PATH, or
    an absolute path. A relative path is refused, because the script checks the program from
    the login directory, not from the command's `cwd`."""
    if not isinstance(name, str) or not name:
        raise ValueError(f"{what} {name!r} is not a program name")
    if "/" in name and not name.startswith("/"):
        raise ValueError(f"{what} {name!r} is a relative path")


def _validate(request: JobRequest) -> None:
    """Refuse a malformed request before any transport call: a host defect, not the site's."""
    site = request.site
    if site.is_local or not site.host or not site.workdir:
        raise ValueError(f"site {site.site_id!r} is not a remote site")
    _submission(site.scheduler)
    _under(request.job_dir, site.workdir.rstrip("/"), "job_dir")
    if request.job_dir == site.workdir.rstrip("/"):
        raise ValueError("job_dir is the site's workdir itself")
    if request.machine is not None and not _ELEMENT.fullmatch(request.machine):
        raise ValueError(f"machine {request.machine!r} is not a plain name")
    if not request.commands:
        raise ValueError("a job runs at least one command")
    for rel in request.ship:
        _relative(rel, "shipped path")
    for rel in request.dirs:
        _relative(rel, "directory")
    tags = [c.tag for c in request.commands]
    if len(set(tags)) != len(tags):
        raise ValueError(f"command tags repeat: {tags}")
    if not isinstance(request.required_programs, tuple) \
            or not all(isinstance(prog, str) for prog in request.required_programs):
        raise ValueError("required_programs must be a tuple of program names")
    for prog in request.required_programs:
        _program(prog, "required program")
    if request.toolchain_probe is not None:
        if not isinstance(request.toolchain_probe, tuple) or not request.toolchain_probe:
            raise ValueError("toolchain_probe must be a non-empty argv tuple")
        if not all(isinstance(a, str) for a in request.toolchain_probe):
            raise ValueError("toolchain_probe must be an argv of strings")
        _program(request.toolchain_probe[0], "toolchain probe program")
    for c in request.commands:
        if not _TAG.fullmatch(c.tag):
            raise ValueError(f"command tag {c.tag!r} is not a lowercase token")
        if not c.argv:
            raise ValueError(f"command {c.tag!r} has an empty argv")
        _program(c.argv[0], f"command {c.tag!r} program")
        if c.record_argv is not None and not (
                isinstance(c.record_argv, tuple) and c.record_argv
                and all(isinstance(a, str) for a in c.record_argv)):
            raise ValueError(f"command {c.tag!r} record_argv must be a non-empty argv tuple")
        if isinstance(c.timeout_sec, bool) or not isinstance(c.timeout_sec, int) \
                or c.timeout_sec < 1:
            raise ValueError(f"command {c.tag!r} timeout_sec must be an integer >= 1")
        _under(c.cwd, request.job_dir, f"command {c.tag!r} cwd")
        if not (isinstance(c.record_cwd, str) and c.record_cwd.startswith("/")):
            raise ValueError(f"command {c.tag!r} record_cwd {c.record_cwd!r} is not an absolute "
                             f"local path")
        if c.cwd != request.job_dir:
            _relative(c.cwd[len(request.job_dir) + 1:], f"command {c.tag!r} cwd")
        for key in c.env:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(key)):
                raise ValueError(f"command {c.tag!r} env name {key!r} is not a variable name")


def _program_check(prog: str, indent: str) -> list[str]:
    """The script lines that fail with 4 unless `prog` resolves to an executable file. bash and
    zsh answer `command -v` with 1 for a path that is not executable, dash answers it with the
    path; the `case` catches the second."""
    q = shlex.quote
    return [
        f"{indent}p=$(command -v {q(prog)}) || fail 4 {q(f'{prog} is missing or not executable')}",
        (f'{indent}case "$p" in /*) [ -f "$p" ] && [ -x "$p" ] || fail 4 '
         f"{q(f'{prog} is not an executable file')};; esac"),
    ]


#: The shell variable that holds the index of the setup line running, empty outside them.
_SETUP_LINE_VAR = "spec2science_setup_line"


def _setup_lines(setup: tuple[str, ...], on_failure: Callable[[int], str],
                 on_exit: str) -> list[str]:
    """The script lines that run a site's `setup`, each line in the script's own shell so that
    what it exports reaches every later line, with its stdout sent to stderr — the script's
    stdout carries the marker lines, and a setup line's output is not one. `on_failure(i)` is
    the shell text run when line `i` (0-based) exits non-zero; `on_exit` is run, by an EXIT
    trap, when a line ENDS the shell instead, with `$spec2science_setup_line` holding its index.

    Each line runs as `command eval <line>`, which turns a special built-in's error — `.` of a
    file that is not there, an option this `sh` does not take — into an ordinary failure the
    `||` sees in dash and busybox `sh`. bash as `sh` still ends the shell for some of them
    (`set -o <unknown>`, `${X?}` of an unset variable; measured on bash 5.1), and any shell
    ends at a line's `exit`: the trap is what names those. It is removed after the lines."""
    q = shlex.quote
    v = _SETUP_LINE_VAR
    trap = '[ -z "$' + v + '" ] || { ' + on_exit + '; }'
    lines = [f"trap {q(trap)} EXIT"]
    for i, line in enumerate(setup):
        lines += [f"{v}={i}", f"command eval {q(line)} >&2 || {{ {v}=; {on_failure(i)}; }}"]
    return lines + [f"{v}=", "trap - EXIT"]


def render_job_script(request: JobRequest) -> str:
    """The POSIX `sh` script that runs `request.commands` at the site.

    Each command writes `<tag>.stdout` / `<tag>.stderr` under the control directory, runs only
    when every earlier command exited 0, and is followed by its status line on the script's
    stdout (`STATUS_MARKER`). The script exits non-zero, before any command, when a directory
    cannot be made, a line of the site's `setup` exits non-zero (7; the lines run first, so
    every check and command below sees the environment they set), the machine is not
    `request.machine` (when the request names one), a
    program in `REMOTE_EXECUTABLES` is missing, or one of
    `request.required_programs` cannot be found or, named by a path, is not executable, and
    before a command whose program cannot be found or is not executable, by the same rule: the
    local library raises for a program it cannot start rather than reporting an exit status, so
    these are the host's failures here too. Each such exit names what failed on stderr. Every
    value is quoted with `shlex.quote`. The script ends with `exit 0` at a `none` site whatever
    its commands' statuses; a batch scheduler's ends with `exit 1` when a command ran and exited
    non-zero, and prints its start (`START_MARKER`) before anything else it runs.

    With a `request.toolchain_probe`, one more fact line (`toolchain`) is printed before the
    first command: the probe's stdout, or its stderr when its stdout is empty, reduced to the
    first line carrying a dotted version number, else the first non-blank line — the rule of
    the library's `_syntax_compiler_version`, which reads this host's compiler version for the
    build key, so the two versions a build records are read alike. Like that function it reads
    the answer whatever the probe's exit status, and answers nothing for a probe that could not
    start or did not finish (`timeout`'s 124, 126, 127 and 137, read from the run whose answer is
    used); the value is stripped by the reader. Two differences remain: a probe program that
    exits one of those four codes ITSELF answers nothing here, where the library reads its text
    (the script cannot tell it from `timeout`'s own), and the probe's bound is
    `PROBE_TIMEOUT_SEC`, where the library's is 30 seconds."""
    q = shlex.quote
    j = request.job_dir
    ctl = f"{j}/{CONTROL_DIR}"
    batch = _submission(request.site.scheduler) is not None
    # The first line printed is empty, so that a login banner printed without a newline ends
    # there rather than gluing onto the first platform line.
    lines = ["#!/bin/sh", "set -u", "echo",
             "fail() { echo \"job script: $2\" >&2; exit \"$1\"; }"]
    if batch:
        # A batch job's start, before anything else it runs (a setup line, a probe): the host
        # reads it for `queue_wait_ms` alone.
        lines.append(f"printf '%s %s\\n' {START_MARKER} \"$(date +%s)\"")
    if request.site.setup:
        # `set -u` is lifted around the lines: an environment-module shell function reads
        # variables it has not set. After them the script's own options are set again: `-e`
        # cleared, since a line (or a file it sources) that leaves it set would end the script
        # at a command's non-zero exit, before its status line, and a kernel's own failure
        # would be refused as the transport's; `-x` cleared, since its trace would be written
        # into each command's recorded stderr.
        lines += ["set +u", *_setup_lines(
            request.site.setup,
            lambda i: f"fail 7 {q(f'setup[{i}] exited non-zero: {request.site.setup[i]}')}",
            f'echo "job script: setup[${_SETUP_LINE_VAR}] ended the shell" >&2; exit 7'),
            "set +e +x -u"]
    if request.machine is not None:
        lines.append(f'[ "$(uname -m)" = {q(request.machine)} ] || fail 5 '
                     + q(f"the machine is not {request.machine}, which the shipped binary was "
                         f"built on"))
    for prog in REMOTE_EXECUTABLES:
        lines.append(f"command -v {q(prog)} >/dev/null 2>&1 || fail 3 {q(f'{prog} is missing')}")
    # Not every `timeout` takes `-k` (older busybox builds refuse it, exit 1), and a refusal
    # there would be recorded as the command's own failure.
    lines.append("timeout -k 1 5 sh -c : >/dev/null 2>&1 || fail 3 'timeout does not take -k'")
    for prog in request.required_programs:
        lines += _program_check(prog, "")
    for rel in request.dirs:
        lines.append(f"mkdir -p {q(f'{j}/{rel}')} || fail 3 {q(f'cannot make {rel}')}")
    for c in request.commands:
        lines.append(f"[ -d {q(c.cwd)} ] || mkdir -p {q(c.cwd)} || fail 3 {q(f'cannot make {c.cwd}')}")
    # The platform facts, before any command runs, each on a line of its own and always printed:
    # a site that lacks one tool prints that fact empty.
    facts = [("machine", "uname -m"), ("node", "hostname"),
             ("cpu", "grep -i -m1 '^model name' /proc/cpuinfo")]
    if request.platform_probe:
        # The probe's first line when it exits 0, empty otherwise.
        lines.append(f"g=$(timeout -k 5 {PROBE_TIMEOUT_SEC} {shlex.join(request.platform_probe)}"
                     f" < /dev/null 2>/dev/null) || g=")
        facts.append(("gpu", "printf '%s\\n' \"$g\" | sed -n 1p"))
    if request.toolchain_probe:
        probe = f"timeout -k 5 {PROBE_TIMEOUT_SEC} {shlex.join(request.toolchain_probe)} < /dev/null"
        lines += [
            # A `.` after the answer, removed again, so that an answer of blank lines is not
            # emptied by the substitution and is read as the library reads it: an answer.
            f"tv=$({probe} 2>/dev/null; trc=$?; printf .; exit $trc); trc=$?; tv=${{tv%.}}",
            f'[ -n "$tv" ] || {{ tv=$({probe} 2>&1 >/dev/null); trc=$?; }}',
            'case "$trc" in 124|126|127|137) tv= ;; esac',
        ]
        facts.append((TOOLCHAIN_KEY,
                      ("{ printf '%s\\n' \"$tv\" | grep -m1 -E '[0-9]+\\.[0-9]+' || "
                       "printf '%s\\n' \"$tv\" | sed '/^[[:space:]]*$/d' | sed -n 1p; }")))
    for key, fact in facts:
        lines.append(f"printf '%s %s %s\\n' {PLATFORM_MARKER} {key} \"$({fact} 2>/dev/null)\"")
    # A command's stdin is `/dev/null`, as the ssh call's own is; not pinned, because the second
    # makes the first unobservable under test.
    lines.append("rc=0")
    for c in request.commands:
        env_words = " ".join(q(f"{k}={v}") for k, v in sorted(c.env.items()))
        run = (f"cd {q(c.cwd)} && exec env {env_words + ' ' if env_words else ''}"
               f"timeout -k {KILL_AFTER_SEC} {c.timeout_sec} {shlex.join(c.argv)}")
        base = f"{ctl}/{c.tag}"
        lines += [
            'if [ "$rc" = 0 ]; then',
            *_program_check(c.argv[0], "  "),
            "  t0=$(date +%s) || fail 6 'date failed'",
            f"  ( {run} ) > {q(base + '.stdout')} 2> {q(base + '.stderr')} < /dev/null",
            "  rc=$?",
            "  t1=$(date +%s) || fail 6 'date failed'",
            f'  echo "{STATUS_MARKER} {c.tag} $rc $t0 $t1"',
            "fi",
        ]
    if batch:
        # The statuses of a batch job are read against the scheduler's record of how the script
        # ended (`collect_job`): 1 when a command ran and exited non-zero, 0 when every one
        # exited 0. A `none` site's script exits 0 in both cases, because there a non-zero exit
        # of the ssh call is the transport's failure.
        lines.append('[ "$rc" = 0 ] || exit 1')
    lines.append("exit 0")
    return "\n".join(lines) + "\n"


def render_stub(request: JobRequest) -> str:
    """What a batch scheduler is handed for `request`: two lines, the second of which is
    `exec sh -c '<render_job_script(request)>'`. The scheduler keeps the script it runs as a file
    the job's user can write (measured on Slurm 20.02), and a shell reading a script file runs
    whatever the file holds when it reads the next command; this shell reads its one command
    whole before running it, and the job script then lives in the memory of the shell it
    `exec`s, as it does at a `none` site, where it is the ssh call's command string."""
    return f"#!/bin/sh\nexec sh -c {shlex.quote(render_job_script(request))}\n"


def _call(argv: list[str], *, stage: str, timeout: int, remote: str,
          input: str | None = None) -> subprocess.CompletedProcess:
    """One transport call, whatever its exit status. Its stdin is `input` when given, else
    /dev/null, so that ssh never reads the operator's terminal (not pinned: the test process's
    own stdin is not a terminal either)."""
    stdin: dict[str, Any] = ({"input": input} if input is not None
                             else {"stdin": subprocess.DEVNULL})
    try:
        return subprocess.run(argv, text=True, capture_output=True, timeout=timeout,
                              check=False, **stdin)
    except subprocess.TimeoutExpired:
        raise RemoteExecutionError(
            f"{stage}: {argv[0]} did not finish within {timeout} sec; the job may still be "
            f"running ({remote})") from None
    except OSError as exc:
        raise RemoteExecutionError(f"{stage}: {argv[0]} could not be started: {exc}") from exc


def _transport(argv: list[str], *, stage: str, timeout: int, remote: str,
               input: str | None = None) -> str:
    proc = _call(argv, stage=stage, timeout=timeout, remote=remote, input=input)
    if proc.returncode != 0:
        raise RemoteExecutionError(
            f"{stage}: {argv[0]} exited {proc.returncode} ({remote}): "
            f"{(proc.stderr or proc.stdout).strip()[-2000:]}")
    return proc.stdout


def _ssh(host: str, command: str, *, stage: str, timeout: int, remote: str,
         input: str | None = None) -> str:
    return _transport(["ssh", *SSH_OPTIONS, "--", host, command],
                      stage=stage, timeout=timeout, remote=remote, input=input)


def _scp(sources: list[str], dest: str, *, stage: str, remote: str) -> None:
    # scp keeps a file's execute bit without `-p` (measured on OpenSSH 8.9, in both its legacy
    # and its SFTP protocol); `-p` would add only the times, which nothing reads.
    _transport(["scp", "-q", "-r", *SSH_OPTIONS, "--", *sources, dest],
               stage=stage, timeout=TRANSPORT_GRACE_SEC, remote=remote)


def _job_lines(stdout: str, remote: str) -> tuple[dict[str, list[tuple[str, str, str]]],
                                                   dict[str, list[str]], list[list[str]]]:
    """The status lines by tag, the platform values by key, and the start lines (each a list of
    words, the marker first), from the job script's stdout. A line with no marker is skipped; a
    line with a marker anywhere but once at its start, or a status line that does not parse, is
    refused."""
    statuses: dict[str, list[tuple[str, str, str]]] = {}
    facts: dict[str, list[str]] = {}
    starts: list[list[str]] = []
    for line in stdout.splitlines():
        hits = sum(line.count(m) for m in _MARKERS)
        if not hits:
            continue
        if hits != 1 or not line.startswith(_MARKERS):
            raise RemoteExecutionError(
                f"a line carries a marker other than once at its start: {line[:200]!r} ({remote})")
        if line.startswith(PLATFORM_MARKER + " "):
            key, _, value = line[len(PLATFORM_MARKER) + 1:].partition(" ")
            facts.setdefault(key, []).append(value)
            continue
        if line.startswith(START_MARKER + " "):
            starts.append(line.split(" "))
            continue
        m = _STATUS_LINE.fullmatch(line)
        if not m or not all(_INT.fullmatch(v) for v in m.group(2, 3, 4)):
            raise RemoteExecutionError(f"a status line does not parse: {line[:200]!r} ({remote})")
        statuses.setdefault(m.group(1), []).append(m.group(2, 3, 4))
    return statuses, facts, starts


def _started(lines: list[list[str]]) -> int | None:
    """A batch job's start, in epoch seconds: the first of its start lines in its shape, None
    when there is none. It is read for `queue_wait_ms` alone, a record no verdict reads, so its
    count and shape are not refusals (issue #696 §6.12: the file a command can rewrite gives a
    leaf nothing through it). A `none` site's job prints none and its `queue_wait_ms` is 0
    whatever its stdout carries, so its start lines are not read."""
    for words in lines:
        if len(words) == 2 and _INT.fullmatch(words[1]):
            return int(words[1])
    return None


def _statuses(lines: dict[str, list[tuple[str, str, str]]], commands: tuple[CommandSpec, ...],
              remote: str) -> list[tuple[int, int, int] | None]:
    """Each command's `(rc, t0, t1)` from its status line, or None for a command that did not
    run; see the module docstring for what is refused."""
    unknown = sorted(set(lines) - {c.tag for c in commands})
    if unknown:
        raise RemoteExecutionError(f"status lines for no command of this job: {unknown} ({remote})")
    out: list[tuple[int, int, int] | None] = []
    upstream_ok = True
    for c in commands:
        what = f"command {c.tag!r}"
        got = lines.get(c.tag, [])
        if len(got) > 1:
            raise RemoteExecutionError(f"{what}: {len(got)} status lines, not one ({remote})")
        if not upstream_ok:
            if got:
                raise RemoteExecutionError(
                    f"{what} reports a status although an earlier command failed ({remote})")
            out.append(None)
            continue
        if not got:
            raise RemoteExecutionError(f"{what}: no status line, so the status is lost ({remote})")
        rc, t0, t1 = (int(v) for v in got[0])
        if t1 < t0:
            raise RemoteExecutionError(f"{what}: ended before it started ({remote})")
        out.append((rc, t0, t1))
        upstream_ok = rc == 0
    return out


def _platform(facts: dict[str, list[str]], probed: bool, remote: str) -> dict[str, str | None]:
    """The same record the local path builds, from the site's own answers: machine, node, the
    CPU model name, and the probe's first line (None for an empty answer). Each key the script
    prints must arrive exactly once, and no other."""
    expected = (*PLATFORM_KEYS, "gpu") if probed else PLATFORM_KEYS
    if set(facts) != set(expected) or any(len(v) != 1 for v in facts.values()):
        raise RemoteExecutionError(
            f"the platform lines are not one each of {', '.join(expected)}: "
            f"{ {k: len(v) for k, v in facts.items()} } ({remote})")
    value = {k: (v[0].strip() or None) for k, v in facts.items()}
    cpu = value["cpu"]
    cpu_model = (cpu.split(":", 1)[1].strip() or None) if cpu and ":" in cpu else None
    return {"machine": value["machine"], "node": value["node"], "cpu_model": cpu_model,
            "gpu": value.get("gpu")}


def _toolchain(facts: dict[str, list[str]], probed: bool, remote: str) -> str | None:
    """The toolchain fact, removed from `facts`: exactly one line when the request carries a
    probe, none otherwise; an empty answer is None."""
    got = facts.pop(TOOLCHAIN_KEY, [])
    if len(got) != (1 if probed else 0):
        raise RemoteExecutionError(
            f"{len(got)} {TOOLCHAIN_KEY} lines, not {1 if probed else 0} ({remote})")
    return (got[0].strip() or None) if got else None


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def _read_output(path: Path, remote: str) -> str:
    """A command's collected output file. The script redirects both streams of every command it
    runs, so a missing file is lost evidence, refused like a lost status."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RemoteExecutionError(
            f"{path.name} was not collected, so the command's output is lost ({remote}): "
            f"{exc}") from None


#: The first word of each line `probe_site`'s script prints.
PROBE_MARKER = "spec2science-probe"


#: What `probe_site` checks beyond the programs, each with the problem it names when it fails;
#: the job script refuses each of them again, later (`setup` at a `none` site only is a probe
#: problem; the others are the POSIX tests `probe_site` spells).
_PROBE_CHECKS: tuple[tuple[str, str], ...] = (
    ("workdir", "the workdir cannot be made or is not writable"),
    ("workdir_exec", "a program in the workdir cannot be executed (a noexec mount)"),
    ("timeout_kill", "its timeout does not take -k"),
    ("setup", "a line of its setup exits non-zero"),
)


#: The problem `probe_site` names when the site's login prints to stdout before the probe's own
#: lines.
STARTUP_OUTPUT_PROBLEM = ("its login's startup files print to stdout, on which scp fails "
                          "(a non-interactive login must print nothing)")


@dataclass(frozen=True)
class SiteProbe:
    """What `probe_site` found: the programs of those asked for that the site's login shell
    cannot resolve, and the problems `_PROBE_CHECKS` names that it has."""

    missing: tuple[str, ...]
    problems: tuple[str, ...] = ()


def probe_site(site: Site, executables: tuple[str, ...]) -> SiteProbe:
    """Ask the site, in one ssh call, which of `executables` its login shell cannot resolve —
    the site's scheduler's programs before its `setup`, since they run on the login outside the
    job, and every other program after it, as the job script asks for them — whether
    each `setup` line exits 0 (at a `none` site only: a batch scheduler runs the job on another
    node, where a line — a module only the compute nodes have — may succeed that fails on the
    login this probe reaches, and the job script refuses a failing one where it runs),
    whether its `workdir` can be made and written (it is created if absent, as the first job
    would create it), and whether its `timeout` takes `-k`
    — the launch-time detector of what a job refuses again before its first command. Raises
    `RemoteExecutionError` when the site cannot be reached or does not answer in the probe's
    shape, and `ValueError` for a site that is not remote or a program name that is not a plain
    element."""
    if site.is_local or not site.host:
        raise ValueError(f"site {site.site_id!r} is not a remote site")
    for exe in executables:
        if not _ELEMENT.fullmatch(exe):
            raise ValueError(f"program {exe!r} is not a plain name")
    q = shlex.quote
    workdir = str(site.workdir)
    # The shipped runner is executed from beneath the workdir, so a file there must run: one is
    # made, run and removed (the job script refuses a program that is not an executable file).
    exe = f"{workdir}/.spec2science-probe-$$"
    tests = {
        "workdir": f"mkdir -p {q(workdir)} 2>/dev/null && [ -d {q(workdir)} ] && [ -w {q(workdir)} ]",
        "workdir_exec": (f"{{ printf '#!/bin/sh\\nexit 0\\n' > \"{exe}\" && chmod +x \"{exe}\" && "
                         f"\"{exe}\"; }} >/dev/null 2>&1; r=$?; rm -f \"{exe}\"; [ \"$r\" = 0 ]"),
        "timeout_kill": "timeout -k 1 5 sh -c : >/dev/null 2>&1",
    }
    ask = [f"command -v {q(exe)} >/dev/null 2>&1 || echo {PROBE_MARKER} missing {q(exe)}"
           for exe in executables]
    prefix = set(scheduler_executables(site.scheduler))
    # The first line printed is empty, as the job script's is, so that a login banner printed
    # without a newline ends there rather than gluing onto the first probe line.
    script = "\n".join([
        "echo",
        *(line for exe, line in zip(executables, ask) if exe in prefix),
        # One problem line however many setup lines fail; the job script names the line. A
        # batch site's lines still run, for the programs asked after them, and a failure there
        # is not reported: the job asks again on the node it runs on. A line that ENDS the
        # shell ends the probe's questions with it; the trap still prints the end line (and,
        # at a `none` site, the problem), so the probe is not read as one that did not run.
        # `-e` is cleared after them for the reason the job script clears it: a check below
        # that fails would otherwise end the probe before its end line.
        *(["setup_failed=",
           *_setup_lines(tuple(site.setup), lambda i: "setup_failed=1",
                         (f"echo {PROBE_MARKER} problem setup; "
                          if site.scheduler == DIRECT_SCHEDULER else "")
                         + f"echo {PROBE_MARKER} end; exit 0"),
           "set +e",
           *([f'[ -z "$setup_failed" ] || echo {PROBE_MARKER} problem setup']
             if site.scheduler == DIRECT_SCHEDULER else [])]
          if site.setup else []),
        *(line for exe, line in zip(executables, ask) if exe not in prefix),
        # Whether a program runs beneath the workdir is asked only of a workdir that is there:
        # one that cannot be made is its own problem, and the second would restate it.
        *(f"{tests['workdir']} && {{ {tests[name]} || echo {PROBE_MARKER} problem {name}; }}"
          if name == "workdir_exec" else f"{tests[name]} || echo {PROBE_MARKER} problem {name}"
          for name, _ in _PROBE_CHECKS if name != "setup"),
        # The last line says the script ran to its end: every other probe line reports a
        # problem, so a login that ran none of it would otherwise read as a site with none.
        f"echo {PROBE_MARKER} end",
    ])
    remote = f"{site.host} ({site.site_id})"
    out = _ssh(str(site.host), f"sh -c {q(script)}", stage="probe the site",
               timeout=TRANSPORT_GRACE_SEC, remote=remote)
    missing: list[str] = []
    problems: list[str] = []
    names = dict(_PROBE_CHECKS)
    printed = False
    ends = 0
    for line in out.splitlines():
        if not line.startswith(PROBE_MARKER + " "):
            # Output of the login's startup files. It does not hide a probe line (the script's
            # first line is empty), and it is named: scp, which ships and collects every job,
            # fails on a login that prints.
            printed = printed or bool(line.strip())
            continue
        kind, _, value = line[len(PROBE_MARKER) + 1:].partition(" ")
        if ends:
            raise RemoteExecutionError(f"a probe line follows the probe's end: {line[:200]!r} "
                                       f"({remote})")
        if kind == "end" and not value:
            ends += 1
        elif kind == "missing" and value in executables:
            missing.append(value)
        elif kind == "problem" and value in names:
            problems.append(names[value])
        else:
            raise RemoteExecutionError(f"a probe line does not parse: {line[:200]!r} ({remote})")
    if not ends:
        raise RemoteExecutionError(f"the probe did not run to its end ({remote})")
    if printed:
        problems.append(STARTUP_OUTPUT_PROBLEM)
    return SiteProbe(missing=tuple(missing), problems=tuple(problems))


def _local_dirs(local_tmp: Path) -> tuple[Path, Path]:
    """`<local_tmp>/stage` and `<local_tmp>/collected`, neither of which may exist yet."""
    stage_dir, collected = local_tmp / "stage", local_tmp / "collected"
    for p in (stage_dir, collected):
        if p.exists():
            raise ValueError(f"{p} already exists; a job owns a fresh local_tmp")
    return stage_dir, collected


def _left(exc: RemoteExecutionError, remote: str) -> RemoteExecutionError:
    return RemoteExecutionError(
        f"{exc}; the job directory is left at the site for inspection — remove {remote} when "
        f"done")


def _kept(message: str, record_path: Path, job_id: str, *,
          forgotten: bool = False) -> RemoteExecutionError:
    """A refusal that keeps the job's `site job record`: it names the record and what a later
    attempt does with it, and not the job directory, which an adopting attempt collects. For a
    job the scheduler has `forgotten`, that attempt adopts it only if the scheduler states it
    again; otherwise it submits a job of its own, whose record replaces this one."""
    if forgotten:
        return RemoteExecutionError(
            f"{message}; the site job record {record_path} is kept, and a later attempt "
            f"(`--resume`) does not adopt job {job_id} unless the scheduler states it again — "
            f"it submits a job of its own, whose record replaces this one")
    return RemoteExecutionError(
        f"{message}; the site job record {record_path} is kept, and a later attempt "
        f"(`--resume`) adopts job {job_id} — removing the record abandons the job (cancel it "
        f"by hand first if it should not run)")


def _create_and_ship(request: JobRequest, stage_dir: Path) -> None:
    """Steps 1 and 2: the fresh job directory, then the staged files shipped into it."""
    host, remote, q = str(request.site.host), request.job_dir, shlex.quote
    # 1. The job directory, fresh: an existing one is named and refused; `mkdir` without `-p` also
    #    refuses one that appeared after the check (not pinned: only a race reaches it).
    parent = remote.rsplit("/", 1)[0]
    _ssh(host, f"if [ -e {q(remote)} ]; then echo {q(f'a stale job directory exists: {remote}')}"
               f" >&2; exit 1; fi; mkdir -p {q(parent)} && mkdir {q(remote)}",
         stage="create the job directory", timeout=TRANSPORT_GRACE_SEC, remote=remote)
    try:
        # 2. Stage and ship the files, and an empty control directory for the commands' output.
        for rel, src in request.ship.items():
            dst = stage_dir / rel
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            except OSError as exc:
                raise RemoteExecutionError(f"stage the job's files: {rel}: {exc} ({remote})"
                                           ) from exc
        (stage_dir / CONTROL_DIR).mkdir(parents=True, exist_ok=True)
        tops = sorted({p.name for p in stage_dir.iterdir()})
        _scp([str(stage_dir / t) for t in tops], f"{host}:{remote}/",
             stage="ship the job's files", remote=remote)
    except RemoteExecutionError as exc:
        raise _left(exc, remote) from exc


def _wall_clock_sec(request: JobRequest) -> int:
    """The time the job script may take: every command's bound and `KILL_AFTER_SEC`, the device
    probe's bound when the request carries one, two of the toolchain probe's (its stderr is
    read when its stdout is empty), and `TRANSPORT_GRACE_SEC`."""
    return (sum(c.timeout_sec + KILL_AFTER_SEC for c in request.commands) + TRANSPORT_GRACE_SEC
            + (PROBE_TIMEOUT_SEC if request.platform_probe else 0)
            + (2 * PROBE_TIMEOUT_SEC if request.toolchain_probe else 0))


def job_bounds(request: JobRequest) -> tuple[int, int]:
    """The two bounds of `wait_job` for `request`: how long the job may stay queued (the site's
    `queue_timeout_sec`, default `QUEUE_TIMEOUT_DEFAULT_SEC`), and how long it may run once it
    started (its time limit, `_wall_clock_sec`, plus `TRANSPORT_GRACE_SEC`)."""
    return (request.site.queue_timeout_sec or QUEUE_TIMEOUT_DEFAULT_SEC,
            _wall_clock_sec(request) + TRANSPORT_GRACE_SEC)


def execute_job(request: JobRequest, *, local_tmp: Path) -> JobResult:
    """Run `request` at its site and return its results; see the module docstring for the
    refusals. `local_tmp` is a local directory this job owns: the files are staged in
    `<local_tmp>/stage` and the job directory is collected to `<local_tmp>/collected`, and
    neither may exist beforehand. A `none` site runs the job in the foreground of one ssh call;
    a batch scheduler's site runs `submit_job`, `wait_job` and `collect_job`."""
    _validate(request)
    if _submission(request.site.scheduler) is not None:
        handle = submit_job(request, local_tmp=local_tmp)
        queue_bound, run_bound = job_bounds(request)
        try:
            own_exit = wait_job(handle, queue_bound_sec=queue_bound, run_bound_sec=run_bound)
        except RemoteExecutionError as exc:
            raise _left(exc, handle.remote_dir) from exc
        return collect_job(handle, request, local_tmp=local_tmp, own_exit=own_exit)
    stage_dir, collected = _local_dirs(local_tmp)
    _create_and_ship(request, stage_dir)
    remote = request.job_dir
    try:
        # 3. Run the script in the foreground; its commands' statuses are on its stdout, and its
        #    own exit status is non-zero only when it failed outside them. The script is the ssh
        #    call's command string, held in the shell's memory — never a file: a file under the
        #    job directory (or anywhere else this user owns) is one the command can rewrite while
        #    the script runs, and bash reads a script file a command at a time, so the rewritten
        #    rest is what it executes (reproduced in round 4: the second command skipped, a clean
        #    status printed in its place).
        bound = sum(c.timeout_sec + KILL_AFTER_SEC for c in request.commands) + TRANSPORT_GRACE_SEC
        job_stdout = _ssh(str(request.site.host),
                          f"sh -c {shlex.quote(render_job_script(request))}",
                          stage="run the job script", timeout=bound, remote=remote)
        # 4. Collect. A failure here leaves the remote directory for the operator.
        _scp([f"{request.site.host}:{remote}"], str(collected), stage="collect the job directory",
             remote=remote)
        # 5. Read every status, and the platform, before anything is recorded.
        status_lines, facts, _starts = _job_lines(job_stdout, remote)
        statuses = _statuses(status_lines, request.commands, remote)
        return _record(request, statuses, facts, collected=collected, job_id=None,
                       queue_wait_ms=0)
    except RemoteExecutionError as exc:
        raise _left(exc, remote) from exc


def submit_job(request: JobRequest, *, local_tmp: Path) -> JobHandle:
    """Submit `request` to its site's batch scheduler: create the job directory, ship the files
    (into `<local_tmp>/stage`, which must not exist), and hand the scheduler `render_stub` on the
    standard input of the submit command, in one ssh call that first prints the login's time.
    Raises `ValueError` for a malformed request or a site that is not a batch scheduler's, and
    `RemoteExecutionError` for every other failure (the job directory, once made, is left)."""
    _validate(request)
    submission = _submission(request.site.scheduler)
    if submission is None:
        raise ValueError(f"site {request.site.site_id!r} runs its jobs in the foreground; "
                         f"execute_job runs them")
    stage_dir, _collected = _local_dirs(local_tmp)
    _create_and_ship(request, stage_dir)
    site, remote = request.site, request.job_dir
    ctl = f"{remote}/{CONTROL_DIR}"
    argv = submission.submit_argv(
        directives=tuple(site.scheduler_directives),
        job_name=f"spec2science-{remote.rsplit('/', 1)[1]}",
        wall_clock_sec=_wall_clock_sec(request),
        output_path=f"{ctl}/{JOB_OUT}", error_path=f"{ctl}/{JOB_ERR}")
    try:
        # The first line printed is empty, for the reason the job script's is.
        out = _ssh(str(site.host), f"echo; printf '%s %s\\n' {SUBMIT_MARKER} \"$(date +%s)\" "
                                   f"&& exec {shlex.join(str(a) for a in argv)}",
                   stage="submit the job", timeout=TRANSPORT_GRACE_SEC, remote=remote,
                   input=render_stub(request))
        _, sep, answer = out.partition(f"{SUBMIT_MARKER} ")
        epoch, _, answer = answer.partition("\n")
        # With no marker line `answer` is empty and the id refusal below answers it.
        job_id = submission.job_id(answer)
        # The id becomes an argument of every state command. Breakage without this: a line
        # the submit command printed besides the id — a warning — read as the id makes every
        # poll answer `unknown_id`, and the job is lost (issue #696 review 1, L7).
        if job_id is None or not _ELEMENT.fullmatch(job_id):
            raise RemoteExecutionError(
                f"submit the job: the submit command's answer names no job id: {answer[-500:]!r}; "
                f"a job may have been submitted ({remote})")
    except RemoteExecutionError as exc:
        raise _left(exc, remote) from exc
    return JobHandle(site=site.site_id, host=str(site.host), scheduler=site.scheduler,
                     job_id=job_id, remote_dir=remote,
                     # Read for `queue_wait_ms` alone, as the job's start line is (`_started`):
                     # a login whose `date` printed no integer is a wait of 0, not a refusal.
                     submitted_epoch=int(epoch) if _INT.fullmatch(epoch) else None)


def _ask_state(handle: JobHandle, submission: Any) -> tuple[str, Any]:
    """One poll: each of the backend's state commands in turn, in one ssh call each, until one
    answers other than `no_answer`. A call that fails to run, or whose stdout does not end with
    the state command's exit status, is `no_answer` too. The ssh call's own exit status decides
    nothing: the remote command ends by printing that status, so a remote failure leaves no
    marked line, and a marked answer is read whatever ssh exited."""
    answer: tuple[str, Any] = ("no_answer", "no state command")
    for argv in submission.state_argvs(handle.job_id):
        command = (f"echo; {shlex.join(str(a) for a in argv)} </dev/null; "
                   f"printf '\\n%s %s\\n' {_STATE_RC_MARKER} \"$?\"")
        try:
            proc = _call(["ssh", *SSH_OPTIONS, "--", handle.host, command],
                         stage="ask the job's state", timeout=TRANSPORT_GRACE_SEC,
                         remote=handle.remote_dir)
        except RemoteExecutionError as exc:
            answer = ("no_answer", str(exc))
            continue
        head, sep, tail = proc.stdout.rpartition(f"\n{_STATE_RC_MARKER} ")
        if not sep or not _INT.fullmatch(tail.strip()):
            answer = ("no_answer", f"the poll's ssh call (exit {proc.returncode}) printed no "
                                   f"state command's exit status: "
                                   f"{(proc.stderr or proc.stdout).strip()[-500:]}")
            continue
        answer = submission.job_state(int(tail.strip()), head, proc.stderr)
        if answer[0] != "no_answer":
            return answer
    return answer


def wait_job(handle: JobHandle, *, queue_bound_sec: int, run_bound_sec: int) -> int | None:
    """Poll `handle`'s job until its scheduler says it ended, and return how: 0 or 1 when the
    script ran to its own exit with that status, None when it ended otherwise. The first poll is
    `POLL_FIRST_SEC` after the call, and the interval doubles to `POLL_MAX_SEC`.

    A poll whose call fails and one answered `no_answer` decide nothing and are asked again.
    Breakage without that: one dropped connection, or one restart of the scheduler's controller
    during a long wait, would lose the job. `unknown_id` is refused: the scheduler no longer
    states how the job ended, and polling it until the bound would only delay that. Past
    `queue_bound_sec` before the job was seen running, or `run_bound_sec` after, the wait is
    refused (`RemoteExecutionError`) and the job is left as it is; nothing cancels it. What the
    refusal says about the job directory is its caller's: `execute_or_adopt_job` keeps the
    record, which a later attempt adopts (one refused as `ForgottenJobError` only if the
    scheduler states the job again)."""
    submission = _submission(handle.scheduler)
    remote = handle.remote_dir
    t0 = time.monotonic()
    started: float | None = None
    interval: float = POLL_FIRST_SEC
    answered: tuple[str, float] | None = None   # the last state a poll answered, and when
    unanswered = 0                               # the polls after it that answered nothing
    last = ""

    def polls() -> str:
        # Only what the polls showed: the job's state at the end of the wait is not known.
        if answered is None:
            return f"no poll answered its state (the last said: {last})"
        said = f"the last answered poll read it as {answered[0]}, {answered[1]:.0f} sec into the wait"
        if unanswered:
            said += (f", and the {unanswered} poll(s) after it answered nothing (the last "
                     f"said: {last})")
        return said

    while True:
        time.sleep(interval)
        interval = min(interval * 2, POLL_MAX_SEC)
        condition, value = _ask_state(handle, submission)
        now = time.monotonic()
        if condition == "ended":
            return value
        if condition == "unknown_id":
            raise ForgottenJobError(
                f"the scheduler no longer knows job {handle.job_id}, so how it ended is no "
                f"longer stated; its output is not read ({remote})")
        if condition == "no_answer":
            unanswered, last = unanswered + 1, str(value)
        else:
            answered, unanswered = (condition, now - t0), 0
        if condition == "running" and started is None:
            started = now
        if started is None and now - t0 > queue_bound_sec:
            raise RemoteExecutionError(
                f"wait for the job: job {handle.job_id} was not seen running within "
                f"{queue_bound_sec} sec (queue_timeout_sec); {polls()}; it is left as it "
                f"is, nothing cancels it ({remote})")
        if started is not None and now - started > run_bound_sec:
            raise RemoteExecutionError(
                f"wait for the job: job {handle.job_id} did not end within {run_bound_sec} "
                f"sec since a poll first saw it running; {polls()}; it is left as it is, "
                f"nothing cancels it ({remote})")


def _bind(statuses: list[tuple[int, int, int] | None], own_exit: int, remote: str) -> None:
    """The statuses read from a batch job's output file, held to the scheduler's record of how
    the script ended: a file that says no command failed is accepted only under a record of 0.
    A file rewritten to say every command exited 0 under a record of 1 is refused. Leaf gain
    answered: a leaf whose later command failed would otherwise be closer to a certified
    Validate (issue #696 §6.3's P1). A file that shows a failed command under a record of 0 is
    recorded as that failure: a forged failure gains a leaf nothing."""
    failed = any(s is not None and s[0] != 0 for s in statuses)
    if not failed and own_exit != 0:
        raise RemoteExecutionError(
            f"the job's output file says no command failed, and the scheduler's record says the "
            f"job script exited {own_exit} ({remote})")


def collect_job(handle: JobHandle, request: JobRequest, *, local_tmp: Path,
                own_exit: int | None, record_path: Path | None = None) -> JobResult:
    """Collect `handle`'s ended job, whose scheduler said `own_exit` (`wait_job`), into
    `<local_tmp>/collected`, which must not exist, and read it: refused when `own_exit` is None
    (quoting the tail of `job.err`), and otherwise its output file is read against `own_exit`
    (`_bind`), then read, compared, removed and recorded as `execute_job` does at a `none` site.
    The job directory is left at the site on every refusal.

    `record_path`, the job's `site job record` (`execute_or_adopt_job`), is removed as soon as
    the job directory is copied to the host, before anything that can fail or be interrupted
    after it: a record kept past that point names a job whose directory a later step (or the
    operator) removes, and every later attempt would adopt it and fail to copy it. A failed copy
    keeps the record and names it."""
    remote = handle.remote_dir
    collected = local_tmp / "collected"
    if collected.exists():
        raise ValueError(f"{collected} already exists; a job owns a fresh local_tmp")
    # An adopted job was submitted by another attempt, whose staging made another local_tmp.
    local_tmp.mkdir(parents=True, exist_ok=True)
    try:
        _scp([f"{handle.host}:{remote}"], str(collected), stage="collect the job directory",
             remote=remote)
    except RemoteExecutionError as exc:
        if record_path is None:
            raise _left(exc, remote) from exc
        raise _kept(str(exc), record_path, handle.job_id) from exc
    if record_path is not None:
        _remove_job_record(record_path)
    try:
        ctl = collected / CONTROL_DIR
        if own_exit is None:
            try:
                tail = (ctl / JOB_ERR).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                tail = f"({JOB_ERR} was not collected)"
            raise RemoteExecutionError(
                f"the scheduler's record says job {handle.job_id} did not run to its own exit "
                f"with 0 or 1 (a signal, a limit, a cancellation, a node failure, the job "
                f"script's own failure outside its commands, or the script ran more than once "
                f"because the scheduler requeued it), so its statuses are not read; "
                f"{JOB_ERR} ends: {tail[-2000:] or '(empty)'} ({remote})")
        job_out = _read_output(ctl / JOB_OUT, remote)
        status_lines, facts, starts = _job_lines(job_out, remote)
        started = _started(starts)
        statuses = _statuses(status_lines, request.commands, remote)
        _bind(statuses, own_exit, remote)
        queue_wait_ms = (0 if started is None or handle.submitted_epoch is None
                         else max(0, started - handle.submitted_epoch) * 1000)
        return _record(request, statuses, facts, collected=collected, job_id=handle.job_id,
                       queue_wait_ms=queue_wait_ms)
    except RemoteExecutionError as exc:
        raise _left(exc, remote) from exc


#: The value of a job record's `end` for a job that ended other than by its script's own exit
#: with 0 or 1 (`job_state`'s `("ended", None)`).
END_OTHERWISE = "otherwise"
_UNREAD = object()   # no end answer read yet


def request_sha256(request: JobRequest) -> str:
    """The digest a job record holds of the request its job was submitted for: the rendered
    job script — the job directory, every command's argv, directory, environment and timeout,
    the site's `setup` lines and the probes — the site's `scheduler_directives`, the one part of
    the submit command the script does not determine, and each shipped file's relative path and
    content hash. Two requests with one digest, at one host under one scheduler, submit the same
    job."""
    digest = hashlib.sha256(render_job_script(request).encode("utf-8"))
    digest.update(("\0" + json.dumps(list(request.site.scheduler_directives))).encode("utf-8"))
    for rel in sorted(request.ship):
        content = hashlib.sha256(Path(request.ship[rel]).read_bytes()).hexdigest()
        digest.update(f"\0{rel}\0{content}".encode("utf-8"))
    return digest.hexdigest()


def _write_job_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _remove_job_record(path: Path) -> None:
    path.unlink(missing_ok=True)


def _recorded_job(path: Path, site: Site) -> tuple[dict[str, Any] | None, str | None]:
    """The record at `path` and None when its job is one this site could adopt (adoption
    condition 1 of issue #696 §6.5: the site's host and scheduler), else the record (or None)
    and why not. These are the adoption key, not integrity checks: the record is
    host-written where no leaf writes, through a temporary name, so its fields are not
    checked; a file that does not parse (one emptied by a crash of the machine before the
    write reached the disk) is not adopted.
    The job directory is not compared with the site's `workdir`: the digest binds it (the job
    script holds it), so a job submitted under another `workdir` is still the job this attempt
    would submit for that directory. Nor is the site's id: two sites at one host under one
    scheduler that compose one request — the digest holds the script and the directives, the
    only parts of a site that reach the submission — submit the same job, and the entries name
    the current site whichever submitted it."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"the record is unreadable ({exc})"
    for key, current in (("host", str(site.host)), ("scheduler", site.scheduler)):
        if record[key] != current:
            return record, f"it was submitted to {key} {record[key]!r}, not {current!r}"
    return record, None


def execute_or_adopt_job(request_for: Callable[[str], JobRequest], *, fresh_dir: str,
                         record_path: Path, local_tmp: Path,
                         emit: Callable[..., None] | None = None) -> JobResult:
    """Run the job `request_for` composes for a job directory, adopting the batch job the
    record at `record_path` names when a resumed attempt would submit that same job (issue
    #696 §6.5), and otherwise submitting `request_for(fresh_dir)`. A `none` site's job runs
    under `execute_job`, which records nothing: its job does not outlive the ssh call.

    The record is written once the submit call has returned (the handle and `request_sha256`),
    gains `end` when the host first reads the job's end from the scheduler, and is removed once
    the job directory is copied to the host (`collect_job`). Until then it is kept whatever ends
    the call: a wait past its bound or on an id the scheduler no longer knows, an interrupted
    wait, a scheduler that does not answer at adoption, a failed copy — every refusal of these
    names the record (`_kept`). A record whose job the scheduler has forgotten is not adopted
    (condition 3), and the job the next attempt submits replaces it. Removing it at the
    forgetting would gain nothing and would lose an adoption when the scheduler forgot the id
    only for a moment.

    A recorded job is adopted when (1) the record reads and names this site's host and
    scheduler; (2) `request_for(<that directory>)` has the recorded digest; and (3) the record
    holds an end answer or the scheduler answers queued, running or ended. Otherwise a job of this attempt's
    own is submitted and its record replaces the one read, the event `site_job_not_adopted`
    naming the job left behind; a scheduler that gives no answer at (3) ends the call
    (`RemoteExecutionError`) with the record kept. Breakage each condition answers: (1) another
    cluster's scheduler asked about this job's number; (2) log entries written from this
    attempt's request for a job that ran other commands, a false record; the end answer written
    at its first reading, a finished job run again because the scheduler forgot it between two
    attempts to collect it.

    `emit(event, **fields)` receives `site_job_adopted` and `site_job_not_adopted`."""
    say = emit or (lambda event, **fields: None)
    fresh = request_for(fresh_dir)
    submission = _submission(fresh.site.scheduler)
    if submission is None:
        return execute_job(fresh, local_tmp=local_tmp)
    site = fresh.site
    request: JobRequest | None = None
    handle: JobHandle | None = None
    record: dict[str, Any] | None = None
    end: Any = _UNREAD
    if record_path.exists():
        record, why = _recorded_job(record_path, site)
        if why is None:
            assert record is not None
            request = request_for(record["remote_dir"])
            if request_sha256(request) != record["request_sha256"]:
                why = ("the request this attempt composes for the recorded job directory is "
                       "not the one the job was submitted for")
        if why is None:
            assert record is not None
            handle = JobHandle(site=record["site"], host=record["host"],
                               scheduler=record["scheduler"], job_id=record["job_id"],
                               remote_dir=record["remote_dir"],
                               submitted_epoch=record["submitted_epoch"])
            if "end" in record:
                end = None if record["end"] == END_OTHERWISE else record["end"]
            else:
                condition, value = _ask_state(handle, submission)
                if condition == "no_answer":
                    raise _kept(
                        f"adopt the recorded job: the scheduler gave no answer about job "
                        f"{handle.job_id} ({value}) ({handle.remote_dir})", record_path,
                        handle.job_id)
                if condition == "unknown_id":
                    why = (f"the scheduler no longer knows job {handle.job_id}, so how it "
                           f"ended is no longer stated")
                elif condition == "ended":
                    end = value
                    record = {**record, "end": END_OTHERWISE if value is None else value}
                    _write_job_record(record_path, record)
        if why is not None:
            left = record or {}
            say("site_job_not_adopted", record=str(record_path), reason=why,
                job_id=left.get("job_id"), remote_dir=left.get("remote_dir"))
            # The submit below overwrites the record; a submit that fails leaves it, and the
            # next attempt finds it not adopted again.
            request = handle = record = None
    if handle is None:
        request = fresh
        digest = request_sha256(fresh)
        handle = submit_job(fresh, local_tmp=local_tmp)
        record = {**dataclasses.asdict(handle), "request_sha256": digest}
        _write_job_record(record_path, record)
    else:
        say("site_job_adopted", record=str(record_path), job_id=handle.job_id,
            remote_dir=handle.remote_dir)
    assert request is not None and record is not None
    if end is _UNREAD:
        queue_bound, run_bound = job_bounds(request)
        try:
            end = wait_job(handle, queue_bound_sec=queue_bound, run_bound_sec=run_bound)
        except RemoteExecutionError as exc:
            raise _kept(str(exc), record_path, handle.job_id,
                        forgotten=isinstance(exc, ForgottenJobError)) from exc
        _write_job_record(record_path,
                          {**record, "end": END_OTHERWISE if end is None else end})
    return collect_job(handle, request, local_tmp=local_tmp, own_exit=end,
                       record_path=record_path)


def _record(request: JobRequest, statuses: list[tuple[int, int, int] | None],
            facts: dict[str, list[str]], *, collected: Path, job_id: str | None,
            queue_wait_ms: int) -> JobResult:
    """Steps 5 to 7 once the statuses are read: the facts, the shipped files, the launch codes,
    the removal of the remote directory and the log entries."""
    site = request.site
    host = str(site.host)
    remote = request.job_dir
    q = shlex.quote
    ctl = collected / CONTROL_DIR
    toolchain_version = _toolchain(facts, request.toolchain_probe is not None, remote)
    platform_record = _platform(facts, bool(request.platform_probe), remote)
    # Every shipped file must come back as it was sent. The entries name each one by its local
    # source, and the gate reads that source: a command that rewrote a file a LATER command runs
    # (the control file the quality check reads) would otherwise be recorded as having run the
    # unchanged local one.
    for rel, src in request.ship.items():
        try:
            same = (collected / rel).read_bytes() == Path(src).read_bytes()
        except OSError as exc:
            raise RemoteExecutionError(f"shipped file {rel} cannot be compared: {exc} ({remote})"
                                       ) from exc
        if not same:
            raise RemoteExecutionError(
                f"shipped file {rel} changed at the site while the job ran, so no entry can name "
                f"its local source as what ran ({remote})")
    outputs = {c.tag: (_read_output(ctl / f"{c.tag}.stdout", remote),
                       _read_output(ctl / f"{c.tag}.stderr", remote))
               for c, status in zip(request.commands, statuses) if status is not None}
    for c, status in zip(request.commands, statuses):
        if status is not None and status[0] in LAUNCH_CODES:
            tail = outputs[c.tag][1].strip()[-2000:]
            raise RemoteExecutionError(
                f"command {c.tag!r} exited {status[0]}: at a site that is the code of a program "
                f"that did not start (a missing interpreter or shared library, a program that "
                f"cannot be executed) — or of a program that exited {status[0]} itself; its "
                f"stderr ends: {tail or '(empty)'} ({remote})")

    # 6. Remove the remote directory; the evidence is local now.
    # The orchestration's directory above it goes too when this was its last job; `rmdir`
    # removes only an empty one, so a sibling job still running (or left for inspection) keeps
    # it.
    parent = remote.rsplit("/", 1)[0]
    _ssh(host, f"rm -rf {q(remote)} && {{ rmdir {q(parent)} 2>/dev/null || true; }}",
         stage="remove the collected job directory", timeout=TRANSPORT_GRACE_SEC, remote=remote)

    # 7. The log entries, one per command that ran, in the local library's shape plus `site`.
    #    `command` names each shipped file by its LOCAL source, so the entry says which of this
    #    host's artifacts ran — `_validate_run_program_inputs` binds the binary, the argument
    #    after the recorded launch prefix, to the node's own build `bin/` — and `site.remote_command` is the argv as the site executed it; `cwd`
    #    is the command's `record_cwd` for the same reason, and `site.remote_cwd` the site's.
    local_of = {f"{remote}/{rel}": str(src) for rel, src in request.ship.items()}
    results: list[dict[str, Any] | None] = []
    for c, status in zip(request.commands, statuses):
        if status is None:
            results.append(None)
            continue
        rc, t0, t1 = status
        timed_out = rc in _TIMEOUT_CODES and t1 - t0 >= c.timeout_sec
        argv = (list(c.record_argv) if c.record_argv is not None
                else [local_of.get(a, a) for a in c.argv])
        command_id = uuid.uuid4().hex
        result: dict[str, Any] = {
            "ok": rc == 0,
            "return_code": None if timed_out else rc,
            "command": argv,
            "executed_command": shlex.join(argv),
            "cwd": c.record_cwd,
            "stdout": build_runtime._trim(outputs[c.tag][0], c.capture_limit),
            "stderr": build_runtime._trim(outputs[c.tag][1], c.capture_limit),
        }
        if timed_out:
            result["error"] = f"timeout: exceeded {c.timeout_sec} sec"
        entry = {
            "version": 1,
            "command_id": command_id,
            "tool_name": c.tool_name,
            "started_at_utc": _iso(t0),
            "ended_at_utc": _iso(t1),
            "elapsed_ms": (t1 - t0) * 1000,
            "cwd": c.record_cwd,
            "command": argv,
            "executed_command": shlex.join(argv),
            "timeout_sec": c.timeout_sec,
            "capture_limit": c.capture_limit,
            "env_override_keys": sorted(c.env),
            "ok": result["ok"],
            "return_code": result["return_code"],
            **({"error": result["error"]} if timed_out else {}),
            "site": {"site": site.site_id, "host": host, "scheduler": site.scheduler,
                     "job_id": job_id, "remote_cwd": c.cwd, "remote_command": list(c.argv)},
            **build_runtime._attribution(dict(request.attribution)),
        }
        build_runtime._append_command_log(c.command_log_path, entry)
        result["command_id"] = command_id
        result["command_log_path"] = str(c.command_log_path)
        log_ref = build_runtime._path_to_ref(c.command_log_path)
        if log_ref is not None:
            result["command_log_ref"] = log_ref
        results.append(result)

    return JobResult(
        results=tuple(results),
        platform=platform_record,
        site_record={"site": site.site_id, "host": host, "scheduler": site.scheduler,
                     "job_id": job_id, "remote_dir": remote, "queue_wait_ms": queue_wait_ms},
        collected=collected,
        toolchain_version=toolchain_version)

#!/usr/bin/env python3
"""Tests for `tools/remote_execution.py` — the remote executor (issue #293, PR-2).

No network: `ssh` and `scp` are shims placed first on `PATH`. The `ssh` shim refuses a call
without `BatchMode=yes` (a real one could prompt and hang), drops the options and the
destination, and runs the command string with `sh -c` LOCALLY in the test's working directory —
a real ssh hands it to the user's login shell in the home directory. The executor needs that
shell to be POSIX-family (its commands are `sh` command lines) and does not depend on the
directory (argv[0] is absolute or a PATH name, every other path absolute). The `scp` shim drops
the options, strips `host:`, and copies with `cp`, refusing a directory without `-r` as scp
does; like scp it keeps a file's execute bit. The site's `workdir` is a directory under the
test's own temporary tree, so a job runs end to end on this machine. Each shim appends its argv to a log, and reads these knobs from the
environment: `SHIM_SSH_FAIL` / `SHIM_SCP_FAIL` (a substring of the command, or `up` / `down` for
scp's direction) makes the call exit 255 or 1 without doing anything, `SHIM_SSH_POST` is a shell
snippet run after the call that runs the job script (the one whose command carries a status
marker) (to plant or lose a file),
`SHIM_SSH_SUB` is a JSON `[pattern, replacement]` applied with `re.sub` to the job script's stdout
(to lose, forge or alter a status line), `SHIM_SSH_PATH` is the PATH every call runs under
(to take a tool away from the "site"), and `SHIM_SSH_DELAY` makes the job script's call wait
that many seconds first. A job script killed mid-run makes the shim exit non-zero (137 for a
SIGKILL), where a real ssh exits 255: the rows match the stage, not the number.

A `slurm` site's job is submitted with `sbatch` and polled with `scontrol`, both shims too. The
`sbatch` shim logs its argv, reads the script on its stdin, keeps it as a file under
`$SHIM_SLURM_DIR` (as Slurm keeps it in its spool), prints the job id (4242, then 4243, ...)
and returns at once; a detached process runs the kept file with `sh`, `SLURM_JOB_ID` in its
environment, its stdout and stderr in the files `--output` and `--error` name, and records the
job's `JobState` and its `ExitCode` as TWO parts, `exit:signal`, as Slurm's record does (measured
on Slurm 20.02: a script whose shell was killed ends `FAILED 0:9`, not one integer), passing
through `COMPLETING` for 0.05 seconds first. The `scontrol` shim answers `show job -o <id>`
from that record in Slurm's shape, and an id it has no record of as Slurm answers one it does
not know. Their knobs: `SHIM_SBATCH_QUEUE` keeps the job `PENDING` that many seconds first,
`SHIM_SBATCH_HOLD` keeps it `PENDING` for good, `SHIM_SBATCH_END` (`"<JobState> <ExitCode>"`)
replaces the record the script's own end would give (a job the scheduler killed or cancelled),
`SHIM_SBATCH_SUB` is a JSON `[pattern, replacement]` applied with `re.sub` to the job's output
file after its script ended and before its record does, `SHIM_SBATCH_PRINT` replaces what
`sbatch` prints (`{id}` is the id), `SHIM_SBATCH_FAIL` makes it refuse the submission, `SHIM_SCONTROL_NO_ANSWER` makes the first that many
`scontrol` calls fail as an unreachable controller does, and `SHIM_SCONTROL_FORGET` makes it
answer every id as one it does not know. `SHIM_SSH_FAIL_ONCE` makes the first ssh call whose
command carries that substring exit 255.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from tools import execution_sites as es
from tools import remote_execution as rx

_SSH_SHIM = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys, time
with open(os.environ["SHIM_LOG"], "a") as f:
    f.write(json.dumps(["ssh", *sys.argv[1:]]) + "\n")
args = sys.argv[1:]
while args:
    if args[0] == "-o":
        args = args[2:]
    elif args[0] == "--":
        args = args[1:]
        break
    elif args[0].startswith("-"):
        args = args[1:]
    else:
        break
if "BatchMode=yes" not in sys.argv:
    sys.stderr.write("shim: no BatchMode=yes, a real ssh could prompt\n")
    sys.exit(97)
host, command = args[0], " ".join(args[1:])
if "spec2science-status" in command:
    time.sleep(float(os.environ.get("SHIM_SSH_DELAY") or 0))
fail = os.environ.get("SHIM_SSH_FAIL")
if fail and fail in command:
    sys.stderr.write("shim: connection closed by remote host\n")
    sys.exit(255)
once = os.environ.get("SHIM_SSH_FAIL_ONCE")
if once and once in command and not os.path.exists(os.environ["SHIM_LOG"] + ".failed"):
    open(os.environ["SHIM_LOG"] + ".failed", "w").close()
    sys.stderr.write("shim: connection closed by remote host\n")
    sys.exit(255)
env = dict(os.environ)
if os.environ.get("SHIM_SSH_PATH"):
    env["PATH"] = os.environ["SHIM_SSH_PATH"]
proc = subprocess.run(["sh", "-c", command], stdout=subprocess.PIPE, text=True, env=env)
out, rc = proc.stdout, proc.returncode
sub = os.environ.get("SHIM_SSH_SUB")
if sub and "spec2science-status" in command:
    pattern, repl = json.loads(sub)
    out = re.sub(pattern, repl, out, flags=re.M)
sys.stdout.write(out)
post = os.environ.get("SHIM_SSH_POST")
if post and "spec2science-status" in command:
    subprocess.run(["sh", "-c", post], check=True)
sys.exit(rc)
'''

_SCP_SHIM = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
with open(os.environ["SHIM_LOG"], "a") as f:
    f.write(json.dumps(["scp", *sys.argv[1:]]) + "\n")
args = sys.argv[1:]
paths = []
recursive = False
while args:
    a = args.pop(0)
    if a == "-o":
        args.pop(0)
    elif a == "--":
        paths += args
        break
    elif a.startswith("-"):
        recursive = recursive or "r" in a
    else:
        paths.append(a)
direction = "down" if re.match(r"^[^/:]+:", paths[0]) else "up"
fail = os.environ.get("SHIM_SCP_FAIL")
if fail == direction:
    sys.stderr.write("shim: lost connection\n")
    sys.exit(1)
paths = [re.sub(r"^[^/:]+:", "", p) for p in paths]
if not recursive and any(os.path.isdir(p) for p in paths[:-1]):
    sys.stderr.write("shim: not a regular file\n")
    sys.exit(1)
sys.exit(subprocess.run(["cp", *(["-r"] if recursive else []), *paths]).returncode)
'''

_SBATCH_SHIM = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys, time
D = os.environ["SHIM_SLURM_DIR"]


def record(jid, state, code, name=None):
    path = os.path.join(D, f"state.{jid}.json")
    old = json.load(open(path)) if os.path.exists(path) else {}
    old.update(state=state, code=code, **({"name": name} if name else {}))
    with open(path + ".tmp", "w") as f:
        json.dump(old, f)
    os.replace(path + ".tmp", path)


if sys.argv[1:2] == ["--shim-run"]:
    jid, script, out, err = sys.argv[2:6]
    time.sleep(float(os.environ.get("SHIM_SBATCH_QUEUE") or 0))
    if os.environ.get("SHIM_SBATCH_HOLD"):
        sys.exit(0)
    record(jid, "RUNNING", "0:0")
    env = dict(os.environ, SLURM_JOB_ID=jid)
    with open(out, "w") as o, open(err, "w") as e:
        rc = subprocess.run(["sh", script], stdin=subprocess.DEVNULL, stdout=o, stderr=e,
                            env=env).returncode
    code = f"0:{-rc}" if rc < 0 else f"{rc}:0"
    state = "COMPLETED" if rc == 0 else "FAILED"
    if os.environ.get("SHIM_SBATCH_END"):
        state, code = os.environ["SHIM_SBATCH_END"].split()
    if os.environ.get("SHIM_SBATCH_SUB"):
        pattern, repl = json.loads(os.environ["SHIM_SBATCH_SUB"])
        text = open(out).read()
        open(out, "w").write(re.sub(pattern, repl, text, flags=re.M))
    record(jid, "COMPLETING", code)
    time.sleep(0.05)
    record(jid, state, code)
    sys.exit(0)

with open(os.environ["SHIM_LOG"], "a") as f:
    f.write(json.dumps(["sbatch", *sys.argv[1:]]) + "\n")
if os.environ.get("SHIM_SBATCH_FAIL"):
    sys.stderr.write("sbatch: error: Batch job submission failed: Invalid account\n")
    sys.exit(1)
opts = dict(a.split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
script = sys.stdin.read()
counter = os.path.join(D, "next_id")
jid = str(int(open(counter).read()) if os.path.exists(counter) else 4242)
open(counter, "w").write(str(int(jid) + 1))
spool = os.path.join(D, f"job{jid}")
os.makedirs(spool)
kept = os.path.join(spool, "slurm_script")
with open(kept, "w") as f:
    f.write(script)
os.chmod(kept, 0o700)
record(jid, "PENDING", "0:0", name=opts.get("--job-name", "sbatch"))
run = subprocess.Popen([sys.executable, __file__, "--shim-run", jid, kept, opts["--output"],
                        opts["--error"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, start_new_session=True)
open(os.path.join(D, f"pid.{jid}"), "w").write(str(run.pid))
sys.stdout.write(os.environ.get("SHIM_SBATCH_PRINT", "{id}\n").replace("{id}", jid))
'''

_SCONTROL_SHIM = r'''#!/usr/bin/env python3
import json, os, sys
D = os.environ["SHIM_SLURM_DIR"]
with open(os.environ["SHIM_LOG"], "a") as f:
    f.write(json.dumps(["scontrol", *sys.argv[1:]]) + "\n")
assert sys.argv[1:4] == ["show", "job", "-o"], sys.argv
counter = os.path.join(D, "scontrol_calls")
calls = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, "w").write(str(calls + 1))
if calls < int(os.environ.get("SHIM_SCONTROL_NO_ANSWER") or 0):
    sys.stderr.write("slurm_load_jobs error: Socket timed out on send/recv operation\n")
    sys.exit(1)
jid = sys.argv[4]
path = os.path.join(D, f"state.{jid}.json")
if os.environ.get("SHIM_SCONTROL_FORGET") or not os.path.exists(path):
    sys.stderr.write("slurm_load_jobs error: Invalid job id specified\n")
    sys.exit(1)
rec = json.load(open(path))
print(f"JobId={jid} JobName={rec['name']} UserId=user(1000) GroupId=group(1000) "
      f"JobState={rec['state']} Reason=None Requeue=0 Restarts=0 BatchFlag=1 Reboot=0 "
      f"ExitCode={rec['code']} RunTime=00:00:01 TimeLimit=00:05:00")
'''

#: A shipped runner: records its argv and cwd, writes an output file, prints to both streams, and
#: exits with `$RUNNER_RC` (0 when unset).
_RUNNER = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": os.environ.get("KNOB")},
              open("argv.json", "w"))
    print("runner stdout")
    print("runner stderr", file=sys.stderr)
    sys.exit(int(os.environ.get("RUNNER_RC") or 0))
''')


def _reap_shim_jobs(root: str) -> None:
    """Stop the background "jobs" the `sbatch` shim started under `root` before the tree is
    removed. A row that is refused before its job ends (an unknown id, a bound) otherwise leaves
    the job writing `ctl/` while `TemporaryDirectory.cleanup` removes it, which failed one row in
    `tearDown` under `-n 24` ("Directory not empty: 'ctl'"). Each job starts a session of its
    own; every process of that session is killed — by session and not by process group, because
    the job's commands run under `timeout`, which puts itself in a group of its own (round 4,
    measured) — and the kill is waited for (bounded), because it lands asynchronously."""
    import signal
    import time

    def members(sid: int) -> list[int]:
        found = []
        for stat_path in Path("/proc").glob("[0-9]*/stat"):
            try:
                fields = stat_path.read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            # After the command name: state, ppid, pgrp, session.
            if int(fields[3]) == sid:
                found.append(int(stat_path.parent.name))
        return found

    for pid_file in Path(root).rglob("pid.*"):
        try:
            sid = int(pid_file.read_text())
        except ValueError:
            continue
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            alive = members(sid)
            if not alive:
                break
            for pid in alive:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.01)


class _Harness:
    """A temporary tree with the shims on `PATH`, a remote `workdir`, and a runner to ship."""

    def __init__(self, tmp: str) -> None:
        self.root = Path(tmp)
        self.shims = self.root / "shims"
        self.shims.mkdir()
        for name, body in (("ssh", _SSH_SHIM), ("scp", _SCP_SHIM), ("sbatch", _SBATCH_SHIM),
                           ("scontrol", _SCONTROL_SHIM)):
            p = self.shims / name
            p.write_text(body)
            p.chmod(p.stat().st_mode | stat.S_IXUSR)
        self.workdir = self.root / "remote" / "jobs"
        self.workdir.mkdir(parents=True)
        self.local = self.root / "local"
        self.local.mkdir()
        self.runner = self.local / "runner"
        self.runner.write_text(_RUNNER)
        self.runner.chmod(0o755)
        self.log = self.root / "shim.log"
        self.log.touch()
        self.slurm = self.root / "slurm"
        self.slurm.mkdir()
        self.site = es.Site(site_id="box", executes=("cpu",), host="box",
                            workdir=str(self.workdir), scheduler="none")
        self.job = rx.job_dir(self.site, "orch_1", "arid-1")

    def env(self, **knobs: str) -> mock._patch:
        env = {"PATH": f"{self.shims}{os.pathsep}{os.environ['PATH']}",
               "SHIM_LOG": str(self.log), "SHIM_SLURM_DIR": str(self.slurm)}
        env.update(knobs)
        return mock.patch.dict(os.environ, env)

    def command(self, tag: str, argv: tuple[str, ...], *, cwd: str = "run",
                env: dict[str, str] | None = None, timeout: int = 60,
                tool: str = "run_program") -> rx.CommandSpec:
        return rx.CommandSpec(
            tag=tag, tool_name=tool, argv=argv, cwd=f"{self.job}/{cwd}",
            record_cwd=str(self.local / "cwd" / cwd), env=env or {},
            timeout_sec=timeout, command_log_path=self.local / "logs" / f"{tag}.jsonl",
            capture_limit=120000)

    def request(self, *commands: rx.CommandSpec, **kw) -> rx.JobRequest:
        if not commands:
            commands = (
                self.command("run", (f"{self.job}/bin/runner", "--cases", "c1"),
                             env={"ZED": "1", "KNOB": "a b"}),
                self.command("qc", ("sh", "-c", "echo qc-ran; ls ../run"), cwd="src",
                             tool="run_quality_checks"),
            )
        kw.setdefault("ship", {"bin/runner": self.runner})
        kw.setdefault("dirs", ("run/raw",))
        kw.setdefault("attribution", {"orchestration_id": "orch_1", "agent_run_id": "arid-1"})
        return rx.JobRequest(site=self.site, job_dir=self.job, commands=commands, **kw)

    def run(self, request: rx.JobRequest, **knobs: str) -> rx.JobResult:
        # A batch job is polled; the shims' jobs take a fraction of a second, so the schedule
        # is shortened here (`PollingTests` pins the real one). A `none` site does not poll.
        with self.env(**knobs), mock.patch.object(rx, "POLL_FIRST_SEC", 0.05), \
                mock.patch.object(rx, "POLL_MAX_SEC", 0.2):
            return rx.execute_job(request, local_tmp=self.local / "tmp")

    def slurm_record(self, job_id: str = "4242") -> dict:
        return json.loads((self.slurm / f"state.{job_id}.json").read_text())

    def log_entries(self, tag: str) -> list[dict]:
        p = self.local / "logs" / f"{tag}.jsonl"
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text().splitlines()]

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]


#: What the job script and the shipped runner execute at the site.
_SITE_TOOLS = ("sh", "uname", "hostname", "grep", "sed", "mkdir", "rm", "date", "env", "timeout", "ls",
               "python3", "chmod")


def _bare_path(root: Path, *, without: str, sh: str = "sh") -> Path:
    """A directory to use as the site's PATH: the tools the job needs, less `without`, with
    `sh` being the program named `sh` (a site whose `/bin/sh` is bash: `sh="bash"`)."""
    bare = root / f"path_without_{without}_{sh}"
    bare.mkdir()
    for tool in _SITE_TOOLS:
        found = shutil.which(sh if tool == "sh" else tool)
        if tool != without and found:
            (bare / tool).symlink_to(found)
    if without:
        assert shutil.which(without, path=str(bare)) is None
    return bare


def _local_cpu_model() -> str | None:
    for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip() or None
    return None


class EndToEndTests(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def test_two_commands_run_in_order_and_each_is_logged_where_the_caller_said(self) -> None:
        result = self.h.run(self.h.request())
        run, qc = result.results
        self.assertTrue(run["ok"])
        self.assertEqual(run["return_code"], 0)
        self.assertEqual(run["stdout"], "runner stdout\n")
        self.assertEqual(run["stderr"], "runner stderr\n")
        # The result and the entry record the LOCAL directory the command stands for.
        self.assertEqual(run["cwd"], str(self.h.local / "cwd" / "run"))
        self.assertTrue(qc["ok"])
        self.assertIn("qc-ran", qc["stdout"])
        self.assertIn("argv.json", qc["stdout"], "qc ran after run, beside its output")
        # The collected tree holds what the runner wrote, at the path it wrote it.
        recorded = json.loads((result.collected / "run" / "argv.json").read_text())
        self.assertEqual(recorded["argv"], ["--cases", "c1"])
        self.assertEqual(recorded["cwd"], f"{self.h.job}/run")
        self.assertEqual(recorded["env"], "a b")
        self.assertTrue((result.collected / "run" / "raw").is_dir())
        # The remote job directory is gone, and so is the orchestration's directory above it,
        # which held no other job (the next job makes it again).
        self.assertFalse(Path(self.h.job).exists())
        self.assertFalse(Path(self.h.job).parent.exists())
        self.assertTrue(self.h.workdir.is_dir())
        for tag, res, tool in (("run", run, "run_program"), ("qc", qc, "run_quality_checks")):
            (entry,) = self.h.log_entries(tag)
            self.assertEqual(entry["command_id"], res["command_id"])
            self.assertEqual(res["command_log_path"], str(self.h.local / "logs" / f"{tag}.jsonl"))
            self.assertEqual(entry["tool_name"], tool)
            self.assertEqual(entry["version"], 1)
            self.assertTrue(entry["ok"])
            self.assertEqual(entry["return_code"], 0)
            self.assertEqual(entry["cwd"], res["cwd"])
            self.assertEqual(entry["command"], res["command"])
            self.assertEqual(entry["orchestration_id"], "orch_1")
            self.assertEqual(entry["agent_run_id"], "arid-1")
            self.assertEqual(entry["site"], {
                "site": "box", "host": "box", "scheduler": "none", "job_id": None,
                "remote_cwd": f"{self.h.job}/{'run' if tag == 'run' else 'src'}",
                "remote_command": list(self.h.request().commands[
                    ["run", "qc"].index(tag)].argv)})
            self.assertTrue(entry["started_at_utc"].endswith("Z"))
            self.assertGreaterEqual(entry["elapsed_ms"], 0)
            self.assertEqual(entry["elapsed_ms"] % 1000, 0)
        self.assertEqual(self.h.log_entries("run")[0]["env_override_keys"], ["KNOB", "ZED"])
        self.assertEqual(result.site_record, {
            "site": "box", "host": "box", "scheduler": "none", "job_id": None,
            "remote_dir": self.h.job, "queue_wait_ms": 0})


    def test_the_orchestrations_directory_stays_while_another_job_is_in_it(self) -> None:
        sibling = Path(self.h.job).parent / "arid-other"
        sibling.mkdir(parents=True)
        self.h.run(self.h.request())
        self.assertFalse(Path(self.h.job).exists())
        self.assertTrue(sibling.is_dir())
    def test_every_transport_call_carries_the_options_and_ends_them(self) -> None:
        """No prompt (a prompt hangs a run), a bounded connect, and `--` before the destination
        and the paths, on every ssh and scp call; scp copies directories recursively."""
        self.assertIn("BatchMode=yes", rx.SSH_OPTIONS)
        self.assertIn("ConnectTimeout=30", rx.SSH_OPTIONS)
        self.h.run(self.h.request())
        calls = self.h.calls()
        self.assertEqual([c[0] for c in calls], ["ssh", "scp", "ssh", "scp", "ssh"])
        n = len(rx.SSH_OPTIONS)
        for call in calls:
            args = call[1:]
            with self.subTest(call=call[:3]):
                if call[0] == "ssh":
                    self.assertEqual(args[:n + 1], [*rx.SSH_OPTIONS, "--"])
                    self.assertEqual(args[n + 1], "box")
                else:
                    self.assertEqual(args[:2], ["-q", "-r"])
                    self.assertEqual(args[2:n + 3], [*rx.SSH_OPTIONS, "--"])

    def test_the_entry_names_each_shipped_file_by_its_local_source(self) -> None:
        """What the post-execute gate binds: `command[0]` is the node's own built binary, not
        its copy at the site, which the site record names instead."""
        result = self.h.run(self.h.request())
        (entry,) = self.h.log_entries("run")
        self.assertEqual(entry["command"], [str(self.h.runner), "--cases", "c1"])
        self.assertEqual(entry["executed_command"], f"{self.h.runner} --cases c1")
        self.assertEqual(result.results[0]["command"], entry["command"])
        self.assertEqual(result.results[0]["executed_command"], entry["executed_command"])
        self.assertEqual(entry["site"]["remote_command"],
                         [f"{self.h.job}/bin/runner", "--cases", "c1"])
        # A word that is no shipped file is left as it is.
        (qc_entry,) = self.h.log_entries("qc")
        self.assertEqual(qc_entry["command"], ["sh", "-c", "echo qc-ran; ls ../run"])

    def test_the_entry_has_the_local_servers_shape_plus_site(self) -> None:
        """The local server's entry keys, read by running the server once, plus `site`."""
        server = rx.build_runtime
        with tempfile.TemporaryDirectory() as tmp:
            local = server.tool_run_program({
                "project_dir": tmp, "command": ["true"], "env": {"KNOB": "1"},
                "command_log_path": str(Path(tmp) / "log.jsonl"),
                "orchestration_id": "o", "agent_run_id": "a"})
            local_entry = json.loads((Path(tmp) / "log.jsonl").read_text())
        result = self.h.run(self.h.request())
        (entry,) = self.h.log_entries("run")
        self.assertEqual(set(entry), set(local_entry) | {"site"})
        self.assertEqual(set(result.results[0]) - {"command_log_ref"},
                         set(local) - {"command_log_ref"})

    def test_every_entry_goes_through_the_servers_writer(self) -> None:
        server = rx.build_runtime
        with mock.patch.object(server, "_append_command_log", autospec=True,
                               side_effect=server._append_command_log) as spy:
            self.h.run(self.h.request())
        self.assertEqual([c.args[0] for c in spy.call_args_list],
                         [self.h.local / "logs" / "run.jsonl", self.h.local / "logs" / "qc.jsonl"])

    def test_a_log_under_the_working_directory_gets_a_ref(self) -> None:
        cwd = os.getcwd()
        os.chdir(self.h.local)
        try:
            result = self.h.run(self.h.request())
        finally:
            os.chdir(cwd)
        self.assertEqual(result.results[0]["command_log_ref"], "logs/run.jsonl")

    def test_a_failing_command_stops_the_job_and_is_its_result_not_a_refusal(self) -> None:
        result = self.h.run(self.h.request(), RUNNER_RC="3")
        run, qc = result.results
        self.assertFalse(run["ok"])
        self.assertEqual(run["return_code"], 3)
        self.assertNotIn("error", run)
        self.assertIsNone(qc)
        self.assertEqual(len(self.h.log_entries("run")), 1)
        self.assertEqual(self.h.log_entries("qc"), [])
        self.assertFalse(self.h.log_entries("run")[0]["ok"])

    def test_a_command_the_remote_timeout_ended_is_recorded_as_the_server_records_one(
            self) -> None:
        slow = self.h.command("run", ("python3", "-c", "import time; time.sleep(30)"), timeout=1)
        with mock.patch.object(rx, "KILL_AFTER_SEC", 1):
            result = self.h.run(self.h.request(slow))
        (run,) = result.results
        self.assertFalse(run["ok"])
        self.assertIsNone(run["return_code"])
        self.assertEqual(run["error"], "timeout: exceeded 1 sec")
        (entry,) = self.h.log_entries("run")
        self.assertIsNone(entry["return_code"])
        self.assertEqual(entry["error"], "timeout: exceeded 1 sec")

    def test_a_command_that_ignores_term_is_killed_and_recorded_as_a_timeout(self) -> None:
        stubborn = self.h.command("run", ("python3", "-c", (
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "time.sleep(30)")), timeout=1)
        # The job's local bound (1 + 0.1 + 2 sec) is far below the 30 sec the command would take
        # if nothing KILLed it.
        with mock.patch.object(rx, "KILL_AFTER_SEC", 0.1), \
                mock.patch.object(rx, "TRANSPORT_GRACE_SEC", 2):
            (run,) = self.h.run(self.h.request(stubborn)).results
        self.assertIsNone(run["return_code"])
        self.assertEqual(run["error"], "timeout: exceeded 1 sec")

    def test_a_command_that_exits_124_on_its_own_is_not_a_timeout(self) -> None:
        quick = self.h.command("run", ("sh", "-c", "exit 124"), timeout=60)
        (run,) = self.h.run(self.h.request(quick)).results
        self.assertEqual(run["return_code"], 124)
        self.assertNotIn("error", run)

    def test_the_entry_times_are_the_sites_own(self) -> None:
        sub = json.dumps([r"^(spec2science-status run 0) \d+ \d+$", r"\1 1700000000 1700000007"])
        result = self.h.run(self.h.request(), SHIM_SSH_SUB=sub)
        entry = self.h.log_entries("run")[0]
        self.assertEqual(entry["started_at_utc"], "2023-11-14T22:13:20Z")
        self.assertEqual(entry["ended_at_utc"], "2023-11-14T22:13:27Z")
        self.assertEqual(entry["elapsed_ms"], 7000)
        self.assertTrue(result.results[0]["ok"])

    def test_a_long_command_that_succeeded_is_not_a_timeout(self) -> None:
        """Only a 124 or 137 is read as a timeout, however long the command took."""
        cmd = self.h.command("run", ("true",), timeout=5)
        sub = json.dumps([r"^(spec2science-status run 0) \d+ \d+$", r"\1 1700000000 1700000100"])
        (run,) = self.h.run(self.h.request(cmd), SHIM_SSH_SUB=sub).results
        self.assertEqual(run["return_code"], 0)
        self.assertNotIn("error", run)

    def test_output_is_trimmed_to_the_capture_limit_as_the_server_trims_it(self) -> None:
        cmd = rx.CommandSpec(
            tag="run", tool_name="run_program",
            argv=("python3", "-c", "print('x' * 5000)"), cwd=f"{self.h.job}/run", record_cwd="/local/run", env={},
            timeout_sec=60, command_log_path=self.h.local / "logs" / "run.jsonl",
            capture_limit=1000)
        (run,) = self.h.run(self.h.request(cmd)).results
        self.assertEqual(run["stdout"], rx.build_runtime._trim("x" * 5000 + "\n", 1000))
        self.assertLess(len(run["stdout"]), 1100)

    def test_argv_and_env_survive_quoting(self) -> None:
        odd = ("c 1", "it's", "$HOME", "a;b", "`x`", "*")
        cmd = self.h.command("run", (f"{self.h.job}/bin/runner", *odd), env={"KNOB": "x=y z"})
        result = self.h.run(self.h.request(cmd))
        recorded = json.loads((result.collected / "run" / "argv.json").read_text())
        self.assertEqual(recorded["argv"], list(odd))
        self.assertEqual(recorded["env"], "x=y z")

    def test_the_shipped_file_keeps_its_mode(self) -> None:
        result = self.h.run(self.h.request())
        self.assertTrue(os.access(result.collected / "bin" / "runner", os.X_OK))

    def test_the_platform_record_comes_from_the_site(self) -> None:
        result = self.h.run(self.h.request())
        self.assertEqual(result.platform["machine"], os.uname().machine)
        self.assertEqual(result.platform["node"], os.uname().nodename)
        self.assertIsNone(result.platform["gpu"])
        self.assertEqual(set(result.platform), {"machine", "node", "cpu_model", "gpu"})

    def test_a_site_without_one_platform_tool_loses_that_fact_only(self) -> None:
        bare = _bare_path(self.h.root, without="hostname")
        result = self.h.run(self.h.request(), SHIM_SSH_PATH=str(bare))
        self.assertEqual(result.platform["machine"], os.uname().machine)
        self.assertIsNone(result.platform["node"])
        self.assertEqual(result.platform["cpu_model"], _local_cpu_model())

    def test_a_login_banner_without_a_newline_is_not_read(self) -> None:
        result = self.h.run(self.h.request(), SHIM_SSH_SUB=json.dumps([r"\A", "Last login: x"]))
        self.assertTrue(result.results[0]["ok"])
        self.assertEqual(result.platform["machine"], os.uname().machine)

    def test_a_platform_value_is_recorded_without_surrounding_space(self) -> None:
        result = self.h.run(self.h.request(platform_probe=("echo", "  Dev X  ")))
        self.assertEqual(result.platform["gpu"], "Dev X")

    def test_a_probe_answer_is_recorded_as_printed(self) -> None:
        """A backslash sequence in a device name is not interpreted (`echo` under dash would)."""
        result = self.h.run(self.h.request(platform_probe=("printf", "%s\n", "Dev\\c X")))
        self.assertEqual(result.platform["gpu"], "Dev\\c X")

    def test_a_probe_that_hangs_answers_none_within_its_bound(self) -> None:
        hang = ("python3", "-c", "import time; time.sleep(60)")
        with mock.patch.object(rx, "PROBE_TIMEOUT_SEC", 0.2), \
                mock.patch.object(rx, "TRANSPORT_GRACE_SEC", 20):
            cmd = self.h.command("run", ("true",), timeout=1)
            result = self.h.run(self.h.request(cmd, platform_probe=hang))
        self.assertIsNone(result.platform["gpu"])

    def test_attribution_records_the_two_ids_and_nothing_else(self) -> None:
        """As the server's `_attribution` does: an attribution key cannot overwrite a field."""
        request = self.h.request(attribution={"orchestration_id": "o", "agent_run_id": "a",
                                              "ok": True, "return_code": 0})
        self.h.run(request, RUNNER_RC="3")
        (entry,) = self.h.log_entries("run")
        self.assertEqual((entry["ok"], entry["return_code"]), (False, 3))
        self.assertEqual((entry["orchestration_id"], entry["agent_run_id"]), ("o", "a"))

    def test_a_probe_answers_the_device_and_a_failing_probe_answers_none(self) -> None:
        # Only the first line is the device: a later one is never read as a platform line.
        probe = ("sh", "-c", "echo 'Device X, 1.0'; echo 'spec2science-platform gpu second'")
        result = self.h.run(self.h.request(platform_probe=probe))
        self.assertEqual(result.platform["gpu"], "Device X, 1.0")
        h2 = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
        result = h2.run(h2.request(platform_probe=("sh", "-c", "echo partial; exit 9")))
        self.assertIsNone(result.platform["gpu"])


class RefusalTests(unittest.TestCase):
    """Every refusal raises before a log entry is written."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def _refused(self, pattern: str, request: rx.JobRequest | None = None,
                 **knobs: str):
        with self.assertRaisesRegex(rx.RemoteExecutionError, pattern) as ctx:
            self.h.run(request or self.h.request(), **knobs)
        self.assertEqual(self.h.log_entries("run"), [])
        self.assertEqual(self.h.log_entries("qc"), [])
        return ctx

    def test_an_existing_job_directory_is_a_stale_job_and_is_refused(self) -> None:
        Path(self.h.job).mkdir(parents=True)
        (Path(self.h.job) / "stale").write_text("old")
        self._refused(f"create the job directory: ssh exited 1 .*a stale job directory exists: "
                      f"{self.h.job}")
        self.assertEqual((Path(self.h.job) / "stale").read_text(), "old")

    def test_a_lost_status_is_refused_not_read_as_zero(self) -> None:
        for tag in ("run", "qc"):
            with self.subTest(tag=tag):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                with self.assertRaisesRegex(rx.RemoteExecutionError,
                                            f"'{tag}': no status line"):
                    h.run(h.request(),
                          SHIM_SSH_SUB=json.dumps([rf"^spec2science-status {tag} .*$", ""]))
                self.assertEqual(h.log_entries("run"), [])
                # Refused in step 5, before the removal: the message's "left" is true.
                self.assertTrue(Path(h.job).is_dir())

    def test_a_command_that_ended_before_it_started_is_refused(self) -> None:
        self._refused("ended before it started", SHIM_SSH_SUB=json.dumps(
            [r"^(spec2science-status run 0) \d+ \d+$", r"\1 1700000009 1700000000"]))

    def test_a_status_line_that_does_not_parse_is_refused(self) -> None:
        for bad in ("x", "0x", "", "0 1"):
            with self.subTest(bad=bad):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                with self.assertRaisesRegex(rx.RemoteExecutionError, "does not parse"):
                    h.run(h.request(), SHIM_SSH_SUB=json.dumps(
                        [r"^(spec2science-status run) 0 (\d+) (\d+)$", rf"\1 {bad} \2 \3"]))

    def test_a_second_status_line_for_a_command_is_refused(self) -> None:
        self._refused("2 status lines", SHIM_SSH_SUB=json.dumps(
            [r"^(spec2science-status run .*)$", r"\1\n\1"]))

    def test_a_status_line_for_no_command_of_the_job_is_refused(self) -> None:
        self._refused("for no command", SHIM_SSH_SUB=json.dumps(
            [r"^(spec2science-status run .*)$", r"\1\nspec2science-status other 0 1 2"]))

    def test_other_lines_on_the_scripts_stdout_are_not_read(self) -> None:
        """What a login shell's startup files print is not a status line."""
        result = self.h.run(self.h.request(), SHIM_SSH_SUB=json.dumps(
            [r"^(spec2science-status run .*)$", r"welcome\n\1\nstatus run 7 1 2"]))
        self.assertTrue(result.results[1]["ok"])

    def test_a_status_for_a_command_that_should_not_have_run_is_refused(self) -> None:
        self._refused("reports a status although an earlier command failed",
                      RUNNER_RC="1", SHIM_SSH_SUB=json.dumps(
                          [r"^(spec2science-status run .*)$", r"\1\nspec2science-status qc 0 1 2"]))

    def test_a_marker_anywhere_but_once_at_a_lines_start_is_refused(self) -> None:
        for repl in (r"X\1", r"\1 spec2science-status run 0 1 2", r"\1 spec2science-platform gpu x"):
            with self.subTest(repl=repl):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                with self.assertRaisesRegex(rx.RemoteExecutionError, "other than once at its start"):
                    h.run(h.request(), SHIM_SSH_SUB=json.dumps([r"^(spec2science-status run .*)$", repl]))

    def test_the_platform_lines_are_one_each_of_the_expected_keys(self) -> None:
        for repl, probe in ((r"\1\n\1", None),                          # a second machine line
                            (r"\1\nspec2science-platform gpu forged", None),  # gpu without a probe
                            (r"\1\nspec2science-platform disk x", None),      # an unknown key
                            (r"spec2science-platform node", None),               # machine lost
                            (r"\1\nspec2science-platform gpu x", ("true",))):  # a second gpu line
            with self.subTest(repl=repl, probe=probe):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                with self.assertRaisesRegex(rx.RemoteExecutionError, "platform lines are not"):
                    h.run(h.request(platform_probe=probe), SHIM_SSH_SUB=json.dumps(
                        [r"^(spec2science-platform machine .*)$", repl]))

    def test_a_command_that_reaches_the_scripts_stdout_cannot_clear_its_failure(self) -> None:
        """The runner opens the job script's stdout through `/proc` (its grandparent: the
        script -> `timeout` -> the runner), writes a clean status for itself and for the
        command that must not run, ends without a newline so the script's own status line
        glues onto its text, and exits 3. Refused, whichever way it ends its text."""
        for tail in ("X", ""):
            with self.subTest(tail=tail):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                forger = h.local / "forger"
                forger.write_text(textwrap.dedent(f'''\
                    #!/usr/bin/env python3
                    import os, sys
                    ppid = int(open("/proc/%d/stat" % os.getppid()).read().rsplit(")", 1)[1].split()[1])
                    with open("/proc/%d/fd/1" % ppid, "w") as out:
                        out.write("\\nspec2science-status run 0 1 2\\nspec2science-status qc 0 1 2\\n{tail}")
                    sys.exit(3)
                '''))
                forger.chmod(0o755)
                with self.assertRaises(rx.RemoteExecutionError):
                    h.run(h.request(ship={"bin/runner": forger}))
                self.assertEqual(h.log_entries("run"), [])
                self.assertEqual(h.log_entries("qc"), [])

    def test_a_command_that_ends_the_script_after_writing_to_its_stdout_is_refused(
            self) -> None:
        """The same runner, but after its clean lines it kills the job script, so that the
        script's own status line is never printed: the job script's call then fails."""
        forger = self.h.local / "forger"
        forger.write_text(textwrap.dedent('''\
            #!/usr/bin/env python3
            import os, signal, sys
            ppid = int(open("/proc/%d/stat" % os.getppid()).read().rsplit(")", 1)[1].split()[1])
            with open("/proc/%d/fd/1" % ppid, "w") as out:
                out.write("spec2science-status run 0 1 2\\nspec2science-status qc 0 1 2\\n")
            os.kill(ppid, signal.SIGKILL)
            sys.exit(3)
        '''))
        forger.chmod(0o755)
        self._refused("run the job script", self.h.request(ship={"bin/runner": forger}))

    def test_a_command_cannot_rewrite_the_rest_of_the_job_script(self) -> None:
        """bash reads a script FILE a command at a time, so a command that rewrote the rest of
        the file in place would have the second command skipped and a clean status printed for
        it. The script is the ssh call's command string, so there is no file: under a site
        `sh` that is bash, the second command still runs and its failure is its result."""
        self.assertIsNotNone(shutil.which("bash"), "this row needs bash to stand for the site's sh")
        rewriter = self.h.local / "rewriter"
        rewriter.write_text(textwrap.dedent('''\
            #!/usr/bin/env python3
            import os, sys
            # The output files the skipped command would have written, so that their absence
            # is not what refuses the job.
            for name in ("qc.stdout", "qc.stderr"):
                open(os.path.join("..", "ctl", name), "w").close()
            # Wherever the script might sit as a file under the job directory (not this file).
            me = os.path.realpath(sys.argv[0])
            paths = [os.path.join(d, f) for d, _, fs in os.walk("..") for f in fs
                     if os.path.realpath(os.path.join(d, f)) != me]
            for path in paths:
                try:
                    text = open(path).read()
                except (OSError, UnicodeDecodeError):
                    continue
                if text.count('if [ "$rc" = 0 ]') >= 2:
                    first = text.index('if [ "$rc" = 0 ]')
                    i = text.index('if [ "$rc" = 0 ]', first + 1)
                    new = 'echo "spec2science-status qc 0 1 1"; exit 0\\n'
                    with open(path, "r+") as f:
                        f.seek(i)
                        f.write(new.ljust(len(text) - i))
        '''))
        rewriter.chmod(0o755)
        qc = self.h.command("qc", ("sh", "-c", "exit 1"), cwd="src", tool="run_quality_checks")
        run = self.h.command("run", (f"{self.h.job}/bin/runner",))
        bash_site = _bare_path(self.h.root, without="", sh="bash")
        result = self.h.run(self.h.request(run, qc, ship={"bin/runner": rewriter}),
                            SHIM_SSH_PATH=str(bash_site))
        self.assertEqual((result.results[1]["ok"], result.results[1]["return_code"]), (False, 1))

    def test_a_command_that_rewrites_a_shipped_file_is_refused(self) -> None:
        """The runner rewrites the control file the quality check runs next (its test target
        becomes a no-op). The gate reads the unchanged LOCAL file the entry names, so the job is
        refused when the collected copy differs — as it also is for the runner itself."""
        makefile = self.h.local / "Makefile"
        makefile.write_text("test:\n\t@exit 1\n")
        rewriter = self.h.local / "rewriter"
        rewriter.write_text("#!/bin/sh\nprintf 'test:\\n\\t@true\\n' > ../src/Makefile\n")
        rewriter.chmod(0o755)
        qc = self.h.command("qc", ("make", "test"), cwd="src", tool="run_quality_checks")
        run = self.h.command("run", (f"{self.h.job}/bin/runner",))
        self._refused("shipped file src/Makefile changed at the site.*left at the site",
                      self.h.request(run, qc, ship={"bin/runner": rewriter,
                                                    "src/Makefile": makefile}))
        self.assertEqual(makefile.read_text(), "test:\n\t@exit 1\n")

    def test_a_command_cannot_forge_its_own_status(self) -> None:
        """The runner is leaf-authored code with write access to the whole job directory: it
        plants, read-only, the control files a status used to be read from (and the second
        command's output file, so a redirect to it fails), prints status lines on its own
        stdout, and exits 3. Its failure is still its result, and the second command still runs
        only if it would have."""
        forger = self.h.local / "forger"
        forger.write_text(textwrap.dedent('''\
            #!/bin/sh
            for f in run.rc qc.rc qc.t0 qc.t1 run.t0 run.t1 qc.stdout; do
              echo 0 > ../ctl/$f; chmod 444 ../ctl/$f
            done
            echo "spec2science-status run 0 1 2"
            echo "spec2science-status run 0 1 2" >&2
            exit 3
        '''))
        forger.chmod(0o755)
        result = self.h.run(self.h.request(ship={"bin/runner": forger}))
        run, qc = result.results
        self.assertEqual((run["ok"], run["return_code"]), (False, 3))
        self.assertIsNone(qc)
        self.assertEqual(self.h.log_entries("qc"), [])
        self.assertIn("spec2science-status run 0 1 2", run["stdout"])

    def test_a_program_the_site_cannot_find_is_the_hosts_failure(self) -> None:
        missing = self.h.command("run", ("no-such-program-zz",))
        self._refused("run the job script: ssh exited 4.*no-such-program-zz is missing or not executable",
                      self.h.request(missing))

    def test_a_shipped_program_the_site_cannot_execute_is_the_hosts_failure(self) -> None:
        """A workdir on a `noexec` mount, or a file that lost its mode: the local server raises
        for it (`PermissionError`), so it is not the kernel's result here either."""
        plain = self.h.local / "plain"
        plain.write_text(_RUNNER)
        plain.chmod(0o644)
        self._refused("ssh exited 4.*is not an executable file",
                      self.h.request(ship={"bin/runner": plain}))

    def test_a_machine_other_than_the_binarys_is_the_hosts_failure(self) -> None:
        """PR-3 round 1: the machine the shipped binary was built on, when the request names
        it, is asked before anything runs; a request naming none asks nothing."""
        ctx = self._refused("ssh exited 5.*the machine is not zz_arch, which the shipped "
                            "binary was built on", self.h.request(machine="zz_arch"))
        self.assertFalse((Path(self.h.job) / "ctl" / "run.stdout").exists(), ctx.exception)
        h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
        result = h.run(h.request(machine=os.uname().machine))
        self.assertTrue(all(r and r["ok"] for r in result.results), result.results)
        self.assertNotIn("uname -m)\" =", rx.render_job_script(h.request()))

    def test_a_site_without_timeout_is_the_hosts_failure(self) -> None:
        bare = _bare_path(self.h.root, without="timeout")
        self._refused("(?s)ssh exited 3.*timeout is missing", SHIM_SSH_PATH=str(bare))

    def test_a_timeout_that_does_not_take_kill_after_is_the_hosts_failure(self) -> None:
        bare = _bare_path(self.h.root, without="timeout")
        (bare / "timeout").write_text(
            '#!/bin/sh\n[ "$1" = -k ] && { echo "timeout: invalid option -- k" >&2; exit 1; }\n'
            'exec "$@"\n')
        (bare / "timeout").chmod(0o755)
        self._refused("(?s)ssh exited 3.*timeout does not take -k", SHIM_SSH_PATH=str(bare))

    def test_a_program_that_did_not_start_is_the_hosts_failure(self) -> None:
        """126 / 127: a missing interpreter, a missing shared library at the site, a program
        `timeout` could not execute. The stderr tail is in the message (`timeout`'s own line
        names itself; whether it names the program is the implementation's)."""
        loader = "#!/bin/sh\necho 'error while loading shared libraries' >&2\nexit 127\n"
        for body, rc, tail in (("#!/nonexistent/interpreter\n", "12[67]", "timeout: "),
                               (loader, "127", "error while loading shared libraries"),
                               ("#!/bin/sh\nexit 126\n", "126", r"\(empty\)")):
            with self.subTest(body=body):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                prog = h.local / "prog"
                prog.write_text(body)
                prog.chmod(0o755)
                with self.assertRaisesRegex(
                        rx.RemoteExecutionError,
                        rf"(?s)'run' exited {rc}: at a site that is the code of a program.*"
                        rf"its stderr ends: [^(]*{tail}"):
                    h.run(h.request(ship={"bin/runner": prog}))
                self.assertEqual(h.log_entries("run"), [])

    def test_a_directory_the_script_cannot_make_is_the_hosts_failure(self) -> None:
        """A shipped FILE where the job needs a directory: one of `dirs`, or a command's cwd."""
        for dirs in (("run/raw",), ()):
            with self.subTest(dirs=dirs):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                what = "run/raw" if dirs else f"{h.job}/run"
                with self.assertRaisesRegex(rx.RemoteExecutionError,
                                            rf"(?s)ssh exited 3.*cannot make {re.escape(what)}"):
                    h.run(h.request(ship={"bin/runner": h.runner, "run": h.runner}, dirs=dirs))
                self.assertEqual(h.log_entries("run"), [])

    def test_a_connection_failure_is_refused_with_the_stage(self) -> None:
        ctx = self._refused("create the job directory: ssh exited 255", SHIM_SSH_FAIL="mkdir")
        self.assertFalse(Path(self.h.job).exists())
        # Neither a stale directory nor one left behind: none was made.
        self.assertNotIn("stale", str(ctx.exception))
        self.assertNotIn("left at the site", str(ctx.exception))

    def test_a_failure_to_ship_is_refused(self) -> None:
        self._refused("ship the job's files: scp exited 1", SHIM_SCP_FAIL="up")

    def test_a_failure_to_collect_leaves_the_remote_directory_and_names_it(self) -> None:
        ctx = self._refused("collect the job directory", SHIM_SCP_FAIL="down")
        self.assertIn(f"the job directory is left at the site for inspection — remove "
                      f"{self.h.job} when done", str(ctx.exception))
        self.assertTrue((Path(self.h.job) / "run" / "argv.json").is_file())

    def test_a_lost_output_file_is_refused(self) -> None:
        for name in ("run.stdout", "qc.stderr"):
            with self.subTest(name=name):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                with self.assertRaisesRegex(rx.RemoteExecutionError,
                                            f"{name} was not collected.*left at the site"):
                    h.run(h.request(), SHIM_SSH_POST=f"rm {h.job}/ctl/{name}")
                self.assertEqual(h.log_entries("run"), [])

    def test_a_file_that_cannot_be_staged_is_refused(self) -> None:
        self._refused("stage the job's files: bin/runner.*left at the site",
                      self.h.request(ship={"bin/runner": self.h.local / "no-such-file"}))

    def test_a_directory_that_cannot_be_removed_is_refused(self) -> None:
        self._refused("remove the collected job directory", SHIM_SSH_FAIL="rm -rf")

    def test_a_job_that_outlives_its_local_bound_is_refused(self) -> None:
        """Takes about 2 s and stays in the default suite: the bound is the command's
        `timeout_sec`, which the request refuses below 1, plus `TRANSPORT_GRACE_SEC`. A grace
        of 0.5 s made this row fail under load (PR #859, review round 1), so 1 + 1 is the floor."""
        cmd = self.h.command("run", ("true",), timeout=1)
        with mock.patch.object(rx, "TRANSPORT_GRACE_SEC", 1), \
                mock.patch.object(rx, "KILL_AFTER_SEC", 0):
            ctx = self._refused("run the job script: ssh did not finish within 2 sec",
                                self.h.request(cmd), SHIM_SSH_DELAY="6")
        self.assertIn(self.h.job, str(ctx.exception))


class RequestValidationTests(unittest.TestCase):
    """A malformed request is refused before any transport call."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def _invalid(self, pattern: str, request: rx.JobRequest) -> None:
        with self.assertRaisesRegex(ValueError, pattern):
            self.h.run(request)
        self.assertEqual(self.h.calls(), [])

    def test_a_machine_that_is_not_a_plain_name_is_refused_before_transport(self) -> None:
        for machine in ("", "x86 64", "$(id)", "-x"):
            with self.subTest(machine=machine):
                self._invalid("is not a plain name", self.h.request(machine=machine))

    def test_a_malformed_build_shape_is_refused_before_transport(self) -> None:
        """Issue #333's three fields: a program looked up from the login directory, not the
        command's; an empty probe; an empty recorded argv."""
        run = self.h.command("run", ("true",))
        for kw, pattern in (
                ({"required_programs": ("bin/cc",)}, "required program 'bin/cc' is a relative"),
                ({"required_programs": ("",)}, "is not a program name"),
                ({"toolchain_probe": ()}, "toolchain_probe must be a non-empty argv tuple"),
                ({"toolchain_probe": ["cc", "--version"]}, "must be a non-empty argv tuple"),
                ({"toolchain_probe": ("cc", Path("x"))}, "must be an argv of strings"),
                ({"required_programs": "gfortran"}, "must be a tuple of program names"),
                ({"toolchain_probe": ("./cc", "--version")}, "toolchain probe program"),
        ):
            with self.subTest(kw=kw):
                self._invalid(pattern, self.h.request(run, **kw))
        for bad in ((), "make", ["make"]):
            with self.subTest(record_argv=bad):
                self._invalid("record_argv must be a non-empty argv tuple", self.h.request(
                    dataclasses.replace(run, record_argv=bad)))

    def test_an_env_name_that_is_not_a_variable_name_is_refused(self) -> None:
        self._invalid("not a variable name",
                      self.h.request(self.h.command("run", ("true",), env={"A-B": "1"})))

    def test_a_site_this_executor_does_not_run(self) -> None:
        batch = es.Site(site_id="c", executes=("cpu",), host="c", workdir=str(self.h.workdir),
                        scheduler="zz_batch")
        self._invalid("implements 'job_submit' for scheduler", rx.JobRequest(
            site=batch, job_dir=self.h.job, ship={}, commands=(self.h.command("r", ("true",)),)))
        local = es.Site(site_id="local", executes=("cpu",))
        self._invalid("not a remote site", rx.JobRequest(
            site=local, job_dir=self.h.job, ship={}, commands=(self.h.command("r", ("true",)),)))

    def test_paths_stay_inside_the_job_directory(self) -> None:
        ok = self.h.command("run", ("true",))
        for kw, pattern in (
                ({"ship": {"ctl/job.sh": self.h.runner}}, "control directory"),
                ({"ship": {"../x": self.h.runner}}, "plain elements"),
                ({"ship": {"/abs": self.h.runner}}, "plain elements"),
                ({"dirs": ("a/../../b",)}, "plain elements"),
                ({"dirs": ("-rf",)}, "plain elements")):
            with self.subTest(kw=kw):
                self._invalid(pattern, self.h.request(ok, **kw))
        ctl_cwd = rx.CommandSpec(tag="run", tool_name="run_program", argv=("true",),
                                 cwd=f"{self.h.job}/ctl/x", record_cwd="/local/run", env={}, timeout_sec=1,
                                 command_log_path=self.h.local / "l", capture_limit=1000)
        self._invalid("control directory", self.h.request(ctl_cwd))
        for cwd in ("/tmp", f"{self.h.job}/../x", f"{self.h.job}x", f"{self.h.job}//a"):
            with self.subTest(cwd=cwd):
                bad = rx.CommandSpec(tag="run", tool_name="run_program", argv=("true",),
                                     cwd=cwd, record_cwd="/local/run", env={}, timeout_sec=1,
                                     command_log_path=self.h.local / "l", capture_limit=1000)
                self._invalid("is not under", self.h.request(bad))
        elsewhere = rx.CommandSpec(tag="run", tool_name="run_program", argv=("true",),
                                   cwd="/elsewhere/x/run", record_cwd="/local/run", env={}, timeout_sec=1,
                                   command_log_path=self.h.local / "l", capture_limit=1000)
        self._invalid("job_dir '/elsewhere/x' is not under", rx.JobRequest(
            site=self.h.site, job_dir="/elsewhere/x", ship={}, commands=(elsewhere,)))
        self._invalid("workdir itself", rx.JobRequest(
            site=self.h.site, job_dir=str(self.h.workdir), ship={}, commands=(ok,)))

    def test_commands_are_well_formed(self) -> None:
        for kw, pattern in (({"tag": "Run"}, "lowercase token"),
                            ({"argv": ()}, "empty argv"),
                            ({"argv": ("bin/runner",)}, "relative path"),
                            ({"argv": ("./runner",)}, "relative path"),
                            ({"record_cwd": "local/run"}, "not an absolute local path"),
                            ({"timeout_sec": 0}, "timeout_sec"),
                            ({"timeout_sec": True}, "timeout_sec")):
            with self.subTest(kw=kw):
                base = {"tag": "run", "tool_name": "run_program", "argv": ("true",),
                        "cwd": f"{self.h.job}/run", "record_cwd": "/local/run", "env": {},
                        "timeout_sec": 1,
                        "command_log_path": self.h.local / "l", "capture_limit": 1000}
                base.update(kw)
                self._invalid(pattern, self.h.request(rx.CommandSpec(**base)))
        dup = self.h.command("run", ("true",))
        self._invalid("repeat", self.h.request(dup, dup))
        self._invalid("at least one", rx.JobRequest(site=self.h.site, job_dir=self.h.job,
                                                    ship={}, commands=()))

    def test_a_used_local_directory_is_refused(self) -> None:
        (self.h.local / "tmp" / "collected").mkdir(parents=True)
        self._invalid("already exists", self.h.request())

    def test_job_dir_takes_single_elements(self) -> None:
        self.assertEqual(rx.job_dir(self.h.site, "o", "a"), f"{self.h.workdir}/o/a")
        for orch, arid in (("o/x", "a"), ("o", ".."), ("o", "-a"), ("", "a")):
            with self.subTest(orch=orch, arid=arid):
                self.assertRaises(ValueError, rx.job_dir, self.h.site, orch, arid)
        with self.assertRaisesRegex(ValueError, "not a remote site"):
            rx.job_dir(es.Site(site_id="local", executes=("cpu",)), "o", "a")


def _slurm_programs() -> tuple[str, ...]:
    from tools.backends import registry
    return tuple(registry.capability_module("scheduler", "slurm", "job_submit").REMOTE_EXECUTABLES)


class SchedulerTests(unittest.TestCase):
    """A `slurm` site: the same job, submitted with the backend's command, polled, collected."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = self._slurm(_Harness(self._tmp.name))

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    @staticmethod
    def _slurm(h: _Harness, **kw) -> _Harness:
        kw.setdefault("scheduler_directives", ("--partition=debug", "-p other", "--time=1"))
        kw.setdefault("queue_timeout_sec", 77)
        h.site = dataclasses.replace(h.site, scheduler="slurm", **kw)
        return h

    def _refused(self, pattern: str, request: rx.JobRequest | None = None,
                 **knobs: str) -> rx.RemoteExecutionError:
        with self.assertRaisesRegex(rx.RemoteExecutionError, pattern) as ctx:
            self.h.run(request or self.h.request(), **knobs)
        self.assertEqual(self.h.log_entries("run"), [])
        self.assertEqual(self.h.log_entries("qc"), [])
        return ctx.exception

    def test_the_compute_nodes_programs_are_asked_in_the_job(self) -> None:
        """The launch probe asks the login; under a scheduler the job script's own check is what
        asks the node the build runs on for its compiler (issue #333), so it must run in the job
        and be refused there, before any command: the script exits 4, which the scheduler's
        record states, and the refusal quotes the script's stderr."""
        self._refused("(?s)did not run to its own exit.*job.err ends: job script: zz-no-compiler "
                      "is missing", self.h.request(required_programs=("zz-no-compiler",)))
        self.assertEqual(self.h.slurm_record()["code"], "4:0")
        self.assertFalse((Path(self.h.job) / rx.CONTROL_DIR / "run.stdout").exists())

    def test_the_job_is_submitted_once_and_its_id_recorded(self) -> None:
        result = self.h.run(self.h.request())
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertEqual(result.site_record["scheduler"], "slurm")
        self.assertEqual(result.site_record["job_id"], "4242")
        for tag in ("run", "qc"):
            (entry,) = self.h.log_entries(tag)
            self.assertEqual(entry["site"]["job_id"], "4242")
            self.assertEqual(entry["site"]["scheduler"], "slurm")
        # One sbatch call, inside the submit's ssh call: the time limit first, the directives
        # split into words (the last `--time` wins), and the options no directive may change —
        # the name, the two files and the option that forbids a second run — last.
        (sbatch,) = [c for c in self.h.calls() if c[0] == "sbatch"]
        wall = sum(c.timeout_sec + rx.KILL_AFTER_SEC for c in self.h.request().commands) \
            + rx.TRANSPORT_GRACE_SEC
        ctl = f"{self.h.job}/{rx.CONTROL_DIR}"
        self.assertEqual(sbatch[1:], ["--parsable", f"--time={-(-wall // 60)}",
                                      "--partition=debug", "-p", "other", "--time=1",
                                      "--job-name=spec2science-arid-1", f"--output={ctl}/job.out",
                                      f"--error={ctl}/job.err", "--no-requeue"])
        kinds = [c[0] for c in self.h.calls()]
        self.assertEqual(kinds[:4], ["ssh", "scp", "ssh", "sbatch"])
        self.assertEqual(kinds[-2:], ["scp", "ssh"])
        # Every call between the submission and the collection is a poll.
        self.assertTrue(set(kinds[4:-2]) <= {"ssh", "scontrol"} and "scontrol" in kinds[4:-2])
        self.assertFalse(Path(self.h.job).exists())

    def test_a_directive_reaches_the_scheduler_as_written(self) -> None:
        """The loader admits a directive's shell-active characters (a scheduler's own syntax),
        because each word reaches the site's shell quoted: sbatch receives it byte for byte, and
        nothing in it runs."""
        planted = self.h.root / "ran"
        directives = ("--constraint=a|b", "--nodelist=n[01-02]",
                      f"--comment=$(touch${{IFS}}{planted})", f"--x=';touch${{IFS}}{planted};'&")
        h = self._slurm(self.h, scheduler_directives=directives)
        h.run(h.request())
        (sbatch,) = [c for c in h.calls() if c[0] == "sbatch"]
        self.assertEqual(tuple(sbatch[3:7]), directives)
        self.assertFalse(planted.exists())

    def test_the_time_limit_and_the_waits_bounds(self) -> None:
        """The time limit covers the device probe; the wait is bounded by the site's
        `queue_timeout_sec` (its default here) while queued, and by the time limit plus the
        transport's grace once running."""
        h = self._slurm(_Harness(tempfile.mkdtemp(dir=self._tmp.name)), queue_timeout_sec=None)
        request = h.request(platform_probe=("true",))
        with mock.patch.object(rx, "wait_job", wraps=rx.wait_job) as wait:
            h.run(request)
        (sbatch,) = [c for c in h.calls() if c[0] == "sbatch"]
        wall = sum(c.timeout_sec + rx.KILL_AFTER_SEC for c in request.commands) \
            + rx.TRANSPORT_GRACE_SEC + rx.PROBE_TIMEOUT_SEC
        self.assertIn(f"--time={-(-wall // 60)}", sbatch)
        self.assertEqual(wait.call_args.kwargs, {
            "queue_bound_sec": rx.QUEUE_TIMEOUT_DEFAULT_SEC,
            "run_bound_sec": wall + rx.TRANSPORT_GRACE_SEC})
        self.assertEqual(rx.job_bounds(self.h.request())[0], 77)

    def test_the_queue_wait_is_the_time_between_submission_and_start(self) -> None:
        """The submission is moved 100 sec earlier rather than the job held in the queue."""
        real = rx.submit_job

        def earlier(*a, **k):
            handle = real(*a, **k)
            return dataclasses.replace(handle, submitted_epoch=handle.submitted_epoch - 100)

        with mock.patch.object(rx, "submit_job", side_effect=earlier):
            result = self.h.run(self.h.request())
        wait = result.site_record["queue_wait_ms"]
        # Whole seconds (both ends are the site's epoch seconds), and the wait, not an epoch.
        self.assertEqual(wait % 1000, 0)
        self.assertTrue(100_000 <= wait <= 105_000, wait)

    def test_the_start_line_is_printed_before_anything_the_job_runs(self) -> None:
        """Printed after a setup line, the device probe (up to `PROBE_TIMEOUT_SEC`) or a command,
        the "start" would count that time as queue wait. A `none` site's job prints none."""
        h = self._slurm(self.h, setup=("true",))
        script = rx.render_job_script(h.request(platform_probe=("true",)))
        start = script.index(f"{rx.START_MARKER} ")
        for later in ("command eval", f"timeout -k 5 {rx.PROBE_TIMEOUT_SEC} true",
                      "t0=$(date +%s)", f"{rx.STATUS_MARKER} "):
            self.assertLess(start, script.index(later), later)
        none = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
        self.assertNotIn(rx.START_MARKER, rx.render_job_script(none.request()))

    def test_a_start_before_the_submission_is_recorded_as_no_wait(self) -> None:
        """The two times are read on two machines; a job machine whose clock is behind the
        login's gives a negative difference, recorded as 0 rather than refused."""
        real = rx.submit_job

        def late(*a, **k):
            return dataclasses.replace(real(*a, **k), submitted_epoch=4_000_000_000)

        with mock.patch.object(rx, "submit_job", side_effect=late):
            result = self.h.run(self.h.request())
        self.assertEqual(result.site_record["queue_wait_ms"], 0)
        self.assertTrue(all(r["ok"] for r in result.results))

    def test_a_job_not_started_within_the_bound_is_refused_and_left_queued(self) -> None:
        h = self._slurm(self.h, queue_timeout_sec=1)
        with self.assertRaisesRegex(rx.RemoteExecutionError,
                                    r"job 4242 was not seen running within 1 sec "
                                    r"\(queue_timeout_sec\); the last answered poll read it as "
                                    r"queued, \d+ sec into the wait; it is left as it is.*left at "
                                    "the site"):
            h.run(h.request(), SHIM_SBATCH_HOLD="1")
        self.assertEqual(h.slurm_record()["state"], "PENDING")
        self.assertTrue(Path(h.job).is_dir())

    def test_a_job_the_scheduler_killed_is_refused_although_every_status_is_in_the_file(
            self) -> None:
        err = self._refused("did not run to its own exit with 0 or 1",
                            SHIM_SBATCH_END="TIMEOUT 0:15")
        self.assertIn("left at the site", str(err))
        out = (Path(self.h.job) / rx.CONTROL_DIR / "job.out").read_text()
        self.assertIn(f"{rx.STATUS_MARKER} run 0 ", out)
        self.assertIn(f"{rx.STATUS_MARKER} qc 0 ", out)

    def test_a_submission_the_scheduler_refuses_is_refused_and_the_directory_left(
            self) -> None:
        err = self._refused("submit the job: ssh exited 1 .*Batch job submission failed",
                            SHIM_SBATCH_FAIL="1")
        self.assertIn("left at the site", str(err))
        self.assertTrue(Path(self.h.job).is_dir())
        self.assertNotIn("scontrol", [c[0] for c in self.h.calls()])

    def test_a_submission_whose_answer_names_no_job_id_is_refused(self) -> None:
        for printed in ("", "\n", "sbatch: warning: x\n{id}\n", "-1\n", "a b\n"):
            with self.subTest(printed=printed):
                h = self._slurm(_Harness(tempfile.mkdtemp(dir=self._tmp.name)))
                with self.assertRaisesRegex(rx.RemoteExecutionError,
                                            "answer names no job id.*left at the site"):
                    h.run(h.request(), SHIM_SBATCH_PRINT=printed)
                self.assertEqual([c[0] for c in h.calls()].count("scontrol"), 0)

    def test_a_submission_without_the_logins_time_is_polled_and_collected(self) -> None:
        """`date` prints nothing at the login: the time feeds `queue_wait_ms` alone, so the
        job is polled and collected as any other, and its wait is recorded as 0 (as a missing
        start line is). Refusing it would leave a submitted job unpolled for a record no verdict
        reads (issue #696 review 3, finding 3)."""
        tools = self.h.root / "no-date"
        tools.mkdir()
        # The first `date` is the login's; the job's own (its start and status lines) read the
        # real one, so only the submission's time is missing.
        once = tools / "printed"
        _script(tools / "date", f"[ -e {once} ] && exec {shutil.which('date')} \"$@\"\n"
                                f": > {once}\n")
        result = self.h.run(self.h.request(),
                            SHIM_SSH_PATH=f"{tools}{os.pathsep}{self.h.shims}{os.pathsep}"
                                          f"{os.environ['PATH']}")
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertEqual(result.site_record["queue_wait_ms"], 0)
        self.assertIn("scontrol", [c[0] for c in self.h.calls()])

    def test_the_start_line_is_read_for_the_record_alone(self) -> None:
        """Issue #696 §6.12: the start line gives `queue_wait_ms`, which no verdict reads, so a
        second, a lost or a malformed one is not a refusal: the first in its shape is read, and
        none is a wait of 0. A marker glued to more letters is still refused (it is no start
        line and no status line)."""
        m = rx.START_MARKER
        for text, started in ((f"{m} 7\n{m} 9\n", 7),       # a second one: the first is read
                              ("", None),                      # lost
                              (f"{m} soon\n", None),           # not an epoch
                              (f"{m} 7 2\n", None)):           # a third word
            with self.subTest(text=text):
                self.assertEqual(rx._started(rx._job_lines(text, "r")[2]), started)
        with self.assertRaisesRegex(rx.RemoteExecutionError, "does not parse"):
            rx._job_lines(f"{m} 7\n{m}x 8\n", "r")
        # End to end, a lost start line is a wait of 0 (not one from the epoch's start).
        real = rx.submit_job

        def at_zero(*a, **k):
            return dataclasses.replace(real(*a, **k), submitted_epoch=0)

        h = self._slurm(_Harness(tempfile.mkdtemp(dir=self._tmp.name)))
        with mock.patch.object(rx, "submit_job", side_effect=at_zero):
            result = h.run(h.request(), SHIM_SBATCH_SUB=json.dumps([rf"^({m} .*)$", ""]))
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertEqual(result.site_record["queue_wait_ms"], 0)

    def test_the_launch_probe_asks_for_the_schedulers_programs(self) -> None:
        from tools.host_prerequisites import required_site_executables
        programs = _slurm_programs()
        self.assertTrue(programs)
        self.assertEqual(rx.scheduler_executables("slurm"), programs)
        self.assertEqual(rx.scheduler_executables("none"), ())
        selection = {"build_system": "make", "parallel": "openmp", "build_compiler": "zz-fc"}
        # A confining site's sandbox is on the compute node too (issue #921).
        self.assertNotIn("bwrap", required_site_executables(selection, scheduler="slurm",
                                                            confines=True))
        self.assertEqual(required_site_executables(selection, scheduler="slurm"),
                         ("timeout", "make", *programs))
        self.assertEqual(required_site_executables(selection, scheduler="none"),
                         ("timeout", "make", "zz-fc"))

    def test_the_build_compiler_is_asked_where_the_job_builds(self) -> None:
        """Issue #333: the Build phase runs at the site, so a site that runs the job on the
        login the probe reaches is asked for the build compiler, whatever phase the run stops
        at; a batch site's login is not — the build job asks the compute node
        (`required_programs`), as the trace programs are asked (issue #307). What the binary
        runs under is asked only of a run that reaches Validate."""
        from tools.backends import registry
        from tools.host_prerequisites import required_site_executables
        trace = registry.capability_module("parallel", "cuda", "device_trace").EXECUTABLES
        selection = {"build_system": "make", "parallel": "cuda", "build_compiler": "zz-cc"}
        for reaches_validate in (True, False):
            with self.subTest(reaches_validate=reaches_validate):
                self.assertEqual(
                    required_site_executables(selection, scheduler="none",
                                              reaches_validate=reaches_validate),
                    ("timeout", "make", "zz-cc", *(trace if reaches_validate else ())))
                self.assertEqual(
                    required_site_executables(selection, scheduler="slurm",
                                              reaches_validate=reaches_validate),
                    ("timeout", "make", *_slurm_programs()))

    def test_the_launch_probe_asks_for_what_the_binary_runs_under(self) -> None:
        """A parallel backend that declares `device_trace` (issue #307) adds its trace's
        programs after the build system — at a site that runs the job on the login the probe
        reaches. A batch scheduler runs the binary on another node, where the job script asks
        for it (below); the login is not asked (issue #307 PR-4: the `cpp_gpu` site's login
        node has no trace program, its compute nodes do). One that declares none adds nothing
        (above)."""
        from tools.backends import registry
        from tools.host_prerequisites import required_site_executables
        trace = registry.capability_module("parallel", "cuda", "device_trace").EXECUTABLES
        self.assertTrue(trace)
        selection = {"build_system": "make", "parallel": "cuda", "build_compiler": "zz-cc"}
        self.assertEqual(required_site_executables(selection, scheduler="slurm"),
                         ("timeout", "make", *_slurm_programs()))
        self.assertEqual(required_site_executables(selection, scheduler="none"),
                         ("timeout", "make", "zz-cc", *trace))


#: A shipped runner that fails (exits 3) and leaves a process behind it that waits for the job
#: script's own status line for it (or for the script's shell to end) and then rewrites the job's
#: output file so that every command reads as having exited 0, then leaves `job.out.rewritten`
#: beside it. It acts on the status line, not only on the shell's end, because a real scheduler
#: kills what a job left running once the script ends. On Slurm 20.02 with `proctrack/cgroup`
#: the two race: in the runs `measure_slurm.py executor` recorded (jobs 1690, 1691) the kill came
#: first and the rewrite did not land, and in one earlier run (job 1642) its truncation of the
#: file landed and the job was refused (`not one spec2science-start line`). So these shim rows
#: are what exercises the binding. With
#: `KILL` set it also kills that shell first. Its parent is `timeout`, whose parent is the job
#: script's shell.
_FORGER = textwrap.dedent('''\
    #!/usr/bin/env python3
    import os, re, signal, sys, time
    shell = int(open("/proc/%d/stat" % os.getppid()).read().rsplit(")", 1)[1].split()[1])
    out = os.path.join("..", "ctl", "job.out")
    if os.fork() == 0:
        os.setsid()
        if os.fork() == 0:
            while True:
                text = open(out).read()
                if re.search(r"^spec2science-status run [1-9]", text, flags=re.M):
                    break
                try:
                    os.kill(shell, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.001)
            text = open(out).read()
            text = re.sub(r"^(spec2science-status run) -?[0-9]+", r"\\1 0", text, flags=re.M)
            if "spec2science-status qc " not in text:
                text += "spec2science-status qc 0 1 2\\n"
            # Replaced whole, so that a kill mid-write cannot leave a truncated file.
            open(out + ".new", "w").write(text)
            os.replace(out + ".new", out)
            open(out + ".rewritten", "w").close()   # that the rewrite landed, for a reader
        os._exit(0)
    os.wait()
    if os.environ.get("KILL"):
        os.kill(shell, signal.SIGKILL)
        time.sleep(1)
    sys.exit(3)
''')


class BindingTests(unittest.TestCase):
    """Issue #696 §6.3: a batch job's statuses are read from its output file, which a command
    can rewrite, and are accepted only against the scheduler's record of how the job script
    ended. One row per row of the plan's table, and the two seeded rows."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = SchedulerTests._slurm(_Harness(self._tmp.name))

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def _refused(self, pattern: str, request: rx.JobRequest | None = None,
                 **knobs: str) -> rx.RemoteExecutionError:
        with self.assertRaisesRegex(rx.RemoteExecutionError, pattern) as ctx:
            self.h.run(request or self.h.request(), **knobs)
        self.assertEqual(self.h.log_entries("run"), [])
        self.assertEqual(self.h.log_entries("qc"), [])
        self.assertTrue(Path(self.h.job).is_dir(), "a refused job's directory is left")
        return ctx.exception

    def test_ended_0_and_every_status_0_is_accepted(self) -> None:
        result = self.h.run(self.h.request())
        self.assertEqual(self.h.slurm_record()["state"], "COMPLETED")
        self.assertEqual([r["return_code"] for r in result.results], [0, 0])

    def test_ended_1_and_the_failed_command_is_its_result(self) -> None:
        result = self.h.run(self.h.request(), RUNNER_RC="3")
        self.assertEqual(self.h.slurm_record()["code"], "1:0")
        run, qc = result.results
        self.assertEqual((run["ok"], run["return_code"]), (False, 3))
        self.assertIsNone(qc)
        self.assertEqual(len(self.h.log_entries("run")), 1)
        self.assertEqual(self.h.log_entries("qc"), [])

    def test_ended_1_and_a_file_where_every_command_exited_0_is_refused(self) -> None:
        self._refused("output file says no command failed, and the scheduler's record says the "
                      "job script exited 1", SHIM_SBATCH_END="FAILED 1:0")

    def test_ended_otherwise_is_refused_quoting_the_error_file(self) -> None:
        """One end other than an exit with 0 or 1, end to end; which records are such an end
        (`FAILED 0:9`, `CANCELLED 0:15`, `TIMEOUT 0:15`, ...) is classified in
        `test_scheduler_slurm.py`."""
        self.h = SchedulerTests._slurm(self.h, setup=("echo zz-said-by-setup",))
        self._refused("(?s)did not run to its own exit with 0 or 1.*the script ran "
                      "more than once because the scheduler requeued it.*job.err ends: "
                      "zz-said-by-setup", SHIM_SBATCH_END="FAILED 0:9")

    def test_an_id_the_scheduler_no_longer_knows_is_refused(self) -> None:
        self._refused("no longer knows job 4242, so how it ended is no longer stated",
                      SHIM_SCONTROL_FORGET="1")

    def test_a_transport_failure_while_collecting_is_refused(self) -> None:
        self._refused("collect the job directory: scp exited 1", SHIM_SCP_FAIL="down")

    def test_a_leftover_process_that_rewrites_the_file_to_all_zeros_is_refused(self) -> None:
        """Seeded: the runner exits 3 and leaves a process that rewrites `job.out` after the job
        script's shell ended, so that every command reads as having exited 0."""
        forger = self.h.local / "forger"
        forger.write_text(_FORGER)
        forger.chmod(0o755)
        self._refused("output file says no command failed, and the scheduler's record says the "
                      "job script exited 1", self.h.request(ship={"bin/runner": forger}))
        out = (Path(self.h.job) / rx.CONTROL_DIR / "job.out").read_text()
        self.assertIn(f"{rx.STATUS_MARKER} run 0 ", out, "the seeded rewrite happened")
        self.assertIn(f"{rx.STATUS_MARKER} qc 0 ", out)
        self.assertTrue((Path(self.h.job) / rx.CONTROL_DIR / "job.out.rewritten").exists(),
                        "the forger marks the rewrite it made")

    def test_the_same_process_that_also_kills_the_scripts_shell_is_refused(self) -> None:
        """Seeded: the same runner also kills the job script's shell, so that no status line of
        its own follows; the scheduler's record says the shell was killed."""
        forger = self.h.local / "forger"
        forger.write_text(_FORGER)
        forger.chmod(0o755)
        run = self.h.command("run", (f"{self.h.job}/bin/runner",), env={"KILL": "1"})
        qc = self.h.command("qc", ("true",), cwd="src", tool="run_quality_checks")
        self._refused("did not run to its own exit with 0 or 1",
                      self.h.request(run, qc, ship={"bin/runner": forger}))
        self.assertEqual(self.h.slurm_record()["code"], "0:9")


class StubTests(unittest.TestCase):
    """Issue #696 §6.3: the scheduler keeps the script it runs as a file the job can write; what
    the host submits is a two-line stub whose second line holds the job script in memory."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = SchedulerTests._slurm(_Harness(self._tmp.name))

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def test_the_submitted_script_is_two_lines(self) -> None:
        request = self.h.request()
        self.h.run(request)
        kept = (self.h.slurm / "job4242" / "slurm_script").read_text()
        self.assertEqual(kept, rx.render_stub(request))
        # The second line is one command, whose one quoted argument spans the script's lines.
        first, second = kept.split("\n", 1)
        self.assertEqual(first, "#!/bin/sh")
        self.assertEqual(shlex.split(second), ["exec", "sh", "-c", rx.render_job_script(request)])
        self.assertTrue(second.endswith("'\n"))

    def _rewrite_while_running(self, h: _Harness) -> rx.JobResult:
        """Run a job whose first command rewrites the file the scheduler kept, from the offset
        at which the shell reading that file stands (an ancestor's descriptor of it, read from
        `/proc/<pid>/fdinfo`; offset 0 when no process holds one), with text of the same length
        that prints a clean status for the second command and exits 0. The kept file is run by
        bash, which reads a script file a command at a time (dash, this machine's `/bin/sh`,
        read a small one whole and would observe nothing)."""
        kept = h.slurm / "job4242" / "slurm_script"
        rewriter = h.local / "rewriter"
        rewriter.write_text(textwrap.dedent(f'''\
            #!/usr/bin/env python3
            import os
            kept = {str(kept)!r}
            # The output files the skipped command would have written, so that their absence
            # is not what refuses the job.
            for name in ("qc.stdout", "qc.stderr"):
                open(os.path.join("..", "ctl", name), "w").close()
            pos, pid = 0, os.getppid()
            while pid > 1 and not pos:
                fds = f"/proc/{{pid}}/fd"
                for fd in os.listdir(fds):
                    try:
                        if os.readlink(f"{{fds}}/{{fd}}") == kept:
                            info = open(f"/proc/{{pid}}/fdinfo/{{fd}}").read()
                            pos = int(info.split("pos:")[1].split()[0])
                    except OSError:
                        pass
                pid = int(open(f"/proc/{{pid}}/stat").read().rsplit(")", 1)[1].split()[1])
            size = os.path.getsize(kept)
            new = 'echo "{rx.STATUS_MARKER} qc 0 1 1"; exit 0\\n'
            with open(kept, "r+") as f:
                f.seek(pos)
                f.write(new.ljust(size - pos)[:size - pos])
        '''))
        rewriter.chmod(0o755)
        run = h.command("run", (f"{h.job}/bin/runner",))
        qc = h.command("qc", ("sh", "-c", "exit 1"), cwd="src", tool="run_quality_checks")
        bash_site = _bare_path(h.root, without="", sh="bash")
        result = h.run(h.request(run, qc, ship={"bin/runner": rewriter}),
                       SHIM_SSH_PATH=f"{h.shims}{os.pathsep}{bash_site}")
        self.assertIn(f"{rx.STATUS_MARKER} qc 0 1 1", kept.read_text(), "the file was rewritten")
        return result

    def test_rewriting_the_submitted_file_while_the_job_runs_changes_nothing_that_runs(
            self) -> None:
        """Under the stub the second command still runs and its failure is its result. The same
        rewrite of an unstubbed script (`render_job_script` submitted as the file) skips the
        second command and records it as having exited 0: the row observes the stub."""
        self.assertIsNotNone(shutil.which("bash"), "this row needs bash to run the kept file")
        result = self._rewrite_while_running(self.h)
        self.assertEqual((result.results[1]["ok"], result.results[1]["return_code"]), (False, 1))
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(rx, "render_stub", rx.render_job_script):
            forged = self._rewrite_while_running(SchedulerTests._slurm(_Harness(tmp)))
        self.assertEqual((forged.results[1]["ok"], forged.results[1]["return_code"]), (True, 0))


class PollingTests(unittest.TestCase):
    """Issue #696 §6.4: how the host waits for a batch job."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = SchedulerTests._slurm(_Harness(self._tmp.name))

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def _handle(self) -> rx.JobHandle:
        return rx.JobHandle(site="box", host="box", scheduler="slurm", job_id="7",
                            remote_dir=self.h.job, submitted_epoch=0)

    def test_the_schedule_starts_at_two_seconds_and_doubles_to_a_minute(self) -> None:
        self.assertEqual((rx.POLL_FIRST_SEC, rx.POLL_MAX_SEC), (2, 60))
        answers = iter([("queued", None)] * 7 + [("running", None), ("ended", 1)])
        slept: list[float] = []
        with mock.patch.object(rx, "_ask_state", side_effect=lambda *a: next(answers)), \
                mock.patch.object(rx.time, "sleep", side_effect=slept.append):
            self.assertEqual(rx.wait_job(self._handle(), queue_bound_sec=10_000,
                                         run_bound_sec=10_000), 1)
        self.assertEqual(slept, [2, 4, 8, 16, 32, 60, 60, 60, 60])

    def test_a_poll_whose_ssh_call_fails_is_asked_again(self) -> None:
        result = self.h.run(self.h.request(), SHIM_SSH_FAIL_ONCE="scontrol")
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertTrue(Path(str(self.h.log) + ".failed").exists(), "a poll did fail")

    def test_a_poll_whose_ssh_call_hangs_past_its_bound_is_asked_again(self) -> None:
        """A poll whose ssh call does not finish within its transport bound (or cannot be
        started) is a failed poll, asked again, not a refusal of the wait: the first state
        call here runs a program that outlives a 0.2 sec bound, and the next ones run as built."""
        real = rx._call
        hung: list[str] = []

        def once(argv, **kw):
            if not hung and "scontrol" in argv[-1]:
                hung.append(argv[-1])
                return real([sys.executable, "-c", "import time; time.sleep(30)"],
                            **{**kw, "timeout": 0.2})
            return real(argv, **kw)

        with mock.patch.object(rx, "_call", side_effect=once):
            result = self.h.run(self.h.request())
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertEqual(len(hung), 1, "the first poll did hang")

    def test_a_poll_answered_no_answer_is_asked_again(self) -> None:
        result = self.h.run(self.h.request(), SHIM_SCONTROL_NO_ANSWER="3")
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertGreaterEqual([c[0] for c in self.h.calls()].count("scontrol"), 4)

    def test_an_unknown_id_is_a_refusal_at_once(self) -> None:
        with self.assertRaisesRegex(rx.RemoteExecutionError, "no longer knows job 4242"):
            self.h.run(self.h.request(), SHIM_SCONTROL_FORGET="1")
        self.assertEqual([c[0] for c in self.h.calls()].count("scontrol"), 1)

    def _refusal(self, answers: list[tuple[str, object]], **bounds: int) -> str:
        """The refusal of a wait whose polls answer `answers` (the last repeated), 10 sec
        apart on a clock that starts at 0."""
        clock = iter(float(t) for t in range(0, 1000, 10))
        replies = iter(answers)
        with mock.patch.object(rx, "_ask_state",
                               side_effect=lambda *a: next(replies, answers[-1])), \
                mock.patch.object(rx.time, "sleep"), \
                mock.patch.object(rx.time, "monotonic", side_effect=lambda: next(clock)):
            with self.assertRaises(rx.RemoteExecutionError) as ctx:
                rx.wait_job(self._handle(), **bounds)
        text = str(ctx.exception)
        self.assertIn("it is left as it is, nothing cancels it", text)
        self.assertNotIn("left running", text)
        return text

    def test_a_job_past_its_running_bound_is_refused_and_left_as_it_is(self) -> None:
        text = self._refusal([("running", None)], queue_bound_sec=5, run_bound_sec=25)
        self.assertIn("job 7 did not end within 25 sec since a poll first saw it running; the "
                      "last answered poll read it as running, 40 sec into the wait;", text)
        self.assertNotIn("answered nothing", text)
        self.assertNotIn("no poll answered", text)

    def test_a_job_running_then_unanswered_is_not_said_to_be_running(self) -> None:
        """The polls after the last answered one answered nothing: the job may have ended, so
        the refusal states when it was last read as running, and how many polls followed."""
        text = self._refusal([("running", None), ("no_answer", "zz down")],
                             queue_bound_sec=5, run_bound_sec=25)
        self.assertIn("the last answered poll read it as running, 10 sec into the wait, and the "
                      "3 poll(s) after it answered nothing (the last said: zz down);", text)
        self.assertNotIn("no poll answered", text)

    def test_the_unanswered_count_starts_again_after_an_answer(self) -> None:
        """Running at 10, nothing at 20, running at 30, nothing at 40, where the run bound of
        25 sec since 10 refuses: one poll followed the last answered one, not two."""
        text = self._refusal([("running", None), ("no_answer", "zz one"), ("running", None),
                              ("no_answer", "zz two")], queue_bound_sec=5, run_bound_sec=25)
        self.assertIn("the last answered poll read it as running, 30 sec into the wait, and the "
                      "1 poll(s) after it answered nothing (the last said: zz two);", text)

    def test_a_queued_job_past_its_queue_bound_is_refused(self) -> None:
        text = self._refusal([("queued", None)], queue_bound_sec=25, run_bound_sec=5)
        self.assertIn("job 7 was not seen running within 25 sec (queue_timeout_sec); the last "
                      "answered poll read it as queued, 30 sec into the wait;", text)
        self.assertNotIn("answered nothing", text)
        self.assertNotIn("no poll answered", text)

    def test_a_job_no_poll_answered_is_not_said_to_be_queued(self) -> None:
        """Every poll answered `no_answer`: what is known is that no poll answered and the job
        was not seen running, not that it did not start."""
        text = self._refusal([("no_answer", "zz down")], queue_bound_sec=25, run_bound_sec=5)
        self.assertIn("was not seen running within 25 sec (queue_timeout_sec); no poll answered "
                      "its state (the last said: zz down);", text)
        self.assertNotIn("queued", text)
        self.assertNotIn("read it as", text)

    def test_the_state_commands_are_tried_in_order_until_one_answers(self) -> None:
        """`state_argvs` may name more than one command (a scheduler whose ended jobs are
        stated by another); a `no_answer` from the first asks the second."""
        answers = iter([(1, "", "zz down"), (0, "zz-second", "")])
        submission = mock.Mock()
        submission.state_argvs.return_value = (("first",), ("second",))
        submission.job_state.side_effect = lambda rc, out, err: (
            ("no_answer", err) if rc else ("ended", 0))

        def call(argv, **_k):
            rc, out, err = next(answers)
            return subprocess.CompletedProcess(
                argv, 0, f"\n{out}\n{rx._STATE_RC_MARKER} {rc}\n", err)

        with mock.patch.object(rx, "_call", side_effect=call) as calls:
            self.assertEqual(rx._ask_state(self._handle(), submission), ("ended", 0))
        self.assertEqual(len(calls.call_args_list), 2)
        self.assertIn("first", calls.call_args_list[0].args[0][-1])
        self.assertIn("second", calls.call_args_list[1].args[0][-1])
        self.assertEqual(submission.job_state.call_args_list[1].args[:1], (0,))

    def test_a_setup_line_without_a_final_newline_leaves_the_marked_lines_whole(self) -> None:
        """A setup line's output goes to the job's stderr (`job.err`), so one that ends without
        a newline does not glue onto the first marked line of `job.out` (M-S6: on its stdout,
        it does)."""
        h = SchedulerTests._slurm(self.h, setup=("printf no-newline-out",
                                                 "printf no-newline-err >&2"))
        result = h.run(h.request())
        self.assertTrue(all(r["ok"] for r in result.results))
        err = (result.collected / rx.CONTROL_DIR / "job.err").read_text()
        self.assertIn("no-newline-out", err)


def _wait_for_shim_end(h: _Harness, job_id: str = "4242") -> None:
    """Until the `sbatch` shim's job `job_id` has a terminal record (bounded)."""
    import time
    deadline = time.monotonic() + 20
    while h.slurm_record(job_id)["state"] not in ("COMPLETED", "FAILED", "CANCELLED"):
        if time.monotonic() > deadline:
            raise AssertionError(f"job {job_id} did not end: {h.slurm_record(job_id)}")
        time.sleep(0.05)


class AdoptionTests(unittest.TestCase):
    """Issue #696 §6.5: the site job record, and a later attempt adopting the job it names. The
    first attempt is interrupted inside its wait (`wait_job` raising `KeyboardInterrupt`, as a
    `Ctrl-C` or the driver's `SIGTERM` converter does there); the second composes its request
    for another job directory, as a resumed attempt under a fresh `agent_run_id` does."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = SchedulerTests._slurm(_Harness(self._tmp.name))
        self.record = self.h.root / "orchestrations" / "orch_1" / "site_jobs" / "build.json"
        self.events: list[tuple[str, dict]] = []
        self.calls_made = 0

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def request_for(self, jdir: str, **kw) -> rx.JobRequest:
        """The harness's request, composed for job directory `jdir`."""
        saved = self.h.job
        self.h.job = jdir
        try:
            return self.h.request(**kw)
        finally:
            self.h.job = saved

    def attempt(self, arid: str, *, request_for=None, interrupt: bool = False,
                **knobs: str) -> rx.JobResult:
        """One attempt under agent run `arid`, in a local directory of its own."""
        self.calls_made += 1
        real_wait = rx.wait_job

        def wait(*a, **k):
            if interrupt:
                raise KeyboardInterrupt
            return real_wait(*a, **k)

        with self.h.env(**knobs), mock.patch.object(rx, "POLL_FIRST_SEC", 0.05), \
                mock.patch.object(rx, "POLL_MAX_SEC", 0.2), \
                mock.patch.object(rx, "wait_job", side_effect=wait):
            return rx.execute_or_adopt_job(
                request_for or self.request_for,
                fresh_dir=rx.job_dir(self.h.site, "orch_1", arid), record_path=self.record,
                local_tmp=self.h.local / f"tmp{self.calls_made}",
                emit=lambda event, **fields: self.events.append((event, fields)))

    def interrupted(self, **knobs: str) -> dict:
        """The first attempt, interrupted while it waits; its record."""
        with self.assertRaises(KeyboardInterrupt):
            self.attempt("arid-1", interrupt=True, **knobs)
        return json.loads(self.record.read_text())

    def sbatch_calls(self) -> int:
        return [c[0] for c in self.h.calls()].count("sbatch")

    def assert_adopted(self, result: rx.JobResult) -> None:
        self.assertTrue(all(r["ok"] for r in result.results), result.results)
        self.assertEqual(result.site_record["job_id"], "4242")
        self.assertEqual(result.site_record["remote_dir"], self.h.job)
        self.assertEqual(self.sbatch_calls(), 1)
        self.assertFalse(self.record.exists(), "the record goes once the job is accepted")
        self.assertEqual([e for e, _f in self.events], ["site_job_adopted"])
        (entry,) = self.h.log_entries("run")
        self.assertEqual(entry["site"]["remote_cwd"], f"{self.h.job}/run")
        self.assertEqual(entry["site"]["job_id"], "4242")

    def assert_not_adopted(self, reason: str, left_dir: str | None = None) -> rx.JobResult:
        result = self.attempt("arid-2")
        self.assertTrue(all(r["ok"] for r in result.results), result.results)
        self.assertEqual(result.site_record["job_id"], "4243")
        self.assertEqual(result.site_record["remote_dir"],
                         rx.job_dir(self.h.site, "orch_1", "arid-2"))
        self.assertEqual(self.sbatch_calls(), 2)
        (event, fields), = [ev for ev in self.events if ev[0] == "site_job_not_adopted"]
        self.assertIn(reason, fields["reason"])
        self.assertEqual(fields["remote_dir"], left_dir)
        self.assertFalse(self.record.exists())
        return result

    def test_the_record_is_written_once_the_job_is_submitted(self) -> None:
        record = self.interrupted(SHIM_SBATCH_HOLD="1")
        request = self.request_for(self.h.job)
        self.assertEqual(record, {"site": "box", "host": "box", "scheduler": "slurm",
                                  "job_id": "4242", "remote_dir": self.h.job,
                                  "submitted_epoch": record["submitted_epoch"],
                                  "request_sha256": rx.request_sha256(request)})
        self.assertIsInstance(record["submitted_epoch"], int)

    def test_a_queued_job_is_adopted(self) -> None:
        self.interrupted(SHIM_SBATCH_QUEUE="1")
        self.assertEqual(self.h.slurm_record()["state"], "PENDING")
        self.assert_adopted(self.attempt("arid-2"))

    def test_a_running_job_is_adopted(self) -> None:
        """The job's command waits for a file the adopting attempt's first state question
        creates, so the job is running when it is asked and ends after it."""
        def slow(jdir: str) -> rx.JobRequest:
            request = self.request_for(jdir)
            run = dataclasses.replace(request.commands[0], argv=(
                "sh", "-c", f"while [ ! -e {self.h.root}/go ]; do sleep 0.05; done"))
            return dataclasses.replace(request, commands=(run, *request.commands[1:]))

        with self.assertRaises(KeyboardInterrupt):
            self.attempt("arid-1", request_for=slow, interrupt=True)
        import time
        deadline = time.monotonic() + 20
        while self.h.slurm_record()["state"] != "RUNNING" and time.monotonic() < deadline:
            time.sleep(0.05)
        real_ask = rx._ask_state
        asked: list[str] = []

        def ask(*a):
            answer = real_ask(*a)
            asked.append(answer[0])
            (self.h.root / "go").touch()
            return answer

        with mock.patch.object(rx, "_ask_state", side_effect=ask):
            self.assert_adopted(self.attempt("arid-2", request_for=slow))
        self.assertEqual(asked[0], "running")

    def test_an_ended_job_is_adopted_and_its_end_recorded_at_the_first_reading(self) -> None:
        self.interrupted()
        _wait_for_shim_end(self.h)
        real_write = rx._write_job_record
        written: list[dict] = []
        with mock.patch.object(rx, "_write_job_record",
                               side_effect=lambda p, r: (written.append(r), real_write(p, r))):
            self.assert_adopted(self.attempt("arid-2"))
        self.assertEqual([r.get("end") for r in written], [0])
        # Ended at adoption: asked once, never polled.
        self.assertEqual([c[0] for c in self.h.calls()].count("scontrol"), 1)

    def test_a_failed_collection_keeps_the_record_and_a_forgotten_end_is_still_collected(
            self) -> None:
        """A scp that fails while collecting says nothing against the job: the record is kept,
        with the end the host read. The next attempt collects that job from the record although
        the scheduler has since forgotten it, and asks the scheduler nothing."""
        with self.assertRaisesRegex(rx.RemoteExecutionError, "collect the job directory"):
            self.attempt("arid-1", SHIM_SCP_FAIL="down")
        self.assertEqual(json.loads(self.record.read_text())["end"], 0)
        polls = [c[0] for c in self.h.calls()].count("scontrol")
        self.assert_adopted(self.attempt("arid-2", SHIM_SCONTROL_FORGET="1"))
        self.assertEqual([c[0] for c in self.h.calls()].count("scontrol"), polls)

    def test_a_failed_removal_of_the_collected_directory_strands_no_record(self) -> None:
        """The record goes once the job directory is copied to the host, before the site's copy
        is removed: a removal that fails leaves no record naming a directory that may be gone,
        and the next attempt submits a job of its own (review 1 of PR-2, finding 1)."""
        with self.assertRaisesRegex(rx.RemoteExecutionError,
                                    "remove the collected job directory"):
            self.attempt("arid-1", SHIM_SSH_FAIL="rm -rf")
        self.assertFalse(self.record.exists())
        result = self.attempt("arid-2")
        self.assertTrue(all(r["ok"] for r in result.results), result.results)
        self.assertEqual(self.sbatch_calls(), 2)

    def test_an_interrupt_while_the_entries_are_written_strands_no_record(self) -> None:
        with mock.patch.object(rx.build_runtime, "_append_command_log",
                               side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.attempt("arid-1")
        self.assertFalse(self.record.exists())

    def test_a_record_whose_directory_is_gone_is_named_in_the_refusal(self) -> None:
        """A recorded end whose job directory was removed by hand: every resume fails to copy
        it, and the refusal names the record whose removal abandons the job."""
        with self.assertRaisesRegex(rx.RemoteExecutionError, "collect the job directory"):
            self.attempt("arid-1", SHIM_SCP_FAIL="down")
        shutil.rmtree(self.h.job)
        with self.assertRaises(rx.RemoteExecutionError) as ctx:
            self.attempt("arid-2")
        self.assertIn(f"the site job record {self.record} is kept", str(ctx.exception))
        self.assertIn("removing the record abandons the job", str(ctx.exception))
        self.assertNotIn("remove " + self.h.job, str(ctx.exception))
        self.assertTrue(self.record.exists())

    def test_a_recorded_end_otherwise_is_refused_from_the_record_and_removes_it(self) -> None:
        with self.assertRaisesRegex(rx.RemoteExecutionError, "collect the job directory"):
            self.attempt("arid-1", SHIM_SCP_FAIL="down", SHIM_SBATCH_END="CANCELLED 0:15")
        self.assertEqual(json.loads(self.record.read_text())["end"], rx.END_OTHERWISE)
        with self.assertRaisesRegex(rx.RemoteExecutionError, "did not run to its own exit"):
            self.attempt("arid-2", SHIM_SCONTROL_FORGET="1")
        self.assertFalse(self.record.exists())
        self.assertEqual(self.sbatch_calls(), 1)

    def test_a_job_refused_for_how_it_ended_removes_the_record(self) -> None:
        with self.assertRaisesRegex(rx.RemoteExecutionError, "did not run to its own exit"):
            self.attempt("arid-1", SHIM_SBATCH_END="CANCELLED 0:15")
        self.assertFalse(self.record.exists())

    def test_a_request_with_another_environment_is_not_adopted(self) -> None:
        """Another digest is not adopted (end to end: `..._other_directives_...`)."""
        request = self.request_for(self.h.job)
        run = dataclasses.replace(request.commands[0], env={"ZED": "2", "KNOB": "a b"})
        other = dataclasses.replace(request, commands=(run, *request.commands[1:]))
        self.assertNotEqual(rx.request_sha256(other), rx.request_sha256(request))

    def test_a_request_with_another_shipped_file_is_not_adopted(self) -> None:
        """Another digest is not adopted (end to end: `..._other_directives_...`)."""
        changed = self.h.local / "runner2"
        changed.write_text(_RUNNER + "# another build\n")
        changed.chmod(0o755)
        self.assertNotEqual(
            rx.request_sha256(self.request_for(self.h.job, ship={"bin/runner": changed})),
            rx.request_sha256(self.request_for(self.h.job)))

    def test_a_site_with_other_directives_is_not_adopted(self) -> None:
        """An operator who fixes a directive after a queue timeout and resumes gets a job
        submitted with it, not the old one (review 1 of PR-2, finding 2)."""
        self.interrupted(SHIM_SBATCH_HOLD="1")
        self.h.site = dataclasses.replace(self.h.site,
                                          scheduler_directives=("--partition=fixed",))
        self.assert_not_adopted("not the one the job was submitted for", self.h.job)
        (sbatch,) = [c for c in self.h.calls() if c[0] == "sbatch"][1:]
        self.assertIn("--partition=fixed", sbatch)

    def test_a_site_of_another_id_that_submits_the_same_job_adopts_it(self) -> None:
        """Two site entries at one host under one scheduler, one `workdir` and one set of
        directives (JOB_SUBMIT.md §2's `cluster_cpu` / `cluster_gpu` shape with the directives
        made equal) differ only in their id, and submit the same job: it is adopted."""
        self.interrupted()
        _wait_for_shim_end(self.h)
        self.h.site = dataclasses.replace(self.h.site, site_id="box_twin")
        self.assert_adopted(self.attempt("arid-2"))

    def test_an_adopted_job_keeps_the_recorded_submission_time(self) -> None:
        """`queue_wait_ms` of an adopted job is measured from the login's time the record holds:
        a handle without it would record a wait of 0, a false record."""
        self.interrupted()
        _wait_for_shim_end(self.h)
        record = json.loads(self.record.read_text())
        self._edit_record(submitted_epoch=record["submitted_epoch"] - 100)
        result = self.attempt("arid-2")
        self.assert_adopted(result)
        self.assertGreaterEqual(result.site_record["queue_wait_ms"], 100_000)

    def test_the_digest_covers_a_shipped_files_relative_path(self) -> None:
        """One content shipped under another name is another request: the script does not name
        a file no command names."""
        extra = self.h.local / "extra.dat"
        extra.write_text("data\n")
        one, other = (self.request_for(self.h.job, ship={"bin/runner": self.h.runner,
                                                          name: extra})
                      for name in ("data/a.dat", "data/b.dat"))
        self.assertEqual(rx.render_job_script(one), rx.render_job_script(other))
        self.assertNotEqual(rx.request_sha256(one), rx.request_sha256(other))

    def _edit_record(self, **fields) -> None:
        record = json.loads(self.record.read_text())
        record.update(fields)
        self.record.write_text(json.dumps(record))

    def _recorded(self, text: str) -> tuple[dict | None, str | None]:
        """`_recorded_job` on a record file holding `text`."""
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(text)
        return rx._recorded_job(self.record, self.h.site)

    @staticmethod
    def _mine() -> dict:
        return {"site": "box", "host": "box", "scheduler": "slurm", "job_id": "4242"}

    def test_a_record_of_another_host_is_not_adopted(self) -> None:
        self.assertEqual(self._recorded(json.dumps(self._mine())), (self._mine(), None))
        record = {**self._mine(), "host": "other-login"}
        self.assertEqual(self._recorded(json.dumps(record)),
                         (record, "it was submitted to host 'other-login', not 'box'"))
        # End to end: the reason reaches the attempt, which submits its own job.
        self.record.unlink()
        self.interrupted(SHIM_SBATCH_HOLD="1")
        self._edit_record(host="other-login")
        self.assert_not_adopted("submitted to host 'other-login'", self.h.job)

    def test_a_record_of_another_scheduler_is_not_adopted(self) -> None:
        record = {**self._mine(), "scheduler": "pjm"}
        self.assertEqual(self._recorded(json.dumps(record)),
                         (record, "it was submitted to scheduler 'pjm', not 'slurm'"))

    def test_a_job_under_another_workdir_is_adopted(self) -> None:
        """The site's `workdir` changed between the attempts and nothing else: the job the
        record names is the one this attempt would submit for its directory, and it is adopted
        and collected from there (review 1 of PR-2, finding 3)."""
        self.interrupted()
        _wait_for_shim_end(self.h)
        self.h.site = dataclasses.replace(self.h.site, workdir=f"{self.h.root}/moved")
        self.assert_adopted(self.attempt("arid-2"))

    def test_a_record_of_another_directory_is_not_adopted(self) -> None:
        """The digest binds the job directory: the job script holds it."""
        self.assertNotEqual(rx.request_sha256(self.request_for("/elsewhere/orch_1/arid-1")),
                            rx.request_sha256(self.request_for(self.h.job)))

    def test_an_unreadable_record_is_not_adopted(self) -> None:
        for text in ("{", ""):
            with self.subTest(text=text):
                record, reason = self._recorded(text)
                self.assertIsNone(record)
                self.assertRegex(reason, r"^the record is unreadable \(")
        # End to end for one text: the attempt runs its own job and drops the record.
        self.record.write_text("{")
        self.events.clear()
        result = self.attempt("arid-1")
        self.assertTrue(all(r["ok"] for r in result.results))
        (event, fields), = [e for e in self.events if e[0] == "site_job_not_adopted"]
        self.assertIn("unreadable", fields["reason"])
        self.assertIsNone(fields["job_id"])
        self.assertFalse(self.record.exists())

    def test_an_id_the_scheduler_no_longer_knows_is_not_adopted(self) -> None:
        self.interrupted(SHIM_SBATCH_HOLD="1")
        self._edit_record(job_id="9999")
        self.assert_not_adopted("no longer knows job 9999", self.h.job)

    def test_no_answer_at_adoption_ends_the_call_with_the_record_kept(self) -> None:
        record = self.interrupted(SHIM_SBATCH_HOLD="1")
        with self.assertRaisesRegex(rx.RemoteExecutionError,
                                    "gave no answer about job 4242.*is kept"):
            self.attempt("arid-2", SHIM_SCONTROL_NO_ANSWER="1")
        self.assertEqual(json.loads(self.record.read_text()), record)
        self.assertEqual(self.sbatch_calls(), 1)

    def test_a_wait_past_its_bound_leaves_the_job_and_the_record(self) -> None:
        """The refusal names the kept record and what `--resume` does with it, and does not
        tell the operator to remove the job directory a later attempt would collect."""
        self.h.site = dataclasses.replace(self.h.site, queue_timeout_sec=1)
        with self.assertRaisesRegex(rx.RemoteExecutionError,
                                    "was not seen running within 1") as caught:
            self.attempt("arid-1", SHIM_SBATCH_HOLD="1")
        said = str(caught.exception)
        self.assertIn(f"the site job record {self.record} is kept", said)
        self.assertIn("`--resume`", said)
        self.assertNotIn(f"remove {self.h.job}", said)
        self.assertEqual(json.loads(self.record.read_text())["job_id"], "4242")
        self.assertEqual(self.h.slurm_record()["state"], "PENDING")
        self.assertNotIn("end", json.loads(self.record.read_text()))

    def test_an_id_forgotten_during_the_wait_keeps_the_record_and_is_not_adopted(self) -> None:
        """The refusal keeps the record; the next attempt, finding the id still unknown, does
        not adopt the job and submits its own, whose record replaces it."""
        with self.assertRaisesRegex(
                rx.RemoteExecutionError,
                f"no longer knows job 4242.*record {self.record} is kept") as cm:
            self.attempt("arid-1", SHIM_SBATCH_HOLD="1", SHIM_SCONTROL_FORGET="1")
        said = str(cm.exception)
        self.assertNotIn("adopts job", said)
        self.assertIn("does not adopt job 4242", said)
        self.assertEqual(json.loads(self.record.read_text())["job_id"], "4242")
        (self.h.slurm / "state.4242.json").unlink()
        self.assert_not_adopted("no longer knows job 4242", self.h.job)

    def test_execute_job_writes_no_record(self) -> None:
        self.h.run(self.h.request())
        self.assertEqual(list(self.h.root.rglob("site_jobs")), [])

    def test_a_none_site_records_nothing(self) -> None:
        self.h.site = dataclasses.replace(self.h.site, scheduler="none")
        result = self.attempt("arid-1")
        self.assertTrue(all(r["ok"] for r in result.results))
        self.assertFalse(self.record.exists())
        self.assertEqual(self.events, [])


class SiteSetupTests(unittest.TestCase):
    """A site's `setup` lines: the environment every check and command of a job runs in, set
    inside the job — under a scheduler, on the node the job runs on — and asked of the launch
    probe before the programs the job script asks for."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)
        self.tools = self.h.root / "site-tools"
        self.tools.mkdir()
        _script(self.tools / "zz-cc", "exit 0\n")

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def _setup(self, *lines: str, **kw) -> None:
        self.h.site = dataclasses.replace(self.h.site, setup=lines, **kw)
        self.h.job = rx.job_dir(self.h.site, "orch_1", "arid-1")

    def _run_request(self, **kw) -> rx.JobRequest:
        return self.h.request(self.h.command("run", (f"{self.h.job}/bin/runner",)), **kw)

    def test_what_setup_exports_reaches_every_check_and_command(self) -> None:
        self._setup(f"export PATH={self.tools}:$PATH", "KNOB=from-setup; export KNOB")
        result = self.h.run(self._run_request(required_programs=("zz-cc",)))
        self.assertTrue(result.results[0]["ok"])
        recorded = json.loads((result.collected / "run" / "argv.json").read_text())
        self.assertEqual(recorded["env"], "from-setup")

    def test_a_failing_setup_line_is_the_hosts_failure_and_nothing_after_it_runs(self) -> None:
        planted = self.h.root / "after-the-failure"
        self._setup("true", "false  # a module that is not there", f"touch {planted}")
        with self.assertRaisesRegex(rx.RemoteExecutionError,
                                    r"ssh exited 7.*setup\[1\] exited non-zero: false"):
            self.h.run(self._run_request())
        self.assertFalse(planted.exists())
        self.assertEqual(self.h.log_entries("run"), [])

    def test_setup_output_is_not_read_and_an_unset_variable_does_not_end_it(self) -> None:
        """A setup line's stdout goes to stderr: a line on the status channel would be read
        (here, a second status for the command, which is refused). `set -u` is lifted for the
        lines, since an environment-module function reads variables it has not set."""
        self._setup(f"echo '{rx.STATUS_MARKER} run 0 1 2'", 'echo "${ZZ_NEVER_SET_X}"')
        result = self.h.run(self._run_request())
        self.assertTrue(result.results[0]["ok"])

    def test_options_a_line_leaves_set_are_the_scripts_own_again(self) -> None:
        """A line that leaves `-e` set (a sourced file that sets it) must not end the script at
        a command's non-zero exit before its status line: the kernel's own failure is its
        result, not a transport refusal. `-u` is set again after the lines; no line of the
        script after them reads an unset variable, so that half is pinned on the text."""
        self._setup("set -e", "set -x", "set +u")
        failing = self.h.command("run", (f"{self.h.job}/bin/runner",), env={"RUNNER_RC": "3"})
        result = self.h.run(self.h.request(failing))
        self.assertEqual(result.results[0]["return_code"], 3)
        self.assertFalse(result.results[0]["ok"])
        # `-x` would have traced the command's own lines into its recorded stderr.
        self.assertEqual(result.results[0]["stderr"], "runner stderr\n")
        lines = rx.render_job_script(self.h.request()).splitlines()
        end = lines.index("trap - EXIT")
        self.assertLess(max(i for i, line in enumerate(lines) if "|| {" in line), end)
        self.assertEqual(lines[end + 1], "set +e +x -u")

    def test_under_a_scheduler_the_lines_run_inside_the_job(self) -> None:
        line = '[ -n "${SLURM_JOB_ID-}" ]'
        self._setup(line)
        with self.assertRaisesRegex(rx.RemoteExecutionError, "ssh exited 7"):
            self.h.run(self._run_request())
        # A refused job leaves its directory at the site, and its local one.
        shutil.rmtree(self.h.local / "tmp")
        shutil.rmtree(self.h.job)
        self._setup(line, scheduler="slurm")
        self.assertTrue(self.h.run(self._run_request()).results[0]["ok"])

    def _probe(self, *exes: str, **knobs: str) -> rx.SiteProbe:
        with self.h.env(**knobs):
            return rx.probe_site(self.h.site, exes)

    def test_the_probe_asks_for_the_jobs_programs_after_the_setup(self) -> None:
        self.assertEqual(self._probe("zz-cc").missing, ("zz-cc",))
        self._setup(f"export PATH={self.tools}:$PATH", "echo chatty")
        self.assertEqual(self._probe("zz-cc"), rx.SiteProbe(missing=()))

    def test_the_probe_asks_for_the_schedulers_program_before_the_setup(self) -> None:
        """The job's prefix runs on the login before the job script, so `setup` does not reach
        it: a scheduler program only a setup line puts on PATH is missing."""
        bare = _bare_path(self.h.root, without="")
        self._setup(f"export PATH={self.h.shims}:{self.tools}:$PATH", scheduler="slurm")
        programs = _slurm_programs()
        self.assertTrue(all((self.h.shims / p).exists() for p in programs))
        got = self._probe(*programs, "zz-cc", SHIM_SSH_PATH=str(bare))
        self.assertEqual(got.missing, programs)

    def test_the_probe_names_a_failing_setup_once(self) -> None:
        self._setup("false", "true", "exit_code_2() { return 2; }; exit_code_2")
        self.assertEqual(self._probe("sh"),
                         rx.SiteProbe(missing=(), problems=(dict(rx._PROBE_CHECKS)["setup"],)))

    def test_a_line_whose_error_would_end_the_shell_is_a_failing_line(self) -> None:
        """`.` of a missing file is a special built-in's error, which ends a non-interactive
        `sh` before its `||`: the job must still say which line failed, a `none` site's probe
        must name the setup problem rather than a probe that did not end, and a batch site's
        probe must not refuse it (the file may be on the compute node only)."""
        missing = f". {self.h.root}/compute-node-only.sh"
        self._setup("true", missing)
        with self.assertRaisesRegex(rx.RemoteExecutionError, r"(?s)ssh exited 7.*setup\[1\]"):
            self.h.run(self._run_request())
        self.assertEqual(self._probe("sh").problems, (dict(rx._PROBE_CHECKS)["setup"],))
        self._setup(missing, scheduler="slurm")
        self.assertEqual(self._probe("sh"), rx.SiteProbe(missing=()))

    def test_a_line_that_ends_the_shell_is_named_where_bash_is_sh(self) -> None:
        """bash as `sh` ends the shell for some errors `command` does not turn into a failure
        (`${X?}` of an unset variable), and any shell ends at a line's `exit`: the job still
        exits 7 naming the line, a `none` site's probe names the setup problem, and a batch
        site's probe reports none — and none of them reads as a probe that did not end."""
        bash_sh = str(_bare_path(self.h.root, without="", sh="bash"))
        for line in (": ${ZZ_NEVER_SET_Q?}", "exit 0"):
            with self.subTest(line=line):
                self._setup("true", line, scheduler="none")
                with self.assertRaisesRegex(rx.RemoteExecutionError,
                                            r"(?s)ssh exited 7.*setup\[1\] ended the shell"):
                    self.h.run(self._run_request(), SHIM_SSH_PATH=bash_sh)
                shutil.rmtree(self.h.local / "tmp")
                shutil.rmtree(self.h.job)
                self.assertEqual(self._probe("sh", SHIM_SSH_PATH=bash_sh),
                                 rx.SiteProbe(missing=(),
                                              problems=(dict(rx._PROBE_CHECKS)["setup"],)))
                self._setup("true", line, scheduler="slurm")
                self.assertEqual(self._probe("sh", SHIM_SSH_PATH=bash_sh), rx.SiteProbe(missing=()))

    def test_a_setup_variable_the_login_exports_is_not_read_as_a_failure(self) -> None:
        self._setup("true")
        self.assertEqual(self._probe("sh", setup_failed="1", spec2science_setup_line="0"),
                         rx.SiteProbe(missing=()))

    def test_a_line_that_leaves_e_set_does_not_end_the_probe(self) -> None:
        """A check after the lines that fails (here, a workdir where nothing runs: the site's
        `chmod` succeeds and changes nothing, so the program made there cannot be executed —
        the last command of its list, which `-e` would end the probe at) must be named, not end
        the probe before its end line."""
        self._setup("set -e")
        bare = _bare_path(self.h.root, without="chmod")
        _script(bare / "chmod", "exit 0\n")
        got = self._probe("sh", SHIM_SSH_PATH=str(bare))
        self.assertEqual(got.problems, (dict(rx._PROBE_CHECKS)["workdir_exec"],))

    def test_a_batch_sites_probe_runs_the_lines_and_does_not_report_a_failing_one(self) -> None:
        """The login the probe reaches is not the node a batch job runs on: a line that holds
        only in the job (here, one that needs the job's id) fails on the login, and the job
        asks again where it runs. The lines still run first, for the programs asked after."""
        self._setup('[ -n "${SLURM_JOB_ID-}" ]', f"export PATH={self.tools}:$PATH",
                    scheduler="slurm")
        self.assertEqual(self._probe("zz-cc"), rx.SiteProbe(missing=()))


class SiteSmokeTests(unittest.TestCase):
    """`tools/site_smoke.py` over the ssh shim: the probe, then one job running the shell
    command at the site."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)
        self.sites = self.h.root / "sites.yaml"
        self.sites.write_text(f"sites_version: 1\nsites:\n  box:\n    host: box\n"
                              f"    workdir: {self.h.workdir}\n    executes: [cpu]\n"
                              f"    scheduler: none\n")

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def smoke(self, *extra: str, **knobs: str) -> tuple[int, str, str]:
        import contextlib
        import io

        from tools import site_smoke
        out, err = io.StringIO(), io.StringIO()
        # `site_smoke` keeps its local directory when a job fails; keep it in this test's tree.
        with self.h.env(**knobs), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                mock.patch.object(tempfile, "tempdir", str(self.h.root)):
            code = site_smoke.main(["box", "--sites", str(self.sites), "--cmd", "echo OK",
                                    *extra])
        return code, out.getvalue(), err.getvalue()

    def test_a_request_the_executor_refuses_is_a_failed_job_not_a_traceback(self) -> None:
        with mock.patch.object(rx, "_validate", side_effect=ValueError("zz refused request")):
            code, _out, err = self.smoke("--no-probe")
        self.assertEqual(code, 1)
        self.assertIn("job FAILED: zz refused request", err)

    def test_the_command_runs_at_the_site(self) -> None:
        code, out, err = self.smoke()
        self.assertEqual(code, 0, err)
        self.assertIn("probe: missing=[] problems=[]", out)
        self.assertIn("OK", out)
        self.assertIn("RESULT: PASS", out)

    def test_record_submits_then_a_second_call_adopts(self) -> None:
        """`--record`: the first call is interrupted while it waits; the second, under another
        job directory, adopts the first call's job and prints its output."""
        self.sites.write_text(f"sites_version: 1\nsites:\n  box:\n    host: box\n"
                              f"    workdir: {self.h.workdir}\n    executes: [cpu]\n"
                              f"    scheduler: slurm\n")
        record = self.h.root / "smoke_job.json"
        real_wait = rx.wait_job
        with mock.patch.object(rx, "wait_job", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.smoke("--no-probe", "--record", str(record))
        first = json.loads(record.read_text())
        with mock.patch.object(rx, "wait_job", side_effect=real_wait), \
                mock.patch.object(rx, "POLL_FIRST_SEC", 0.05), \
                mock.patch.object(rx, "POLL_MAX_SEC", 0.2):
            code, out, err = self.smoke("--no-probe", "--record", str(record))
        self.assertEqual(code, 0, err)
        self.assertIn("site_job_adopted", out)
        self.assertIn(f'"remote_dir": "{first["remote_dir"]}"', out)
        self.assertIn("OK", out)
        self.assertIn("RESULT: PASS", out)
        self.assertEqual([c[0] for c in self.h.calls()].count("sbatch"), 1)
        self.assertFalse(record.exists())

    def test_a_site_the_probe_finds_lacking_runs_no_job(self) -> None:
        bare = _bare_path(self.h.root, without="timeout")
        code, out, _err = self.smoke(SHIM_SSH_PATH=str(bare))
        self.assertEqual(code, 1)
        self.assertIn("probe: missing=['timeout']", out)
        self.assertNotIn("job:", out)


class ScriptTests(unittest.TestCase):

    def test_the_script_is_posix_sh_that_parses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            h = _Harness(tmp)
            script = rx.render_job_script(h.request(platform_probe=("probe", "--x")))
            path = Path(tmp) / "job.sh"
            path.write_text(script)
            self.assertEqual(
                subprocess.run(["sh", "-n", str(path)], check=False).returncode, 0)
        self.assertTrue(script.startswith("#!/bin/sh\n"))
        for prog in rx.REMOTE_EXECUTABLES:
            self.assertIn(f"command -v {prog} ", script)


class ProbeSiteTests(unittest.TestCase):
    """`probe_site` (issue #293, PR-3): the driver's launch-time question to a remote site."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def probe(self, *exes: str, **knobs: str) -> rx.SiteProbe:
        with self.h.env(**knobs):
            return rx.probe_site(self.h.site, exes)

    def test_one_call_answers_the_missing_programs(self) -> None:
        got = self.probe("sh", "zz-no-such-tool", "timeout", "zz-other")
        self.assertEqual(got, rx.SiteProbe(missing=("zz-no-such-tool", "zz-other")))
        calls = self.h.calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:5], ["ssh", *rx.SSH_OPTIONS])
        self.assertEqual(self.probe().missing, ())

    def test_a_site_whose_path_lacks_a_program_reports_it(self) -> None:
        bare = _bare_path(self.h.root, without="timeout")
        self.assertEqual(self.probe("timeout", "sh", SHIM_SSH_PATH=str(bare)).missing,
                         ("timeout",))

    def test_a_site_that_does_not_answer_is_a_remote_execution_error(self) -> None:
        with self.assertRaises(rx.RemoteExecutionError) as ctx:
            self.probe("sh", SHIM_SSH_FAIL=rx.PROBE_MARKER)
        self.assertIn("probe the site", str(ctx.exception))
        self.assertIn("box", str(ctx.exception))

    def test_an_answer_not_in_the_probes_shape_is_refused(self) -> None:
        end = f"echo '{rx.PROBE_MARKER} end'"
        cases = {
            # Each but the first two ends properly, so only its own line can refuse it.
            "no output at all": "true",
            "no end line": f"echo '{rx.PROBE_MARKER} missing sh'",
            "an unknown kind": f"echo '{rx.PROBE_MARKER} weather sunny'; {end}",
            "a program not asked about": f"echo '{rx.PROBE_MARKER} missing zz'; {end}",
            "a line after the end": f"{end}; echo '{rx.PROBE_MARKER} missing sh'",
            "two end lines": f"{end}; {end}",
            "an end with a value": f"echo '{rx.PROBE_MARKER} end now'",
        }
        for what, script in cases.items():
            with self.subTest(what), mock.patch.object(
                    rx, "_ssh", side_effect=lambda *a, _s=script, **k: subprocess.run(
                        ["sh", "-c", _s], capture_output=True, text=True).stdout):
                with self.assertRaises(rx.RemoteExecutionError):
                    rx.probe_site(self.h.site, ("sh",))

    def test_an_unusable_workdir_and_a_timeout_without_kill_are_named(self) -> None:
        blocker = self.h.root / "remote" / "blocker"
        blocker.write_text("a file, so nothing can be made beneath it")
        site = es.Site(site_id="box", executes=("cpu",), host="box",
                       workdir=str(blocker / "jobs"))
        fake = self.h.root / "fake_timeout"
        fake.mkdir()
        (fake / "timeout").write_text('#!/bin/sh\n[ "$1" = -k ] && exit 1\nexec true\n')
        (fake / "timeout").chmod(0o755)
        with self.h.env(SHIM_SSH_PATH=f"{fake}{os.pathsep}{os.environ['PATH']}"):
            got = rx.probe_site(site, ("sh",))
        self.assertEqual(got, rx.SiteProbe(missing=(), problems=(
            "the workdir cannot be made or is not writable",
            "its timeout does not take -k")))
        # A workdir that does not exist yet is made, as the first job would make it.
        fresh = self.h.root / "remote" / "fresh" / "jobs"
        with self.h.env():
            ok = rx.probe_site(es.Site(site_id="box", executes=("cpu",), host="box",
                                       workdir=str(fresh)), ("sh",))
        self.assertEqual(ok.problems, ())
        self.assertTrue(fresh.is_dir())

    def test_an_existing_workdir_that_cannot_be_written_is_named(self) -> None:
        locked = self.h.root / "remote" / "locked"
        locked.mkdir()
        locked.chmod(0o555)
        try:
            # The fixture's premise, asserted rather than assumed: a process that may write
            # anywhere (root) would see this directory as writable.
            self.assertFalse(os.access(locked, os.W_OK), "the fixture needs an unwritable dir")
            with self.h.env():
                got = rx.probe_site(es.Site(site_id="box", executes=("cpu",), host="box",
                                            workdir=str(locked)), ("sh",))
        finally:
            locked.chmod(0o755)
        self.assertEqual(got.problems, ("the workdir cannot be made or is not writable",))

    def test_a_workdir_where_nothing_runs_is_named(self) -> None:
        """A noexec mount, stood in for by a `chmod` that sets no mode: the probe's program is
        then not executable, as it is not on a noexec mount; nothing is left behind."""
        fake = self.h.root / "no_chmod"
        fake.mkdir()
        (fake / "chmod").write_text("#!/bin/sh\nexit 0\n")
        (fake / "chmod").chmod(0o755)
        with self.h.env(SHIM_SSH_PATH=f"{fake}{os.pathsep}{os.environ['PATH']}"):
            got = rx.probe_site(self.h.site, ("sh",))
        self.assertEqual(got.problems,
                         ("a program in the workdir cannot be executed (a noexec mount)",))
        self.assertEqual(list(self.h.workdir.iterdir()), [])
        with self.h.env():
            self.assertEqual(rx.probe_site(self.h.site, ("sh",)).problems, ())
        self.assertEqual(list(self.h.workdir.iterdir()), [])

    def test_a_login_banner_without_a_newline_does_not_hide_a_line(self) -> None:
        """The probe's first line is empty, as the job script's is: a banner printed without a
        newline glues onto it, not onto the first probe line."""
        real = rx._ssh

        def banner(*a, **k):
            return "Last login: somewhere" + real(*a, **k)

        with self.h.env(), mock.patch.object(rx, "_ssh", side_effect=banner):
            got = rx.probe_site(self.h.site, ("zz-no-such-tool", "sh"))
        self.assertEqual(got.missing, ("zz-no-such-tool",))
        # And the banner itself is named: scp fails on a login that prints.
        self.assertEqual(got.problems, (rx.STARTUP_OUTPUT_PROBLEM,))

    def test_startup_output_is_not_read_as_a_probe_line_and_is_named(self) -> None:
        with mock.patch.object(rx, "_ssh", return_value=(
                f"Welcome\n{rx.PROBE_MARKER} missing sh\n{rx.PROBE_MARKER} end\nbye\n")):
            self.assertEqual(rx.probe_site(self.h.site, ("sh",)),
                             rx.SiteProbe(missing=("sh",),
                                          problems=(rx.STARTUP_OUTPUT_PROBLEM,)))
        # Empty lines are not output: the probe prints one itself.
        with mock.patch.object(rx, "_ssh", return_value=f"\n\n{rx.PROBE_MARKER} end\n"):
            self.assertEqual(rx.probe_site(self.h.site, ("sh",)).problems, ())

    def test_a_login_that_prints_is_named_through_the_transport(self) -> None:
        fake = self.h.root / "chatty"
        fake.mkdir()
        # A startup file's echo, stood in for by an `sh` that prints before it runs the script.
        real_sh = shutil.which("sh")
        (fake / "sh").write_text(f"#!{real_sh}\necho 'Welcome to the site'\nexec {real_sh} \"$@\"\n")
        (fake / "sh").chmod(0o755)
        with self.h.env(SHIM_SSH_PATH=f"{fake}{os.pathsep}{os.environ['PATH']}"):
            got = rx.probe_site(self.h.site, ("sh",))
        self.assertEqual(got.problems, (rx.STARTUP_OUTPUT_PROBLEM,))

    def test_a_malformed_request_is_refused_before_any_call(self) -> None:
        local = es.Site(site_id="local", executes=("cpu",))
        with self.h.env():
            with self.assertRaises(ValueError):
                rx.probe_site(local, ("sh",))
            for bad in ("a b", "$(x)", "-v", "../sh", ""):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    rx.probe_site(self.h.site, (bad,))
        self.assertEqual(self.h.calls(), [])


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


class BuildShapeTests(unittest.TestCase):
    """What a build at a site needs of the executor (issue #333): the recorded argv in local
    paths, the programs a command runs beyond its argv[0], and the toolchain's version read
    at the site by the rule the server reads this host's by."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self) -> None:
        _reap_shim_jobs(self._tmp.name)
        self._tmp.cleanup()

    def _build(self, **kw) -> rx.CommandSpec:
        c = self.h.command("build", ("sh", "-c", f"echo built > {self.h.job}/bin/out"),
                           cwd="src", tool="compile_project")
        return dataclasses.replace(c, **kw)

    def test_record_argv_is_the_entrys_command_and_the_site_argv_its_remote_command(self) -> None:
        local = ("make", "-j2", f"OBJDIR={self.h.local}/obj", "BIN=out")
        build = self._build(record_argv=local)
        result = self.h.run(self.h.request(build, dirs=("bin",)))
        (res,) = result.results
        (entry,) = self.h.log_entries("build")
        self.assertEqual(res["command"], list(local))
        self.assertEqual(entry["command"], list(local))
        self.assertEqual(entry["executed_command"], shlex.join(local))
        self.assertEqual(entry["site"]["remote_command"], list(build.argv))
        self.assertEqual(entry["tool_name"], "compile_project")
        self.assertEqual((result.collected / "bin" / "out").read_text(), "built\n")

    def test_without_record_argv_the_entry_writes_shipped_paths_back_as_before(self) -> None:
        self.h.run(self.h.request())
        (entry,) = self.h.log_entries("run")
        self.assertEqual(entry["command"][0], str(self.h.runner))

    def test_a_required_program_the_site_cannot_find_is_the_hosts_failure(self) -> None:
        """A build system whose compiler is missing exits with its own failure status, which
        would read as the source's content failure; the script refuses before the command."""
        request = self.h.request(self._build(), dirs=("bin",),
                                 required_programs=("no-such-compiler-zz",))
        with self.assertRaisesRegex(rx.RemoteExecutionError,
                                    "ssh exited 4.*no-such-compiler-zz is missing or not "
                                    "executable"):
            self.h.run(request)
        self.assertEqual(self.h.log_entries("build"), [])
        self.assertFalse((Path(self.h.job) / rx.CONTROL_DIR / "build.stdout").exists(),
                         "the command did not run")

    def test_a_required_program_that_is_not_an_executable_file_is_the_hosts_failure(self) -> None:
        plain = self.h.root / "plain-compiler"
        plain.write_text("#!/bin/sh\n")
        plain.chmod(0o644)
        request = self.h.request(self._build(), dirs=("bin",), required_programs=(str(plain),))
        with self.assertRaisesRegex(rx.RemoteExecutionError, "ssh exited 4"):
            self.h.run(request)
        self.assertFalse((Path(self.h.job) / rx.CONTROL_DIR / "build.stdout").exists())

    def test_a_required_program_the_site_has_lets_the_command_run(self) -> None:
        cc = _script(self.h.root / "fake-cc", "exit 0\n")
        result = self.h.run(self.h.request(self._build(), dirs=("bin",),
                                           required_programs=("sh", str(cc))))
        self.assertTrue(result.results[0]["ok"])

    def _version(self, body: str) -> str | None:
        probe = _script(self.h.root / f"probe{len(list(self.h.root.glob('probe*')))}", body)
        result = self.h.run(self.h.request(self._build(), dirs=("bin",),
                                           toolchain_probe=(str(probe), "--version")))
        shutil.rmtree(self.h.local / "tmp")
        return result.toolchain_version

    def test_the_toolchain_version_is_read_by_the_servers_rule(self) -> None:
        """The same answer `_syntax_compiler_version` gives for the same program, over the
        shapes that rule distinguishes: a versioned line after a name line, no versioned line,
        the answer on stderr only, a non-zero exit (read anyway), leading blank lines, and no
        answer at all."""
        server = rx.build_runtime
        cases = {
            # Digits before the versioned line, undotted, as a real driver's copyright line
            # carries them: a rule reading "a digit" instead of "a dotted version" picks it.
            "a name line first": (("echo 'Driver Name'; echo 'Copyright (c) 2005-2024 X'; "
                                   "echo 'release 12.4, V12.4.131'; echo 'tail 9.9'\n"),
                                  "release 12.4, V12.4.131"),
            "blank stdout, a version on stderr": "echo; echo; echo 'cc 1.2' >&2\n",
            "no dotted version": "echo 'toolchain unknown'; echo second\n",
            "stderr only": "echo 'tool 3.2.1' >&2\n",
            "non-zero exit": "echo 'tool 7.1'; exit 3\n",
            "leading blank lines": "echo; echo '   '; echo '  first line'\n",
            "no answer": "exit 0\n",
        }
        for name, case in cases.items():
            body, expected = case if isinstance(case, tuple) else (case, None)
            with self.subTest(name):
                got = self._version(body)
                local = _script(self.h.root / "local-probe", body)
                server._syntax_compiler_version.cache_clear()
                self.assertEqual(got, server._syntax_compiler_version((str(local), "--version")))
                if expected is not None:
                    self.assertEqual(got, expected)
        self.assertIsNone(self._version("exit 0\n"))

    def test_a_probe_that_cannot_start_or_finish_answers_nothing(self) -> None:
        """`timeout`'s own codes are not the program's answer: its message on 127 would
        otherwise be recorded as the version."""
        result = self.h.run(self.h.request(self._build(), dirs=("bin",),
                                           toolchain_probe=("no-such-compiler-zz", "--version")))
        self.assertIsNone(result.toolchain_version)
        shutil.rmtree(self.h.local / "tmp")
        for rc in (124, 126, 127, 137):
            with self.subTest(rc=rc):
                self.assertIsNone(self._version(f"echo 'late 1.2'; exit {rc}\n"))

    def test_the_status_of_the_run_whose_answer_is_read_decides(self) -> None:
        """The stderr fallback runs the probe a second time; that run's timeout, not the first
        run's clean exit, decides whether its answer is one."""
        marker = self.h.root / "second-run"
        body = (f"if [ -e {marker} ]; then echo 'partial 1.2' >&2; exit 124; fi\n"
                f": > {marker}; exit 0\n")
        self.assertIsNone(self._version(body))

    def test_a_probe_that_hangs_is_bounded_and_answers_nothing(self) -> None:
        with mock.patch.object(rx, "PROBE_TIMEOUT_SEC", 0.2):
            self.assertIsNone(self._version("echo 'tool 1.2' >&2; exec tail -f /dev/null\n"))

    def test_no_probe_prints_no_toolchain_line(self) -> None:
        result = self.h.run(self.h.request())
        self.assertIsNone(result.toolchain_version)
        self.assertNotIn(rx.TOOLCHAIN_KEY, rx.render_job_script(self.h.request()))

    def test_a_toolchain_line_that_is_not_one_is_refused(self) -> None:
        probe = _script(self.h.root / "probe", "echo 'tool 1.2'\n")
        line = rf"^({rx.PLATFORM_MARKER} {rx.TOOLCHAIN_KEY} .*)$"
        for sub, pattern in (([line, r"\1\n\1"], "2 toolchain lines, not 1"),
                             ([line, ""], "0 toolchain lines, not 1")):
            with self.subTest(pattern):
                h = _Harness(tempfile.mkdtemp(dir=self._tmp.name))
                build = dataclasses.replace(self._build(), cwd=f"{h.job}/src")
                with self.assertRaisesRegex(rx.RemoteExecutionError, pattern):
                    h.run(h.request(build, dirs=("bin",),
                                    toolchain_probe=(str(probe), "--version")),
                          SHIM_SSH_SUB=json.dumps(sub))
                self.assertEqual(h.log_entries("build"), [])
        # And one that arrives for a request that carries no probe.
        with self.assertRaisesRegex(rx.RemoteExecutionError, "1 toolchain lines, not 0"):
            self.h.run(self.h.request(), SHIM_SSH_SUB=json.dumps(
                [rf"^({rx.PLATFORM_MARKER} node .*)$",
                 rf"\1\n{rx.PLATFORM_MARKER} {rx.TOOLCHAIN_KEY} forged 1.0"]))

    def test_the_toolchain_probe_is_inside_a_scheduled_jobs_time_after_its_start_line(
            self) -> None:
        """Run in the job, the probe asks the node the build runs on; it may run twice (its
        stderr is read when its stdout is empty), so the time limit covers two probes, and it
        runs after the start line, which would otherwise count its time as queue wait."""
        h = SchedulerTests._slurm(_Harness(tempfile.mkdtemp(dir=self._tmp.name)),
                                  queue_timeout_sec=None)
        probe = _script(h.root / "probe", "echo 'tool 4.5'\n")
        build = dataclasses.replace(self._build(), cwd=f"{h.job}/src")
        request = h.request(build, dirs=("bin",), toolchain_probe=(str(probe), "--version"))
        result = h.run(request)
        self.assertEqual(result.toolchain_version, "tool 4.5")
        (sbatch,) = [c for c in h.calls() if c[0] == "sbatch"]
        wall = build.timeout_sec + rx.KILL_AFTER_SEC + rx.TRANSPORT_GRACE_SEC \
            + 2 * rx.PROBE_TIMEOUT_SEC
        self.assertIn(f"--time={-(-wall // 60)}", sbatch)
        script = rx.render_job_script(request)
        self.assertLess(script.index(f"{rx.START_MARKER} "), script.index(str(probe)))

if __name__ == "__main__":
    unittest.main()

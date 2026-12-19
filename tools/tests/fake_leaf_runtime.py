"""Run the host CLI calls of a scripted routing scenario in one dedicated test process.

Each command still runs its CLI parser, checks, writes and JSON/error path. The
worker is private to one fake_leaf.run. Its stdin pipe closes when the driver
exits, including when a resume test deliberately kills the driver with os._exit.
"""
from __future__ import annotations

import copy
import io
import json
import subprocess
import sys
import threading
import traceback
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = str(ROOT / "tools/orchestration_runtime.py")
VALIDATOR = str(ROOT / "tools/validate_pipeline_semantics.py")


def reuse_fixture_yaml():
    """Repeated gates read the same fixture text. Return a fresh document on each read."""
    from tools import yaml_cache

    load_text = lru_cache(maxsize=128)(yaml_cache.safe_load)

    def read(stream):
        if hasattr(stream, "read"):
            stream = stream.read()
        return copy.deepcopy(load_text(stream))

    return patch.object(yaml_cache, "safe_load", read)


def _unchanged_harness(compute):
    """Routing fixtures start with a certified harness and never edit it.

    The dependency-regeneration test runs with regular commands. Within a
    routing run, ask the real readiness check once per spec and target.
    """
    ready = {}

    def compute_once(repo_root, spec_ref, *, target=None):
        key = (repo_root, spec_ref, target.sha256 if target else None)
        if key not in ready:
            ready[key] = compute(repo_root, spec_ref, target=target)
        return copy.deepcopy(ready[key])

    return compute_once


def _install_routing_fixtures(orchestration_runtime) -> None:
    orchestration_runtime._compute_dep_readiness = _unchanged_harness(
        orchestration_runtime._compute_dep_readiness)
    # The scripted provider always answers locally. Exercise the preflight
    # record and its launch gates using the same checks as the replay fixture.
    from tools.tests.orchestration_fixtures import claude_launch_checks

    probe = orchestration_runtime.probe_execution_platform

    def probe_scripted(**kwargs):
        if kwargs["backend"] != "claude":
            return probe(**kwargs)
        return {"status": "pass", "backend": "claude", "probe_command": "claude",
                "sandbox_runtime": "bwrap", "sandbox_enforced": True,
                "can_launch_step_agents": True, "can_launch_substep_agents": True,
                "checks": claude_launch_checks()}

    orchestration_runtime.probe_execution_platform = probe_scripted


def apply_versions() -> None:
    """Each name of `tools/leaf_contract.py` the run's script maps under `versions` takes that
    value in this process (issue #816 stage D-2: a changed transformation, in the driver and in
    the host CLI worker alike)."""
    import os

    from tools import leaf_contract
    script = json.loads(os.environ.get("FAKE_LEAF_SCRIPT") or "{}")
    for name, value in (script.get("versions") or {}).items():
        if not hasattr(leaf_contract, name):
            raise AttributeError(f"tools.leaf_contract has no {name}")
        setattr(leaf_contract, name, value)


def _serve() -> None:
    sys.path.insert(0, str(ROOT))
    from tools import orchestration_runtime, validate_pipeline_semantics

    apply_versions()

    if "--routing" in sys.argv[1:]:
        _install_routing_fixtures(orchestration_runtime)
    commands = {RUNTIME: orchestration_runtime.main, VALIDATOR: validate_pipeline_semantics.main}
    requests, replies = sys.stdin, sys.stdout
    for line in requests:
        argv, stdin = json.loads(line)
        sys.argv = argv
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr), patch.object(sys, "stdin", io.StringIO(stdin)):
            try:
                code = commands[argv[0]](argv[1:])
            except SystemExit as exc:
                code = exc.code
            except Exception:  # noqa: BLE001 -- an uncaught CLI exception exits with a traceback
                traceback.print_exc()
                code = 1
        print(json.dumps([code, stdout.getvalue(), stderr.getvalue()]), file=replies, flush=True)


@contextmanager
def reuse_host_interpreter(*, routing: bool):
    run = subprocess.run
    lock = threading.Lock()
    worker = None
    context = None
    with ExitStack() as children:
        def run_command(argv, *args, **kwargs):
            nonlocal worker, context
            if (not isinstance(argv, list) or len(argv) < 2 or argv[0] != "python3"
                    or argv[1] not in (RUNTIME, VALIDATOR) or args
                    or not kwargs.get("text") or not kwargs.get("capture_output")
                    or kwargs.get("check") or "timeout" in kwargs):
                return run(argv, *args, **kwargs)
            cwd, env = kwargs["cwd"], kwargs["env"]
            with lock:
                if context != (cwd, env):
                    # A new Project or node can have another TMPDIR, module search
                    # path, or other setting read just once at interpreter startup.
                    children.close()
                    worker = children.enter_context(subprocess.Popen(
                        [argv[0], __file__, *(["--routing"] if routing else [])],
                        cwd=cwd, env=env, text=True,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE))
                    children.callback(worker.stdin.close)
                    context = (cwd, env.copy())
                worker.stdin.write(json.dumps([argv[1:], kwargs.get("input") or ""]) + "\n")
                worker.stdin.flush()
                reply = worker.stdout.readline()
                if not reply:
                    raise RuntimeError("the scripted scenario's host CLI worker exited")
            code, stdout, stderr = json.loads(reply)
            return subprocess.CompletedProcess(argv, code, stdout, stderr)

        with patch.object(subprocess, "run", run_command):
            yield


if __name__ == "__main__":
    with reuse_fixture_yaml():
        _serve()

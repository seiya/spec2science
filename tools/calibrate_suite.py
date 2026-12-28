#!/usr/bin/env python3
"""Calibrate a node's private verification suite for one target (issue #788 §2).

    python3 ../tools/calibrate_suite.py <spec_ref> --target <target_id> [--force]

Run in the Project root, as `run_workflow.py` is. The node must declare a suite
(`<spec_ref>/verification/`, `tools/private_suite.py`) and hold a certified IR: the suite is
checked against that IR, and each control's bundle is built against the dependency closure a
Generate of the node binds now and scored on the suite's cases
(`Conductor.calibrate_private_suite`). No candidate, no Build and no LLM are involved.

The calibration is kept under its key in `workspace/private_suites/`; a second call with the
same inputs prints the kept record unless `--force`. The key holds what the outcome is
computed from, not the state of the host or of the site: a calibration that failed for a cause
outside it (a broken compiler install, a sandbox that would not start) is read back as well until
`--force`.

One JSON line is printed: the record's summary — `status` `calibrated` or `not_calibrated`,
`kept` (true when the record was read back rather than computed by this call) and
`calibrated_at_utc` among it — or the refusal, `{"status": "refused", "reason", "detail"}`.
The reasons: `spec_ref_unresolved`; `private_suite_not_declared` (no `verification/`
directory); a target or site reason (`target_required` and the other reasons of
`tools/target_profile.py`, `sites_config_invalid`); `certified_ir_missing`;
`private_suite_unconfined` (a remote site that does not declare `confine`, a device class at the
local site); `private_suite_invalid` (the suite does not load or check, its findings in `detail`); `derivation_inputs_unresolvable`;
`private_suite_error` (a host precondition of the build, the job at a remote site failing for a
cause of the site or the transport, or the host failing to keep the record). Exit 0 when the suite is calibrated, 1 when it is not, 2 when refused.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from tools import private_suite as _probe  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover - direct CLI execution
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import private_suite


class CalibrationRefused(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def calibrate(repo_root: Path, spec_ref: str, target_id: str | None, *,
              force: bool = False) -> dict[str, Any]:
    """The calibration record of `spec_ref`'s suite for the target, with `kept` (read back
    rather than computed by this call), or `CalibrationRefused`."""
    from tools.execution_sites import SitesConfigError, load_sites
    from tools.host_execution import LOCAL_SITE
    from tools.orchestration_runtime import (
        DerivationInputsUnresolvable,
        _certified_interface_candidate,
        _certified_ir_candidate,
    )
    from tools.target_profile import TargetProfileError, resolve_run_target
    from tools.workflow_conductor import Conductor, NodeRefs, resolve_node

    try:
        node_key, spec_path = resolve_node(repo_root, spec_ref)
    except ValueError as exc:
        raise CalibrationRefused("spec_ref_unresolved", str(exc)) from exc
    if not private_suite.declared(repo_root / spec_path):
        raise CalibrationRefused(
            "private_suite_not_declared",
            f"{spec_path} has no {private_suite.SUITE_DIR}/ directory")
    try:
        target = resolve_run_target(repo_root, target_id, node_key=node_key,
                                    until_phase="validate")
        sites = load_sites(repo_root)
    except TargetProfileError as exc:
        raise CalibrationRefused(exc.reason, exc.detail) from exc
    except SitesConfigError as exc:
        raise CalibrationRefused("sites_config_invalid", str(exc)) from exc
    ir_id = _certified_ir_candidate(repo_root, node_key, spec_ref=spec_path)
    if not ir_id:
        raise CalibrationRefused(
            "certified_ir_missing",
            f"{node_key} has no certified IR to check the suite against: run the workflow "
            f"to TestContract first")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"calibrate_{stamp}_{uuid.uuid4().hex[:8]}"
    conductor = Conductor(
        repo_root=repo_root, orchestration_id=run_id, orchestration_agent_run_id=run_id,
        env=dict(os.environ), target_profile=target,
        site=sites.site_for(target.target_id), local_site=sites.sites.get(LOCAL_SITE))
    refs = NodeRefs(node_key=node_key, spec_path=spec_path, ir_id=ir_id,
                    pipeline_id=run_id, target_id=target.target_id,
                    # The published surface a language's interface header is rendered from. The
                    # certified IR above is keyed on this interface, so there is one.
                    interface_id=_certified_interface_candidate(
                        repo_root, node_key, spec_ref=spec_path))
    unconfined = conductor._private_suite_unconfined()
    if unconfined is not None:
        # Asked first: such a target is not scored at all (#788 Q6 a), whatever its suite says.
        raise CalibrationRefused("private_suite_unconfined", unconfined)
    try:
        suite, private = conductor._private_suite_checked(refs)
    except private_suite.PrivateSuiteError as exc:
        raise CalibrationRefused("private_suite_invalid", "; ".join(exc.findings)) from exc
    try:
        record = conductor.calibrate_private_suite(refs, run_id, suite, private, force=force)
    except DerivationInputsUnresolvable as exc:
        raise CalibrationRefused("derivation_inputs_unresolvable", str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        # A host precondition of the build (the closure's staging, the runner's render), or
        # the host failing to write the record: refused, so exit 1 stays "not calibrated".
        raise CalibrationRefused("private_suite_error", str(exc)) from exc
    # Read back when the record is another call's: each call has its own agent-run id.
    return {**record, "kept": record.get("agent_run_id") != run_id}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Calibrate a node's private verification suite for one target.",
        epilog="The printed record, the refusal reasons and the exit status are stated in "
               "the module docstring of tools/calibrate_suite.py.")
    parser.add_argument("spec_ref")
    parser.add_argument("--target", default=None,
                        help="the target id (required while more than one is declared)")
    parser.add_argument("--force", action="store_true",
                        help="calibrate again even when a record of the same key is kept")
    parser.add_argument("--repo-root", default=".",
                        help="the Project root (default: the working directory)")
    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    try:
        record = calibrate(repo_root, args.spec_ref, args.target, force=args.force)
    except CalibrationRefused as exc:
        print(json.dumps({"status": "refused", "reason": exc.reason, "detail": exc.detail},
                         ensure_ascii=False))
        return 2
    print(json.dumps({
        "status": "calibrated" if record["ok"] else "not_calibrated",
        "kept": bool(record.get("kept")),
        "calibrated_at_utc": record.get("calibrated_at_utc"),
        "node_key": record["node_key"], "target_id": record["target_id"],
        "calibration_key": record["calibration_key"],
        "record": str(private_suite.calibration_path(
            repo_root, _safe(record["node_key"]),
            record["target_id"], record["calibration_key"]).relative_to(repo_root)),
        "findings": record["findings"],
        "controls": {c["id"]: {"stage": c.get("stage"), "unmet": c.get("unmet")}
                     for c in record["controls"]},
    }, ensure_ascii=False))
    return 0 if record["ok"] else 1


def _safe(node_key: str) -> str:
    from tools.workflow_conductor import node_key_safe
    return node_key_safe(node_key)


if __name__ == "__main__":
    sys.exit(main())

"""What the host does with one execution shape's run directory around its runs: the second
pass's set-up and outcome, and the host verdict over the shape's captures.

The callers own the runs: which commands, in which order, where (`Validate.execute`,
`Conductor._execute_inproc`, runs every shape of a binary, locally or at a remote site). What
is here is per shape and runs no process — it reads the shape's directory and the IR, and lays
out or moves files — so a second caller that runs the same cases evaluates them the way
`Validate.execute` does (issue #788 §1).

- `prepare_restart`: before the second pass, the shape's continuation case files, written
  from its OWN restart points, and its `restart/` directory laid out (issue #632).
- `fold_continuation`: after the second pass, each continuation checked to have started where
  it was told to and its captures merged into the shape's own capture directory, or the cause
  it failed for.
- `merge_continuation_captures`: that merge.
- `shape_verdict`: the host's verdict over a shape's captures, per test (issue #582).
"""
from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

from tools import capture_store
from tools.primary_evidence import (
    RESTART_DIRNAME,
    ContinuationFile,
    continuation_start_violation,
    restart_point_reader,
    write_continuation_inputs,
)


def prepare_restart(ir: dict[str, Any], ir_spec: Path, shape_dir: Path,
                    run_raw_dirs: Sequence[Sequence[str]], output_format: str
                    ) -> tuple[list[ContinuationFile], dict[str, str]]:
    """Write the shape's continuation files and lay out its `restart/` directory: the case files
    (`write_continuation_inputs`, from the shape's own restart points), a copy of the IR beside
    them and the pre-created capture directories. Returns the files written and the refused
    continuations with their reasons.

    The directory starts empty: the first pass ran with the shape directory read-write, and a
    capture it left under `restart/` in a continuation's name would be moved as that
    continuation's own (issue #788 §1)."""
    rdir = shape_dir / RESTART_DIRNAME
    if rdir.is_dir() and not rdir.is_symlink():
        shutil.rmtree(rdir)
    elif rdir.exists() or rdir.is_symlink():
        rdir.unlink()
    files, refused = write_continuation_inputs(
        ir, shape_dir, restart_point_reader(shape_dir, output_format))
    for raw_dir in run_raw_dirs:
        rdir.joinpath(*raw_dir).mkdir(parents=True, exist_ok=True)
    shutil.copy2(ir_spec, rdir / "spec.ir.yaml")
    return files, refused


class ContinuationOutcome(NamedTuple):
    """One shape's second pass, folded: a row per continuation file (`case_id`, `base`,
    `step`, `command_id`, `ok`, and `start_check` when it exited 0 but did not count), the cause
    of every continuation that does not count (the refused ones included), and the first one
    whose process did not exit 0 with its result (None when it did not run), or None."""
    rows: list[dict[str, Any]]
    causes: dict[str, str]
    failed: tuple[str, dict[str, Any] | None] | None


def fold_continuation(ir: dict[str, Any], shape_dir: Path, files: Sequence[ContinuationFile],
                      refused: dict[str, str], results: Sequence[dict[str, Any] | None],
                      output_format: str) -> ContinuationOutcome:
    """The second pass's outcome for one shape (issue #632). ``results`` holds, in the order of
    ``files``, each continuation's run result; a missing one did not run. Each continuation that
    exited 0 is checked to have started where it was told to (`continuation_start_violation`)
    before its captures are merged into the shape's own capture directory; one that fails the
    check, or whose restart point was refused, is not merged, so its captures are absent and the
    run fails closed with its OWN cause. A continuation whose process did not exit 0 is a cause
    too, and the first such one is the outcome's `failed`."""
    rdir = shape_dir / RESTART_DIRNAME
    causes = dict(refused)
    rows: list[dict[str, Any]] = []
    failed: tuple[str, dict[str, Any] | None] | None = None
    for index, cf in enumerate(files):
        res = results[index] if index < len(results) else None
        row: dict[str, Any] = {"case_id": cf.case_id, "base": cf.base, "step": cf.step,
                               "command_id": res.get("command_id") if res else None,
                               "ok": bool(res and res.get("ok"))}
        if not row["ok"]:
            if failed is None:
                failed = (cf.case_id, res)
            causes[cf.case_id] = "its process did not exit 0"
        else:
            why = continuation_start_violation(ir, rdir, cf, output_format)
            if why is None:
                why = merge_continuation_captures(rdir, shape_dir, cf.case_id, output_format)
            if why is not None:
                causes[cf.case_id] = why
                row["start_check"] = why
        rows.append(row)
    return ContinuationOutcome(rows, causes, failed)


def merge_continuation_captures(restart_dir: Path, shape_dir: Path,
                                case_id: str, output_format: str) -> str | None:
    """Move continuation ``case_id``'s captures from its shape's `restart/` directory into
    the shape's own capture directory (issue #632): exactly the files the target's capture
    store names for the case (`move_case`: its final, initial and series records and its
    samples) and no other file, so the captures of another continuation
    that failed its start check stay behind whatever its id (`<C>__x` included). Any capture
    of the case that the first pass wrote is refused, not only a name the move would
    overwrite: a first-pass final record beside a continuation that wrote only its initial one
    would be read as the continuation's result (issue #788 §1). None when every file moved,
    else the reason, and nothing is moved."""
    store = capture_store.store(output_format)
    dst = capture_store.snapshot_dir(shape_dir)
    written = store.case_paths(dst, case_id)
    if written:
        return (f"the first pass wrote a capture of continuation {case_id!r} "
                f"({written[0].relative_to(dst).as_posix()})")
    reason = store.move_case(capture_store.snapshot_dir(restart_dir), dst, case_id)
    return None if reason is None else str(reason)


def shape_verdict(ir: dict[str, Any], shape_dir: Path,
                  output_format: str) -> dict[str, Any] | None:
    """The host's verdict over one execution shape's captures, as `{self_verdict, per_test:
    {test_id: status}}` (issue #582, D6), or None when it cannot be evaluated at all (a
    malformed test or predicate; a capture that is absent or unreadable is a structural record
    of that test, whose status then differs from a shape that captured it)."""
    from tools.primary_evidence import evaluate_primary_predicates
    from tools.verdict_evaluator import evaluate_verdict
    io_contract = (ir.get("io_contract") or {}) if isinstance(ir, dict) else {}
    try:
        doc = evaluate_verdict(io_contract.get("tests"),
                               evaluate_primary_predicates(
                                   ir, shape_dir, output_format=output_format))
    except Exception:  # noqa: BLE001 - as `_evaluate_execute_verdict`: a malformed IR is a named
        # outcome, never a transport fail_closed (`target_cases: 5` raises TypeError).
        return None
    if not doc["per_test"]:
        return None
    return {"self_verdict": doc["self_verdict"],
            "per_test": {t["test_id"]: t["status"] for t in doc["per_test"]}}

"""A scratch FRAMEWORK root for rows that break a framework document (issue #705).

The leaf context builders read the framework's own documents — the phase contracts, the IR
examples, the runner-output contract — under `FRAMEWORK_ROOT`, never under the Project root. A
row whose subject is "this framework document missing / unreadable / altered makes the builder
raise" therefore cannot break a copy inside its scratch Project: production would read the real
file and the row would observe nothing. Such a row calls `scratch_framework_root`, which copies
the real documents into a fresh directory, points `tools.workflow_conductor.FRAMEWORK_ROOT` at it
for the rest of the test, and returns it for the row to break.

A scratch Project, in turn, holds no framework file at all, so a builder that went back to
reading one through the Project root fails its row.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tools.workflow_conductor as wc
from tools.framework_root import FRAMEWORK_ROOT as REAL_FRAMEWORK_ROOT

#: The framework documents the leaf context builders read under `FRAMEWORK_ROOT`.
FRAMEWORK_DOCUMENTS: tuple[str, ...] = (
    "docs/workflow/phases/phase_01_test_contract.md",
    "docs/workflow/phases/phase_01_test_contract_ir_schema.md",
    "docs/workflow/phases/phase_01_test_contract_gates.md",
    "docs/workflow/phases/phase_01_test_contract_verify.md",
    "docs/workflow/RUNNER_OUTPUT_CONTRACT.md",
    "docs/workflow/phases/phase_02_generate.md",
)

#: The parts of the test_contract phase contract (issue #754): every `phase_01_test_contract*.md` under the
#: real framework's `docs/workflow/phases/`, repo-relative, sorted. Derived by `glob` so that no
#: test hand-lists the parts; `test_derivation_transformation_drift` holds this set equal to the
#: documents the producer is seeded and the compile digest covers.
TEST_CONTRACT_CONTRACT_PARTS: tuple[str, ...] = tuple(
    sorted(
        p.relative_to(REAL_FRAMEWORK_ROOT).as_posix()
        for p in (REAL_FRAMEWORK_ROOT / "docs/workflow/phases").glob("phase_01_test_contract*.md")
    )
)


def test_contract_contract_text() -> str:
    """The texts of `TEST_CONTRACT_CONTRACT_PARTS`, joined. A test whose subject is "the compile
    contract states X (once)" reads this, so a count over it still means "in the contract"."""
    return "\n".join(
        (REAL_FRAMEWORK_ROOT / rel).read_text(encoding="utf-8") for rel in TEST_CONTRACT_CONTRACT_PARTS
    )


def scratch_framework_root(test: unittest.TestCase) -> Path:
    """A fresh directory holding copies of the real `FRAMEWORK_DOCUMENTS`, patched in as
    `wc.FRAMEWORK_ROOT` until `test` ends. Each call makes a new root and a new patch, so a row
    that breaks one document per `subTest` calls it once per subtest."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    for rel in FRAMEWORK_DOCUMENTS:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REAL_FRAMEWORK_ROOT / rel, dst)
    patcher = mock.patch.object(wc, "FRAMEWORK_ROOT", root)
    patcher.start()
    test.addCleanup(patcher.stop)
    return root

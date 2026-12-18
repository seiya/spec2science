#!/usr/bin/env python3
"""Every whole-string `pattern` under `spec/schema/` uses the portable anchor that
`spec/schema/SCHEMA.md` requires.

The file held three rows from the 2026-08-10 documentation audit (issue #479); the other two —
the bundle example in `docs/workflow/CODEGEN_BUNDLE_CONTRACT.md` and the retired-name walk over
the documents and the CLI help — only checked that a document agrees with code and were deleted
in stage 3 of the test-suite trim (`docs/DEVELOPMENT.md` §Test suite budget).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Iterator


REPO_ROOT = Path(__file__).resolve().parents[2]


def _schema_patterns(node: object, path: str = "") -> Iterator[tuple[str, str]]:
    """Every `pattern` string under `node`, with the JSON path of the object that holds it."""
    if isinstance(node, dict):
        if isinstance(node.get("pattern"), str):
            yield path or "/", node["pattern"]
        for key, value in node.items():
            yield from _schema_patterns(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _schema_patterns(item, f"{path}/{index}")


#: Patterns that are not whole-string patterns, so `spec/schema/SCHEMA.md`'s anchor rule does not
#: govern them. Keyed by (schema path relative to `spec/schema/`, JSON path of the holder).
_ANCHOR_EXEMPT: dict[tuple[str, str], str] = {
    # A contains-a-non-space check (a blank constraint is refused); pinned by test_target_profile.
    ("targets/target_profile.schema.json",
     "/properties/harness/properties/version_constraint"): r"\S",
}

#: The number of `pattern` values the walk must reach (measured 2026-10-14: codegen_bundle 10,
#: harness_capabilities 2, target_profile 3, shape_expr 3). Exact, so a walker that skips a
#: directory or a schema file fails; adding a pattern updates this number. Issue #690 added the
#: target profile's harness id (2026-11-19), so target_profile has 4.
_EXPECTED_PATTERN_COUNT = 16


def anchor_problem(pattern: str) -> str | None:
    """Why `pattern` breaks the whole-string anchor rule of `spec/schema/SCHEMA.md`, or None.
    An escaped `\\$` is a literal dollar, not an anchor, and is allowed."""
    for token in ("$", r"\A", r"\Z"):
        if token in pattern.replace("\\\\", "").replace("\\$", ""):
            return f"contains {token!r}"
    if not (pattern.startswith("^") and pattern.endswith(r"(?![\s\S])")):
        return "must anchor with '^' … '(?![\\s\\S])'"
    return None


class SchemaAnchorTest(unittest.TestCase):
    def test_the_anchor_rule_on_synthetic_patterns(self) -> None:
        self.assertIsNone(anchor_problem(r"^[a-z]+(?![\s\S])"))
        self.assertIsNone(anchor_problem(r"^\$[a-z]+(?![\s\S])"))  # a literal dollar
        # The token probes keep both ends right, so only the token clause can refuse them.
        for bad in (r"^[a-z]+$", r"^[a-z]+", r"[a-z]+(?![\s\S])", r"^[a-z]+$(?![\s\S])",
                    r"^[a-z]+\\$(?![\s\S])",  # an escaped backslash, then the anchor
                    r"^\A[a-z]+(?![\s\S])", r"^[a-z]+\Z(?![\s\S])"):
            with self.subTest(pattern=bad):
                self.assertIsNotNone(anchor_problem(bad))

    def test_every_schema_pattern_uses_the_portable_anchor(self) -> None:
        # `^` … `(?![\s\S])`, not `^` … `$`: under Python regex `$` also matches before a
        # trailing newline (the jsonschema library applies the pattern with re.search), while
        # `\A` / `\Z` are invalid in ECMA-262 (Ajv). The rule is `spec/schema/SCHEMA.md`'s.
        schema_root = REPO_ROOT / "spec" / "schema"
        schema_files = sorted(schema_root.rglob("*.json"))
        self.assertTrue(schema_files, f"no schema found under {schema_root}")
        found = 0
        exempt_seen: dict[tuple[str, str], str] = {}
        for schema_file in schema_files:
            rel = schema_file.relative_to(schema_root).as_posix()
            per_file = 0
            for holder, pattern in _schema_patterns(
                    json.loads(schema_file.read_text(encoding="utf-8"))):
                per_file += 1
                if (rel, holder) in _ANCHOR_EXEMPT:
                    exempt_seen[(rel, holder)] = pattern
                    continue
                with self.subTest(schema=rel, holder=holder, pattern=pattern):
                    self.assertIsNone(
                        anchor_problem(pattern),
                        f"{rel}{holder}: {pattern!r} (spec/schema/SCHEMA.md). A pattern that is "
                        "deliberately not whole-string goes in _ANCHOR_EXEMPT with its reason.")
            found += per_file
        # No per-file floor: a schema with no pattern (enum-only) is legitimate.
        self.assertEqual(found, _EXPECTED_PATTERN_COUNT,
                         "the number of `pattern` values under spec/schema changed; after "
                         "checking the walk reached every schema, update _EXPECTED_PATTERN_COUNT")
        # The exemption names a pattern that still exists, spelled as exempted.
        self.assertEqual(exempt_seen, _ANCHOR_EXEMPT)


if __name__ == "__main__":
    unittest.main()

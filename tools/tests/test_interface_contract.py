"""Compile's composition of `interface.yaml` (`tools/interface_contract.py`, issue #816)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import tools.workflow_conductor as wc
from tools.interface_contract import InterfaceError, compose_interface

_NODE = "component/top_node@0.2.0"
_DIR = "spec/component/dynamics/a_family_name/top_node"

_SECTION5 = """# top_node

## 5. Public API and compatibility

The published operation_ids are `top_node__advance` and `top_node__init`; the derived type is
`top_node__box`.

### 5.1 Canonical interface block

```yaml
module_parameters:
- {name: dp, value: float64}
types:
- name: top_node__box
  components:
  - {name: n, rank: 0, spec: {type: integer}}
interfaces:
- kind: subroutine
  name: top_node_rhs
  args:
  - {name: x, rank: 0, intent: in, spec: {type: real, kind: dp}}
procedures:
- kind: subroutine
  name: top_node__init
  args: []
- kind: subroutine
  name: top_node__advance
  args:
  - {name: rhs, rank: 0, spec: {type: procedure, interface: top_node_rhs}}
```
"""

#: The dependency graph of `_NODE`: `dep_a` is direct, `dep_b` is reached through it.
_GRAPH: dict[str, Any] = {
    "node_key": _NODE,
    "all_nodes": [
        {"node_key": "component/dep_b@0.1.0", "topo_level": 0},
        {"node_key": "component/dep_a@0.3.0", "topo_level": 1},
        {"node_key": _NODE, "topo_level": 2},
    ],
    "transitive_deps": [
        {"node_key": "component/dep_b@0.1.0", "via": ["component/dep_a@0.3.0"]}],
    "profiles": [],
}


class ComposeInterfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="a_long_checkout_directory_name_" + "x" * 120)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        catalog = "specs:\n"
        for spec_id, version, text in (
            ("top_node", "0.2.0", _SECTION5),
            ("dep_a", "0.3.0", ("## 5. Public API\n\nThe published operation_ids are "
                               "`dep_a__second` and `dep_a__first`.\n")),
            ("dep_b", "0.1.0", ("## 5. Public API\n\nThe published operation_ids are "
                               "`dep_b__one` and `dep_b__two`.\n")),
        ):
            spec_dir = _DIR.replace("top_node", spec_id)
            self._write(f"{spec_dir}/controlled_spec.md", text)
            catalog += (f"  - {{spec_kind: component, spec_id: {spec_id}, "
                        f"spec_version: \"{version}\", deps_path: {spec_dir}/deps.yaml}}\n")
        self._write("spec/registry/spec_catalog.yaml", catalog)

    def _write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _edit(self, spec_id: str, old: str, new: str) -> None:
        path = self.root / _DIR.replace("top_node", spec_id) / "controlled_spec.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")

    def _compose(self) -> dict[str, Any]:
        return compose_interface(self.root, node_key=_NODE, spec_path=_DIR, graph=_GRAPH)

    def test_the_interface_of_a_node(self) -> None:
        """The whole document against a hand-written one: a transitive dependency is not listed,
        a dependency's operations are its whole §5 list, sorted, and `public_api` is §5 and
        every section of §5.1."""
        self.assertEqual(self._compose(), {
            "schema_version": "1.0",
            "meta": {
                "node_key": "component/top_node@0.2.0",
                "spec_kind": "component",
                "spec_id": "top_node",
                "spec_version": "0.2.0",
                "source_refs": {
                    "controlled_spec":
                        "spec/component/dynamics/a_family_name/top_node/controlled_spec.md",
                    "tests": "spec/component/dynamics/a_family_name/top_node/tests.md",
                    "deps": "spec/component/dynamics/a_family_name/top_node/deps.yaml",
                },
            },
            "dependency": {
                "node_key": "component/top_node@0.2.0",
                "direct_deps": [
                    {"node_key": "component/dep_a@0.3.0", "kind": "component",
                     "operations": ["dep_a__first", "dep_a__second"]},
                ],
            },
            "public_api": {
                "published_operations": [
                    {"operation_id": "top_node__advance"}, {"operation_id": "top_node__init"}],
                "published_types": ["top_node__box"],
                "module_parameters": [{"name": "dp", "value": "float64"}],
                "interfaces": [{"name": "top_node_rhs", "signature": {
                    "kind": "subroutine", "name": "top_node_rhs", "args": [
                        {"name": "x", "rank": 0, "intent": "in",
                         "spec": {"type": "real", "kind": "dp"}}]}}],
                "signatures": [
                    {"symbol": "top_node__box", "signature": {
                        "name": "top_node__box", "components": [
                            {"name": "n", "rank": 0, "spec": {"type": "integer"}}]}},
                    {"symbol": "top_node__init", "signature": {
                        "kind": "subroutine", "name": "top_node__init", "args": []}},
                    {"symbol": "top_node__advance", "signature": {
                        "kind": "subroutine", "name": "top_node__advance", "args": [
                            {"name": "rhs", "rank": 0, "spec": {
                                "type": "procedure", "interface": "top_node_rhs"}}]}},
                ],
            },
        })

    # --- a spec no interface can be composed from -------------------------------------------

    def test_a_spec_whose_section5_and_section51_disagree_is_refused(self) -> None:
        self._edit("top_node", "`top_node__advance` and", "`top_node__advance`, `top_node__x` and")
        with self.assertRaises(InterfaceError) as ctx:
            self._compose()
        self.assertIn("§5.1 omits a signature for §5 operation_id 'top_node__x'",
                      str(ctx.exception))

    def test_step_rules_are_checked_and_composed_into_nothing(self) -> None:
        """Issue #865 Part 2: a well-formed §6 Step rules subsection leaves the interface as it
        is; a malformed one stops Compile."""
        before = self._compose()
        path = self.root / _DIR / "controlled_spec.md"
        path.write_text(path.read_text(encoding="utf-8") + (
            "\n## 6. Model parameters\n\n### 6.2 Step rules\n\n"
            "```yaml\ndt_choices: [\"2\", \"1\"]\n```\n"), encoding="utf-8")
        self.assertEqual(self._compose(), before)
        self._edit("top_node", 'dt_choices: ["2", "1"]', 'dt_choices: ["2"]\ndt_max: "1"')
        with self.assertRaises(InterfaceError) as ctx:
            self._compose()
        self.assertIn(f"{_DIR}/controlled_spec.md §6 Step rules: exactly one of dt_choices "
                      "and dt_max", str(ctx.exception))

    def test_exchanges_are_checked_and_composed_into_nothing(self) -> None:
        """Part 3: an Exchanges subsection leaves the interface as it is; an `argument` that is
        no rank-0 real `in` dummy of `<spec_id>__step` stops Compile."""
        from tools.interface_contract import _step_real_inputs
        before = self._compose()
        path = self.root / _DIR / "controlled_spec.md"
        path.write_text(path.read_text(encoding="utf-8") + (
            "\n## 6. Model parameters\n\n### 6.2 Step rules\n\n```yaml\ndt_choices: [\"1\"]\n"
            "```\n\n### 6.3 Exchanges\n\n```yaml\nexchanges:\n  - id: x\n```\n"),
            encoding="utf-8")
        self.assertEqual(self._compose(), before)
        self._edit("top_node", "  - id: x\n", "  - id: x\n    argument: k\n")
        with self.assertRaises(InterfaceError) as ctx:
            self._compose()
        self.assertIn(f"{_DIR}/controlled_spec.md §6 Exchanges: x: argument 'k' is not a "
                      "rank-0 real `in` dummy of the node's __step in §5.1 (those are [])",
                      str(ctx.exception))
        arg = {"name": "k", "intent": "in", "spec": {"type": "real"}}
        api = {"signatures": [
            {"symbol": "n__init", "signature": {"args": [{**arg, "name": "z"}]}},
            {"symbol": "n__step", "signature": {"args": [
                arg, {**arg, "name": "r", "rank": 1}, {**arg, "name": "d", "dims": ["2"]},
                {**arg, "name": "i", "spec": {"type": "integer"}},
                {**arg, "name": "o", "intent": "inout"}]}}]}
        self.assertEqual(_step_real_inputs(api, "n"), frozenset({"k"}))

    def test_a_dependency_that_publishes_no_operation_is_refused(self) -> None:
        self._edit("dep_a", "dep_a__", "other__")
        with self.assertRaises(InterfaceError) as ctx:
            self._compose()
        self.assertIn("dependency component/dep_a@0.3.0", str(ctx.exception))

    def _recorded_reason(self) -> str:
        """The `reason_detail` a failed Compile of `_NODE` ends the run with."""
        refs = wc.NodeRefs(node_key=_NODE, spec_path=_DIR, ir_id="ir_1", pipeline_id="p_1",
                           target_id="t", interface_id="if_1")
        out = self.root / refs.interface_ref
        out.mkdir(parents=True, exist_ok=True)
        (out / "dependency_graph.json").write_text(json.dumps(_GRAPH), encoding="utf-8")
        conductor: Any = SimpleNamespace(repo_root=self.root)
        wc.Conductor._compile_inproc(conductor, refs)
        decision = wc.Conductor.classify_failure(conductor, refs, "compile", [])
        self.assertEqual(decision.action, "fail_closed")
        return (decision.reason or "")[:wc._PHASE_REASON_DETAIL_MAX_CHARS]

    def test_the_recorded_reason_carries_the_finding(self) -> None:
        """The reason is cut at 200 characters, so a path under the checkout is relative."""
        for spec_id, old, new, finding in (
            ("top_node", "### 5.1 ", "### 5.9 ",
             "§5.1 canonical interface subsection (### 5.1) is missing"),
            ("dep_a", "dep_a__", "other__", ("dependency component/dep_a@0.3.0: "
             f"{_DIR.replace('top_node', 'dep_a')}/controlled_spec.md §5 publishes no operation")),
        ):
            with self.subTest(finding=finding):
                path = self.root / _DIR.replace("top_node", spec_id) / "controlled_spec.md"
                before = path.read_text(encoding="utf-8")
                self._edit(spec_id, old, new)
                self.assertIn(finding, self._recorded_reason())
                path.write_text(before, encoding="utf-8")

    def test_compile_fails_unless_its_meta_says_pass(self) -> None:
        refs = wc.NodeRefs(node_key=_NODE, spec_path=_DIR, ir_id="ir_1", pipeline_id="p_1",
                           target_id="t", interface_id="if_1")
        paths = wc.phase_required_outputs(refs, "compile")
        self.assertEqual([Path(p).name for p in paths], [
            "interface.yaml", "dependency_graph.json", "dependency_surface.json",
            "interface_meta.json"])
        for path in paths:
            self._write(path, "{}")
        conductor: Any = SimpleNamespace(repo_root=self.root)
        for verdict in ("pass", "fail"):
            self._write(f"{refs.interface_ref}/interface_meta.json",
                        json.dumps({"verification_status": verdict}))
            status, _refs = wc.Conductor.determine_substep_status(
                conductor, refs, "compile", None, paths)
            self.assertEqual(status, verdict)


if __name__ == "__main__":
    unittest.main()

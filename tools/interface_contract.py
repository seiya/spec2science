"""The interface of a node: what `Compile` composes from the spec, with no LLM (issue #816, W-1).

`interface.yaml` holds the sections of the IR that the spec states outright: `meta` (which node
this is and where its spec documents are), `dependency` (its direct dependencies and the
operations each publishes) and `public_api` (its own published surface, §5 / §5.1 of
`controlled_spec.md`). The `test_contract.generate` author writes the other sections, and the
host merges the two into `spec.ir.yaml` (`merge_ir`), which every later phase reads.

A spec this module cannot compose an interface from is the operator's to repair, so every
finding is an `InterfaceError` that Compile fails closed on.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from tools import yaml_cache
from tools.step_rules import exchange_violations, step_rules_violations

INTERFACE_SCHEMA_VERSION = "1.0"

#: The IR sections the host composes. An author's document that carries one is refused.
INTERFACE_SECTIONS: tuple[str, ...] = ("meta", "dependency", "public_api")


class InterfaceError(ValueError):
    """The spec does not state an interface: `violations` says why, one entry per finding."""

    def __init__(self, violations: list[str]) -> None:
        super().__init__("; ".join(violations))
        self.violations = violations


def compose_interface(
    repo_root: Path, *, node_key: str, spec_path: str, graph: Mapping[str, Any],
) -> dict[str, Any]:
    """The interface document of `node_key`, whose spec directory is `spec_path`. `graph` is
    `dependency_graph.build_dependency_graph`'s answer for the node. Raises `InterfaceError`."""
    from tools.orchestration_runtime import _parse_node_key_strict

    kind, spec_id, version = _parse_node_key_strict(node_key)
    spec_dir = str(spec_path).rstrip("/")
    public_api = _public_api(repo_root, kind, spec_id, f"{spec_dir}/controlled_spec.md")
    # The Step rules subsection (issue #865 Part 2) is checked here and composed into nothing:
    # its readers take it from `controlled_spec.md` (`tools/step_rules.py`).
    cs_path = repo_root / spec_dir / "controlled_spec.md"
    step_rules = step_rules_violations(cs_path)
    # So is the Exchanges subsection (Part 3): an `argument` names a rank-0 real `in` dummy of
    # `__step`, refused here rather than as a TestContract retry.
    step_rules += exchange_violations(cs_path, _step_real_inputs(public_api, spec_id))
    if step_rules:
        raise InterfaceError([f"{spec_dir}/controlled_spec.md §6 {v}" for v in step_rules])
    return {
        "schema_version": INTERFACE_SCHEMA_VERSION,
        "meta": {
            "node_key": node_key,
            "spec_kind": kind,
            "spec_id": spec_id,
            "spec_version": version,
            "source_refs": {
                "controlled_spec": f"{spec_dir}/controlled_spec.md",
                "tests": f"{spec_dir}/tests.md",
                "deps": f"{spec_dir}/deps.yaml",
            },
        },
        "dependency": {
            "node_key": node_key,
            "direct_deps": [_direct_dep(repo_root, dep) for dep in _direct_dep_keys(graph)],
        },
        "public_api": public_api,
    }


def _step_real_inputs(public_api: Mapping[str, Any], spec_id: str) -> frozenset[str]:
    """The rank-0 real `in` dummies of `<spec_id>__step` in the composed `public_api`."""
    for entry in public_api["signatures"]:
        if entry["symbol"] == f"{spec_id}__step":
            return frozenset(
                a["name"] for a in entry["signature"].get("args") or []
                if a.get("intent") == "in" and a.get("rank", 0) == 0 and not a.get("dims")
                and (a.get("spec") or {}).get("type") == "real")
    return frozenset()


def merge_ir(interface: Mapping[str, Any], contract: Mapping[str, Any]) -> dict[str, Any]:
    """The IR: the author's sections (`contract`) and the host's (`interface`). The key order is
    the IR's own: `schema_version`, `meta`, the author's, `dependency`, `public_api`."""
    ir: dict[str, Any] = {}
    if "schema_version" in contract:
        ir["schema_version"] = contract["schema_version"]
    ir["meta"] = interface["meta"]
    ir |= {key: value for key, value in contract.items() if key != "schema_version"}
    ir["dependency"] = interface["dependency"]
    ir["public_api"] = interface["public_api"]
    return ir


def interface_text(interface: Mapping[str, Any]) -> str:
    """`interface.yaml` as the host writes it."""
    return yaml.safe_dump(dict(interface), sort_keys=False, allow_unicode=True, width=120)


def load_interface(path: Path) -> dict[str, Any]:
    """The interface document at `path`, which the host wrote."""
    return yaml_cache.safe_load(path.read_text(encoding="utf-8"))


def _direct_dep_keys(graph: Mapping[str, Any]) -> list[str]:
    """The node_keys of the direct dependencies: `all_nodes` without the node itself and
    without `transitive_deps`, in the graph's order."""
    other = {entry["node_key"] for entry in graph.get("transitive_deps") or []}
    other.add(graph["node_key"])
    return [entry["node_key"] for entry in graph["all_nodes"] if entry["node_key"] not in other]


def _direct_dep(repo_root: Path, dep: str) -> dict[str, Any]:
    from tools.orchestration_runtime import _parse_node_key_strict, resolve_spec_ref_for
    from tools.validate_pipeline_semantics import _parse_public_api_from_controlled_spec

    kind, spec_id, _version = _parse_node_key_strict(dep)
    spec_ref = resolve_spec_ref_for(repo_root, kind, spec_id)
    if not spec_ref:
        raise InterfaceError([f"dependency {dep} does not resolve to one spec directory"])
    cs_ref = f"{spec_ref}/controlled_spec.md"
    operations, _types = _parse_public_api_from_controlled_spec(repo_root / cs_ref, spec_id)
    if not operations:
        raise InterfaceError([f"dependency {dep}: {cs_ref} §5 publishes no operation"])
    return {"node_key": dep, "kind": kind, "operations": sorted(operations)}


def _public_api(repo_root: Path, kind: str, spec_id: str, cs_ref: str) -> dict[str, Any]:
    from tools.structured_signatures import load_structured_signatures
    from tools.validate_pipeline_semantics import (
        _parse_public_api_from_controlled_spec,
        _section51_fence_body,
        published_surface_violations,
    )

    path = repo_root / cs_ref
    violations = published_surface_violations(path, kind=kind, spec_id=spec_id)
    if violations:
        # Relative to the Project: the run's `reason_detail` keeps the first 200 characters.
        raise InterfaceError([v.replace(str(path), cs_ref) for v in violations])
    operations, types = _parse_public_api_from_controlled_spec(path, spec_id)
    # The same block `published_surface_violations` just loaded and rendered.
    body, _error = _section51_fence_body(path)
    struct, _error = load_structured_signatures(body or "")
    public_api: dict[str, Any] = {
        "published_operations": [{"operation_id": name} for name in sorted(operations)],
        "published_types": sorted(types),
        "module_parameters": struct["module_parameters"],
    }
    if struct["interfaces"]:
        public_api["interfaces"] = [
            {"name": entry["name"], "signature": entry} for entry in struct["interfaces"]]
    public_api["signatures"] = [
        {"symbol": entry["name"], "signature": entry}
        for entry in struct["types"] + struct["procedures"]]
    return public_api

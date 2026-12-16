"""Build control files for rows that need one over a node's model, runner and dependency closure:
the graph of that fixed source set, rendered as Build renders a bundle's."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from tools.backends.build_system.make import control_file


def render_model_and_runner(*, model_stem: str, runner_stem: str, closure: Iterable[str],
                            capture_dirs: Iterable[Sequence[str]], suffix: str = ".f90",
                            **inputs: Any) -> str:
    """The Makefile of `closure`'s staged models (spec_ids, deepest first), then the model, then
    the runner."""
    sources = [*(f"staged:{d}_model{suffix}" for d in closure),
               f"bundle:{model_stem}{suffix}", f"bundle:{runner_stem}{suffix}"]
    objects = [control_file.object_name(s.partition(":")[2]) for s in sources]
    return control_file.render_from_graph(
        capture_dirs=capture_dirs, **inputs,
        graph={"compile_units": [{"source": s, "object": o, "prerequisite_objects": objects[:i]}
                                 for i, (s, o) in enumerate(zip(sources, objects))],
               "link": {"objects": objects}})


def node_control_file(conductor: Any, refs: Any) -> str:
    """What Build writes for a bundle of `refs`' model — and its runner, where the node's bundle
    carries it."""
    facts = conductor._language_facts()
    files = [{"logical_path": facts.model_basename(refs.spec_id), "role": "model",
              "member_node_key": refs.node_key}]
    if not conductor._conductor_authors_runner(refs):
        files.append({"logical_path": facts.runner_basename(refs.spec_id), "role": "runner",
                      "member_node_key": refs.node_key})
    doc = {"optimization_unit": {"members": [refs.node_key]}, "files": files}
    return conductor._render_leaf_makefile_from_graph(
        refs, conductor._build_leaf_bundle_graph(refs, doc))

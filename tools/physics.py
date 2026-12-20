"""Physics revisions (issue #865, Part 1): the physical problem a method node solves.

A `problem` node whose `deps.yaml` carries `dependencies.physics: {physics_id, revision}` is a
METHOD of that physics revision (`docs/design/physical_problem_and_methods.md`). The physics
revision is two files a person writes, listed in the catalog's top-level `physics:` list:
`physics.md` (the physical problem, immutable within a revision) and a shared `tests.md` (the
experiments and comparisons every method of the revision shares). A node without the key is
not split and nothing here reads anything of it.

The host hashes the bytes of both files into the keys of the phases whose leaves are seeded
them (`orchestration_runtime.phase_derivation_inputs`) and puts their text in front of the
method's own files in those seeds (`workflow_conductor.Conductor._leaf_node_document`). It
parses `physics.md` not at all, and of the shared `tests.md` one block alone: the fenced YAML
block of its `## Experiments` section, which gives an experiment's observation times
(`experiment_observations`; issue #865 Part 2, `docs/TESTS.md` §Shared test profile). The
step plan of a case that runs such an experiment lands on them (`tools/input_resolution.py`).
Everything else the host reads by section or by line stays in the method's own
`controlled_spec.md` and `tests.md`.

The catalog carries no hash of either file: the keys hash the bytes read, so an edit under the
same revision moves the keys of the phases seeded the edited file — `physics.md`: TestContract,
Generate, SourceReview; the shared `tests.md`: those but a default-shape Generate, which is
seeded no tests — and the resolver no longer selects their certifications made before it.

A coupled problem's revision binds each of its roles to the physics revision a method of it
solves (the catalog entry's optional `roles:`, Part 3), and a method of the coupled revision binds
each role to one `problems:` member with `role:` (`role_violations`, checked on every run with the
pin). `roles:` reaches no key: no leaf reads the catalog.

`orchestration_runtime`'s deps.yaml and catalog readers are imported inside the functions.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from tools import yaml_cache

#: The heading of each part of an assembled seed and the host's sentences in front of them. They
#: reach method nodes' seeds only, and `seed_text_digest` (over `assemble`, so its layout too)
#: puts them in the `physics` key member, so a change to them moves method nodes' keys and no
#: other.
ASSEMBLED_PHYSICS_HEADING = "# Physics `{physics_id}` revision {revision}"
ASSEMBLED_METHOD_HEADING = "# Method `{spec_id}`"
ASSEMBLED_SPEC_PREAMBLE = (
    "This document is assembled by the host from two files. The first part, the physics "
    "revision, states the physical problem: equations, fields, domain, parameters and "
    "admissible data. The second part, the method, states how this node solves it. Where the "
    "two disagree, the physics part governs; report the disagreement as a defect of the "
    "specification rather than resolving it.")
ASSEMBLED_TESTS_PREAMBLE = (
    "This document is assembled by the host from two files. The first part holds the "
    "experiments and comparisons every method of the physics revision shares; the second "
    "part is this method's own test profile. Of the first part the host reads one block alone, "
    "the experiments' observation times; every other line it reads is in the second part. A host "
    "finding that names a `tests.md` line counts the lines of the second part alone: its line "
    "1 is the line right below the heading that opens with `# Method`.")


def seed_text_digest(*, tests: bool) -> str:
    """The sha256 of the host's text in the assembled seeds a leaf is given: `assemble` over
    empty parts, so the headings, the preambles and the layout are all in it — the controlled
    spec's form, and with `tests` the tests' form too (a leaf seeded no tests is not keyed by
    the tests preamble)."""
    import hashlib
    empty = Pin("", 0, "", "")
    forms = (False, True) if tests else (False,)
    text = "\0".join(assemble(empty, "", "", "", tests=t) for t in forms)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_PIN_KEYS = frozenset({"physics_id", "revision"})
_CATALOG_KEYS = frozenset({"physics_id", "revision", "physics_path", "tests_path"})
#: The optional key of a catalog entry (issue #865 Part 3): role -> the member revision.
_CATALOG_ROLES = "roles"


class PhysicsPinError(ValueError):
    """A `dependencies.physics` declaration that is malformed or names no catalog entry whose
    two files exist."""


class Pin(NamedTuple):
    """A resolved pin: the revision and the repo-relative paths of its two files."""
    physics_id: str
    revision: int
    physics_path: str
    tests_path: str


def _is_revision(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def parse_pin(deps_doc: Any) -> tuple[str, int] | None:
    """`(physics_id, revision)` of a deps.yaml document's `dependencies.physics`, or None when
    the key is absent. Raises `PhysicsPinError` when it is not one mapping of exactly those two
    keys, a non-empty string and a positive integer. The id names no path: it is compared with
    the catalog's entries, whose paths are their own."""
    deps = deps_doc.get("dependencies") if isinstance(deps_doc, dict) else None
    if not isinstance(deps, dict) or "physics" not in deps:
        return None
    item = deps["physics"]
    if not _is_pin(item):
        raise PhysicsPinError(
            "deps.yaml `dependencies.physics` must be one mapping "
            "`{physics_id: <id>, revision: <positive integer>}`")
    return item["physics_id"], item["revision"]


def catalog_entries(repo_root: Path) -> list[Any]:
    """The catalog's top-level `physics:` list (absent: empty), as written: `resolve` checks
    the shape of the entry a pin names and of no other, so a defect in another revision's entry
    stops no method of this one. Raises `PhysicsPinError` when it is not a list, and
    `SpecCatalogCorruption` when the catalog is missing or does not parse."""
    from tools.orchestration_runtime import SpecCatalogCorruption, _spec_catalog_bytes
    try:
        doc = yaml_cache.safe_load(_spec_catalog_bytes(str(repo_root)).decode("utf-8"))
    except (UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise SpecCatalogCorruption(
            f"spec_catalog.yaml could not be parsed as YAML: {exc}") from exc
    items = doc.get("physics", []) if isinstance(doc, dict) else []
    if not isinstance(items, list):
        raise PhysicsPinError("spec_catalog.yaml `physics:` must be a list")
    return items


def _is_pin(value: Any) -> bool:
    return (isinstance(value, dict) and set(value) == _PIN_KEYS
            and isinstance(value.get("physics_id"), str) and bool(value["physics_id"])
            and _is_revision(value.get("revision")))


def _entry(repo_root: Path, physics_id: str, revision: int, *, named_by: str) -> dict:
    """The one catalog entry of the revision, of the closed shape: the four keys and, optionally,
    `roles:`, a mapping of role names to `{physics_id, revision}`. An empty mapping or an empty
    name is not refused here: a member bound against it fails the set comparison of
    `role_violations`. Raises `PhysicsPinError` otherwise; `named_by` says who names the
    revision."""
    matches = [e for e in catalog_entries(repo_root) if isinstance(e, dict)
               and e.get("physics_id") == physics_id and e.get("revision") == revision]
    if len(matches) != 1:
        raise PhysicsPinError(
            f"{named_by} physics {physics_id!r} revision {revision}, and "
            f"spec_catalog.yaml `physics:` lists {len(matches)} such entries (exactly one)")
    (entry,) = matches
    if not (set(entry) - {_CATALOG_ROLES} == _CATALOG_KEYS
            and not isinstance(entry["revision"], bool)
            and isinstance(entry["physics_path"], str) and isinstance(entry["tests_path"], str)):
        raise PhysicsPinError(
            f"spec_catalog.yaml `physics:` entry for {physics_id!r} revision {revision} is not "
            f"a mapping of exactly {sorted(_CATALOG_KEYS)} (and optionally `roles`) with string "
            "paths")
    roles = entry.get(_CATALOG_ROLES)
    if _CATALOG_ROLES in entry and not (
            isinstance(roles, dict)
            and all(isinstance(r, str) and _is_pin(v) for r, v in roles.items())):
        raise PhysicsPinError(
            f"spec_catalog.yaml `physics:` entry for {physics_id!r} revision {revision}: "
            "`roles` is not a mapping `{<role>: {physics_id: <id>, revision: "
            "<positive integer>}}`")
    return entry


def resolve(repo_root: Path, spec_ref: str) -> Pin | None:
    """The pin of the node at `spec_ref`, resolved against the catalog; None when its deps.yaml
    declares none (or does not read: that is the deps.yaml gates' finding). Raises
    `PhysicsPinError` when the declaration is malformed, names no catalog entry or more than
    one, or names one that is not of the closed shape (`roles:` included) or whose file is
    outside the Project root or missing."""
    from tools.orchestration_runtime import _read_deps_yaml
    pinned = parse_pin(_read_deps_yaml(repo_root, spec_ref))
    if pinned is None:
        return None
    physics_id, revision = pinned
    entry = _entry(repo_root, physics_id, revision, named_by=f"{spec_ref}/deps.yaml pins")
    root = Path(repo_root).resolve()
    paths = []
    for field in ("physics_path", "tests_path"):
        rel = entry[field]
        full = (root / rel).resolve()
        if not full.is_relative_to(root) or not full.is_file():
            raise PhysicsPinError(
                f"physics {physics_id!r} revision {revision}: {field} {rel!r} is not a file "
                "under the Project root")
        paths.append(rel)
    return Pin(physics_id, revision, paths[0], paths[1])


def role_violations(repo_root: Path, spec_ref: str) -> list[str]:
    """The coupled model (issue #865 Part 3): a `problems:` member of the node at `spec_ref`
    that carries `role: <name>` is the method the node's physics revision binds to that role.
    Empty when no member carries `role:` — a member without it is not checked, so a composition
    of unsplit members stays as it was. Otherwise each defect, in words:

    - the node pins no physics revision, or one whose catalog entry carries no `roles:`;
    - a role is not a non-empty string, a role is bound twice, a member is bound to two roles;
    - the set of bound roles differs from the keys of `roles:`;
    - a member does not resolve to one spec directory, or does not pin exactly the revision the
      role names (a member that pins none, or whose deps.yaml does not read, included).

    The catalog's `roles:` reaches no key: the check runs on every run and a leaf reads no
    catalog, so a certification does not depend on it. Raises `PhysicsPinError` for a node pin
    that does not resolve (`resolve` reports it first) and `SpecCatalogCorruption`."""
    from tools.orchestration_runtime import _read_deps_yaml, resolve_spec_ref_for
    deps_doc = _read_deps_yaml(repo_root, spec_ref)
    deps = deps_doc.get("dependencies") if isinstance(deps_doc, dict) else None
    items = deps.get("problems") if isinstance(deps, dict) else None
    bound = [item for item in items or () if isinstance(item, dict) and "role" in item]
    if not bound:
        return []
    pinned = parse_pin(deps_doc)
    if pinned is None:
        return [f"{spec_ref}/deps.yaml binds a member to a role and pins no physics revision"]
    roles = _entry(repo_root, *pinned, named_by=f"{spec_ref}/deps.yaml pins").get(
        _CATALOG_ROLES)
    if roles is None:
        return [(f"{spec_ref}/deps.yaml binds a member to a role, and physics {pinned[0]!r} "
                 f"revision {pinned[1]} declares no `roles:` in spec_catalog.yaml")]
    out: list[str] = []
    members: dict[str, str] = {}
    for item in bound:
        role, member = item.get("role"), str(item.get("problem_id", "")).strip()
        if not (isinstance(role, str) and role):
            out.append(f"member {member!r}: `role` is not a non-empty string")
        elif role in members:
            out.append(f"role {role!r} is bound to both {members[role]!r} and {member!r}")
        elif member in members.values():
            # Refused even where both roles name the revision the member pins: one code serving
            # two roles shares its `__init` state between them, and which role a call is for is
            # not identified (issue #865 Part 3 decided against building that identification).
            out.append(f"member {member!r} is bound to two roles")
        else:
            members[role] = member
    if not out and set(members) != set(roles):
        out.append(f"the members bind roles {sorted(members)}, and physics {pinned[0]!r} "
                   f"revision {pinned[1]} declares roles {sorted(roles)}")
    for role, member in members.items():
        if role not in roles:
            continue
        want = (roles[role]["physics_id"], roles[role]["revision"])
        member_ref = resolve_spec_ref_for(repo_root, "problem", member)
        if member_ref is None:
            out.append(f"role {role!r}: member {member!r} resolves to no one spec directory")
            continue
        try:
            got = parse_pin(_read_deps_yaml(repo_root, member_ref))
        except PhysicsPinError as exc:
            out.append(f"role {role!r}: member {member!r}: {exc}")
            continue
        if got != want:
            have = (f"physics {got[0]!r} revision {got[1]}" if got else "no physics revision")
            out.append(f"role {role!r}: member {member!r} pins {have}, and the role binds "
                       f"physics {want[0]!r} revision {want[1]}: bind a method of that revision, "
                       f"or list the member's revision under a new revision of "
                       f"{pinned[0]!r} in spec_catalog.yaml and pin that")
    return out


def assemble(pin: Pin, spec_id: str, shared_text: str, method_text: str, *,
             tests: bool) -> str:
    """The seed of a split node: the host's preamble, the shared part, then the method's."""
    preamble = ASSEMBLED_TESTS_PREAMBLE if tests else ASSEMBLED_SPEC_PREAMBLE
    physics_heading = ASSEMBLED_PHYSICS_HEADING.format(physics_id=pin.physics_id,
                                                       revision=pin.revision)
    method_heading = ASSEMBLED_METHOD_HEADING.format(spec_id=spec_id)
    return (f"{preamble}\n\n{physics_heading}\n\n{shared_text.rstrip()}\n\n"
            f"{method_heading}\n{method_text}")


#: The section of a shared `tests.md` whose one fenced YAML block the host reads.
EXPERIMENTS_HEADING = re.compile(r"^##\s+Experiments\s*$")
_SECTION_HEADING = re.compile(r"^#{1,2}\s")
_FENCE = re.compile(r"(?ms)^```[^\n]*\n(.*?)^```[^\n]*$")


class ExperimentBlockError(ValueError):
    """The experiments block of a shared `tests.md` is malformed: the operator's to correct."""


def experiment_observations(text: str) -> dict[str, tuple[str, ...]]:
    """experiment -> its observation times (decimal strings, as written), from the one
    fenced YAML block of the `## Experiments` section of a shared `tests.md`::

        experiments:
          cone_oblique_mode: {observe_at: ["0.1"]}

    An experiment observed at its `t_end` alone is not listed. No section, or a section with no
    fenced block: {}. Raises `ExperimentBlockError` when the section holds more than one block,
    or the block is not that mapping, or an experiment id is no string (YAML reads `on` as a
    boolean, which no `experiment_cases:` line would match), or a time is no decimal string
    (which `Fraction` would misread or refuse). Other keys are not refused: the block is the operator's."""
    from tools.step_rules import DECIMAL

    section: list[str] | None = None
    in_fence = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        elif not in_fence and _SECTION_HEADING.match(stripped):
            if section is not None:
                break
            if EXPERIMENTS_HEADING.match(stripped):
                section = []
            continue
        if section is not None:
            section.append(line)
    blocks = _FENCE.findall("\n".join(section or []) + "\n")
    if not blocks:
        return {}
    if len(blocks) > 1:
        raise ExperimentBlockError(
            f"the `## Experiments` section holds {len(blocks)} fenced blocks, not one")
    try:
        doc = yaml_cache.safe_load(blocks[0])
    except yaml.YAMLError as exc:
        raise ExperimentBlockError(f"the experiments block is not YAML ({str(exc)[:200]})") \
            from None
    experiments = doc.get("experiments") if isinstance(doc, dict) else None
    if not isinstance(experiments, dict):
        raise ExperimentBlockError(
            "the experiments block is not one mapping `experiments: {<experiment_id>: "
            "{observe_at: [<decimal>, ...]}}`")
    out: dict[str, tuple[str, ...]] = {}
    for name, entry in experiments.items():
        times = entry.get("observe_at") if isinstance(entry, dict) else None
        if not (isinstance(name, str) and isinstance(times, list) and all(
                isinstance(t, str) and DECIMAL.match(t.strip()) for t in times)):
            raise ExperimentBlockError(
                f"experiments.{name}: not `{{observe_at: [<decimal>, ...]}}`, a list of decimal "
                "strings")
        out[name] = tuple(t.strip() for t in times)
    return out


def shared_observations(repo_root: Path, spec_ref: str) -> dict[str, tuple[str, ...]]:
    """`experiment_observations` of the shared `tests.md` of the physics revision the node at
    `spec_ref` pins; {} for a node that pins none. Raises `PhysicsPinError` (an unresolvable
    pin), `ExperimentBlockError` and `OSError`."""
    pin = resolve(repo_root, spec_ref)
    if pin is None:
        return {}
    return experiment_observations((Path(repo_root) / pin.tests_path).read_text(
        encoding="utf-8"))

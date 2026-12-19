#!/usr/bin/env python3
"""Per-phase / per-substep leaf-LLM configuration (issue #28).

Until now the leaf LLM was ONE run-wide choice (`--llm codex|claude`, plus a run-wide
`--agent-model` / `--llm-command`), and the backend was not a parameter of a leaf launch but
an *identity* the conductor branched on in some twenty-five places. That made two things
impossible: running a cheap substep on a local model while an expensive one stays hosted, and
describing the choice anywhere other than the command line.

This module is the configuration authority for the replacement. It resolves a YAML document
into one `ResolvedLeafEntry` per LLM leaf — the whole of what a launch needs to know about its
model (provider, model id, wrapper command, limits) plus the CAPABILITIES that
provider has. Everything downstream keys on the entry, so the conductor asks
`entry.supports("warm_resume")` rather than `backend == "claude"`, and a new provider is a
table row instead of a new branch.

**Capabilities are declared, never inferred.** `PROVIDER_CAPABILITIES` below is the single
source of truth; a config's own `capabilities:` list may only RESTRICT a provider's set (to
model an installation that, say, cannot be warm-resumed), never extend it. Since issue #534 PR-J4-b
the `workshop leaf` is the one leaf model every LLM leaf has, so every entry requires
`workshop`, which every declared provider has, and an entry narrowed away from it is admissible
nowhere (`llm_config_capability_insufficient_for_substep`). It is not a
`provider == "claude_cli"` branch.

Stdlib + PyYAML only, and deliberately importing nothing from `tools.orchestration_runtime` /
`tools.workflow_conductor`: both of those import (or will import) this module, and the
mirror-table drift guards in `tools/tests/test_llm_config.py` import all three to compare them.
The table duplicated here (`LLM_LEAF_SUBSTEPS`) is a guarded copy, not an independent
opinion: a test fails if the conductor/runtime original moves.

Rejections are NAMED. `LlmConfigError.rule` carries a stable identifier (`llm_config_*`) that
callers surface verbatim, because a config the operator wrote by hand is exactly the place
where "invalid configuration" without the rule name costs a debugging round-trip.
"""

from __future__ import annotations

import hashlib
import math
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from tools import yaml_cache


class _NoDuplicateKeyLoader(yaml_cache.SAFE_LOADER):
    """The host's safe loader (`tools/yaml_cache.py`) that refuses a repeated mapping key instead of keeping the last.

    This file decides which model runs each substep, and therefore what a run costs. A
    duplicated `phases.generate` or `substeps.verify` is an editing accident whose silent
    resolution is "run something the operator did not intend and cannot see" — the failure mode
    a named rejection exists for."""


def _no_duplicate_keys(loader: yaml.constructor.SafeConstructor, node: yaml.MappingNode, deep: bool = False):
    seen: set = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            hash(key)
        except TypeError:
            # `? [a, b]` is legal YAML and gives a LIST key. Testing it for membership raises
            # a bare TypeError, which escapes the startup envelope as a traceback rather than
            # the named rejection every other malformed document gets.
            raise LlmConfigError(
                "llm_config_unknown_key",
                f"mapping key {key!r} is a {type(key).__name__}; only scalar keys are "
                f"meaningful in this document", where="") from None
        if key in seen:
            raise LlmConfigError(
                "llm_config_duplicate_key",
                f"key {key!r} is defined more than once in the same mapping; YAML keeps only "
                f"the last, which would silently run a provider/model you cannot see in the "
                f"document", where=str(key))
        seen.add(key)
    return yaml_cache.SAFE_LOADER.construct_mapping(loader, node, deep=deep)


_NoDuplicateKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    lambda loader, node: _no_duplicate_keys(loader, node))


# --- capabilities --------------------------------------------------------------------

# The capability vocabulary. These are the questions the conductor actually asks of a leaf's
# provider; each one replaces a `backend == ...` branch:
#   warm_resume  a finished leaf session can be reopened for a repair turn carrying the prior
#                context (claude `--resume --fork-session`, codex `exec resume`).
#   workshop     the provider can run a `workshop leaf` (issue #534): a leaf that works in a
#                host-seeded tree with file tools confined to it — a producing one also reaching
#                the host's operations — its tree snapshotted into the same document a pure
#                leaf returns. Each provider's CLI runs it with its own tools (launch shapes
#                measured: `leaf_contract.workshop_leaf_flags`, `leaf_contract.codex_workshop_overrides`)
#                and the wrapper's MCP endpoint. Since issue #534 PR-J4-b it is the leaf model of
#                every LLM leaf.
CAP_WARM_RESUME = "warm_resume"
CAP_WORKSHOP = "workshop"

# `pure`, `agentic`, `mcp_tools` and `usage_probe` are deliberately absent rather than
# accepted-and-ignored: a configuration still spelling one is refused at `capabilities:` parse
# time (`llm_config_invalid_field`, naming the accepted set), rather than resolving to a
# transport or a grant that no longer exists. `mcp_tools` said a leaf could be granted build-runtime MCP tools; no leaf
# holds a tool since Z4 (issue #171), and PR-2 of that issue retired the capability gate the
# grant was spent at. `usage_probe` said the provider answered a host-side `/usage` probe;
# issue #170 made the usage-limit wait tag-driven. Issue #405 has the wait ask the provider
# for its reset instant again, but the source is the per-provider table
# `tools/usage_reset.RESET_READERS` — which is both the declaration and the dispatch to the
# reader — not a capability, so `usage_probe` stays refused. `pure` named the host-mediated
# pure-function transport, deleted with the pure path in issue #534 PR-J4-b.
KNOWN_CAPABILITIES: frozenset[str] = frozenset({
    CAP_WARM_RESUME, CAP_WORKSHOP,
})

# THE capability authority. A config may restrict a provider's set; it may never exceed it.
# Every provider is an agent CLI the conductor launches as a child process. The two HTTP
# providers (`openai_compatible`, `anthropic_api`) and the host's own tool-use loop that served
# them were deleted in issue #816; a configuration still naming one is refused, as an unknown
# provider or at the first key only they read.
PROVIDER_CAPABILITIES: Mapping[str, frozenset[str]] = {
    "claude_cli": frozenset({CAP_WARM_RESUME, CAP_WORKSHOP}),
    "codex_cli": frozenset({CAP_WARM_RESUME, CAP_WORKSHOP}),
}

SUPPORTED_PROVIDERS: frozenset[str] = frozenset(PROVIDER_CAPABILITIES)

# The `backend` token a provider is recorded and probed under: the legacy spellings ("claude" /
# "codex"), so preflight payloads, agent_runs rows and every existing consumer of `--backend`
# stay byte-compatible.
PROVIDER_BACKEND_TOKENS: Mapping[str, str] = {
    "claude_cli": "claude",
    "codex_cli": "codex",
}

# --- mirror tables (guarded copies) --------------------------------------------------

# The four substeps that run as an LLM leaf, ALL of which run as workshop leaves (issue #534
# PR-J4-b — there is no second leaf model for one of them to run on). Mirror of
# `workflow_conductor.SUBSTEPS` minus `Conductor._is_deterministic_substep`; guarded by
# `test_llm_leaf_substeps_matches_conductor`.
#
# NOTE the dispatch in `Conductor._leaf_substep` additionally gates the `generate` and
# `source_review` pairs on the node having a bundle SHAPE at all (`Conductor._bundle_shape`: `m3c`
# or, since issue
# #169, `harness`). No in-tree node answers None; a hand-crafted IR with no shape has no leaf
# path for those two pairs, and since Z4 there is nothing to fall through to, so the conductor
# fails that closed at run time (`node_has_no_bundle_shape`) — which config validation cannot
# see, because it cannot see a node. The two COMPILE pairs (Z1, issue #168) carry no shape
# condition: the TestContract contract does not depend on the node kind, and at `test_contract.generate`
# time no IR exists to read a shape from. `validate.judge` (Z3, issue #169) was the fifth, and
# went with the substep in issue #724 PR-2: `validate` has no LLM leaf an entry assigns.
#
# This table used to have a twin, `PURE_CAPABLE_SUBSTEPS`, naming the subset that had been
# migrated. The two became equal at issue #169 and Z4 removed the distinction they expressed.
LLM_LEAF_SUBSTEPS: frozenset[tuple[str, str]] = frozenset({
    ("test_contract", "generate"),
    ("test_contract", "verify"),
    ("generate", "generate"),
    ("source_review", "verify"),
    # The source-blind test reviewer (issue #816 W-3). Not a `SUBSTEPS` entry of the conductor:
    # it is launched from inside `source_review.verify`, once the review proposes tests.
    ("source_review", "confirm"),
    # The dispute decider (issue #816 W-4b). Not a `SUBSTEPS` entry either: it is launched from
    # inside `generate.generate`, when a repair turn over a failed test disputes the test.
    ("test_contract", "dispute"),
})

# Phases that own at least one LLM leaf. `build` and `validate` are deliberately absent: both
# are contractually deterministic (`validate` since issue #724 PR-2; its `escalate`
# diagnostician is served from `defaults`), so naming either in a config is an operator error,
# not a no-op.
LLM_LEAF_PHASES: frozenset[str] = frozenset(p for p, _ in LLM_LEAF_SUBSTEPS)


# The pairs a `workshop leaf` serves, by KIND (`docs/design/producer_workshop_leaf.md`
# §Migration order). PRODUCING: both producing substeps (steps 1 and 2), served the wrapper's
# operations. READING: the two judging substeps (step 3; adopted 2026-10-25), served no
# operation — a seeded tree, file tools and one output document. Mirrors of
# `leaf_contract.WORKSHOP_PRODUCING_PAIRS` / `WORKSHOP_READING_PAIRS` (the launch validator's
# tables), compared by `test_llm_config`. The validator's reading set also holds the `escalate`
# diagnostician's pairs (`leaf_contract.WORKSHOP_DIAGNOSE_PAIRS`, issue #534 PR-J4-a), which no entry
# here assigns: `defaults` serves that launch (`_defaults_entry`). The union is
# `LLM_LEAF_SUBSTEPS` (`test_llm_config`): there is no `leaf:` field selecting the model since
# issue #534 PR-J4-b, and a written one is refused `llm_config_unknown_key`.
WORKSHOP_PRODUCING_SUBSTEPS: frozenset[tuple[str, str]] = frozenset({
    ("generate", "generate"), ("test_contract", "generate")})
WORKSHOP_READING_SUBSTEPS: frozenset[tuple[str, str]] = frozenset({
    ("test_contract", "verify"), ("source_review", "verify"), ("source_review", "confirm"),
    ("test_contract", "dispute")})
WORKSHOP_LEAF_SUBSTEPS: frozenset[tuple[str, str]] = (
    WORKSHOP_PRODUCING_SUBSTEPS | WORKSHOP_READING_SUBSTEPS)

# The providers a READING workshop entry may name: those whose reading launch shape is measured
# and whose `<tool_surface>` row exists (`leaf_contract.WORKSHOP_READER_TOOL_SURFACE_TEXT`, compared
# by `test_llm_config`). `codex_cli` joined with its measured reading argv (step 3, PR-J2).
WORKSHOP_READING_PROVIDERS: frozenset[str] = frozenset({
    "claude_cli", "codex_cli"})

# The bounds of the workshop leaf. SUBSTEP-SCOPED: admissible only at
# `phases.<phase>.substeps.<substep>` (and `lineage_timeout_s` at `defaults`, for the
# diagnostician `defaults` itself serves), so no level inherits one and no question of
# inheritance across a provider switch arises. The bounds have NO default: every substep entry
# states the ones its KIND is served — `lineage_timeout_s` on every entry, `max_wrapper_calls` on a
# producing one only (a reading lineage is served no operation, so a call budget would bound
# nothing; `_validate_assignment` refuses it there, because only it knows the substep).
WORKSHOP_ENTRY_FIELDS: frozenset[str] = frozenset({"max_wrapper_calls", "lineage_timeout_s"})
#: The bounds a workshop entry of each kind must state.
WORKSHOP_BOUND_FIELDS_BY_KIND: Mapping[str, tuple[str, ...]] = {
    "producing": ("max_wrapper_calls", "lineage_timeout_s"),
    "reading": ("lineage_timeout_s",),
}


def required_capabilities(phase: str, substep: str) -> frozenset[str]:
    """The capabilities an entry MUST have to run `(phase, substep)`.

    Every LLM leaf is a workshop leaf (issue #534 PR-J4-b), so `workshop` is what every entry
    of an LLM leaf requires."""
    caps: set[str] = set()
    if (phase, substep) in LLM_LEAF_SUBSTEPS:
        caps.add(CAP_WORKSHOP)
    return frozenset(caps)


# --- errors --------------------------------------------------------------------------

class LlmConfigError(ValueError):
    """A named configuration rejection.

    `rule` is a stable `llm_config_*` identifier; callers print it alongside the message so an
    operator can search for it. `where` is a dotted path into the document
    (`phases.generate.substeps.verify.model`) or `"<file>"` for whole-document failures."""

    def __init__(self, rule: str, message: str, *, where: str = "") -> None:
        self.rule = rule
        self.where = where
        super().__init__(f"{rule}: {message}" + (f" (at {where})" if where else ""))


# --- resolved entry ------------------------------------------------------------------

# Entry-level keys accepted anywhere an entry may appear.
_ENTRY_FIELDS: frozenset[str] = frozenset({
    "provider", "model", "command", "max_output_tokens", "effort", "capabilities",
    *WORKSHOP_ENTRY_FIELDS,
})

# Reasoning effort, per provider, because the VOCABULARY differs — this is not one enum with
# different spellings, it is a different set of levels reaching a different surface:
#   claude_cli  `--effort <level>`
#   codex_cli   `--config model_reasoning_effort="<level>"` (the long spelling, which is
#               the one `CODEX_EXEC_RESUME_REQUIRED_FLAGS` certifies by name)
_EFFORT_LEVELS: Mapping[str, frozenset[str]] = {
    "claude_cli": frozenset({"low", "medium", "high", "xhigh", "max"}),
    # Read off `~/.codex/models_cache.json` (`supported_reasoning_levels`), which is what the
    # CLI itself resolves against — NOT inferred from the OpenAI API's `reasoning_effort`
    # vocabulary, which is a different list. The union over the served coding models: Sol and
    # Terra accept all six, Luna every one but `ultra`. Codex has no `none` and no `minimal`.
    "codex_cli": frozenset({"low", "medium", "high", "xhigh", "max", "ultra"}),
}

# Fields that only make sense for some providers. Anything not listed applies to all.
# Fields a provider does not read. Declaring one is an operator error, not a no-op: an ignored
# `max_output_tokens` on a codex entry looks like a budget that was applied.
# Rejected when a level whose own provider is this one declares the field; DROPPED when the
# field merely inherited from a level on another provider. `max_output_tokens` is
# transport-neutral and inherits across a provider switch by design, so "claude everywhere with
# a raised ceiling, except one leaf on codex" must load — with the ceiling simply not reaching
# the codex leaf, which has nowhere to apply it: it reaches only the claude transport
# (`CLAUDE_CODE_MAX_OUTPUT_TOKENS`).
_FIELDS_NOT_APPLICABLE: Mapping[str, frozenset[str]] = {
    "codex_cli": frozenset({"max_output_tokens"}),
}

# Fields scoped to the provider that declared them. When a deeper level switches provider,
# these are DROPPED rather than inherited: a `model` or `command` chosen for `claude_cli` is
# meaningless — and usually actively wrong — under `codex_cli`. `max_output_tokens` is a budget,
# transport-neutral, and does inherit across a switch.
_PROVIDER_SCOPED_FIELDS: frozenset[str] = frozenset({
    # `effort` is provider-scoped for the same reason `model` is: the level names are the
    # provider's own (`ultra` is a codex level), so carrying one across a switch would inherit
    # a word the new provider does not have.
    "provider", "model", "command", "effort", "capabilities",
})


@dataclass(frozen=True)
class ResolvedLeafEntry:
    """Everything one leaf launch needs to know about its model.

    Frozen: an entry is handed to launch code, recorded in provenance, and compared on resume;
    a mutable one would let a late branch rewrite what was already recorded.

    `model` empty is MEANINGFUL, not missing: for `claude_cli` it means no `--model` is
    passed, so the CLI resolves the model and the recorded label is the spec-side
    prediction `orchestration_runtime.default_agent_model_for_backend` supplies. That
    function's docstring is the ONE statement of how the CLI resolves it and of what the
    stamp does and does not claim; this sentence deliberately does not restate it. (It has
    been restated here four times, each against the launch shape of its day; the last —
    that the CLI's own default decides "and nothing else" — was measured false in issue
    #446. Another wording is not the fix; having one home for the rule is.) For `codex_cli` it is an operator
    omission, caught at run START by `validate_runnable` rather than at load, so that a
    configuration whose codex slug has been blanked still LOADS — and can be tested, and can be
    reported on — instead of failing where the rule cannot be named."""

    provider: str
    model: str = ""
    command: str = ""
    max_output_tokens: int | None = None
    # Reasoning effort, in the provider's own vocabulary (see `_EFFORT_LEVELS`). Empty means
    # "say nothing", which leaves the provider's own default in force.
    effort: str = ""
    capabilities: frozenset[str] = frozenset()
    # True when a level of the FILE named `model:` for this entry — as opposed to the value
    # arriving from a run-wide override or from the spec-side default label.
    # The conductor pins `--model` on a claude launch only when this is set: an operator who
    # wrote a model means it, while an undeclared one is deliberately left unpinned and
    # decided by the CLI (the repo's long-standing rule, and what keeps every
    # pre-issue-#28 run byte-identical).
    model_declared: bool = False
    # The field names a level on THIS entry's provider actually wrote, as opposed to inherited.
    # `apply_defaults_overrides` needs it: value equality cannot tell an inherited `opus` from
    # a per-substep one deliberately pinned to the same string, and a run-wide override must
    # move the first and leave the second.
    declared: frozenset[str] = frozenset()
    # The workshop leaf's two bounds: `max_wrapper_calls` wrapper calls (a producing entry's
    # only) and `lineage_timeout_s` seconds per lineage (every entry's; `_validate_assignment`,
    # `_defaults_entry`).
    max_wrapper_calls: int | None = None
    lineage_timeout_s: float | None = None

    def supports(self, capability: str) -> bool:
        """Fail-closed capability test: an unknown capability name is NOT supported.

        A typo in a call site must read as "this provider cannot do that" and take the
        conservative branch, never as an accidental grant."""
        return capability in self.capabilities

    @property
    def backend_token(self) -> str:
        return PROVIDER_BACKEND_TOKENS.get(self.provider, self.provider)

    def provenance(self) -> dict[str, str]:
        """The per-leaf provenance row recorded in the invocation record.

        `command` is part of it because two leaves can share a backend TOKEN and still run
        different executables; an audit that attributes a CLI version has to be able to tell
        them apart."""
        row = {
            "provider": self.provider,
            "backend": self.backend_token,
            "model": self.model,
            "command": self.command,
            "effort": self.effort,
        }
        # The bounds the entry has, never a `"None"` it does not: a judging (reading) entry
        # states no call budget (issue #534 step 3). A row recorded before issue #534 PR-J4-b
        # may also carry `leaf`, which named the leaf model when an entry selected one.
        if self.max_wrapper_calls is not None:
            row["max_wrapper_calls"] = str(self.max_wrapper_calls)
        if self.lineage_timeout_s is not None:
            row["lineage_timeout_s"] = str(self.lineage_timeout_s)
        return row


# --- parsing helpers -----------------------------------------------------------------

def _require_mapping(value: Any, where: str, rule: str = "llm_config_not_a_mapping") -> dict:
    """The mapping at `where`, with an ABSENT value (`None`) reading as empty.

    `None` only — never `or {}`. An empty sequence is falsy, so `generate: []` would coerce to
    `{}` and read as "this phase overrides nothing", silently discarding what the operator
    wrote and running the inherited provider and model. `generate:` with no value is the
    spelling that legitimately means nothing; anything else that is not a mapping is an
    error."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise LlmConfigError(rule, f"expected a mapping, got {type(value).__name__}", where=where)
    return value


def _clean_str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise LlmConfigError(
            "llm_config_invalid_field",
            f"expected a string, got {type(value).__name__}", where=where)
    return value.strip()


def _layer_fields(raw: Mapping[str, Any], where: str) -> dict[str, Any]:
    """Validate one document level's entry fields and return them normalized.

    `substeps` / `phases` are structural and stripped by the caller before this runs."""
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in _ENTRY_FIELDS:
            # `leaf:` is the one key an operator's pre-PR-J4-b file (and a stale document)
            # still writes, so its refusal names the migration.
            retired = ("; `leaf:` was retired in issue #534 PR-J4-b (every LLM leaf is a "
                       "workshop leaf): delete the line" if key == "leaf" else "")
            raise LlmConfigError(
                "llm_config_unknown_key",
                f"unknown key {key!r}; accepted: {', '.join(sorted(_ENTRY_FIELDS))}{retired}",
                where=f"{where}.{key}")
        loc = f"{where}.{key}"
        if key in ("provider", "model", "command", "effort"):
            out[key] = _clean_str(value, loc)
        elif key == "max_wrapper_calls":
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise LlmConfigError(
                    "llm_config_invalid_field",
                    f"expected an integer >= 1, got {value!r}", where=loc)
            out[key] = int(value)
        elif key == "lineage_timeout_s":
            # `math.isfinite` as well as `> 0`: YAML reads `.nan` and `.inf` as floats, and
            # both slip past a `<= 0` test — a configuration advertising a positive wall-clock
            # bound would then carry a deadline that never fires or never holds.
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value <= 0):
                raise LlmConfigError(
                    "llm_config_invalid_field",
                    f"expected a positive, finite number, got {value!r}", where=loc)
            out[key] = float(value)
        elif key == "max_output_tokens":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise LlmConfigError(
                    "llm_config_invalid_field",
                    f"expected a positive integer, got {value!r}", where=loc)
            out[key] = int(value)
        elif key == "capabilities":
            if not isinstance(value, list) or not all(isinstance(c, str) for c in value):
                raise LlmConfigError(
                    "llm_config_invalid_field",
                    f"expected a list of capability names, got {value!r}", where=loc)
            caps = frozenset(c.strip() for c in value)
            unknown = sorted(caps - KNOWN_CAPABILITIES)
            if unknown:
                raise LlmConfigError(
                    "llm_config_invalid_field",
                    f"unknown capability name(s): {', '.join(unknown)}; accepted: "
                    f"{', '.join(sorted(KNOWN_CAPABILITIES))}", where=loc)
            out[key] = caps
    return out


def _merge_layers(
    layers: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], frozenset[str], frozenset[str]]:
    """Resolve `defaults` -> `phases.<phase>` -> `...substeps.<substep>` into one field map.

    Two kinds of field, resolved differently:

    * **Transport-neutral** fields (`max_output_tokens`) inherit plainly: the deepest level
      that names one wins.
    * **Provider-scoped** fields (`model`, `command`, `effort`, `capabilities`) are
      contributed only by levels whose EFFECTIVE provider is the one this
      entry ends up on. A `model` chosen for `claude_cli` names nothing under
      `codex_cli`, so a level that switches provider contributes none of the outer
      level's — and, symmetrically, a level that switches BACK re-inherits from the levels that
      share its provider. Resolving against effective providers rather than folding pairwise is
      what makes that second half true: pairwise folding drops a field permanently at the first
      switch, so `defaults(claude) -> test_contract(codex) -> test_contract.verify(claude)` silently
      lost the operator's `defaults.command` wrapper on that one leaf.

    Returns `(fields, declared_on_this_provider, declared_below_defaults)`. The second tells
    `_finalize_entry` a field the operator wrote for THIS provider from one that merely
    inherited, which is what makes a non-applicable field an error only where it can be acted
    on. The third is narrower — the field was written at a level BELOW `defaults`, i.e. per
    phase or per substep — and is what `apply_defaults_overrides` needs: a run-wide flag
    overrides `defaults` and everything that took its value from `defaults`, but not a
    per-substep value the operator pinned deliberately."""
    effective: list[tuple[str, Mapping[str, Any]]] = []
    provider = ""
    for layer in layers:
        provider = str(layer.get("provider") or "") or provider
        effective.append((provider, layer))
    final_provider = provider

    merged: dict[str, Any] = {}
    declared: set[str] = set()
    declared_local: set[str] = set()
    for index, (layer_provider, layer) in enumerate(effective):
        for key, value in layer.items():
            if key in _PROVIDER_SCOPED_FIELDS and layer_provider != final_provider:
                continue
            merged[key] = value
            if layer_provider == final_provider:
                declared.add(key)
                if index > 0:                    # layer 0 IS `defaults`
                    declared_local.add(key)
    if final_provider:
        merged["provider"] = final_provider
    return merged, frozenset(declared), frozenset(declared_local)


def _finalize_entry(fields: Mapping[str, Any], where: str,
                    declared_here: frozenset[str] = frozenset(),
                    declared_local: frozenset[str] = frozenset()) -> ResolvedLeafEntry:
    """Turn a merged field map into a validated `ResolvedLeafEntry`.

    `declared_here` names the fields written by a level that shares this entry's provider —
    the ones an operator can act on. A field that only INHERITED from a level on another
    provider and does not apply here is dropped silently, because there is no key in the
    document to point at and nothing was misconfigured."""
    provider = str(fields.get("provider") or "")
    if not provider:
        raise LlmConfigError(
            "llm_config_missing_provider",
            "no provider resolved for this entry; set `provider:` here or in `defaults`",
            where=where)
    if provider not in SUPPORTED_PROVIDERS:
        raise LlmConfigError(
            "llm_config_unknown_provider",
            f"unknown provider {provider!r}; accepted: {', '.join(sorted(SUPPORTED_PROVIDERS))}",
            where=f"{where}.provider")

    for field in sorted(_FIELDS_NOT_APPLICABLE.get(provider, frozenset())):
        # PRESENCE, not truthiness: writing an inapplicable field is the error, whatever its value.
        if field not in fields:
            continue
        if field in declared_here:
            raise LlmConfigError(
                "llm_config_field_not_applicable",
                f"field {field!r} does not apply to provider {provider!r}",
                where=f"{where}.{field}")
        fields = {k: v for k, v in fields.items() if k != field}

    effort = str(fields.get("effort") or "").strip().lower()
    if effort and effort not in _EFFORT_LEVELS.get(provider, frozenset()):
        raise LlmConfigError(
            "llm_config_invalid_field",
            f"effort {effort!r} is not a level provider {provider!r} accepts; accepted: "
            f"{', '.join(sorted(_EFFORT_LEVELS.get(provider, frozenset())))}",
            where=f"{where}.effort")

    allowed = PROVIDER_CAPABILITIES[provider]
    declared = fields.get("capabilities")
    if declared is None:
        capabilities = allowed
    else:
        excess = sorted(frozenset(declared) - allowed)
        if excess:
            raise LlmConfigError(
                "llm_config_capability_exceeds_provider",
                f"provider {provider!r} does not have capability/-ies {', '.join(excess)}; "
                f"`capabilities:` may only restrict {', '.join(sorted(allowed))}",
                where=f"{where}.capabilities")
        capabilities = frozenset(declared)

    return ResolvedLeafEntry(
        model_declared="model" in declared_here,
        declared=frozenset(declared_local),
        provider=provider,
        model=str(fields.get("model") or ""),
        command=str(fields.get("command") or ""),
        max_output_tokens=fields.get("max_output_tokens"),
        effort=effort,
        capabilities=capabilities,
        max_wrapper_calls=fields.get("max_wrapper_calls"),
        lineage_timeout_s=(float(fields["lineage_timeout_s"])
                           if fields.get("lineage_timeout_s") is not None else None),
    )


# --- the config ----------------------------------------------------------------------

@dataclass(frozen=True)
class LlmConfig:
    """A loaded, fully validated leaf-LLM configuration.

    `entries` holds an entry for EVERY LLM leaf (every pair), always — resolution is total,
    so no caller has to re-implement the fallback to `defaults`. `defaults` additionally serves
    the one launch that carries no phase/substep at all (the `escalate` diagnostician), which
    is why it is resolved as a READING workshop entry (`_defaults_entry`)."""

    path: str
    sha256: str
    defaults: ResolvedLeafEntry
    entries: Mapping[tuple[str, str], ResolvedLeafEntry]
    # The exact bytes `sha256` describes and `entries` were resolved from. Carried so a caller
    # can persist a snapshot of the launched configuration WITHOUT a second read — which would
    # be a different file if the operator edits it in between, and would then hash to something
    # the recorded pin does not describe. Defaults to empty for the hand-built instances in
    # tests, which have no file behind them.
    raw: bytes = b""

    def entry_for(self, phase: str | None, substep: str | None) -> ResolvedLeafEntry:
        """The entry for one launch. `(None, None)` — a launch with no phase/substep, i.e.
        `escalate` — resolves to `defaults`, as does any pair that is not an LLM leaf (a
        deterministic substep never launches, but callers may ask defensively)."""
        if phase is None or substep is None:
            return self.defaults
        return self.entries.get((phase, substep), self.defaults)

    def backend_token(self, entry: ResolvedLeafEntry) -> str:
        return entry.backend_token

    @property
    def providers(self) -> frozenset[str]:
        """Every distinct provider this config can launch (defaults included)."""
        return frozenset({self.defaults.provider} | {e.provider for e in self.entries.values()})

    @property
    def is_uniform(self) -> bool:
        return len(self.providers) == 1

    def provenance_map(self) -> dict[str, dict[str, str]]:
        """Per-leaf provider/model, keyed `"<phase>.<substep>"` (plus `"defaults"`).

        Recorded in the invocation record so a mixed closure is legible to cost / A-B audits
        without re-reading the config file (which may since have changed)."""
        out = {"defaults": self.defaults.provenance()}
        for (phase, substep), entry in sorted(self.entries.items()):
            out[f"{phase}.{substep}"] = entry.provenance()
        return out

    def cli_launch_identity(self) -> tuple[str, str]:
        """The `(backend_token, command)` the run's `init` and preflight speak.

        Those two take ONE backend token, and its parser is
        `choices=sorted(SUPPORTED_BACKENDS)` = {claude, codex}: the `defaults` entry's. The
        preflight probes every provider through `--llm-config`; this token is only its
        top-level description."""
        return self.defaults.backend_token, (self.defaults.command
                                             or self.defaults.backend_token)

    def validate_runnable(self) -> None:
        """Run-start checks that are deliberately NOT applied at load.

        A codex entry whose slug the operator has blanked must LOAD — that is a document one
        can still read, diff and test — while still failing before a run that would launch
        `codex exec --model ''`."""
        for label, entry in self._labelled_entries():
            if entry.provider != "codex_cli":
                continue
            # The generic `codex` alias is as unusable as no model at all — the CLI resolves it
            # to whatever it currently prefers, so the leaf's recorded provenance would not name
            # what ran. It used to be caught by the run-wide flag guard in `run_workflow`; with
            # that gone this is the only place left that can catch it BEFORE init and preflight
            # have created an orchestration the operator then has to clean up.
            if not entry.model or entry.model.strip().lower() == "codex":
                got = f"{entry.model.strip()!r}" if entry.model.strip() else "no model"
                raise LlmConfigError(
                    "llm_config_codex_cli_requires_model",
                    f"provider 'codex_cli' has no runtime model alias to resolve ({got}): set "
                    f"`model:` to an explicit slug for this entry or in `defaults`",
                    where=label)

    def _labelled_entries(self) -> list[tuple[str, ResolvedLeafEntry]]:
        out = [("defaults", self.defaults)]
        out += [(f"phases.{p}.substeps.{s}", e) for (p, s), e in sorted(self.entries.items())]
        return out


def _validate_assignment(phase: str, substep: str, entry: ResolvedLeafEntry, where: str) -> None:
    """Reject an entry that cannot run the substep it was assigned to.

    Every LLM leaf is a workshop leaf (issue #534 PR-J4-b). An entry must have the capability
    that requires (`required_capabilities`), stated as a capability comparison rather than a
    provider name test — the declared set is the authority, and `capabilities:` may narrow it.
    It states the bounds its KIND is served (`WORKSHOP_BOUND_FIELDS_BY_KIND`: a producing entry
    `max_wrapper_calls` and `lineage_timeout_s`; a reading entry `lineage_timeout_s` and NOT
    `max_wrapper_calls`, a budget of calls no operation is served to), and on a reading pair it
    names a provider in `WORKSHOP_READING_PROVIDERS`."""
    for cap in sorted(required_capabilities(phase, substep)):
        if not entry.supports(cap):
            raise LlmConfigError(
                "llm_config_capability_insufficient_for_substep",
                f"substep {phase}.{substep} requires capability {cap!r}, which provider "
                f"{entry.provider!r} does not have here (it has "
                f"{', '.join(sorted(entry.capabilities)) or '(none)'}); every LLM leaf is a "
                f"workshop leaf", where=where)
    reading = (phase, substep) in WORKSHOP_READING_SUBSTEPS
    missing = [f for f in WORKSHOP_BOUND_FIELDS_BY_KIND["reading" if reading else "producing"]
               if getattr(entry, f) is None]
    if missing:
        kind = "judging" if reading else "producing"
        raise LlmConfigError(
            "llm_config_workshop_bound_missing",
            f"the {kind} substep {phase}.{substep} must state "
            f"{' and '.join(WORKSHOP_BOUND_FIELDS_BY_KIND['reading' if reading else 'producing'])}"
            f" under phases.{phase}.substeps.{substep} (missing: {', '.join(missing)}); there "
            f"is no default bound, and no level inherits one",
            where=f"phases.{phase}.substeps.{substep}")
    if reading and entry.max_wrapper_calls is not None:
        raise LlmConfigError(
            "llm_config_workshop_bound_not_served",
            f"max_wrapper_calls bounds a workshop leaf's wrapper operations, and "
            f"{phase}.{substep} is a judging substep: a judging lineage is served no "
            f"operation, so the bound would bound nothing; state lineage_timeout_s alone",
            where=f"{where}.max_wrapper_calls")
    if reading and entry.provider not in WORKSHOP_READING_PROVIDERS:
        raise LlmConfigError(
            "llm_config_workshop_reading_unsupported_on_provider",
            f"the judging substep {phase}.{substep} runs on "
            f"{', '.join(sorted(WORKSHOP_READING_PROVIDERS))} only; provider "
            f"{entry.provider!r} has no reading tool surface", where=f"{where}.provider")


#: The workshop field `defaults` states for ITS OWN launch, the `escalate` diagnostician (issue
#: #534 PR-J4-a): the reading kind's one bound. Never inherited by a substep entry
#: (`_inheritable_default_fields`).
DEFAULTS_WORKSHOP_FIELDS: frozenset[str] = frozenset({"lineage_timeout_s"})


def _refuse_workshop_fields_outside_a_substep(fields: Mapping[str, Any], where: str) -> None:
    """`WORKSHOP_ENTRY_FIELDS` are substep-scoped: refused at a phase, and at `defaults` except
    `DEFAULTS_WORKSHOP_FIELDS`, which bound the diagnostician `defaults` itself serves.
    `leaf` is no member since issue #534 PR-J4-b: it is refused everywhere, as an unknown entry
    key (`_layer_fields`)."""
    exempt = DEFAULTS_WORKSHOP_FIELDS if where == "defaults" else frozenset()
    present = sorted((set(fields) & WORKSHOP_ENTRY_FIELDS) - exempt)
    if present:
        raise LlmConfigError(
            "llm_config_workshop_field_not_substep_scoped",
            f"{', '.join(present)} may be written only under phases.<phase>.substeps.<substep>"
            f" (`defaults` takes lineage_timeout_s alone, the escalate diagnostician's bound): "
            f"they bound one substep's lineage, and no level inherits them",
            where=f"{where}.{present[0]}")


def _inheritable_default_fields(default_fields: Mapping[str, Any]) -> dict[str, Any]:
    """The `defaults` fields a substep entry inherits: every one but `DEFAULTS_WORKSHOP_FIELDS`.
    `_merge_layers` copies every layer-0 field not provider-scoped into every entry, so without
    this the diagnostician's bound would reach each substep entry, which then would not state
    its own (`llm_config_workshop_bound_missing` is what keeps every bound substep-scoped)."""
    return {k: v for k, v in default_fields.items() if k not in DEFAULTS_WORKSHOP_FIELDS}


def _defaults_entry(default_fields: Mapping[str, Any]) -> ResolvedLeafEntry:
    """The resolved `defaults` entry: the diagnostician's, a READING workshop leaf (issue #534
    PR-J4-a) — `lineage_timeout_s` is required and `max_wrapper_calls` refused
    (`_refuse_workshop_fields_outside_a_substep`)."""
    declared = frozenset(default_fields)
    base = _finalize_entry(_inheritable_default_fields(default_fields), "defaults", declared)
    if not base.supports(CAP_WORKSHOP) or base.provider not in WORKSHOP_READING_PROVIDERS:
        raise LlmConfigError(
            "llm_config_defaults_not_workshop",
            f"`defaults` runs the one launch that carries no phase/substep of its own (the "
            f"`escalate` diagnostician), and that launch is a READING workshop leaf; it needs "
            f"the {CAP_WORKSHOP!r} capability on a provider in "
            f"{', '.join(sorted(WORKSHOP_READING_PROVIDERS))}; provider {base.provider!r} has "
            f"capabilities {', '.join(sorted(base.capabilities)) or '(none)'}",
            where="defaults")
    if default_fields.get("lineage_timeout_s") is None:
        raise LlmConfigError(
            "llm_config_workshop_bound_missing",
            "`defaults` must state lineage_timeout_s (missing: lineage_timeout_s): it bounds "
            "the `escalate` diagnostician's lineage, which `defaults` serves; there is no "
            "default bound, and no substep entry inherits it", where="defaults")
    return _finalize_entry(dict(default_fields), "defaults", declared)


def load_llm_config(path: str | Path, *, content: bytes | None = None) -> LlmConfig:
    """Load and fully validate a leaf-LLM configuration file.

    Every rejection raises `LlmConfigError` with a named `rule`. Run-start-only checks live in
    `LlmConfig.validate_runnable`.

    `content` supplies the bytes instead of reading `path`, for a caller that must hash, parse
    and act on ONE snapshot — `path` is then only what gets recorded. Reading the file twice
    leaves a window in which the two answers describe different bytes."""
    p = Path(path)
    if content is not None:
        try:
            return _build_llm_config(p, content)
        except UnicodeDecodeError as exc:
            raise LlmConfigError(
                "llm_config_unreadable", f"cannot decode {p} as UTF-8: {exc}",
                where=str(p)) from exc
    try:
        # ONE read, hashed and parsed: `config_sha256(p)` would re-open the file, so a
        # replacement between the two would resolve the entries from the old bytes while
        # recording a pin describing the new ones — an invocation claiming a configuration
        # the run did not use, and a resume that then accepts it.
        raw = p.read_bytes()
    except OSError as exc:
        raise LlmConfigError(
            "llm_config_unreadable", f"cannot read {p}: {exc}", where=str(p)) from exc
    try:
        return _build_llm_config(p, raw)
    except UnicodeDecodeError as exc:
        raise LlmConfigError(
            "llm_config_unreadable", f"cannot decode {p} as UTF-8: {exc}",
            where=str(p)) from exc


def _build_llm_config(p: Path, raw: bytes) -> LlmConfig:
    """Parse and validate ONE snapshot of bytes; `p` is only the recorded path."""
    text = raw.decode("utf-8")
    try:
        doc = yaml.load(text, Loader=_NoDuplicateKeyLoader)
    except yaml.YAMLError as exc:
        raise LlmConfigError(
            "llm_config_unreadable", f"cannot parse {p} as YAML: {exc}", where=str(p)) from exc
    if doc is None:
        doc = {}
    _require_mapping(doc, str(p))

    # `key=repr`: a malformed document can mix key TYPES (`1: x` next to `foo: y`), and
    # sorting those against each other raises a TypeError that escapes the named-rejection
    # contract as a traceback in the caller's startup path.
    unknown = sorted(set(doc) - {"defaults", "phases"}, key=repr)
    if unknown:
        raise LlmConfigError(
            "llm_config_unknown_key",
            f"unknown top-level key(s): {', '.join(map(repr, unknown))}; accepted: "
            f"'defaults', 'phases'", where=str(p))

    defaults_raw = _require_mapping(doc.get("defaults"), "defaults")
    default_fields = _layer_fields(defaults_raw, "defaults")
    _refuse_workshop_fields_outside_a_substep(default_fields, "defaults")
    defaults = _defaults_entry(default_fields)
    default_fields = _inheritable_default_fields(default_fields)

    phases_raw = _require_mapping(doc.get("phases"), "phases")
    resolved: dict[tuple[str, str], ResolvedLeafEntry] = {}
    phase_fields: dict[str, dict[str, Any]] = {}
    seen_phases: set[str] = set()
    for phase, phase_doc in phases_raw.items():
        if isinstance(phase, str) and phase.strip() in seen_phases:
            raise LlmConfigError(
                "llm_config_duplicate_key",
                f"phase {phase!r} names {phase.strip()!r}, which is already assigned in this "
                f"document; the later spelling would silently replace the earlier one",
                where=f"phases.{phase}")
        if isinstance(phase, str):
            seen_phases.add(phase.strip())
        if not isinstance(phase, str) or phase.strip() not in LLM_LEAF_PHASES:
            detail = ""
            if isinstance(phase, str) and phase.strip() in ("build", "validate"):
                detail = (f" ({phase.strip()!r} is contractually deterministic and launches "
                          f"no LLM leaf)")
            raise LlmConfigError(
                "llm_config_unknown_phase",
                f"unknown phase {phase!r}{detail}; phases with an LLM leaf: "
                f"{', '.join(sorted(LLM_LEAF_PHASES))}", where=f"phases.{phase}")
        phase = phase.strip()
        where = f"phases.{phase}"
        phase_doc = _require_mapping(phase_doc, where)
        substeps_raw = _require_mapping(phase_doc.get("substeps"), f"{where}.substeps")
        phase_fields[phase] = _layer_fields(
            {k: v for k, v in phase_doc.items() if k != "substeps"}, where)
        _refuse_workshop_fields_outside_a_substep(phase_fields[phase], where)
        for substep, substep_doc in substeps_raw.items():
            key = (phase, substep.strip() if isinstance(substep, str) else substep)
            if key in resolved:
                raise LlmConfigError(
                    "llm_config_duplicate_key",
                    f"substep {substep!r} names {key[1]!r}, which is already assigned under "
                    f"{phase!r}; the later spelling would silently replace the earlier one",
                    where=f"{where}.substeps.{substep}")
            if key not in LLM_LEAF_SUBSTEPS:
                raise LlmConfigError(
                    "llm_config_unknown_substep",
                    f"{phase!r} has no LLM leaf substep {substep!r}; LLM leaves of this phase: "
                    f"{', '.join(sorted(s for p, s in LLM_LEAF_SUBSTEPS if p == phase))}",
                    where=f"{where}.substeps.{substep}")
            sub_where = f"{where}.substeps.{key[1]}"
            merged, declared, declared_local = _merge_layers((
                default_fields, phase_fields[phase],
                _layer_fields(_require_mapping(substep_doc, sub_where), sub_where)))
            entry = _finalize_entry(merged, sub_where, declared, declared_local)
            _validate_assignment(key[0], key[1], entry, sub_where)
            resolved[key] = entry

    # Every LLM leaf gets an entry, so no consumer re-implements the fallback.
    for key in sorted(LLM_LEAF_SUBSTEPS):
        if key in resolved:
            continue
        phase, substep = key
        where = f"phases.{phase}"
        merged, declared, declared_local = _merge_layers(
            (default_fields, phase_fields.get(phase, {})))
        entry = _finalize_entry(merged, where if phase in phase_fields else "defaults",
                                declared, declared_local)
        _validate_assignment(phase, substep, entry,
                             where if phase in phase_fields else "defaults")
        resolved[key] = entry

    return LlmConfig(
        path=str(p),
        sha256=_sha256_bytes(raw),
        defaults=defaults,
        entries=dict(resolved),
        raw=raw,
    )


# --- hashing / paths -----------------------------------------------------------------

def _sha256_bytes(raw: bytes) -> str:
    """`"sha256:<hex>"` of bytes already in hand — the same string form `config_sha256`
    produces for a file, so a snapshot hash and an on-disk hash are directly comparable."""
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def config_sha256(path: str | Path) -> str:
    """The config file's SHA-256 as `"sha256:<hex>"`, or `"sha256:missing"`.

    Same primitive and same string form as `orchestration_runtime._compute_sha256` (duplicated
    rather than imported to keep this module free of that dependency; a drift guard in the
    tests compares the two on the same bytes). Hashing FILE BYTES, not the resolved
    configuration, is deliberate: it is what the resume gate compares, and a comment change
    that cannot alter behavior is still a change the operator should re-affirm."""
    p = Path(path)
    if not p.exists():
        return "sha256:missing"
    digest = hashlib.sha256()
    try:
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                digest.update(chunk)
    except OSError:
        # A file that exists but cannot be read (a permission change, a storage error) is not
        # an exception the callers are shaped for: the resume gate would exit with a traceback
        # instead of its structured refusal. It is a value that can never equal a recorded
        # hash, which routes it to exactly that refusal.
        return "sha256:unreadable"
    return f"sha256:{digest.hexdigest()}"


# The operator-owned configuration `run_workflow.py` loads when nobody passes `--llm-config`,
# resolved against `--repo-root`. It is deliberately NOT a tracked file: editing which model runs
# which leaf is an operator decision, and making it a tracked file forces every operator who
# makes one to carry a permanent local diff.
DEFAULT_CONFIG_FILENAME = "llm.yaml"

# The samples to copy it from, in the order the missing-file message offers them.
SAMPLE_CONFIG_DIR = "docs/examples"
SAMPLE_CONFIG_NAMES: tuple[str, ...] = (
    "llm_claude.example.yaml",
    "llm_codex.example.yaml",
)


def default_config_path(repo_root: str | Path) -> Path:
    """`<repo_root>/llm.yaml` — the default configuration, whether or not it exists."""
    return Path(repo_root) / DEFAULT_CONFIG_FILENAME


def resolve_default_config_path(repo_root: str | Path) -> Path:
    """`default_config_path`, existence-checked.

    There is deliberately NO fallback to a shipped or installed copy. A run that silently used
    some other file would resolve its models from a document the operator never opened, and the
    recorded pin would then name a path the resume gate cannot reconcile with what they see. A
    missing default is a startup failure that names the file and the command that creates it."""
    path = default_config_path(repo_root)
    if path.exists():
        return path
    # Anchored to `repo_root`, NOT relative. The run's root is `--repo-root`, which need not be
    # the shell's working directory — and when it is not, a relative `cp` copies between two
    # directories the run is not using, leaving the default still missing and the next run
    # failing identically. The one message whose whole job is to be pasted has to work from
    # wherever it is pasted — hence also `shlex.quote`: an absolute path is the operator's, and
    # a root containing a space splits into extra arguments that `cp` either rejects or, worse,
    # acts on.
    # The samples are the FRAMEWORK's files, so their source is the framework root, never
    # the Project's (issue #705); the destination is the Project's default path.
    from tools.framework_root import FRAMEWORK_ROOT
    samples = "\n  ".join(
        shlex.join(["cp", str(FRAMEWORK_ROOT / SAMPLE_CONFIG_DIR / name), str(path)])
        for name in SAMPLE_CONFIG_NAMES)
    # No `where=`: `LlmConfigError.__str__` appends " (at <where>)", which would land on the
    # LAST line of the `cp` list above and render as part of a command the operator is being
    # told to copy. The path is already named in the first sentence — this is the first message
    # a new operator sees, and it has to be paste-safe.
    raise LlmConfigError(
        "llm_config_default_missing",
        f"no leaf-LLM configuration at {path}. This file decides which model runs each LLM "
        f"leaf; there is no default to fall back to, because a run resolved from a file nobody "
        f"chose is a run nobody can reproduce. Copy one of the samples and edit it, or pass "
        f"--llm-config <path> to name a different one:\n  {samples}")


def apply_defaults_overrides(
    cfg: LlmConfig, *, model: str = "", command: str = ""
) -> LlmConfig:
    """Return `cfg` with run-wide `model` / `command` overrides applied.

    The production caller is the preflight subprocess, which re-applies the values `main`
    already resolved (`--llm-config-defaults-model` / `-command`) so that the probe describes
    the launch surface the run will actually use rather than the file's unaltered `defaults`.

    The override reaches every entry that inherited the corresponding field from `defaults`;
    an entry that set its own is left alone, and an entry on a DIFFERENT provider than
    `defaults` is never touched (a run-wide value describes one backend, and forcing e.g. a
    claude model alias onto a codex entry would be exactly the provider-scope leak that
    `_merge_layers` exists to prevent). `sha256` still describes the file on disk."""
    model = (model or "").strip()
    command = (command or "").strip()
    if not model and not command:
        return cfg

    def _override(entry: ResolvedLeafEntry, inherited: ResolvedLeafEntry,
                  *, is_defaults: bool = False) -> ResolvedLeafEntry:
        if entry.provider != inherited.provider:
            return entry

        def _inherited(field: str) -> bool:
            """The entry took this field from `defaults` rather than declaring its own.

            DECLARATION, not value equality: a `source_review.verify.model: opus` written next to a
            `defaults.model: opus` is a deliberate pin that happens to agree, and a run-wide
            `sonnet` must not move it. `defaults` itself is always overridable — that is what
            a run-wide value overrides."""
            return is_defaults or field not in entry.declared

        changes: dict[str, Any] = {}
        if model and entry.model == inherited.model and _inherited("model"):
            changes["model"] = model
            # ...and the value is no longer one the FILE declared, so it is not pinned onto
            # the launch. A run-wide value is an ALIAS, whose contract is that it leaves the
            # model unpinned; without this the same value behaved two ways depending on whether
            # the file happened to declare one of its own.
            changes["model_declared"] = False
        if (command
                and entry.command == inherited.command and _inherited("command")):
            changes["command"] = command
        return ResolvedLeafEntry(**{**entry.__dict__, **changes}) if changes else entry

    new_defaults = _override(cfg.defaults, cfg.defaults, is_defaults=True)
    entries = {k: _override(e, cfg.defaults) for k, e in cfg.entries.items()}
    return LlmConfig(path=cfg.path, sha256=cfg.sha256, raw=cfg.raw,
                     defaults=new_defaults, entries=entries)


def describe_providers(cfg: LlmConfig) -> list[dict[str, str]]:
    """One row per DISTINCT provider the config can launch, for preflight (Phase 4).

    Deduplicated on the launch surface that a probe actually exercises — the backend token plus
    the command — so two entries differing only in model are probed once."""
    seen: dict[tuple[str, str], dict[str, str]] = {}
    for _, entry in [("defaults", cfg.defaults)] + sorted(
            ((f"{p}.{s}", e) for (p, s), e in cfg.entries.items())):
        key = (entry.backend_token, entry.command)
        if key in seen:
            continue
        seen[key] = {
            "backend": entry.backend_token,
            "provider": entry.provider,
            "command": entry.command,
        }
    return [seen[k] for k in sorted(seen)]


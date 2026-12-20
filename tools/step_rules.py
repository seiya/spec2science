"""The Step rules of a `controlled_spec.md` (issue #865, Part 2): the reader and Compile's check.

A node whose `controlled_spec.md` §6 holds a `### 6.<n> Step rules` subsection states, in one
fenced YAML block, how a case's time step is chosen (`docs/CONTROLLED_SPEC.md` §6):

    intermediates:        # optional: named expressions, in order, read as derived.<name>
      dx: "inputs.grid.L_x / inputs.grid.nx"
    dt_choices: ["2", "1"]     # either: positive decimals, the first the default
    dt_max: "inputs.dt_scale * 0.45 / derived.lam0"   # or: the largest admitted step

The subsection is found by its title, not its number: a node may already have a `### 6.1` of
another title. Compile checks the block's form (`step_rules_violations`) and writes nothing of
it into `interface.yaml`; a reader takes the rules from `controlled_spec.md` itself
(`load_step_rules`). This whole file is in Compile's transformation pin
(`tools/tests/test_derivation_transformation_drift.py::interface_tuple`); the plan computed from
the rules is `tools/input_resolution.py`.

The Exchanges subsection (issue #865 Part 3), `### 6.<n> Exchanges`, is found the same way and
holds one fenced YAML block, `exchanges:` a list of entries: `id` (unique), an optional
`argument` (the rank-0 real `in` dummy of `<spec_id>__step` holding the exchange's interval in
seconds, which the step plan lands on: `tools/input_resolution.py` `case_periods`) and further
keys the host only compares (`parse_exchanges`, `exchange_violations`, `load_exchanges`).

An expression is the grammar of the IR's `derived` (`tools/primary_evidence.py`): `inputs.*`,
a coordinate, a constant, `initial.<v>` and an intermediate written before it (`derived.<name>`;
a case's own `derived` entries are not visible here).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from tools import yaml_cache

#: The title of the subsection, under any `### 6.<n>` number.
STEP_RULES_HEADING = re.compile(r"^###\s+6\.\d+\s+Step rules\s*$")
#: The title of the Exchanges subsection (issue #865 Part 3), under any `### 6.<n>` number.
EXCHANGES_HEADING = re.compile(r"^###\s+6\.\d+\s+Exchanges\s*$")
_ANY_HEADING = re.compile(r"^#{1,6}\s")
_FENCE = re.compile(r"(?ms)^```[^\n]*\n(.*?)^```[^\n]*$")
_KEYS = frozenset({"intermediates", "dt_choices", "dt_max"})
#: A positive decimal as `dt_choices` and an explicit `dt` spell it (ASCII digits).
DECIMAL = re.compile(r"^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$")


class StepRulesError(ValueError):
    """The Step rules block is malformed: `violations` says why, one entry per finding."""

    def __init__(self, violations: list[str]) -> None:
        super().__init__("; ".join(violations))
        self.violations = violations


@dataclass(frozen=True)
class StepRules:
    intermediates: tuple[tuple[str, str], ...]
    dt_choices: tuple[Fraction, ...] | None
    dt_max: str | None


def step_rules_fence(text: str) -> tuple[str | None, str | None]:
    """``(fence_body, error)`` of the Step rules subsection of a `controlled_spec.md` text:
    ``(None, None)`` when §6 has no such subsection; an error when there are two, or when the
    subsection does not hold exactly one fenced block."""
    return _subsection_fence(text, STEP_RULES_HEADING, "Step rules")


def exchanges_fence(text: str) -> tuple[str | None, str | None]:
    """`step_rules_fence` of the Exchanges subsection."""
    return _subsection_fence(text, EXCHANGES_HEADING, "Exchanges")


def _subsection_fence(text: str, heading: re.Pattern[str], title: str
                      ) -> tuple[str | None, str | None]:
    from tools.validate_pipeline_semantics import _extract_controlled_spec_section

    section = _extract_controlled_spec_section(text, "6")
    if section is None:
        return (None, None)
    bodies: list[list[str]] = []
    current: list[str] | None = None
    in_fence = False
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        elif not in_fence and _ANY_HEADING.match(stripped):
            current = [] if heading.match(stripped) else None
            if current is not None:
                bodies.append(current)
            continue
        if current is not None:
            current.append(line)
    if not bodies:
        return (None, None)
    if len(bodies) > 1:
        return (None, f"§6 has more than one {title} subsection")
    blocks = _FENCE.findall("\n".join(bodies[0]) + "\n")
    if len(blocks) != 1:
        return (None, f"the {title} subsection holds {len(blocks)} fenced blocks, not one")
    return (blocks[0], None)


def parse_step_rules(body: str) -> StepRules:
    """The rules of a Step rules fence body. Raises `StepRulesError`."""
    from tools.primary_evidence import PrimaryEvidenceError, expr_names, parse_expr

    try:
        doc = yaml_cache.safe_load(body)
    except Exception as exc:  # noqa: BLE001 - any YAML error is the author's to repair
        raise StepRulesError([f"Step rules: not YAML ({str(exc)[:200]})"]) from None
    if not isinstance(doc, dict):
        raise StepRulesError(["Step rules: the block is not a mapping"])
    v: list[str] = []
    unknown = sorted(str(k) for k in doc if k not in _KEYS)
    if unknown:
        v.append(f"Step rules: unknown keys {unknown} (admitted: {sorted(_KEYS)})")
    if ("dt_choices" in doc) == ("dt_max" in doc):
        v.append("Step rules: exactly one of dt_choices and dt_max")

    def check_expr(what: str, text: Any, before: set[str]) -> str | None:
        if not isinstance(text, str):
            v.append(f"Step rules: {what} is not a string expression")
            return None
        try:
            refs = expr_names(parse_expr(text))
        except PrimaryEvidenceError as exc:
            v.append(f"Step rules: {what}: {exc}")
            return None
        for ref in refs:
            if ref.case is not None:
                v.append(f"Step rules: {what}: at('<case>') is not admitted")
            elif ref.kind == "derived" and ref.name not in before:
                v.append(f"Step rules: {what}: derived.{ref.name} is not an intermediate "
                         "written before it")
            elif ref.kind not in ("inputs", "name", "derived") and not (
                    ref.kind == "capture" and ref.point == "initial"):
                name = f"{ref.point}.{ref.name}" if ref.point else f"{ref.kind}.{ref.name}"
                v.append(f"Step rules: {what}: {name} is not admitted (inputs.*, coordinates, "
                         "constants, initial.<v> and earlier derived.<name>)")
        return text

    intermediates: list[tuple[str, str]] = []
    raw = doc.get("intermediates", {})
    if not isinstance(raw, dict):
        v.append("Step rules: intermediates is not a mapping of name -> expression")
        raw = {}
    for name, text in raw.items():
        expr = check_expr(f"intermediates.{name}", text, {n for n, _ in intermediates})
        if expr is not None:
            intermediates.append((name, expr))
    names = set(raw) if isinstance(raw, dict) else set()

    choices: tuple[Fraction, ...] | None = None
    if "dt_choices" in doc:
        raw_choices = doc["dt_choices"]
        if not isinstance(raw_choices, list):
            v.append("Step rules: dt_choices is not a list")
        else:
            parsed = []
            for item in raw_choices:
                if not isinstance(item, str) or not DECIMAL.match(item.strip()) \
                        or Fraction(item.strip()) <= 0:
                    v.append(f"Step rules: dt_choices entry {item!r} is not a positive "
                             "decimal string")
                else:
                    parsed.append(Fraction(item.strip()))
            choices = tuple(parsed)
    dt_max = None
    if "dt_max" in doc:
        dt_max = check_expr("dt_max", doc["dt_max"], names)
    if v:
        raise StepRulesError(v)
    return StepRules(tuple(intermediates), choices, dt_max)


def step_rules_violations(controlled_spec_path: Path) -> list[str]:
    """Compile's check of the Step rules subsection: [] when it is absent or well formed."""
    try:
        text = controlled_spec_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []   # the §5 reader reports an unreadable file
    body, error = step_rules_fence(text)
    if error:
        return [f"Step rules: {error}"]
    if body is None:
        return []
    try:
        parse_step_rules(body)
    except StepRulesError as exc:
        return exc.violations
    return []


def load_step_rules(controlled_spec_path: Path) -> StepRules | None:
    """The rules of a `controlled_spec.md`, None when it has no Step rules subsection. Raises
    `StepRulesError` on a malformed one (Compile refused it, so a certified node has none)."""
    body, error = step_rules_fence(controlled_spec_path.read_text(encoding="utf-8"))
    if error:
        raise StepRulesError([f"Step rules: {error}"])
    return None if body is None else parse_step_rules(body)


@dataclass(frozen=True)
class Exchange:
    """One entry of the Exchanges subsection (issue #865 Part 3): ``id``; ``argument``, the
    rank-0 real `in` dummy of `<spec_id>__step` holding its interval in seconds, None when the
    exchange has none (every step, or no interval); ``rest``, its other keys, values the host
    compares and never reads."""
    id: str
    argument: str | None
    rest: dict[str, Any]


def parse_exchanges(body: str) -> tuple[Exchange, ...]:
    """The exchanges of an Exchanges fence body. Raises `StepRulesError`."""
    try:
        doc = yaml_cache.safe_load(body)
    except Exception as exc:  # noqa: BLE001 - any YAML error is the author's to repair
        raise StepRulesError([f"Exchanges: not YAML ({str(exc)[:200]})"]) from None
    if not isinstance(doc, dict) or set(doc) != {"exchanges"} \
            or not isinstance(doc["exchanges"], list):
        raise StepRulesError(["Exchanges: the block is not one key `exchanges:` holding a list"])
    v: list[str] = []
    out: list[Exchange] = []
    for n, item in enumerate(doc["exchanges"], 1):
        if not isinstance(item, dict):
            v.append(f"Exchanges: entry {n} is not a mapping")
            continue
        eid, argument = item.get("id"), item.get("argument")
        if not isinstance(eid, str) or not eid.strip():
            v.append(f"Exchanges: entry {n} has no `id` string")
            continue
        if argument is not None and (not isinstance(argument, str) or not argument.strip()):
            v.append(f"Exchanges: {eid}: `argument` is not a dummy name")
            continue
        if any(e.id == eid.strip() for e in out):
            v.append(f"Exchanges: id {eid.strip()!r} is stated twice")
        out.append(Exchange(eid.strip(), argument.strip() if argument else None,
                            {k: val for k, val in item.items() if k not in ("id", "argument")}))
    if v:
        raise StepRulesError(v)
    return tuple(out)


def exchange_violations(controlled_spec_path: Path, step_real_inputs: frozenset[str]
                        ) -> list[str]:
    """Compile's check of the Exchanges subsection: [] when it is absent or well formed.
    ``step_real_inputs`` are the rank-0 real `in` dummies of the node's `<spec_id>__step`
    (§5.1). An exchange with an `argument` needs Step rules, which plan the step that interval
    is a multiple of: without them no plan runs and the interval would enter none."""
    try:
        text = controlled_spec_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []   # the §5 reader reports an unreadable file
    body, error = exchanges_fence(text)
    if error:
        return [f"Exchanges: {error}"]
    if body is None:
        return []
    try:
        exchanges = parse_exchanges(body)
    except StepRulesError as exc:
        return exc.violations
    v = [f"Exchanges: {e.id}: argument {e.argument!r} is not a rank-0 real `in` dummy of "
         f"the node's __step in §5.1 (those are {sorted(step_real_inputs)})"
         for e in exchanges if e.argument is not None and e.argument not in step_real_inputs]
    # a Step rules subsection that is present and malformed is its own finding
    if any(e.argument is not None for e in exchanges) and step_rules_fence(text) == (None, None):
        v.append("Exchanges: an exchange with an `argument` (an interval) needs a Step rules "
                 "subsection in §6, whose plan the interval enters")
    return v


def load_exchanges(controlled_spec_path: Path) -> tuple[Exchange, ...]:
    """The exchanges of a `controlled_spec.md`, () when it has no Exchanges subsection. Raises
    `StepRulesError` on a malformed one (Compile refused it, so a certified node has none)."""
    body, error = exchanges_fence(controlled_spec_path.read_text(encoding="utf-8"))
    if error:
        raise StepRulesError([f"Exchanges: {error}"])
    return () if body is None else parse_exchanges(body)

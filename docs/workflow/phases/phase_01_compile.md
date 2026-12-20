# Phase 1: Compile

## Overview
The phase that composes a node's **interface** (`interface.yaml`) from its specification. It is deterministic: the conductor runs it in its own process (`workflow_conductor._compile_inproc`), launches no leaf, and spends no tokens. `TestContract` (`phase_01_test_contract.md`) merges the interface with the sections its author writes into the IR (`spec.ir.yaml`), which every later phase reads.

## I/O contract
- execution input: `controlled_spec.md` §5 and §5.1 and, when present, its §6 Step rules subsection (`docs/CONTROLLED_SPEC.md` §6; checked, composed into nothing), `deps.yaml`, `spec/registry/spec_catalog.yaml`, the `controlled_spec.md` §5 of each direct dependency, the certified interface of each direct dependency. NOT `tests.md`: a change to it re-derives no interface. NOT a `method`'s physics revision (`docs/SPEC.md` requirement 19): Compile reads neither of its files, and the pin is part of `deps.yaml`, whose bytes the key hashes; a pin that does not resolve is refused before any phase runs (`physics_pin_invalid`).
- output: `workspace/interface/<node_key_safe>/<interface_id>/`: `interface.yaml`, `dependency_graph.json`, `dependency_surface.json`, `interface_meta.json`

The output is target-free: one Compile serves every target.

## `interface.yaml`
`tools/interface_contract.py` is canonical for how it is composed.

```yaml
schema_version: "1.0"
meta:            # the node and its spec documents
dependency:      # node_key, and direct_deps[]: {node_key, kind, operations}
public_api:      # published_operations, published_types, module_parameters, interfaces?, signatures
```

The three sections are those of the IR (`phase_01_test_contract_ir_schema.md`). `dependency.direct_deps` is `{all_nodes} − {self} − {transitive_deps}` of `dependency_graph.json`, and `operations` is the whole set the dependency's §5 publishes. `public_api` is the node's own §5 and §5.1.

## `interface_meta.json`
`verification_status` and `last_fail_reason`; `write-step-result` stamps `artifact_hashes` and the derivation record on a `pass`, as for every certifying meta.

## On-failure behavior
Every failure is the specification's, and no re-run repairs it, so the conductor stops the run `fail_closed` in both workflow modes and launches nothing:
- `compile_interface_violation: <findings>` — §5 publishes no operation, §5.1 is absent or cannot be rendered in a language a node could be generated in, §5 and §5.1 disagree, a dependency publishes no operation, or the §6 Step rules subsection is malformed (`tools/input_resolution.py`: two such subsections, not one fenced block, an unknown key, not exactly one of `dt_choices` and `dt_max`, a `dt_choices` entry that is not a positive decimal string, or an expression outside the grammar).
- `compile_dependency_graph_<reason>` — `deps.yaml` and the catalog resolve to no dependency graph, an adopted `profile` that does not resolve included.

The run's `reason_detail` keeps the first 200 characters; `interface_meta.json#last_fail_reason` carries every finding. The remedy is to fix the named document and start a new run, or `--resume` the stopped one.

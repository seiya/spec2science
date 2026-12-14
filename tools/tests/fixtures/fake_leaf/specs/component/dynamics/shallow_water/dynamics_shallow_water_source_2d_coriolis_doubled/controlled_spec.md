# Controlled Spec: twice the 2D shallow water Coriolis source (test-only component spec)

## 0. Meta information
- `spec_id`: `dynamics_shallow_water_source_2d_coriolis_doubled`
- `spec_version`: `0.1.0`
- `status`: `controlled_draft`
- `spec_kind`: `component`
- `domain`: `dynamics`
- `family`: `shallow_water`

## 1. Responsibility and scope
This `component` is a fixture of the fake-leaf testbench (`tools/tests/fake_leaf.py`): a `component` that consumes another `component`. It evaluates twice the Coriolis source of the 2D shallow water equation on the interior cells of a grid, by calling the `operation` of the `component` `dynamics_shallow_water_source_2d_coriolis` once and scaling its result. It does not integrate in time, does not apply a boundary condition, and does not define the Coriolis parameter.

## 2. input/output contract
The inputs are the extents `ncomp`, `nx`, `ny`, the Coriolis parameter `f` (`nx` × `ny`, one value per interior cell, unit `1/s`), and the conserved-variable field `U` (`ncomp` × `nx` × `ny`, ordered `[h, hu, hv]` along the first extent, interior cells only). The outputs are the field `S` (`ncomp` × `nx` × `ny`, aligned with `U`) and the input guard `guard_pass` (§4).

**Published signature.** The published arguments are exactly those seven, in that order: `ncomp`, `nx`, `ny`, `f`, `U`, `S`, `guard_pass`, as §5.1 pins them.

**Dependency.** The `operation` calls `dynamics_shallow_water_source_2d_coriolis__apply` once with its own seven arguments, in the same order, and then multiplies every element of `S` by `2` when `guard_pass` is true.

## 3. Operation definition
The published `operation` is `dynamics_shallow_water_source_2d_coriolis_doubled__apply`. For every interior cell $(i,j)$, $i=1..nx$, $j=1..ny$,
$$
S_{1,i,j}=0,\qquad
S_{2,i,j}=2\,f_{i,j}\,(hv)_{i,j},\qquad
S_{3,i,j}=-2\,f_{i,j}\,(hu)_{i,j}
$$

## 4. Failure conditions and constraints
Treat `ncomp/=3`, `nx<1`, and `ny<1` as invalid input and an error: `guard_pass` is false and `S` is not a valid field. The guard is the dependency's: `guard_pass` is the value the dependency's `operation` returns.

## 5. Public API and compatibility
The only published `operation_id` is `dynamics_shallow_water_source_2d_coriolis_doubled__apply`.

### 5.1 Canonical interface block
The exact published surface, as a machine-readable language-neutral signature block.

```yaml
module_parameters:
- name: dp
  value: float64
types: []
procedures:
- kind: subroutine
  name: dynamics_shallow_water_source_2d_coriolis_doubled__apply
  args:
  - name: ncomp
    rank: 0
    intent: in
    spec:
      type: integer
  - name: nx
    rank: 0
    intent: in
    spec:
      type: integer
  - name: ny
    rank: 0
    intent: in
    spec:
      type: integer
  - name: f
    rank: 2
    intent: in
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
  - name: U
    rank: 3
    intent: in
    spec:
      type: real
      kind: dp
    dims:
    - ncomp
    - nx
    - ny
  - name: S
    rank: 3
    intent: out
    spec:
      type: real
      kind: dp
    dims:
    - ncomp
    - nx
    - ny
  - name: guard_pass
    rank: 0
    intent: out
    spec:
      type: logical
```

## 6. Prohibitions
Forbid evaluating the Coriolis source other than through the dependency's `operation`.

## 7. Traceability
Require recording, by the host, the dependency in the `spec`'s `<ir_ref>/dependency_graph.json`.

## 8. tests reference
The corresponding `tests.md` is `spec/component/dynamics/shallow_water/dynamics_shallow_water_source_2d_coriolis_doubled/tests.md`, with `test_profile_version` of `0.1.0`.

## 9. AD preparation information
`ad_readiness.enabled` is `true`. The operation is linear in `U`.

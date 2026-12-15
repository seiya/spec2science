# Tests: twice the 2D shallow water Coriolis source (L0, test-only)

## 0. Meta information
- `test_profile_id`: `dynamics_shallow_water_source_2d_coriolis_doubled_l0`
- `test_profile_version`: `0.1.0`
- `status`: `draft`
- `spec_ref.spec_kind`: `component`
- `spec_ref.spec_id`: `dynamics_shallow_water_source_2d_coriolis_doubled`
- `spec_ref.spec_version`: `0.1.0`
- `spec_ref.controlled_spec_path`: `spec/component/dynamics/shallow_water/dynamics_shallow_water_source_2d_coriolis_doubled/controlled_spec.md`

## 1. Test purpose
This suite verifies the published `operation` `dynamics_shallow_water_source_2d_coriolis_doubled__apply` at `L0`: the pointwise formula with an `f` that varies along both axes, and the input guard for `ncomp<3`.

## 2. Input-defaulting rules
- The normal case `l0_general_f` uses `ncomp=3`, `nx=4`, `ny=3`, the state `h(i,j) = 1 + 0.1*i + 0.05*j`, `hu(i,j) = 0.1*i - 0.2*j`, `hv(i,j) = 0.3*j - 0.05*i`, and `f(i,j) = f_0 + f_j*(j-1) + f_i*(i-1)` with `f_0 = 1.0e-4`, `f_j = 2.0e-5`, `f_i = 3.0e-6`. The case declares the three coefficients `f_0`, `f_j`, `f_i` as inputs, and the `nx` × `ny` array the `operation` receives is built from them.
- The abnormal case `l0_ncomp2` uses `ncomp=2`, `nx=4`, `ny=3`, a state of two components and the `f` above.
- Before the call `S` holds the literal `-999` at every element.
- The names every case uses: the extents are the case inputs `grid.ncomp`, `grid.nx` and `grid.ny`; the coefficients are the case inputs `f_0`, `f_j` and `f_i`; `f` reaches the `operation` as the case's `derived` value `f`; the captured state is `U`, `S` and `guard_pass`; the grid coordinates of the state are `c`, `x` and `y`.

## 3. Execution-control rules
`N/A`: this `component` evaluates a pointwise field at a supplied state and defines no time-stepping or iteration.

distribute: x = grid.nx, y = grid.ny

## 4. Case-expansion rules
`N/A`: the `L0` suite uses fixed inputs and defines no `case` sweep.

## 5. Judged quantities
The host-rendered driver calls the `operation` once per case. `guard_pass` is its logical result, written into the state as `1` when true and `0` when false.

- `guard_pass`: the captured flag.
- `pointwise_max_dev`: the largest of `|S(1,i,j)|`, `|S(2,i,j) - 2*f(i,j)*hv(i,j)|` and `|S(3,i,j) + 2*f(i,j)*hu(i,j)|` over every cell.

## 6. Test definitions
- `test_id`: `l0_doubled_formula_pass`
  - `level`: `L0`
  - `operation_id`: `dynamics_shallow_water_source_2d_coriolis_doubled__apply`
  - `expected_outcome`: `pass`
  - `quantities`: `guard_pass`, `pointwise_max_dev`
  - `judgment`: on `l0_general_f`, `guard_pass == 1` and `pointwise_max_dev <= 1e-12`.
- `test_id`: `l0_invalid_ncomp_xfail`
  - `level`: `L0`
  - `operation_id`: `dynamics_shallow_water_source_2d_coriolis_doubled__apply`
  - `expected_outcome`: `xfail`
  - `xfail_condition`: `ncomp<3`
  - `quantities`: `guard_pass`
  - `judgment`: on `l0_ncomp2`, `guard_pass == 0`.

## 7. Pass/fail aggregation rules
- `per_test.pass_rule`: `pass` when every predicate of the test holds.
- `per_test.xfail_rule`: `xfail` when `xfail_condition` is true and every predicate of the test holds.
- `suite.pass_rule`: `pass` when all `test_id` are `pass` or `xfail`.

## 8. Traceability
- Record `test_profile_id` and `test_profile_version` in `trial_meta.json`.

# Controlled Spec: 2D shallow water, Rusanov `p0` and `RK4` (method of physics `shallow_water2d` revision 1)

## 0. Meta information
- `spec_id`: `shallow_water2d_rusanov_p0_rk4`
- `spec_version`: `0.1.3`
- `status`: `controlled_draft`
- `spec_kind`: `problem`
- `domain`: `dynamics`
- `family`: `shallow_water`

## 1. Problem definition
This `problem` is a method of physics `shallow_water2d` revision `1` (`deps.yaml` `dependencies.physics`): it solves the equations that revision states, and does not restate them. It discretizes their conservative form by finite volumes: the flux divergence by the Rusanov interface flux of first-order (`p0`) interface states, the source term of the bottom-topography gradient by the well-balanced hydrostatic reconstruction of §5, and the time derivative by the classical four-stage `RK4` step of §5.

## 2. Definition of variables and coordinates
The discrete variables are the cell averages of `h`, `hu` and `hv` and the cell value of `z_b`, each placed at the cell centre of the grid of §3, in the units of the revision. The revision's derived fields `eta`, `u`, `v` and `c` are evaluated per cell from the cell values. `h<=0` in a cell is invalid input.

The equivariances of the revision (axis exchange, mirror in `x`, mirror in `y`) are discrete ones on this grid: §5 states each for the discretization. The position of the cone is an input, `x_c_fraction` and `y_c_fraction`, so that the transformed configuration of each is a case of this `problem` ([issue #513](https://github.com/seiya/spec2science/issues/513)).

## 3. Type definition of domain and boundary conditions
The grid is a uniform cell-centered finite-volume grid of `nx` × `ny` cells over the revision's domain $[0,L_x)\times[0,L_y)$, with $dx=L_x/nx$ and $dy=L_y/ny$. The revision's periodic boundary is applied by one ghost layer around the interior cells holding the periodic image of the opposite interior cells (§5 step 1, and the halo-extended `z_b` of §5).

The default input used for verification is defined in `tests.md`.

## 4. Dependent `component` and adopted `profile`
The adopted `profile` is `dynamics_shallow_water_profile_2d_rusanov_p0_rk4`, and it selects the following `component`, each of which is therefore a direct dependency of this `spec`. `<ir_ref>/dependency_graph.json` is the only exhaustive statement of that set. The runner harness is not in it: it belongs to the implementation target the node is built for, and the host adds it to every build of the node.
- `dynamics_shallow_water_flux_2d_rusanov_p0`
- `dynamics_shallow_water_boundary_2d_periodic_copy`
- `dynamics_shallow_water_time_update_2d_rk4`

No `component` is declared directly here: a `component` has exactly one source, so a `component` an adopted `profile` selects is not declared again in this `spec`'s own `deps.yaml`. A `component` no adopted `profile` selects would be declared there directly, together with its compatibility constraint.

## 5. Integration algorithm
The spatial discretization is **well-balanced** by the first-order hydrostatic reconstruction of Audusse et al. (2004). The interface states supplied to the flux `component` and the discrete bottom-topography source term are built from the same reconstructed depths.

The reconstruction is first-order (`p0`): the in-cell reconstruction stays piecewise constant and only the interface depth is redefined. It satisfies the `profile` constraint `reconstruction: p0` and the flux `component`'s fixed `p0` order. The reconstruction order is never switched at runtime.

The analytic gradient $\partial z_b/\partial x$, $\partial z_b/\partial y$ is not an input of the discretization. The bottom-topography source term is the discrete difference form of step 4.

`z_b` is time-invariant state the step reads: `shallow_water2d_rusanov_p0_rk4__step` takes it as an `in` argument over the interior cells and evaluates its halo-extended image, with the periodic image in the ghost layer, inside each call, before the first evaluation of the tendency of step 5, so that the interface reconstruction of step 2 is defined at the domain seam. The boundary `component` maps `U` only; its input/output contract is unchanged and `z_b` is not passed to it.

The tendency $L(U)$ of a state $U$ (interior cells) is evaluated by steps 1 to 4 below, in this order, and the update of step 5 evaluates it at each stage.
1. Update the ghost region of `U` with `dynamics_shallow_water_boundary_2d_periodic_copy__apply`.
2. Reconstruct the interface states hydrostatically. At the `x`-interface $(i+1/2,j)$, define
$$
z_{i+1/2,j}=\max\left(z_{b,i,j},\;z_{b,i+1,j}\right)
$$
$$
h^{*}_{i+1/2,j,L}=\max\left(0,\;h_{i,j}+z_{b,i,j}-z_{i+1/2,j}\right),\quad
h^{*}_{i+1/2,j,R}=\max\left(0,\;h_{i+1,j}+z_{b,i+1,j}-z_{i+1/2,j}\right)
$$
and form the interface states with the cell velocities
$$
U^{*}_{i+1/2,j,L}=\left[h^{*}_{i+1/2,j,L},\;h^{*}_{i+1/2,j,L}\,u_{i,j},\;h^{*}_{i+1/2,j,L}\,v_{i,j}\right]^T
$$
$$
U^{*}_{i+1/2,j,R}=\left[h^{*}_{i+1/2,j,R},\;h^{*}_{i+1/2,j,R}\,u_{i+1,j},\;h^{*}_{i+1/2,j,R}\,v_{i+1,j}\right]^T
$$
The `y`-interface $(i,j+1/2)$ is reconstructed the same way, with $z_{i,j+1/2}=\max(z_{b,i,j},z_{b,i,j+1})$ giving $h^{*}_{i,j+1/2,B}$ from cell $(i,j)$ and $h^{*}_{i,j+1/2,T}$ from cell $(i,j+1)$, and producing the bottom state $U^{*}_{i,j+1/2,B}$ and the top state $U^{*}_{i,j+1/2,T}$.
3. Compute the interface flux with `dynamics_shallow_water_flux_2d_rusanov_p0__compute_flux`, passing the reconstructed states of step 2 as its `U_L` / `U_R` / `U_B` / `U_T` inputs. The flux `component`'s input/output contract is unchanged: it consumes the interface states the caller supplies.
4. Form the interface-flux difference field
$$
L_{flux}=-\frac{F^{*}_{i+1/2,j}-F^{*}_{i-1/2,j}}{\Delta x}
-\frac{G^{*}_{i,j+1/2}-G^{*}_{i,j-1/2}}{\Delta y}
$$
and the reconstruction-consistent bottom-topography source term $S_b=[0,S^{hu}_{i,j},S^{hv}_{i,j}]^T$ with
$$
S^{hu}_{i,j}=\frac{g}{2\,\Delta x}\left(\left(h^{*}_{i+1/2,j,L}\right)^2-\left(h^{*}_{i-1/2,j,R}\right)^2\right),\quad
S^{hv}_{i,j}=\frac{g}{2\,\Delta y}\left(\left(h^{*}_{i,j+1/2,B}\right)^2-\left(h^{*}_{i,j-1/2,T}\right)^2\right)
$$
Here $h^{*}_{i+1/2,j,L}$ and $h^{*}_{i-1/2,j,R}$ are the two reconstructed depths of cell $(i,j)$ itself, taken at its right and left `x`-interfaces; $h^{*}_{i,j+1/2,B}$ and $h^{*}_{i,j-1/2,T}$ are the same for its top and bottom `y`-interfaces. The tendency is $L(U)=L_{flux}(U)+S_b(U)$: the ghost update, the reconstruction, the interface flux and the source term are all evaluated at the state $U$ it is evaluated at.
5. Advance the state by one `RK4` step with `dynamics_shallow_water_time_update_2d_rk4__advance(3, nx, ny, U_n, rhs, t, dt, U_np1, guard_pass)`, with `U_n` the state $(h, hu, hv)$ at the start of the step as three components over the interior cells, `t` the argument `t` of `shallow_water2d_rusanov_p0_rk4__step` and `dt` its argument `dt`. The time-update `component` evaluates the tendency at the four stage states and stage times itself (its §3):
$$
k_1=L\left(U^n\right),\quad k_2=L\left(U^n+\tfrac{\Delta t}{2}k_1\right),\quad k_3=L\left(U^n+\tfrac{\Delta t}{2}k_2\right),\quad k_4=L\left(U^n+\Delta t\,k_3\right),\qquad
U^{n+1}=U^n+\frac{\Delta t}{6}\left(k_1+2k_2+2k_3+k_4\right)
$$
This `problem` node supplies the tendency as the procedure argument `rhs` of that operation. `rhs` is a procedure of this `problem`'s generated model, written for this purpose, and it is the only procedure passed as `rhs`; a dependency operation is never passed directly as `rhs`. Its arguments match the prototype `dynamics_shallow_water_time_update_2d_rk4_rhs` of that `component`'s §5.1 in type, kind, rank, explicit shape (`U` and `dUdt` are `(ncomp, nx, ny)`) and `intent`; their names are this `problem`'s own. `rhs(ncomp, nx, ny, t, U, dUdt)` returns in `dUdt` the tendency $L(U)$ of steps 1 to 4 at the stage state `U`; $L$ has no explicit time dependence, and `rhs` does not read its `t`. The prototype's argument list carries neither `z_b`, `dx`, `dy` and `g` nor a status, so `rhs` reads them, and reports a failure of steps 1 to 4 to the step, through data the model holds privately; how it is bound to them is the choice of the language backend and the target lowering, not of this `spec`. `shallow_water2d_rusanov_p0_rk4__step` sets every field of that data from its own arguments, and clears the failure status, at every call before it calls `advance`, and reads the status after `advance` returns. For an evaluation of a step whose status is not set, `dUdt` depends on the arguments of `rhs` and on that data alone. The four stage evaluations, their states and times are the time-update `component`'s; this `problem` does not evaluate a stage itself, and a step that evaluates the tendency once at $U^n$ and reuses it is not the `RK4` step of this `spec`.

The step's result `ok` is true when `guard_pass` of `advance` is true, no evaluation of `rhs` reported a failure and $h>0$ in every cell of $U^{n+1}$. A failure inside `rhs` — a guard of the boundary or the flux `component` false, or a reconstructed depth $h^{*}\le 0$ — sets the failure status, which stays set until the next call of the step clears it: a later evaluation that meets no failure does not clear it. An evaluation that meets a failure, and every later evaluation of the same step, returns `dUdt` $=0$ on every cell and component, so `advance` computes its remaining stages from defined values; the step returns `false` whatever they compute.

The discretization holds the following invariants.
- **Wet domain.** $h^{*}>0$ at every interface, at every step of the run, and $h>0$ in every cell of the state a step returns. It is the discrete form of the revision's wet regime.
- **Well-balanced (lake at rest).** When $\eta=h+z_b$ is uniform and $u=v=0$, the two reconstructed depths at each interface are equal and the flux difference cancels $S_b$. `h`, `hu`, and `hv` are unchanged up to round-off.
- **Flat reduction.** When `topography_profile=flat`, $h^{*}=h$ and $S_b=0$, and the discretization is identical to the plain `p0` scheme.
- **Mass conservation.** The mass component of $S_b$ is zero and the interface mass flux is single-valued, so $\sum_{i,j}h_{i,j}$ is conserved up to round-off.
- **Axis-exchange equivariance.** The case with `nx` ↔ `ny`, `L_x` ↔ `L_y`, `x_c_fraction` ↔ `y_c_fraction` and the initial state transposed with its two momentum components exchanged ($(h, hu, hv)'_{i,j}=(h, hv, hu)_{j,i}$) has, at every step, the state of the original case transposed the same way, up to round-off: the domain is periodic in both directions, and every operation of steps 1 to 5 acts on the two array axes by the same rule, the `y`-interface with the roles of the two momentum components exchanged.
- **Mirror equivariance in `x`.** The case with `x_c_fraction` → $1-$`x_c_fraction` (modulo 1) and the initial state reflected along `x` with `hu` sign-reversed ($(h, hu, hv)'_{i,j}=(h, -hu, hv)_{nx+1-i,j}$) has, at every step, the state of the original case reflected the same way, up to round-off: the hydrostatic reconstruction and the Rusanov flux treat the two sides of an interface by the same rule, and $S_b$ is the difference of the two reconstructed depths of the cell.
- **Mirror equivariance in `y`.** The same with `y_c_fraction` → $1-$`y_c_fraction` (modulo 1), the reflection along `y` and `hv` sign-reversed.

The round-off of the three equivariances is not zero in general: an initial state given by a closed form is reflected only to the rounding of its argument, and a contracted multiply-add or a vector remainder loop changes the last bit under a reordering.

The $\max(0,\cdot)$ of step 2 is the definitional positivity guard of the reconstruction, and it does not activate while the wet-domain invariant holds. An interface at which the reconstruction yields $h^{*}\le 0$ is a violation of that invariant: it is a failure of the step, which returns `ok = false` (§5.1); the evaluation of `rhs` that meets it reports the failure before the value reaches the flux `component`, whose contract treats `h<=0` as a failure of its own. The failure is that `false` result and never a stop of the program: the host commits no state for that step and the run ends on the last committed state. It must not be handled by clipping or flooring the state, by substituting a positive replacement depth, or by continuing with a zero-depth interface flux. Section 6 states the initial condition that establishes the invariant at $t=0$.

The step checks the depth of its result as well: a result in which $h^{n+1}_{i,j}>0$ does not hold in every cell is a failure of the step, with the same `ok = false` and the same prohibitions. This check does not replace the failure on $h^{*}$, which an evaluation meets on the state it reads. Positive depths at every evaluation of a step do not make its result positive, and no evaluation of that step reads the result.

The stability index is defined as
$$
\mathrm{cfl}=\Delta t\cdot\max_{i,j}\left(\frac{|u_{i,j}|+c_{i,j}}{\Delta x}+\frac{|v_{i,j}|+c_{i,j}}{\Delta y}\right)
$$
For the threshold, refer to the judgment conditions of `tests.md`.

The published `operation_id`s are exactly: `shallow_water2d_rusanov_p0_rk4__step`. One call advances the state `h`, `hu`, `hv` (`inout`) by ONE `RK4` step of step 5, over the time-invariant `z_b` (`in`), with the grid `nx`, `ny`, the spacings `dx`, `dy`, the gravitational acceleration `g`, the step `dt` and the time `t` at the start of the step (all `in`), and returns the logical `ok`: `true` when the step completed, `false` on a failure of this section (a guard of a dependency `component` false, a reconstructed depth $h^{*}\le 0$ at any stage, or a result without $h>0$ in every cell), in which case the content of `h`, `hu`, `hv` is undefined. A failure is that `false` result, never a stop of the program. A stability index above `1` is not a failure. The initial state, the step count and `dt` are the host's (`tests.md` §2, §3, and the Step rules of §6.1); the host's driver calls the operation once per step and commits the state only on `ok = true`.

A change breaking compatibility of the published signature — the argument names, their order, their types, their ranks, or their `intent`s — is a **breaking change released under a new `spec_version`**.

### 5.1 Canonical interface block
The exact published surface, as a machine-readable **language-neutral** signature block (`module_parameters` / `types` / `procedures`), in the form of a `component`'s §5.1.

```yaml
module_parameters:
- name: dp
  value: float64
types: []
procedures:
- kind: subroutine
  name: shallow_water2d_rusanov_p0_rk4__step
  args:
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
  - name: dx
    rank: 0
    intent: in
    spec:
      type: real
      kind: dp
  - name: dy
    rank: 0
    intent: in
    spec:
      type: real
      kind: dp
  - name: g
    rank: 0
    intent: in
    spec:
      type: real
      kind: dp
  - name: dt
    rank: 0
    intent: in
    spec:
      type: real
      kind: dp
  - name: t
    rank: 0
    intent: in
    spec:
      type: real
      kind: dp
  - name: z_b
    rank: 2
    intent: in
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
  - name: h
    rank: 2
    intent: inout
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
  - name: hu
    rank: 2
    intent: inout
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
  - name: hv
    rank: 2
    intent: inout
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
  - name: ok
    rank: 0
    intent: out
    spec:
      type: logical
```

## 6. Model parameters and the runtime input contract
The gravitational acceleration `g`, the representative depth `H_0`, the two bottom-topography profiles `flat` and `williamson_tc5_cone` (with its centre `x_c_fraction`, `y_c_fraction`, radius and height) and the admissible initial state are the revision's (`physics.md`); this method adds no physical parameter and admits no other topography. The method samples `z_b` at the cell centres of §3. After that sampling, `z_b` of a `williamson_tc5_cone` case must satisfy `z_b>0` in at least 1 cell. The topography and the initial state are host data: `tests.md` states each as a closed form over the inputs, and the host evaluates it per case and hands it to the driver as the state before the first step.

The case input requires the following.
- `L_x`, `L_y`, `nx`, `ny`
- `topography_profile`, and for `williamson_tc5_cone` its centre `x_c_fraction`, `y_c_fraction` (the revision's defaults and admissible range; a value outside it is not a valid case)
- `initial_condition` (`h`, `hu`, `hv`)
- `t_start`, `t_end`
- `dt_scale`, the factor on the largest admitted step of §6.1
- `history.every`, the number of committed steps between two samples of `h`, `hu` and `hv` the driver writes
- `restart_points.every`, the number of committed steps between two restart points the driver commits

The `dt` rule is host data: the Step rules of §6.1 state it, the host computes `n_step` and `dt` from them, `dt_scale`, `t_start`, `t_end`, the initial state and the observation times of the experiment a case runs, and `tests.md` §3 states the same procedure for the case's own values. `shallow_water2d_rusanov_p0_rk4__step` receives `dt` and computes neither.

In the initial state, the revision's `h>0` and `h+z_b>0` hold in all cells. The hydrostatic reconstruction of section 5 additionally requires the initial free surface of every cell to lie above the bottom topography of its 4 face neighbours,
$$
\eta_{i,j}(0)>\max\left(z_{b,i,j},\;z_{b,i\pm1,j},\;z_{b,i,j\pm1}\right)
$$
so that the reconstructed interface depth satisfies $h^{*}>0$ in the initial state. This condition is stronger than `h+z_b>0`, which constrains the cell's own bottom only. It establishes the wet-domain invariant of section 5 at $t=0$; the invariant is required to hold at every step thereafter, and its violation during the run is the failure of section 5, a `false` result. An undefined parameter is an error without implicit completion.

### 6.1 Step rules
The largest admitted step is the stability limit of the initial state, $dt_{max}=\mathrm{dt\_scale}\cdot 0.45/\lambda_0$ with $\lambda_0=\max_{i,j}\left((|u_{i,j}|+\sqrt{gh_{i,j}})/dx+(|v_{i,j}|+\sqrt{gh_{i,j}})/dy\right)$ over the cells of the initial state. The host takes the least step count, no fewer than $\lceil (t_{end}-t_{start})/dt_{max}\rceil$, at which the step lands on $t_{end}$ and on every observation time of the experiment the case runs, and $dt=(t_{end}-t_{start})/\mathrm{n\_step}$ (`docs/CONTROLLED_SPEC.md` §6). Each `inputs.<path>` below is the path of that input in every case (`tests.md` §3).

```yaml
intermediates:
  dx: "inputs.grid.L_x / inputs.grid.nx"
  dy: "inputs.grid.L_y / inputs.grid.ny"
  lam0: "max((abs(initial.hu / initial.h) + sqrt(inputs.constants.g * initial.h)) / derived.dx + (abs(initial.hv / initial.h) + sqrt(inputs.constants.g * initial.h)) / derived.dy)"
dt_max: "inputs.time.dt_scale * 0.45 / derived.lam0"
```

## 7. Prohibitions
Forbid a boundary treatment other than the periodic ghost copy of §3, automatic switching of `topography_profile`, a discrete source term other than the one of §5 step 4, and the runtime automatic switching of the discretization scheme. Forbid passing anything other than the tendency procedure of §5 step 5 as the `rhs` argument of the time-update `component`. Forbid `clip` / `limiter` / `filter` on `h`. The $\max(0,\cdot)$ of the hydrostatic reconstruction of section 5 is applied to the reconstructed interface depth $h^{*}$, a derived quantity of the reconstruction of step 2, and never to the cell-centered state `h`; it is not a `clip` on `h`.

Forbid computing a case by transposing or reflecting its state, its grid, its coordinates or its topography to the orientation of another case, computing there and transforming the result back: the kernel computes each case in its own orientation, from the inputs as given. `tests.md` compares the transformed cases of §5 with their originals as symmetry pairs (`docs/TESTS.md` §Symmetry pairs), and a kernel that maps one onto the other compares a code path with itself. Computing the `x` and the `y` direction of every case with one routine — the momentum components handed to it in the order normal, tangential, or the arrays transposed for the other direction — is not that mapping: it is applied the same way in every case, whatever the case's orientation.

Forbid carrying anything from one call of `shallow_water2d_rusanov_p0_rk4__step` to the next outside the state of §5: no step counter, clock, tendency, stage value or reference state the model keeps and a later call reads, and no value cached at the first call of a process or of a case. A value the model keeps privately — the data `rhs` is bound to and its failure status (§5 step 5) — is set by `shallow_water2d_rusanov_p0_rk4__step` from its own arguments at every call before it is read. `tests.md` continues a case from a restart point in a process of its own and judges its final state equal to the uninterrupted run's (`docs/TESTS.md`, the `restart` line), so a kernel that carries state between calls fails there.

## 8. Traceability
The resolution result is recorded by the host: `<ir_ref>/ir_meta.json` carries the node's own `spec_kind` / `spec_id` / `spec_version`, and `<ir_ref>/dependency_graph.json` carries the resolved closure — `all_nodes` as `<spec_kind>/<spec_id>@<version>` for every node of it (this `spec` itself and the `component`; the runner harness is the target's, not a node of this closure), and `profiles[]` as the adopted `profile`, whose entry carries its own `node_key` for identity but is deliberately absent from `all_nodes`, because a `profile` is not a node.

The physics revision this method solves is recorded by the host as well: the pin of `deps.yaml` `dependencies.physics` and the bytes of the revision's two files are hashed into the keys of the phases whose leaves are seeded them (`docs/SPEC.md` requirement 19).

The reference basis is Williamson et al. (1992, JCP, DOI:10.1016/S0021-9991(05)80016-6), Audusse et al. (2004, SIAM J. Sci. Comput. 25(6), DOI:10.1137/S1064827503431090), LeVeque (2002), and Toro (2009). The centre of the cone as an input and the equivariances of §5 are those of [issue #513](https://github.com/seiya/spec2science/issues/513).

## 9. tests reference
The corresponding `tests.md` is `spec/problem/dynamics/shallow_water/shallow_water2d_rusanov_p0_rk4/tests.md`, with `test_profile_version` of `0.4.0`. The experiments and comparisons every method of the revision shares are the revision's `tests.md`, `spec/physics/dynamics/shallow_water/shallow_water2d/r1/tests.md`.

## 10. AD preparation information
`ad_readiness.enabled` is `true`. The state update is expressed in the form $U_{next}=F(U_{now}, params)$, and `max`, `abs`, and the periodic-index wrap are made explicit as non-differentiable operations.

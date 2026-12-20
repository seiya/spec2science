# Controlled Spec: 2D rotating shallow water, the `SSPRK2` method as dynamics and a held Coriolis tendency (method of physics `shallow_water2d_coriolis` revision 1)

## 0. Meta information
- `spec_id`: `shallow_water2d_coriolis_held_ssprk2`
- `spec_version`: `0.1.0`
- `status`: `controlled_draft`
- `spec_kind`: `problem`
- `domain`: `dynamics`
- `family`: `shallow_water`

## 1. Problem definition
This `problem` is a method of physics `shallow_water2d_coriolis` revision `1` (`deps.yaml` `dependencies.physics`): it solves the coupled problem that revision states, and does not restate its equations. It is an **assembled model**: it does not discretize the dynamics itself. It binds the member `problem` `shallow_water2d_rusanov_p0_ssprk2`, a method of physics `shallow_water2d` revision `1`, to the revision's role `dynamics` (`deps.yaml` `role:`), and couples the revision's Coriolis process to it by a **held tendency**: every exchange interval the Coriolis source of the state is computed by the `component` `dynamics_shallow_water_source_2d_coriolis` and held, and every step adds the held tendency times the step to the momentum after the member's step (§5). The exchange interval is a time in seconds, an input of a case (§6), and §6.2 declares the exchange.

The coupling is first order in the exchange interval: between two exchanges the Coriolis tendency is the one of the state at the last exchange, as a physics process called at its own interval in an atmospheric model is. The discrete solution is the composition of §5, not a discretization of the revision's equations that converges faster than that.

## 2. Definition of variables and coordinates
The coordinate system is 2D Cartesian coordinates, the coordinate names are `x`,`y`, and the unit is `m`.
- `h`: water depth, cell-centered placement, unit `m`
- `hu`: `x`-direction momentum, cell-centered placement, unit `m2/s`
- `hv`: `y`-direction momentum, cell-centered placement, unit `m2/s`
- `z_b`: bottom topography, cell-centered placement, unit `m`, time-invariant
- `f`: Coriolis parameter, cell-centered placement, unit `1/s`, time-invariant
- `tend_hu`, `tend_hv`: the held Coriolis tendency of `hu` and `hv`, cell-centered placement, unit `m2/s2`

`tend_hu` and `tend_hv` are state: the step reads and writes them, the host's driver carries them from one call to the next, and a restart point holds them (§5, §7). The sign convention of `f` is the revision's.

The equivariances of the revision are discrete ones on this grid: the case with `nx` ↔ `ny`, `L_x` ↔ `L_y`, the initial state transposed with its two momentum components exchanged, the held tendency transposed with its two components exchanged and $f'_{i,j}=-f_{j,i}$; the case reflected along `x` with `hu` and `tend_hu` sign-reversed and $f'_{i,j}=-f_{nx+1-i,j}$; the same along `y` with `hv` and `tend_hv`; and the case with every field moved by a whole number of cells along either axis. §5 states that the composition keeps each. Every field of the initial state and `f` are inputs (`tests.md`), so the transformed configuration of each is a case of this `problem`.

## 3. Type definition of domain and boundary conditions
The domain is the member's: the orthogonal periodic domain $[0,L_x)\times[0,L_y)$ with a uniform cell-centered finite-volume grid, $dx=L_x/nx$, $dy=L_y/ny$, and periodic boundaries on all sides. The boundary condition is applied inside the member's step; the Coriolis process is pointwise and needs none.

The runtime inputs are the member's (grid, topography, initial state, time, the inputs of the Step rules, history stride, restart-point stride) and this `spec`'s own: the field `f`, the exchange interval `coriolis_interval` and the initial held tendency (§6). The default input used for verification is defined in `tests.md`.

## 4. Dependent `component` and adopted `profile`
This `spec` adopts no `profile`. It declares one member `problem` and one `component` directly, each of which is therefore a direct dependency of this `spec`. `<ir_ref>/dependency_graph.json` is the only exhaustive statement of the resolved closure (the member's own `component`s are in it, as transitive dependencies). The runner harness is not in it: it belongs to the implementation target the node is built for.

- **Member `problem` `shallow_water2d_rusanov_p0_ssprk2`, role `dynamics`**, compatibility constraint `>=0.1.1 <1.0.0`. It is a method of physics `shallow_water2d` revision `1`, the revision the catalog binds this revision's role `dynamics` to. This `spec` takes from it the operation `shallow_water2d_rusanov_p0_ssprk2__step`: ONE `SSPRK2` step of the shallow water equations over bottom topography without rotation (its §5), over `h`, `hu`, `hv` (`inout`) and `z_b` (`in`), with the grid, the spacings, `g`, `dt` and `t`, returning a logical result. The procedure names of §5.1 of the member's `Controlled Spec` are exactly `shallow_water2d_rusanov_p0_ssprk2__step`, which is the condition under which a `problem` is admitted as a member.
- **`component` `dynamics_shallow_water_source_2d_coriolis`**, compatibility constraint `>=0.2.0 <1.0.0`: the operation `dynamics_shallow_water_source_2d_coriolis__apply`, the pointwise source $[0,\ f\,hv,\ -f\,hu]$ of a conserved-variable field `U` ordered `[h, hu, hv]` along its first extent, with a guard result.

## 5. Integration algorithm
One call of `shallow_water2d_coriolis_held_ssprk2__step` advances the state `h`, `hu`, `hv` by ONE member step of length $\Delta t$ (`dt`) and adds the held Coriolis tendency over that step. The call receives `step`, the driver's committed step count before this call (`0` on the first call of a case that starts at its initial state, `K` on the first call of a continuation case that `tests.md` continues from step `K`), and the exchange interval `coriolis_interval` in seconds, from which it takes the interval in steps
$$
k=\mathrm{nint}\left(\frac{\mathrm{coriolis\_interval}}{\Delta t}\right)
$$
(the nearest integer, halves away from zero). The host's step plan makes $\mathrm{coriolis\_interval}/\Delta t$ a whole number (§6.1, §6.2), so $k$ is that number and the physical interval is `coriolis_interval` at any admitted step. The Coriolis tendency is exchanged on every step with $\mathrm{mod}(\mathrm{step},\ k)=0$, the steps $0, k, 2k, \ldots$ of the case: over a run of $N$ steps from its initial state, $\lceil N/k\rceil$ times.

The step is fixed to the following order.
1. **Guard of this `spec`.** When $k<1$, the result is `false` and nothing further runs: neither the `component` nor the member is called, and `tend_hu`, `tend_hv` are not written.
2. **The exchange, when it falls on this step.** When $\mathrm{mod}(\mathrm{step},\ k)=0$, call `dynamics_shallow_water_source_2d_coriolis__apply` ONCE, with `ncomp = 3`, this call's `nx`, `ny` and `f`, and the field $U=[h, hu, hv]$ (the components along the first extent, `nx` × `ny` interior cells, no ghost cells) packed from the state at the START of this call, before the member's step. Its source $S$ unpacked gives the held tendency: $\mathrm{tend\_hu}_{i,j}=S_{2,i,j}=f_{i,j}\,(hv)_{i,j}$ and $\mathrm{tend\_hv}_{i,j}=S_{3,i,j}=-f_{i,j}\,(hu)_{i,j}$. A `false` guard of the operation is this step's `false` result, and nothing further runs. On any other step `tend_hu` and `tend_hv` are read as this call received them and not written.
3. **The member.** Call `shallow_water2d_rusanov_p0_ssprk2__step` ONCE, with this call's `nx`, `ny`, `dx`, `dy`, `g`, `dt`, `t`, `z_b` and the state `h`, `hu`, `hv` themselves, so that the member's output is the state the rest of the step reads. A `false` result of the member is this step's `false` result, and nothing further runs.
4. **The held tendency.** Add the held tendency over the step to the member's output, cell by cell: $hu \leftarrow hu+\Delta t\,\mathrm{tend\_hu}$, $hv \leftarrow hv+\Delta t\,\mathrm{tend\_hv}$. `h` is the member's output. The result is `true`.

Between two exchanges the tendency is the one of the state at the last exchange: it is held, not recomputed, and it is added at every step, not once per interval.

The requirements on the coupling, whatever means of its language the model uses to meet them:
- The tendency the step adds is `tend_hu`, `tend_hv` as this call holds them after step 2: computed on this call when the exchange falls on it, and as the call received them otherwise. A tendency the model keeps privately, from an earlier call or an earlier case, is not this call's.
- `U` is packed and `S` unpacked over the interior cells with the extents `nx` × `ny` of this call: cell $(i,j)$ of `h`, `hu`, `hv` and of `tend_hu`, `tend_hv` is cell $(i,j)$ of `U` and of `S`.
- `f` is read per cell from this call's argument.

The composition holds the following invariants.
- **Mass conservation.** The Coriolis source has no mass component and step 4 does not change `h`, so $\sum_{i,j}h_{i,j}$ is conserved as the member conserves it, up to round-off.
- **No rotation is the member.** With `f` zero on every cell, `tend_hu` and `tend_hv` are zero after the first exchange and every call's state is exactly the state the member's step gives from the same inputs.
- **The held rotation on a uniform state.** On a flat bottom, with uniform `h`, uniform `hu`, `hv` and a uniform `f`, the member leaves the state unchanged, and after $N$ steps from the initial state the complex momentum $w=hu+\mathrm{i}\,hv$ is
$$
w_N=w_0\,(1-\mathrm{i}\,f\,k\,\Delta t)^{m}\,(1-\mathrm{i}\,f\,r\,\Delta t),\qquad m=\lfloor N/k\rfloor,\quad r=N-mk
$$
up to round-off.
- **Axis-exchange equivariance, mirror equivariance in `x` and in `y`, translation equivariance.** Each transformed case of §2 has, at every step, the state of the original case transformed the same way, `tend_hu` and `tend_hv` included, up to round-off.

The round-off of the equivariances is not zero in general, for the reasons the member's §5 states.

The published `operation_id`s are exactly: `shallow_water2d_coriolis_held_ssprk2__step`. One call advances the state `h`, `hu`, `hv` and the held tendency `tend_hu`, `tend_hv` (`inout`) by ONE step of this section, over the time-invariant `z_b` and `f` (`in`), with the grid `nx`, `ny`, the spacings `dx`, `dy`, the gravitational acceleration `g`, the step `dt`, the time `t` at the start of the step, the committed step count `step` and the exchange interval `coriolis_interval` (all `in`), and returns the logical `ok`: `true` when the step completed, `false` on a failure of this section (the guard of step 1, a `false` guard of the Coriolis operation, or a `false` result of the member), in which case the content of `h`, `hu`, `hv`, `tend_hu`, `tend_hv` is undefined. A failure is that `false` result, never a stop of the program. The initial state, the initial held tendency, `f`, the step count and `dt` are the host's (`tests.md` §2, §3, and the Step rules of §6.1); the host's driver calls the operation once per step and commits the state only on `ok = true`.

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
  name: shallow_water2d_coriolis_held_ssprk2__step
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
  - name: step
    rank: 0
    intent: in
    spec:
      type: integer
  - name: coriolis_interval
    rank: 0
    intent: in
    spec:
      type: real
      kind: dp
  - name: f
    rank: 2
    intent: in
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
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
  - name: tend_hu
    rank: 2
    intent: inout
    spec:
      type: real
      kind: dp
    dims:
    - nx
    - ny
  - name: tend_hv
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
The gravitational acceleration, the representative depth, the bottom topography and the admissible initial state are the revision's (`physics.md`), and the member's runtime input contract applies unchanged (its §6). This `spec` adds:
- `coriolis_interval`: the exchange interval in seconds, a real. The host's step plan admits no interval at or below zero and makes every admitted one a whole number of steps (§6.1, §6.2); a value that gives $k<1$ is refused by step 1 of §5.
- `f`: the Coriolis parameter per cell, unit `1/s`. It is host data: `tests.md` states it as a closed form over the inputs, and the host evaluates it per case and hands it to the driver with the initial state.
- `tend_hu`, `tend_hv` before the first call: host data, stated by `tests.md`. The first call of a case that starts at its initial state is an exchange (`step` $=0$), so they do not enter its result; a continuation case starts from the values of its restart point.

The `dt` rule is the member's, host data: the Step rules of §6.1 state it, the host computes `n_step` and `dt` from them, `dt_scale`, `t_start`, `t_end`, the initial state, the observation times of the experiment a case runs and the exchange interval of §6.2, and `tests.md` §3 states the same procedure for the case's own values. `f` does not enter it. `shallow_water2d_coriolis_held_ssprk2__step` receives `dt` and computes neither. A case in which $\max_{i,j}|f_{i,j}|\,k\,\Delta t$ is not small against `1` lies outside the accuracy this coupling is meant for; no step refuses it. The member's conditions on the initial state (`h>0`, the free surface above the bottom of the face neighbours) apply. An undefined parameter is an error without implicit completion.

### 6.1 Step rules
The largest admitted step is the member's, the stability limit of the initial state, $dt_{max}=\mathrm{dt\_scale}\cdot 0.45/\lambda_0$ with $\lambda_0=\max_{i,j}\left((|u_{i,j}|+\sqrt{gh_{i,j}})/dx+(|v_{i,j}|+\sqrt{gh_{i,j}})/dy\right)$ over the cells of the initial state. The host takes the least step count, no fewer than $\lceil (t_{end}-t_{start})/dt_{max}\rceil$, at which the step lands on $t_{end}$, on every observation time of the experiment the case runs, and divides the exchange interval of §6.2, and $dt=(t_{end}-t_{start})/\mathrm{n\_step}$ (`docs/CONTROLLED_SPEC.md` §6). Each `inputs.<path>` below is the path of that input in every case (`tests.md` §3).

```yaml
intermediates:
  dx: "inputs.grid.L_x / inputs.grid.nx"
  dy: "inputs.grid.L_y / inputs.grid.ny"
  lam0: "max((abs(initial.hu / initial.h) + sqrt(inputs.constants.g * initial.h)) / derived.dx + (abs(initial.hv / initial.h) + sqrt(inputs.constants.g * initial.h)) / derived.dy)"
dt_max: "inputs.time.dt_scale * 0.45 / derived.lam0"
```

### 6.2 Exchanges
The model exchanges one quantity between the revision's Coriolis process and the role `dynamics`: the Coriolis tendency of `hu` and `hv`, computed from the cell values of the state at an exchange and held over the interval `coriolis_interval` (§5).

```yaml
exchanges:
  - id: coriolis_tendency
    argument: coriolis_interval
    from: assembly
    to: dynamics
    quantities: [hu, hv]
    sampling: cell_mean
    held: tendency
```

## 7. Prohibitions
Everything the member's §7 forbids is forbidden here; in particular the scheme of the member's step is the member's, and this `spec` adds no term to it. Further:
- Forbid calling the member more or less than once per call of `__step`, with a time step other than `dt`, or on a copy of the state whose result is not the state the rest of the step reads.
- Forbid computing the tendency from any state but the one at the start of the call on which the exchange falls, recomputing it between two exchanges, adding it at other than every step, adding it with another factor than `dt`, and any other exchange rule than §5's.
- Forbid reading `f` other than per cell, from this call's argument: a constant, a mean, a value retained from an earlier call or an earlier case.
- Forbid computing a case by transposing or reflecting its state, its grid, its `f` or its topography to the orientation of another case, computing there and transforming the result back; the kernel computes each case in its own orientation, from the inputs as given (`docs/TESTS.md` §Symmetry pairs).
- Forbid carrying anything from one call of `shallow_water2d_coriolis_held_ssprk2__step` to the next outside the state of §5, `tend_hu` and `tend_hv` included in it: no step counter, clock, tendency, stage value or reference state the model keeps and a later call reads, and no value cached at the first call of a process or of a case. A value the model keeps privately is set by `shallow_water2d_coriolis_held_ssprk2__step` from its own arguments at every call before it is read. `tests.md` continues a case from a restart point between two exchanges in a process of its own and judges its final state equal to the uninterrupted run's (`docs/TESTS.md`, the `restart` line), so a kernel that holds the tendency outside the state fails there.

## 8. Traceability
The resolution result is recorded by the host: `<ir_ref>/ir_meta.json` carries the node's own `spec_kind` / `spec_id` / `spec_version`, and `<ir_ref>/dependency_graph.json` carries the resolved closure — `all_nodes` as `<spec_kind>/<spec_id>@<version>` for every node of it: this `spec`, the member `problem`, the member's `component`s and this `spec`'s `component`. No `profile` is adopted by this `spec`; the member's adopted `profile` resolves within the member.

The physics revision this method solves is recorded by the host as well: the pin of `deps.yaml` `dependencies.physics` and the bytes of the revision's two files are hashed into the keys of the phases whose leaves are seeded them (`docs/SPEC.md` requirement 19). The member's role is checked against the revision's `roles:` in the catalog on every run.

The reference basis is that of the member (Williamson et al. 1992, Audusse et al. 2004, LeVeque 2002, Toro 2009). The coupling by a tendency held over an exchange interval is the form an atmospheric model gives a physics process called at its own interval (the SCALE Project's assemblies, issue #716).

## 9. tests reference
The corresponding `tests.md` is `spec/problem/dynamics/shallow_water/shallow_water2d_coriolis_held_ssprk2/tests.md`, with `test_profile_version` of `0.1.0`. The experiments and comparisons every method of the revision shares are the revision's `tests.md`, `spec/physics/dynamics/shallow_water/shallow_water2d_coriolis/r1/tests.md`.

## 10. AD preparation information
`ad_readiness.enabled` is `false`. The member's step is differentiable under the member's §10, and the held tendency is linear in the state; the exchange rule is an integer branch on inputs, not on the state. AD of an assembled model is not prepared in this version.

# Tests: 2D rotating shallow water, the `SSPRK2` method as dynamics and a held Coriolis tendency (verification input / judgment conditions)

## 0. Meta information
- `status`: `draft`
- `test_profile_id`: `shallow_water2d_coriolis_held_ssprk2_baseline`
- `test_profile_version`: `0.2.0`
- `spec_ref.spec_kind`: `problem`
- `spec_ref.spec_id`: `shallow_water2d_coriolis_held_ssprk2`
- `spec_ref.spec_version`: `0.1.1`
- `spec_ref.controlled_spec_path`: `spec/problem/dynamics/shallow_water/shallow_water2d_coriolis_held_ssprk2/controlled_spec.md`

## 1. Test purpose
This suite verifies the COMPOSITION of the Controlled Spec §5: that the Coriolis tendency is computed on the steps §5 states, from the state at the start of the call and with this call's `f` cell by cell, that it is held between two exchanges and added at every step with the factor `dt`, that the member `problem` `shallow_water2d_rusanov_p0_ssprk2` is called once per step with `dt` and its output is the state the tendency is added to, that the held tendency is state a restart point carries, and that a refusal of the guard of §5 or of the member is this step's refusal. The member's own discretization is the member's to certify; this suite calibrates every band on a reference that reproduces the member.

It judges: the held rotation alone and the tendency it holds against their closed forms, at the final state and at every sample, for an interval the run's step count is a multiple of, one it is not, and one whose ratio to `dt` rounds down to an integer (6-1); mass over every sample (6-2); the coupling under a non-uniform `f`, by two-sided bands calibrated against an independent reference, on a square and a rectangular grid and over a non-flat bottom (6-3); the four symmetry pairs of `docs/TESTS.md` with `f` and the held tendency transformed, the translation also on prime extents, on which a loop unrolled or blocked by `2`, `4` or `8` leaves a remainder (6-4 to 6-7); the run continued from a restart point between two exchanges, in a process of its own, against the uninterrupted run (6-8); and the refusals: the interval at `0` and below, which step 1 refuses at the first call, and a negative step, refused at the first call by step 1 or by the member; an extent the member refuses at the first call; and the member's wet-domain refusal mid-run, with the exchange on every step and on the first step only (6-9 to 6-11).

The conditions the composition judgments are built under:
- **A uniform state for the closed form.** 6-1 runs on a flat bottom with uniform `h`, `hu`, `hv` and a uniform `f`, on which the member leaves the state unchanged, so the state is the held rotation's alone (2-6). Its second case runs an interval the step count is no multiple of, so the run ends `6` steps into an interval: a tendency added once per interval with the factor $k\,\Delta t$ gives the same state as §5 at the end of every whole interval (within `1.2e-16` on `swc_rot_n016`) and another one inside an interval, so on `swc_rot_n016`, which ends at the end of an interval, only its samples inside an interval see it, and the final state of this case does (5-5). An exchange on the steps $k-1, 2k-1, \ldots$ gives another state at the end of every interval too (`7.2e-2` to `8.2e-2` off §5 on `swc_rot_n016`). Its third case runs an interval whose ratio to `dt` reads `14.000000000000002` in floating point: a $k$ rounded up instead of to the nearest integer is `15` there instead of `14`; on the other two cases the ratio reads at or below its integer (`5.0` and `8.999999999999998`), and a $k$ rounded up is §5's.
- **Rotation on, non-flat, non-uniform `f`.** 6-2 to 6-8 run over the shear-flow state of 2-3, whose momentum is non-zero and varies along both axes, under the `f` of 2-4, which varies along both axes and is periodic on the doubly periodic domain. A flat state at rest makes the member the identity, and the order of the member and the tendency is then invisible; an `f` that varies along one axis only leaves a mutant reading one cell of `f` visible to one symmetry pair only.
- **Cases of one shape with different `f`.** The four transformed cases of 2-9 have the shape of their base and a different `f`; a kernel that retains `f` from an earlier case of the same shape is seen by the pairs. The condition is that these cases share a shape, not that they are adjacent in any order.
- **A rectangular case** (`nx != ny`, `L_x != L_y`) under 6-3: an `f`, or a packed state, indexed under exchanged extents reads the right cells on a square grid.
- **A non-flat bottom** under 6-2 and 6-3 (2-13). Every other `pass` case runs on a flat bottom, where `z_b` is `0` in every cell: a kernel that passes the member another `z_b` than this call's (`0`, its mean, its transpose) is bit-identical there, and the wet-domain refusals of 2-7 still refuse under it.
- **The member refusing on a step with an exchange and on one without.** 6-11 runs the member's wet-domain refusal with the exchange on every step and on the first step only (2-7), so a kernel that reads the member's result on one of the two paths only runs the other case to `n_step` with `ok = 1`.
- **Margins stated before the judgments were run**, each beside its band in 5-5.

What this suite accepts as beyond a kernel judgment:
- **The inputs of the `dt` rule have one author.** The Step rules of the Controlled Spec §6.1 state the rule, and the host holds the step count of every case to the plan it computes from them, from the observation times of the experiment the case runs and from the exchange interval of the Controlled Spec §6.2 (`docs/TESTS.md` §Description format). The initial state, the interval and the inputs the rules read are host data: the test author (`TestContract.generate`) transcribes them, with the §3 procedure, into each case's `inputs`, `initial_state` and `derived`, and the host evaluates them. The value of the interval is compared with nothing: the run reads the same case. A transcription of an input that departs from §2, §3 or §4 and stays consistent is outside what a test here can see, and this is accepted.
- **The guards of the Coriolis operation.** It refuses `ncomp /= 3`, `nx < 1` and `ny < 1`. `ncomp` is fixed to `3` by the Controlled Spec §5, and an extent it refuses is one the member refuses too (`nx < 2`, `ny < 2`), on the same first call, so a kernel that discards the Coriolis guard refuses the same call through the member and no capture separates the two. The Controlled Spec §5 still requires that guard to be read; that requirement rests on `SourceReview.verify`. 6-10 judges the refusal of an extent through the composition.
- **Whether step 1 refuses before the exchange and the member.** A kernel that calls them first and then applies the guard refuses at the same first call, and the driver commits nothing of a refused call, so no capture separates it from §5's order. Which values step 1 refuses is judged (6-9).
- **Which guard refuses a negative step.** On `swc_guard_dtneg_n032` step 1 refuses ($k=-10$), and the member refuses `dt < 0` at the same first call, so a kernel whose step 1 lets a negative step through refuses the same call through the member and no capture separates the two. 6-9 judges a first-call refusal with nothing committed on that case; that step 1 is the guard that refuses it rests on `SourceReview.verify`.
- **The member's discretization.** It is the member's suite's to judge. The reference of 5-5 reproduces the member's own bands (2-12), and every band here holds the composition to it.
- **The member's private state.** The member publishes `__step` only and keeps no state between calls that its §5 states; how often the member is called per step is judged through the state (6-3, 6-11), not by counting calls: two calls with `dt/2` each in place of one with `dt` move `coupling.*` by `3.2e-5` on `swc_shear_n064`, `3.4e-5` on `swc_shear_n064_rect` and `2.0e-4` on `swc_shear_n064_cone` (the reference of 5-5), outside the half-width `1.0e-6` of 6-3; and 6-11 separates them too: under two half steps `swc_dry_n032` and `swc_dry_n032_i020` run to `n_step` (`20` and `18` committed steps) with `ok = 1`, where §5 refuses after `10` and `8`.

## 2. Input-defaulting rules
### 2-1. Basic constants
- The domain lengths are `L_x=L_y=1.0`, except the rectangular case of 2-8 (`L_y=0.5`).
- The representative water level is `H_0=1.0` and the gravitational acceleration is `g=9.81`, the revision's.
- The bottom topography is `topography_profile=flat` (`z_b=0`) on every case, except `swc_shear_n064_cone` (2-13) and the two wet-domain refusal cases of 2-7, which take `topography_profile=williamson_tc5_cone` with `x_c_fraction=3/4`, `y_c_fraction=2/3`: the cone of physics `shallow_water2d` revision `1`, stated here whole,
  $$
  d_x(x)=\min\left(|x-x_c|,L_x-|x-x_c|\right),\quad
  d_y(y)=\min\left(|y-y_c|,L_y-|y-y_c|\right),\quad
  r(x,y)=\sqrt{d_x(x)^2+d_y(y)^2}
  $$
  $$
  z_b(x,y)=h_s\max\left(0,1-\frac{r(x,y)}{r_0}\right)
  $$
  with $x_c=\mathrm{x\_c\_fraction}\cdot L_x$, $y_c=\mathrm{y\_c\_fraction}\cdot L_y$, $r_0=\min(L_x,L_y)/6$ and $h_s=0.2H_0$.
- The exchange interval is `coriolis.interval=0.02` on every case but `swc_rot_n016_i003`, `swc_rot_n016_i0035`, `swc_guard_int0_n032`, `swc_guard_intneg_n032`, `swc_dry_n032` and `swc_dry_n032_i020`, which state another (2-6, 2-7).

### 2-2. Initial-condition profiles
`initial_profile` takes one of the values below (each a closed form over the inputs, evaluated by the host at the cell centres $x_i=(i+1/2)\,dx$, $y_j=(j+1/2)\,dy$):
- `uniform_flow` (2-6): $h=H_0$, $hu=\mathrm{mom\_x0}$, $hv=\mathrm{mom\_y0}$.
- `shear_flow` (2-3).
- `linear_wave_x`: the member's profile of the same name, stated here whole, with the inputs `eta0`, `wave_sign`, `shift_x_fraction`, $c_0=\sqrt{gH_0}$ and $z_b$ of 2-1:
  $$
  \eta=H_0+\eta_0\sin\left(2\pi\left(\frac{x}{L_x}-\mathrm{shift\_x\_fraction}\right)\right),\quad h=\eta-z_b
  $$
  $$
  hu=h\cdot\mathrm{wave\_sign}\,\frac{\eta_0c_0}{H_0}\sin\left(2\pi\left(\frac{x}{L_x}-\mathrm{shift\_x\_fraction}\right)\right),\quad hv=0
  $$
  It is used by the cases of 2-7 only.

### 2-3. The shear-flow state
$$
h=H_0+\eta_x\sin\left(2\pi\left(\frac{x}{L_x}-p^{\eta}_x\right)\right)+\eta_y\sin\left(2\pi\left(\frac{y}{L_y}-p^{\eta}_y\right)\right)
$$
$$
hu=m_{x0}+m_{x1}\sin\left(2\pi\left(\frac{y}{L_y}-p^{m}_y\right)\right),\qquad
hv=m_{y0}+m_{y1}\sin\left(2\pi\left(\frac{x}{L_x}-p^{m}_x\right)\right)
$$
with the inputs `eta_x` $=\eta_x$, `eta_phase_x` $=p^{\eta}_x$, `eta_y`, `eta_phase_y`, `mom_x0` $=m_{x0}$, `mom_x1`, `mom_phase_y` $=p^m_y$, `mom_y0`, `mom_y1`, `mom_phase_x` $=p^m_x$. The base values are `eta_x=0.01`, `eta_phase_x=0.1`, `eta_y=0.006`, `eta_phase_y=0.3`, `mom_x0=0.05`, `mom_x1=0.04`, `mom_phase_y=0.4`, `mom_y0=-0.03`, `mom_y1=0.05`, `mom_phase_x=0.15`: the state of the revision's experiment `rotating_shear`.

### 2-4. The Coriolis inputs
The Coriolis inputs of every case form the namespace `coriolis`: the exchange interval `coriolis.interval`, in seconds, which the driver passes as the argument `coriolis_interval` of `shallow_water2d_coriolis_held_ssprk2__step`, and the parameters of `f` below. On every case,
$$
f=f_0+a_x\sin\left(2\pi\left(\frac{x}{L_x}-p^f_x\right)\right)+a_y\sin\left(2\pi\left(\frac{y}{L_y}-p^f_y\right)\right)
$$
with the inputs `coriolis.f0` $=f_0$, `coriolis.f_amp_x` $=a_x$, `coriolis.f_phase_x` $=p^f_x$, `coriolis.f_amp_y`, `coriolis.f_phase_y`, evaluated by the host per cell and handed to the driver with the initial state. The base takes `f0=5`, `f_amp_x=2.5`, `f_phase_x=0.2`, `f_amp_y=2`, `f_phase_y=0.05`, the `f` of the revision's experiment `rotating_shear`. The field is periodic along both axes, and its form is closed under each transformation of 2-9 with its inputs transformed.

### 2-5. The held tendency before the first call
`tend_hu=tend_hv=0` on every cell of every case that starts at its initial state. The first call of such a case is an exchange (Controlled Spec §5), so the value does not enter its result; a continuation case starts from its restart point's.

### 2-6. The held rotation alone
`initial_profile=uniform_flow`, `mom_x0=0.1`, `mom_y0=0.05`, `nx=ny=16`, `f0=5` with the amplitudes and the phases `0` (`f_amp_x=f_amp_y=f_phase_x=f_phase_y=0`): the revision's experiment `inertial_oscillation`. The member leaves a uniform state on a flat bottom unchanged, so the state is the held rotation's alone: after $s$ committed steps, with $k=\mathrm{nint}(\mathrm{coriolis.interval}/\Delta t)$, $m_s=\lfloor s/k\rfloor$ and $r_s=s-k\,m_s$ (Controlled Spec §5),
$$
hu+\mathrm{i}\,hv=(\mathrm{mom\_x0}+\mathrm{i}\,\mathrm{mom\_y0})\,(1-\mathrm{i}\theta)^{m_s}\,(1-\mathrm{i}\varphi_s),\qquad \theta=f_0\,k\,\Delta t,\quad \varphi_s=f_0\,r_s\,\Delta t
$$
Writing $R_s=(1+\theta^2)^{m_s/2}(1+\varphi_s^2)^{1/2}$ and $\Phi_s=m_s\,\mathrm{atan2}(\theta,1)+\mathrm{atan2}(\varphi_s,1)$:
$$
hu=R_s\left(m_{x0}\cos\Phi_s+m_{y0}\sin\Phi_s\right),\qquad hv=R_s\left(m_{y0}\cos\Phi_s-m_{x0}\sin\Phi_s\right)
$$
The tendency held after $s\ge 1$ committed steps is the one computed at the last exchange, the call with the step argument $e_s=k\,n_s$, $n_s=\lfloor (s-1)/k\rfloor$, from the state at the start of that call, which is the form above at $e_s$ ($m_{e_s}=n_s$, $r_{e_s}=0$): $\mathrm{tend\_hu}+\mathrm{i}\,\mathrm{tend\_hv}=f_0\,hv-\mathrm{i}\,f_0\,hu=-\mathrm{i}f_0\,(hu+\mathrm{i}\,hv)$ there. Writing $R'_s=(1+\theta^2)^{n_s/2}$ and $\Phi'_s=n_s\,\mathrm{atan2}(\theta,1)$:
$$
\mathrm{tend\_hu}=f_0R'_s\left(m_{y0}\cos\Phi'_s-m_{x0}\sin\Phi'_s\right),\qquad \mathrm{tend\_hv}=-f_0R'_s\left(m_{x0}\cos\Phi'_s+m_{y0}\sin\Phi'_s\right)
$$
A sample is taken after a committed step only ($s\ge 1$), and the first call is an exchange, so the `0` of 2-5 held before it is compared with nothing.
The three cases: `swc_rot_n016`, `coriolis.interval=0.02` ($\mathrm{n\_step}=50$, $k=5$, ten whole intervals); `swc_rot_n016_i003`, `coriolis.interval=0.03` ($\mathrm{n\_step}=60$, $k=9$: six whole intervals and `6` steps of a seventh); and `swc_rot_n016_i0035`, `coriolis.interval=0.035` ($\mathrm{n\_step}=80$, $k=14$: five whole intervals and `10` steps of a sixth), whose ratio $\mathrm{coriolis.interval}/\Delta t$ reads `14.000000000000002` in floating point, so that `nint` gives `14` and a rounding up `15`.

### 2-7. The refusal cases
- The interval and the step: the shear-flow base on `nx=ny=32`, each `history.every=0`, with `coriolis.interval` `0` (`swc_guard_int0_n032`) and `-0.02` (`swc_guard_intneg_n032`), and with `dt_scale=-1.0`, `t_end=-0.2` (`swc_guard_dtneg_n032`, a negative step under the interval `0.02`). Each gives $k<1$, which step 1 of the Controlled Spec §5 refuses at the FIRST call: no step is committed and the state is the one the host gave. On `swc_guard_dtneg_n032` the member refuses `dt < 0` at the same call, so that case judges a first-call refusal with nothing committed, and which of the two guards refuses the negative step no capture separates (§1).
- The extents: the shear-flow base with `nx=1`, `ny=32` (`swc_guard_nx001_n032`) and with `nx=32`, `ny=1` (`swc_guard_ny001_n032`), each `history.every=0`. The exchange falls on the first call and the Coriolis operation passes; the member refuses the extent (its boundary `component`), so the first call refuses.
- The member's wet-domain refusal: the member's case `swe2d_dry_n032_sx000_sy000_dts500` input for input (`nx=ny=32`, `L_x=L_y=1`, the cone of 2-1, `linear_wave_x` with `eta0=1.0e-3`, `wave_sign=+1`, `shift_x_fraction=0`, `t_end=0.2`, `dt_scale=5.0`, `restart_points.every=0`), `history.every=0`, the `f` of the base, and two intervals: `coriolis.interval=0.01` (`swc_dry_n032`: $\mathrm{n\_step}=20$, $k=1$, an exchange on every step) and `coriolis.interval=0.2` (`swc_dry_n032_i020`: $\mathrm{n\_step}=18$, $k=18$, an exchange on the first step only). Measured on the reference of 5-5: the member refuses after `10` committed steps on the first (the eleventh call an exchange) and after `8` on the second (the ninth call none).

### 2-8. The rectangular case
The shear-flow base with `ny=48` and `L_y=0.5` ($dy=1/96$, $dx=1/64$): $\mathrm{n\_step}=230$, $k=23$.

### 2-9. Symmetry pairs
Each transformed case is the shear-flow base on `nx=ny=64` with the inputs below changed; every other input is the base's. A reflection and the axis exchange reverse the sense of rotation, so `f` becomes the negated, transformed field (the revision's `physics.md`); a phase $p$ reflected becomes $-p$ modulo `1`, written in $[0,1)$. The held tendency before the first call is `0` (2-5), its own transform.
- **Axis exchange** (`swc_shear_n064_axis`): `eta_x` ↔ `eta_y` and `eta_phase_x` ↔ `eta_phase_y`; `mom_x0` ↔ `mom_y0`, `mom_x1` ↔ `mom_y1`, `mom_phase_y` ↔ `mom_phase_x`; `f0=-5`, `f_amp_x=-2`, `f_phase_x=0.05`, `f_amp_y=-2.5`, `f_phase_y=0.2`. (`nx=ny`, `L_x=L_y`, so the exchange of the extents and lengths leaves them unchanged.)
- **Mirror in `x`** (`swc_shear_n064_xmir`): `eta_x=-0.01`, `eta_phase_x=0.9`; `mom_x0=-0.05`, `mom_x1=-0.04`; `mom_y1=-0.05`, `mom_phase_x=0.85`; `f0=-5`, `f_amp_x=2.5`, `f_phase_x=0.8`, `f_amp_y=-2`.
- **Mirror in `y`** (`swc_shear_n064_ymir`): `eta_y=-0.006`, `eta_phase_y=0.7`; `mom_y0=0.03`, `mom_y1=-0.05`; `mom_x1=-0.04`, `mom_phase_y=0.6`; `f0=-5`, `f_amp_x=-2.5`, `f_amp_y=2`, `f_phase_y=0.95`.
- **Translation** (`swc_shear_n064_shift`): every field moved by $L_x/4$ along `x` and $L_y/8$ along `y` (`16` and `8` cells): each `x` phase plus `0.25` and each `y` phase plus `0.125`, modulo `1`: `eta_phase_x=0.35`, `mom_phase_x=0.4`, `f_phase_x=0.45`, `eta_phase_y=0.425`, `mom_phase_y=0.525`, `f_phase_y=0.175`; `f` keeps its sign.

### 2-10. The state before the first call
The driver holds the arrays `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, `z_b` and `f` (`nx` × `ny` each) and the scalar `ok`. The host evaluates `h`, `hu`, `hv`, `z_b` and `f` of each case from 2-1 to 2-4 at the cell centres, sets `tend_hu` and `tend_hv` by 2-5, and hands them to the driver as the state before the first step. `ok` is the logical result of `shallow_water2d_coriolis_held_ssprk2__step` under its §5.1 name: it starts at `0`, and the driver writes the result into it after each call, `1` for true and `0` for false.

The arguments of `shallow_water2d_coriolis_held_ssprk2__step` bind as follows: `nx`, `ny` and `g` to the case inputs, `dx`, `dy` and `dt` to the `derived` values of §3, `t` to the driver's time, `step` to the driver's committed step count before the call, `coriolis_interval` to the case input `coriolis.interval`, and `f`, `z_b`, `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, `ok` to the state of those names. `h`, `hu`, `hv`, `tend_hu` and `tend_hv` are `inout`, each bound to one state.

### 2-11. The restart case
`swc_shear_n064_cont` is a `continuation case` (`docs/GLOSSARY.md`) of `swc_shear_n064`: its inputs are its base's, and the host runs it in a process of its own from the base's restart point at committed step `9` of `190` (§3, the `restart` line), the driver's step count and time continuing from that step. The base exchanges on the steps $0, 19, 38, \ldots$ ($k=19$), so at step `9` it holds the tendency computed at step `0` (its largest magnitudes `0.390` in `tend_hu` and `0.618` in `tend_hv` on the reference of 5-5), and the continuation's first call is no exchange: it adds the held tendency it starts from. A kernel that keeps the tendency outside the state — a tendency the model holds privately, which the continuation's process starts without — ends the continuation in another state than the uninterrupted run (on the reference, the final state then differs by `1.0e-3` in `h` and `4.2e-3` in `hu`), and so does a step count a case's first call restarts, used in place of the `step` argument (the continuation then exchanges at its first call); 6-8 judges the two final states equal exactly. The placement (`docs/TESTS.md`, the `restart` line): the base runs the member and the Coriolis process over a non-uniform `f`; `9` is no multiple of the base's interval in steps, `19`; `9` and `190 - 9` are both at least `2`; and the base sorts after `swc_rot_n016`, `swc_rot_n016_i003` and `swc_rot_n016_i0035`, whose `f` differs from the base's on all three (the uniform `5` against the field of 2-4) and whose `coriolis.interval` differs on the last two (`0.03` and `0.035` against the base's `0.02`, which `swc_rot_n016` shares), so an `f` a kernel caches once per process, and an interval it caches from either of the last two, is another case's in the base's process and the base's own in the continuation's. An `f` cached per grid shape is not one of them: the case before the base has another shape, so such a cache is refilled from the base's own `f`, and 6-4 to 6-7 see it (`docs/TESTS.md`). The base is also the case of the revision's experiment `rotating_shear` (4-4), and its restart points every `9` steps let a run of the experiment continue from step `9`.

### 2-12. The reference
The reference of 5-5 is an independent numpy implementation of the Controlled Spec §5 composition and of the member's §5 scheme (the hydrostatic reconstruction, the Rusanov flux of `p0` states, the periodic ghost and the `SSPRK2` step), written from the Controlled Specs alone. It reproduces the member's own references (the member's `tests.md` 5-5): `1.8612e-2` in `response.transverse_momentum.l2_rel_tend` on `swe2d_ref_n064_sx000_sy000_dts100`, `1.2428e-4` in `errors.analytic_h.l2_rel_tend` on `swe2d_flat_ref_n064_sx000_sy000_dts100`, and the refusal after `8` committed steps on `swe2d_dry_n032_sx000_sy000_dts500`.

### 2-13. The case over the cone
`swc_shear_n064_cone` is the shear-flow base on `nx=ny=64` with `topography_profile=williamson_tc5_cone`, `x_c_fraction=3/4`, `y_c_fraction=2/3` (the cone of 2-1); every other input, the `h` of 2-3 included, is the base's, so the free surface $h+z_b$ carries the cone's height $0.2H_0$ and the run raises gravity waves over it. $\lambda_0$ of §3 reads `h`, `hu` and `hv` alone, so the step plan is the base's ($\mathrm{n\_step}=190$, $k=19$). Measured on the reference of 5-5: the smallest depth over the run `0.764` and the largest `cfl.max` `0.4501`, so the run stays wet with margin and under its limit.

### 2-14. The prime extents
Every other case that commits a step has extents that are multiples of `16`. A loop over the cells that is unrolled or blocked by `2`, `4` or `8` has no remainder to compute on them, so a kernel that leaves the remaining cells out gives the state of a correct one. `swc_shear_n064_prime` is the shear-flow base on `nx=47`, `ny=43`, and `swc_shear_n064_primeshift` is the same case with every field moved by `10` cells along `x` and `9` along `y`: each `x` phase plus $10/47$ and each `y` phase plus $9/43$, modulo `1`. 6-7 judges the pair. The cells of a remainder hold another part of the flow in the two runs, so a defect confined to them breaks the pair. Both cases have $\mathrm{n\_step}=130$, $k=13$.

Measured on the generated `fortran_cpu` kernel of version `0.1.0`, one defect at a time, by a factor of `4` (three columns and three rows of cells left over; the largest of the five `errors.translation.*`):

| defect | in the remaining columns | in the remaining rows |
| --- | --- | --- |
| none | `2.1e-15` | `2.1e-15` |
| tendency not computed at an exchange, the held one kept | `0.35` | `0.33` |
| tendency not added to `hu` | `2.9e-2` | `7.4e-2` |
| tendency not added to `hv` | `5.2e-2` | `3.7e-2` |
| of the cells left over, the tendency added to the first only | `3.5e-2` | `5.3e-2` |

The pair runs over a flat bottom, so a remainder that is wrong only over a topography is not seen.

## 3. Execution-control rules
- $t_{start}=0.0$, and $t_{end}=0.2$ on every case but `swc_guard_dtneg_n032` (`-0.2`).
- `dt` and the step count are `derived` values of the case, which the host evaluates in this order: `dx` $=L_x/nx$, `dy` $=L_y/ny$, then `lam0`, `dt_raw`, `n_step` and `dt` by the following procedure.
  1. Evaluate $\lambda_0=\max_{i,j}\left((|u_{i,j}|+\sqrt{gh_{i,j}})/dx+(|v_{i,j}|+\sqrt{gh_{i,j}})/dy\right)$ at the initial time.
  2. $\mathrm{dt\_raw}=\mathrm{dt\_scale}\cdot \mathrm{cfl\_target}/\lambda_0$, $\mathrm{cfl\_target}=0.45$, the $dt_{max}$ of the Controlled Spec §6.1.
  3. $\mathrm{n\_step}=\lceil (t_{end}-t_{start})/\mathrm{dt\_raw}\rceil$, rounded up to a multiple of $L$: write the exchange interval as the fraction $\mathrm{coriolis.interval}/(t_{end}-t_{start})=p/q$ in lowest terms, and $L=q$ (the revision's experiments are observed at their $t_{end}$ alone, so no observation time adds to it). With the interval `0.02` and $t_{end}-t_{start}=0.2$, $L=10$; with `0.03`, $L=20$; with `0.035`, $L=40$; with `0.01`, $L=20$; with `0.2`, $L=1$. On a case whose interval is at or below zero, $L=1$. Its `derived` value is the number or an expression that gives it ($L\lceil\lceil (t_{end}-t_{start})/\mathrm{dt\_raw}\rceil/L\rceil$).
  4. $dt=(t_{end}-t_{start})/\mathrm{n\_step}$.

  `f` does not enter the rule. `dt_scale=1.0` on every case but the refusal cases of 2-7 that state another. The values:

| case | $\lambda_0$ | $\lceil T/\mathrm{dt\_raw}\rceil$ | $L$ | $\mathrm{n\_step}$ | $k$ |
| --- | --- | --- | --- | --- | --- |
| `swc_rot_n016` | $1.0263e{+2}$ | $46$ | $10$ | $50$ | $5$ |
| `swc_rot_n016_i003` | $1.0263e{+2}$ | $46$ | $20$ | $60$ | $9$ |
| `swc_rot_n016_i0035` | $1.0263e{+2}$ | $46$ | $40$ | $80$ | $14$ |
| `swc_shear_n064` and its transformed cases, `swc_shear_n064_cone`, `swc_shear_n064_cont` | $4.1109e{+2}$ | $183$ | $10$ | $190$ | $19$ |
| `swc_shear_n064_rect` | $5.1367e{+2}$ | $229$ | $10$ | $230$ | $23$ |
| `swc_shear_n064_prime`, `swc_shear_n064_primeshift` | $2.8907e{+2}$ | $129$ | $10$ | $130$ | $13$ |
| `swc_dry_n032` | $2.0065e{+2}$ | $18$ | $20$ | $20$ | $1$ |
| `swc_dry_n032_i020` | $2.0065e{+2}$ | $18$ | $1$ | $18$ | $18$ |
| `swc_guard_int0_n032`, `swc_guard_intneg_n032` | $2.0554e{+2}$ | $92$ | $1$ | $92$ | $0$, $-9$ |
| `swc_guard_dtneg_n032` | $2.0554e{+2}$ | $92$ | $10$ | $100$ ($dt=-2.0e{-3}$) | $-10$ |
| `swc_guard_nx001_n032`, `swc_guard_ny001_n032` | — | — | — | $100$ ($dt=2.0e{-3}$) | $10$ |

- The Step rules of the Controlled Spec §6.1 read these inputs of every case, at these paths: `grid.nx`, `grid.ny`, `grid.L_x`, `grid.L_y`, `constants.g` and `time.dt_scale`. The exchange `coriolis_tendency` of the Controlled Spec §6.2 reads its interval at `coriolis.interval`: every `drive.step` entry binds the argument `coriolis_interval` to `inputs.coriolis.interval`, so the host's plan and the kernel read the same interval.
- The extent cases of 2-7 state `n_step` and `dt` as numbers, those of the base at `nx=ny=32` (`100` and `2.0e-3`), so that the refused extent alone reaches the operation: a maximum over an axis of extent `1` is refused by the host. The Step rules give them, the interval cases at or below zero and the negative-step case no step (a maximum over an axis of extent `1`; an interval at or below zero; $t_{end}$ before $t_{start}$), which the host admits on a case that only `xfail` tests target.
- The stop condition is $n=\mathrm{n\_step}$. The host's driver calls `shallow_water2d_coriolis_held_ssprk2__step` once per step for $n=1,\dots,\mathrm{n\_step}$, with `step` $=n-1$, and commits each step whose result `ok` is true. The state the host captures before the first step and after the last consists of `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, `z_b`, `f` (`nx` × `ny` each) and the logical result `ok` (`0` before the first step), with the driver's time `t` and committed step count `step`. Every `every` committed steps the driver samples `h`, `hu`, `hv`, `tend_hu` and `tend_hv` with `t` and `step`; `z_b`, `f` and `ok` are not sampled. `every` is the case input `history.every` of the `history` line below: `3` on `swc_rot_n016` and `4` on `swc_rot_n016_i003` and `swc_rot_n016_i0035`, which sample between exchanges and on them; `19` on the shear-flow cases of `nx=ny=64`, the continuation included; `23` on the rectangular case; `13` on the two cases of 2-14; `0` (no sample) on the refusal cases. The driver commits a restart point every `restart_points.every` committed steps: `9` on `swc_shear_n064` and on its continuation, whose inputs are its base's, and `0`, no restart point, on every other case; the override cases of 4-3 whose base is `swc_shear_n064` carry `0`, as the line states.
- history: h, hu, hv, tend_hu, tend_hv every = (history.every) swc_dry_n032 = 0, swc_dry_n032_i020 = 0, swc_guard_dtneg_n032 = 0, swc_guard_int0_n032 = 0, swc_guard_intneg_n032 = 0, swc_guard_nx001_n032 = 0, swc_guard_ny001_n032 = 0, swc_rot_n016 = 3, swc_rot_n016_i003 = 4, swc_rot_n016_i0035 = 4, swc_shear_n064 = 19, swc_shear_n064_axis = 19, swc_shear_n064_cone = 19, swc_shear_n064_cont = 19, swc_shear_n064_prime = 13, swc_shear_n064_primeshift = 13, swc_shear_n064_rect = 23, swc_shear_n064_shift = 19, swc_shear_n064_xmir = 19, swc_shear_n064_ymir = 19
- restart_points: every = (restart_points.every) swc_dry_n032 = 0, swc_dry_n032_i020 = 0, swc_guard_dtneg_n032 = 0, swc_guard_int0_n032 = 0, swc_guard_intneg_n032 = 0, swc_guard_nx001_n032 = 0, swc_guard_ny001_n032 = 0, swc_rot_n016 = 0, swc_rot_n016_i003 = 0, swc_rot_n016_i0035 = 0, swc_shear_n064 = 9, swc_shear_n064_axis = 0, swc_shear_n064_cone = 0, swc_shear_n064_cont = 9, swc_shear_n064_prime = 0, swc_shear_n064_primeshift = 0, swc_shear_n064_rect = 0, swc_shear_n064_shift = 0, swc_shear_n064_xmir = 0, swc_shear_n064_ymir = 0
- restart: swc_shear_n064_cont = swc_shear_n064 @ 9
- distribute: x = grid.nx (min_block 2), y = grid.ny (min_block 2)

## 4. Case-expansion rules
### 4-1. family definition
| family_id | purpose | sweep | fixed |
| --- | --- | --- | --- |
| `swc_rot` | the held rotation alone against its closed form (2-6) | $nx=ny=16$ | `uniform_flow`, `flat`, `f0=5`, amplitudes `0`, `coriolis.interval=0.02` |
| `swc_shear` | the coupling under the non-uniform `f` (2-3, 2-4) | $nx=ny=64$ | `shear_flow` base, `flat` (the cone on `swc_shear_n064_cone`), the `f` base, `coriolis.interval=0.02` |
| `swc_guard` | the refusals at the first call (2-7) | $nx=ny=32$ | the shear-flow base, `history.every=0` |
| `swc_dry` | the member's refusal mid-run (2-7) | $nx=ny=32$ | the member's dry case, the `f` base |

### 4-2. `case_id` generation rule
- `swc_rot_n016`, `swc_shear_n064`, `swc_guard_{what}_n032` and `swc_dry_n032`; the override cases of 4-3 carry a suffix after their base's `case_id`, so each sorts after its base (`docs/TESTS.md` §Refinement judgment, carrying case).

### 4-3. Explicit-override cases
- `swc_rot_n016_i003`: base `swc_rot_n016`; overrides only `coriolis.interval` to `0.03`.
- `swc_rot_n016_i0035`: base `swc_rot_n016`; overrides only `coriolis.interval` to `0.035` (2-6).
- `swc_shear_n064_axis`, `swc_shear_n064_xmir`, `swc_shear_n064_ymir`, `swc_shear_n064_shift`: base `swc_shear_n064`; override only the inputs of 2-9.
- `swc_shear_n064_rect`: base `swc_shear_n064`; overrides only `ny` to `48` and `L_y` to `0.5` (2-8).
- `swc_shear_n064_prime`: base `swc_shear_n064`; overrides only `nx` to `47` and `ny` to `43` (2-14).
- `swc_shear_n064_primeshift`: base `swc_shear_n064_prime`; overrides only `eta_phase_x` to `0.3127659574468085`, `mom_phase_x` to `0.3627659574468085`, `coriolis.f_phase_x` to `0.4127659574468086`, `eta_phase_y` to `0.5093023255813953`, `mom_phase_y` to `0.6093023255813954` and `coriolis.f_phase_y` to `0.2593023255813954` (2-14).
- `swc_shear_n064_cone`: base `swc_shear_n064`; overrides only `topography_profile` to `williamson_tc5_cone` with `x_c_fraction=3/4`, `y_c_fraction=2/3` (2-13).
- `swc_guard_int0_n032`, `swc_guard_intneg_n032`, `swc_guard_dtneg_n032`, `swc_guard_nx001_n032`, `swc_guard_ny001_n032`: the shear-flow base at `nx=ny=32` with the inputs of 2-7.
- `swc_dry_n032_i020`: base `swc_dry_n032`; overrides only `coriolis.interval` to `0.2`.
- `swc_shear_n064_cont`: the continuation of 2-11; base `swc_shear_n064`, nothing overridden; it starts from the base's restart point at committed step `9` (§3, the `restart` line) and sorts after its base.

### 4-4. Experiments of the shared profile
The physics revision's shared profile (`spec/physics/dynamics/shallow_water/shallow_water2d_coriolis/r1/tests.md`) names two experiments. Each line below maps one to the case of this suite that runs it, at the resolution and the exchange interval of this method; a run of this method on an experiment starts from the case the line names (`docs/TESTS.md`, the `experiment_cases` line). The inputs of each case are the experiment's: the domain, the flat bottom, the initial state and `f`, $t_{start}=0$ and $t_{end}=0.2$; `nx`, `ny`, `dt_scale` and `coriolis.interval` are this method's.
- experiment_cases: inertial_oscillation = swc_rot_n016
- experiment_cases: rotating_shear = swc_shear_n064

The comparisons of the shared profile that this suite realises: mass (6-1 to 6-7), the inertial oscillation, as the closed form of this coupling (6-1), the coupling (6-3, whose bands depend on the dynamics, the Coriolis process, their order and the interval) and symmetry (6-4 to 6-7). Its comparison of two methods in the limit is no test of one method.

## 5. Judged quantities
### 5-1. How a quantity is judged
A test is judged by the host's predicates over the captures alone (`docs/TESTS.md` requirement 9). A name below is what a test's `quantities` line lists; a two-sided band is two names, `<name>.lower` and `<name>.upper`, each with its own predicate. The definitions of 5-4 are expressions over the captured state, the captured time and the case inputs; a value measured on the reference implementation is a calibration, not an input.

### 5-2. Judged names
`<v>` stands for each of `h`, `hu`, `hv`, `tend_hu`, `tend_hv`; `<t>` for each of `axis_exchange`, `mirror_x`, `mirror_y`, `translation`.
- `rotation.closed_form.final_rel`, `rotation.closed_form.history_rel`, `rotation.tendency.final_rel`, `rotation.tendency.history_rel`
- `mass_drift_rel`, `mass_drift_rel.history`
- `extrema.h.min`, `cfl.max`
- `coupling.hu_rms`, `coupling.hu_mean`, `coupling.hv_rms`, `coupling.hv_mean`
- `errors.<t>.<v>_l2_rel` (twenty)
- `run.n_step`, `run.state_moved`, `run.first_call_refused`, `ok`
- `restart.<v>` (five)

### 5-3. Cases of each quantity
- A quantity is evaluated on the target cases of the tests that list it; it is not defined elsewhere.
- `errors.<t>.*` is carried by the transformed case of 2-9, which sorts after `swc_shear_n064` and reads its final state, and `errors.translation.*` also by `swc_shear_n064_primeshift`, which sorts after `swc_shear_n064_prime` and reads its final state.
- `restart.<v>` is carried by `swc_shear_n064_cont`, which sorts after its base and reads the base's final state.
- Every other quantity is evaluated per case.

### 5-4. Definition of the quantities
Sums, means and extrema run over every cell of the case's grid; a `history` quantity runs over every sample of the case's `state_history` (the samples stacked on a leading axis), and a `final` / `initial` quantity reads the capture after the last committed step / before the first. $k=\mathrm{nint}(\mathrm{coriolis.interval}/\Delta t)$, an integer by §3, may be written $\lfloor \mathrm{coriolis.interval}/\Delta t+1/2\rfloor$.
- `rotation.closed_form.final_rel`: $\max\left(\max_{i,j}|hu_{i,j}-\widehat{hu}|,\ \max_{i,j}|hv_{i,j}-\widehat{hv}|\right)/\sqrt{m_{x0}^2+m_{y0}^2}$ at the final state, with $\widehat{hu}$, $\widehat{hv}$ the closed form of 2-6 at $s=\mathrm{n\_step}$.
- `rotation.closed_form.history_rel`: the same over every sample, with $s$ the sample's `step`, comparing the largest and the smallest value of `hu` and of `hv` over the cells of each sample with the closed form (the state is uniform).
- `rotation.tendency.final_rel`: $\max\left(\max_{i,j}|\mathrm{tend\_hu}_{i,j}-\widehat{\mathrm{tend\_hu}}|,\ \max_{i,j}|\mathrm{tend\_hv}_{i,j}-\widehat{\mathrm{tend\_hv}}|\right)/\left(|f_0|\sqrt{m_{x0}^2+m_{y0}^2}\right)$ at the final state, with $\widehat{\mathrm{tend\_hu}}$, $\widehat{\mathrm{tend\_hv}}$ the held tendency of 2-6 at $s=\mathrm{n\_step}$.
- `rotation.tendency.history_rel`: the same over every sample, with $s$ the sample's `step`, comparing the largest and the smallest value of `tend_hu` and of `tend_hv` over the cells of each sample with the closed form.
- `mass_drift_rel`: $\left|\sum h^{final}-\sum h^{initial}\right|/\sum h^{initial}$.
- `mass_drift_rel.history`: $\max_s\left|\sum h^{(s)}-\sum h^{initial}\right|/\sum h^{initial}$ over the samples $s$.
- `extrema.h.min`: the smallest `h` of the initial state, the final state and every sample.
- `cfl.max`: $\Delta t\cdot\max_{i,j}\left((|u|+\sqrt{gh})/dx+(|v|+\sqrt{gh})/dy\right)$, at the final state and, as a second predicate under the same name, over every sample; $u=hu/h$, $v=hv/h$.
- `coupling.hu_rms`, `coupling.hv_rms`: $\sqrt{\mathrm{mean}_{i,j}(hu^2)}$, $\sqrt{\mathrm{mean}_{i,j}(hv^2)}$ at the final state. `coupling.hu_mean`, `coupling.hv_mean`: $\mathrm{mean}_{i,j}(hu)$, $\mathrm{mean}_{i,j}(hv)$ at the final state. Each reads one momentum component, not a rotation invariant of the two.
- `errors.<t>.<v>_l2_rel`: the `l2` norm of the transformed case's final `<v>` minus the base's final `<v>` transformed, normalised by the base's `l2` norm of `h` for `h`, by the larger of the base's `l2` norms of `hu` and `hv` for a momentum component, and by the larger of the base's `l2` norms of `tend_hu` and `tend_hv` for a tendency component. The transformations (cell indices from `1`): axis exchange $h'_{i,j}=h_{j,i}$, $hu'_{i,j}=hv_{j,i}$, $hv'_{i,j}=hu_{j,i}$, $\mathrm{tend\_hu}'_{i,j}=\mathrm{tend\_hv}_{j,i}$, $\mathrm{tend\_hv}'_{i,j}=\mathrm{tend\_hu}_{j,i}$; mirror in `x` $(h,hu,hv,\mathrm{tend\_hu},\mathrm{tend\_hv})'_{i,j}=(h,-hu,hv,-\mathrm{tend\_hu},\mathrm{tend\_hv})_{nx+1-i,j}$; mirror in `y` $(h,hu,hv,\mathrm{tend\_hu},\mathrm{tend\_hv})'_{i,j}=(h,hu,-hv,\mathrm{tend\_hu},-\mathrm{tend\_hv})_{i,ny+1-j}$; translation $(\cdot)'_{i,j}=(\cdot)_{i-16,j-8}$ ($(\cdot)_{i-10,j-9}$ on the pair of 2-14), indices modulo the extents.
- `run.n_step`: the captured committed step count minus $\mathrm{n\_step}$ of §3.
- `run.state_moved`: $\max_{i,j}|h^{final}-h^{initial}|$; positive when at least one step was committed.
- `run.first_call_refused`: the captured committed step count plus $\max\left(\max_{i,j}|h^{final}-h^{initial}|,\ \max_{i,j}|hu^{final}-hu^{initial}|,\ \max_{i,j}|hv^{final}-hv^{initial}|\right)$; `0` exactly when the first call refused (no step committed, the state as the host gave it).
- `cross_target_state_agreement`: this target's run compared with every other target's certified variant of this node, case by case (`docs/TESTS.md` §Cross-target judgment): for each of the state variables `h`, `hu`, `hv`, `tend_hu` and `tend_hv`, with `q` that variable captured after the run and `q_ref` the same variable of the same case in the other variant, `max|q - q_ref| / max(max|q|, max|q_ref|, 1)` over every element. The host evaluates it from the captured state, against each other variant separately; on a target with no other certified variant it holds vacuously. It is outside the `quantities` line.
- `ok`: the captured logical result after the run.
- `restart.<v>`: $\max_{i,j}|v^{cont}_{i,j}-v^{base}_{i,j}|$ over the final states of `swc_shear_n064_cont` and `swc_shear_n064`, `maxabs(final.<v> - at('swc_shear_n064').final.<v>)` (2-11); exactly `0` under a kernel that keeps nothing between two steps outside the state.

### 5-5. Default thresholds
Every band is calibrated against the reference of 2-12. Each value moves by round-off alone under a conforming kernel: the member's discretization, the exchange rule and the held addition are each fixed by the Controlled Specs, and `dt` by §3. The margins below are the reference's own runs with one change of §5 at a time.

- $\mathrm{cfl.max}\le 1.0$ (the reference reads at most `0.4501`, on `swc_shear_n064_cone`), and `run.n_step` $=0$ on every target case of every `pass` test.
- $\mathrm{mass\_drift\_rel}\le 1.0e{-12}$ and $\mathrm{mass\_drift\_rel.history}\le 1.0e{-12}$ (the reference reads at most `2.2e-16`).
- $\mathrm{extrema.h.min}\ge 0.5$ on the shear-flow cases (the reference reads `0.984` on the flat ones and `0.764` on `swc_shear_n064_cone`).
- `rotation.closed_form.final_rel`, `rotation.closed_form.history_rel`, `rotation.tendency.final_rel` and `rotation.tendency.history_rel` $\le 1.0e{-12}$ (the reference reads at most `2.9e-15` in `rotation.closed_form.*` and `2.2e-15` in `rotation.tendency.*`, both on `swc_rot_n016_i003`). Margins: the tendency recomputed at every step reads at least `3.4e-2`; the exchange on the steps $k-1, 2k-1, \ldots$ at least `7.5e-2`; the tendency added once per interval with the factor $k\,\Delta t$ reads `8.1e-2` over the samples of `swc_rot_n016` and `4.9e-2` at the final state of `swc_rot_n016_i003`; $k$ rounded up instead of to the nearest integer reads `8.9e-3` on `swc_rot_n016_i0035`; a tendency held multiplied by $\Delta t$ and added without the factor, which leaves the state as §5's, reads `1.0` in `rotation.tendency.*`; each more than $10^{9}$ times the bound.
- `coupling.*` (6-3) are judged as two-sided bands of half-width `1.0e-6` times the reference value, rounded outward at the seventh significant digit, two distinct judged quantities each. The margins, the largest relative change over the four quantities on `swc_shear_n064` and on `swc_shear_n064_rect`: the tendency computed from the member's output instead of the state at the start of the call, `9.6e-4` and `3.3e-3`; the tendency added before the member instead of after it, `1.1e-3` and `8.6e-4`; the tendency recomputed at every step, `5.4e-2` and `8.5e-2`; the tendency added once per interval with the factor $k\,\Delta t$, `1.0e-2` and `9.9e-3`; the exchange on the steps $k-1, 2k-1, \ldots$, `0.58` and `0.55`; the member not called, `0.39` and `0.29`; `f` read as its mean, `0.76` and `0.77` — from `850` to `7.7e5` times the half-width. The method's member moves them too: the reference with the member's `SSPRK2` step replaced by the `RK4` step of `shallow_water2d_rusanov_p0_rk4` moves `coupling.hu_rms` by `1.7e-5`. On `swc_shear_n064_cone`: the member passed `0` in place of `z_b`, or its mean (a constant bottom, the same state), moves them by `0.14`, and `z_b` transposed by `0.13` — at least `1.3e5` times the half-width; the member's step replaced as above moves them by `2.6e-4`.

| quantity | `swc_shear_n064` | `swc_shear_n064_rect` | `swc_shear_n064_cone` |
| --- | --- | --- | --- |
| `coupling.hu_rms` | $[3.881336e{-2},\ 3.881345e{-2}]$ | $[3.183280e{-2},\ 3.183288e{-2}]$ | $[4.064804e{-2},\ 4.064813e{-2}]$ |
| `coupling.hu_mean` | $[8.473651e{-3},\ 8.473669e{-3}]$ | $[9.097806e{-3},\ 9.097825e{-3}]$ | $[9.859233e{-3},\ 9.859254e{-3}]$ |
| `coupling.hv_rms` | $[6.440199e{-2},\ 6.440213e{-2}]$ | $[6.515356e{-2},\ 6.515370e{-2}]$ | $[6.814571e{-2},\ 6.814586e{-2}]$ |
| `coupling.hv_mean` | $[-6.040472e{-2},\ -6.040459e{-2}]$ | $[-6.200239e{-2},\ -6.200225e{-2}]$ | $[-5.562658e{-2},\ -5.562646e{-2}]$ |

- Every symmetry-pair residual `errors.<t>.<v>_l2_rel` is $\le 2.0e{-11}$ (the member's bound; the reference reads at most `2.9e-15`).
- `restart.<v>` $\le 0$: the two final states are equal exactly.
- `ok` $=0$ on the refusal cases (6-9 to 6-11); `run.first_call_refused` $=0$ on the cases of 6-9 and 6-10; and `run.state_moved` $>0$ on the two cases of 6-11.
- $\mathrm{cross\_target\_state\_agreement}\le 1.0e{-10}$ for each of `h`, `hu`, `hv`, `tend_hu` and `tend_hv`.

## 6. Test definitions
### 6-1. `l1_held_rotation_closed_form`
- `target_cases`: `swc_rot_n016`, `swc_rot_n016_i003`, `swc_rot_n016_i0035`
- `level`: `L1`
- `judgment`: the held rotation alone and the tendency it holds against their closed forms at the final state and over every sample (2-6, 5-5); mass; `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `rotation.closed_form.final_rel`, `rotation.closed_form.history_rel`, `rotation.tendency.final_rel`, `rotation.tendency.history_rel`, `mass_drift_rel`, `cfl.max`, `run.n_step`

### 6-2. `l2_mass_conservation`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_axis`, `swc_shear_n064_cone`, `swc_shear_n064_rect`, `swc_shear_n064_shift`, `swc_shear_n064_xmir`, `swc_shear_n064_ymir`
- `level`: `L2`
- `judgment`: mass over every sample and at the final state; the smallest depth; `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `mass_drift_rel.history`, `mass_drift_rel`, `extrema.h.min`, `cfl.max`, `run.n_step`

### 6-3. `l3_coupling_nonuniform_f`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_cone`, `swc_shear_n064_rect`
- `level`: `L3`
- `judgment`: the four `coupling.*` bands of 5-5 on the square and the rectangular grid and over the cone, mass, `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `coupling.hu_rms.lower`, `coupling.hu_rms.upper`, `coupling.hu_mean.lower`, `coupling.hu_mean.upper`, `coupling.hv_rms.lower`, `coupling.hv_rms.upper`, `coupling.hv_mean.lower`, `coupling.hv_mean.upper`, `mass_drift_rel`, `cfl.max`, `run.n_step`

### 6-4. `l3_axis_exchange_pair`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_axis`
- `level`: `L3`
- `judgment`: the axis-exchange residual of 5-4 for `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, mass, `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `errors.axis_exchange.h_l2_rel`, `errors.axis_exchange.hu_l2_rel`, `errors.axis_exchange.hv_l2_rel`, `errors.axis_exchange.tend_hu_l2_rel`, `errors.axis_exchange.tend_hv_l2_rel`, `mass_drift_rel`, `cfl.max`, `run.n_step`

### 6-5. `l3_mirror_x_pair`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_xmir`
- `level`: `L3`
- `judgment`: the mirror-in-`x` residual of 5-4 for `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, mass, `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `errors.mirror_x.h_l2_rel`, `errors.mirror_x.hu_l2_rel`, `errors.mirror_x.hv_l2_rel`, `errors.mirror_x.tend_hu_l2_rel`, `errors.mirror_x.tend_hv_l2_rel`, `mass_drift_rel`, `cfl.max`, `run.n_step`

### 6-6. `l3_mirror_y_pair`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_ymir`
- `level`: `L3`
- `judgment`: the mirror-in-`y` residual of 5-4 for `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, mass, `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `errors.mirror_y.h_l2_rel`, `errors.mirror_y.hu_l2_rel`, `errors.mirror_y.hv_l2_rel`, `errors.mirror_y.tend_hu_l2_rel`, `errors.mirror_y.tend_hv_l2_rel`, `mass_drift_rel`, `cfl.max`, `run.n_step`

### 6-7. `l3_translation_pair`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_shift`, `swc_shear_n064_prime`, `swc_shear_n064_primeshift`
- `level`: `L3`
- `judgment`: the translation residual of 5-4 for `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, mass, `cfl.max`, `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `errors.translation.h_l2_rel`, `errors.translation.hu_l2_rel`, `errors.translation.hv_l2_rel`, `errors.translation.tend_hu_l2_rel`, `errors.translation.tend_hv_l2_rel`, `mass_drift_rel`, `cfl.max`, `run.n_step`

### 6-8. `l3_restart_equivalence`
- `target_cases`: `swc_shear_n064`, `swc_shear_n064_cont`
- `level`: `L3`
- `judgment`: the run continued from the restart point at committed step `9`, between two exchanges, in a process of its own, ends in the state of the uninterrupted run (2-11): `restart.h`, `restart.hu`, `restart.hv`, `restart.tend_hu`, `restart.tend_hv` $\le 0$ (equal exactly); `run.n_step`. The cross-target judgment is applied. The evaluation expression is `cross_target_state_agreement` over `h`, `hu`, `hv`, `tend_hu`, `tend_hv`, and the threshold is $\le 1.0e{-10}$.
- `expected_outcome`: `pass`
- `quantities`: `restart.h`, `restart.hu`, `restart.hv`, `restart.tend_hu`, `restart.tend_hv`, `run.n_step`

### 6-9. `l0_interval_refusal_xfail`
- `target_cases`: `swc_guard_int0_n032`, `swc_guard_intneg_n032`, `swc_guard_dtneg_n032`
- `level`: `L0`
- `xfail_condition`: $k<1$: `coriolis.interval` at `0` and at `-0.02`, and a negative step under the interval `0.02` (2-7)
- `judgment`: the first call refuses: `ok` $=0$ and `run.first_call_refused` $=0$. On `swc_guard_dtneg_n032` the member refuses the negative step at the same call, so that case does not tell step 1's refusal from the member's (§1, 2-7). The cross-target judgment is not applied.
- `expected_outcome`: `xfail`
- `quantities`: `ok`, `run.first_call_refused`

### 6-10. `l0_extent_refusal_xfail`
- `target_cases`: `swc_guard_nx001_n032`, `swc_guard_ny001_n032`
- `level`: `L0`
- `xfail_condition`: `nx = 1` or `ny = 1`, refused by the member at the first call (2-7)
- `judgment`: the first call refuses: `ok` $=0$ and `run.first_call_refused` $=0$. The cross-target judgment is not applied.
- `expected_outcome`: `xfail`
- `quantities`: `ok`, `run.first_call_refused`

### 6-11. `l0_member_refusal_xfail`
- `target_cases`: `swc_dry_n032`, `swc_dry_n032_i020`
- `level`: `L0`
- `xfail_condition`: the member's wet-domain invariant fails mid-run, with an exchange on every step and on the first step only (2-7)
- `judgment`: the run ends on the member's refusal: `ok` $=0$, and `run.state_moved` $>0$ (steps were committed before it). A kernel that ignores the member's result on a step with an exchange, or on one without, continues to `n_step` with `ok` $=1$ on one of the two cases. The cross-target judgment is not applied.
- `expected_outcome`: `xfail`
- `quantities`: `ok`, `run.state_moved`

## 7. Pass/fail aggregation rules
`self_verdict` is `pass` when every `pass` test passes and every `xfail` test fails as expected; any other outcome is `fail`. A `pass` test passes when every predicate of every quantity it lists holds on every target case it is evaluated on.

## 8. Traceability
### 8-1. Output requirements
The host records the captures of §3 per case, `test_profile_id` and `test_profile_version` in `trial_meta.json`, and the per-test results in `verdict.json`.

### 8-2. Traceability records
The calibration of 5-5 and its margins are recorded on [issue #865](https://github.com/seiya/spec2science/issues/865) (Part 3 PR-4) with the reference of 2-12. The bands hold for the member's §5 scheme and the Coriolis operation as their Controlled Specs state them at `shallow_water2d_rusanov_p0_ssprk2` `0.1.4` and `dynamics_shallow_water_source_2d_coriolis` `0.2.1`. When a dependency's new version changes its scheme: update the reference to the new scheme, re-measure the bands of 5-5, and release this `spec` under a new `spec_version`. A dependency version that keeps its scheme moves no band. A band left stale does not by itself catch a changed scheme: 6-3 holds a kernel to `1e-6` of the reference, so a scheme change that moves `coupling.*` by less than that passes. Measured with the reference of 2-12: replacing SSPRK2 with the midpoint or Ralston second-order scheme moves the two flat cases by at most `3.1e-8`, inside their bands, and `swc_shear_n064_cone` by up to `4.2e-6`, outside two of its four bands. The release rule above, not 6-3, keeps a band current.

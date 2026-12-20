# Physics: 2D rotating shallow water over bottom topography, coupled from the dynamics and a Coriolis process

- `physics_id`: `shallow_water2d_coriolis`
- `revision`: `1`
- `status`: `controlled_draft`
- `domain`: `dynamics`
- `family`: `shallow_water`

## Equations and assumptions
The problem is the conservative form of the 2D shallow water equations over a time-invariant bottom topography, with a Coriolis source term in the two momentum equations:
$$
\frac{\partial h}{\partial t}
+ \frac{\partial (hu)}{\partial x}
+ \frac{\partial (hv)}{\partial y}
= 0
$$
$$
\frac{\partial (hu)}{\partial t}
+ \frac{\partial }{\partial x}\left(hu^2 + \frac{1}{2} g h^2\right)
+ \frac{\partial (huv)}{\partial y}
= -gh\frac{\partial z_b}{\partial x} + f\,(hv)
$$
$$
\frac{\partial (hv)}{\partial t}
+ \frac{\partial (huv)}{\partial x}
+ \frac{\partial }{\partial y}\left(hv^2 + \frac{1}{2} g h^2\right)
= -gh\frac{\partial z_b}{\partial y} - f\,(hu)
$$
The Coriolis parameter $f(x,y)$ is a time-invariant field, unit `1/s`; it may vary along both axes. `f>0` turns a `+x` momentum toward `-y` and a `+y` momentum toward `+x`. The source does no work: $(hu)\,f\,hv+(hv)\,(-f\,hu)=0$. There is no other forcing, friction or viscosity. The water column is hydrostatic and of uniform density, and the flow stays wet: drying and wetting are outside this problem.

This revision is a **coupled problem** of one role and one process of its own.
- The role `dynamics` is the problem of physics `shallow_water2d` revision `1`: the equations above without the Coriolis term. A method of this revision solves that part by a method of that revision, which it binds to the role.
- The Coriolis process is this revision's own: the source $[0,\ f\,hv,\ -f\,hu]$ added to the momentum tendency of the dynamics.

The catalog's entry of this revision binds the role to that revision (`spec_catalog.yaml` `roles:`, `docs/SPEC.md` requirement 19), and the host holds each method of this revision to it. How a method couples the process to the dynamics — the interval at which the two exchange the Coriolis tendency, and the form of the exchange — is the method's, as its resolution and its time step are. The equations above are what every coupling approaches as its interval and its time step decrease.

The equations are invariant under the exchange of the two axes, $(h, hu, hv)(x, y)\to(h, hv, hu)(y, x)$ with $z_b(x, y)\to z_b(y, x)$ and $f(x,y)\to -f(y,x)$; under the reflection $x\to L_x-x$ with $hu\to-hu$ and $f\to -f$; under the reflection $y\to L_y-y$ with $hv\to-hv$ and $f\to -f$, each with the bottom topography transformed the same way; and under a translation of the initial state, the topography and $f$ together. A reflection and the exchange reverse the sense of rotation, so the Coriolis parameter of the transformed configuration is the negated, transformed field. On a flat bottom, a state of uniform depth and uniform momentum under a uniform $f$ keeps its depth, and its complex momentum $w=hu+\mathrm{i}\,hv$ turns as $w(t)=w(t_{start})\,e^{-\mathrm{i}f(t-t_{start})}$ (the inertial oscillation).

## Fields and units
- `h`: water depth, unit `m`
- `hu`: `x`-direction momentum per unit area divided by the density, unit `m2/s`
- `hv`: `y`-direction momentum per unit area divided by the density, unit `m2/s`
- `z_b`: bottom topography, unit `m`, time-invariant
- `f`: Coriolis parameter, unit `1/s`, time-invariant
- `eta`: free-surface elevation, `eta=h+z_b`, unit `m`

The derived fields are the velocities `u=hu/h`, `v=hv/h` (unit `m/s`) and the gravity-wave speed `c=sqrt(g*h)` (unit `m/s`).

## Domain
The domain is that of physics `shallow_water2d` revision `1`: the rectangle $[0,L_x)\times[0,L_y)$ of 2D Cartesian coordinates `x`, `y` (unit `m`), periodic in both directions. $L_x>0$ and $L_y>0$ are inputs of an experiment. The time runs from $t_{start}$ to $t_{end}$, both inputs of an experiment.

## Physical parameters
- The gravitational acceleration is `g=9.81 m/s2`.
- The representative depth is `H_0=1.0 m`, as in physics `shallow_water2d` revision `1`.

## Admissible initial and boundary data
The boundary is periodic on every side, and no other boundary data exist. The bottom topography is one of the two profiles of physics `shallow_water2d` revision `1` (`flat` and `williamson_tc5_cone`), with the same inputs. The Coriolis parameter is a bounded time-invariant field over the domain, given by an experiment as a closed form over its inputs. An initial state is the fields `h`, `hu`, `hv` at $t_{start}$, with $h>0$ and $h+z_b>0$ everywhere, and the flow is required to remain wet over the run. The initial states and the fields `f` the experiments use are those of the shared test profile.

## Observables
- The depth `h` and the momenta `hu`, `hv` as fields at a time.
- The total mass $M(t)=\int h\,dx\,dy$, which the equations conserve on the periodic domain.
- The complex momentum $w=hu+\mathrm{i}\,hv$ of a uniform state under a uniform `f`, which turns at the rate $f$ with its modulus kept.

# Physics: 2D shallow water over bottom topography

- `physics_id`: `shallow_water2d`
- `revision`: `1`
- `status`: `controlled_draft`
- `domain`: `dynamics`
- `family`: `shallow_water`

## Equations and assumptions
The problem is the conservative form of the 2D shallow water equations over a time-invariant bottom topography:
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
= -gh\frac{\partial z_b}{\partial x}
$$
$$
\frac{\partial (hv)}{\partial t}
+ \frac{\partial (huv)}{\partial x}
+ \frac{\partial }{\partial y}\left(hv^2 + \frac{1}{2} g h^2\right)
= -gh\frac{\partial z_b}{\partial y}
$$
The only forcing is the source term of the bottom-topography gradient: there is no rotation, friction, viscosity or external forcing. The water column is hydrostatic and of uniform density, and the flow stays wet: drying and wetting are outside this problem.

The equations are invariant under the exchange of the two axes, $(h, hu, hv)(x, y)\to(h, hv, hu)(y, x)$ with $z_b(x, y)\to z_b(y, x)$, under the reflection $x\to L_x-x$ with $hu\to-hu$, under the reflection $y\to L_y-y$ with $hv\to-hv$, each with the bottom topography transformed the same way, and under a translation of the initial state and the topography together. A state with a uniform free surface $h+z_b$ and no motion (the lake at rest) is a steady solution.

## Fields and units
- `h`: water depth, unit `m`
- `hu`: `x`-direction momentum per unit area divided by the density, unit `m2/s`
- `hv`: `y`-direction momentum per unit area divided by the density, unit `m2/s`
- `z_b`: bottom topography, unit `m`, time-invariant
- `eta`: free-surface elevation, `eta=h+z_b`, unit `m`

The derived fields are the velocities `u=hu/h`, `v=hv/h` (unit `m/s`) and the gravity-wave speed `c=sqrt(g*h)` (unit `m/s`).

## Domain
The domain is the rectangle $[0,L_x)\times[0,L_y)$ of 2D Cartesian coordinates `x`, `y` (unit `m`), periodic in both directions: every field at $x=L_x$ is its value at $x=0$, and the same in `y`. $L_x>0$ and $L_y>0$ are inputs of an experiment. The time runs from $t_{start}$ to $t_{end}$, both inputs of an experiment.

## Physical parameters
- The gravitational acceleration is `g=9.81 m/s2`.
- The representative depth is `H_0=1.0 m`. It sets the scale of the topography below and of the initial states of the shared test profile; it is not a parameter of the equations.

## Admissible initial and boundary data
The boundary is periodic on every side (§Domain), and no other boundary data exist.

The bottom topography is one of two profiles, named by `topography_profile`.
- `flat`: $z_b=0$ everywhere.
- `williamson_tc5_cone`: the isolated cone of Williamson et al. (1992, JCP, DOI:10.1016/S0021-9991(05)80016-6) `Test Case 5` mapped to the periodic rectangle,
$$
d_x(x)=\min\left(|x-x_c|,L_x-|x-x_c|\right),\quad
d_y(y)=\min\left(|y-y_c|,L_y-|y-y_c|\right),\quad
r(x,y)=\sqrt{d_x(x)^2+d_y(y)^2}
$$
$$
z_b(x,y)=h_s\max\left(0,1-\frac{r(x,y)}{r_0}\right)
$$
with the centre $x_c=\mathrm{x\_c\_fraction}\cdot L_x$, $y_c=\mathrm{y\_c\_fraction}\cdot L_y$, the inputs `x_c_fraction` and `y_c_fraction` in $[0,1)$ (defaults `3/4` and `2/3`, the centre $(\lambda_c,\theta_c)=(3\pi/2,\pi/6)$ of Test Case 5), the radius $r_0=\min(L_x,L_y)/6$ (the $R_0=\pi/9$ of Test Case 5) and the height $h_s=0.2H_0$.

No other topography is admitted, and the profile does not change during a run.

An initial state is the fields `h`, `hu`, `hv` at $t_{start}$, with $h>0$ and $h+z_b>0$ everywhere. The flow is required to remain wet over the run: an initial state from which the depth reaches zero is outside this problem. The initial states the experiments use are those of the shared test profile.

## Observables
- The free surface `eta`, the depth `h` and the momenta `hu`, `hv` as fields at a time.
- The total mass $M(t)=\int h\,dx\,dy$, which the equations conserve on the periodic domain.
- The total momenta $P^x(t)=\int hu\,dx\,dy$ and $P^y(t)=\int hv\,dx\,dy$, which the equations conserve when the bottom is flat and change by the time integral of the topographic source otherwise.
- The minimum depth over the domain and the run, which the wet assumption keeps positive.

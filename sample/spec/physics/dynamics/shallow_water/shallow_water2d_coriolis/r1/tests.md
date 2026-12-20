# Shared tests: 2D rotating shallow water, coupled from the dynamics and a Coriolis process, revision 1

- `physics_id`: `shallow_water2d_coriolis`
- `revision`: `1`
- `status`: `draft`

This profile names the experiments every method of this revision runs and the comparisons that hold for any method that solves the problem of `physics.md`. A method's own `tests.md` realises the comparisons it can as tests of its own, with its own resolutions, time steps, exchange intervals and thresholds, and states which of its cases runs each experiment. Nothing here is a threshold: a threshold is a property of a method's discretization and its coupling, and each method calibrates its own.

## Experiments
Every experiment runs on the periodic domain of `physics.md` with `L_x=L_y=1.0`, `topography_profile=flat`, `g=9.81`, `H_0=1.0`, $t_{start}=0$ and $t_{end}=0.2$. The resolution, the time step and the exchange interval of the coupling are a method's choice and are no part of an experiment. No experiment is observed before its $t_{end}$.

**Experiment `inertial_oscillation`.** A uniform state, $h=H_0$, $hu=0.1$, $hv=0.05$, under the uniform $f=5$. Observed: `hu`, `hv` at $t_{end}$ and over the run, the total mass. Its reference is the inertial oscillation of `physics.md`, $hu+\mathrm{i}\,hv=(0.1+0.05\,\mathrm{i})\,e^{-\mathrm{i}ft}$, with `h` unchanged: on a uniform state over a flat bottom the dynamics leaves the state unchanged, so the experiment isolates the Coriolis process and its coupling.

**Experiment `rotating_shear`.** The shear flow
$$
h=H_0+0.01\sin\left(2\pi\left(x-0.1\right)\right)+0.006\sin\left(2\pi\left(y-0.3\right)\right)
$$
$$
hu=0.05+0.04\sin\left(2\pi\left(y-0.4\right)\right),\qquad
hv=-0.03+0.05\sin\left(2\pi\left(x-0.15\right)\right)
$$
under the non-uniform
$$
f=5+2.5\sin\left(2\pi\left(x-0.2\right)\right)+2\sin\left(2\pi\left(y-0.05\right)\right)
$$
The momentum is non-zero and varies along both axes, the depth is non-flat, and `f` varies along both axes, so the dynamics and the Coriolis process both change the state and neither is the identity on it. Observed: `h`, `hu`, `hv` at $t_{end}$, the total mass over the run, the minimum depth over the run. It has no closed-form solution.

## Comparisons
These hold for the solution of `physics.md`, and so for a method that converges to it. A method realises each it can with its own cases and states the tolerance its discretization and its coupling owe.

1. **Mass.** The total mass is constant in every experiment: the Coriolis source has no mass component, so a method whose dynamics conserves mass keeps it to round-off.
2. **Inertial oscillation.** In `inertial_oscillation` the depth stays at $H_0$, and the momentum approaches the reference as the exchange interval and the time step decrease. A coupling that holds the Coriolis tendency over an interval is of first order in the interval; its discrete solution on this uniform state is a closed form of the interval and the step, which a method states and judges to round-off.
3. **Coupling.** In `rotating_shear` the state at $t_{end}$ depends on the dynamics, on the Coriolis process and on the order and the interval in which they exchange; a method states which of its tests judges each of the three.
4. **Symmetry.** The equivariances of `physics.md` §Equations and assumptions hold for the solution of every experiment, with `f` transformed as that section states.
5. **Methods agree in the limit.** Two methods of this revision run on one experiment approach one solution as each is refined, its exchange interval included; at a fixed resolution and interval their states differ by the difference of their discretization and coupling errors, and no comparison of this profile asks them to agree there.

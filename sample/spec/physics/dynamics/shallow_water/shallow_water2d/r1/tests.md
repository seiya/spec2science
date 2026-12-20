# Shared tests: 2D shallow water over bottom topography, revision 1

- `physics_id`: `shallow_water2d`
- `revision`: `1`
- `status`: `draft`

This profile names the experiments every method of this revision runs and the comparisons that hold for any method that solves the problem of `physics.md`. A method's own `tests.md` realises the comparisons it can as tests of its own, with its own resolutions, time steps and thresholds, and states which of its cases runs each experiment. Nothing here is a threshold: a threshold is a property of a method's discretization, and each method calibrates its own.

## Experiments
Every experiment runs on the periodic domain of `physics.md` with `g=9.81`, `H_0=1.0`, $t_{start}=0$ and $t_{end}=0.2$, and uses the small amplitude $\eta_0=1.0\times10^{-3}$ and the linear gravity-wave speed $c_0=\sqrt{gH_0}$. The resolution and the time step are a method's choice and are no part of an experiment.

One experiment is observed before its $t_{end}$ as well, and the block below gives the time; a method's case that runs it steps onto that time, with no interpolation:

```yaml
experiments:
  cone_oblique_mode: {observe_at: ["0.1"]}
```

**Experiment `flat_linear_wave_x`.** `L_x=L_y=1.0`, `topography_profile=flat`, and the linear gravity wave travelling toward increasing `x`:
$$
\eta(x,y,0)=H_0+\eta_0\sin\left(\frac{2\pi x}{L_x}\right),\quad
h=\eta-z_b,\quad
u=\frac{\eta_0 c_0}{H_0}\sin\left(\frac{2\pi x}{L_x}\right),\quad v=0,\quad hu=h\,u,\quad hv=h\,v
$$
Observed: `h`, `hu`, `hv` at $t_{end}$, the total mass and the two total momenta over the run, the minimum depth over the run. Its reference is the linear solution, the initial wave translated by $c_0t$ toward increasing `x`, $h_{ref}(x,t)=H_0+\eta_0\sin\left(2\pi(x-c_0t)/L_x\right)$, $hu_{ref}=(c_0/H_0)(h_{ref}-H_0)\,h_{ref}$, $hv_{ref}=0$. At $\eta_0/H_0=10^{-3}$ the nonlinear terms of the equations depart from it far below the discretization error of a method at the resolutions a method runs.

**Experiment `cone_linear_wave_x`.** `L_x=L_y=1.0`, `topography_profile=williamson_tc5_cone` at its default centre, and the same free surface and velocity as `flat_linear_wave_x`, with $h=\eta-z_b$ over the cone. Observed: `eta`, `hu`, `hv` at $t_{end}$, the total mass over the run, the minimum depth over the run. It has no closed-form solution.

**Experiment `cone_lake_at_rest`.** `L_x=L_y=1.0`, `topography_profile=williamson_tc5_cone` at its default centre, $\eta=H_0$, $h=H_0-z_b$, $hu=hv=0$. Observed: `eta`, `u`, `v` over the run, the total mass.

**Experiment `cone_oblique_mode`.** `L_x=L_y=1.0`, `topography_profile=williamson_tc5_cone` at its default centre, $\eta(x,y,0)=H_0+\eta_0\sin\left(2\pi(x/L_x+y/L_y)\right)$, $h=\eta-z_b$, $hu=hv=0$. Observed: the total mass, the state `h`, `hu`, `hv` and the two total momenta at $t=0.1$ and at $t_{end}$, the minimum depth over the run.

## Comparisons
These hold for the solution of `physics.md`, and so for a method that converges to it. A method realises each it can with its own cases and states the tolerance a discretization of its kind owes.

1. **Mass.** The total mass is constant in every experiment. A conservative method keeps it to round-off.
2. **Momentum on a flat bottom.** The two total momenta are constant in `flat_linear_wave_x`.
3. **Lake at rest.** In `cone_lake_at_rest` the free surface stays at $H_0$ and the velocity at zero over the whole run. A method that is well-balanced keeps them to round-off; a method judges them on the states it captures.
4. **Linear solution.** In `flat_linear_wave_x` the state at $t_{end}$ approaches the linear solution as the resolution and the time step decrease together, at the order of the method, down to the departure of the nonlinear solution from the linear one: the linear solution leaves a residual of order $\eta_0^2$ in the equations, so a method refined far enough, or of a high enough order, stops approaching it.
5. **Convergence over the cone.** In `cone_linear_wave_x` the state at $t_{end}$ converges as the resolution and the time step decrease together; the free surface is compared rather than the depth, because the depth carries the topography each grid samples.
6. **Topographic response.** In `cone_linear_wave_x` the initial `hv` is zero and the wave is uniform in `y`, so on a flat bottom `hv` would stay zero: the `hv` at $t_{end}$ is the momentum the cone gives the flow, non-zero and of a size that converges with the resolution. In `cone_oblique_mode` the initial momentum is zero, and the total momenta at $t_{end}$ are the time integral of the topographic source over the run.
7. **Symmetry.** The equivariances of `physics.md` §Equations and assumptions hold for the solution of every experiment: the solution of the transformed experiment is the transformed solution. A method whose discrete operations treat the two axes, the two sides of an interface and every cell by one rule keeps them to round-off.
8. **Methods agree in the limit.** Two methods of this revision run on one experiment approach one solution as each is refined; at a fixed resolution their states differ by the difference of their discretization errors, and no comparison of this profile asks them to agree there.

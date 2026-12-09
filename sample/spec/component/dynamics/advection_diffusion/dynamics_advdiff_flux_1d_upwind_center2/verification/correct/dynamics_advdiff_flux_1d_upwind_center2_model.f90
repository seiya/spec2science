module dynamics_advdiff_flux_1d_upwind_center2_model
  use, intrinsic :: iso_fortran_env, only: real64
  implicit none
  private

  integer, parameter :: dp = real64
  public :: dp
  public :: dynamics_advdiff_flux_1d_upwind_center2__compute_flux

contains

  subroutine dynamics_advdiff_flux_1d_upwind_center2__compute_flux(nx, ng, u, a, nu, dx, dt, flux_adv, flux_dif, guard_pass)
    implicit none
    integer, intent(in) :: nx, ng
    real(dp), intent(in) :: u(nx + 2*ng)
    real(dp), intent(in) :: a, nu, dx, dt
    real(dp), intent(out) :: flux_adv(nx + 1), flux_dif(nx + 1)
    logical, intent(out) :: guard_pass
    integer :: face, left_cell, upwind_offset

    guard_pass = .not. (a == 0.0_dp .or. dx <= 0.0_dp .or. dt <= 0.0_dp .or. nx < 2 .or. ng < 1)
    if (.not. guard_pass) return

    upwind_offset = merge(1, 0, a < 0.0_dp)
    !$omp parallel do default(none) schedule(static) private(face, left_cell) &
    !$omp& shared(nx, ng, u, a, nu, dx, upwind_offset, flux_adv, flux_dif)
    do face = 1, nx + 1
      ! At face 1 the left cell is u_{-1}, stored at position ng.
      left_cell = ng + (face - 1)
      flux_adv(face) = a * u(left_cell + upwind_offset)
      flux_dif(face) = -nu * ((u(left_cell + 1) - u(left_cell)) / dx)
    end do
    !$omp end parallel do
  end subroutine dynamics_advdiff_flux_1d_upwind_center2__compute_flux

end module dynamics_advdiff_flux_1d_upwind_center2_model

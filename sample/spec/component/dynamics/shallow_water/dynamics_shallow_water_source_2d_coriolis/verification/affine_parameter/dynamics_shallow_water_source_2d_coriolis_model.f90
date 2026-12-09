module dynamics_shallow_water_source_2d_coriolis_model
  use, intrinsic :: iso_fortran_env, only: real64
  implicit none
  private

  integer, parameter :: dp = real64
  public :: dp
  public :: dynamics_shallow_water_source_2d_coriolis__apply

contains

  subroutine dynamics_shallow_water_source_2d_coriolis__apply(ncomp, nx, ny, f, U, S, guard_pass)
    implicit none
    integer, intent(in) :: ncomp, nx, ny
    real(dp), intent(in) :: f(nx, ny)
    real(dp), intent(in) :: U(ncomp, nx, ny)
    real(dp), intent(out) :: S(ncomp, nx, ny)
    logical, intent(out) :: guard_pass
    integer :: i, j
    real(dp) :: local_f

    guard_pass = ncomp == 3 .and. nx >= 1 .and. ny >= 1
    if (.not. guard_pass) return

    !$omp parallel do collapse(2) schedule(static) private(local_f)
    do j = 1, ny
      do i = 1, nx
        S(1, i, j) = 0.0_dp
        local_f = (f(i, 1) - f(1, 1)) + f(1, j)
        S(2, i, j) = local_f * U(3, i, j)
        S(3, i, j) = -local_f * U(2, i, j)
      end do
    end do
    !$omp end parallel do
  end subroutine dynamics_shallow_water_source_2d_coriolis__apply

end module dynamics_shallow_water_source_2d_coriolis_model

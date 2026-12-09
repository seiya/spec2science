! The private suite's runner for harness_fortran_cpu (issue #788 §2): every scoring of this
! node builds it in place of the bundle's own runner (tools/private_suite.py, `drivers`). It
! reads each private case through the harness's case reader and writes back what it read, and
! a history and a series, through the capture operations, so the host judges the harness's
! reading and writing on values the public cases do not hold, under the variable names and
! shapes the node's IR declares. A case file the reader refuses is recorded
! (`read_refused = 1`) and the case's values are written as zeros, so the case is judged
! rather than stopping the run.
program harness_fortran_cpu_private_driver
  use, intrinsic :: iso_fortran_env, only: real64
  use harness_fortran_cpu_model, only: harness_fortran_cpu__h_var, &
    harness_fortran_cpu__parse_cases, harness_fortran_cpu__capture_open, &
    harness_fortran_cpu__capture_commit, harness_fortran_cpu__capture_close, &
    harness_fortran_cpu__capture_real, harness_fortran_cpu__capture_array_r1, &
    harness_fortran_cpu__capture_array_r2, harness_fortran_cpu__capture_array_r3, &
    harness_fortran_cpu__capture_array_r4, harness_fortran_cpu__write_perf, &
    harness_fortran_cpu__read_case, harness_fortran_cpu__get_real, harness_fortran_cpu__get_int, &
    harness_fortran_cpu__get_bool, harness_fortran_cpu__get_array_r1, &
    harness_fortran_cpu__get_array_r2, harness_fortran_cpu__get_array_r3, &
    harness_fortran_cpu__get_array_r4
  implicit none

  ! The model may keep `dp` and `case_id_len` private (controlled_spec.md §3: their values are
  ! the contract, not their accessibility), so the driver declares its own matching values.
  integer, parameter :: dp = real64
  integer, parameter :: case_id_len = 64

  character(len=*), parameter :: input = 'inputs.initial.'
  character(len=1), parameter :: no_series(0) = [character(len=1) ::]
  character(len=13), parameter :: series_names(2) = [character(len=13) :: 'g_a', 'g_series_long']
  character(len=:), allocatable :: tokens(:)
  character(len=case_id_len), allocatable :: case_ids(:)
  integer :: argc, width, length, status, ncases, i
  logical :: ok

  argc = command_argument_count()
  width = 1
  do i = 1, argc
    call get_command_argument(i, length=length, status=status)
    if (status /= 0) error stop 'Cannot measure command argument'
    width = max(width, length)
  end do
  allocate(character(len=width) :: tokens(argc))
  allocate(case_ids(argc))
  do i = 1, argc
    call get_command_argument(i, value=tokens(i), status=status)
    if (status /= 0) error stop 'Cannot retrieve command argument'
  end do
  call harness_fortran_cpu__parse_cases(tokens, argc, case_ids, ncases, ok)
  if (.not. ok) error stop 'Expected --cases followed by a spec path and case ids'

  do i = 1, ncases
    select case (trim(case_ids(i)))
    case ('pv_extreme_reals')
      call extreme_reals(case_ids(i))
    case ('pv_large_store')
      call shapes(case_ids(i))
    case ('pv_shapes')
      call shapes(case_ids(i))
    case ('pv_history_steps')
      call history_steps(case_ids(i))
    case default
      error stop 'The private driver has no such case'
    end select
  end do
  call harness_fortran_cpu__write_perf(case_ids(1), 'cpu', ncases, ncases, 1.0_dp, 1, 0)

contains

  subroutine describe(var, name, extents, history_capacity)
    type(harness_fortran_cpu__h_var), intent(out) :: var
    character(len=*), intent(in) :: name
    integer, intent(in) :: extents(:)
    integer, intent(in), optional :: history_capacity

    var%name = name
    var%rank = size(extents)
    var%shape = 0
    var%shape(:size(extents)) = extents
    var%history_capacity = 0
    if (present(history_capacity)) var%history_capacity = history_capacity
    var%restart = .false.
  end subroutine describe

  subroutine commit_final(step, t)
    integer, intent(in) :: step
    real(dp), intent(in) :: t

    call harness_fortran_cpu__capture_commit('final', step, t)
    call harness_fortran_cpu__capture_close()
  end subroutine commit_final

  ! Reads six reals whose exponents need three digits, or that are subnormal, and writes them
  ! back.
  subroutine extreme_reals(case_id)
    character(len=*), intent(in) :: case_id
    type(harness_fortran_cpu__h_var) :: vars(3)
    real(dp), allocatable :: r1(:), x(:)
    logical :: accepted

    call harness_fortran_cpu__read_case(trim(case_id), accepted)
    if (accepted) then
      call harness_fortran_cpu__get_array_r1(input // 'rc_r1', r1)
      call harness_fortran_cpu__get_array_r1(input // 'x_out', x)
    else
      allocate(r1(3), x(3), source=0.0_dp)
    end if
    call describe(vars(1), 'rc_r1', [3])
    call describe(vars(2), 'x_out', [3])
    call describe(vars(3), 'read_refused', [integer ::])
    call harness_fortran_cpu__capture_open(case_id, vars, 0, no_series, 0)
    call harness_fortran_cpu__capture_array_r1('final', 'rc_r1', r1)
    call harness_fortran_cpu__capture_array_r1('final', 'x_out', x)
    call harness_fortran_cpu__capture_real('final', 'read_refused', merge(0.0_dp, 1.0_dp, accepted))
    call commit_final(1, 0.0_dp)
  end subroutine extreme_reals

  ! Reads arrays of every rank, none of them square, and three scalars — an integer spelled as
  ! a real's input, the least default integer but one, a boolean — and writes them back.
  subroutine shapes(case_id)
    character(len=*), intent(in) :: case_id
    type(harness_fortran_cpu__h_var) :: vars(9)
    real(dp), allocatable :: r2(:,:), r3(:,:,:), r4(:,:,:,:), g3(:,:,:), g4(:,:,:,:)
    real(dp) :: x, k, b
    logical :: accepted

    call harness_fortran_cpu__read_case(trim(case_id), accepted)
    if (accepted) then
      call harness_fortran_cpu__get_array_r2(input // 'rc_r2', r2)
      call harness_fortran_cpu__get_array_r3(input // 'rc_r3', r3)
      call harness_fortran_cpu__get_array_r4(input // 'rc_r4', r4)
      call harness_fortran_cpu__get_array_r3(input // 'g_r3', g3)
      call harness_fortran_cpu__get_array_r4(input // 'g_r4', g4)
      x = harness_fortran_cpu__get_real(input // 'rc_real')
      k = real(harness_fortran_cpu__get_int(input // 'rc_int'), dp)
      b = merge(1.0_dp, 0.0_dp, harness_fortran_cpu__get_bool(input // 'rc_true'))
    else
      allocate(r2(2,3), r3(2,2,3), r4(2,2,2,3), g3(2,3,4), g4(2,3,4,5), source=0.0_dp)
      x = 0.0_dp
      k = 0.0_dp
      b = 0.0_dp
    end if
    call describe(vars(1), 'rc_r2', [2,3])
    call describe(vars(2), 'rc_r3', [2,2,3])
    call describe(vars(3), 'rc_r4', [2,2,2,3])
    call describe(vars(4), 'g_r3', [2,3,4])
    call describe(vars(5), 'g_r4', [2,3,4,5])
    call describe(vars(6), 'rc_real', [integer ::])
    call describe(vars(7), 'rc_int', [integer ::])
    call describe(vars(8), 'rc_true', [integer ::])
    call describe(vars(9), 'read_refused', [integer ::])
    call harness_fortran_cpu__capture_open(case_id, vars, 0, no_series, 0)
    call harness_fortran_cpu__capture_array_r2('final', 'rc_r2', r2)
    call harness_fortran_cpu__capture_array_r3('final', 'rc_r3', r3)
    call harness_fortran_cpu__capture_array_r4('final', 'rc_r4', r4)
    call harness_fortran_cpu__capture_array_r3('final', 'g_r3', g3)
    call harness_fortran_cpu__capture_array_r4('final', 'g_r4', g4)
    call harness_fortran_cpu__capture_real('final', 'rc_real', x)
    call harness_fortran_cpu__capture_real('final', 'rc_int', k)
    call harness_fortran_cpu__capture_real('final', 'rc_true', b)
    call harness_fortran_cpu__capture_real('final', 'read_refused', merge(0.0_dp, 1.0_dp, accepted))
    call commit_final(1, 0.0_dp)
  end subroutine shapes

  ! Steps `g_s` from its input by `g_dt`'s companion increment for `g_n` steps, writing it to
  ! the history every `g_every_a` steps and the series every step: the step numbers pass 9.
  subroutine history_steps(case_id)
    character(len=*), intent(in) :: case_id
    type(harness_fortran_cpu__h_var) :: vars(2)
    real(dp) :: s, ds, dt
    integer :: n, every, step
    logical :: accepted

    call harness_fortran_cpu__read_case(trim(case_id), accepted)
    if (accepted) then
      n = harness_fortran_cpu__get_int(input // 'g_n')
      every = harness_fortran_cpu__get_int(input // 'g_every_a')
      s = harness_fortran_cpu__get_real(input // 'g_s')
      ds = harness_fortran_cpu__get_real(input // 'g_ds')
      dt = harness_fortran_cpu__get_real(input // 'g_dt')
    else
      n = 1
      every = 1
      s = 0.0_dp
      ds = 0.0_dp
      dt = 0.0_dp
    end if
    call describe(vars(1), 'g_s', [integer ::], n / every)
    call describe(vars(2), 'read_refused', [integer ::])
    call harness_fortran_cpu__capture_open(case_id, vars, 0, series_names, n)
    do step = 1, n
      s = s + ds
      call harness_fortran_cpu__capture_real('series', 'g_a', s)
      call harness_fortran_cpu__capture_real('series', 'g_series_long', -s)
      call harness_fortran_cpu__capture_commit('series', step, dt * step)
      if (mod(step, every) == 0) then
        call harness_fortran_cpu__capture_real('history', 'g_s', s)
        call harness_fortran_cpu__capture_commit('history', step, dt * step)
      end if
    end do
    call harness_fortran_cpu__capture_real('final', 'g_s', s)
    call harness_fortran_cpu__capture_real('final', 'read_refused', merge(0.0_dp, 1.0_dp, accepted))
    call commit_final(n, dt * n)
  end subroutine history_steps
end program harness_fortran_cpu_private_driver

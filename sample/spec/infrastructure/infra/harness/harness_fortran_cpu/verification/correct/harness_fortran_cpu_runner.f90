program harness_fortran_cpu_runner
  use, intrinsic :: iso_fortran_env, only: int64
  use, intrinsic :: ieee_arithmetic, only: ieee_value, ieee_quiet_nan, ieee_positive_inf, ieee_negative_inf, ieee_copy_sign
  use harness_fortran_cpu_model, only: dp, case_id_len, harness_fortran_cpu__h_var, &
    harness_fortran_cpu__parse_cases, harness_fortran_cpu__real_token, &
    harness_fortran_cpu__capture_open, harness_fortran_cpu__capture_commit, harness_fortran_cpu__capture_close, &
    harness_fortran_cpu__capture_real, harness_fortran_cpu__capture_array_r1, harness_fortran_cpu__capture_array_r2, &
    harness_fortran_cpu__capture_array_r3, harness_fortran_cpu__capture_array_r4, &
    harness_fortran_cpu__write_perf, harness_fortran_cpu__read_case, harness_fortran_cpu__get_real, &
    harness_fortran_cpu__get_int, harness_fortran_cpu__get_bool, harness_fortran_cpu__get_array_r1, &
    harness_fortran_cpu__get_array_r2, harness_fortran_cpu__get_array_r3, harness_fortran_cpu__get_array_r4
  implicit none

  character(len=*), parameter :: input = 'inputs.initial.'
  character(len=13), parameter :: series_names(*) = [character(len=13) :: 'g_a', 'g_series_long']
  character(len=*), parameter :: perf_case = 'l0_perf_derived_pass'

  type :: snapshot
    real(dp) :: x_out(3) = 0.0_dp
    real(dp) :: a1(2) = 0.0_dp
    real(dp) :: a2(2,2) = 0.0_dp
    real(dp) :: a3(2,2,2) = 0.0_dp
    real(dp) :: a4(2,2,2,2) = 0.0_dp
    real(dp) :: case_index = 0.0_dp
    real(dp) :: throughput_cells_per_sec = 0.0_dp
    real(dp) :: cells_updated = 0.0_dp
    real(dp) :: walltime_sec = 0.0_dp
    real(dp) :: nonfinite_match = 0.0_dp
    real(dp) :: rc_real = 0.0_dp
    real(dp) :: rc_whole = 0.0_dp
    real(dp) :: rc_int = 0.0_dp
    real(dp) :: rc_true = 0.0_dp
    real(dp) :: rc_false = 0.0_dp
    real(dp) :: rc_empty_read = 0.0_dp
    real(dp) :: rc_e2 = 0.0_dp
    real(dp) :: rc_e3 = 0.0_dp
    real(dp) :: rc_e4 = 0.0_dp
    real(dp) :: read_refused = 0.0_dp
    real(dp) :: guard_fired = 0.0_dp
    real(dp) :: rc_r1(3) = 0.0_dp
    real(dp) :: rc_r2(2,3) = 0.0_dp
    real(dp) :: rc_r3(2,2,3) = 0.0_dp
    real(dp) :: rc_r4(2,2,2,3) = 0.0_dp
    real(dp) :: g_s = 0.0_dp
    real(dp) :: g_r1(3) = 0.0_dp
    real(dp) :: g_r2(2,3) = 0.0_dp
    real(dp) :: g_r3(2,3,4) = 0.0_dp
    real(dp) :: g_r4(2,3,4,5) = 0.0_dp
    real(dp) :: g_never(2) = 0.0_dp
    real(dp) :: g_z1(0) = 0.0_dp
    real(dp) :: g_z2(3,0) = 0.0_dp
    real(dp) :: big(512,512) = 0.0_dp
  end type snapshot

  character(len=:), allocatable :: tokens(:)
  character(len=case_id_len), allocatable :: case_ids(:)
  type(snapshot) :: state
  integer :: argc, width, length, status, ncases, i
  integer(int64) :: started, finished, rate
  real(dp) :: elapsed
  logical :: ok

  argc = command_argument_count()
  width = 0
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

  call system_clock(started, rate)
  do i = 1, ncases
    select case (case_ids(i))
    case (perf_case)
      ! Its evidence depends on the run-wide measurement.
    case ('l0_capture_groups_pass')
      call run_group_case(case_ids(i), state)
    case default
      call run_case(case_ids(i), i, state)
      call write_final(case_ids(i), state)
    end select
  end do
  call system_clock(finished)
  elapsed = 0.0_dp
  if (rate > 0) elapsed = real(finished-started,dp)/real(rate,dp)
  if (elapsed <= 0.0_dp) elapsed = 1.0e-9_dp
  call harness_fortran_cpu__write_perf(case_ids(1), 'cpu', ncases, ncases, elapsed, 1, 0)
  do i = 1, ncases
    if (case_ids(i) == perf_case) then
      call load_perf(state)
      call write_final(case_ids(i), state)
    end if
  end do

contains

  subroutine run_case(case_id, ordinal, values)
    character(len=*), intent(in) :: case_id
    integer, intent(in) :: ordinal
    type(snapshot), intent(out) :: values
    character(len=1) :: empty_tokens(0)
    character(len=case_id_len) :: empty_ids(0)
    integer :: count, j, k
    logical :: accepted

    select case (case_id)
    case ('l0_numeric_roundtrip_pass')
      values%x_out = [-1.5_dp, 1.0e-30_dp, 1.0e30_dp]
    case ('l0_array_emit_pass')
      values%a1 = [1.0_dp, 2.0_dp]
      values%a2 = reshape([(real(j,dp),j=1,4)], [2,2], order=[2,1])
      values%a3 = reshape([(real(j,dp),j=1,8)], [2,2,2], order=[3,2,1])
      values%a4 = reshape([(real(j,dp),j=1,16)], [2,2,2,2], order=[4,3,2,1])
    case ('l0_case_fanout_pass')
      values%case_index = real(ordinal,dp)
    case ('l0_nonfinite_token_pass')
      values%nonfinite_match = check_nonfinite_tokens()
    case ('l0_missing_cases_xfail')
      call harness_fortran_cpu__parse_cases(empty_tokens, size(empty_tokens), empty_ids, count, accepted)
      values%guard_fired = merge(0.0_dp, 1.0_dp, accepted)
    case ('l0_read_case_roundtrip_pass', 'l0_read_case_second_pass')
      call harness_fortran_cpu__read_case(case_id, accepted)
      call read_sentinels(values, case_id == 'l0_read_case_roundtrip_pass')
    case ('l0_missing_case_file_xfail')
      call harness_fortran_cpu__read_case('l0_no_such_case_file', accepted)
      values%read_refused = merge(0.0_dp, 1.0_dp, accepted)
    case ('l0_capture_large_pass')
      do j = 1, size(values%big,2)
        do k = 1, size(values%big,1)
          values%big(k,j) = real(k,dp) + 0.5_dp*real(j,dp)
        end do
      end do
    end select
  end subroutine run_case

  real(dp) function check_nonfinite_tokens() result(matched)
    real(dp) :: nan
    character(len=:), allocatable :: positive_nan, negative_nan, positive_inf, negative_inf

    nan = ieee_value(0.0_dp, ieee_quiet_nan)
    positive_nan = harness_fortran_cpu__real_token(ieee_copy_sign(nan, 1.0_dp))
    negative_nan = harness_fortran_cpu__real_token(ieee_copy_sign(nan, -1.0_dp))
    positive_inf = harness_fortran_cpu__real_token(ieee_value(0.0_dp, ieee_positive_inf))
    negative_inf = harness_fortran_cpu__real_token(ieee_value(0.0_dp, ieee_negative_inf))
    matched = merge(1.0_dp, 0.0_dp, positive_nan == 'NaN' .and. negative_nan == 'NaN' .and. &
                                   positive_inf == 'Infinity' .and. negative_inf == '-Infinity')
  end function check_nonfinite_tokens

  subroutine read_sentinels(values, full)
    type(snapshot), intent(inout) :: values
    logical, intent(in) :: full
    real(dp), allocatable :: a1(:), a2(:,:), a3(:,:,:), a4(:,:,:,:)
    logical :: empty

    values%rc_real = harness_fortran_cpu__get_real(input // 'rc_real')
    call harness_fortran_cpu__get_array_r1(input // 'rc_r1', a1)
    values%rc_r1 = a1
    if (.not. full) return
    values%rc_whole = harness_fortran_cpu__get_real(input // 'rc_whole')
    values%rc_int = real(harness_fortran_cpu__get_int(input // 'rc_int'),dp)
    values%rc_true = merge(1.0_dp, 0.0_dp, harness_fortran_cpu__get_bool(input // 'rc_true'))
    values%rc_false = merge(0.0_dp, 1.0_dp, harness_fortran_cpu__get_bool(input // 'rc_false'))
    call harness_fortran_cpu__get_array_r1(input // 'rc_empty', a1)
    call harness_fortran_cpu__get_array_r3(input // 'rc_empty', a3)
    empty = size(a1) == 0 .and. size(a3) == 0
    call harness_fortran_cpu__get_array_r2(input // 'rc_empty2', a2)
    call harness_fortran_cpu__get_array_r3(input // 'rc_empty2', a3)
    values%rc_empty_read = merge(1.0_dp, 0.0_dp, empty .and. size(a2) == 0 .and. size(a3) == 0)
    call harness_fortran_cpu__get_array_r2(input // 'rc_r2', a2)
    call harness_fortran_cpu__get_array_r3(input // 'rc_r3', a3)
    call harness_fortran_cpu__get_array_r4(input // 'rc_r4', a4)
    values%rc_r2 = a2
    values%rc_r3 = a3
    values%rc_r4 = a4
    values%rc_e2 = a2(1,2)
    values%rc_e3 = a3(1,1,2)
    values%rc_e4 = a4(1,1,1,2)
  end subroutine read_sentinels

  subroutine run_group_case(case_id, values)
    character(len=*), intent(in) :: case_id
    type(snapshot), intent(out) :: values
    type(harness_fortran_cpu__h_var), allocatable :: vars(:)
    real(dp), allocatable :: a1(:), a2(:,:), a3(:,:,:), a4(:,:,:,:)
    real(dp) :: dt, t
    integer :: n, every_a, every_b, every_p, step
    logical :: accepted, history_a, history_b

    call harness_fortran_cpu__read_case(case_id, accepted)
    n = harness_fortran_cpu__get_int(input // 'g_n')
    every_a = harness_fortran_cpu__get_int(input // 'g_every_a')
    every_b = harness_fortran_cpu__get_int(input // 'g_every_b')
    every_p = harness_fortran_cpu__get_int(input // 'g_every_p')
    dt = harness_fortran_cpu__get_real(input // 'g_dt')
    values%g_s = harness_fortran_cpu__get_real(input // 'g_s')
    call harness_fortran_cpu__get_array_r1(input // 'g_r1', a1)
    call harness_fortran_cpu__get_array_r2(input // 'g_r2', a2)
    call harness_fortran_cpu__get_array_r3(input // 'g_r3', a3)
    call harness_fortran_cpu__get_array_r4(input // 'g_r4', a4)
    values%g_r1 = a1
    values%g_r2 = a2
    values%g_r3 = a3
    values%g_r4 = a4

    call describe_variables(vars, n/every_a, n/every_b, .true.)
    call harness_fortran_cpu__capture_open(case_id, vars, n/every_p, series_names, n)
    call put_snapshot('initial', values, 0)
    call harness_fortran_cpu__capture_commit('initial', 0, 0.0_dp)
    do step = 1, n
      t = dt*step
      call harness_fortran_cpu__capture_real('series', series_names(1), values%g_s + step)
      call harness_fortran_cpu__capture_real('series', 'g_series_long', values%g_r1(1) - step)
      call harness_fortran_cpu__capture_commit('series', step, t)
      history_a = mod(step,every_a) == 0
      history_b = mod(step,every_b) == 0
      if (history_a .or. history_b) then
        call put_group_values('history', values, step, history_a, history_b)
        call harness_fortran_cpu__capture_commit('history', step, t)
      end if
      if (mod(step,every_p) == 0) then
        call put_group_values('restart_point', values, step, .true., .true.)
        call harness_fortran_cpu__capture_commit('restart_point', step, t)
      end if
    end do
    call put_snapshot('final', values, n)
    call harness_fortran_cpu__capture_commit('final', n, dt*n)
    call harness_fortran_cpu__capture_close()
  end subroutine run_group_case

  subroutine write_final(case_id, values)
    character(len=*), intent(in) :: case_id
    type(snapshot), intent(in) :: values
    type(harness_fortran_cpu__h_var), allocatable :: vars(:)

    call describe_variables(vars, 0, 0, .false.)
    call harness_fortran_cpu__capture_open(case_id, vars, 0, series_names, 0)
    call put_snapshot('final', values, 0)
    call harness_fortran_cpu__capture_commit('final', 1, 0.0_dp)
    call harness_fortran_cpu__capture_close()
  end subroutine write_final

  subroutine put_group_values(group, values, step, emit_a, emit_b)
    character(len=*), intent(in) :: group
    type(snapshot), intent(in) :: values
    integer, intent(in) :: step
    logical, intent(in) :: emit_a, emit_b

    if (emit_a) then
      call harness_fortran_cpu__capture_real(group, 'g_s', values%g_s + step)
      call harness_fortran_cpu__capture_array_r1(group, 'g_r1', values%g_r1 + step)
      call harness_fortran_cpu__capture_array_r2(group, 'g_r2', values%g_r2 + step)
      call harness_fortran_cpu__capture_array_r1(group, 'g_z1', values%g_z1)
    end if
    if (emit_b) then
      call harness_fortran_cpu__capture_array_r3(group, 'g_r3', values%g_r3 + step)
      call harness_fortran_cpu__capture_array_r4(group, 'g_r4', values%g_r4 + step)
      call harness_fortran_cpu__capture_array_r2(group, 'g_z2', values%g_z2)
    end if
  end subroutine put_group_values

  subroutine put_snapshot(group, values, step)
    character(len=*), intent(in) :: group
    type(snapshot), intent(in) :: values
    integer, intent(in) :: step

    call harness_fortran_cpu__capture_array_r1(group, 'x_out', values%x_out)
    call harness_fortran_cpu__capture_array_r1(group, 'a1', values%a1)
    call harness_fortran_cpu__capture_array_r2(group, 'a2', values%a2)
    call harness_fortran_cpu__capture_array_r3(group, 'a3', values%a3)
    call harness_fortran_cpu__capture_array_r4(group, 'a4', values%a4)
    call harness_fortran_cpu__capture_real(group, 'case_index', values%case_index)
    call harness_fortran_cpu__capture_real(group, 'throughput_cells_per_sec', values%throughput_cells_per_sec)
    call harness_fortran_cpu__capture_real(group, 'cells_updated', values%cells_updated)
    call harness_fortran_cpu__capture_real(group, 'walltime_sec', values%walltime_sec)
    call harness_fortran_cpu__capture_real(group, 'nonfinite_match', values%nonfinite_match)
    call harness_fortran_cpu__capture_real(group, 'rc_real', values%rc_real)
    call harness_fortran_cpu__capture_real(group, 'rc_whole', values%rc_whole)
    call harness_fortran_cpu__capture_real(group, 'rc_int', values%rc_int)
    call harness_fortran_cpu__capture_real(group, 'rc_true', values%rc_true)
    call harness_fortran_cpu__capture_real(group, 'rc_false', values%rc_false)
    call harness_fortran_cpu__capture_real(group, 'rc_empty_read', values%rc_empty_read)
    call harness_fortran_cpu__capture_real(group, 'rc_e2', values%rc_e2)
    call harness_fortran_cpu__capture_real(group, 'rc_e3', values%rc_e3)
    call harness_fortran_cpu__capture_real(group, 'rc_e4', values%rc_e4)
    call harness_fortran_cpu__capture_real(group, 'read_refused', values%read_refused)
    call harness_fortran_cpu__capture_real(group, 'guard_fired', values%guard_fired)
    call harness_fortran_cpu__capture_array_r1(group, 'rc_r1', values%rc_r1)
    call harness_fortran_cpu__capture_array_r2(group, 'rc_r2', values%rc_r2)
    call harness_fortran_cpu__capture_array_r3(group, 'rc_r3', values%rc_r3)
    call harness_fortran_cpu__capture_array_r4(group, 'rc_r4', values%rc_r4)
    call harness_fortran_cpu__capture_array_r1(group, 'g_never', values%g_never)
    call harness_fortran_cpu__capture_array_r2(group, 'big', values%big)
    call put_group_values(group, values, step, .true., .true.)
  end subroutine put_snapshot

  subroutine describe_variables(vars, capacity_a, capacity_b, restart_groups)
    type(harness_fortran_cpu__h_var), allocatable, intent(out) :: vars(:)
    integer, intent(in) :: capacity_a, capacity_b
    logical, intent(in) :: restart_groups

    allocate(vars(34))
    call describe(vars(1), 'x_out', [3])
    call describe(vars(2), 'a1', [2])
    call describe(vars(3), 'a2', [2,2])
    call describe(vars(4), 'a3', [2,2,2])
    call describe(vars(5), 'a4', [2,2,2,2])
    call describe(vars(6), 'case_index', [integer ::])
    call describe(vars(7), 'throughput_cells_per_sec', [integer ::])
    call describe(vars(8), 'cells_updated', [integer ::])
    call describe(vars(9), 'walltime_sec', [integer ::])
    call describe(vars(10), 'nonfinite_match', [integer ::])
    call describe(vars(11), 'rc_real', [integer ::])
    call describe(vars(12), 'rc_whole', [integer ::])
    call describe(vars(13), 'rc_int', [integer ::])
    call describe(vars(14), 'rc_true', [integer ::])
    call describe(vars(15), 'rc_false', [integer ::])
    call describe(vars(16), 'rc_empty_read', [integer ::])
    call describe(vars(17), 'rc_e2', [integer ::])
    call describe(vars(18), 'rc_e3', [integer ::])
    call describe(vars(19), 'rc_e4', [integer ::])
    call describe(vars(20), 'read_refused', [integer ::])
    call describe(vars(21), 'guard_fired', [integer ::])
    call describe(vars(22), 'rc_r1', [3])
    call describe(vars(23), 'rc_r2', [2,3])
    call describe(vars(24), 'rc_r3', [2,2,3])
    call describe(vars(25), 'rc_r4', [2,2,2,3])
    call describe(vars(26), 'g_s', [integer ::], capacity_a, restart_groups)
    call describe(vars(27), 'g_r1', [3], capacity_a, restart_groups)
    call describe(vars(28), 'g_r2', [2,3], capacity_a, restart_groups)
    call describe(vars(29), 'g_r3', [2,3,4], capacity_b, restart_groups)
    call describe(vars(30), 'g_r4', [2,3,4,5], capacity_b, restart_groups)
    call describe(vars(31), 'g_never', [2])
    call describe(vars(32), 'g_z1', [0], capacity_a, restart_groups)
    call describe(vars(33), 'g_z2', [3,0], capacity_b, restart_groups)
    call describe(vars(34), 'big', [512,512])
  end subroutine describe_variables

  subroutine describe(var, name, extents, history_capacity, restart)
    type(harness_fortran_cpu__h_var), intent(out) :: var
    character(len=*), intent(in) :: name
    integer, intent(in) :: extents(:)
    integer, optional, intent(in) :: history_capacity
    logical, optional, intent(in) :: restart

    var%name = name
    var%rank = size(extents)
    var%shape = 0
    var%shape(:size(extents)) = extents
    var%history_capacity = 0
    var%restart = .false.
    if (present(history_capacity)) var%history_capacity = history_capacity
    if (present(restart)) var%restart = restart
  end subroutine describe

  subroutine load_perf(values)
    type(snapshot), intent(out) :: values
    character(len=:), allocatable :: document
    integer :: unit, length

    open(newunit=unit, file='perf.json', status='old', access='stream', form='unformatted', action='read')
    inquire(unit=unit, size=length)
    allocate(character(len=length) :: document)
    read(unit) document
    close(unit)
    values%throughput_cells_per_sec = perf_number(document, 'throughput_cells_per_sec')
    values%cells_updated = perf_number(document, 'cells_updated')
    values%walltime_sec = perf_number(document, 'walltime_sec')
  end subroutine load_perf

  real(dp) function perf_number(document, name) result(value)
    character(len=*), intent(in) :: document, name
    character(len=:), allocatable :: field
    integer :: first, last

    field = '"' // name // '":'
    first = index(document, field) + len(field)
    last = first + index(document(first:), ',') - 2
    read(document(first:last), *, round='nearest', decimal='point') value
  end function perf_number
end program harness_fortran_cpu_runner

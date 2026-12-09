module harness_fortran_cpu_model
  use, intrinsic :: iso_fortran_env, only: real64, int64
  use, intrinsic :: ieee_arithmetic, only: ieee_is_nan, ieee_is_finite
!$ use omp_lib, only: omp_get_max_threads
  implicit none
  private

  integer, parameter, public :: dp = real64
  integer, parameter, public :: case_id_len = 64
  public :: harness_fortran_cpu__h_var
  public :: harness_fortran_cpu__parse_cases, harness_fortran_cpu__real_token
  public :: harness_fortran_cpu__capture_open, harness_fortran_cpu__capture_real
  public :: harness_fortran_cpu__capture_array_r1, harness_fortran_cpu__capture_array_r2
  public :: harness_fortran_cpu__capture_array_r3, harness_fortran_cpu__capture_array_r4
  public :: harness_fortran_cpu__capture_commit, harness_fortran_cpu__capture_close
  public :: harness_fortran_cpu__write_perf, harness_fortran_cpu__read_case
  public :: harness_fortran_cpu__get_real, harness_fortran_cpu__get_int, harness_fortran_cpu__get_bool
  public :: harness_fortran_cpu__get_array_r1, harness_fortran_cpu__get_array_r2
  public :: harness_fortran_cpu__get_array_r3, harness_fortran_cpu__get_array_r4

  type :: harness_fortran_cpu__h_var
    character(len=:), allocatable :: name
    integer :: rank, shape(4), history_capacity
    logical :: restart
  end type harness_fortran_cpu__h_var

  integer, parameter :: block_capacity = 16384

  type :: text_block
    character(len=block_capacity) :: data
    integer :: used = 0
    type(text_block), pointer :: next => null()
  end type text_block

  type :: text_buffer
    type(text_block), pointer :: first => null(), last => null()
  end type text_buffer

  integer, parameter :: final_group = 1, initial_group = 2, history_group = 3, restart_group = 4, series_group = 5
  character(len=*), parameter :: capture_root = 'raw/state_snapshots/'
  character(len=:), allocatable :: capture_id
  type(text_buffer) :: records(4)
  type(text_buffer), allocatable :: columns(:)
  character(len=:), allocatable :: column_names(:)
  real(dp), allocatable :: row_values(:)
  integer :: series_rows, series_chunk

  type :: number_shape
    integer :: rank = 0, extents(4) = 0
  end type number_shape

  type :: case_entry
    integer :: key_first, key_last, token_first, token_last, value_first
    type(number_shape) :: layout
  end type case_entry

  character(len=:), allocatable :: spec_path, case_text
  type(case_entry), allocatable :: entries(:)
  real(dp), allocatable :: case_values(:)
  integer :: entry_count = 0, value_count = 0
  logical :: case_loaded = .false.

contains

  subroutine harness_fortran_cpu__parse_cases(tokens, ntokens, case_ids, ncases, ok)
    character(len=*), intent(in) :: tokens(:)
    integer, intent(in) :: ntokens
    character(len=case_id_len), intent(out) :: case_ids(:)
    integer, intent(out) :: ncases
    logical, intent(out) :: ok
    integer :: first

    case_ids = ''
    ncases = 0
    ok = .false.
    if (ntokens < 3) return
    ! A selector needs room for both the spec path and the first case ID.
    do first = 1, ntokens - 2
      if (tokens(first) == '--cases') then
        ncases = ntokens - first - 1
        case_ids(1:ncases) = tokens(first+2:ntokens)
        spec_path = trim(tokens(first+1))
        ok = .true.
        return
      end if
    end do
  end subroutine harness_fortran_cpu__parse_cases

  function harness_fortran_cpu__real_token(x) result(s)
    real(dp), intent(in) :: x
    character(len=:), allocatable :: s
    character(len=24) :: buffer

    if (ieee_is_nan(x)) then
      s = 'NaN'
    else if (.not. ieee_is_finite(x)) then
      s = trim(merge('Infinity ', '-Infinity', x > 0.0_dp))
    else
      write(buffer, '(ES24.16E3)', round='nearest', decimal='point') x
      s = trim(adjustl(buffer))
    end if
  end function harness_fortran_cpu__real_token

  function int_token(i) result(s)
    integer, intent(in) :: i
    character(len=:), allocatable :: s
    character(len=32) :: buffer

    write(buffer, '(I0)') i
    s = trim(buffer)
  end function int_token

  function json_string(value) result(s)
    character(len=*), intent(in) :: value
    character(len=:), allocatable :: s
    character(len=6*len(value)+2) :: buffer
    character(len=*), parameter :: hex = '0123456789abcdef'
    character(len=1), parameter :: escape = achar(92)
    integer :: i, n, byte, high, low

    buffer(1:1) = '"'
    n = 1
    do i = 1, len(value)
      byte = iachar(value(i:i))
      select case (byte)
      case (34, 92)
        buffer(n+1:n+2) = escape // value(i:i)
        n = n + 2
      case (0:31)
        high = byte/16 + 1
        low = mod(byte,16) + 1
        buffer(n+1:n+6) = escape // 'u00' // hex(high:high) // hex(low:low)
        n = n + 6
      case default
        n = n + 1
        buffer(n:n) = value(i:i)
      end select
    end do
    buffer(n+1:n+1) = '"'
    s = buffer(:n+1)
  end function json_string

  subroutine append(buffer, text)
    type(text_buffer), intent(inout) :: buffer
    character(len=*), intent(in) :: text
    integer :: offset, count, used

    if (.not. associated(buffer%last)) then
      allocate(buffer%last)
      buffer%first => buffer%last
    end if

    ! Only touch the tail so a put never copies text from previous puts.
    offset = 1
    do while (offset <= len(text))
      if (buffer%last%used == block_capacity) then
        allocate(buffer%last%next)
        buffer%last => buffer%last%next
      end if
      used = buffer%last%used
      count = min(block_capacity-used, len(text)-offset+1)
      buffer%last%data(used+1:used+count) = text(offset:offset+count-1)
      buffer%last%used = used + count
      offset = offset + count
    end do
  end subroutine append

  subroutine drain_buffer(buffer, unit)
    type(text_buffer), intent(inout) :: buffer
    integer, optional, intent(in) :: unit
    type(text_block), pointer :: block

    nullify(buffer%last)
    do while (associated(buffer%first))
      block => buffer%first
      buffer%first => block%next
      if (present(unit)) write(unit, '(A)', advance='no') block%data(:block%used)
      deallocate(block)
    end do
  end subroutine drain_buffer

  subroutine harness_fortran_cpu__capture_open(case_id, vars, restart_point_capacity, series_names, series_capacity)
    character(len=*), intent(in) :: case_id
    type(harness_fortran_cpu__h_var), intent(in) :: vars(:)
    integer, intent(in) :: restart_point_capacity
    character(len=*), intent(in) :: series_names(:)
    integer, intent(in) :: series_capacity
    integer :: i

    associate (unused_vars => vars)
    end associate
    associate (unused_restart_point_capacity => restart_point_capacity)
    end associate
    associate (unused_series_capacity => series_capacity)
    end associate

    if (allocated(capture_id)) error stop 'Capture case already open'
    if (any(series_names == 'step') .or. any(series_names == 't')) error stop 'Reserved series name'
    capture_id = trim(case_id)
    allocate(character(len=len(series_names)) :: column_names(size(series_names)))
    column_names(:) = series_names
    allocate(columns(0:size(series_names)+1), row_values(size(series_names)))
    do i = 1, size(records)
      call append(records(i), '{')
    end do
    series_rows = 0
    series_chunk = 0
  end subroutine harness_fortran_cpu__capture_open

  integer function capture_group(group) result(id)
    character(len=*), intent(in) :: group

    if (.not. allocated(capture_id)) error stop 'No capture case open'
    select case (group)
    case ('final')
      id = final_group
    case ('initial')
      id = initial_group
    case ('history')
      id = history_group
    case ('restart_point')
      id = restart_group
    case ('series')
      id = series_group
    case default
      error stop 'Unknown capture group'
    end select
  end function capture_group

  subroutine start_field(buffer, name)
    type(text_buffer), intent(inout) :: buffer
    character(len=*), intent(in) :: name

    if (buffer%first%used > 1) call append(buffer, ',')
    call append(buffer, json_string(trim(name)) // ':')
  end subroutine start_field

  subroutine harness_fortran_cpu__capture_real(group, name, x)
    character(len=*), intent(in) :: group, name
    real(dp), intent(in) :: x
    integer :: id, i
    logical :: matched

    id = capture_group(group)
    if (id == series_group) then
      matched = .false.
      do i = 1, size(column_names)
        if (name == column_names(i)) then
          row_values(i) = x
          matched = .true.
        end if
      end do
      if (.not. matched) error stop 'Unknown series column'
      return
    end if
    call start_field(records(id), name)
    call append(records(id), harness_fortran_cpu__real_token(x))
  end subroutine harness_fortran_cpu__capture_real

  integer function start_array(group, name) result(id)
    character(len=*), intent(in) :: group, name

    id = capture_group(group)
    if (id == series_group) error stop 'Series values must be scalar'
    call start_field(records(id), name)
  end function start_array

  subroutine harness_fortran_cpu__capture_array_r1(group, name, a)
    character(len=*), intent(in) :: group, name
    real(dp), intent(in) :: a(:)
    integer :: id

    id = start_array(group, name)
    call append_vector(records(id), a)
  end subroutine harness_fortran_cpu__capture_array_r1

  subroutine harness_fortran_cpu__capture_array_r2(group, name, a)
    character(len=*), intent(in) :: group, name
    real(dp), intent(in) :: a(:,:)
    integer :: id, i

    id = start_array(group, name)
    call append(records(id), '[')
    do i = 1, size(a, 1)
      if (i > 1) call append(records(id), ',')
      call append_vector(records(id), a(i,:))
    end do
    call append(records(id), ']')
  end subroutine harness_fortran_cpu__capture_array_r2

  subroutine harness_fortran_cpu__capture_array_r3(group, name, a)
    character(len=*), intent(in) :: group, name
    real(dp), intent(in) :: a(:,:,:)
    integer :: id, i, j

    id = start_array(group, name)
    call append(records(id), '[')
    do i = 1, size(a, 1)
      if (i > 1) call append(records(id), ',')
      call append(records(id), '[')
      do j = 1, size(a, 2)
        if (j > 1) call append(records(id), ',')
        call append_vector(records(id), a(i,j,:))
      end do
      call append(records(id), ']')
    end do
    call append(records(id), ']')
  end subroutine harness_fortran_cpu__capture_array_r3

  subroutine harness_fortran_cpu__capture_array_r4(group, name, a)
    character(len=*), intent(in) :: group, name
    real(dp), intent(in) :: a(:,:,:,:)
    integer :: id, i, j, k

    id = start_array(group, name)
    call append(records(id), '[')
    do i = 1, size(a, 1)
      if (i > 1) call append(records(id), ',')
      call append(records(id), '[')
      do j = 1, size(a, 2)
        if (j > 1) call append(records(id), ',')
        call append(records(id), '[')
        do k = 1, size(a, 3)
          if (k > 1) call append(records(id), ',')
          call append_vector(records(id), a(i,j,k,:))
        end do
        call append(records(id), ']')
      end do
      call append(records(id), ']')
    end do
    call append(records(id), ']')
  end subroutine harness_fortran_cpu__capture_array_r4

  subroutine append_vector(buffer, values)
    type(text_buffer), intent(inout) :: buffer
    real(dp), intent(in) :: values(:)
    integer :: i

    call append(buffer, '[')
    do i = 1, size(values)
      if (i > 1) call append(buffer, ',')
      call append(buffer, harness_fortran_cpu__real_token(values(i)))
    end do
    call append(buffer, ']')
  end subroutine append_vector

  subroutine harness_fortran_cpu__capture_commit(group, step, t)
    character(len=*), intent(in) :: group
    integer, intent(in) :: step
    real(dp), intent(in) :: t
    character(len=:), allocatable :: path
    integer :: id, i, unit

    id = capture_group(group)
    if (id == series_group) then
      if (series_rows > 0) then
        do i = 0, ubound(columns,1)
          call append(columns(i), ',')
        end do
      end if
      call append(columns(0), int_token(step))
      call append(columns(1), harness_fortran_cpu__real_token(t))
      do i = 1, size(row_values)
        call append(columns(i+1), harness_fortran_cpu__real_token(row_values(i)))
      end do
      series_rows = series_rows + 1
      return
    end if

    select case (id)
    case (final_group)
      path = capture_id // '.json'
    case (initial_group)
      path = 'initial/' // capture_id // '.json'
    case (history_group, restart_group)
      if (id == restart_group .and. series_rows > 0) call flush_series()
      path = trim(group) // '/' // capture_id // '__' // int_token(step) // '.json'
    end select
    call start_field(records(id), 'step')
    call append(records(id), int_token(step))
    call start_field(records(id), 't')
    call append(records(id), harness_fortran_cpu__real_token(t) // '}')
    open(newunit=unit, file=capture_root // path, status='replace', action='write', encoding='UTF-8')
    call drain_buffer(records(id), unit)
    write(unit, '()')
    close(unit)
    call append(records(id), '{')
  end subroutine harness_fortran_cpu__capture_commit

  subroutine flush_series()
    character(len=:), allocatable :: name, path
    integer :: i, unit

    path = capture_root // 'series/' // capture_id // '__' // int_token(series_chunk) // '.json'
    open(newunit=unit, file=path, status='replace', action='write', encoding='UTF-8')
    write(unit, '(A)', advance='no') '{'
    do i = 0, ubound(columns,1)
      select case (i)
      case (0)
        name = 'step'
      case (1)
        name = 't'
      case default
        name = column_names(i-1)
      end select
      if (i > 0) write(unit, '(A)', advance='no') ','
      write(unit, '(A)', advance='no') json_string(trim(name)) // ':['
      call drain_buffer(columns(i), unit)
      write(unit, '(A)', advance='no') ']'
    end do
    write(unit, '(A)') '}'
    close(unit)
    series_rows = 0
    series_chunk = series_chunk + 1
  end subroutine flush_series

  subroutine harness_fortran_cpu__capture_close()
    integer :: i

    if (.not. allocated(capture_id)) error stop 'No capture case open'
    if (series_rows > 0 .or. series_chunk == 0) call flush_series()
    deallocate(capture_id, columns, column_names, row_values)
    do i = 1, size(records)
      call drain_buffer(records(i))
    end do
  end subroutine harness_fortran_cpu__capture_close

  subroutine write_document(path, document)
    character(len=*), intent(in) :: path, document
    integer :: unit

    open(newunit=unit, file=path, status='replace', action='write', encoding='UTF-8')
    write(unit, '(A)') document
    close(unit)
  end subroutine write_document

  subroutine harness_fortran_cpu__write_perf(case_id, target, steps, cells_updated, walltime_sec, mpi_ranks, gpu_devices)
    character(len=*), intent(in) :: case_id, target
    integer, intent(in) :: steps, cells_updated, mpi_ranks, gpu_devices
    real(dp), intent(in) :: walltime_sec
    integer :: threads_per_rank
    integer(int64) :: degree
    character(len=32) :: degree_token

    threads_per_rank = 1
!$  threads_per_rank = omp_get_max_threads()
    degree = int(mpi_ranks,int64) * threads_per_rank * max(gpu_devices,1)
    write(degree_token, '(I0)') degree
    call write_document('perf.json', '{"case_id":' // json_string(trim(case_id)) // &
      ',"target":' // json_string(trim(target)) // ',"walltime_sec":' // harness_fortran_cpu__real_token(walltime_sec) // &
      ',"steps":' // int_token(steps) // ',"cells_updated":' // int_token(cells_updated) // &
      ',"throughput_cells_per_sec":' // harness_fortran_cpu__real_token(real(cells_updated,dp)/walltime_sec) // &
      ',"parallelism":{"mpi_ranks":' // int_token(mpi_ranks) // ',"threads_per_rank":' // int_token(threads_per_rank) // &
      ',"gpu_devices":' // int_token(gpu_devices) // ',"parallel_degree_total":' // trim(degree_token) // &
      '},"timestamp_utc":' // json_string(utc_timestamp()) // '}')
  end subroutine harness_fortran_cpu__write_perf

  function utc_timestamp() result(timestamp)
    character(len=24) :: timestamp
    integer :: clock(8), minutes, year, month, day
    integer, parameter :: month_days(12) = [31,28,31,30,31,30,31,31,30,31,30,31]

    call date_and_time(values=clock)
    year = clock(1)
    month = clock(2)
    day = clock(3)
    minutes = 60*clock(5) + clock(6) - clock(4)
    day = day + (minutes - modulo(minutes,1440))/1440
    minutes = modulo(minutes,1440)
    if (day < 1) then
      month = month - 1
      if (month == 0) then
        month = 12
        year = year - 1
      end if
      day = days_in_month()
    else if (day > days_in_month()) then
      day = 1
      month = month + 1
      if (month == 13) then
        month = 1
        year = year + 1
      end if
    end if
    write(timestamp, '(I4.4,2("-",I2.2),"T",I2.2,2(":",I2.2),".",I3.3,"Z")') &
      year, month, day, minutes/60, mod(minutes,60), clock(7), clock(8)

  contains

    integer function days_in_month()
      days_in_month = month_days(month)
      if (month == 2 .and. mod(year,4) == 0) then
        if (mod(year,100) /= 0 .or. mod(year,400) == 0) days_in_month = days_in_month + 1
      end if
    end function days_in_month
  end function utc_timestamp

  subroutine harness_fortran_cpu__read_case(case_id, ok)
    character(len=*), intent(in) :: case_id
    logical, intent(out) :: ok
    integer :: unit, status, close_status, file_size, slash, position, quotes, i
    character(len=:), allocatable :: path

    ok = .false.
    case_loaded = .false.
    entry_count = 0
    value_count = 0
    if (allocated(case_text)) deallocate(case_text)
    if (allocated(entries)) deallocate(entries)
    if (.not. allocated(spec_path)) return
    slash = index(spec_path, '/', back=.true.)
    path = spec_path(:slash) // 'case_inputs/' // trim(case_id) // '.json'
    open(newunit=unit, file=path, status='old', access='stream', form='unformatted', action='read', iostat=status)
    if (status /= 0) return
    inquire(unit=unit, size=file_size, iostat=status)
    if (status == 0) allocate(character(len=file_size) :: case_text, stat=status)
    if (status == 0) read(unit, iostat=status) case_text
    close(unit, iostat=close_status)
    if (status /= 0 .or. close_status /= 0) return

    quotes = 0
    do i = 1, len(case_text)
      if (case_text(i:i) == '"') quotes = quotes + 1
    end do
    allocate(entries((quotes+1)/2), stat=status)
    if (status /= 0) return
    position = 1
    ok = parse_object(position)
    case_loaded = ok
  end subroutine harness_fortran_cpu__read_case

  logical function parse_object(position) result(ok)
    integer, intent(inout) :: position
    integer :: slot

    ok = .false.
    call skip_space(position)
    if (byte_at(position) /= '{') return
    position = position + 1
    call skip_space(position)
    if (byte_at(position) /= '}') then
      do
        if (byte_at(position) /= '"') return
        slot = entry_count + 1
        position = position + 1
        entries(slot)%key_first = position
        do while (position <= len(case_text))
          if (case_text(position:position) == '"') exit
          if (case_text(position:position) == achar(92)) return
          position = position + 1
        end do
        if (position > len(case_text)) return
        entries(slot)%key_last = position - 1
        position = position + 1
        call skip_space(position)
        if (byte_at(position) /= ':') return
        position = position + 1
        call skip_space(position)
        entries(slot)%token_first = position
        entries(slot)%value_first = value_count + 1
        if (.not. parse_value(position, 0, entries(slot)%layout)) return
        entries(slot)%token_last = position - 1
        entry_count = slot
        call skip_space(position)
        if (byte_at(position) /= ',') exit
        position = position + 1
        call skip_space(position)
      end do
    end if
    if (byte_at(position) /= '}') return
    position = position + 1
    call skip_space(position)
    ok = position > len(case_text)
  end function parse_object

  recursive logical function parse_value(position, depth, layout) result(ok)
    integer, intent(inout) :: position
    integer, intent(in) :: depth
    type(number_shape), intent(out) :: layout
    type(number_shape) :: child, first_child
    integer :: count

    layout%rank = 0
    layout%extents = 0
    if (byte_at(position) /= '[') then
      ok = parse_number(position)
      return
    end if

    ok = .false.
    if (depth == 4) return
    position = position + 1
    call skip_space(position)
    count = 0
    first_child%rank = 0
    first_child%extents = 0
    if (byte_at(position) /= ']') then
      do
        if (.not. parse_value(position, depth+1, child)) return
        if (count == 0) then
          first_child = child
        else
          if (child%rank /= first_child%rank .or. any(child%extents /= first_child%extents)) return
        end if
        count = count + 1
        call skip_space(position)
        if (byte_at(position) /= ',') exit
        position = position + 1
        call skip_space(position)
      end do
    end if
    if (byte_at(position) /= ']') return
    position = position + 1
    layout%rank = 1 + first_child%rank
    layout%extents(1) = count
    layout%extents(2:layout%rank) = first_child%extents(:first_child%rank)
    ok = .true.
  end function parse_value

  function byte_at(position) result(byte)
    integer, intent(in) :: position
    character(len=1) :: byte

    byte = achar(0)
    if (position <= len(case_text)) byte = case_text(position:position)
  end function byte_at

  subroutine skip_space(position)
    integer, intent(inout) :: position

    do
      select case (byte_at(position))
      case (' ', achar(9), achar(10), achar(13))
        position = position + 1
      case default
        return
      end select
    end do
  end subroutine skip_space

  logical function digit(byte)
    character(len=1), intent(in) :: byte
    digit = index('0123456789', byte) > 0
  end function digit

  logical function parse_number(position) result(ok)
    integer, intent(inout) :: position
    integer :: first, status, capacity
    real(dp) :: value
    real(dp), allocatable :: grown(:)

    ok = .false.
    first = position
    if (byte_at(position) == '-') position = position + 1
    if (.not. digit(byte_at(position))) return
    if (byte_at(position) == '0') then
      position = position + 1
    else
      do while (digit(byte_at(position)))
        position = position + 1
      end do
    end if
    if (byte_at(position) == '.') then
      position = position + 1
      if (.not. digit(byte_at(position))) return
      do while (digit(byte_at(position)))
        position = position + 1
      end do
    end if
    if (index('eE', byte_at(position)) > 0) then
      position = position + 1
      if (index('+-', byte_at(position)) > 0) position = position + 1
      if (.not. digit(byte_at(position))) return
      do while (digit(byte_at(position)))
        position = position + 1
      end do
    end if

    read(case_text(first:position-1), *, iostat=status, round='nearest', decimal='point') value
    if (status /= 0) return
    if (.not. ieee_is_finite(value)) return
    capacity = 0
    if (allocated(case_values)) capacity = size(case_values)
    if (value_count == capacity) then
      if (capacity >= 512) return
      allocate(grown(max(64,2*capacity)), stat=status)
      if (status /= 0) return
      if (value_count > 0) grown(:value_count) = case_values(:value_count)
      call move_alloc(grown, case_values)
    end if
    value_count = value_count + 1
    case_values(value_count) = value
    ok = .true.
  end function parse_number

  integer function find_entry(name) result(slot)
    character(len=*), intent(in) :: name
    integer :: first, last

    if (.not. case_loaded) error stop 'No case loaded'
    do slot = entry_count, 1, -1
      first = entries(slot)%key_first
      last = entries(slot)%key_last
      if (last - first + 1 /= len(name)) cycle
      if (case_text(first:last) == name) return
    end do
    error stop 'Case input name not found'
  end function find_entry

  integer function scalar_entry(name) result(slot)
    character(len=*), intent(in) :: name

    slot = find_entry(name)
    if (entries(slot)%layout%rank /= 0) error stop 'Expected a scalar case input'
  end function scalar_entry

  function harness_fortran_cpu__get_real(name) result(x)
    character(len=*), intent(in) :: name
    real(dp) :: x
    integer :: slot

    slot = scalar_entry(name)
    x = case_values(entries(slot)%value_first)
  end function harness_fortran_cpu__get_real

  function harness_fortran_cpu__get_int(name) result(i)
    character(len=*), intent(in) :: name
    integer :: i
    integer :: slot, status
    character(len=:), allocatable :: token

    slot = scalar_entry(name)
    token = case_text(entries(slot)%token_first:entries(slot)%token_last)
    if (scan(token, '.eE') /= 0) error stop 'Expected an integer token'
    read(token, *, iostat=status) i
    if (status /= 0) error stop 'Integer token out of range'
  end function harness_fortran_cpu__get_int

  function harness_fortran_cpu__get_bool(name) result(b)
    character(len=*), intent(in) :: name
    logical :: b
    integer :: slot

    slot = scalar_entry(name)
    select case (case_text(entries(slot)%token_first:entries(slot)%token_last))
    case ('1')
      b = .true.
    case ('0')
      b = .false.
    case default
      error stop 'Expected a boolean token'
    end select
  end function harness_fortran_cpu__get_bool

  subroutine array_entry(name, rank, extents, first)
    character(len=*), intent(in) :: name
    integer, intent(in) :: rank
    integer, intent(out) :: extents(rank), first
    integer :: slot
    type(number_shape) :: layout

    slot = find_entry(name)
    layout = entries(slot)%layout
    if (layout%rank == 0 .or. layout%rank > rank) error stop 'Case input array rank mismatch'
    if (layout%rank < rank) then
      if (layout%extents(layout%rank) /= 0) error stop 'Case input array rank mismatch'
    end if
    extents = layout%extents(:rank)
    first = entries(slot)%value_first
  end subroutine array_entry

  subroutine harness_fortran_cpu__get_array_r1(name, a)
    character(len=*), intent(in) :: name
    real(dp), allocatable, intent(out) :: a(:)
    integer :: extents(1), first, i

    call array_entry(name, 1, extents, first)
    allocate(a(extents(1)))
    do i = 1, extents(1)
      a(i) = case_values(first)
      first = first + 1
    end do
  end subroutine harness_fortran_cpu__get_array_r1

  subroutine harness_fortran_cpu__get_array_r2(name, a)
    character(len=*), intent(in) :: name
    real(dp), allocatable, intent(out) :: a(:,:)
    integer :: extents(2), first, i, j

    call array_entry(name, 2, extents, first)
    allocate(a(extents(1),extents(2)))
    do i = 1, extents(1)
      do j = 1, extents(2)
        a(i,j) = case_values(first)
        first = first + 1
      end do
    end do
  end subroutine harness_fortran_cpu__get_array_r2

  subroutine harness_fortran_cpu__get_array_r3(name, a)
    character(len=*), intent(in) :: name
    real(dp), allocatable, intent(out) :: a(:,:,:)
    integer :: extents(3), first, i, j, k

    call array_entry(name, 3, extents, first)
    allocate(a(extents(1),extents(2),extents(3)))
    do i = 1, extents(1)
      do j = 1, extents(2)
        do k = 1, extents(3)
          a(i,j,k) = case_values(first)
          first = first + 1
        end do
      end do
    end do
  end subroutine harness_fortran_cpu__get_array_r3

  subroutine harness_fortran_cpu__get_array_r4(name, a)
    character(len=*), intent(in) :: name
    real(dp), allocatable, intent(out) :: a(:,:,:,:)
    integer :: extents(4), first, i, j, k, l

    call array_entry(name, 4, extents, first)
    allocate(a(extents(1),extents(2),extents(3),extents(4)))
    do i = 1, extents(1)
      do j = 1, extents(2)
        do k = 1, extents(3)
          do l = 1, extents(4)
            a(i,j,k,l) = case_values(first)
            first = first + 1
          end do
        end do
      end do
    end do
  end subroutine harness_fortran_cpu__get_array_r4
end module harness_fortran_cpu_model

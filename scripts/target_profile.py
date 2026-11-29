"""Steam Deck budget for a native run on a larger host.

The host is not a Steam Deck. This module applies the limits that a user process can apply to
its child, so that a run shows what the game does inside the Deck budget.

* cores: affinity to N physical cores with their SMT siblings. A Deck has 4 cores and 8 threads.
* cpu_share: a job hard cap on the CPU time of the game, in percent of the whole machine. A Deck
  core runs at about half the clock of a desktop core, so 8 Deck threads cost about 4 host
  threads. The cap throttles the sum; one thread alone keeps host speed.
* memory: a job commit limit. A Deck has 16 GiB shared by system, CPU and GPU.

The GPU is not limited here: a clock lock needs administrator rights. `scripts/run.py` records
the GPU memory in use, and `--profile-renderer` gives GPU time per frame.
"""
import ctypes
import ctypes.wintypes as wt
import os
import psutil

if os.name == 'nt':  # Windows APIs. The module imports on each host.
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

RELATIONSHIP_PROCESSOR_CORE = 0
INFO_CLASS_EXTENDED_LIMITS = 9
INFO_CLASS_CPU_RATE = 15
LIMIT_JOB_MEMORY = 0x200
CPU_RATE_ENABLE = 0x1
CPU_RATE_HARD_CAP = 0x4
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DECK_THREADS = 8
DECK_CLOCK_SCALE = 2.0
DECK_MEMORY_BYTES = 8 << 30
DECK_CORES = 4


class BasicLimitInformation(ctypes.Structure):
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                ('LimitFlags', wt.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t),
                ('ActiveProcessLimit', wt.DWORD), ('Affinity', ctypes.c_size_t), ('PriorityClass', wt.DWORD), ('SchedulingClass', wt.DWORD)]


class IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount', 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [('BasicLimitInformation', BasicLimitInformation), ('IoInfo', IoCounters), ('ProcessMemoryLimit', ctypes.c_size_t),
                ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]


class CpuRate(ctypes.Structure):
    _fields_ = [('ControlFlags', wt.DWORD), ('CpuRate', wt.DWORD)]


class GroupAffinity(ctypes.Structure):
    _fields_ = [('Mask', ctypes.c_size_t), ('Group', wt.WORD), ('Reserved', wt.WORD * 3)]


def _api(name, arguments, result):
    function = getattr(kernel32, name)
    function.argtypes = arguments
    function.restype = result
    return function


if os.name == 'nt':
    GetLogicalProcessorInformationEx = _api('GetLogicalProcessorInformationEx', [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.DWORD)], wt.BOOL)
    OpenProcess = _api('OpenProcess', [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)
    CreateJobObject = _api('CreateJobObjectW', [ctypes.c_void_p, wt.LPCWSTR], wt.HANDLE)
    SetInformationJobObject = _api('SetInformationJobObject', [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD], wt.BOOL)
    AssignProcessToJobObject = _api('AssignProcessToJobObject', [wt.HANDLE, wt.HANDLE], wt.BOOL)
    CloseHandle = _api('CloseHandle', [wt.HANDLE], wt.BOOL)


def _fail(action):
    raise ctypes.WinError(ctypes.get_last_error(), f'{action} failed')


def open_process(pid):
    """A handle with the rights that a job needs. The caller closes it with `CloseHandle`."""
    handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        _fail(f'OpenProcess of pid {pid}')
    return handle


def logical_cores():
    """Logical processor numbers of each physical core, in Windows order. One processor group."""
    size = wt.DWORD(0)
    GetLogicalProcessorInformationEx(RELATIONSHIP_PROCESSOR_CORE, None, ctypes.byref(size))
    buffer = ctypes.create_string_buffer(size.value)
    if not GetLogicalProcessorInformationEx(RELATIONSHIP_PROCESSOR_CORE, buffer, ctypes.byref(size)):
        _fail('GetLogicalProcessorInformationEx')
    cores, offset = [], 0
    while offset < size.value:
        record_size = int.from_bytes(buffer.raw[offset + 4:offset + 8], 'little')
        if record_size < 32:
            raise OSError(f'processor core record of {record_size} bytes at offset {offset}')
        group_count = int.from_bytes(buffer.raw[offset + 30:offset + 32], 'little')
        group = GroupAffinity.from_buffer(buffer, offset + 32)
        if group_count != 1 or group.Group != 0:
            raise OSError('processor groups are not supported')
        cores.append([bit for bit in range(ctypes.sizeof(ctypes.c_size_t) * 8) if group.Mask >> bit & 1])
        offset += record_size
    if not cores:
        raise OSError('no physical core reported')
    return cores


def choose_cores(cores, count):
    """The first `count` cores, taken in stride so that the halves of the list are used evenly.

    Windows lists the cores of the first cache half first. With 6 cores and count 4 the order is
    core 0, 3, 1, 4: two cores of each half.
    """
    if count < 1:
        raise ValueError('target core count must be at least 1')
    order = []
    half = (len(cores) + 1) // 2
    for index in range(len(cores)):
        for pick in (index, index + half):
            if pick < len(cores) and pick not in order:
                order.append(pick)
    return [cores[pick] for pick in order[:count]]


def deck_cpu_share(machine_logical, threads=DECK_THREADS, clock_scale=DECK_CLOCK_SCALE):
    """Job hard cap in percent of the machine: `threads` Deck threads at 1 / `clock_scale` of a host thread."""
    if threads < 1 or clock_scale <= 0:
        raise ValueError('threads must be at least 1 and the clock scale above 0')
    return max(1, round(100 * threads / clock_scale / machine_logical))


def deck_affinity(cores, count, machine_logical=None):
    """Logical processors of `count` chosen cores, or all processors when the machine has no more."""
    chosen = choose_cores(cores, min(count, len(cores)))
    logical = [bit for core in chosen for bit in core]
    if machine_logical is not None and len(logical) >= machine_logical:
        return []
    return logical


def _size(info_class):
    return {INFO_CLASS_EXTENDED_LIMITS: ctypes.sizeof(ExtendedLimits), INFO_CLASS_CPU_RATE: ctypes.sizeof(CpuRate)}[info_class]


class JobLimits:
    """A job object around one process. The handle closes in `close`; the process stays in the job."""

    def __init__(self, process, memory_bytes=None, cpu_share_percent=None):
        self.handle = CreateJobObject(None, None)
        if not self.handle:
            _fail('CreateJobObject')
        try:
            if memory_bytes is not None:
                limits = ExtendedLimits()
                limits.BasicLimitInformation.LimitFlags = LIMIT_JOB_MEMORY
                limits.JobMemoryLimit = memory_bytes
                self._set(INFO_CLASS_EXTENDED_LIMITS, ctypes.byref(limits), 'job memory limit')
            if cpu_share_percent is not None:
                if not 1 <= cpu_share_percent <= 100:
                    raise ValueError('cpu_share_percent must be 1..100')
                rate = CpuRate()
                rate.ControlFlags = CPU_RATE_ENABLE | CPU_RATE_HARD_CAP
                rate.CpuRate = round(cpu_share_percent * 100)
                self._set(INFO_CLASS_CPU_RATE, ctypes.byref(rate), 'job CPU rate control')
            if not AssignProcessToJobObject(self.handle, int(process)):
                _fail('AssignProcessToJobObject')
        except BaseException:
            self.close()
            raise

    def _set(self, info_class, information, label):
        if not SetInformationJobObject(self.handle, info_class, information, _size(info_class)):
            _fail(label)

    def close(self):
        if self.handle:
            CloseHandle(self.handle)
            self.handle = None


class DeckBudget:
    """The Deck limits around one running game process, with the record of what was applied."""

    def __init__(self, process, cores=DECK_CORES, memory_bytes=DECK_MEMORY_BYTES, clock_scale=DECK_CLOCK_SCALE):
        machine = psutil.cpu_count(logical=True)
        self.affinity = deck_affinity(logical_cores(), cores, machine)
        if self.affinity:
            process.cpu_affinity(self.affinity)
        self.share = deck_cpu_share(machine, clock_scale=clock_scale)
        self.process = open_process(process.pid)
        try:
            self.job = JobLimits(self.process, memory_bytes=memory_bytes, cpu_share_percent=self.share)
        except BaseException:
            CloseHandle(self.process)
            raise
        self.record = {'profile': 'deck', 'cores': min(cores, len(logical_cores())), 'logical_processors': self.affinity,
                       'cpu_share_percent': self.share, 'memory_bytes': memory_bytes, 'machine_logical': machine}

    def close(self):
        self.job.close()
        CloseHandle(self.process)
        self.process = None


PDH_MORE_DATA = ctypes.c_long(0x800007D2).value
PDH_NO_DATA = ctypes.c_long(0x800007D5).value
PDH_FMT_LARGE = 0x400


def _pdh(name, arguments):
    function = getattr(pdh, name)
    function.argtypes = arguments
    function.restype = ctypes.c_long
    return function


if os.name == 'nt':
    pdh = ctypes.WinDLL('pdh', use_last_error=True)
    PdhOpenQueryW = _pdh('PdhOpenQueryW', [ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)])
    PdhAddEnglishCounterW = _pdh('PdhAddEnglishCounterW', [ctypes.c_void_p, wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)])
    PdhCollectQueryData = _pdh('PdhCollectQueryData', [ctypes.c_void_p])
    PdhGetFormattedCounterArrayW = _pdh('PdhGetFormattedCounterArrayW', [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD), ctypes.c_void_p])
    PdhCloseQuery = _pdh('PdhCloseQuery', [ctypes.c_void_p])


def gpu_memory_bytes(pid):
    """Dedicated GPU memory of one process, in bytes on all adapters, from the counter set
    `GPU Process Memory`. None when the host has no such counter."""
    query, counter = ctypes.c_void_p(), ctypes.c_void_p()
    if PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
        return None
    try:
        path = f'\\GPU Process Memory(pid_{pid}_*)\\Dedicated Usage'
        if PdhAddEnglishCounterW(query, path, 0, ctypes.byref(counter)) != 0:
            return None
        status = PdhCollectQueryData(query)
        if status == PDH_NO_DATA:
            return 0
        if status != 0:
            return None
        size, count = wt.DWORD(0), wt.DWORD(0)
        if PdhGetFormattedCounterArrayW(counter, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), None) != PDH_MORE_DATA:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if PdhGetFormattedCounterArrayW(counter, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), buffer) != 0:
            return None
        # PDH_FMT_COUNTERVALUE_ITEM_W on x64: name pointer, 4-byte status, 4 bytes of padding, 8-byte value.
        return sum(int.from_bytes(buffer.raw[index * 24 + 16:index * 24 + 24], 'little', signed=True) for index in range(count.value))
    finally:
        PdhCloseQuery(query)

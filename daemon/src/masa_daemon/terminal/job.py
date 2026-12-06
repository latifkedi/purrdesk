"""Terminal başına Job Object (ctypes). Plan §4.5, P5 §2.

Job KILL_ON_JOB_CLOSE bayraklıdır: tutamak kapanınca içindeki bütün süreçler ölür. Daemon'un kendisi
de bir Job'dadır (runtime.attach_job_object); terminal Job'u onun içinde iç içe kurulur.
Yarış (S1): pywinpty süreci spawn() içinde başlatır, atama birkaç ms sonra yapılır. Bu arada doğan
çocuk daemon Job'una doğuştan girer ama terminal Job'una girmez; bu yüzden atamadan hemen sonra
sürecin soyu taranıp onlar da atanır (assign_tree).
"""

import ctypes
import logging
from ctypes import wintypes as W

import psutil

LOG = logging.getLogger("masa.terminal")

_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
_K32.CreateJobObjectW.restype = W.HANDLE
_K32.CreateJobObjectW.argtypes = [W.LPVOID, W.LPCWSTR]
_K32.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, W.LPVOID, W.DWORD]
_K32.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
_K32.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)]
_K32.OpenProcess.restype = W.HANDLE
_K32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
_K32.CloseHandle.argtypes = [W.HANDLE]

_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_INFO = 9
_PROCESS_TERMINATE_SET_QUOTA = 0x0001 | 0x0100
_PROCESS_QUERY_LIMITED = 0x1000


class _Basic(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", W.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]


class _Extended(ctypes.Structure):
    _fields_ = [
        ("Basic", _Basic), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t)]


class Job:
    def __init__(self) -> None:
        self._h = _K32.CreateJobObjectW(None, None)
        if not self._h:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _Extended()
        info.Basic.LimitFlags = _KILL_ON_JOB_CLOSE
        if not _K32.SetInformationJobObject(
                self._h, _EXTENDED_LIMIT_INFO, ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(err)

    def assign(self, pid: int) -> bool:
        hp = _K32.OpenProcess(_PROCESS_TERMINATE_SET_QUOTA, False, pid)
        if not hp:
            return False
        try:
            return bool(_K32.AssignProcessToJobObject(self._h, hp))
        finally:
            _K32.CloseHandle(hp)

    def assign_tree(self, pid: int) -> bool:
        """Kökü atar (bundan sonra doğanlar kendiliğinden Job'a girer), sonra o ana dek doğmuş soyu."""
        if not self.assign(pid):
            return False
        try:
            kids = psutil.Process(pid).children(recursive=True)
        except psutil.Error:
            kids = []
        late = sum(1 for k in kids if not self.contains(k.pid) and self.assign(k.pid))
        if late:
            LOG.info("job: atamadan önce doğan %d alt süreç sonradan atandı", late)
        return True

    def contains(self, pid: int) -> bool:
        hp = _K32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
        if not hp:
            return False
        try:
            res = W.BOOL()
            return bool(_K32.IsProcessInJob(hp, self._h, ctypes.byref(res))) and bool(res.value)
        finally:
            _K32.CloseHandle(hp)

    def close(self) -> None:
        """Tutamağı kapatır: Job'daki bütün süreçler ölür. Birden çok çağrılabilir."""
        h, self._h = self._h, None
        if h:
            _K32.CloseHandle(h)

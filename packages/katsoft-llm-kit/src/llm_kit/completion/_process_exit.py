"""Whether an operating system has ended a process that psutil still lists.

On Windows a process that has exited can stay listed for a while, and psutil
answers for it as for a running one: ``Process(pid)`` succeeds, the creation
time is unchanged and no zombie status exists. psutil's own ``wait`` says so
("there are cases where its PID may still stick around"). A liveness check
there also has to ask the process object itself. Standard library only.
"""

from __future__ import annotations

import sys


_SYNCHRONIZE = 0x00100000
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_PARAMETER = 87
_WAIT_OBJECT_0 = 0x0
_WAIT_FAILED = 0xFFFFFFFF


def has_ended(pid: int) -> bool:
    """True when Windows says the process ``pid`` has exited, or there is none.

    False everywhere else: psutil's answer and its zombie status are complete
    there. False also for a process this user may not open, which leaves
    psutil's answer in force. Any other failure raises ``OSError``.
    """
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(_SYNCHRONIZE, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error == _ERROR_INVALID_PARAMETER:
            return True
        if error == _ERROR_ACCESS_DENIED:
            return False
        raise ctypes.WinError(error)
    try:
        # A process object is signalled once the process has exited. The exit
        # code is not asked: 259 is both a real code and "still running".
        answer = kernel.WaitForSingleObject(handle, 0)
        if answer == _WAIT_FAILED:
            raise ctypes.WinError(ctypes.get_last_error())
        return answer == _WAIT_OBJECT_0
    finally:
        kernel.CloseHandle(handle)

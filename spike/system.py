"""What a Mac and a Windows PC do differently: folders, memory, power, other programs, and replacing files."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"

if WINDOWS:
    import ctypes
    import winreg
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = _k32.CreateJobObjectW.restype = _k32.GetCurrentProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _TERMINATE, _QUERY, _SYNCHRONIZE = 0x0001, 0x1000, 0x00100000


# --- folders --------------------------------------------------------------------------

def data_dir() -> Path:
    """Where SimpleCut keeps its library and models unless told otherwise. desktop/src/main/config.ts has the same."""
    if WINDOWS:  # not Roaming: some offices copy that one over the network
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SimpleCut"
    return Path("~/Library/Application Support/SimpleCut").expanduser()


def movies_dir() -> Path:
    """The person's own folder for films."""
    if not WINDOWS:
        return Path("~/Movies").expanduser()
    try:  # it can be on another drive or in OneDrive
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            found = Path(winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(k, "My Video")[0]))
        if found.is_absolute():
            return found
    except OSError:
        pass
    return Path.home() / "Videos"


RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{x}{n}" for x in ("COM", "LPT") for n in range(1, 10))}


def file_name(title: str, otherwise: str) -> str:
    """A title as the name of a file or folder, without its ending."""
    import re
    name = re.sub(r'[/:\\<>"|?*\x00-\x1f]+' if WINDOWS else r'[/:\\]+', "-", title).strip(" .") or otherwise
    return f"{name} -" if WINDOWS and name.split(".")[0].upper() in RESERVED else name


# --- files -------------------------------------------------------------------------------

def replace_file(src: Path, dst: Path) -> None:
    """src.replace(dst). Windows refuses while another program has either file open, which passes in a moment: the app
    is reading it, or a virus scanner is."""
    for wait in (0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.8, 1.5) if WINDOWS else ():
        try:
            src.replace(dst)
            return
        except PermissionError:
            time.sleep(wait)
    src.replace(dst)


# --- this computer ----------------------------------------------------------------------------

def memory() -> int:
    """Its memory in bytes."""
    if not WINDOWS:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    kilobytes = ctypes.c_ulonglong()
    if _k32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kilobytes)):
        return kilobytes.value * 1024
    return 0


def graphics_memory() -> int:
    """Windows: the most memory a graphics card has of its own, in bytes, whoever made it. DXGI says so; what drivers
    write in the registry counts ordinary memory too for graphics that are part of the processor."""
    if not WINDOWS:
        return 0

    class Card(ctypes.Structure):  # DXGI_ADAPTER_DESC1
        _fields_ = [("name", ctypes.c_wchar * 128), ("ids", wintypes.UINT * 4), ("own", ctypes.c_size_t), ("system", ctypes.c_size_t),
                    ("shared", ctypes.c_size_t), ("luid", ctypes.c_int64), ("flags", wintypes.UINT)]

    def call(thing, n: int, *args) -> int:  # the n-th method of a COM object
        table = ctypes.cast(thing, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        kinds = [a.__class__ if isinstance(a, ctypes._SimpleCData) else ctypes.c_void_p for a in args]
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[n])(thing, *args)

    best, n = 0, 0
    try:
        factory = ctypes.c_void_p()
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)  # IDXGIFactory1
        if ctypes.WinDLL("dxgi").CreateDXGIFactory1(iid, ctypes.byref(factory)):
            return 0
        while call(factory, 12, wintypes.UINT(n), ctypes.byref(card := ctypes.c_void_p())) == 0:  # EnumAdapters1
            about = Card()
            if call(card, 10, ctypes.byref(about)) == 0 and not about.flags & 2:  # GetDesc1; 2: drawn by the processor
                best = max(best, about.own)
            call(card, 2)  # Release
            n += 1
        call(factory, 2)
    except OSError:
        pass
    return best


def nvidia() -> tuple[int, int] | None:
    """An NVIDIA card's generation (its compute capability: 75 is 7.5, the first RTX) and the CUDA version its driver
    knows (1300 is 13.0), or None without one. Windows only."""
    if not WINDOWS:
        return None
    try:
        nvml = ctypes.WinDLL("nvml.dll")
        if nvml.nvmlInit_v2():
            return None
        card, major, minor, cuda = ctypes.c_void_p(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        failed = (nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(card)) or nvml.nvmlSystemGetCudaDriverVersion_v2(ctypes.byref(cuda))
                  or nvml.nvmlDeviceGetCudaComputeCapability(card, ctypes.byref(major), ctypes.byref(minor)))
        nvml.nvmlShutdown()
        return None if failed else (major.value * 10 + minor.value, cuda.value // 10)
    except (OSError, AttributeError):
        return None


def nvidia_free() -> int:
    """How many bytes of an NVIDIA card's own memory nobody is using; 0 without one. Windows only."""
    if not WINDOWS:
        return 0
    try:
        nvml = ctypes.WinDLL("nvml.dll")
        if nvml.nvmlInit_v2():
            return 0
        card, memory = ctypes.c_void_p(), (ctypes.c_ulonglong * 3)()  # total, free, used
        failed = nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(card)) or nvml.nvmlDeviceGetMemoryInfo(card, memory)
        nvml.nvmlShutdown()
        return 0 if failed else memory[1]
    except (OSError, AttributeError):
        return 0


def on_battery() -> bool:
    """True when it runs from its battery; False on power, or when it can't tell."""
    if WINDOWS:
        class Status(ctypes.Structure):
            _fields_ = [("line", ctypes.c_ubyte), ("rest", ctypes.c_ubyte * 11)]
        s = Status()
        return bool(_k32.GetSystemPowerStatus(ctypes.byref(s))) and s.line == 0
    if not MAC:
        return False
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "Battery Power" in out


class _Awake:
    """Windows ties this to the thread that asks: terminate() must come from the same one."""

    def __init__(self):
        _k32.SetThreadExecutionState(wintypes.DWORD(0x80000001))  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED

    def terminate(self) -> None:
        _k32.SetThreadExecutionState(wintypes.DWORD(0x80000000))


def stay_awake():
    """Keep the computer awake (the display may still sleep) until terminate() is called on what this returns."""
    if WINDOWS:
        return _Awake()
    if not MAC:
        return None
    try:
        return subprocess.Popen(["caffeinate", "-i"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


# --- other programs -------------------------------------------------------------------------------

def alive(pid: int) -> bool:
    if WINDOWS:  # os.kill(pid, 0) would send Ctrl+C there
        h = _k32.OpenProcess(_SYNCHRONIZE, False, pid)
        if not h:
            return ctypes.get_last_error() == 5  # access denied: it's there, and someone else's
        try:
            return _k32.WaitForSingleObject(h, 0) != 0  # 0: it has ended
        finally:
            _k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def program(pid: int) -> str:
    """The file a running program was started from (on a Mac, its whole command), or nothing."""
    if not WINDOWS:
        return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    h = _k32.OpenProcess(_QUERY, False, pid)
    if not h:
        return ""
    try:
        name = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(name))
        return name.value if _k32.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size)) else ""
    finally:
        _k32.CloseHandle(h)


def end(pid: int) -> None:
    try:
        os.kill(pid, 15)  # Windows: ends it at once
    except (ProcessLookupError, PermissionError, OSError):
        pass


_job = None


def children_end_with_me() -> None:
    """Windows ends one program and leaves those it started running: an AI server would keep its gigabytes. In a job of
    their own they end together, however this one ends. A Mac's engine is asked to stop, and stops them itself."""
    global _job
    if not WINDOWS or _job:
        return

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sizes", ctypes.c_size_t * 2), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]
    limits = Limits(flags=0x2000)  # KILL_ON_JOB_CLOSE
    _job = _k32.CreateJobObjectW(None, None)
    _k32.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    _k32.AssignProcessToJobObject(_job, _k32.GetCurrentProcess())

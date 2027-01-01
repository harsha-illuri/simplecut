"""What a Mac, a Windows PC and Linux do differently: folders, memory, power, other programs, and replacing files."""

from __future__ import annotations

import ctypes
import functools
import os
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")

if WINDOWS:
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
    if LINUX:
        return _xdg("XDG_DATA_HOME", ".local/share") / "SimpleCut"
    return Path("~/Library/Application Support/SimpleCut").expanduser()


def _xdg(name: str, otherwise: str) -> Path:
    """One of Linux's folders for programs. A name that isn't a whole path doesn't count."""
    said = os.environ.get(name, "")
    return Path(said) if said.startswith("/") else Path.home() / otherwise


def movies_dir() -> Path:
    """The person's own folder for films."""
    if LINUX:  # in the person's own language, where the desktop wrote it down
        import re
        try:
            said = (_xdg("XDG_CONFIG_HOME", ".config") / "user-dirs.dirs").read_text(encoding="utf-8")
        except (OSError, ValueError):
            said = ""
        named = re.search(r'^\s*XDG_VIDEOS_DIR="(\$HOME)?(/[^"]*)"', said, re.M)
        found = Path(f"{Path.home() if named[1] else ''}{named[2]}") if named else Path.home()
        return Path.home() / "Videos" if found == Path.home() else found  # the home folder itself means there is none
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
        seen = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        return -(-seen // 2**32) * 2**32 if LINUX else seen  # Linux leaves out what it keeps for itself: 15.3 GB is 16
    kilobytes = ctypes.c_ulonglong()
    if _k32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kilobytes)):
        return kilobytes.value * 1024
    return 0


CARDS, POWER = Path("/sys/class/drm"), Path("/sys/class/power_supply")  # where Linux says these things


def graphics_memory() -> int:
    """The most memory a graphics card has of its own, in bytes; 0 on a Mac. On Windows DXGI says so, whoever made the card;
    what drivers write in the registry counts ordinary memory too for graphics that are part of the processor. On Linux
    NVIDIA's and AMD's drivers say so, and Intel's don't."""
    if LINUX:
        amd = [int(n) for f in CARDS.glob("card*/device/mem_info_vram_total") if (n := _said(f)).isdigit()]
        return max([*amd, *(m[0] for m in _nvidia_memory())], default=0)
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


def _said(path: Path) -> str:
    """What Linux says in one of its small files, or nothing."""
    try:
        return path.read_text().strip()
    except (OSError, ValueError):
        return ""


def _nvml():
    """NVIDIA's own library, which comes with its driver. OSError without one."""
    return ctypes.WinDLL("nvml.dll") if WINDOWS else ctypes.CDLL("libnvidia-ml.so.1")


@functools.cache
def nvidia() -> tuple[int, int] | None:
    """An NVIDIA card's generation (its compute capability: 75 is 7.5, the first RTX) and the CUDA version its driver
    knows (1300 is 13.0), or None without one."""
    if MAC:
        return None
    try:
        nvml = _nvml()
        if nvml.nvmlInit_v2():
            return None
        card, major, minor, cuda = ctypes.c_void_p(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        failed = (nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(card)) or nvml.nvmlSystemGetCudaDriverVersion_v2(ctypes.byref(cuda))
                  or nvml.nvmlDeviceGetCudaComputeCapability(card, ctypes.byref(major), ctypes.byref(minor)))
        nvml.nvmlShutdown()
        return None if failed else (major.value * 10 + minor.value, cuda.value // 10)
    except (OSError, AttributeError):
        return None


def _nvidia_memory() -> list[tuple[int, int]]:
    """Each NVIDIA card's own memory in bytes: all of it, and what nobody is using."""
    if MAC:
        return []
    try:
        nvml = _nvml()
        if nvml.nvmlInit_v2():
            return []
        out, n = [], ctypes.c_uint()
        nvml.nvmlDeviceGetCount_v2(ctypes.byref(n))
        for i in range(n.value):
            card, memory = ctypes.c_void_p(), (ctypes.c_ulonglong * 3)()  # total, free, used
            if not (nvml.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(card)) or nvml.nvmlDeviceGetMemoryInfo(card, memory)):
                out.append((memory[0], memory[1]))
        nvml.nvmlShutdown()
        return out
    except (OSError, AttributeError):
        return []


def nvidia_free() -> int:
    """How many bytes of the first NVIDIA card's own memory nobody is using; 0 without one."""
    return next((free for _, free in _nvidia_memory()), 0)


def on_battery() -> bool:
    """True when it runs from its battery; False on power, or when it can't tell."""
    if WINDOWS:
        class Status(ctypes.Structure):
            _fields_ = [("line", ctypes.c_ubyte), ("rest", ctypes.c_ubyte * 11)]
        s = Status()
        return bool(_k32.GetSystemPowerStatus(ctypes.byref(s))) and s.line == 0
    if LINUX:
        every = [d for d in POWER.glob("*") if _said(d / "scope") != "Device"]  # a mouse has a battery too
        return not any(_said(d / "online") == "1" for d in every) and any(_said(d / "status") == "Discharging" for d in every)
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


class _Inhibited:
    """Linux: systemd keeps it awake for as long as another program runs, here `cat`. That ends when this lets go of it, and by
    itself when the engine crashes. Closing a laptop's lid still puts it to sleep."""

    def __init__(self):
        self._p = subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--who=SimpleCut", "--why=Working on a film", "cat"],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def terminate(self) -> None:
        self._p.stdin.close()
        try:
            self._p.wait(5)
        except subprocess.TimeoutExpired:
            self._p.kill()


def stay_awake():
    """Keep the computer awake (the display may still sleep) until terminate() is called on what this returns."""
    if WINDOWS:
        return _Awake()
    try:
        if LINUX:
            return _Inhibited()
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
    their own they end together, however this one ends. A Mac's engine is asked to stop, and stops them itself. On Linux
    it's up to each program (start_ai)."""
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


_starter = ThreadPoolExecutor(1, thread_name_prefix="starts-programs")


def start_ai(args: list[str], **how) -> subprocess.Popen:
    """subprocess.Popen for a program that takes gigabytes and mustn't outlive the engine. On Linux, `setpriv` (part of every
    system's util-linux) has it ended when the thread that started it is gone, so one thread that stays starts them all."""
    if not LINUX or not (setpriv := shutil.which("setpriv")):
        return subprocess.Popen(args, **how)
    return _starter.submit(subprocess.Popen, [setpriv, "--pdeathsig", "TERM", *args], **how).result()

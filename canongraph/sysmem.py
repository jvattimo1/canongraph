"""cg157 — how much memory this Mac has, how hard it is pressed, and what a process holds.

Cheap reads for decisions taken at document boundaries (the extract worker's width, a lane
worker's recycling): `sysctl` on macOS, `/proc` on Linux, nothing anywhere else (every reader
returns None then, and callers keep their old behaviour). One `sysctl` call is ~2 ms; the system
reading is cached for `_TTL` seconds so a burst of small documents does not shell out per document.

Pressure levels: "ok", "warn", "critical".
  * the kernel's own level on macOS (`kern.memorystatus_vm_pressure_level`: 1 normal, 2 warn,
    4 critical), and
  * swap in use against physical memory — `CG_SWAP_WARN_SHARE` (default 0.25) and
    `CG_SWAP_CRITICAL_SHARE` (default 0.5). macOS grows its swap file on demand, so "swap used of
    swap total" says little (21 of 21.5 GB looks the same as 1 of 1 GB); swap used against RAM
    says how much of the working set already lives on disk.
The worse of the two wins.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from typing import Dict, Optional

MB = 1024 * 1024
_TTL = 5.0
_LOCK = threading.Lock()
_CACHE: Dict[str, tuple] = {}


def _sysctl(name: str) -> Optional[str]:
    try:
        out = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    v = (out.stdout or "").strip()
    return v if out.returncode == 0 and v else None


def _meminfo() -> Dict[str, int]:
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            rows = fh.read().splitlines()
    except OSError:
        return {}
    got = {}
    for line in rows:
        parts = line.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            got[parts[0]] = int(parts[1]) * 1024
    return got


def physical_bytes() -> Optional[int]:
    """Installed memory, or None when it cannot be read."""
    try:
        n = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        if n > 0:
            return int(n)
    except (ValueError, OSError, AttributeError):
        pass
    if sys.platform == "darwin":
        v = _sysctl("hw.memsize")
        if v and v.isdigit():
            return int(v)
    return None


_SWAP_RE = re.compile(r"(total|used|free)\s*=\s*([\d.]+)([KMG])")


def parse_swapusage(text: str) -> Optional[Dict[str, int]]:
    """`sysctl vm.swapusage` -> {"total", "used", "free"} in bytes."""
    mult = {"K": 1024, "M": MB, "G": 1024 * MB}
    got = {k: int(float(n) * mult[u]) for k, n, u in _SWAP_RE.findall(text or "")}
    return got if {"total", "used", "free"} <= set(got) else None


def _read_system() -> Dict[str, Optional[int]]:
    out: Dict[str, Optional[int]] = {"physical": physical_bytes(), "swap_used": None,
                                     "swap_total": None, "kernel_level": None}
    if sys.platform == "darwin":
        sw = parse_swapusage(_sysctl("vm.swapusage") or "")
        if sw:
            out["swap_used"], out["swap_total"] = sw["used"], sw["total"]
        lv = _sysctl("kern.memorystatus_vm_pressure_level")
        if lv and lv.isdigit():
            out["kernel_level"] = int(lv)
    else:
        mi = _meminfo()
        if "SwapTotal" in mi and "SwapFree" in mi:
            out["swap_total"] = mi["SwapTotal"]
            out["swap_used"] = mi["SwapTotal"] - mi["SwapFree"]
    return out


def system(fresh: bool = False) -> Dict[str, Optional[int]]:
    """{"physical", "swap_used", "swap_total", "kernel_level"} (bytes; None = unknown)."""
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get("system")
        if hit is not None and not fresh and now - hit[0] < _TTL:
            return dict(hit[1])
    got = _read_system()
    with _LOCK:
        _CACHE["system"] = (now, got)
    return dict(got)


def _share(env: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(env) or default))
    except ValueError:
        return default


def pressure(sysinfo: Optional[Dict[str, Optional[int]]] = None) -> str:
    """"ok" / "warn" / "critical" (see the module docstring)."""
    s = system() if sysinfo is None else sysinfo
    level = "ok"
    k = s.get("kernel_level")
    if k is not None:
        if k >= 4:
            return "critical"
        if k >= 2:
            level = "warn"
    phys, used = s.get("physical"), s.get("swap_used")
    if phys and used is not None:
        if used >= _share("CG_SWAP_CRITICAL_SHARE", 0.5) * phys:
            return "critical"
        if used >= _share("CG_SWAP_WARN_SHARE", 0.25) * phys:
            level = "warn"
    return level


def pressed_for_idle_work(sysinfo: Optional[Dict[str, Optional[int]]] = None) -> bool:
    """Should the app's own idle passes (summary catch-up, re-reading, the search self-check) hold off?

    They used to hold off whenever `pressure()` was not "ok". On a 36 GB Mac whose swap stood at 10 GB all
    day (other apps' pages, long since idle) that was "warn" from morning to night although the kernel
    itself reported normal pressure: the passes never ran at all. Swap in use says how much was pushed out
    at some time, not that the Mac is short now. So for light, idle work: the kernel's own level decides
    when it is known (2 or more: hold off), "critical" always holds off, and only where the kernel level
    is unknown does swap alone decide as before. 24 Dec 2026: swap past half the memory reads "critical" too,
    and a Mac that has been on for weeks sits there with 14 GB free: when the kernel reports normal, what is
    free now decides (4 GB, or an eighth of the memory). The extract worker's width still uses `pressure()`."""
    s = system() if sysinfo is None else sysinfo
    level = pressure(s) if sysinfo is not None else pressure()
    k = s.get("kernel_level")
    if level == "critical":
        if k != 1:
            return True
        free = s.get("available") if sysinfo is not None else available_bytes()
        return free is None or free < max(4 << 30, (s.get("physical") or 0) // 8)
    if level == "ok":
        return False
    return True if k is None else k >= 2


def rss_mb(pid: Optional[int] = None) -> Optional[float]:
    """Resident memory of `pid` (this process by default) in MB, or None. One `ps` call (the same
    reading the health monitor's memory signal uses); on Linux /proc is read instead."""
    pid = os.getpid() if pid is None else int(pid)
    try:
        with open(f"/proc/{pid}/statm", encoding="ascii") as fh:
            pages = int(fh.read().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / MB, 1)
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    got = _libproc_rss(pid)          # cg165: no `ps` child per document / per supervisor sample
    if got is not None:
        return round(got / MB, 1)
    from . import health
    return health.rss_of([pid]).get(pid)


def footprint_mb(pid: Optional[int] = None) -> Optional[float]:
    """What `pid` (this process by default) really holds, in MB: on macOS the physical footprint,
    which counts memory the system has compressed or swapped out. Resident size does not: an
    engine that holds 12 GB reads as 5 GB resident on a Mac under memory pressure, so resident size
    cannot say which step made the process grow. One `proc_pid_rusage` call; elsewhere, and when
    that fails, the resident size."""
    pid = os.getpid() if pid is None else int(pid)
    if sys.platform == "darwin":
        global _LIBPROC
        try:
            import ctypes
            import struct
            if _LIBPROC is None:
                _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
            buf = ctypes.create_string_buffer(_RUSAGE_V0_SIZE)
            if _LIBPROC.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(0), buf) == 0:
                got = struct.unpack_from("<Q", buf.raw, _RUSAGE_FOOTPRINT_AT)[0]
                if got > 0:
                    return round(got / MB, 1)
        except Exception:  # noqa: BLE001 - a diagnostic: fall back to the resident size
            pass
    return rss_mb(pid)


_LIBPROC = None
_RUSAGE_V0_SIZE = 96        # struct rusage_info_v0: uuid[16] then 10 x uint64
_RUSAGE_FOOTPRINT_AT = 16 + 7 * 8      # ri_phys_footprint, after ri_resident_size
_PROC_PIDTASKINFO = 4
_TASKINFO_SIZE = 96         # struct proc_taskinfo: 6 x uint64 then 12 x int32


def _libproc_rss(pid: int) -> Optional[int]:
    """Resident bytes of `pid` by one `proc_pidinfo(PROC_PIDTASKINFO)` call (macOS), else None."""
    global _LIBPROC
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        if _LIBPROC is None:
            _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        buf = ctypes.create_string_buffer(_TASKINFO_SIZE)
        n = _LIBPROC.proc_pidinfo(ctypes.c_int(int(pid)), ctypes.c_int(_PROC_PIDTASKINFO),
                                  ctypes.c_uint64(0), buf, ctypes.c_int(_TASKINFO_SIZE))
        if n < 16:
            return None
        import struct
        _virtual, resident = struct.unpack_from("<QQ", buf.raw, 0)
        return int(resident) if resident > 0 else None
    except Exception:  # noqa: BLE001
        return None


# ── cg159: memory the OS can hand out, without a subprocess ──────────────────────────────────
#
# `calls/sttmodels.available_ram_bytes` ran `vm_stat` on every `/v1/calls/transcription` poll.
# Spawning a child from a multi-GB engine while the Mac is deep in swap took 34 s on 30 Nov. The
# same four counters come from one Mach call (`host_statistics64`, microseconds, no child), cached
# for `_TTL` seconds under one lock (one reader at a time; the others take its answer).

_AVAIL_LOCK = threading.Lock()
_MACH: Dict[str, object] = {}


def _mach_vm_counts() -> Optional[Dict[str, int]]:
    """{"free", "inactive", "speculative", "purgeable"} page counts from host_statistics64, or
    None off macOS / when the call fails."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        if "lib" not in _MACH:
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            lib.mach_host_self.restype = ctypes.c_uint32
            lib.host_statistics64.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p,
                                              ctypes.POINTER(ctypes.c_uint32)]
            lib.host_statistics64.restype = ctypes.c_int
            _MACH["lib"] = lib
            _MACH["host"] = lib.mach_host_self()       # one send right, kept for the process
        lib = _MACH["lib"]
        u32, u64 = ctypes.c_uint32, ctypes.c_uint64

        class VMStat64(ctypes.Structure):                 # <mach/vm_statistics.h>
            _fields_ = ([(n, u32) for n in ("free", "active", "inactive", "wire")]
                        + [(n, u64) for n in ("zero_fill", "reactivations", "pageins", "pageouts",
                                              "faults", "cow_faults", "lookups", "hits", "purges")]
                        + [(n, u32) for n in ("purgeable", "speculative")]
                        + [(n, u64) for n in ("decompressions", "compressions", "swapins",
                                              "swapouts")]
                        + [(n, u32) for n in ("compressor", "throttled", "external", "internal")]
                        + [("uncompressed_in_compressor", u64)])
        st = VMStat64()
        count = u32(ctypes.sizeof(VMStat64) // 4)         # HOST_VM_INFO64_COUNT
        if lib.host_statistics64(_MACH["host"], 4, ctypes.byref(st), ctypes.byref(count)) != 0:
            return None                                     # 4 = HOST_VM_INFO64
        return {"free": st.free, "inactive": st.inactive, "speculative": st.speculative,
                "purgeable": st.purgeable}
    except Exception:  # noqa: BLE001
        return None


def _page_bytes() -> int:
    try:
        n = int(os.sysconf("SC_PAGE_SIZE"))
        return n if n > 0 else 16384
    except (ValueError, OSError, AttributeError):
        return 16384


def parse_vm_stat(text: str) -> Optional[int]:
    """`vm_stat` output -> free + inactive + speculative + purgeable bytes (the fallback reader)."""
    try:
        lines = (text or "").splitlines()
        page = 16384
        if lines and "page size of" in lines[0]:
            page = int(lines[0].split("page size of")[1].split()[0])
        vals = {}
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            v = v.strip().rstrip(".")
            if v.isdigit():
                vals[k.strip()] = int(v)
        if not vals:
            return None
        return page * sum(vals.get(k, 0) for k in ("Pages free", "Pages inactive",
                                                    "Pages speculative", "Pages purgeable"))
    except (ValueError, IndexError):
        return None


def _read_available() -> Optional[int]:
    got = _mach_vm_counts()
    if got is not None:
        return sum(got.values()) * _page_bytes()
    if sys.platform == "darwin":                          # the old reader, only when Mach fails
        try:
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_vm_stat(out)
    mi = _meminfo()
    return mi.get("MemAvailable")


def available_bytes(fresh: bool = False) -> Optional[int]:
    """Memory the OS can hand out without swapping (free + inactive + speculative + purgeable
    pages on macOS, MemAvailable on Linux), or None. Cached `_TTL` seconds; one reader at a time."""
    with _AVAIL_LOCK:
        now = time.monotonic()
        hit = _CACHE.get("available")
        if hit is not None and not fresh and now - hit[0] < _TTL:
            return hit[1]
        got = _read_available()
        _CACHE["available"] = (time.monotonic(), got)
        return got


def _reset_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()

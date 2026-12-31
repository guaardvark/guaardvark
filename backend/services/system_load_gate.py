"""GlobalLoadGate — RAM + VRAM + load admission control for the whole box.

The freeze that motivated this: a self-driven GPU/model job on the single shared
16GB GPU + 60GB RAM box drove the machine into swap and locked up the operator's
PC. JobOperationGate serializes *GPU exclusivity*, but it does NOT model total
RAM/VRAM/CPU pressure — two CPU-heavy jobs (or a job plus several `claude` CLI
subprocesses, each carrying "shadow RAM") can still exhaust memory and freeze the
box without ever touching the GPU-exclusive slot.

GlobalLoadGate is a process-local admission gate. Before a heavy job starts, it
calls ``admit(JobWeight(...))``; admit blocks (up to ``timeout``) until the box
has headroom for the declared weight, or raises ``LoadGateTimeout``. It is
defense-in-depth on top of JobOperationGate, not a replacement.

Thresholds for THIS box (60GB RAM / 16GB VRAM / 16 threads):
    RAM available  < 6 GB   -> HARD block      (< 12 GB -> warn)
    swap used      > 8 GB   -> HARD block
    VRAM free      < 1.5 GB -> HARD block      (< 3 GB  -> warn)
    loadavg(1m)    > max(18, 1.125 x threads)    -> HARD block, and on Linux with
                     PSI only while CPU pressure > 15% over both 10 s and 60 s

The load average alone also counts tasks waiting on a disk and trails the
machine by minutes, so a slow drive being read could refuse GPU work with the
CPU idle, and a refusal outlived the contention behind it. Where the kernel has
pressure-stall information, CPU pressure must agree, which drops both cases
without refusing anything the load-average limit allowed.

Intent buffer (the "shadow RAM" cover): when a job is admitted we add its
``ram_gb`` to ``reserved_ram`` and hold it for ~60s. Spawned subprocesses (e.g.
``claude`` CLIs) don't show their RAM footprint immediately; reserving up front
keeps a second admit from over-committing before the first job's children have
materialized in psutil's numbers.

LOCK-ORDERING RULE (read before composing with JobOperationGate):
    acquire the GPU-exclusive slot FIRST (JobOperationGate.gpu_exclusive), THEN
    GlobalLoadGate.admit(). Releasing happens in reverse. Acquiring the load gate
    first while waiting on the GPU slot would let a load-gate holder sit on RAM
    headroom while blocked on the GPU — a self-inflicted deadlock under
    contention.

VRAM is read via ``nvidia-smi`` subprocess (no pynvml dependency added). If
``nvidia-smi`` is missing or fails, VRAM is treated as UNKNOWN and is NOT used to
block — degrade gracefully rather than refuse all work on a CPU-only host.
"""
from __future__ import annotations

import logging
import math
import os
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, Optional

import psutil

logger = logging.getLogger(__name__)


# ---- thresholds (this box) -------------------------------------------------

RAM_HARD_MIN_GB = 6.0      # hard-floor CAP; the effective floor scales down on small boxes
RAM_WARN_MIN_GB = 12.0     # below this -> warn (still admit)
SWAP_HARD_MAX_GB = 8.0     # above this swap used -> hard block
VRAM_HARD_MIN_GB = 1.5     # below this free VRAM -> hard block
VRAM_WARN_MIN_GB = 3.0     # below this -> warn (still admit)
LOADAVG_HARD_MAX = 18.0    # 1-min loadavg above this -> hard block (CPU pressure must agree where PSI exists)
# Scaled with the machine: 18 was set for 16 threads, and the limit only ever
# rises above it (more threads), never falls below.
LOADAVG_PER_THREAD = LOADAVG_HARD_MAX / 16

# CPU pressure (/proc/pressure/cpu "some": share of time runnable tasks waited for
# a CPU). Over the load-average limit, a job is refused only while both the 10 s
# and 60 s averages are above this, so a short burst does not refuse it and the
# gate clears seconds after contention ends.
# Measured 2026-10-04 on a 16-thread / 60 GB box: 18 busy processes (the old
# loadavg limit as real contention) held avg10 at 16.5-17.7% and drove avg60 to
# 14.4% in 90 s; 32 busy processes, 71% avg10; a 2-image Z-Image Turbo batch, 0%;
# 24 looping disk readers, 0% while loadavg climbed to 16.5. After the 18 stopped,
# avg10 fell under 10% in 6 s while loadavg stayed above 7 for a minute.
CPU_PRESSURE_HARD_MAX_PCT = 15.0
_CPU_PRESSURE_PATH = "/proc/pressure/cpu"


def _read_cpu_pressure() -> Optional[tuple[float, float]]:
    """(avg10, avg60) of CPU "some" pressure in percent, or None without PSI
    (macOS, kernels before 4.20, PSI disabled)."""
    try:
        with open(_CPU_PRESSURE_PATH) as f:
            for line in f:
                kind, *fields = line.split()
                if kind != "some":
                    continue
                values = dict(field.split("=", 1) for field in fields)
                return float(values["avg10"]), float(values["avg60"])
    except (OSError, KeyError, ValueError):
        return None
    return None


def loadavg_hard_max() -> float:
    """Load-average limit used where PSI is missing, scaled by thread count."""
    try:
        threads = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        threads = os.cpu_count() or 16
    return max(LOADAVG_HARD_MAX, LOADAVG_PER_THREAD * threads)


def _swap_hard_max_gb() -> float:
    """Swap hard-block threshold, overridable via GUAARDVARK_SWAP_HARD_MAX_GB.

    The 8 GB default is tuned for the 60 GB RAM Linux box that motivated this
    gate. macOS (Apple Silicon) holds swap "sticky" — it does not release it
    promptly after apps close — so a fixed 8 GB cap can permanently block
    legitimate work on a healthy Mac. Operators can raise it via env.
    """
    raw = os.environ.get("GUAARDVARK_SWAP_HARD_MAX_GB", "").strip()
    if raw:
        try:
            return float(raw)
        except ValueError:
            logger.warning("Invalid GUAARDVARK_SWAP_HARD_MAX_GB=%r; using default", raw)
    return SWAP_HARD_MAX_GB

# How long an admitted job's RAM reservation lingers to cover subprocess
# "shadow RAM" before psutil reflects it.
RESERVED_RAM_TTL_S = 60.0


def total_ram_gb() -> Optional[float]:
    """All the RAM this system sees, in GB, or None when psutil cannot say.

    Under WSL this is what the Linux VM was given (half the PC's RAM unless
    ``memory=`` is set in .wslconfig), not the PC's total: it is the RAM jobs
    here can use."""
    try:
        return psutil.virtual_memory().total / (1024 ** 3)
    except Exception:  # noqa: BLE001
        return None


def effective_ram_hard_min_gb(total_gb: Optional[float] = None) -> float:
    """Hard RAM floor for this machine: RAM_HARD_MIN_GB, capped at 10% of total RAM.

    A FIXED 6 GB floor is ~20% of a 32 GB machine but ~5% of a 128 GB one. On 32 GB
    boxes that made the default image model unadmittable at ANY moment: it declares
    ~21 GB, so the gate demanded 21 + 6 = 27 GB against the ~25 GB such a machine ever
    has available. Guaardvark refused to run its own recommended model, with no
    configuration that could help (this constant was not overridable).

    Scaling by total RAM keeps large machines exactly as protected as before -
    min() means the floor can only ever shrink, never grow.

    Override with GUAARDVARK_RAM_HARD_MIN_GB (float, GB) to pin an explicit value.
    ``total_gb`` prices another machine size (tests, listings); None reads this one.
    """
    override = os.environ.get("GUAARDVARK_RAM_HARD_MIN_GB")
    if override:
        try:
            return float(override)
        except ValueError:
            logger.warning("Ignoring non-numeric GUAARDVARK_RAM_HARD_MIN_GB=%r", override)
    if total_gb is None:
        total_gb = total_ram_gb()
    if total_gb is None:
        return RAM_HARD_MIN_GB
    return min(RAM_HARD_MIN_GB, total_gb * 0.10)


# The render-time stop (offline_image_generator's denoise RAM watchdog). 8 GB
# was set on the 60 GB box the admission floor was tuned on (psutil reports
# 59.2 GB there). Like the admission floor it is a share of total RAM with a
# cap: 15% of total, at most 8 GB, so every machine from ~54 GB up keeps 8 GB
# (or 6% of total once that is more, above ~133 GB), and on smaller ones it
# stays above the 10% admission floor.
RENDER_RAM_STOP_GB = 8.0
RENDER_RAM_STOP_SHARE = 0.15


def render_ram_stop_gb(total_gb: Optional[float] = None) -> float:
    """Free RAM below which a running render is stopped, for this machine.

    A fixed 8 GB meant a 15 GB machine could not keep a render going even when
    admission let it start (8 GB free is more than half of it). Override with
    GUAARDVARK_MIN_FREE_RAM_GB."""
    override = os.environ.get("GUAARDVARK_MIN_FREE_RAM_GB")
    if override:
        try:
            return float(override)
        except ValueError:
            logger.warning("Ignoring non-numeric GUAARDVARK_MIN_FREE_RAM_GB=%r", override)
    if total_gb is None:
        total_gb = total_ram_gb()
    if total_gb is None:
        return RENDER_RAM_STOP_GB
    return max(min(RENDER_RAM_STOP_GB, total_gb * RENDER_RAM_STOP_SHARE), 0.06 * total_gb)


def running_under_wsl() -> bool:
    """True under WSL1 or WSL2, by the marker scripts/platform/detect.sh reads."""
    try:
        with open("/proc/version", encoding="utf-8", errors="replace") as fh:
            text = fh.read().lower()
    except OSError:
        return False
    return "microsoft" in text or "wsl" in text


# How to give Ubuntu more RAM under WSL. %UserProfile% is the Windows variable,
# shown as the person would type it.
WSL_MEMORY_HINT = (
    "WSL gives Ubuntu half of the PC's RAM unless memory= is set: add "
    "memory=<size>GB under [wsl2] in %UserProfile%\\.wslconfig (for example "
    "memory=24GB on a 32 GB PC), then run wsl --shutdown in PowerShell and start "
    "Guaardvark again"
)


# What Guaardvark and the system under it hold with no model loaded, in GB. A job
# has all the RAM the system sees, less this. Measured with chat models unloaded, on
# Windows 11 with WSL: 2.83 GB 22 minutes after the start, just after installing an
# image model (2026-12-31; with memory=10GB that left 6.9 GB for a picture that needs
# 7.0), 2.35 GB after two chats (2026-12-30). In a Linux container 1.6 to 2.2 GB. The
# highest figure, because a first picture follows an install; ram_fits_beside_app
# lets RAM that is free right now overrule it.
APP_RAM_GB = 2.9

# What of ``memory=`` in .wslconfig Ubuntu gets to see: 7.75 GB of 8 (WSL 3.0.5,
# kernel 6.18, 2026-12-30).
WSL_SEEN_SHARE = 0.965


def available_ram_gb() -> Optional[float]:
    """RAM free for a new job right now, in GB, or None when psutil cannot say."""
    try:
        return psutil.virtual_memory().available / (1024 ** 3)
    except Exception:  # noqa: BLE001
        return None


def ram_fits_beside_app(ram_gb: Optional[float], total_gb: Optional[float] = None,
                        available_gb: Optional[float] = None) -> Optional[bool]:
    """Whether a job needing ``ram_gb`` can start here while Guaardvark runs: its
    need, the hard floor and Guaardvark's own RAM within all the system sees.

    What the model cards, the first-install suggestion and Auto's choice ask.
    ram_fits_machine leaves the app out, so on 7.75 GB it passed a 6 GB model
    that admission, which reads the RAM left, then refused every time. True as
    well when ``available_gb`` (the RAM free now) already takes the job, so a
    machine leaner than the measured ones keeps what it can start."""
    fits = ram_fits_machine(ram_gb, total_gb)
    if fits is not True:
        return fits
    if total_gb is None:
        total_gb = total_ram_gb()
    need = float(ram_gb) + effective_ram_hard_min_gb(total_gb)
    if available_gb is not None and need <= available_gb:
        return True
    return need + APP_RAM_GB <= total_gb


def wsl_memory_for_gb(ram_gb: float) -> int:
    """The smallest whole ``memory=`` (GB) under which a job needing ``ram_gb``
    starts beside Guaardvark."""
    size = math.ceil(float(ram_gb) + APP_RAM_GB)
    while ram_fits_beside_app(ram_gb, size * WSL_SEEN_SHARE) is not True:
        size += 1
    return size


def app_memory_gb() -> Optional[int]:
    """The memory (GB) the Windows app's menu offers Guaardvark on this PC, or None
    without that menu: started from a terminal, an app older than the menu, or a PC
    it offers nothing on. The app passes it when it starts Guaardvark
    (desktop/platform/windows.js)."""
    try:
        size = int(os.environ.get("GUAARDVARK_APP_MEMORY_GB") or 0)
    except ValueError:
        return None
    return size if size > 0 and running_under_wsl() else None


def _app_menu_advice(menu_gb: int, total_gb: Optional[float], ram_gb: Optional[float]) -> str:
    """ram_advice for a person who has the Windows app's memory menu."""
    if ram_gb is not None and wsl_memory_for_gb(ram_gb) > menu_gb:
        return (
            f"pick a lighter model: with this one Guaardvark needs {wsl_memory_for_gb(ram_gb)} GB "
            f"of the PC's memory, and this PC can give it {menu_gb} GB"
        )
    if total_gb is not None and total_gb >= menu_gb * WSL_SEEN_SHARE - 0.2:
        return (
            f"stop something else that is running in Guaardvark, or pick a lighter model. "
            f"Guaardvark already has the {menu_gb} GB this PC can give it"
        )
    return (
        f"give Guaardvark {menu_gb} GB: press Alt in its window, open the Guaardvark menu and "
        "choose Memory for Guaardvark. Or pick a lighter model, where there is one"
    )


def ram_advice(total_gb: Optional[float] = None, ram_gb: Optional[float] = None) -> str:
    """What to do about a job this system has too little RAM for. With the job's
    ``ram_gb``, the advice under WSL names the size to set. The Windows app's own
    menu comes before editing .wslconfig by hand."""
    menu_gb = app_memory_gb()
    if menu_gb is not None:
        return _app_menu_advice(menu_gb, total_ram_gb() if total_gb is None else total_gb, ram_gb)
    if running_under_wsl():
        if ram_gb is not None:
            return (
                f"give Ubuntu more RAM: write memory={wsl_memory_for_gb(ram_gb)}GB under [wsl2] in "
                "%UserProfile%\\.wslconfig, run wsl --shutdown in PowerShell and start Guaardvark "
                "again. Or pick a lighter model, where there is one"
            )
        if total_gb is None:
            total_gb = total_ram_gb()
        seen = f"Ubuntu sees {total_gb:.1f} GB. " if total_gb else ""
        return f"pick a lighter model, or give Ubuntu more RAM. {seen}{WSL_MEMORY_HINT}"
    return "pick a lighter model or add system RAM"


def ram_fits_machine(ram_gb: Optional[float], total_gb: Optional[float] = None) -> Optional[bool]:
    """Whether a job needing ``ram_gb`` can ever be admitted on this machine:
    its need plus the hard floor within all the RAM the system sees.

    What a job is refused on before the GPU is claimed. A model is offered on
    ram_fits_beside_app, which also counts Guaardvark itself. None when either
    number is unknown, which callers treat as fitting (never refuse on a guess)."""
    if ram_gb is None:
        return None
    if total_gb is None:
        total_gb = total_ram_gb()
    if total_gb is None:
        return None
    return float(ram_gb) + effective_ram_hard_min_gb(total_gb) <= total_gb


def ram_capacity_refusal(ram_gb: Optional[float], total_gb: Optional[float] = None) -> Optional[str]:
    """Why a job needing ``ram_gb`` can never run here, or None when it can
    (or when RAM cannot be read)."""
    if total_gb is None:
        total_gb = total_ram_gb()
    if ram_fits_machine(ram_gb, total_gb) is not False:
        return None
    floor = effective_ram_hard_min_gb(total_gb)
    return (
        f"this job needs {float(ram_gb):.1f} GB of system RAM (not VRAM) plus a "
        f"{floor:.1f} GB floor, and this system has {total_gb:.1f} GB in all, so "
        f"waiting will not help; {ram_advice(total_gb, ram_gb)}."
    )



def ram_refusal_beside_app(ram_gb: float) -> Optional[str]:
    """Why a job that was just refused for RAM will be refused again, or None when
    waiting may help. Asked after admission has read the RAM that is really free
    (chat models already unloaded), never instead of it."""
    total_gb = total_ram_gb()
    if ram_fits_beside_app(ram_gb, total_gb) is not False:
        return None
    floor = effective_ram_hard_min_gb(total_gb)
    free = available_ram_gb()
    left = f", and {free:.1f} GB of them are free with Guaardvark running" if free is not None else ""
    return (
        f"this job needs {float(ram_gb):.1f} GB of free system RAM (not VRAM) plus a {floor:.1f} GB "
        f"floor. This system has {total_gb:.1f} GB in all{left}, so waiting will not help; "
        f"{ram_advice(total_gb, ram_gb)}."
    )


GB = 1024 ** 3


class LoadGateTimeout(Exception):
    """Raised by admit() when headroom never appears within the timeout."""


@dataclass
class JobWeight:
    """Declared resource footprint of a job seeking admission."""
    ram_gb: float = 0.0
    vram_gb: float = 0.0
    cpu_cores: float = 0.0


@dataclass
class _Reservation:
    ram_gb: float
    expires_at: float


@dataclass
class LoadReading:
    ram_avail_gb: float
    swap_used_gb: float
    loadavg_1m: float
    vram_free_gb: Optional[float]  # None == unknown (degrade gracefully)
    reserved_ram_gb: float = 0.0
    # (avg10, avg60) CPU pressure in percent; None without PSI.
    cpu_pressure: Optional[tuple[float, float]] = None

    @property
    def effective_ram_avail_gb(self) -> float:
        """Available RAM minus our outstanding intent reservations."""
        return self.ram_avail_gb - self.reserved_ram_gb


def _read_vram_free_gb_rocm() -> Optional[float]:
    """Free VRAM in GB on the AMD card with the most VRAM; None without a rocm-smi answer."""
    from backend.services.hardware_detector import probe_amd_vram_bytes

    card = probe_amd_vram_bytes()
    if card is None:
        return None
    total, used = card
    return (total - used) / GB


def _read_vram_free_gb() -> Optional[float]:
    """Free VRAM in GB via nvidia-smi, else rocm-smi. None when neither answers.

    Returning None (UNKNOWN) is deliberate: a missing nvidia-smi means either a
    CPU-only host or a probe failure — neither should hard-block all work.
    """
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.SubprocessError, OSError) as e:
        logger.debug("nvidia-smi unavailable for VRAM probe (%s) — trying rocm-smi", e)
        return _read_vram_free_gb_rocm()

    if result.returncode != 0:
        logger.debug("nvidia-smi returned %s — trying rocm-smi", result.returncode)
        return _read_vram_free_gb_rocm()

    line = (result.stdout or "").strip().splitlines()
    if not line:
        return None
    try:
        # First GPU only (this box has one).
        free_mb = float(line[0].strip().split(",")[0])
    except (ValueError, IndexError):
        logger.debug("could not parse nvidia-smi output %r — VRAM UNKNOWN", result.stdout)
        return None
    return free_mb / 1024.0


class GlobalLoadGate:
    """Process-local RAM/VRAM/CPU admission gate. Singleton via get_load_gate()."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._reservations: list[_Reservation] = []
        # Notified whenever a reservation is released / expires so blocked
        # admit() callers re-check promptly instead of only on poll.
        self._cond = threading.Condition(self._lock)

    # ---- reservation bookkeeping ------------------------------------------

    def _prune_expired(self) -> None:
        now = time.monotonic()
        self._reservations = [r for r in self._reservations if r.expires_at > now]

    def _reserved_ram_gb(self) -> float:
        self._prune_expired()
        return sum(r.ram_gb for r in self._reservations)

    # ---- reading the box --------------------------------------------------

    def read(self) -> LoadReading:
        """Snapshot current system load (plus our reserved RAM)."""
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        try:
            load1 = os.getloadavg()[0]
        except (OSError, AttributeError):
            load1 = 0.0
        with self._lock:
            reserved = self._reserved_ram_gb()
        return LoadReading(
            ram_avail_gb=vm.available / GB,
            swap_used_gb=sw.used / GB,
            loadavg_1m=load1,
            vram_free_gb=_read_vram_free_gb(),
            reserved_ram_gb=reserved,
            cpu_pressure=_read_cpu_pressure(),
        )

    def _blocking_reason(self, weight: JobWeight, reading: LoadReading) -> Optional[str]:
        """Return a human-readable reason to block, or None if admittable."""
        eff_ram = reading.effective_ram_avail_gb
        # The job needs its declared ram on top of the hard floor.
        ram_floor = effective_ram_hard_min_gb()
        if eff_ram - weight.ram_gb < ram_floor:
            return (
                f"system RAM too low (not VRAM): {eff_ram:.1f} GB available "
                f"(reserved {reading.reserved_ram_gb:.1f} GB), "
                f"need {weight.ram_gb:.1f} GB + {ram_floor:.1f} GB floor. "
                f"Swap does not count; {ram_advice()}"
            )
        if reading.swap_used_gb > _swap_hard_max_gb():
            return f"swap in use: {reading.swap_used_gb:.1f} GB > {_swap_hard_max_gb():.0f} GB"
        limit = loadavg_hard_max()
        if reading.loadavg_1m > limit:
            if reading.cpu_pressure is None:
                return f"loadavg high: {reading.loadavg_1m:.1f} > {limit:.0f}"
            avg10, avg60 = reading.cpu_pressure
            if avg10 > CPU_PRESSURE_HARD_MAX_PCT and avg60 > CPU_PRESSURE_HARD_MAX_PCT:
                return (
                    f"CPU busy: tasks waited for a CPU {avg10:.0f}% of the last 10 s "
                    f"and {avg60:.0f}% of the last minute; load average "
                    f"{reading.loadavg_1m:.0f} (limit {limit:.0f})"
                )
        # VRAM only blocks when we actually know it (None == unknown == OK).
        if reading.vram_free_gb is not None:
            if reading.vram_free_gb - weight.vram_gb < VRAM_HARD_MIN_GB:
                return (
                    f"VRAM too low: {reading.vram_free_gb:.1f} GB free, "
                    f"need {weight.vram_gb:.1f} GB + {VRAM_HARD_MIN_GB:.1f} GB floor"
                )
        return None

    def _warn_if_marginal(self, reading: LoadReading) -> None:
        if reading.effective_ram_avail_gb < RAM_WARN_MIN_GB:
            logger.warning(
                "GlobalLoadGate: RAM marginal — %.1f GB available (reserved %.1f GB)",
                reading.effective_ram_avail_gb, reading.reserved_ram_gb,
            )
        if reading.vram_free_gb is not None and reading.vram_free_gb < VRAM_WARN_MIN_GB:
            logger.warning(
                "GlobalLoadGate: VRAM marginal — %.1f GB free", reading.vram_free_gb,
            )

    # ---- admit / release --------------------------------------------------

    def admit(self, weight: JobWeight, timeout: float = 0.0) -> None:
        """Block until the box has headroom for ``weight``, then reserve it.

        Adds ``weight.ram_gb`` to the intent buffer (held ~RESERVED_RAM_TTL_S)
        so concurrent admits don't over-commit before subprocess RAM lands in
        psutil. Raises LoadGateTimeout if headroom never appears in ``timeout``
        seconds (timeout=0 means a single check — fail fast, do not block).
        """
        deadline = time.monotonic() + timeout
        poll = 0.5
        with self._cond:
            while True:
                reading = self.read()
                reason = self._blocking_reason(weight, reading)
                if reason is None:
                    self._warn_if_marginal(reading)
                    self._reservations.append(
                        _Reservation(
                            ram_gb=weight.ram_gb,
                            expires_at=time.monotonic() + RESERVED_RAM_TTL_S,
                        )
                    )
                    logger.debug(
                        "GlobalLoadGate admitted weight(ram=%.1f vram=%.1f cpu=%.1f)",
                        weight.ram_gb, weight.vram_gb, weight.cpu_cores,
                    )
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LoadGateTimeout(f"GlobalLoadGate blocked: {reason}")
                # Wait on the condition (woken by release) or poll, whichever first.
                self._cond.wait(timeout=min(poll, remaining))

    def release(self, weight: JobWeight) -> None:
        """Release the intent reservation for ``weight`` (idempotent-ish).

        Drops the oldest reservation matching this weight's ram_gb. Expired
        reservations are pruned regardless, so a missed release self-heals after
        RESERVED_RAM_TTL_S.
        """
        with self._cond:
            self._prune_expired()
            for i, r in enumerate(self._reservations):
                if abs(r.ram_gb - weight.ram_gb) < 1e-9:
                    del self._reservations[i]
                    break
            self._cond.notify_all()


# ---- singleton -------------------------------------------------------------

_LOAD_GATE_SINGLETON: Optional[GlobalLoadGate] = None
_LOAD_GATE_LOCK = threading.Lock()


def get_load_gate() -> GlobalLoadGate:
    global _LOAD_GATE_SINGLETON
    if _LOAD_GATE_SINGLETON is None:
        with _LOAD_GATE_LOCK:
            if _LOAD_GATE_SINGLETON is None:
                _LOAD_GATE_SINGLETON = GlobalLoadGate()
    return _LOAD_GATE_SINGLETON


@contextmanager
def system_load_admit(weight: JobWeight, timeout: float = 0.0) -> Iterator[None]:
    """Admit ``weight`` for the duration of the block; release on exit.

    Remember the lock-ordering rule: enter the GPU-exclusive slot FIRST, then
    this. Example::

        with gate.gpu_exclusive(JobKind.VIDEO_RENDER, rid):
            with system_load_admit(JobWeight(ram_gb=8, vram_gb=10), timeout=120):
                ...render...
    """
    g = get_load_gate()
    g.admit(weight, timeout=timeout)
    try:
        yield
    finally:
        g.release(weight)

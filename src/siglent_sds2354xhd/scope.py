"""Typed driver for the Siglent SDS2354X HD over a `Transport`.

Command spellings are the short forms the first hardware probe saw answered for
*queries* (docs/research/probe-findings.md). Setter spellings are the same
headers with an argument, per the programming guide (EN11D/EN11G); setters and
any query the probe did not send were marked TODO-VERIFY; what the first live session measured is
labelled "measured" and the rest is still TODO-VERIFY, listed in
docs/protocol-notes.md ("Not yet verified on hardware").

Two firmware behaviours shape the design:

* A query the firmware does not know gets no reply (and `-113` in the error
  queue): `NoReply`, with the error-queue text attached.
* A value query for a feature that is switched off can hang the whole SCPI
  processor, display and front panel included, until it is forcibly powered off
  (seen with cursor queries while cursors were off). So no method here asks
  for a computed value without first confirming the owning feature is on, and a
  scope that stops answering is reported as `InstrumentUnresponsive` once, after
  which this object refuses to send anything more.

Every setter drains the error queue afterwards and raises `CommandRejected`
if the scope queued anything.
"""

from __future__ import annotations

import functools
import hashlib
import math
import os
import re
import secrets
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, ClassVar, Iterator

from .blocks import extract_png, parse_block
from .errors import (TransportError, WriteTimeout, hang_guidance, BlockError, CommandRejected, InstrumentUnresponsive, NoReply, NotAllowed, NotConfirmed,
                     ScopeError, SdsError)
from .safety import check_raw
from .scpi import (MEASURE_ITEMS, ScpiError, canon_reply, choose, fmt_num, onoff, parse_bool, parse_error,
                   parse_float, parse_float_or_none, parse_int, quote, unquote)

from .extras import ExtrasMixin
from .liveness import LivenessMixin
from .panel import Bracket, PanelMixin, RecordingTransport, debug_target
from . import leftover as _leftover
from . import selfcal as _selfcal
from .selfcal import SelfCalMixin
from .state import PROCESS as _PROCESS_STATE, RECOVERY, SharedState
from .transport import Transport, open_transport
from .wavedesc import decode_preamble
from .waveform import Waveform, decode_samples

DEFAULT_TIMEOUT_S = 5.0
LIVENESS_TIMEOUT_S = 2.0  # first look at "is it answering at all" after a missed reply
HEALTH_TIMEOUT_S = 20.0  # then how long a busy scope is given before it is called hung
SCREENSHOT_TIMEOUT_S = 20.0  # observed 1.8 s; the scope renders the image
PREAMBLE_TIMEOUT_S = 10.0
WAVEFORM_TIMEOUT_S = 30.0  # per chunk; the guide's own example uses 30 s
SLOW_TIMEOUT_S = 30.0  # autoset, reset
GRID_DIVISIONS = 10  # horizontal divisions, guide EN11G p.759 (SDS2000X HD)

CHANNELS = (1, 2, 3, 4)
COUPLINGS = ("DC", "AC", "GND")
BANDWIDTHS = ("FULL", "20M", "200M")
IMPEDANCES = ("ONEMeg", "FIFTy")
IMPEDANCE_ALIASES = {"1M": "ONEMeg", "1MOHM": "ONEMeg", "1MEG": "ONEMeg", "50": "FIFTy",
                     "50OHM": "FIFTy"}
UNITS = ("V", "A", "W", "U")
ACQ_TYPES = ("NORMal", "PEAK", "AVERage", "ERES")
TRIGGER_MODES = ("AUTO", "NORMal", "SINGle", "FTRIG")
SLOPES = ("RISing", "FALLing", "ALTernate")
TRIGGER_COUPLINGS = ("DC", "AC", "LFReject", "HFReject")
DVM_MODES = ("DCavg", "DCRMs", "ACRMs", "PKPK", "AMPLitude")
AVERAGE_COUNTS = (4, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192)
ERES_BITS = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0)
WIDTHS = ("BYTE", "WORD")
STOPPED_STATES = ("STOP", "FSTOP")
# The trigger statuses that mean "not stopped" (`trigger_status`), lower case. A stop entry of the leftover record is dropped only on one
# of these. TODO-VERIFY: the full vocabulary of `:TRIG:STAT?` on this unit was not collected (docs/protocol-notes.md).
RUNNING_STATES = ("auto", "arm", "ready", "trig'd", "roll")

# Measured on hardware (function check part A): the memory depths the unit accepts depend on the channels that are on.
DEPTHS_FAST = ("20k", "200k", "2M", "20M")  # one channel, or C1+C3, C2+C4, C1+C4, C2+C3: 2 GSa/s per channel
DEPTHS_SLOW = ("10k", "100k", "1M", "10M")  # C1+C2, C3+C4, or three or four channels: 1 GSa/s per channel
FAST_PAIRS = ((1, 3), (2, 4), (1, 4), (2, 3))
ACQ_SETTLE_S = 3.0  # :ACQ:SRAT? / :ACQ:POIN? lag a depth change by 1-1.5 s even after *OPC? (38 of 48 cases)
# A fetch on a RUNNING acquisition this soon after a memory-depth change is refused. The reason is a suspicion, not a finding: the unit was last
# seen acquiring just before a batch (timebase, depth 2M, a 100-point fetch while running, depth 20M, another fetch, timebase) and was found not
# acquiring a few seconds later. Revise or drop this when the cause is known (docs/protocol-notes.md, "Dead acquisition").
RUNNING_FETCH_AFTER_DEPTH_S = 5.0
RECENT_CHANGE_S = 5.0  # a setting changed by this driver less than this long ago may not have reached the readings yet
MEASURE_LAG_WINDOW_S = 10.0  # after a change the readout can lag for several seconds (stale for 8 s in one experiment)
MEASURE_REREAD_S = 0.4  # a second read this long after the first: values that do not change between reads are not evidence of freshness
VOLT_LEVEL_ITEMS = ("MAX", "MIN", "TOP", "BASE", "MEAN", "CMEAN", "RMS", "CRMS", "MEDIAN")
MEASURE_SETTLE_S = 1.5  # live check: a measurement 0.3 s after a range change still showed the previous range's values
DVM_SETTLE_S = 1.5  # the DVM reading lags a mode change by about 1 s
TIMEBASE_MIN = 1e-9  # 1 ns/div, the smallest the unit offers
COUNTER_BELOW_RANGE = 1.0  # the counter answers 1.0 when the frequency is below its range (the screen shows < 2.0 Hz)


def _in_flight(fn):
    """For the methods that call the transport: an interrupt (Ctrl-C and its kind, `Scope._is_interrupt`) that lands while one of them
    runs may have left a command with the scope and its reply unread, so the object is marked out of step and `_guard()` refuses every
    further command until `sync()`. Applied to every method that touches `self.transport`."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except BaseException as e:
            if Scope._is_interrupt(e):
                self._mark_out_of_step(e)
            raise
    return wrapper


def depth_points(text: str) -> float:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmM]?)\s*", text)
    if not m:
        raise ValueError(f"not a memory depth: {text!r}")
    return float(m.group(1)) * {"": 1.0, "k": 1e3, "m": 1e6}[m.group(2).lower()]


def allowed_depths(on: list[int]) -> tuple[str, ...]:
    return DEPTHS_FAST if len(on) == 1 or tuple(sorted(on)) in FAST_PAIRS else DEPTHS_SLOW

_MEM_DEPTH = re.compile(r"^\d+(\.\d+)?[kKmM]?$")
_UNRESPONSIVE = ("the scope's SCPI processor is not answering (no reply to {what}, and then none to "
                 "the sync check in {wait:g} s). Treat it as hung. " + "{guidance}")
_PROBABLE_HANG = ("the scope logged -200 (Execution error) after {what} got no reply. That is how the cursor hang "
                  "seen on this unit started: it may stop answering at any moment. Treat it as probably hung. "
                  "{guidance}")
_WRITE_HANG = ("the scope is not accepting commands: USB bulk-OUT writes time out ({what}). {guidance}")


def _chan(n: int) -> int:
    if n not in CHANNELS:
        raise ValueError(f"channel must be 1-4, not {n!r}")
    return n


def _source(src: str) -> str:
    s = str(src).strip().upper()
    m = re.fullmatch(r"(?:C|CH|CHAN)?([1-4])", s)
    if not m:
        raise ValueError(f"source must be C1-C4, not {src!r}")
    return f"C{m.group(1)}"


@dataclass
class Identity:
    manufacturer: str
    model: str
    serial: str
    firmware: str

    @property
    def model_ok(self) -> bool:
        return self.model.upper().startswith("SDS2") and self.model.upper().endswith("HD")

    def to_dict(self) -> dict:
        return {**asdict(self), "model_ok": self.model_ok}


@dataclass
class ChannelState:
    channel: int
    enabled: bool
    scale: float
    offset: float
    coupling: str
    bandwidth_limit: str
    probe: float
    impedance: str
    unit: str
    invert: bool
    skew: float
    label_visible: bool
    label_text: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TimebaseState:
    scale: float
    delay: float
    reference_position: float
    zoom_enabled: bool
    zoom_scale: float
    coerced: bool = False  # a value was snapped or clipped by the scope (see notes)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        if not d["coerced"]:
            del d["coerced"], d["notes"]
        return d


@dataclass
class AcquisitionState:
    type: str
    mode: str
    sample_rate: float
    memory_depth: str
    points: int
    resolution: str
    interpolation: bool
    sequence: bool
    settled: bool = True  # False: the rate and points could not be confirmed consistent with the depth and timebase
    coerced: bool = False  # the scope changed a requested value (see notes)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        if d["settled"] and not d["coerced"] and not d["notes"]:
            del d["settled"], d["coerced"], d["notes"]
        return d


@dataclass
class TriggerState:
    """The edge fields are None unless the trigger type is EDGE: the edge
    queries were only exercised with an edge trigger selected."""

    mode: str
    type: str
    status: str
    source: str | None = None
    level: float | None = None
    slope: str | None = None
    coupling: str | None = None
    holdoff: float | None = None
    holdoff_mode: str | None = None  # OFF, EVENts or TIME: the hold-off time only applies for TIME

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Scope(LivenessMixin, PanelMixin, SelfCalMixin, ExtrasMixin):
    """One scope behind one transport. Not thread-safe: one command in flight."""

    transport: Transport
    timeout: float = DEFAULT_TIMEOUT_S
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    liveness_timeout: float = LIVENESS_TIMEOUT_S
    health_timeout: float = HEALTH_TIMEOUT_S
    quiet_timeout: float = 0.05  # how long "nothing more is coming" is waited for at session start
    # (replies take 1-3 ms; each timed-out read also costs a USB abort/clear, so every window is ~25 ms more)
    dead: str | None = field(default=None, init=False)
    # Set when an interrupt (Ctrl-C and its kind) landed in the middle of a command: a reply may be unread, so the next replies could
    # answer the wrong queries. `_guard()` refuses everything until a `sync()` that SUCCEEDS, which clears it.
    out_of_step: str | None = field(default=None, init=False)
    # The command whose reply was missed, while the check that follows it (`_alive`) has not reached a verdict
    _missed_reply: str | None = field(default=None, init=False, repr=False)
    # The leftover record (leftover.py): why the last update of it failed (None: it is on disk), and this session's marker
    _leftover_problem: str | None = field(default=None, init=False, repr=False)
    _session_marked: bool = field(default=False, init=False, repr=False)
    _session_wanted: bool = field(default=False, init=False, repr=False)
    _leftover_latest: float = field(default=-math.inf, init=False, repr=False)
    # The original `*ESE` when an interrupt stopped a sentinel exchange before the original was written back (the unit may hold the token)
    _ese_unrestored: int | None = field(default=None, init=False, repr=False)
    sync_method: str | None = field(default=None, init=False)  # "ese", "idn" or None (not yet synced)
    _ese_original: int | None = field(default=None, init=False, repr=False)
    _idn_text: str | None = field(default=None, init=False, repr=False)
    _last_token: int = field(default=0, init=False, repr=False)
    sync_mode: str = field(default_factory=lambda: os.environ.get("SDS2354XHD_SYNC", "auto").strip().lower())
    sync_info: dict = field(default_factory=dict, init=False)
    wallclock: Callable[[], float] = field(default=time.time, repr=False)  # wall clock for the shared settle state (tests inject one)
    monoclock: Callable[[], float] = field(default=_selfcal.monotonic, repr=False)  # counts through host sleep; with the wall clock: the conservative time since a self-calibration start
    _shared: SharedState | None = field(default=None, init=False, repr=False)
    # Live-test switch (status.py): lets the spec-driven setters that are not yet verified be sent. No tool
    # sets it; known-hang setters stay refused regardless.
    allow_unverified: bool = field(default=False, init=False)
    # Per process: once the `*ESE` sentinel has failed to read back (or the scope rejected it),
    # it is not tried again by any Scope in this process. The reason is in `sync_info`.
    _ese_disabled: ClassVar[str | None] = None

    # ------------------------------------------------------------ low level
    def _guard(self) -> None:
        if self.dead:
            raise InstrumentUnresponsive(self.dead)
        if self.out_of_step:
            raise ScopeError(self.out_of_step)

    def _mark_out_of_step(self, exc: BaseException) -> None:
        """Called for an interrupt: from here on this object sends nothing until `sync()`."""
        if self.out_of_step is None:
            self.out_of_step = (
                f"refused, nothing was sent: an earlier call on this Scope was interrupted ({type(exc).__name__}) and a command may have "
                "been in flight with its reply unread, so the next replies could answer the wrong queries. "
                + (self._hang_warning() + " Only if it is alive: call" if self._missed_reply else "Call")
                + " sync() on this Scope (it puts the reply stream in step), or close it and connect() again; then read back what the "
                "interrupted call may have left changed")

    def _hang_warning(self) -> str:
        """For an interrupt that stopped the check which follows a missed reply: the scope may be hung, and `sync()` writes to it."""
        return (f"THE SCOPE HAD NOT ANSWERED {self._missed_reply} when the call was interrupted, and the check whether it is still "
                "answering did not finish: it may be hung. Look at its screen and front panel BEFORE anything else: if the display is "
                "frozen or the panel is dead, send nothing (no sync(), no new session) and power it off and on as for a hang.")

    def write(self, command: str, *, timeout: float | None = None, check: bool = True, mark: bool = True) -> None:
        """Send a command, then read the error queue; raises CommandRejected if
        the scope queued errors. If the scope cannot confirm (the error-queue
        read gets no reply), the setting may or may not have been applied, and
        the error says so; if it is not answering at all that is
        InstrumentUnresponsive."""
        self._guard()
        self._send(command, timeout or self.timeout, mark)
        if not check:
            return
        self._confirm(command)

    @staticmethod
    def _affects_readings(command: str) -> bool:
        """Does this write change something the readings depend on? Everything does except `*CLS` and the waveform readout
        pointers (`:WAVeform:...`)."""
        head = command.strip().split(" ")[0].lstrip(":").upper()
        return not (head.startswith("*CLS") or head.startswith("WAV"))

    @_in_flight
    def _send(self, command: str, timeout: float, mark: bool = True) -> None:
        """transport.write, with a USB write timeout latched as a hang (the second observed hang class). THE choke point for
        every write the driver makes (typed setters, the settings engine and area tools, trigger/decode/math, raw writes,
        autoset, recall default, run/stop/single/force): the change is recorded BEFORE the command is sent, so a write that
        fails half way still counts as a change. `mark=False` is for the driver's own plumbing (measurement items)."""
        if mark and self._affects_readings(command):
            self._mark_changed()
        if self._changes_depth(command):
            self._note_depth_change()  # whoever sends it (typed setter, raw write, channel switch): recorded BEFORE it goes out
        try:
            self.transport.write(command, timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None

    def _confirm(self, command: str) -> None:
        try:
            errors = self.drain_errors()
        except NoReply as e:
            dead = self._alive_after_miss(command, shown=f"the error-queue read (':SYST:ERR?') after {command!r}")
            if dead:
                raise dead from None
            raise ScopeError(f"sent {command!r} but the scope did not answer the error-queue check: the "
                             "setting may or may not have been applied; read it back") from e
        if errors:
            raise CommandRejected(command, errors)

    def slow_write(self, command: str, timeout: float = SLOW_TIMEOUT_S) -> None:
        """For operations that keep the scope busy (autoset, reset, recall,
        memory-depth changes): send, wait on `*OPC?` with a generous timeout, and
        only then read the error queue, so a busy scope is not mistaken for a
        silent one. Measured: `*OPC?` waits (autoset 3.46 s, memory depth 0.9 s)."""
        self._guard()
        self._send(command, self.timeout)
        self._await_completion(command, timeout)
        self._confirm(command)

    def _await_completion(self, command: str, timeout: float) -> None:
        """Wait on `*OPC?`. If it is not answered in time but the scope is still
        answering, read the error queue anyway (a rejection is reported as such)
        and say the completion was not seen."""
        try:
            self.query("*OPC?", timeout=timeout)
        except NoReply as e:  # still answering (else InstrumentUnresponsive), just not done
            self._confirm(command)
            raise ScopeError(f"{command!r} was sent but the scope did not report completion within "
                             f"{timeout:g} s (or the completion reply came late); it is still answering, "
                             "so it may only be slow: the setting may or may not have been applied, "
                             "read it back") from e

    @_in_flight
    def query(self, command: str, *, timeout: float | None = None) -> str:
        self._guard()
        try:
            return self.transport.query(command, timeout or self.timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None
        except NoReply as e:
            raise self._no_reply(command, e) from None

    @_in_flight
    def _query_bytes(self, command: str, timeout: float) -> bytes:
        self._guard()
        try:
            return self.transport.query_bytes(command, timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None
        except NoReply as e:
            raise self._no_reply(command, e) from None

    def _is_idn(self, text: str) -> bool:
        """An `*IDN?` reply: the exact identity seen earlier in this session when
        there is one, else four comma-separated fields, the first not a number."""
        if self._idn_text is not None:
            return text.strip() == self._idn_text
        return text.count(",") >= 3 and not re.match(r"\s*[+-]?\d", text)

    @_in_flight
    def _read_text(self, timeout: float) -> str:
        return self.transport.read_message(timeout).decode("ascii", errors="replace").strip()

    @_in_flight
    def _read_patient(self, timeout: float) -> bytes | None:
        """The one patient read of the self-calibration close-out (selfcal.py), here so that it is marked like every transport call."""
        return self.transport.read_patient(timeout)

    def _alive_after_miss(self, command: str, what: str | None = None, shown: str | None = None) -> InstrumentUnresponsive | None:
        """`_alive` after a reply to `command` was missed. The command is remembered while the check runs: if an interrupt stops the
        check before its verdict, the refusal and the note say that the scope had already stopped answering (it may be hung)."""
        self._missed_reply = shown or repr(command)
        try:
            dead = self._alive(what or command)
        except Exception:
            self._missed_reply = None  # the check ended in an ordinary error, reported as such: nothing is pending (only an interrupt leaves it)
            raise
        self._missed_reply = None  # a verdict was reached: answering, or latched in `dead`
        return dead

    def _flush_quiet(self, limit: int = 16) -> int:
        """Read and discard whatever the scope has queued, until nothing more
        comes for `quiet_timeout`. Returns how many replies were discarded."""
        n = 0
        for _ in range(limit):
            try:
                self._read_text(self.quiet_timeout)
            except NoReply:
                break
            n += 1
        return n

    # Tokens for the `*ESE` sentinel use only the event-status bits any IEEE 488.2 device is
    # expected to implement (OPC 0, QYE 2, DDE 3, EXE 4, CME 5), with CME set so the value is
    # never 0 or 1, and never equal to the original value or the previous token.

    def _token(self) -> int:
        choices = [t for t in {32 + sum(b for b in (1, 4, 8, 16) if i & b) for i in range(32)}
                   if t != self._last_token and t != self._ese_original]
        t = choices[secrets.randbelow(len(choices))]
        self._last_token = t
        return t

    @staticmethod
    def _nr1(text: str) -> int | None:
        """`0`, `+0`, ` 12 `, `+012` -> int in 0..255; anything else None."""
        m = re.fullmatch(r"\s*([+-]?\d{1,4})\s*", text)
        if not m:
            return None
        v = int(m.group(1))
        return v if 0 <= v <= 255 else None

    @_in_flight
    def _put_ese_back(self, notes: list[str] | None = None) -> bool:
        """Write the original `*ESE` back, best effort: a failure is noted, never raised. NOT after an interrupt (`out_of_step`): nothing
        is written then, `*ESE` may be left at the token, and the original is kept in `_ese_unrestored` for this object's next `sync()`."""
        if self._ese_original is None:
            return False
        self._ese_unrestored = self._ese_original  # BEFORE the write: an interrupt in the write itself is remembered too
        if self.out_of_step:
            return False
        try:
            self.transport.write(f"*ESE {self._ese_original}", self.timeout)
            self._ese_unrestored = None
            return True
        except SdsError as e:
            msg = f"could not put *ESE back to {self._ese_original}: {e}"
            (notes if notes is not None else self.sync_info.setdefault("notes", [])).append(msg)
            return False

    def _disable_ese(self, why: str) -> None:
        Scope._ese_disabled = why
        self.sync_info.setdefault("notes", []).append(f"*ESE sentinel disabled for this process: {why}")

    def sync(self) -> str:
        """Put the reply stream in step before trusting anything: replies left in the
        scope's output queue by a killed process, a Ctrl-C in the middle of a query,
        or a swallowed failure would otherwise answer the next queries one off.
        Returns the method used; `sync_info` has the method, the notes and what was
        read. `SDS2354XHD_SYNC=ese|idn|auto` (default auto) selects the method.

        Method "ese": discard what is queued (until quiet), read `*ESE?` (the original
        value, signed NR1 forms accepted), set `*ESE` to a token drawn from bits any
        488.2 device implements, read `*ESE?` discarding every reply until the token
        returns (strays are queued ahead of it and nothing else the scope says looks
        like it), then put the original back (also on any ordinary failure; NOT after an
        interrupt, see `_put_ese_back`). Any problem with
        it (rejection, an error-queue entry, a token that does not read back, an
        unexpected shape, silence) disables the method for the rest of the process and
        falls back to "idn": it NEVER declares the scope hung by itself.
        Method "idn": discard until quiet, then wait for the exact `*IDN?` text and
        drain the error queue. Only silence for the whole patient `*IDN?` check latches
        (InstrumentUnresponsive). Measured on hardware: `*ESE` works as described (token read back,
        original restored, no errors); `auto` therefore uses it.

        This is also the way back after an interrupt (`out_of_step`): the unread reply is discarded with the other strays, an `*ESE`
        the interrupt left at the token is put back to the original this object still remembers, and the mark is cleared ONLY IF the
        sync succeeds. A sync that fails (a transport error, a sentinel that fails with the fallback forbidden, a bad mode, a second
        interrupt) leaves the object marked."""
        if self.dead:
            raise InstrumentUnresponsive(self.dead)
        mode = self.sync_mode
        if mode not in ("auto", "ese", "idn"):  # before anything is cleared or sent
            raise ScopeError(f"SDS2354XHD_SYNC must be ese, idn or auto, not {mode!r}")
        was, missed = self.out_of_step, self._missed_reply
        try:
            self.out_of_step = None  # lifted for the exchange itself (its put-back is not written while marked) ...
            method = self._sync(mode)
        except BaseException as e:
            if was and self.out_of_step is None:  # ... and put back if the sync did not complete (an interrupt in it has marked again)
                self.out_of_step = was
                e.add_note("this Scope is still out of step: the sync() after an interrupt did not complete")
            self._missed_reply = missed
            raise
        self._missed_reply = None
        return method

    def _sync(self, mode: str) -> str:
        self.sync_info = {"requested": mode, "method": None, "notes": [], "ese_original": None}
        self._flush_quiet()
        if mode != "idn":
            if Scope._ese_disabled and mode == "auto":
                self.sync_info["notes"].append(f"*ESE sentinel skipped: {Scope._ese_disabled}")
            elif self._sync_ese():
                self.sync_method = self.sync_info["method"] = "ese"
                return "ese"
            elif mode == "ese":
                raise ScopeError("the *ESE sync failed and SDS2354XHD_SYNC=ese forbids the fallback: "
                                 + "; ".join(self.sync_info["notes"]))
        self.sync_method = self.sync_info["method"] = "idn"
        self._idn_text = None
        if mode != "idn":
            self._flush_quiet()  # the *ESE attempt may have left replies behind
        dead = self._alive_idn("session start")
        if dead:
            raise dead
        try:
            self._drain(self.timeout)  # entries left by the *ESE attempt, if any
        except (NoReply, SdsError, ValueError):
            pass
        if self._ese_unrestored is not None:
            self._put_ese_back()  # the stream is in step again: finish the put-back an interrupt prevented (noted if it fails)
        return "idn"

    @_in_flight
    def _sync_ese(self) -> bool:
        """The `*ESE` sentinel exchange at session start. True if it worked; False (with the
        reason in `sync_info["notes"]`, the method disabled and the original restored) if not.
        Never latches."""
        notes = self.sync_info["notes"]
        original = None
        try:
            text = self.transport.query("*ESE?", self.liveness_timeout)
        except NoReply:
            self._disable_ese("*ESE? was not answered")
            return False
        original = self._nr1(text)
        if original is None:
            self._disable_ese(f"*ESE? answered {text.strip()[:30]!r}, which is not an NR1 value in 0..255")
            return False
        if self._ese_unrestored is not None and original in self._token_values():
            # an interrupt stopped an earlier sentinel exchange of THIS object before the original was written back
            notes.append(f"*ESE read {original}, the token an interrupted sentinel exchange left behind: the original "
                         f"{self._ese_unrestored} is put back")
            original = self._ese_unrestored
        self._ese_original = original
        self.sync_info["ese_original"] = original
        if original in {t for t in self._token_values()} and original:
            notes.append(f"*ESE was {original}, a value the sentinel could have left behind: restored as found")
        ok = False
        try:
            token = self._token()
            self.transport.write(f"*ESE {token}", self.timeout)
            try:
                got = self.transport.query("*ESE?", self.liveness_timeout)
                for _ in range(8):
                    if self._nr1(got) == token:
                        ok = True
                        break
                    got = self._read_text(self.liveness_timeout)
            except NoReply:
                pass
            if not ok:
                self._disable_ese(f"the token {token} did not read back from *ESE?")
        except SdsError as e:
            self._disable_ese(f"{type(e).__name__}: {e}")
        except BaseException as e:
            if self._is_interrupt(e):
                self._mark_out_of_step(e)  # BEFORE the finally: no `*ESE <original>` is written after an interrupt
            raise
        finally:
            self._put_ese_back(notes)
        if ok:
            # a rejected or half-accepted write would have queued an error: it counts as a failure too
            try:
                self._flush_quiet()
                stray = self._drain(self.liveness_timeout)
                if stray:
                    notes.append("error queue after the *ESE exchange: "
                                 + "; ".join(f"{e.code}: {e.message}" for e in stray))
                    self._disable_ese("the scope queued errors during the *ESE exchange")
                    return False
            except (NoReply, SdsError, ValueError):
                self._disable_ese("the error queue could not be read after the *ESE exchange")
                return False
        return ok

    @classmethod
    def _token_values(cls) -> set[int]:
        return {32 + sum(b for b in (1, 4, 8, 16) if i & b) for i in range(32)}

    def _alive(self, what: str) -> InstrumentUnresponsive | None:
        """After a missed reply, find out whether the scope is answering, and
        leave the reply stream in step, with the mechanism `sync()` chose. A
        single sentinel is waited on, briefly and then patiently (`health_timeout`,
        on the same sentinel: more commands would only queue more replies) in
        case the scope is merely busy. Replies that are not the sentinel's (late
        answers to the missed query, whatever they look like) are discarded.
        Returns None if answering; otherwise latches this object and returns the
        error."""
        if self.sync_method == "ese" and Scope._ese_disabled is None:
            if self._alive_ese(what):
                return None
            # the *ESE route failed (silence or no read-back): never a verdict by itself; the
            # `*IDN?` check decides, and may latch
            self.sync_method = "idn"
            self._idn_text = None
        return self._alive_idn(what)

    def _latch(self, what: str) -> InstrumentUnresponsive:
        self.dead = _UNRESPONSIVE.format(what=repr(what), wait=self.liveness_timeout + self.health_timeout, guidance=hang_guidance())
        return InstrumentUnresponsive(self.dead)

    @_in_flight
    def _wait_for(self, command: str, matches) -> None:
        """Send `command` (a query) until a reply matching `matches` comes back. The first
        try waits `liveness_timeout`, then up to `health_timeout` more is spent in tries of at
        most 5 s each. The query is re-sent for every try because a reply whose request has
        timed out is lost, not queued (measured on the instrument): waiting longer on the
        same request cannot work. Replies that do not match are strays and are discarded."""
        tries = [self.liveness_timeout]
        n = max(1, math.ceil(self.health_timeout / 5.0))
        tries += [self.health_timeout / n] * n
        text = None
        mine = False  # did THIS wait note the missed reply (a health check or a session sync: no query went unanswered before it)
        try:
            for to in tries:
                try:
                    text = self.transport.query(command, to)
                    break
                except NoReply:
                    if self._missed_reply is None:
                        # the sentinel itself went unanswered: from here on an interrupt means "the scope may be hung"
                        self._missed_reply, mine = repr(command), True
                    continue
            if text is None:
                raise NoReply(f"no reply to {command} in {sum(tries):g} s")
            for _ in range(8):
                if matches(text):
                    break
                text = self._read_text(self.liveness_timeout)
            else:
                raise ScopeError("replies are out of step with the commands (the sync reply is not among the "
                                 "strays); reopen the scope")
        except Exception:
            if mine:
                self._missed_reply = None  # an ordinary end, reported by the caller (silence becomes a latch): nothing is pending
            raise
        if mine:
            self._missed_reply = None

    @_in_flight
    def _alive_ese(self, what: str) -> bool:
        """True if the `*ESE` sentinel came back (stream in step, scope answering). False on
        anything else, with the method disabled for the process: the caller falls back to `*IDN?`."""
        token = self._token()
        ok = False
        try:
            self.transport.write(f"*ESE {token}", self.timeout)
            try:
                self._wait_for("*ESE?", lambda t: self._nr1(t) == token)
                ok = True
            except (NoReply, ScopeError):
                self._disable_ese(f"the token {token} did not read back after {what!r}")
        except SdsError as e:
            self._disable_ese(f"{type(e).__name__}: {e}")
        except BaseException as e:
            if self._is_interrupt(e):
                self._mark_out_of_step(e)  # BEFORE the finally: no `*ESE <original>` is written after an interrupt
            raise
        finally:
            self._put_ese_back()
        return ok

    def _alive_idn(self, what: str) -> InstrumentUnresponsive | None:
        try:
            self._wait_for("*IDN?", self._is_idn)
            return None
        except NoReply:
            return self._latch(what)

    def _no_reply(self, command: str, e: NoReply) -> NoReply:
        """Explain a missed reply. If the scope is not answering at all that is
        InstrumentUnresponsive. If it answers, read the error queue: a `-200`
        after a missed reply is the start of the observed hang, so it is
        reported (and latched) as a probable hang straight away."""
        dead = self._alive_after_miss(command)
        if dead:
            return dead  # type: ignore[return-value]
        errors: list[ScpiError] = []
        try:
            self._drain(self.liveness_timeout, into=errors)
        except NoReply:
            # it answered *IDN? but then went quiet in the middle of the error queue: look again
            if not any(x.code == -200 for x in errors):
                dead = self._alive_after_miss(command, "the error queue")
                if dead:
                    return dead  # type: ignore[return-value]
        except (SdsError, ValueError):
            pass
        if any(x.code == -200 for x in errors):
            self.dead = _PROBABLE_HANG.format(what=repr(command), guidance=hang_guidance())
            return InstrumentUnresponsive(self.dead)  # type: ignore[return-value]
        detail = "; ".join(f"{x.code}: {x.message}" for x in errors)
        msg = (f"no reply to {command!r} (the scope is answering other commands: it either does not know "
               "this query, or answered too late)")
        return NoReply(msg + (f"; error queue: {detail}" if detail else ""), errors)

    @_in_flight
    def _read_error(self, timeout: float) -> ScpiError:
        """One error-queue entry, strictly `<integer>,"<text>"`. Any other reply
        is a stray answer to an earlier query: discarded, and the next one read."""
        text = self.transport.query(":SYST:ERR?", timeout)
        for _ in range(6):
            try:
                return parse_error(text)
            except ValueError:
                text = self._read_text(timeout)
        try:
            return parse_error(text)
        except ValueError:
            raise ScopeError("replies are out of step with the commands (an error-queue read returned "
                             f"{text[:40]!r}); reopen the scope") from None

    def _drain(self, timeout: float, limit: int = 32, into: list[ScpiError] | None = None) -> list[ScpiError]:
        """Pop entries until `0,"No error"`. With `into`, entries read so far survive
        a reply that never comes (so a -200 read just before the scope went silent
        is not lost)."""
        out: list[ScpiError] = [] if into is None else into
        for _ in range(limit):
            err = self._read_error(timeout)
            if err.code == 0:
                break
            out.append(err)
        return out

    def drain_errors(self, limit: int = 32) -> list[ScpiError]:
        """Pop the error queue until it reports 0 (`0,"No error"`)."""
        self._guard()
        return self._drain(self.timeout, limit)

    def _f(self, cmd: str) -> float:
        return parse_float(self.query(cmd))

    def _b(self, cmd: str) -> bool:
        return parse_bool(self.query(cmd))

    def _k(self, cmd: str, options: tuple[str, ...]) -> str:
        return canon_reply(self.query(cmd), options)

    # -------------------------------------------------------------- identity
    def identify(self) -> Identity:
        text = self.query("*IDN?")
        parts = [p.strip() for p in text.split(",", 3)]
        if len(parts) != 4:
            raise ScopeError(f"unexpected *IDN? reply: {parts!r}")
        self._idn_text = text.strip()
        return Identity(*parts)

    def verify_identity(self) -> Identity:
        """Refuse to talk to anything that is not a Siglent in its own SCPI
        mode (Tektronix emulation, for one, changes the dialect)."""
        ident = self.identify()
        if "siglent" not in ident.manufacturer.lower():
            raise ScopeError(f"not a Siglent in native mode: *IDN? says {ident.manufacturer!r}")
        return ident

    def options(self) -> dict:
        """`*OPT?`: eleven slots (all zeros on the unit that was probed)."""
        raw = [p.strip() for p in self.query("*OPT?").split(",")]
        return {"raw": raw, "installed": [p for p in raw if p not in ("", "0")]}

    # ---------------------------------------------------------- error queue
    def errors(self) -> list[ScpiError]:
        """Read (and so clear) the error queue."""
        return self.drain_errors()

    @_in_flight
    def clear_status(self) -> None:
        self._guard()
        self.transport.write("*CLS", self.timeout)

    def event_status(self) -> int:
        return parse_int(self.query("*ESR?"))

    def status_byte(self) -> int:
        return parse_int(self.query("*STB?"))

    # --------------------------------------------------- acquisition control
    def run(self) -> None:
        self.write(":TRIG:RUN")  # measured: status goes to Auto
        self._state().update(run_at=self.wallclock())  # (the change itself is marked by write())
        self._clear_stop()  # confirmed (the error queue was read): the driver's own stop, if one is recorded, is over

    def stop(self) -> None:
        """An explicit stop: the run state is now the caller's choice, so a stop the driver had recorded as its own is forgotten.
        (The driver's own stop-for-a-fetch does not come through here: it writes `:TRIG:STOP` after recording it.)"""
        try:
            self.write(":TRIG:STOP")  # measured: status goes to Stop
        except ScopeError:
            # the stop WENT OUT and only its error-queue check failed (rejected, or unconfirmed): it was still the caller's choice.
            # (A refusal before sending, object latched or out of step, sent nothing: the record stays.)
            if not self.dead and not self.out_of_step:
                self._clear_stop()
            raise
        self._clear_stop()

    def single(self) -> None:
        """Arm a single acquisition: stop, then trigger mode SINGle (the
        sequence ngscopeclient uses on this family). Measured: mode SINGle, status Ready (an
        open input never triggers)."""
        self.write(":TRIG:STOP")
        self.write(":TRIG:MODE SING")
        self._clear_stop()  # an explicit choice of run state

    def force_trigger(self) -> dict:
        """Force a trigger with `:TRIG:MODE FTRIG` (a documented mode value),
        then put AUTO or NORMal back if that was the mode before. A prior SINGle
        is not re-armed (that would discard the forced capture), so the result
        says the mode was left for the caller to set. Measured: `FTRIG` stays as the mode (the
        scope does not revert it) and the status goes Ready, then FStop about a second later."""
        before = self._k(":TRIG:MODE?", TRIGGER_MODES)
        self.write(":TRIG:MODE FTRIG")
        after = self._k(":TRIG:MODE?", TRIGGER_MODES)
        restored = False
        if before in ("AUTO", "NORMal") and after != before:
            self.write(f":TRIG:MODE {before}")
            after = self._k(":TRIG:MODE?", TRIGGER_MODES)
            restored = after == before
        return {"mode_before": before, "mode_after": after, "restored": restored}

    def trigger_status(self) -> str:
        """`Arm`, `Ready`, `Auto`, `Trig'd`, `Stop`, `Roll` (or `FStop`)."""
        return self.query(":TRIG:STAT?")

    def wait_for_trigger(self, timeout: float = 10.0, poll: float = 0.1,
                         states: tuple[str, ...] = STOPPED_STATES) -> tuple[bool, str]:
        """Poll the trigger status until it is one of `states` (default: the
        acquisition has stopped, as after a single). Returns (reached, last status)."""
        wanted = {s.upper() for s in states}
        deadline = time.monotonic() + timeout
        status = self.trigger_status()
        while status.upper() not in wanted:
            if time.monotonic() >= deadline:
                return False, status
            self.sleep(poll)
            status = self.trigger_status()
        return True, status

    def autoset(self, confirm: bool = False) -> None:
        """Run autoset. It rewrites the scale, timebase and trigger the user
        is looking at, so it needs `confirm=True`."""
        if not confirm:
            raise NotConfirmed("autoset rewrites the vertical, horizontal and trigger setup: pass confirm=True")
        self.slow_write(":AUToset")  # measured: accepted, *OPC? waits 3.5 s, no error

    # ------------------------------------------------ settling of readings after a change
    def _state(self) -> SharedState:
        if self._shared is None:
            self._shared = SharedState(clock=self.wallclock)
        return self._shared

    def _mark_changed(self) -> None:
        """Record, for this object and (best effort) for every later session and process, that a setting was just changed.
        If the file cannot be written the in-memory mark still makes this driver treat the change as recent."""
        if not getattr(self.transport, "holds_lock", True):
            raise ScopeError("internal error: the settle state is only updated while the scope lock is held")
        now = self.wallclock()
        _PROCESS_STATE["changed_at"] = now  # module level: shared by every Scope of this process
        self._state().update(changed_at=now)

    # ------------------------------------------------ the leftover record (leftover.py; docs/safety.md)
    def _leftover_update(self, change) -> str | None:
        """Apply `change` to the leftover record. None if it is on disk, otherwise why not. Never raises: the callers decide what a
        record that cannot be written means for them (the stop bracket refuses; the session marker is reported)."""
        if not getattr(self.transport, "holds_lock", True):
            return "internal error: the leftover record is only written while the scope lock is held"
        try:
            why = _leftover.update(change, self._leftover_now())
        except Exception as e:  # noqa: BLE001  (an odd clock, a full disk, anything: the record is then simply not written)
            why = f"the leftover record could not be updated ({type(e).__name__}: {e})"
        self._leftover_problem = why
        return why

    def _leftover_now(self) -> float:
        """The wall clock for reading the record, never earlier than the latest time this object itself wrote into it: a wall clock
        stepped BACK during a session must not make the session's own marker look dated in the future (odd), which would stop it
        from removing that marker at its clean close."""
        self._leftover_latest = max(self._leftover_latest, self.wallclock())
        return self._leftover_latest

    def _idn_sha(self) -> str | None:
        """A short hash of this unit's identity (never the serial itself), so an entry is not applied to another instrument."""
        return None if self._idn_text is None else hashlib.sha256(self._idn_text.encode()).hexdigest()[:16]

    def _record_stop(self, op: str, mode: str | None, instead: str) -> None:
        """BEFORE the driver stops a running acquisition on its own initiative: write the stop entry and read it back. If that cannot
        be done the stop is refused (no record, no automatic stop); `instead` says what the caller can do."""
        now, mono = self.wallclock(), self.monoclock()

        def change(d: dict) -> None:
            d[_leftover.STOP] = _leftover.entry(now, mono, op=op, mode=mode, idn=self._idn_sha())  # an older entry is stale: it was running
            if _leftover.SESSION in d:
                d[_leftover.SESSION]["op"] = op

        why = self._leftover_update(change)
        if why:
            raise ScopeError(f"refused, nothing was stopped: the acquisition is running and {op} would stop it and set it running "
                             f"again, but the stop cannot be recorded first ({why}), so a later session could not be told about an "
                             f"acquisition left stopped. Either {instead}; or, if the record is unreadable, "
                             f"{_leftover.CLEAR_HOW}; if its directory is not writable, point SDS2354XHD_LOCK at a lock file in a "
                             "directory you own")

    def _clear_stop(self) -> None:
        """After a confirmed `:TRIG:RUN`, or an explicit stop or single (the run state is then the caller's choice). Best effort: an
        entry that cannot be removed is dropped later, when a status call reads the acquisition as running."""
        mine = self._idn_sha()

        def change(d: dict) -> None:
            there = (d.get(_leftover.STOP) or {}).get("idn")
            if there is None or mine is None or there == mine:  # an entry recorded for another instrument is not this one's to drop
                d.pop(_leftover.STOP, None)

        self._leftover_update(change)

    def session_opened(self) -> None:
        """`connect()` calls this once the lock is held, BEFORE the session sync: the marker of an open session. A marker that is
        already there belongs to a session that did not end cleanly (it would have removed it, and it no longer holds the lock): it
        is kept as `previous_session` (the first one, with a count) until a status call has shown it."""
        now, mono = self.wallclock(), self.monoclock()
        self._session_wanted = True

        def change(d: dict) -> None:
            if d.get(_leftover.PREVIOUS, {}).get("shown"):
                d.pop(_leftover.PREVIOUS)  # a status call of an earlier session showed it and completed: it has been seen
            old = d.pop(_leftover.SESSION, None)
            if old is not None:
                prev = d.get(_leftover.PREVIOUS)
                if prev is None:
                    d[_leftover.PREVIOUS] = {**old, "count": 1}
                else:
                    prev["count"] = int(prev.get("count") or 1) + 1
            d[_leftover.SESSION] = _leftover.entry(now, mono, pid=os.getpid())

        self._session_marked = self._leftover_update(change) is None

    def session_closed(self, clean: bool) -> None:
        """A clean close removes the marker. A session that ends on an interrupt (or with this object out of step) leaves it, with
        the word "interrupted"; a killed process leaves it as it was. Never raises."""
        if not self._session_marked:
            return
        if clean:
            self._leftover_update(lambda d: d.pop(_leftover.SESSION, None))
        else:
            self._leftover_update(lambda d: d.get(_leftover.SESSION, {}).__setitem__("end", "interrupted"))

    def leftover_report(self, trigger_status: str | None = None) -> dict:
        """What earlier sessions (or this one) are known to have left changed, for `sds_status`, `sds_identify` and the CLI status.
        Report only: nothing is restarted or repaired from it. A stop entry is checked against the trigger status first (read here
        if it was not passed in) and dropped when the acquisition is running; `previous_session` is shown once and then dropped."""
        now, mono = self._leftover_now(), self.monoclock()
        status, data = _leftover.read(now)
        out: dict[str, Any] = {"record": status}
        if status == _leftover.ODD:
            out["note"] = (_leftover.odd_text() + ". Until it is cleared a multi-page waveform read or a history read of a RUNNING "
                           "acquisition is refused (the driver does not stop an acquisition it cannot record). To clear it: "
                           + _leftover.CLEAR_HOW + ".")
            return out
        drop: list[str] = []
        shown = False
        stop = data.get(_leftover.STOP)
        if stop is not None:
            other = bool(stop.get("idn")) and self._idn_sha() is not None and stop["idn"] != self._idn_sha()
            if trigger_status is None and not other:
                try:
                    trigger_status = self.trigger_status()
                except SdsError:
                    trigger_status = None
            what = {"operation": stop.get("op"), "age_s": round(_leftover.age(stop, now, mono), 1)}
            if stop.get("mode"):
                what["trigger_mode_then"] = stop["mode"]
            if other:
                out["stopped_by_driver"] = {**what, "note": "recorded for a DIFFERENT instrument (the identity differs): it says nothing "
                                            "about this one. " + _leftover.CLEAR_HOW}
            elif trigger_status is not None and trigger_status.strip().lower() in RUNNING_STATES:
                # only on a status that is positively one of the running ones: a stray or garbled reply keeps the entry
                drop.append(_leftover.STOP)
                out["stop_record_dropped"] = (f"the driver had stopped the acquisition for {stop.get('op')} and not restarted it, but the "
                                              f"trigger status now reads {trigger_status.strip()}: it no longer reads stopped (someone set it "
                                              "running), so the record was removed. Whether it is really acquiring is what `acquiring` says")
            else:
                out["stopped_by_driver"] = {
                    **what, "trigger_status": None if trigger_status is None else trigger_status.strip(),
                    "note": (f"THE DRIVER STOPPED THE ACQUISITION for {stop.get('op')} about {what['age_s']:.0f} s ago and did not set "
                             "it running again (the call was interrupted, the process was killed, or the scope went silent). Nothing is "
                             "restarted automatically: if it should be running, use run (sds_control run). An explicit run, stop or "
                             "single through the driver removes this record. The driver CANNOT SEE THE FRONT PANEL: if someone has "
                             "pressed Run and then Stop there since, the acquisition is stopped by their choice and this record is "
                             "out of date."
                             + ("" if trigger_status is None or trigger_status.strip().lower() in ("stop", "fstop") else
                                f" (The trigger status read {trigger_status.strip()!r}, which is not a status the driver knows: the "
                                "record is kept.)"))}
        prev = data.get(_leftover.PREVIOUS)
        if prev is not None:
            shown = not prev.get("shown")
            n = int(prev.get("count") or 1)
            out["previous_session"] = {
                "ended": "interrupted (Ctrl-C or an exit in mid-session)" if prev.get("end") else "not cleanly: killed or crashed (no end was recorded)",
                "age_s": round(_leftover.age(prev, now, mono), 1), "pid": prev.get("pid"), "operation": prev.get("op"), "count": n,
                "note": ("an earlier session did not end cleanly" + (f" ({n} of them; this is the first)" if n > 1 else "")
                         + ": a command may have been cut off in mid-flight. The session sync has put the reply stream in step; settings "
                         "it was changing may be left changed (read them back). This is shown until the next session opens after "
                         "a status call that completed.")}
        if drop or shown:
            def change(d: dict) -> None:
                for k in drop:
                    d.pop(k, None)
                if shown and _leftover.PREVIOUS in d:
                    d[_leftover.PREVIOUS]["shown"] = True  # dropped when the NEXT session opens, not now: this call may still fail
            self._leftover_update(change)
        if self._leftover_problem:
            out["problem"] = self._leftover_problem
        return out

    def clear_leftover(self) -> dict:
        """The person's explicit act (`sds_status(clear_leftover=true)`, `status --clear-leftover`): remove what the record holds,
        an unreadable record included, and SAY WHAT WAS REMOVED (the entries' content, not only their names: this may be the only
        time anyone sees them). The removal itself sends nothing to the scope (the status call it is part of makes its usual
        queries); this session's own marker is written again."""
        now, mono = self._leftover_now(), self.monoclock()
        status, data = _leftover.read(now)
        out: dict[str, Any] = {"was": status, "removal_sent_to_scope": "nothing (the status call itself makes its usual queries)"}
        stuck = (f"remove the file {_leftover.record_path()} yourself if you may (it can belong to another user, or be a directory); "
                 "if you may not, point SDS2354XHD_LOCK at a lock file in a directory you own and restart the MCP server (the "
                 "leftover record, the settle state and the self-calibration record all sit next to the lock, so check first "
                 "that no self-calibration is recorded under the old path)")
        if status == _leftover.ODD:
            why = _leftover.remove()
            if why is not None:
                out["cleared"] = False
                out["note"] = f"the unreadable record could not be removed ({why}): {stuck}"
                return out
            out["removed"] = {"the unreadable record": "its content could not be read, so what it said is not known"}
            self._leftover_problem = None
            if self._session_wanted:
                self.session_opened()
        else:
            gone = {}
            for k in (_leftover.STOP, _leftover.PREVIOUS):
                if k in data:
                    e = data[k]
                    gone[k] = {"age_s": round(_leftover.age(e, now, mono), 1),
                               **{name: e[key] for name, key in (("operation", "op"), ("trigger_mode_then", "mode"), ("pid", "pid"),
                                                                 ("count", "count"), ("end", "end")) if e.get(key) is not None}}
            why = self._leftover_update(lambda d: [d.pop(k, None) for k in gone])
            if why:
                out["cleared"] = False
                out["note"] = f"{why}: {stuck}"
                return out
            out["removed"] = gone
        out["cleared"] = True
        return out

    def _state_problem(self) -> str | None:
        """`SharedState.problem()` after letting a failed write heal itself (while the lock is held)."""
        st = self._state()
        if st.write_failure() and getattr(self.transport, "holds_lock", True):
            st.heal()
        return st.problem()

    def _change_age(self) -> float | None:
        """Seconds since the last change known to the driver. None: none on record (the state file is absent and this object made
        no change). 0.0: the state cannot be trusted (unreadable, wrong owner, not a regular file, corrupt, NaN, future-dated):
        a change may have just happened. Front-panel changes are invisible to the driver."""
        now = self.wallclock()
        ages: list[float] = []
        if _PROCESS_STATE["changed_at"] is not None:
            ages.append(abs(now - _PROCESS_STATE["changed_at"]))
        status, data = self._state().read()
        if status == "bad" or self._state_problem():
            ages.append(0.0)  # an unusable or unwritable state: changes may be going unrecorded
        elif status == "ok" and "changed_at" in data:
            ca = data["changed_at"]
            ages.append(0.0 if ca > now + 5.0 else abs(now - ca))  # future-dated: not trusted
        return min(ages) if ages else None

    def _recently_changed(self, within: float = RECENT_CHANGE_S) -> bool:
        age = self._change_age()
        return age is not None and age < within

    @staticmethod
    def _is_silence(exc: BaseException) -> bool:
        """Does this exception (or anything it was raised from) mean the scope stopped answering or the link failed? `_confirm` turns a
        missed error-queue reply into a ScopeError whose cause is the NoReply: that is silence too, and nothing is written after it."""
        seen = set()
        while exc is not None and id(exc) not in seen:
            if isinstance(exc, (NoReply, TransportError)):
                return True
            seen.add(id(exc))
            exc = exc.__cause__ or exc.__context__
        return False

    @staticmethod
    def _is_interrupt(exc: BaseException) -> bool:
        """A BaseException that is not an Exception: KeyboardInterrupt (Ctrl-C), SystemExit (a signal handler that exits), and anything
        else of that kind. It can land between a USB write and the read of its reply, so a command may be in flight and a reply unread:
        it is treated like silence, and nothing more is written to the scope (no restore, no `:TRIG:RUN`, no `*ESE` put-back). The
        object is marked `out_of_step` and refuses every command until `sync()`; a new session syncs anyway."""
        return not isinstance(exc, Exception)

    def _interrupted(self, exc: BaseException, what: str, left: list[str]) -> None:
        """An interrupt reached a stop/restore bracket: mark this object out of step (wherever the interrupt landed, in a command or
        between two) and say on the interrupt itself what was left behind. A KeyboardInterrupt that reaches the top shows the note in
        its traceback; a SystemExit shows nothing."""
        self._mark_out_of_step(exc)
        if self._ese_unrestored is not None:
            left = left + [f"`*ESE` may be left at a sync token (a value from 32 to 61) instead of {self._ese_unrestored}"]
        exc.add_note(f"interrupted during {what}: nothing more was sent to the scope (a command may have been in flight and its reply "
                     "unread). " + (self._hang_warning() + " " if self._missed_reply else "")
                     + "This Scope refuses further commands until sync(); a new session syncs first."
                     + (" Left as it was at that moment: " + "; ".join(left) + "." if left else ""))

    @staticmethod
    def _changes_depth(command: str) -> bool:
        """Does this write change (or may it change) the memory depth or what the record looks like? `:ACQ:MDEP`, `:ACQ:MMAN`, a channel
        switch (the depth set depends on the channels that are on), `*RST` and `:RECall...`. Changes made at the front panel cannot be seen."""
        head = command.strip().split(" ")[0].lstrip(":").upper()
        if "?" in head:
            return False
        if head.startswith(("*RST", "REC")):
            return True
        parts = head.split(":")
        if len(parts) == 2 and parts[0].startswith("ACQ") and parts[1].startswith(("MDEP", "MMAN")):
            return True
        return len(parts) == 2 and parts[0].startswith("CHAN") and parts[1].startswith("SWIT")

    def _note_depth_change(self) -> None:
        """Remember (in this process and in the shared state, so the next MCP call or CLI run sees it) that the memory depth is being
        changed now. Recorded BEFORE the change is sent, like every other mark."""
        now = self.wallclock()
        _PROCESS_STATE["depth_at"] = now
        self._state().update(depth_at=now)

    def _depth_change_age(self) -> float | None:
        """Seconds since the last known memory-depth change; None if none is known. The absolute difference is used, so a clock that
        stepped back reads as recent."""
        now = self.wallclock()
        ages = []
        if isinstance(_PROCESS_STATE.get("depth_at"), (int, float)):
            ages.append(abs(now - _PROCESS_STATE["depth_at"]))
        status, data = self._state().read()
        d = data.get("depth_at") if status == "ok" else None
        if isinstance(d, (int, float)) and not isinstance(d, bool) and math.isfinite(d):
            ages.append(abs(now - d))
        return min(ages) if ages else None

    def _run_recent(self, within: float = 30.0) -> bool:
        status, data = self._state().read()
        if status == "bad":
            return True  # unknown: say the helpful thing
        ra = data.get("run_at")
        return isinstance(ra, (int, float)) and 0 <= self.wallclock() - ra < within

    def _on_channels(self) -> list[int]:
        return [n for n in CHANNELS if self._channel_on(n)]

    def _acq_consistent(self) -> tuple[bool, dict]:
        """Are the rate and the point count the ones the depth and the timebase imply? (rate = min(max rate, depth / window),
        points = min(depth, rate x window), window = 10 divisions). Measured: after a depth change the scope answers the old
        rate and points for 1-1.5 s even after *OPC?."""
        depth = self.query(":ACQ:MDEP?").strip()
        pts_depth = depth_points(depth)
        srat = self._f(":ACQ:SRAT?")
        poin = parse_int(self.query(":ACQ:POIN?"))
        window = GRID_DIVISIONS * self._f(":TIM:SCAL?")
        on = self._on_channels()
        maxrate = 2e9 if (len(on) == 1 or tuple(sorted(on)) in FAST_PAIRS) else 1e9
        exp_rate = min(maxrate, pts_depth / window)
        exp_pts = min(pts_depth, srat * window)
        ok = abs(srat - exp_rate) <= 0.02 * exp_rate and abs(poin - exp_pts) <= max(2.0, 0.02 * exp_pts)
        return ok, {"depth": depth, "sample_rate": srat, "points": poin, "expected_rate": exp_rate, "expected_points": exp_pts}

    def _settle_acquisition(self, timeout: float = ACQ_SETTLE_S, poll: float = 0.25) -> bool:
        """Poll until the sample rate and point count agree with the depth and timebase, or `timeout`. True if they do."""
        for _ in range(int(timeout / poll) + 1):
            if self._acq_consistent()[0]:
                return True
            self.sleep(poll)
        return False

    # -------------------------------------------------------------- channels
    def channel(self, n: int) -> ChannelState:
        n = _chan(n)
        p = f":CHAN{n}"
        return ChannelState(
            channel=n,
            enabled=self._b(f"{p}:SWIT?"),
            scale=self._f(f"{p}:SCAL?"),
            offset=self._f(f"{p}:OFFS?"),
            coupling=self._k(f"{p}:COUP?", COUPLINGS),
            bandwidth_limit=self._k(f"{p}:BWL?", BANDWIDTHS),
            probe=self._f(f"{p}:PROB?"),
            impedance=self._k(f"{p}:IMP?", IMPEDANCES),
            unit=self._k(f"{p}:UNIT?", UNITS),
            invert=self._b(f"{p}:INV?"),
            skew=self._f(f"{p}:SKEW?"),
            label_visible=self._b(f"{p}:LAB?"),
            label_text=unquote(self.query(f"{p}:LAB:TEXT?")),
        )

    def _channel_on(self, n: int) -> bool:
        return self._b(f":CHAN{_chan(n)}:SWIT?")

    def _source_on(self, source: str) -> bool:
        """Is the channel named by a source reply (`C1`) on? Anything that is not
        an analog channel counts as off: no value is asked for."""
        m = re.fullmatch(r"C([1-4])", source.strip().upper())
        return bool(m) and self._channel_on(int(m.group(1)))

    def set_channel(self, n: int, *, enabled: bool | None = None, scale: float | None = None,
                    offset: float | None = None, coupling: str | None = None,
                    bandwidth_limit: str | None = None, probe: float | str | None = None,
                    impedance: str | None = None, invert: bool | None = None,
                    unit: str | None = None, label: str | None = None,
                    label_visible: bool | None = None, skew: float | None = None,
                    allow_50_ohm: bool = False) -> ChannelState:
        """Change any of the channel settings (validated first, then sent in a
        fixed order: impedance, probe, coupling, bandwidth, unit, scale, offset,
        invert, skew, label, enable) and return the channel read back.

        50 ohm input is limited to about 5 Vrms: it is refused unless
        `allow_50_ohm=True`, which the caller must only pass once the user has
        confirmed the signal source. All setters measured on CH2 (accepted and read back). The
        probe ratio is sent as `:CHANn:PROB VALue,<ratio>` (or `DEFault`), the
        form in the guide (EN11D p.57); `probe="default"` selects the default."""
        n = _chan(n)
        p = f":CHAN{n}"
        cmds: list[str] = []
        if impedance is not None:
            imp = choose(impedance, IMPEDANCES, "impedance", IMPEDANCE_ALIASES)
            if imp == "FIFTy" and not allow_50_ohm:
                raise NotAllowed("50 ohm input is limited to about 5 Vrms: refused unless the user has "
                                 "confirmed the source (allow_50_ohm=True)")
            cmds.append(f"{p}:IMP {imp}")
        if probe is not None:
            if isinstance(probe, str) and probe.strip().upper() in ("DEF", "DEFAULT"):
                cmds.append(f"{p}:PROB DEFault")
            else:
                ratio = float(probe)
                if not ratio > 0:
                    raise ValueError("probe ratio must be positive")
                cmds.append(f"{p}:PROB VALue,{fmt_num(ratio)}")
        if coupling is not None:
            cmds.append(f"{p}:COUP {choose(coupling, COUPLINGS, 'coupling')}")
        if bandwidth_limit is not None:
            cmds.append(f"{p}:BWL {choose(bandwidth_limit, BANDWIDTHS, 'bandwidth limit')}")
        if unit is not None:
            cmds.append(f"{p}:UNIT {choose(unit, UNITS, 'unit')}")
        if scale is not None:
            if not scale > 0:
                raise ValueError("scale must be positive")
            cmds.append(f"{p}:SCAL {fmt_num(scale)}")
        if offset is not None:
            cmds.append(f"{p}:OFFS {fmt_num(offset)}")
        if invert is not None:
            cmds.append(f"{p}:INV {onoff(invert)}")
        if skew is not None:
            cmds.append(f"{p}:SKEW {fmt_num(skew)}")
        if label is not None:
            cmds.append(f"{p}:LAB:TEXT {quote(label)}")
        if label_visible is not None:
            cmds.append(f"{p}:LAB {onoff(label_visible)}")
        if enabled is not None:
            cmds.append(f"{p}:SWIT {onoff(enabled)}")
        for c in cmds:
            self.write(c)
        return self.channel(n)

    # -------------------------------------------------------------- timebase
    def timebase(self) -> TimebaseState:
        zoom = self._b(":TIM:WIND?")
        return TimebaseState(
            scale=self._f(":TIM:SCAL?"),
            delay=self._f(":TIM:DEL?"),
            reference_position=self._f(":TIM:REF:POS?"),
            zoom_enabled=zoom,
            zoom_scale=self._f(":TIM:WIND:SCAL?"),
        )

    def set_timebase(self, *, scale: float | None = None, delay: float | None = None,
                     reference_position: float | None = None, zoom_enabled: bool | None = None,
                     zoom_scale: float | None = None, zoom_delay: float | None = None) -> TimebaseState:
        """Timebase and zoom window. `reference_position` is a percentage (50 = centre). Measured
        on the instrument: all of these setters are accepted; a scale or delay write can be
        silently ignored (no error) while the scope is settling, for example right after
        autoset, so after `*OPC?` the scale and delay are read back, re-sent up to three
        times, and a ScopeError says so if the scope still reports another value.
        `zoom_delay` uses `:TIM:WIND:DEL` (accepted; its effect was not checked)."""
        cmds: list[str] = []
        checks: list[tuple[str, str, float, float]] = []  # (command, query, wanted, value before)
        if scale is not None:
            if not scale > 0:
                raise ValueError("timebase scale must be positive")
            cmds.append(f":TIM:SCAL {fmt_num(scale)}")
            checks.append((cmds[-1], ":TIM:SCAL?", scale, self._f(":TIM:SCAL?")))
        if delay is not None:
            cmds.append(f":TIM:DEL {fmt_num(delay)}")
            checks.append((cmds[-1], ":TIM:DEL?", delay, self._f(":TIM:DEL?")))
        if reference_position is not None:
            if not 0 <= reference_position <= 100:
                raise ValueError("reference position is a percentage, 0-100")
            cmds.append(f":TIM:REF:POS {fmt_num(reference_position)}")
        if zoom_scale is not None:
            if not zoom_scale > 0:
                raise ValueError("zoom scale must be positive")
            cmds.append(f":TIM:WIND:SCAL {fmt_num(zoom_scale)}")
        if zoom_delay is not None:
            cmds.append(f":TIM:WIND:DEL {fmt_num(zoom_delay)}")
        if zoom_enabled is not None:
            cmds.append(f":TIM:WIND {onoff(zoom_enabled)}")
        for c in cmds:
            self.write(c)
        notes: list[str] = []
        if checks:
            self.query("*OPC?")

            def same(a: float, b: float) -> bool:
                return abs(a - b) <= 1e-6 * max(abs(b), 1e-12) + 1e-15

            for cmd, query, wanted, before in checks:
                for attempt in range(3):
                    got = self._f(query)
                    if same(got, wanted):
                        break
                    if not same(got, before):
                        # the scope changed it to another value: it snapped or clipped the request. That is
                        # an answer, not a failed write: report it, do not retry
                        notes.append(f"{query[:-1]}: asked {wanted:g}, the scope uses {got:g}")
                        break
                    if attempt < 2:  # still the old value: the write was silently ignored (settling)
                        self.sleep(0.3)
                        self.write(cmd)
                        self.query("*OPC?")
                else:
                    if query == ":TIM:SCAL?" and wanted < got and got <= TIMEBASE_MIN * 1.001:
                        # measured: a request below 1 ns/div while the scale already sits there is clipped without a change
                        notes.append(f"{query[:-1]}: asked {wanted:g}, the scope stays at {got:g} (its minimum, 1 ns/div): clipped at the limit")
                        continue
                    raise ScopeError(f"{cmd!r} was accepted but the scope still reports {query[:-1]} = {got:g} "
                                     f"(unchanged) after three tries; it may be settling (autoset, a mode change): try again")
        st = self.timebase()
        if notes:
            st.coerced, st.notes = True, notes
        return st

    # ----------------------------------------------------------- acquisition
    def acquisition(self) -> AcquisitionState:
        return AcquisitionState(
            type=self._k(":ACQ:TYPE?", ACQ_TYPES),
            mode=self.query(":ACQ:MODE?"),
            sample_rate=self._f(":ACQ:SRAT?"),
            memory_depth=self.query(":ACQ:MDEP?"),
            points=parse_int(self.query(":ACQ:POIN?")),
            resolution=self.query(":ACQ:RES?"),
            interpolation=self._b(":ACQ:INT?"),
            sequence=self._b(":ACQ:SEQ?"),
        )

    def set_acquisition(self, *, type: str | None = None, memory_depth: str | None = None,
                        interpolation: bool | None = None, sequence: bool | None = None,
                        sequence_count: int | None = None, average_count: int | None = None,
                        eres_bits: float | None = None) -> AcquisitionState:
        """Acquisition type, memory depth, interpolation, sequence mode. Measured on the
        instrument: `AVERage` and `ERES` are rejected (-200) without their argument and read back
        as `AVERage,16` / `ERES,1.0`, so the driver always sends one: `average_count` (default 16,
        one of 4 16 32 ... 8192) and `eres_bits` (default 1.0; 0.5, 1.0, 2.0 and 3.0 were accepted as asked (2.5 was also tried in the first live session), 4.0 was coerced to 3.0 at 2 GSa/s, 1.5 and 3.5 were never tried: the result says `coerced`). Memory depth (checked against the channels that are on; text like
        `2M` or `20M`; `2M`, `20M` accepted, `20M` and `10M` seen) is waited on with `*OPC?` (about
        0.9 s); `:ACQ:SEQ` and `:ACQ:SEQ:COUN` are accepted."""
        cmds: list[str] = []
        slow: set[str] = set()
        want_type: str | None = None
        if type is not None:
            ty = choose(type, ACQ_TYPES, "acquisition type")
            if ty == "AVERage":
                n = 16 if average_count is None else int(average_count)
                if n not in AVERAGE_COUNTS:
                    raise ValueError(f"average count must be one of {AVERAGE_COUNTS}")
                ty = f"AVERage,{n}"
            elif ty == "ERES":
                bits = 1.0 if eres_bits is None else float(eres_bits)
                if bits not in ERES_BITS:
                    raise ValueError(f"ERES bits must be one of {ERES_BITS}")
                ty = f"ERES,{bits:.1f}"
            elif average_count is not None or eres_bits is not None:
                raise ValueError("average_count and eres_bits only apply to the AVERage and ERES types")
            cmds.append(f":ACQ:TYPE {ty}")
            want_type = ty
        elif average_count is not None or eres_bits is not None:
            raise ValueError("average_count and eres_bits need type='AVERage' or 'ERES'")
        if memory_depth is not None:
            md = str(memory_depth).strip()
            if not _MEM_DEPTH.match(md):
                raise ValueError(f"memory depth looks like '1M' or '20M', not {memory_depth!r}")
            allowed = allowed_depths(self._on_channels())
            if md.upper() not in {a.upper() for a in allowed}:
                raise ScopeError(f"memory depth {md} is not available with the channels that are on: the unit accepts "
                                 f"{', '.join(allowed)} for this combination (one channel or C1+C3, C2+C4, C1+C4, C2+C3: "
                                 f"{', '.join(DEPTHS_FAST)}; C1+C2, C3+C4 or three or four channels: {', '.join(DEPTHS_SLOW)})")
            cmds.append(f":ACQ:MDEP {md.upper()}")
            slow.add(cmds[-1])  # a memory-depth change can keep the scope busy for a while
        if interpolation is not None:
            cmds.append(f":ACQ:INT {onoff(interpolation)}")
        if sequence_count is not None:
            if sequence_count < 1:
                raise ValueError("sequence count must be at least 1")
            cmds.append(f":ACQ:SEQ:COUN {int(sequence_count)}")
        if sequence is not None:
            cmds.append(f":ACQ:SEQ {onoff(sequence)}")
        depth_changed = any(c.startswith(":ACQ:MDEP") for c in cmds)
        for c in cmds:
            self.slow_write(c) if c in slow else self.write(c)
        settled = self._settle_acquisition() if depth_changed else True
        state = self.acquisition()
        if not settled:
            state.settled = False
            state.notes.append("the sample rate and point count do not (yet) agree with the memory depth and timebase: they were "
                               "still being updated after 3 s; read them again before sizing a waveform fetch")
        if want_type is not None and state.type.strip().upper() != want_type.upper():
            state.coerced = True
            state.notes.append(f"asked for {want_type}, the scope uses {state.type}: coerced (ERES above 3.0 bits is coerced to 3.0 "
                               "at 2 GSa/s; the limit may depend on the sample rate)")
        return state

    # --------------------------------------------------------------- trigger
    def trigger(self) -> TriggerState:
        """Mode, type and status always; the edge fields only while the type is
        EDGE (the only type whose queries have been exercised)."""
        st = TriggerState(mode=self._k(":TRIG:MODE?", TRIGGER_MODES), type=self.query(":TRIG:TYPE?"),
                          status=self.trigger_status())
        if st.type.strip().upper() == "EDGE":
            st.source = self.query(":TRIG:EDGE:SOUR?")
            st.level = self._f(":TRIG:EDGE:LEV?")
            st.slope = self._k(":TRIG:EDGE:SLOP?", SLOPES)
            st.coupling = self._k(":TRIG:EDGE:COUP?", TRIGGER_COUPLINGS)
            st.holdoff = self._f(":TRIG:EDGE:HLDT?")
            st.holdoff_mode = self.query(":TRIG:EDGE:HOLD?").strip()
        return st

    def set_trigger(self, *, mode: str | None = None, source: str | None = None,
                    level: float | None = None, slope: str | None = None,
                    coupling: str | None = None, holdoff: float | None = None) -> TriggerState:
        """Edge-trigger setup. Setting any edge parameter first selects the edge
        trigger type if another type is active. The source must be a channel that is
        on (measured: the scope answers an off channel with -200). `holdoff` in seconds
        sets the hold-off time and switches the hold-off to TIME; 0 switches it OFF."""
        cmds: list[str] = []
        edge_args = any(v is not None for v in (source, level, slope, coupling, holdoff))
        if edge_args and self.query(":TRIG:TYPE?").strip().upper() != "EDGE":
            cmds.append(":TRIG:TYPE EDGE")
        if source is not None:
            src = _source(source)
            if not self._source_on(src):
                # measured: the scope rejects an off channel as the trigger source (-200)
                raise ScopeError(f"channel {src} is off: the scope refuses an off channel as the edge "
                                 "trigger source; switch it on first")
            cmds.append(f":TRIG:EDGE:SOUR {src}")
        if level is not None:
            cmds.append(f":TRIG:EDGE:LEV {fmt_num(level)}")
        if slope is not None:
            cmds.append(f":TRIG:EDGE:SLOP {choose(slope, SLOPES, 'slope', {'RISE': 'RISing', 'FALL': 'FALLing'})}")
        if coupling is not None:
            cmds.append(f":TRIG:EDGE:COUP {choose(coupling, TRIGGER_COUPLINGS, 'trigger coupling')}")
        if holdoff is not None:
            if holdoff < 0:
                raise ValueError("hold-off must not be negative")
            if holdoff == 0:
                cmds.append(":TRIG:EDGE:HOLD OFF")
            else:
                # measured: HLDTime alone changes nothing visible while HOLDoff is OFF
                cmds.append(f":TRIG:EDGE:HLDT {fmt_num(holdoff)}")
                cmds.append(":TRIG:EDGE:HOLD TIME")
        if mode is not None:
            cmds.append(f":TRIG:MODE {choose(mode, TRIGGER_MODES, 'trigger mode')}")
        for c in cmds:
            self.write(c)
        return self.trigger()

    # ---------------------------------------------------------- measurements
    def measure(self, source: str, items: list[str] | tuple[str, ...], enable: bool = False,
                leave_on: bool = False, check_acquisition: bool = True) -> dict:
        """Simple-mode measurements of `items` on `source`.

        A value query for a measurement that is switched off may hang the scope,
        so before any value is asked for this confirms that the channel is on,
        that the simple measurement mode is selected and that measurement is
        enabled (`:MEAS?`; with `enable=True` it is switched on for the read
        and off again), and it switches each item on (`:MEAS:SIMP:ITEM
        <item>,ON`). Items cannot be queried, so what was on before is unknown:
        afterwards the items are switched off again unless `leave_on` (an item the
        user already had on the screen is therefore switched off too). The
        simple-measurement source is pointed at `source` and put back.
        After an ordinary error every restore step is still tried and what could
        not be put back is added to the error as a note. After an interrupt
        (Ctrl-C, SystemExit) NOTHING is sent, the restore included: a command may
        be half in flight. The items may then stay on the display, the source may
        stay at `source` and measurement may stay switched on; the interrupt
        carries a note listing them, and this object refuses further commands
        until `sync()`.
        A value the scope cannot compute comes back as None. Unless `check_acquisition` is false the acquisition counter is checked
        (`acquisition_liveness`): the result carries `acquiring`, and if it is false (the scope is running in AUTO but not
        acquiring) the values are flagged `settled: false` with the reason.
        Measured: `:MEAS?` answers OFF; `:MEAS ON|OFF`, the
        `:MEAS:SIMP:ITEM` and `:MEAS:SIMP:SOUR` setters and `:MEAS:SIMP:VAL?
        <item>` were not probed."""
        src = _source(source)
        names = []
        for it in items:
            name = str(it).strip().upper()
            if name not in MEASURE_ITEMS:
                raise ValueError(f"unknown measurement item {it!r}")
            names.append(name)
        if not names:
            raise ValueError("no measurement items given")
        if not self._channel_on(int(src[1])):
            raise ScopeError(f"channel {src} is off: switch it on before measuring it")
        mode = self.query(":MEAS:MODE?")
        if not mode.strip().upper().startswith("SIMP"):
            raise ScopeError(f"measurement mode is {mode!r}, not SIMPle; the driver does not change it")
        original = ""
        switched: list[str] = []
        touched = {"enable": False, "source": False, "items": []}  # set BEFORE each write goes out: what an interrupt may leave changed

        def left_behind() -> list[str]:
            left = [f"measurement item {n} may be left switched on (on the display)" for n in touched["items"]]
            if touched["source"]:
                left.append(f"the simple-measurement source may be left at {src} (it was {original})")
            if touched["enable"]:
                left.append("measurement may be left switched ON (it was off)")
            return left

        def restore() -> list[str]:
            # Driven by `touched` (set BEFORE each write), not by what was confirmed: a switch-on that was reported rejected, or whose
            # confirmation failed, may have taken effect all the same. A source that was never written is not written back.
            try:
                return self._restore_measure(original if touched["source"] else src, src, touched["enable"],
                                             [] if leave_on else list(touched["items"]))
            except BaseException as e:
                if self._is_interrupt(e):  # it landed in the restore itself: the restore ends there
                    self._interrupted(e, "the restore after a measurement", left_behind())
                raise

        try:
            if not self._b(":MEAS?"):
                if not enable:
                    raise ScopeError("measurement is switched off: asking an off measurement for values can hang "
                                     "the scope. Pass enable=True to switch it on for the read (and off again)")
                touched["enable"] = True
                self.write(":MEAS ON", mark=False)
            original = self.query(":MEAS:SIMP:SOUR?").strip()
        except Exception as e:
            if touched["enable"]:  # `:MEAS ON` went out (or may have): switch it off again, as after an error in the body
                problems = restore()
                if problems:
                    e.add_note("measurement restore incomplete: " + "; ".join(problems))
                else:
                    e.add_note("measurement had been switched on for this read and was switched off again")
            raise
        except BaseException as e:  # as below: nothing more is sent
            self._interrupted(e, "a measurement", left_behind())
            raise
        values: dict[str, float | None] = {}
        raw: dict[str, str] = {}
        invalid: dict[str, str] = {}
        settled, mnotes, evidence, implausible = True, [], "", {}
        try:
            if original.upper() != src:
                touched["source"] = True
                self.write(f":MEAS:SIMP:SOUR {src}", mark=False)
            for name in names:
                touched["items"].append(name)
                self.write(f":MEAS:SIMP:ITEM {name},ON", mark=False)
                switched.append(name)
            age = self._change_age()
            problem = self._state_problem()
            if age is None or age >= MEASURE_LAG_WINDOW_S:
                values, raw, invalid = self._read_items(names)
                evidence = ("no setting change by this driver is on record" if age is None else
                            f"{age:.0f} s since the last setting change known to the driver") + \
                           " (a single read; changes made at the front panel are not visible to the driver)"
                if invalid:
                    mnotes.append("this read returned error text: the scope recomputes for a while after the items are switched on "
                                  "(measured); read again in a few seconds")
            else:
                wait = MEASURE_SETTLE_S - age
                if wait > 0:
                    self.sleep(wait)  # measured: values read 0.3 s after a range change were still the previous range's
                waited = max(age, 0.0) + max(wait, 0.0)
                values, raw, invalid = self._read_items(names)
                stopped = self.trigger_status().strip().lower() in ("stop", "fstop")
                self.sleep(MEASURE_REREAD_S)
                v2, r2, inv2 = self._read_items(names)
                differs = any(v2[n] is not None and values[n] is not None and v2[n] != values[n] for n in names)
                values, raw, invalid = v2, r2, inv2
                if stopped:
                    settled = False
                    evidence = "the acquisition is stopped after a setting change: the readout may describe the record from before it"
                elif differs and not invalid and waited >= MEASURE_SETTLE_S:
                    evidence = (f"{waited:.1f} s since the last known change and the values changed between two reads "
                                f"{MEASURE_REREAD_S:g} s apart (the readout was updating)")
                else:
                    settled = False
                    evidence = ("two reads right after a setting change did not show an updating readout (identical values or error "
                                "text): not evidence of freshness")
                if not settled:
                    mnotes.append("this firmware's measurement readout can lag for several seconds after a range change: read again "
                                  "in a few seconds before trusting these values")
            if problem:
                settled = False
                evidence = f"the settle state cannot be relied on: {problem}"
                mnotes.append(f"{problem}; changes made by earlier calls may be unrecorded, so no measurement can be called settled: "
                              f"{RECOVERY}")
            acquiring = "unknown"
            if check_acquisition:
                lv = self._liveness_or_unknown()
                acquiring = lv["acquiring"]
                if acquiring is False:
                    settled = False
                    evidence = "the scope is not acquiring: " + lv["note"]
                    mnotes.append(lv["note"])
            implausible = self._implausible(src, values)
            if implausible:
                settled = False
                for item, why in implausible.items():
                    mnotes.append(f"{item}: off screen or stale: {why} (the number is returned as read)")
        # The restore is default-deny, as in `fetch_waveform`: it is sent only below, once the body has completed, and in the handler
        # of an ordinary Exception. An interrupt (Ctrl-C and its kind) reaches neither: a command may be half in flight, so nothing
        # more is sent, and the items, the source and the enable are left as they were at that moment.
        except Exception as e:
            problems = restore()
            if problems:
                e.add_note("measurement restore incomplete: " + "; ".join(problems))
            raise
        except BaseException as e:
            self._interrupted(e, "a measurement", left_behind())
            raise
        problems = restore()
        left_on = [n for n in switched if leave_on or any(f"item {n} " in x for x in problems)]
        if invalid:
            mnotes.append("some items returned error text instead of a measurement: they are in `invalid` and their value is null "
                          "(measured: the scope answers this for a while after a range change)")
        return {"source": src, "values": values, "raw": raw, "invalid": invalid, "off_screen_or_stale": implausible,
                "settled": settled and not invalid, "acquiring": acquiring, "evidence": evidence, "notes": mnotes, "items_left_on": left_on, "restore_problems": problems, "partial_restore": bool(problems)}

    def _implausible(self, src: str, values: dict) -> dict[str, str]:
        """Voltage-type values that do not fit the current screen range are reported (never dropped or altered): either legitimately off
        screen or stale (a stale 17 mV reading at 2 mV/div is both outside the 8 divisions)."""
        n = int(src[1])
        scale, offset = self._f(f":CHAN{n}:SCAL?"), self._f(f":CHAN{n}:OFFS?")
        out: dict[str, str] = {}
        for item, v in values.items():
            if v is None:
                continue
            if item in ("PKPK", "AMPL"):
                limit, what = 8.4 * scale, f"more than the screen height (8 divisions of {scale:g} V)"
            elif item in VOLT_LEVEL_ITEMS:
                limit, what = 4.2 * scale + abs(offset), f"outside +/-4 divisions of {scale:g} V around the offset {offset:g} V"
            elif item in ("STDEV", "VSTD"):
                limit, what = 4.2 * scale, f"more than half the screen height (4 divisions of {scale:g} V)"
            else:
                continue
            if abs(v) > limit:
                out[item] = f"{v:g} V is {what}"
        return out

    def _read_items(self, names: list[str]) -> tuple[dict, dict, dict]:
        values: dict[str, float | None] = {}
        raw: dict[str, str] = {}
        invalid: dict[str, str] = {}
        for name in names:
            text = self.query(f":MEAS:SIMP:VAL? {name}")
            raw[name] = text
            values[name] = parse_float_or_none(text)
            if values[name] is None and re.search(r"[A-Za-z]{3,}", text):
                invalid[name] = text.strip()  # measured: "The number of measurements is zero" and similar
        return values, raw, invalid

    def _restore_measure(self, original: str, src: str, turned_on: bool, items_off: list[str]) -> list[str]:
        """Put the measurement items, source and enable back, every step tried
        whatever the others did. Returns what could not be put back (empty when all
        is as found). Never raises, and does nothing once the scope has stopped
        answering."""
        if self.dead:
            return ["the scope stopped answering: measurement items, source and enable may be left changed"]
        problems: list[str] = []

        def attempt(cmd: str, what: str) -> None:
            if self.dead:
                problems.append(f"{what} (the scope stopped answering)")
                return
            try:
                self.write(cmd, mark=False)
            except SdsError as e:
                problems.append(f"{what} ({e})")

        for name in items_off:
            attempt(f":MEAS:SIMP:ITEM {name},OFF", f"item {name} left on")
        if original.upper() != src:
            attempt(f":MEAS:SIMP:SOUR {original}", f"measurement source left at {src} (was {original})")
        if turned_on:
            attempt(":MEAS OFF", "measurement left switched on (it was off)")
        return problems

    # ------------------------------------------------------------ DVM, counter
    def dvm(self) -> dict:
        """The value is only asked for while the DVM is on."""
        enabled = self._b(":DVM?")
        out = {"enabled": enabled, "source": self.query(":DVM:SOUR?"),
               "mode": self._k(":DVM:MODE?", DVM_MODES), "value": None}
        if enabled:
            if self._source_on(out["source"]):
                out["value"] = parse_float_or_none(self.query(":DVM:CURR?"))
            else:
                out["note"] = f"the DVM source {out['source']} is off: no reading was asked for"
        return out

    def set_dvm(self, *, enabled: bool | None = None, source: str | None = None,
                mode: str | None = None) -> dict:
        """Setters measured: `:DVM ON|OFF`, `:DVM:SOUR`, `:DVM:MODE` (all five modes)."""
        cmds = []
        if source is not None:
            src = _source(source)
            if not self._source_on(src):
                raise ScopeError(f"channel {src} is off: switch it on before making it the DVM source")
            cmds.append(f":DVM:SOUR {src}")
        if mode is not None:
            cmds.append(f":DVM:MODE {choose(mode, DVM_MODES, 'DVM mode')}")
        if enabled is not None:
            cmds.append(f":DVM {onoff(enabled)}")
        for c in cmds:
            self.write(c)
        if cmds:
            self.sleep(DVM_SETTLE_S)  # measured: the reading lags a mode change by about 1 s
        out = self.dvm()
        if cmds:
            out["settled_after_s"] = DVM_SETTLE_S
        return out

    def counter(self) -> dict:
        """The value is only asked for while the counter is on.
        Measured: `:COUN:CURR?` answers 0.0 on an open input."""
        enabled = self._b(":COUN?")
        out = {"enabled": enabled, "source": self.query(":COUN:SOUR?"),
               "mode": self.query(":COUN:MODE?"), "value": None}
        if enabled:
            if self._source_on(out["source"]):
                out["value"] = parse_float_or_none(self.query(":COUN:CURR?"))
                if out["mode"].strip().upper().startswith("FREQ") and out["value"] == COUNTER_BELOW_RANGE:
                    # measured: 1.0 is what the counter answers when the frequency is below its range (the screen shows < 2.0 Hz)
                    out["raw_value"], out["value"], out["below_range"] = out["value"], None, True
                    out["note"] = "the counter reads 1.0 when the frequency is below its range (the screen shows < 2.0 Hz): not a 1 Hz measurement"
            else:
                out["note"] = f"the counter source {out['source']} is off: no reading was asked for"
        return out

    def set_counter(self, *, enabled: bool | None = None, source: str | None = None,
                    mode: str | None = None) -> dict:
        """Setters: TODO-VERIFY. `mode` is passed through as a keyword
        (`FREQuency` is the only value seen)."""
        cmds = []
        if source is not None:
            src = _source(source)
            if not self._source_on(src):
                raise ScopeError(f"channel {src} is off: switch it on before making it the counter source")
            cmds.append(f":COUN:SOUR {src}")
        if mode is not None:
            if not re.fullmatch(r"[A-Za-z]{3,12}", mode):
                raise ValueError(f"invalid counter mode {mode!r}")
            cmds.append(f":COUN:MODE {mode}")
        if enabled is not None:
            cmds.append(f":COUN {onoff(enabled)}")
        for c in cmds:
            self.write(c)
        return self.counter()

    # ------------------------------------------------------------ screenshot
    def screenshot(self, timeout: float = SCREENSHOT_TIMEOUT_S) -> bytes:
        """The screen as PNG bytes (`:PRIN? PNG`: a raw PNG plus one LF)."""
        return extract_png(self._query_bytes(":PRIN? PNG", timeout))

    # -------------------------------------------------------------- waveform
    def fetch_waveform(self, source: str = "C1", *, width: str = "BYTE", start: int = 0,
                       points: int | None = None, max_chunk: int = 1_000_000,
                       max_points: int | None = None, alignment: str = "descriptor",
                       adc_bits: int | None = None, stop_first: bool = False,
                       restore: bool = True, check_acquisition: bool = True) -> Waveform:
        """Read a channel's waveform memory in chunks.

        The channel must be on (reading an off channel is not attempted: value
        queries for disabled features can hang the scope). Sequence: remember
        `:WAV:SOUR/WIDT/STAR/POIN/INT`, set source, width, interval 1 (and, for
        WORD, byte order LSB if the scope accepts it), `:WAV:STAR`/`:WAV:POIN`,
        then `:WAV:PRE?` (346-byte WAVEDESC) and `:WAV:DATA?` pieces of at most
        min(`:WAV:MAXP?`, max_chunk) points, advancing `:WAV:STAR` by the points
        actually received (firmware 1.2.x has been seen to ignore the page size,
        so the announced size is never trusted). The pointers are restored
        afterwards unless `restore=False`. `max_points` refuses before reading
        anything if the record is longer. With `stop_first` the acquisition is
        stopped first (left stopped): the guide advises reading a frozen frame.

        Run state: a multi-page read of an acquisition that is running in AUTO or
        NORMal mode stops it and sets it running again (also when the stop itself is
        reported rejected: it may have taken effect). The stop is written to the
        leftover record BEFORE it is sent and removed after the confirmed run, so a
        later session can say that the driver left the acquisition stopped; if the
        record cannot be written or is unreadable the read is refused and nothing is
        stopped (pass `stop_first=True`, or clear the record). What is NOT put back: after
        silence (a missed reply, a transport error) no `:TRIG:RUN` is sent, so the
        acquisition is left stopped; once the scope has stopped answering nothing is
        sent at all; and after an interrupt (Ctrl-C, SystemExit) nothing is sent
        either: pointers, run state and possibly `*ESE` are left as they were at
        that moment, the interrupt carries a note listing them, and this object
        refuses further commands until `sync()`. A restore step that fails after an
        error is added to that error as a note.

        Time: t0 = delay - timebase * 10 / 2 + start * dt, dt = interval /
        `:ACQ:SRAT?` (guide EN11G p.759; TODO-VERIFY the sign of the delay with a
        non-zero horizontal position). Volts: see wavedesc.py (BYTE divisor is
        codes-per-div / 2**(adc_bits - 8), taken from a real descriptor); `adc_bits`
        and `alignment` override the descriptor for WORD (measured: the descriptor
        gives 7680 codes/div and 16 bits in both widths, WORD is little endian
        and 12-bit left-aligned)."""
        src = _source(source)
        width = choose(width, WIDTHS, "width")
        bps = 1 if width == "BYTE" else 2
        if start < 0 or (points is not None and points < 1) or max_chunk < 1:
            raise ValueError("start must be >= 0, points and max_chunk at least 1")
        if not self._channel_on(int(src[1])):
            raise ScopeError(f"channel {src} is off: switch it on before reading its waveform")
        if stop_first:
            self.stop()
        saved: dict[str, str] = {}
        warnings: list[str] = []
        notes: list[str] = []
        acquiring: Any = "unknown"
        was_running = False
        can_autostop = False
        stopped_by_us = False

        def left_behind() -> list[str]:
            left = ["the acquisition may be left STOPPED (it was running and was stopped for the fetch: set it running again with "
                    "run; the stop is recorded, and the status of a later session says so)"] if stopped_by_us else []
            if saved:
                left.append("the :WAV: readout pointers (source, width, start, points, interval, byte order) may be left changed")
            return left

        def restore_after_fetch(run_too: bool, problems: list[str]) -> None:
            """The pointers back, then (if the driver stopped the acquisition, and not after silence) `:TRIG:RUN`."""
            try:
                self._restore_waveform(saved, problems)
                if run_too and stopped_by_us and not self.dead:
                    try:
                        self.run()  # put it back as it was found
                    except SdsError as e:
                        problems.append(f"the acquisition was stopped for the fetch and could not be set running again ({e})")
            except BaseException as e:
                if self._is_interrupt(e):  # it landed in the restore itself: the restore ends there
                    self._interrupted(e, "the restore after a waveform fetch", left_behind())
                raise
        if not stop_first:
            was_running = self.trigger_status().strip().lower() not in ("stop", "fstop")
            # only AUTO and NORMal come back to the state they were in with a plain RUN; SINGle armed (Ready/Arm) would become continuous
            mode_then = self.query(":TRIG:MODE?").strip() if was_running else None
            can_autostop = was_running and mode_then.upper().startswith(("AUTO", "NORM"))
            age = self._depth_change_age()
            if was_running and age is not None and age < RUNNING_FETCH_AFTER_DEPTH_S:
                raise ScopeError(
                    f"refused: the memory depth (or the channel set) was changed {age:.1f} s ago and the acquisition is still running (changes "
                    "made at the front panel cannot be seen, so this does not cover them). A fetch on a running "
                    f"acquisition within {RUNNING_FETCH_AFTER_DEPTH_S:g} s of a depth change is the leading (unproven) suspect for the "
                    "acquisition that stopped on this unit a few seconds after exactly that sequence. Wait, or pass stop_first=true "
                    "(it stops the acquisition and leaves it stopped).")
            if check_acquisition:
                lv = self._liveness_or_unknown()
                acquiring = lv["acquiring"]
                if acquiring is False:  # flagged, not refused: the record in memory can be read, but it is not live data
                    warnings.append(lv["note"])
        if restore:
            # `:WAV:BYT?` answers (measured on hardware), so byte order is restored too
            saved = {k: self.query(f":WAV:{k}?").strip() for k in ("SOUR", "WIDT", "STAR", "POIN", "INT", "BYT")}
            prev = re.fullmatch(r"C([1-4])", saved["SOUR"].upper())
            if prev and not self._channel_on(int(prev.group(1))):
                # selecting a channel that is off as the source can switch it on (measured on hardware)
                del saved["SOUR"]
                notes.append(f"the waveform source is left at {src}: the previous source {prev.group(0)} is off and selecting an "
                             "off channel would switch it on")
        try:
            if self._recently_changed() and not self._settle_acquisition():
                raise ScopeError("the sample rate and point count do not agree with the memory depth and timebase yet (a setting "
                                 "was changed moments ago and the scope still reports the old values): not sizing the transfer "
                                 "from them; wait a few seconds and fetch again")
            total = parse_int(self.query(":ACQ:POIN?"))
            maxp = parse_int(self.query(":WAV:MAXP?"))
            srate = self._f(":ACQ:SRAT?")
            if not srate > 0:
                raise ScopeError(f"the scope reports a sample rate of {srate}")
            avail = total - start
            if avail <= 0:
                raise ScopeError(f"nothing to read: {total} points available, start is {start}")
            want = avail if points is None else min(points, avail)
            if max_points is not None and want > max_points:
                raise ScopeError(f"{want} points requested, more than the limit of {max_points}: "
                                 "ask for fewer points or another format")
            chunk = max(1, min(maxp, max_chunk, want))
            if can_autostop and want > chunk:
                # each `:WAV:DATA?` page reads whatever record is current: on a running acquisition pages from different acquisitions
                # would be spliced together. Stop for the fetch and set it running again afterwards.
                # recorded BEFORE the stop goes out (leftover.py): a later session can then say who stopped it. No record, no stop.
                self._record_stop("a multi-page waveform read", mode_then,
                                  "pass stop_first=true (the acquisition is then stopped, and left stopped, on your instruction)")
                stopped_by_us = True  # set BEFORE the stop goes out: an interrupt or a failure in the middle of it may have stopped it
                self.write(":TRIG:STOP")  # not stop(): that is the explicit stop, which forgets the record
                notes.append(f"the acquisition was running and the fetch needs {-(-want // chunk)} pages, so it was stopped for the fetch "
                             "and set running again afterwards (pages of a running acquisition can come from different acquisitions)")
            elif was_running and not can_autostop and want > chunk:
                notes.append("the trigger mode is not AUTO or NORMal (SINGle or forced): the acquisition was not stopped for this multi-page read "
                             "(a plain run would not put it back); pages of one record are read as they are")
            elif was_running:
                notes.append("the acquisition was running: the record may change between the preamble and the data (single page)")
            self.write(f":WAV:SOUR {src}")
            self.write(f":WAV:WIDT {width}")
            self.write(":WAV:INT 1")
            if width == "WORD":
                try:
                    self.write(":WAV:BYT LSB")  # LSB is what `:WAV:BYT?` answered (measured); the setter was accepted
                except CommandRejected:
                    warnings.append("the scope does not accept :WAV:BYT; WORD byte order assumed LSB")
            self.write(f":WAV:STAR {start}")
            self.write(f":WAV:POIN {chunk}")
            try:
                pre = decode_preamble(parse_block(self._query_bytes(":WAV:PRE?", PREAMBLE_TIMEOUT_S)).payload)
            except BlockError as e_pre:
                status = self.trigger_status()
                if "not finite" in str(e_pre) and status.strip().lower() in ("stop", "fstop") and self._run_recent():
                    raise ScopeError("the record is not there: run() restarted the acquisition, which clears the record, and it "
                                     "was stopped again before a new one was acquired. Run, wait for a trigger (AUTO gives "
                                     "one within moments), then stop and fetch") from None
                if status.strip().upper() in ("READY", "ARM"):
                    # measured: while armed and waiting for a trigger there is no complete record and
                    # the descriptor holds a non-finite horizontal interval
                    raise ScopeError(f"the acquisition is armed and waiting for a trigger (status {status}): "
                                     "there is no complete record to read; wait for it to stop, force a "
                                     "trigger, or stop the acquisition first") from None
                raise
            if pre.comm_type != (0 if width == "BYTE" else 1):
                warnings.append(f"preamble comm_type {pre.comm_type} does not match width {width}")
            interval = max(pre.data_interval, 1)
            if interval != 1:
                warnings.append(f"the scope reports data interval {interval} although 1 was set")
            data = bytearray()
            got = 0
            set_poin = chunk
            for _ in range(want + 2):  # each pass reads at least one point or raises
                if got >= want:
                    break
                n = min(chunk, want - got)
                if got:
                    self.write(f":WAV:STAR {start + got}")
                if n != set_poin:
                    self.write(f":WAV:POIN {n}")
                    set_poin = n
                payload = parse_block(self._query_bytes(":WAV:DATA?", WAVEFORM_TIMEOUT_S)).payload
                if len(payload) % bps:
                    raise ScopeError(f"chunk of {len(payload)} bytes is not a whole number of {width} samples")
                received = len(payload) // bps
                if received == 0:
                    raise ScopeError(f"the scope returned no data at point {start + got}")
                if received < n:
                    note = "the scope returned fewer points than requested; re-paginated by what arrived"
                    if note not in warnings:
                        warnings.append(note)
                take = min(received, n)
                data += payload[:take * bps]
                got += take
            bits = pre.adc_bits if adc_bits is None else adc_bits
            codes, used = decode_samples(bytes(data), width, bits, alignment)
            gain, offset = pre.volts_scaling(width, adc_bits)
            dt = interval / srate
            if abs(pre.horizontal_interval - dt) > 1e-3 * dt:
                warnings.append(f"preamble interval {pre.horizontal_interval:.6g} s disagrees with "
                                f"1 / :ACQ:SRAT? = {dt:.6g} s; used the latter")
            delay = self._f(":TIM:DEL?")
            tscale = self._f(":TIM:SCAL?")
            t0 = delay - tscale * GRID_DIVISIONS / 2 + start * dt
            wf = Waveform(source=src, width=width, codes=codes, gain=gain, offset=offset, t0=t0,
                          dt=dt, start=start, preamble=pre, alignment=used, warnings=warnings, notes=notes,
                          sample_rate_hz=srate / interval, acquiring=acquiring,
                          live_data=True if acquiring is True else (False if acquiring is False else None))
        # The restore is default-deny: there is no `finally`. It is sent only (a) below, once the body has completed, and (b) in the
        # handler of an Exception that has been classified. An interrupt anywhere (the body, the classification, the restore itself)
        # reaches neither place, so nothing is written after it.
        except InstrumentUnresponsive as e:
            raise InstrumentUnresponsive(f"{e}. The scope's :WAV: pointers may have been left changed.") from None
        except Exception as e:
            # a missed reply, a transport error, or a ScopeError raised BECAUSE the error-queue read got no answer: no `:TRIG:RUN`
            try:
                run_too = not self._is_silence(e)
            except BaseException as e2:
                if self._is_interrupt(e2):  # it landed in the classification: nothing has been allowed yet
                    self._interrupted(e2, "a waveform fetch", left_behind())
                raise
            problems: list[str] = []
            restore_after_fetch(run_too, problems)
            if problems:  # the warnings list dies with the exception: say it on the exception
                e.add_note("after this error: " + "; ".join(problems))
            raise
        except BaseException as e:  # Ctrl-C and its kind: a command may be half in flight, so nothing at all is written after it
            self._interrupted(e, "a waveform fetch", left_behind())
            raise
        restore_after_fetch(True, warnings)
        return wf

    def _restore_waveform(self, saved: dict[str, str], notes: list[str]) -> None:
        """Put the waveform pointers back. Skipped once the scope has stopped
        answering (they are then left changed, and the error says so). A restore
        whose confirmation read gets no reply is followed by the sync check, so a
        late reply cannot stay queued and answer the next query."""
        if not saved or self.dead:
            return
        try:
            for key, value in saved.items():
                self.write(f":WAV:{key} {value}", check=False)
            self._drain(self.liveness_timeout)
        except NoReply:
            dead = self._alive_after_miss("the waveform pointer restore", shown="the error-queue read (':SYST:ERR?') after the waveform pointer restore")
            notes.append("the waveform pointers may not all have been restored (no reply to the "
                         "confirmation read); read them back" + ("; the scope has stopped answering" if dead else ""))
        except (SdsError, ValueError) as e:
            notes.append(f"the waveform pointers may not all have been restored ({e})")

    # ------------------------------------------------------------ raw access
    def _gate(self, gate: str | None) -> None:
        if gate == "trig_edge" and self.query(":TRIG:TYPE?").strip().upper() != "EDGE":
            raise NotAllowed("edge-trigger settings are only queried while the trigger type is EDGE")
        if gate and gate.startswith("trigtype:"):
            want = gate.split(":", 1)[1].upper()
            if self.query(":TRIG:TYPE?").strip().upper() not in (want, want[:4]):
                raise NotAllowed(f"{want.lower()} trigger settings are only queried while that trigger type is selected")
        if gate and gate.startswith("on:"):
            if not self._b(f":{gate.split(':', 1)[1]}?"):
                raise NotAllowed(f"{gate.split(':', 1)[1]} is off: its settings are only queried while it is on")
        if gate == "dvm":
            if not self._b(":DVM?"):
                raise NotAllowed("the DVM reading is only queried while the DVM is on")
            if not self._source_on(self.query(":DVM:SOUR?")):
                raise NotAllowed("the DVM reading is only queried while its source channel is on")
        if gate == "counter":
            if not self._b(":COUN?"):
                raise NotAllowed("the counter reading is only queried while the counter is on")
            if not self._source_on(self.query(":COUN:SOUR?")):
                raise NotAllowed("the counter reading is only queried while its source channel is on")

    def raw_query(self, command: str, timeout: float | None = None) -> str:
        """A query that passed the raw allow-list (safety.py), after any
        precondition (gate) has been confirmed on the scope."""
        _, is_query, gate = check_raw(command)
        if not is_query:
            raise ScopeError("raw_query needs a query (ending in '?'); use raw_write for commands")
        self._gate(gate)
        return self.query(command.strip(), timeout=timeout)

    def raw_write(self, command: str) -> None:
        """A command that passed the raw allow-list; the error queue is checked afterwards."""
        _, is_query, _ = check_raw(command)
        if is_query:
            raise ScopeError("raw_write needs a command, not a query; use raw_query")
        self.write(command.strip())
        head = command.strip().split(" ")[0].lstrip(":").upper().split(":")
        if len(head) == 2 and head[0] in ("TRIG", "TRIGGER") and head[1] in ("RUN", "STOP"):
            self._clear_stop()  # an explicit run or stop by the raw path is the caller's choice of run state too

    # --------------------------------------------- dedicated destructive ops
    @_in_flight
    def reset(self, confirm: bool = False) -> None:
        """`*RST`: factory defaults. Discards the user's setup."""
        if not confirm:
            raise NotConfirmed("*RST restores factory defaults and discards the current setup: pass confirm=True")
        self._guard()
        self._mark_changed()
        self._note_depth_change()
        self.transport.write("*RST", self.timeout)
        self._await_completion("*RST", SLOW_TIMEOUT_S)  # measured: 8.3 s, *OPC? waits, no error; ESE and the :WAV: pointers are not reset
        self._confirm("*RST")

    def recall_factory_default(self, confirm: bool = False) -> None:
        """`:RECall:FDEFault` (guide EN11D). Measured: 9.0 s, *OPC? waits, no error; it behaves as `*RST` does and also switches the buzzer off."""
        if not confirm:
            raise NotConfirmed("recalling the factory default discards the current setup: pass confirm=True")
        self.slow_write(":RECall:FDEFault")

    # --------------------------------------------------------------- summary
    def snapshot(self, check_acquisition: bool = True) -> dict:
        """Everything worth knowing at a glance (queries the probe saw answered). Unless `check_acquisition` is false it also says whether
        the scope is really acquiring (`acquiring`, `acquiring_note`, `acquisition_check`; see liveness.py)."""
        snap = {
            "acquisition": self.acquisition().to_dict(),
            "timebase": self.timebase().to_dict(),
            "channels": [self.channel(n).to_dict() for n in CHANNELS],
            "trigger": self.trigger().to_dict(),
            "measure_mode": self.query(":MEAS:MODE?"),
            "dvm_enabled": self._b(":DVM?"),
            "counter_enabled": self._b(":COUN?"),
            "panel": self.remote_state(),
            **self._acquiring_fields(check_acquisition),
        }
        # LAST, after every query of the snapshot has been answered: the report marks `previous_session` as shown, and a status call
        # that fails must not have used that up. (It sends nothing itself: the trigger status read above is handed in.)
        snap["leftover"] = self.leftover_report(snap["trigger"].get("status"))
        return snap

    def _acquiring_fields(self, check: bool = True) -> dict:
        if not check:
            return {"acquiring": "unknown", "acquiring_note": "not checked (check_acquisition is off)"}
        lv = self._liveness_or_unknown()
        return {"acquiring": lv["acquiring"], "acquiring_note": lv["note"], "acquisition_check": lv}

    def health(self) -> dict:
        """Is the SCPI processor answering? A patient `*IDN?` sentinel (a busy
        scope gets `health_timeout` seconds), which also puts the reply stream
        back in step, then a normal `*IDN?` and the error queue.

        An object that is out of step (an interrupt) is refused up front, with no implicit sync: the sentinel would write to the
        scope. The one exception is an object that is ALSO latched as not answering: there `sync()` refuses because of the latch and
        this check would refuse because of the mark, so this check, which exists to take a fresh look after the owner has recovered
        the scope, lifts the latch and runs the `sync()` itself. If the check ends without a verdict (an interrupt, an error) the
        old latch is put back."""
        was_dead = self.dead
        if self.out_of_step and not was_dead:
            raise ScopeError(self.out_of_step)
        self.dead = None  # a fresh look: the caller decides whether to trust the old latch
        try:
            if self.out_of_step:  # latched AND marked: the way back is the sync (it is the same sentinel, plus the flush)
                self.sync()
                dead = None
            else:
                dead = self._alive("the health check")
        except BaseException:
            if self.dead is None:
                self.dead = was_dead  # no verdict was reached: the scope is not known to answer, the latch stays
            raise
        if dead:
            raise dead
        ident = self.identify()
        return {"alive": True, "model": ident.model, "errors": [e.to_dict() for e in self.drain_errors()],
                "sync": {**self.sync_info, "method": self.sync_method}}


@contextmanager
def connect(serial: str | None = None, lock_timeout: float = 10.0,
            timeout: float = DEFAULT_TIMEOUT_S, selfcal: str = "refuse") -> Iterator[Scope]:
    """Open the scope (USB), check it is a Siglent in native SCPI mode, and
    close it again, releasing the cross-process lock.

    While a self-calibration is recorded in the shared state every session is refused, before the USB interface is opened and again
    once the lock is held. `selfcal="finish"` is the one exception (used to close the calibration out): it skips the session sync and
    the identity check, because those send commands and the scope may still be busy; the finishing step sends the one `*IDN?`."""
    if selfcal == "refuse":
        _selfcal.gate()
    elif selfcal == "finish":
        _selfcal.precheck_finish(time.time(), _selfcal.monotonic())  # nothing to finish / too early: refuse before ANY USB access
    transport = open_transport(serial, lock_timeout=lock_timeout, timeout=timeout)
    debug = debug_target() is not None and selfcal == "refuse"  # the opt-in remote-lock bracket (docs/safety.md)
    if debug:
        transport = RecordingTransport(transport)
    bracket = None
    ok = False
    scope = None
    clean = True
    try:
        if selfcal == "refuse":
            _selfcal.gate()  # again, now that the lock is held (another process may have started one meanwhile)
        scope = Scope(transport, timeout=timeout)
        scope.session_opened()  # the marker of an open session, BEFORE the first command (leftover.py)
        if selfcal != "finish":
            try:
                scope.sync()
                scope.verify_identity()
            except WriteTimeout as e:
                raise WriteTimeout(f"the scope is not accepting commands: {e}. {hang_guidance()}") from None
        if debug:
            bracket = Bracket(scope, transport)
            bracket.opened()
        yield scope
        ok = True
    except BaseException as e:
        clean = isinstance(e, Exception)  # an ordinary error ends a session in order; an interrupt does not
        raise
    finally:
        try:
            if bracket is not None:
                bracket.closing(ok, calibrating=_selfcal.read_record()[0] != _selfcal.ABSENT)
        finally:
            try:
                if scope is not None:
                    scope.session_closed(clean and not scope.out_of_step)
            finally:
                transport.close()

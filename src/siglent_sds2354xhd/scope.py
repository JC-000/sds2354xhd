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
* ONE command hangs the whole SCPI processor, display and front panel included, until the unit is forcibly powered off:
  `:CURSor:MITem?` (five of five sends, cursors off and cursors ON; the USBTMC abort does not help). It is never sent, by any path,
  in any cursor state. Every other query that was tried does not hang it: a query for a feature that is off answers a stale or empty
  value (statistics, search, history frame, mask counts, decode result, edge fields under another trigger type, DVM and counter),
  or gets no reply and an execution error (-200) with the unit alive and answering afterwards (cursor values with cursors off,
  `:CURSor:SOURce2?` in the MANual modes, history time with history off, `:FUNCtion1:INVert?` under most operations): 34
  observations on 2026-12-09, none followed by a hang (docs/protocol-notes.md). `query` reads `:CURSor?` itself immediately before ANY cursor value query,
  whoever asks, and refuses unless the answer is exactly ON: with cursors off such a query only costs a timeout and leaves -200 in
  the queue. `query`, `_query_bytes` and `_send` refuse text that is not one printable-ASCII line, and `_send` refuses every query
  (no write can leave a reply queued for the guard's read to mistake for its own). The raw path has no cursor value query. The
  feature-on checks of the typed methods keep results honest (a stale or empty value is not a reading) and save the timeout.
  A missed reply is followed by ONE follow-up exchange (`_no_reply`): liveness query, the error queue read to its end, and (only if
  it held -200) one short `*IDN?`; if every step is answered the query is `NotApplicableNow` (a `NoReply`, nothing latched); silence on any step is the hang signature and a scope that stops
  answering is reported as `InstrumentUnresponsive` once, after which this object refuses to send anything more.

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
from .errors import (IdentityMismatch, TransportError, WriteTimeout, hang_guidance, BlockError, CommandRejected, InstrumentUnresponsive, NoReply, NotAllowed, NotApplicableNow,
                     NotConfirmed, ScopeError, SdsError)
from .safety import check_raw, is_cursor_mitem, is_cursor_value_query, require_one_line
from .scpi import (MEASURE_ITEMS, ScpiError, canon_reply, choose, fmt_num, onoff, parse_bool, parse_error,
                   parse_float, parse_float_or_none, parse_int, quote, unquote, header_matches)

from .extras import ExtrasMixin
from .liveness import LivenessMixin
from .panel import Bracket, PanelMixin, RecordingTransport, debug_target
from . import leftover as _leftover
from . import selfcal as _selfcal
from . import signals as _signals
from .selfcal import SelfCalMixin
from .state import PROCESS as _PROCESS_STATE, RECOVERY, SharedState
from .transport import (DEFAULT_LAN_PORT, Transport, is_decode_result_query, open_transport, resolve_mode,
                        take_selection, usb_hint)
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
# of these. Each of these, `stop` and `fstop` has been seen on this unit; TODO-VERIFY: whether `:TRIG:STAT?` has further strings
# (docs/protocol-notes.md).
RUNNING_STATES = ("auto", "arm", "ready", "trig'd", "roll")
STOPPED_STATES_LOWER = ("stop", "fstop")
POST_RUN_CHECK_S = 2.0  # after the driver's own run in AUTO: how long to watch for the acquisition to restart
COUNTER_SETTLE_S = 2.5  # two switch-ons (2026-12-09): 0.0 at once and 0.3 s later; 0.0 at once and 1000.0 about 2.3 s later


class WaveformStopLost(ScopeError):
    """The unit no longer reads stopped where a waveform command was about to be sent (or the driver's stop did not take effect). Raised
    BEFORE that command; the handler of `fetch_waveform` then sends nothing at all: no further `:WAV:` command (so no pointer restore) and no run.
    `status` is the text the unit answered and `kind` its class (`_status_class`: "running", or None for a word the driver does not know)."""

    status: str = ""
    kind: str | None = None


def _status_class(text: str) -> str | None:
    """"stopped", "running" or None (not positively known: empty, garbled, an uncatalogued word). Fail closed: only a known
    status leads anywhere."""
    s = text.strip().lower()
    if s in STOPPED_STATES_LOWER:
        return "stopped"
    if s in RUNNING_STATES:
        return "running"
    return None

# Measured on hardware (function check part A): the memory depths the unit accepts depend on the channels that are on.
DEPTHS_FAST = ("20k", "200k", "2M", "20M")  # one channel, or C1+C3, C2+C4, C1+C4, C2+C3: 2 GSa/s per channel
DEPTHS_SLOW = ("10k", "100k", "1M", "10M")  # C1+C2, C3+C4, or three or four channels: 1 GSa/s per channel
FAST_PAIRS = ((1, 3), (2, 4), (1, 4), (2, 3))
ACQ_SETTLE_S = 3.0  # :ACQ:SRAT? / :ACQ:POIN? lag a depth change by 1-1.5 s even after *OPC? (38 of 48 cases)
RECENT_CHANGE_S = 5.0  # a setting changed by this driver less than this long ago may not have reached the readings yet
MEASURE_LAG_WINDOW_S = 10.0  # after a change the readout can lag for several seconds (stale for 8 s in one experiment)
# OBSERVED 2026-12-11 (docs/protocol-notes.md, "The first value query after :MEAS ON"; LAN and USB alike): a `:MEAS:SIMP:VAL?` sent less than about
# 18 ms after `:MEAS ON` answered "The number of measurements is zero" in 41 of 57 LAN trials and 15 of 25 USB trials (error queue empty after every
# null); 18 ms or more after it 2 of 113 LAN and 0 of 35 USB. From the raw trials (b2.jsonl, 128 LAN null trials, 15 USB): a number came within 100 ms in
# 107 LAN cases (15 of 15 USB) and after 0.647 to 0.746 s in the other 21; in 20 of those 21 the SECOND re-query's reply itself arrived that late
# (a slow reply, not a long null window), which the query timeout covers, not the polls. So when THIS call switched measurement on and a value reply is
# that text, `measure` asks again every 0.1 s, ONE budget of 15 rounds per call (1.5 s of sleeping, 2.0 times the longest wait seen), and says how many it
# needed. Never when the driver did not switch measurement on (0 of 10 null with it already on). `****` is not retried (two re-checks turned `****` into
# a number after 0.647 and 0.717 s, but `****` is also a real "not measurable" answer).
MEASURE_NULL_TEXT = "the number of measurements is zero"
MEASURE_NULL_POLL_S = 0.1
MEASURE_NULL_MAX_POLLS = 15
MEASURE_REREAD_S = 0.4  # a second read this long after the first: values that do not change between reads are not evidence of freshness
VOLT_LEVEL_ITEMS = ("MAX", "MIN", "TOP", "BASE", "MEAN", "CMEAN", "RMS", "CRMS", "MEDIAN")
MEASURE_SETTLE_S = 1.5  # live check: a measurement 0.3 s after a range change still showed the previous range's values
DVM_SETTLE_S = 2.5  # the DVM reading lags a mode or source change by about 2 s (2026-12-09: 1 s earlier, about 2 s on 15:16)
TIMEBASE_MIN = 1e-9  # 1 ns/div, the smallest the unit offers
COUNTER_MODES = ("FREQuency", "PERiod", "TOTalizer")
COUNTER_BELOW_RANGE = 1.0  # the counter answers 1.0 when the frequency is below its range (the screen shows < 2.0 Hz)


END_REPLY_OUTSTANDING = "interrupted, reply outstanding"  # the session record's end when a stop came after a missed reply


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
# The hang signature seen on this unit (`:CURSor:MITem?`, five of five): no reply to the query, and then the follow-up gets no reply
# either. A missed reply whose follow-up was answered in full is `NotApplicableNow`, not this.
_HANG_SIGNATURE = ("no reply to {what}, and then the follow-up got no reply either ({step}). That is the same shape as the one hang "
                   "seen on this unit (`:CURSor:MITem?`): the SCPI processor has probably stopped answering. {guidance}")
_PROBABLE_HANG_MIXED = ("no reply to {what}, and the error queue held {detail}: -200 together with other entries is not a pattern "
                        "seen with the unit alive, so it is treated as probably hung. {guidance}")
_PROBABLE_HANG_CAP = ("no reply to {what}, and the error queue held {detail}. A queue that is not empty after the driver's cap "
                      "is not a pattern seen with the unit alive, so it is treated as probably hung. {guidance}")
_DRAIN_CAP = 32  # error-queue entries the driver reads in one go
_NOT_APPLICABLE = ("no reply to {what}; the unit logged an execution error (-200) and then answered a liveness query, the error "
                   "queue (read to its end, only -200 in it) and a second liveness query. That is what was observed, not a cause. "
                   "On this unit the same has been seen when the query does not exist in the current state (a feature that is off, "
                   "a mode without the field, an operation without the setting, a history that is off) and once on a unit that "
                   "was still starting up; it is not the signature of the one hang seen (`:CURSor:MITem?`, where the follow-up "
                   "also got no reply). If the unit was just powered on, wait and try again. The scope is answering and the session "
                   "is usable; whether to go on is for the caller to decide")
_OPC_ERROR = ("{command!r} was sent and the scope then did not answer '*OPC?' and logged -200 (execution error): that may be the "
              "write's own rejection ({detail}), so it is treated as probably hung, as before. {guidance}")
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
    holdoff_mode_before: str | None = None  # set only by `set_trigger(holdoff=...)`: the mode read before the change (None: not read)
    notes: list[str] = field(default_factory=list)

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
    _ese_unrecorded: str | None = field(default=None, init=False, repr=False)  # why this session's `*ESE` original is not in the record
    sync_method: str | None = field(default=None, init=False)  # "ese", "idn" or None (not yet synced)
    _ese_original: int | None = field(default=None, init=False, repr=False)
    _idn_text: str | None = field(default=None, init=False, repr=False)
    _last_token: int = field(default=0, init=False, repr=False)
    # Over a transport that keeps late replies (LAN) the "`*ESE` does not work here" verdict belongs to THIS session, not to the process
    # (`_disable_ese`): a later session tries the route again, because without it a missed reply ends the LAN session (`_realign`).
    _ese_off: str | None = field(default=None, init=False, repr=False)
    selected_by: str = field(default="", init=False)  # how `connect()` came to this transport (`open_transport`), "" if built directly
    sync_mode: str = field(default_factory=lambda: os.environ.get("SDS2354XHD_SYNC", "auto").strip().lower())
    sync_info: dict = field(default_factory=dict, init=False)
    wallclock: Callable[[], float] = field(default=time.time, repr=False)  # wall clock for the shared settle state (tests inject one)
    monoclock: Callable[[], float] = field(default=_selfcal.monotonic, repr=False)  # counts through host sleep; with the wall clock: the conservative time since a self-calibration start
    _shared: SharedState | None = field(default=None, init=False, repr=False)
    # Live-test switch (status.py): lets the spec-driven setters that are not yet verified be sent. No tool
    # sets it; known-hang setters stay refused regardless.
    allow_unverified: bool = field(default=False, init=False)
    # True only while `slow_write`'s `*OPC?` wait runs: that query's `_guard()` takes no checkpoint (it belongs to the write's exchange).
    _no_checkpoint: bool = field(default=False, init=False, repr=False)
    # Per process on USB (over LAN it is the instance's `_ese_off`): once the `*ESE` sentinel has failed to read back (or the scope
    # rejected it), it is not tried again by any Scope in this process. The reason is in `sync_info`. No safety reason for the process-wide scope is
    # written down anywhere (docs/safety.md, docs/protocol-notes.md); it is the simplest "do not retry a method that failed". A later
    # session of the same process says in its note that it made no `*ESE` exchange (stage 3, 2026-12-08: the old note read like a new finding).
    _ese_disabled: ClassVar[str | None] = None

    # ------------------------------------------------------------ low level
    def _guard(self, checkpoint: bool = True) -> None:
        # The orderly-stop checkpoint of an entry point that asked for one (`signals.py`, the MCP server): at the START of an exchange,
        # before anything of it is written, never in the middle of one. A no-op for a program that installed no handlers.
        # `checkpoint=False` for the error-queue read that confirms a write (and for `slow_write`'s `*OPC?` wait, and the panel release's
        # confirmation): the write and its confirmation are one exchange.
        skip, self._no_checkpoint = self._no_checkpoint, False  # one-shot: only the first guard after it was set (the `*OPC?` query's)
        if checkpoint and not skip:
            _signals.checkpoint()
        if self.dead:
            raise InstrumentUnresponsive(self.dead)
        if self.out_of_step:
            raise ScopeError(self.out_of_step)

    def _mark_out_of_step(self, exc: BaseException, what: str | None = None) -> None:
        """Called for an interrupt, or for a transfer that failed mid-reply (`what` says which): from here on this object sends nothing
        until `sync()`."""
        if self.out_of_step is None:
            self.out_of_step = (
                f"refused, nothing was sent: an earlier call on this Scope {what or f'was interrupted ({type(exc).__name__})'} and a "
                "command may have been in flight with its reply unread, so the next replies could answer the wrong queries. "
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
    def _send(self, command: str, timeout: float, mark: bool = True, *, selfcal_close_out_idn: bool = False) -> None:
        """transport.write, with a USB write timeout latched as a hang (the second observed hang class). THE choke point for
        every write the driver makes (typed setters, the settings engine and area tools, trigger/decode/math, raw writes,
        autoset, recall default, run/stop/single/force): the change is recorded BEFORE the command is sent, so a write that
        fails half way still counts as a change. `mark=False` is for the driver's own plumbing (measurement items).

        Nothing that is not one printable-ASCII line goes out, and NO query goes out through here: ANY `?` anywhere in the text, quoted
        or not, is refused (whether the firmware reads a `?` or a `;` inside a quoted string as a query or a separator is unknown, so
        quotes hide nothing). A query sent as a write leaves its reply unread, and the next read (the cursor guard's `:CURSor?` among
        them) would take that stale reply for its own. Queries go through `query()`. The one named exemption is the self-calibration
        close-out `*IDN?` (selfcal.py), which is written here with a deadline-derived timeout and then read by `_read_patient`:
        `selfcal_close_out_idn=True`, and only for exactly `*IDN?`."""
        require_one_line(command)
        if "?" in command and not (selfcal_close_out_idn and command == "*IDN?"):
            raise NotAllowed(f"refused, nothing was sent: {command!r} contains a query mark (a '?' anywhere, even inside a quoted "
                             "string, is refused); queries go through query() (a query sent as a write would leave its reply "
                             "unread for the next read to mistake for its own)")
        self._refuse_cursor_mitem(command)  # the set form `:CURSor:MITem <...>`: no evidence for it, the query hung the unit every time
        if getattr(self.transport, "stream_suspect", False):
            self._realign()  # LAN only: a reply may be in the stream that nobody waits for; nothing goes out before it is shown to be in step
        if mark and self._affects_readings(command):
            self._mark_changed()
        try:
            self.transport.write(command, timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None

    def _confirm(self, command: str) -> None:
        try:
            errors = self.drain_errors(after_write=True)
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
            # part of the write's exchange: no checkpoint between the write and this wait (R30-3). The query's own signature is pinned
            # (the cursor guard has no flag), so the one `_guard()` of this call is told through a field that is reset right after.
            self._no_checkpoint = True
            try:
                self.query("*OPC?", timeout=timeout)
            finally:
                self._no_checkpoint = False
        except NotApplicableNow as e:
            # `*OPC?` unanswered with -200 in the queue: that -200 may be the write's own rejection, and `_no_reply` has already
            # drained it. Not shown as "it may only be slow": latched, as at the base commit, with the -200 named.
            detail = "; ".join(f"{x.code}: {x.message}" for x in e.errors) or "-200"
            self.dead = _OPC_ERROR.format(command=command, detail=detail, guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None
        except NoReply as e:  # still answering (else InstrumentUnresponsive), just not done
            self._confirm(command)
            raise ScopeError(f"{command!r} was sent but the scope did not report completion within "
                             f"{timeout:g} s (or the completion reply came late); it is still answering, "
                             "so it may only be slow: the setting may or may not have been applied, "
                             "read it back") from e

    def _require_cursors_on(self, command: str) -> None:
        """The cursor guard, automatic and unconditional (no flag, no environment switch): before a cursor value query is sent, read
        `:CURSor?` now, in this session, and refuse unless it answers ON. With cursors off a cursor value query gets no reply and an
        execution error (-200; X1?, X2?, XDELta?, IXDelta?, Y1?, 2026-12-09 15:08:20 to 15:08:34, the unit alive after each): it costs a
        timeout and leaves an error in the queue, it does not hang the unit (only `:CURSor:MITem?` does, and that is refused by name,
        before this guard; docs/protocol-notes.md). Not atomic: a person at the front panel can switch cursors off between
        this read and the query. Cursor value queries with cursors ON were answered in all five cursor modes (one unit, 2026-12-09 15:20),
        SOURce2? in TRACk and MEASure only."""
        # A real request-reply pair: no write can leave a reply queued (`_send` refuses every query), and `_guard()` has just refused
        # a Scope that is dead or out of step after an interrupt. Anything but a clean ON (silence, text that is not ON/OFF, a stale
        # or foreign reply) refuses, and nothing more is sent: NoReply goes up as it is, with the driver's usual liveness check only.
        self._guard()
        reply = self.query(":CURSor?")  # a safe query (answered with cursors off): it is not itself guarded
        if reply.strip().upper() != "ON":
            raise NotAllowed(f"the query was not sent: {command!r} is a cursor value query and `:CURSor?` just answered "
                             f"{reply.strip()[:40]!r}, not a clean ON. With cursors off such a query gets no reply and an execution error (-200) "
                             "and costs a timeout (observed five times, the unit alive each time), so it is not sent. Switch the "
                             "cursors on first (sds_cursors / cursor_config(enabled=True))")

    @staticmethod
    def _refuse_cursor_mitem(command: str) -> None:
        """`:CURSor:MITem` is never sent, query or set, in any cursor state: every send hung the unit, five of five (four single sends:
            cursors off three times, 2026-12-08 22:12, 2026-12-09 03:33 and 03:41, and cursors ON in `MANual,X` once, 2026-12-09 12:16;
            plus the 2026-12-07 sequence that included it, cursors off; docs/protocol-notes.md, "The hang"). Runs before the cursor guard
            so that not even `:CURSor?` goes out for it."""
        if is_cursor_mitem(command):
            raise NotAllowed(f"refused, nothing was sent: {command!r} addresses :CURSor:MITem, which hung this scope every time it was "
                             "sent (five of five: four single sends, three with cursors off and one with cursors ON, and the "
                             "2026-12-07 sequence) and is never sent, whatever the cursor state. It is the one command known to "
                             "hang this unit; it has no safe state")

    @staticmethod
    def _require_single_query(command: str) -> None:
        """Compound queries (`;`) are not supported through the driver: the firmware may answer each part as its own message, and the
        extra reply would sit unread for the next read (the cursor guard's `:CURSor?` among them) to take as its own. No driver caller
        sends one."""
        if ";" in command:
            raise NotAllowed(f"refused, nothing was sent: {command!r} contains ';': compound queries are not supported through the "
                             "driver (send one query at a time)")

    @_in_flight
    def query(self, command: str, *, timeout: float | None = None) -> str:
        self._guard()
        require_one_line(command)
        self._require_single_query(command)
        self._refuse_cursor_mitem(command)
        if is_cursor_value_query(command):
            self._require_cursors_on(command)
        if getattr(self.transport, "stream_suspect", False):
            self._realign()  # LAN only: put the stream in step before a plain query is sent into one that may hold a late reply
        try:
            return self.transport.query(command, timeout or self.timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None
        except NoReply as e:
            raise self._no_reply(command, e) from None
        except TransportError as e:  # a transfer that failed part way (not silence, not a write timeout): the rest of the reply may still come
            self._mark_out_of_step(e, f"failed mid-transfer ({type(e).__name__}: {e})")
            raise

    @_in_flight
    def _query_bytes(self, command: str, timeout: float) -> bytes:
        self._guard()
        require_one_line(command)
        self._require_single_query(command)
        self._refuse_cursor_mitem(command)
        if is_cursor_value_query(command):
            self._require_cursors_on(command)
        if getattr(self.transport, "stream_suspect", False):
            self._realign()
        try:
            return self.transport.query_bytes(command, timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None
        except NoReply as e:
            raise self._no_reply(command, e) from None
        except TransportError as e:
            self._mark_out_of_step(e, f"failed mid-transfer ({type(e).__name__}: {e})")
            raise

    @_in_flight
    def query_lf_result(self, command: str, *, timeout: float | None = None) -> str:
        """The serial-decode result query, the one query whose reply has line feeds inside it and no length header (`query` and `_query_bytes`
        cannot carry it over a socket: the transport refuses it there). It takes exactly the checks of `query` (dead or out of step, one
        printable line, no `;`, the cursor rules, the re-alignment of a suspect stream) and hands the transport this one query only: over USB
        the transport's `query`, over LAN its sentinel path (`SocketTransport.query_lf_result`: the sentinel is written there, not here, so no
        rule of `_send` / `query` is loosened). The text returned is the same for the same bytes on both transports. Over LAN the table of what
        was observed (`DECODE_RESULT_LAN`, the number format of the protocol, CAN signal CANH, a stopped acquisition) is enforced HERE, by reads made
        right before the query, so it cannot be bypassed by any caller or by `allow_unverified`. A result that does not end with its sentinel
        raises `DecodeResultIncomplete` and CLOSES the LAN connection (no re-alignment is attempted; the session is then a closed LAN session)."""
        self._guard()
        require_one_line(command)
        self._require_single_query(command)
        self._refuse_cursor_mitem(command)
        if not is_decode_result_query(command):
            raise NotAllowed(f"refused, nothing was sent: query_lf_result reads only the serial-decode result, not {command!r}")
        if self._late_replies_kept():
            # LAN: the table of what was observed (bus, protocol, number format, CAN signal, a stopped acquisition) is checked HERE, from the
            # unit, right before the result query, so that no caller (and no `allow_unverified`) reaches the sentinel path with a state the
            # 2026-12-11 run did not cover (`SurfaceMixin._lan_decode_gate`)
            try:
                self._lan_decode_gate(command)
            except NotAllowed as e:
                hint = usb_hint(self.selected_by)
                if not hint:
                    raise
                raise NotAllowed(f"{e}{hint}") from None
        if getattr(self.transport, "stream_suspect", False):
            self._realign()  # LAN only: put the stream in step before the query goes into one that may hold a late reply
        try:
            return self.transport.query_lf_result(command, timeout or self.timeout)
        except WriteTimeout:
            self.dead = _WRITE_HANG.format(what=repr(command), guidance=hang_guidance())
            raise InstrumentUnresponsive(self.dead) from None
        except NoReply as e:
            raise self._no_reply(command, e) from None
        except TransportError as e:
            self._mark_out_of_step(e, f"failed mid-transfer ({type(e).__name__}: {e})")
            raise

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
    def _realign(self) -> None:
        """The transport says a reply may be in its stream that nobody is waiting for (`stream_suspect`: a missed reply, an interrupted
        read, bytes that came unasked; only a transport that keeps late replies sets it, so never on USB). Before anything else is sent,
        the stream is put in step with the session's own `*ESE` sentinel (`_alive`): two different tokens, each written and read back,
        read until their replies come in a row, every reply ahead of them discarded (`_confirm_tokens`). That rests on two assumptions: the
        scope answers in order (observed in 15 of 15 trials behind a pending screenshot render and 10 of 10 for fast queries sent in a row
        without one; a slow command that is not a screenshot is assumed, not observed) and at most one stray reply is in the stream. Nothing is sent first and nothing is retried. Silence is the hang signature, exactly as
        for any liveness check (`_alive` latches).

        Where that cannot be done (the session has no `*ESE` route: an `*IDN?` reply has the same text every time, so an earlier
        `*IDN?` reply would pass for the sentinel's) the link is closed with a clear error instead of sending a query into a stream that
        may hold a late reply."""
        try:
            dead = self._alive("a reply that did not arrive in time")
        except ScopeError as e:
            # the replies could not be put in step (more strays than the driver reads, or a trickle): the link is closed, as without a route
            why = (f"the reply stream could not be put in step again ({e}). The LAN connection was closed and nothing more was sent; "
                   "open a new session")
            self.transport.abandon(why)
            raise TransportError(why) from e
        if dead:
            raise dead
        if getattr(self.transport, "stream_suspect", False):
            why = ("a reply was missed (or bytes arrived that no query asked for) and the session cannot show that its reply stream is in "
                   "step again: it has no `*ESE` token route to do it with (SDS2354XHD_SYNC=idn, or the route failed earlier), and the "
                   "`*IDN?` text is the same every time. Over a socket a late reply is kept, not lost. The LAN connection was closed and "
                   "nothing more was sent; open a new session")
            self.transport.abandon(why)
            raise TransportError(why)

    @_in_flight
    def _read_patient(self, timeout: float) -> bytes | None:
        """The one patient read of the self-calibration close-out (selfcal.py), here so that it is marked like every transport call."""
        return self.transport.read_patient(timeout)

    def _alive_after_miss(self, command: str, what: str | None = None, shown: str | None = None) -> InstrumentUnresponsive | None:
        """`_alive` after a reply to `command` was missed. The command is remembered while the check runs: if an interrupt stops the
        check before its verdict, the refusal and the note say that the scope had already stopped answering (it may be hung)."""
        self._missed_reply = shown or repr(command)
        # A stop already asked for ends the call here (flag mode only; a no-op elsewhere): nothing of the check is sent. The mark stays
        # set and the object is marked out of step (this path has no `_in_flight` frame to do it, e.g. a write's confirmation), so the
        # session record says "interrupted, reply outstanding". Without a pending stop the check runs exactly as before.
        try:
            _signals.checkpoint()
        except BaseException as e:
            self._mark_out_of_step(e)
            raise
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
    # never 0 or 1, and never equal to the original value, the previous token, or any value in `exclude` (the session sync passes the
    # value it just read from `*ESE?` and the tokens of the leftover record: a token equal to a value already in the register would
    # not prove that its own write arrived).

    def _token(self, exclude: tuple[int, ...] = ()) -> int:
        choices = [t for t in sorted({32 + sum(b for b in (1, 4, 8, 16) if i & b) for i in range(32)})
                   if t != self._last_token and t != self._ese_original and t not in exclude]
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
        is written then and `*ESE` may be left at the token. The original and the token are in the leftover record (written before
        the token went out, `_ese_record`), and the entry is removed only here, after the put-back was written: whatever stops it
        (an interrupt, a kill, a USB error), the next sync of ANY session that reads exactly that token puts the original back."""
        if self._ese_original is None:
            return False
        if self.out_of_step:
            return False
        try:
            self.transport.write(f"*ESE {self._ese_original}", self.timeout)
            self._leftover_update(lambda d: d.pop(_leftover.ESE, None))  # best effort: a stale entry is dropped by the next sync
            return True
        except SdsError as e:
            msg = f"could not put *ESE back to {self._ese_original}: {e}"
            (notes if notes is not None else self.sync_info.setdefault("notes", [])).append(msg)
            return False

    def _ese_record(self, original: int, token: int, keep: bool, what: str) -> None:
        """RECORD BEFORE SEND: the original `*ESE` and the token about to be written, in the leftover record.

        `keep`: an entry that is already there still applies (the register read one of its tokens, or it is this session's own):
        FIRST WRITER WINS for the original, and the earlier token stays in the entry (`also`) beside the new one, because until
        the new token has really been written the register still holds the earlier one. A second exchange cut off before its
        token went out therefore does not lose the original.

        The tier when the record is unreadable or cannot be written: the exchange GOES AHEAD (the `*ESE` sentinel is the stronger
        sync: its token is a reply nothing else can produce, and giving it up to protect the value of `*ESE` would trade the session's
        integrity for a cosmetic guarantee). What is lost is said in `sync_info` and in the status report (`ese_not_recorded`): if
        THIS exchange is cut off, `*ESE` stays at the token and no later session can put the original back."""
        now, mono = self._leftover_now(), self.monoclock()

        def change(d: dict) -> None:
            old = d.get(_leftover.ESE)
            new = _leftover.entry(now, mono, original=int(original), token=int(token))
            if keep and old is not None:
                new["original"] = old["original"]
                new["also"] = list(dict.fromkeys([old["token"], *(old.get("also") or [])]))[:8]
                new["at"], new["mono"], new["boot"] = old["at"], old.get("mono"), old.get("boot")
            d[_leftover.ESE] = new

        why = self._leftover_update(change)
        self._ese_unrecorded = None
        if why:
            self._ese_unrecorded = (f"the `*ESE` original ({original}) could not be recorded before the sentinel token was written "
                                    f"({what}): the exchange went ahead, but had it been cut off `*ESE` would have stayed at the token "
                                    f"with no record to put it back from. Reason: {why}")
            self.sync_info.setdefault("notes", []).append(self._ese_unrecorded)

    def _ese_recorded(self) -> dict | None:
        """The `*ESE` entry of the leftover record, or None (also when the record is absent or unreadable)."""
        status, data = _leftover.read(self._leftover_now())
        return data.get(_leftover.ESE) if status == _leftover.OK else None

    @_in_flight
    def _late_replies_kept(self) -> bool:
        """True over a transport that keeps a reply that arrived after its request timed out (LAN)."""
        try:
            return self.transport.keeps_late_replies is True
        except AttributeError:
            return False

    def _ese_off_why(self) -> str | None:
        """Why the `*ESE` route is off, or None. Per process on USB (a class attribute, as it always was); per session over LAN."""
        return self._ese_off if self._late_replies_kept() else Scope._ese_disabled

    def _disable_ese(self, why: str) -> None:
        if self._late_replies_kept():
            self._ese_off = why
            self.sync_info.setdefault("notes", []).append(f"*ESE sentinel disabled for this session: {why}")
            return
        Scope._ese_disabled = why
        self.sync_info.setdefault("notes", []).append(f"*ESE sentinel disabled for this process: {why}")

    def _stray_timeout(self) -> float:
        """How long one more read waits for the sentinel after a reply that was not it arrived. USB: the liveness timeout. Where late
        replies are kept (LAN) a reply that arrives is progress, not silence, so the next read gets the whole budget (liveness +
        health), exactly as the first one: a unit that is slow twice in a row does not lose its `*ESE` route. Bounded by the number of
        strays read (8 at most)."""
        return self.liveness_timeout + self.health_timeout if self._late_replies_kept() else self.liveness_timeout

    def _deadline(self, budget: float) -> float | None:
        """Over LAN: the time by which one wait for the sentinel must be over whatever arrives meanwhile, twice its budget from now (a
        reply that arrives is progress, but a unit that trickles strays does not keep a call alive for ever). None on USB (no cap)."""
        return time.monotonic() + 2 * budget if self._late_replies_kept() else None

    def _read_stray(self, budget: float, deadline: float | None) -> str:
        """One more read for the sentinel after a reply that was not it: until `deadline` (`_deadline`; USB: `budget` long)."""
        if deadline is None:
            return self._read_text(budget)
        out_of_step = ScopeError(f"replies are out of step with the commands (the sentinel did not come within {2 * budget:g} s while "
                                 "other replies kept arriving); reopen the scope")
        left = deadline - time.monotonic()
        if left <= 0:
            raise out_of_step
        try:
            return self._read_text(left)  # up to the cap: a reply that arrives is progress
        except NoReply:
            if left < budget:  # the cap ended the wait with less than a whole budget of silence: strays kept coming, not silence
                raise out_of_step from None
            raise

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
        interrupt, see `_put_ese_back`). The original and the token are written to the
        leftover record before the token goes out; if they cannot be, the exchange goes
        ahead all the same and `sync_info` and the status report say so. Any problem with
        it (rejection, an error-queue entry, a token that does not read back, an
        unexpected shape, silence) disables the method for the rest of the process (over LAN: for the rest of the session) and
        falls back to "idn": it NEVER declares the scope hung by itself.
        Method "idn": discard until quiet, then wait for the exact `*IDN?` text and
        drain the error queue. Only silence for the whole patient `*IDN?` check latches
        (InstrumentUnresponsive). Measured on hardware: `*ESE` works as described (token read back,
        original restored, no errors); `auto` therefore uses it.

        This is also the way back after an interrupt (`out_of_step`): the unread reply is discarded with the other strays, an `*ESE`
        left at a token (by this object, an earlier session or a killed process) is put back to the original in the leftover record
        if `*ESE?` still reads exactly the recorded token, and the mark is cleared ONLY IF the
        sync succeeds. A sync that fails (a transport error, a sentinel that fails with the fallback forbidden, a bad mode, a second
        interrupt) leaves the object marked."""
        _signals.checkpoint()  # a stop asked for during the open (lock wait, USB open) ends the call before the sync writes anything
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
            off = self._ese_off_why()
            if off and mode == "auto":
                # On USB the verdict is per PROCESS (a class attribute), so this session may be a later one than the one that reached it:
                # say that no `*ESE` exchange was made here, and what the earlier one found. Over LAN it is per session (a second
                # `sync()` of the same session lands here).
                self.sync_info["notes"].append(
                    f"*ESE sentinel not tried in this sync: it was disabled earlier in this "
                    f"{'session' if self._late_replies_kept() else 'process'} ({off}); this sync made no *ESE exchange")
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
        left = self._ese_recorded()
        if left is not None:  # this route never touches `*ESE`: reported, and left for a sync by the `*ESE` route
            self.sync_info["notes"].append(
                f"the leftover record says an earlier sentinel exchange may have left *ESE at the token {left['token']} (it was "
                f"{left['original']}); this sync used the *IDN? route, which does not read or write *ESE: the entry is kept")
        return "idn"

    @_in_flight
    def _sync_ese(self) -> bool:
        """The `*ESE` sentinel exchange at session start. True if it worked; False (with the
        reason in `sync_info["notes"]`, the method disabled and the original restored) if not.
        Never latches."""
        notes = self.sync_info["notes"]
        original = None
        suspect = bool(getattr(self.transport, "stream_suspect", False))  # LAN only: a reply may be in the stream that nobody waits for
        had_original = self._ese_original is not None
        if suspect and not had_original and self._late_replies_kept():
            # Fail closed (R51-1): the stream may hold a stray, and with no `*ESE` original of this session there is nothing to realign
            # with before the original is read; a stray read as the original would be written back as if it were the value found.
            self._disable_ese("the reply stream was suspect and this session has no *ESE original to realign with first")
            return False
        first_to = self._stray_timeout()  # over LAN the whole budget for the first reads, as for every later one
        if suspect and had_original:
            # LAN, a later sync of a session that missed a reply or was interrupted: a late reply could be read below as the `*ESE?`
            # ORIGINAL and written back. The token exchange of the session (two different tokens, `_confirm_tokens`) first reads every
            # reply ahead of it and discards it.
            if not self._alive_ese("the session sync after a missed reply"):
                return False
            if getattr(self.transport, "stream_suspect", False):
                # bytes arrived again right after the realignment: the stream is not shown to be in step, so the original is not read
                self._disable_ese("bytes arrived that no query asked for right after the realignment of the session sync")
                return False
        try:
            text = self.transport.query("*ESE?", first_to)
        except NoReply:
            self._disable_ese("*ESE? was not answered")
            return False
        original = self._nr1(text)
        if original is None:
            self._disable_ese(f"*ESE? answered {text.strip()[:30]!r}, which is not an NR1 value in 0..255")
            return False
        found = original
        left = self._ese_recorded()
        matched = left is not None and found in (left["token"], *(left.get("also") or []))
        if matched:
            # an earlier exchange (this object's, another session's, a killed process's) wrote this token and never put the original
            # back: the scope STILL READS A VALUE THE DRIVER LEFT, so the recorded original is the one to restore. (`also`: the token
            # of an exchange before that one, still in the register because the later exchange was cut off before it wrote its own.)
            original = left["original"]
            notes.append(f"*ESE read {found}, the token an interrupted sentinel exchange left behind (leftover record): the original "
                         f"{original} is put back")
        elif left is not None:
            # not a value the driver left (someone set it, the scope was power-cycled, or the entry belongs to ANOTHER instrument
            # on the same lock path: the entry carries no identity, which is not known yet at this point): taken as found
            notes.append(f"the leftover record held an *ESE original ({left['original']}) for the token {left['token']}, but *ESE reads "
                         f"{found}: not the value the driver left, so it is taken as found and the entry is dropped. (If another "
                         "instrument uses this lock path the entry may have been its: that instrument then keeps the token in *ESE.)")
        self._ese_original = original
        self.sync_info["ese_original"] = original
        # The note "restored as found" is a claim about the end of the exchange: over LAN after a missed reply it is only made when the
        # read-back below says so (R50-1); elsewhere it is the old text (the put-back is written, not read back).
        verify = suspect and self._late_replies_kept()
        look_back = left is None and original in {t for t in self._token_values()} and bool(original)
        if look_back and not verify:
            notes.append(f"*ESE was {original}, a value the sentinel could have left behind: restored as found")
        avoid = (found, *((left["token"], *(left.get("also") or ())) if left is not None else ()))
        token = self._token(exclude=avoid)
        # BEFORE the token is written. A matched entry is kept (its original, and its token beside the new one); a dropped one is
        # replaced. If the record cannot be written the exchange goes ahead all the same (see `_ese_record`).
        self._ese_record(original, token, keep=matched, what="the session sync")
        ok = False
        try:
            self.transport.write(f"*ESE {token}", self.timeout)
            try:
                deadline = self._deadline(first_to)
                got = self.transport.query("*ESE?", first_to)
                for _ in range(8):
                    if self._nr1(got) == token:
                        ok = True
                        break
                    got = self._read_stray(first_to, deadline)
            except NoReply:
                pass
            if ok and getattr(self.transport, "stream_suspect", False):
                self.transport.stream_suspect = False  # the token came back: everything ahead of it was read and discarded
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
        if verify:
            if ok:
                self._note_ese_read_back(original, look_back, notes)
            else:  # a reply may still be owed: the read-back would read it and call it the register's value
                notes.append(f"*ESE {original} was written back; it was not read back because the token exchange did not complete "
                             "and a reply may still be owed")
        if ok:
            # a rejected or half-accepted write would have queued an error: it counts as a failure too
            try:
                self._flush_quiet()
                stray = self._drain(self.liveness_timeout)
                if stray:
                    notes.append("error queue after the *ESE exchange: "
                                 + "; ".join(f"{e.code}: {e.message}" for e in stray))
                    # the queue is not read before the exchange, so an entry queued earlier (an unknown query of a killed process,
                    # stage 3 run 3a2) is found here too: the exchange itself is not shown to have failed
                    self._disable_ese("the error queue held entries after the *ESE exchange (it is not read before it, so they may "
                                      "have been queued earlier, by another process; the exchange itself is not shown to have failed)")
                    return False
            except (NoReply, SdsError, ValueError):
                self._disable_ese("the error queue could not be read after the *ESE exchange")
                return False
        return ok

    @_in_flight
    def _note_ese_read_back(self, original: int, look_back: bool, notes: list[str]) -> None:
        """LAN, a sync that began with a suspect stream: after the put-back, read `*ESE?` and say what it reads. "Restored as found" is
        written only when the read-back equals the value found (or recorded as the original); otherwise the note says what it reads."""
        try:
            text = self.transport.query("*ESE?", self._stray_timeout())
        except SdsError as e:
            notes.append(f"*ESE could not be read back after the put-back ({type(e).__name__}): the original {original} was written, "
                         "what it reads now is not known")
            return
        now = self._nr1(text)
        if now == original:
            notes.append(f"*ESE read back as {original} after the put-back: restored as found"
                         + (" (a value the sentinel could have left behind)" if look_back else ""))
        else:
            notes.append(f"*ESE was NOT restored: it reads {text.strip()[:30]!r} now, the value found was {original}; "
                         "set it back by hand if it matters")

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
        if self.sync_method == "ese" and self._ese_off_why() is None:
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
    def _wait_for(self, command: str, matches, once: bool = False) -> None:
        """Send `command` (a query) until a reply matching `matches` comes back. The first
        try waits `liveness_timeout`, then up to `health_timeout` more is spent in tries of at
        most 5 s each. The query is re-sent for every try because a reply whose request has
        timed out is lost, not queued (measured on the instrument): waiting longer on the
        same request cannot work. Replies that do not match are strays and are discarded.
        `once`: ONE try with the ordinary timeout, no retries (the last check of `_no_reply`)."""
        tries = [self.liveness_timeout]
        if not once:
            n = max(1, math.ceil(self.health_timeout / 5.0))
            tries += [self.health_timeout / n] * n
        if getattr(self.transport, "keeps_late_replies", False):
            # Over TCP a reply whose request timed out is NOT lost: it stays in the stream. Re-sending the sentinel would queue a second
            # reply behind the first, so it is sent ONCE and waited for the whole budget (the "lost" rule below is USB's).
            tries = [sum(tries)]
        # Each further read, after a reply that was not the sentinel's, waits as long as the first (LAN: a reply that arrives is progress,
        # the unit is answering, only slowly: R50-2); USB keeps the liveness timeout.
        stray_to = tries[0] if self._late_replies_kept() else self.liveness_timeout
        deadline = self._deadline(stray_to)  # LAN: the whole wait, strays included, ends at twice the budget (R51-5)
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
                text = self._read_stray(stray_to, deadline)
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
        anything else, with the method disabled (USB: for the process; LAN: for this session): the caller falls back to `*IDN?`."""
        token = self._token()
        if self._ese_original is None:  # the original is not known: no token is written, the `*IDN?` check decides
            return False
        # Two tokens only where a stray may be in the stream (the flag is set); a check on a clean stream (a health check) sends the one
        # token, the same commands as the USB sync.
        lan = self._late_replies_kept() and bool(getattr(self.transport, "stream_suspect", False))
        tokens = [token, self._token()] if lan else [token]
        if not lan:
            self._ese_record(self._ese_original, token, keep=True, what=f"the check after {what!r}")  # goes ahead if it cannot be recorded
        ok = False
        try:
            try:
                if lan:
                    # LAN: a stray reply equal to one token value would pass for it, so TWO different tokens are sent, each with its own
                    # `*ESE?`, and the stream counts as aligned only when their replies come in a row, in order (`_confirm_tokens`)
                    self._confirm_tokens(tokens, self._ese_original, True, f"the check after {what!r}")
                else:
                    self.transport.write(f"*ESE {token}", self.timeout)
                    self._wait_for("*ESE?", lambda t: self._nr1(t) == token)
                ok = True
                if getattr(self.transport, "stream_suspect", False):
                    self.transport.stream_suspect = False  # the token(s) came back: every reply ahead of them was read and discarded
            except (NoReply, ScopeError):
                self._disable_ese(f"the token {tokens[-1]} did not read back after {what!r}")
        except SdsError as e:
            self._disable_ese(f"{type(e).__name__}: {e}")
        except BaseException as e:
            if self._is_interrupt(e):
                self._mark_out_of_step(e)  # BEFORE the finally: no `*ESE <original>` is written after an interrupt
            raise
        finally:
            self._put_ese_back()
        return ok

    @_in_flight
    def _confirm_tokens(self, tokens: list[int], original: int, keep: bool, what: str) -> None:
        """LAN only. The realignment's command sequence, for tokens `[t1, t2]` (two different values):

            `*ESE t1`, `*ESE?`  read until a reply reads t1 (anything else ahead of it is a stray and is discarded);
            `*ESE t2`, `*ESE?`  read until a reply reads t2; whatever comes first is skipped (t1 again: a stray equal to t1 was taken
                                for the first reply and the real one is still to come; or any other stray).

        The stream is accepted as aligned only when a t2 reply follows the t1 reply. A single stray reply ahead of the tokens, whatever
        its value, cannot produce that: one stray equal to t1 is followed by the real t1, which is skipped before t2; one stray equal to
        t2 sits ahead of t1 and is skipped. This assumes the scope answers in order and that at most one stray is in the stream (observed
        for fast queries only); a stray that arrives BETWEEN the two replies with the value t2 would be accepted for it.
        The original and each token are in the leftover record before that token is written. Raises NoReply (silence) or ScopeError."""
        stray_to = self._stray_timeout()
        for i, tok in enumerate(tokens):
            self._ese_record(original, tok, keep=keep or i > 0, what=what)  # goes ahead if it cannot be recorded
            self.transport.write(f"*ESE {tok}", self.timeout)
            if i == 0:
                self._wait_for("*ESE?", lambda t, tok=tok: self._nr1(t) == tok)
                continue
            deadline = self._deadline(stray_to)
            got = self.transport.query("*ESE?", stray_to)
            for _ in range(8):
                if self._nr1(got) == tok:
                    break
                # the earlier token (the real reply behind a stray that was taken for it) or any other stray: skipped, not accepted
                got = self._read_stray(stray_to, deadline)
            else:
                raise ScopeError("replies are out of step with the commands (the second token is not among the replies); reopen the scope")

    def _alive_idn(self, what: str) -> InstrumentUnresponsive | None:
        try:
            self._wait_for("*IDN?", self._is_idn)
            return None
        except NoReply:
            return self._latch(what)

    def _final_check(self, command: str) -> InstrumentUnresponsive | None:
        """The last step of `_no_reply`: ONE `*IDN?` with the liveness timeout. No `*ESE` write, no retry, no patient exchange (a unit
        that has just stopped answering is sent exactly one more query). Strays before the identity reply are discarded as in
        `_wait_for`. Silence latches (the hang signature) and nothing more is sent."""
        self._missed_reply = repr(command)  # the reply that was missed: an interrupt before the verdict says the scope may be hung
        try:
            _signals.checkpoint()
        except BaseException as e:
            self._mark_out_of_step(e)
            raise
        try:
            self._wait_for("*IDN?", self._is_idn, once=True)
        except NoReply:
            self._missed_reply = None
            self.dead = _HANG_SIGNATURE.format(what=repr(command), step="the last liveness query, after the error queue was read",
                                               guidance=hang_guidance())
            return InstrumentUnresponsive(self.dead)
        except Exception:
            self._missed_reply = None
            raise
        self._missed_reply = None
        return None

    def _no_reply(self, command: str, e: NoReply) -> NoReply:
        """Explain a missed reply, with ONE follow-up exchange that must complete before anything is decided:
        (1) the liveness query (`_alive_after_miss`); (2) the error queue, read to its end (`0,"No error"`);
        (3) only if the queue held -200: ONE short `*IDN?` (`_final_check`, ordinary timeout, no `*ESE`, no retry), so a unit that
        answered the queue and then died is caught at the price of one more query. A queue that is not empty after the driver's
        read cap (32) is not read to its end: latched, as before.
        Silence on any step is the hang signature seen on this unit (`:CURSor:MITem?`, five of five): the object is latched and
        nothing more is sent. All three answered with -200 (and only -200) in the queue, read to its end: `NotApplicableNow`, a
        non-latching `NoReply`: what was observed is that the unit answered everything after the missed reply (docs/protocol-notes.md
        lists the queries and states). A completed follow-up without -200 (e.g. -113, an unknown header) is a plain `NoReply`, as before.
        No step is retried. The reply stream is in step afterwards: a reply whose request timed out is lost, not queued (measured),
        and the liveness query discards any stray before its own reply."""
        dead = self._alive_after_miss(command)
        if dead:
            return dead  # type: ignore[return-value]
        errors: list[ScpiError] = []
        complete = False
        try:
            self._drain(self.liveness_timeout, into=errors)
            # `_drain` also returns when it stopped at its cap: the queue is "read to its end" only if it ended before the cap
            complete = len(errors) < _DRAIN_CAP
        except NoReply:
            # it answered the liveness query but went quiet on the error queue: the hang signature, nothing more is sent
            self.dead = _HANG_SIGNATURE.format(what=repr(command), step="the error-queue read", guidance=hang_guidance())
            return InstrumentUnresponsive(self.dead)  # type: ignore[return-value]
        except (SdsError, ValueError):
            pass  # an unreadable queue (a reply out of step): not silence; judged below as incomplete
        codes = {x.code for x in errors}
        if -200 in codes and not complete:
            if len(errors) >= _DRAIN_CAP:
                detail = f"{len(errors)} entries read (the driver's cap), -200 among them, with the queue not read to its end"
                template = _PROBABLE_HANG_CAP
            else:
                detail = "-200 and a queue that could not be read"
                template = _PROBABLE_HANG_MIXED
            self.dead = template.format(what=repr(command), detail=detail, guidance=hang_guidance())
            return InstrumentUnresponsive(self.dead)  # type: ignore[return-value]
        if -200 in codes and codes != {-200}:
            detail = "; ".join(f"{x.code}: {x.message}" for x in errors)
            self.dead = _PROBABLE_HANG_MIXED.format(what=repr(command), detail=detail, guidance=hang_guidance())
            return InstrumentUnresponsive(self.dead)  # type: ignore[return-value]
        if codes == {-200}:
            dead = self._final_check(command)
            if dead:
                return dead  # type: ignore[return-value]
            return NotApplicableNow(_NOT_APPLICABLE.format(what=repr(command)), errors)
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

    def _drain(self, timeout: float, limit: int = _DRAIN_CAP, into: list[ScpiError] | None = None) -> list[ScpiError]:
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

    def drain_errors(self, limit: int = 32, *, after_write: bool = False) -> list[ScpiError]:
        """Pop the error queue until it reports 0 (`0,"No error"`). `after_write` (the confirmation of a write, internal) takes no
        stop checkpoint: a write and its error-queue check are one exchange, and a stop lands at the next one."""
        self._guard(checkpoint=not after_write)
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

    def verify_identity(self, serial: str | None = None) -> Identity:
        """Refuse to talk to anything that is not a Siglent SDS2354X HD in its own SCPI mode (Tektronix emulation, for one,
        changes the dialect), and, when `serial` is given, not that unit. The same rule on every transport."""
        ident = self.identify()
        if "siglent" not in ident.manufacturer.lower():
            raise ScopeError(f"not a Siglent in native mode: *IDN? says {ident.manufacturer!r}")
        if ident.model.replace(" ", "").upper() != "SDS2354XHD":
            raise IdentityMismatch(f"the instrument does not identify as a Siglent SDS2354X HD ({ident.model[:40]!r}): nothing "
                                   "more was sent")
        if serial and ident.serial != serial:
            raise IdentityMismatch("the serial number in the scope's *IDN? reply does not match the configured serial "
                                   "(SDS2354XHD_SERIAL or --serial): nothing more was sent")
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
        self._clear_stop()  # an explicit run-state act: a stop the driver had recorded as its own is no longer the reason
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
        wrote: list = []
        try:
            why = _leftover.update(change, self._leftover_now(), wrote=wrote)
        except Exception as e:  # noqa: BLE001  (an odd clock, a full disk, anything: the record is then simply not written)
            why = f"the leftover record could not be updated ({type(e).__name__}: {e})"
        if why is not None or wrote:  # a call that had nothing to change proves nothing: the last known problem stays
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
            # (an older entry is stale: the acquisition was running. The mode is a reply: cut to what the record takes.)
            d[_leftover.STOP] = _leftover.entry(now, mono, op=op, mode=mode[:32] if mode else None, idn=self._idn_sha())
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

    # ---- the `:WAV:` pointers and the `measure` leftovers in the record
    def _wav_mine(self, entry: dict | None) -> bool:
        """Is this pointer entry this instrument's (or of unknown identity)? Another instrument's entry (two scopes on one lock
        path) is never matched, replaced, updated or dropped by this one."""
        if entry is None:
            return False
        there, mine = entry.get("idn"), self._idn_sha()
        return not there or mine is None or there == mine

    def _wav_record(self, originals: dict[str, str], left: dict, keep: bool) -> str | None:
        """RECORD BEFORE SEND: the pointers as found (only values that passed `leftover.wav_value`) and what the driver is about to
        set them to. None if on disk; otherwise why not (the read then goes ahead with a warning: the tier for the pointers).
        `keep`: an entry of this instrument that still applies keeps ITS originals (first writer wins); only `left` is renewed, to
        this read's values alone. LIMIT: if this read is then cut off after only some of its pointer writes, the scope still holds
        values the earlier read left that are no longer in the entry (where the two reads set different values): the next read
        matches neither, drops the entry and takes the pointers as found, so the first originals are lost (as with any cut-off
        read before this record existed; nothing unsafe is written). They survive only once this read has written its last pointer.
        Another instrument's entry is never replaced: this read is then not recorded, and says so."""
        now, mono = self._leftover_now(), self.monoclock()
        refused: list[str] = []

        def change(d: dict) -> None:
            old = d.get(_leftover.WAV)
            if old is not None and not self._wav_mine(old):
                refused.append("the pointer entry of the leftover record belongs to another instrument on this lock path and is "
                               "not replaced")
                return
            new = _leftover.entry(now, mono, saved=dict(originals), left=left, idn=self._idn_sha())
            if keep and old is not None:
                new["saved"], new["at"], new["mono"], new["boot"] = dict(old["saved"]), old["at"], old.get("mono"), old.get("boot")
            d[_leftover.WAV] = new

        why = self._leftover_update(change)
        return why or (refused[0] if refused else None)

    def _wav_left(self, star: list[int] | None, poin: list[int] | None) -> None:
        """BEFORE a page's `:WAV:STAR` / `:WAV:POIN` write: the exact values the pointer can now read (the one it has and the one
        about to be written), so that the later match is against what the driver really set and not against a range. Best effort:
        if this cannot be written the entry simply stops matching and is dropped later (pointers taken as found)."""
        def change(d: dict) -> None:
            e = d.get(_leftover.WAV)
            if e is None or not self._wav_mine(e):
                return
            if star is not None:
                e["left"]["STAR"] = sorted(set(star))
            if poin is not None:
                e["left"]["POIN"] = sorted(set(poin))

        self._leftover_update(change)

    @staticmethod
    def _wav_still_ours(found: dict[str, str | None], entry: dict) -> bool | None:
        """Does the scope still read what the driver left? `found` holds the six replies as `leftover.wav_value` gave them back (None:
        the reply was not a valid pointer value). For each pointer the value found must be EITHER exactly what the driver set (the
        values it wrote are in the entry: source, width, interval, byte order, and for start and points the value before and after
        the last write) OR the recorded original (a read cut off before that pointer was written, or one that had already restored
        it). Anything else (a power cycle, another client, the front panel) is not the driver's leftover: False, and the recorded
        originals are NOT written. None: a reply could not be read as a pointer value, so nothing can be decided now (the entry is
        kept, and this read neither uses nor replaces it).

        KNOWN LIMIT: a later change by someone else to exactly a value the driver had set cannot be told from the leftover, and is
        then replaced by the recorded originals. The six queries read back what was set in every logged case on this unit;
        TODO-VERIFY a page-sized points value and a non-zero page start, and the forms after a power cycle (docs/protocol-notes.md)."""
        left, saved = entry["left"], entry["saved"]
        for key in _leftover.WAV_KEYS:
            got = found.get(key)
            if got is None:
                return None
            if key in saved and got == saved[key]:
                continue
            if key in ("STAR", "POIN"):
                if int(got) not in left[key]:
                    return False
            elif got != left["exact"].get(key):
                return False
        return True

    def _measure_record(self, names: list[str], src: str, source_was: str | None, enable: bool) -> tuple[str | None, bool]:
        """RECORD BEFORE SEND: what `measure` is about to attempt. An entry that is already there (an earlier measure that never
        confirmed its restore) is MERGED, never replaced: its items stay, and its source and enable (the originals) win. Returns
        (why it could not be recorded or None, whether an older entry was there)."""
        now, mono = self._leftover_now(), self.monoclock()
        seen = {"old": False}

        def change(d: dict) -> None:
            old = d.get(_leftover.MEASURE)
            seen["old"] = old is not None
            new = _leftover.entry(now, mono, items=list(names), source=src if source_was else None, source_was=source_was,
                                  enable=bool(enable), idn=self._idn_sha())
            if old is not None:
                new["at"], new["mono"], new["boot"] = old["at"], old.get("mono"), old.get("boot")  # first writer wins: its age
                new["items"] = list(dict.fromkeys(list(old["items"]) + list(names)))
                new["enable"] = bool(old["enable"] or enable)
                if old.get("source_was"):
                    new["source"], new["source_was"] = old.get("source"), old["source_was"]
            d[_leftover.MEASURE] = new

        return self._leftover_update(change), seen["old"]

    def _measure_done(self, names: list[str], had_old: bool) -> None:
        """After a restore that reported no problem (or with `leave_on`: the items stay on by the caller's choice). An entry that
        came from this call alone is removed. If an OLDER entry was merged in, only the items this call has just dealt with leave
        it: its source and its enable are the earlier call's leftovers, which this call did not repair."""
        def change(d: dict) -> None:
            e = d.get(_leftover.MEASURE)
            if e is None:
                return
            if not had_old:
                d.pop(_leftover.MEASURE)
                return
            e["items"] = [i for i in e["items"] if i not in names]
            if not e["items"] and not e.get("source_was") and not e["enable"]:
                d.pop(_leftover.MEASURE)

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
            end = END_REPLY_OUTSTANDING if self._missed_reply else "interrupted"
            self._leftover_update(lambda d: d.get(_leftover.SESSION, {}).__setitem__("end", end))

    def leftover_report(self, trigger_status: str | None = None) -> dict:
        """What earlier sessions (or this one) are known to have left changed, for `sds_status`, `sds_identify` and the CLI status.
        Report only: nothing is restarted or repaired from it. A stop entry is checked against the trigger status first (read here
        if it was not passed in) and dropped only when that status is positively a running one; `previous_session` is marked shown
        here and dropped when the next session opens. The `*ESE`, pointer and measure entries are shown as they are: the first two
        are acted on by the next sync and the next waveform read, the third is report only."""
        now, mono = self._leftover_now(), self.monoclock()
        status, data = _leftover.read(now)
        out: dict[str, Any] = {"record": status}
        if status == _leftover.ODD:
            out["note"] = (_leftover.odd_text() + ". Until it is cleared a waveform read or a history read of a RUNNING "
                           "acquisition is refused (the driver does not stop an acquisition it cannot record). To clear it: "
                           + _leftover.CLEAR_HOW + ".")
            if self._ese_unrecorded:
                out["ese_not_recorded"] = self._ese_unrecorded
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
        ese = data.get(_leftover.ESE)
        if self._ese_unrecorded:
            out["ese_not_recorded"] = self._ese_unrecorded
        if ese is not None:  # only when this session's sync did not use the `*ESE` route (it would have settled it)
            out["ese_left"] = {
                "token": ese["token"], "original": ese["original"], "age_s": round(_leftover.age(ese, now, mono), 1),
                "note": (f"an earlier sentinel exchange may have left `*ESE` at the token {ese['token']} (it was {ese['original']}). "
                         "The next session sync by the `*ESE` route puts the original back if `*ESE?` still reads exactly that "
                         "token, and drops this entry otherwise; this session synced by the `*IDN?` route, which does not touch "
                         "`*ESE`.")}
        wav = data.get(_leftover.WAV)
        if wav is not None:
            out["wav_pointers_left"] = {
                "originals": dict(wav["saved"]), "age_s": round(_leftover.age(wav, now, mono), 1),
                "note": ("a waveform read was cut off before it restored the `:WAV:` readout pointers. The next waveform read puts "
                         "the recorded originals back if the scope still reads what that read left, and drops this entry "
                         "otherwise (a power cycle, another client). Only clients that read `:WAV:DATA?` without setting the "
                         "pointers themselves are affected meanwhile.")}
        meas = data.get(_leftover.MEASURE)
        if meas is not None:
            out["measure_left"] = {
                "items": list(meas["items"]), "source": meas.get("source"), "source_was": meas.get("source_was"),
                "measurement_switched_on": meas["enable"], "age_s": round(_leftover.age(meas, now, mono), 1),
                "note": ("a measurement was cut off before it confirmed its restore. These simple-measurement items MAY be left on "
                         "the display" + (f", the simple-measurement source may be left at {meas.get('source')} (it was "
                                          f"{meas['source_was']})" if meas.get("source_was") else "")
                         + (", and measurement may be left switched ON (it was off)" if meas["enable"] else "")
                         + ". REPORT ONLY: items cannot be read back, so nothing is repaired from this. A measure call of the "
                         "same items switches them off again; this entry goes when such a call ends cleanly (items) or when it "
                         "is cleared. The driver cannot see the front panel or a scope power cycle.")}
        prev = data.get(_leftover.PREVIOUS)
        if prev is not None:
            shown = not prev.get("shown")
            n = int(prev.get("count") or 1)
            out["previous_session"] = {
                "ended": ("interrupted with a reply outstanding (the scope had not answered a command when the stop came; whether it is "
                          "still answering was not determined)" if prev.get("end") == END_REPLY_OUTSTANDING
                          else "interrupted (Ctrl-C, SIGINT or SIGTERM, or an exit in mid-session)" if prev.get("end")
                          else "not cleanly: killed or crashed (no end was recorded)"),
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
            for k in (_leftover.STOP, _leftover.PREVIOUS, _leftover.ESE, _leftover.WAV, _leftover.MEASURE):
                if k in data:
                    e = data[k]
                    gone[k] = {"age_s": round(_leftover.age(e, now, mono), 1),
                               **{name: e[key] for name, key in (
                                   ("operation", "op"), ("trigger_mode_then", "mode"), ("pid", "pid"), ("count", "count"),
                                   ("end", "end"), ("original", "original"), ("token", "token"), ("originals", "saved"),
                                   ("items", "items"), ("source", "source"), ("source_was", "source_was"),
                                   ("measurement_switched_on", "enable")) if e.get(key) is not None}}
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
    def _has_cause(exc: BaseException, kind: type) -> bool:
        """Is `exc`, or anything it was raised from, an instance of `kind`?"""
        seen = set()
        while exc is not None and id(exc) not in seen:
            if isinstance(exc, kind):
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
        ese = self._ese_recorded()
        if ese is not None:
            left = left + [f"`*ESE` may be left at the sync token {ese['token']} instead of {ese['original']} (recorded: the next sync "
                           "that reads that token puts it back)"]
        exc.add_note(f"interrupted during {what}: nothing more was sent to the scope (a command may have been in flight and its reply "
                     "unread). " + (self._hang_warning() + " " if self._missed_reply else "")
                     + "This Scope refuses further commands until sync(); a new session syncs first."
                     + (" Left as it was at that moment: " + "; ".join(left) + "." if left else ""))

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
            if not enabled:
                # A consistency rule, not a known hazard: `set_trigger` requires a source that is on, so this does not switch off the
                # channel that is the edge trigger source. (2026-12-09 12:40:49 the unit accepted it once, no error, nothing odd seen afterwards; its behaviour in
                # that case is not documented in docs/protocol-notes.md.) The edge source is only read under trigger type EDGE.
                if self.query(":TRIG:TYPE?").strip().upper() == "EDGE" and self.query(":TRIG:EDGE:SOUR?").strip().upper() == f"C{n}":
                    raise ScopeError(f"channel {n} is the edge trigger source: change the trigger source first "
                                     f"(sds_set_trigger source=...), then switch channel {n} off. Nothing was sent")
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
        sets the hold-off time AND this tool sends `:TRIG:EDGE:HOLD TIME` with it (the time does nothing while the mode is OFF), so the
        mode changes to TIME; 0 sends `:TRIG:EDGE:HOLD OFF`, which switches the mode back to OFF (verified live once, 2026-12-09
        12:54:06, one unit: read TIME before, OFF after, error queue empty, the unit kept triggering). Live (12:33:57): `holdoff=1e-6`
        then `8e-9` left the mode reading TIME where it had read OFF. The returned state carries
        `holdoff_mode_before` (read before the change, when the trigger type was already EDGE; else None), `holdoff_mode` (after) and
        a note when the mode changed."""
        cmds: list[str] = []
        edge_args = any(v is not None for v in (source, level, slope, coupling, holdoff))
        mode_before: str | None = None
        if edge_args:
            if self.query(":TRIG:TYPE?").strip().upper() != "EDGE":
                cmds.append(":TRIG:TYPE EDGE")
            elif holdoff is not None:
                mode_before = self.query(":TRIG:EDGE:HOLD?").strip()  # an edge field, read only under trigger type EDGE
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
        if mode is not None and choose(mode, TRIGGER_MODES, "trigger mode") in ("SINGle", "FTRIG"):
            # arming a single or forcing a trigger is an explicit run-state act (as `single()` and `force_trigger()`): a stop the
            # driver had recorded as its own is no longer the reason the acquisition is stopped. AUTO and NORMal change no run state.
            self._clear_stop()
        state = self.trigger()
        if holdoff is not None:
            state.holdoff_mode_before = mode_before
            if holdoff > 0:
                state.notes.append("this tool sends :TRIG:EDGE:HOLD TIME with the hold-off time, so the hold-off mode is TIME "
                                   f"(before: {mode_before if mode_before is not None else 'not read'}; now: {state.holdoff_mode}); "
                                   "holdoff=0 switches the mode back to OFF (observed twice, one unit, 2026-12-09)")
        return state

    # ---------------------------------------------------------- measurements
    def measure(self, source: str, items: list[str] | tuple[str, ...], enable: bool = False,
                leave_on: bool = False, check_acquisition: bool = True) -> dict:
        """Simple-mode measurements of `items` on `source`.

        With measurement switched off a value query is not a hang (`:MEAS:SIMP:VAL? PKPK` answered "The number of measurements is
        zero", one run, 2026-12-08) but it gives no value, so this confirms that the channel is on,
        that the simple measurement mode is selected and that measurement is
        enabled (`:MEAS?`; if it is off the call stops with an error unless `enable=True`, which switches it on for the read
        and off again: that flag is about not changing what the user sees, not about a hang), and it switches each item on (`:MEAS:SIMP:ITEM
        <item>,ON`). Items cannot be queried, so what was on before is unknown:
        afterwards the items are switched off again unless `leave_on` (an item the
        user already had on the screen is therefore switched off too); with `leave_on` everything this call switched on stays on, the
        measurement master switch too if this call switched it on (`measurement_left_on`; `items_switched_on` lists every item the
        call commanded on, whether or not it was on before: items cannot be read). The
        simple-measurement source is pointed at `source` and put back.
        After an ordinary error every restore step is still tried and what could
        not be put back is added to the error as a note. After an interrupt
        (Ctrl-C, SystemExit) NOTHING is sent, the restore included: a command may
        be half in flight. The items may then stay on the display, the source may
        stay at `source` and measurement may stay switched on; the interrupt
        carries a note listing them, and this object refuses further commands
        until `sync()`. What is attempted is written to the leftover record before
        it is sent, so a later session's status can list what may be left on
        (report only: items cannot be read back, nothing is repaired from it); if
        it cannot be recorded the measurement goes ahead and `notes` says so.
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
        record_notes: list[str] = []  # why the leftover entry could not be written (the tier: the measurement goes ahead)
        recorded, had_old = False, False
        touched = {"enable": False, "source": False, "items": []}  # set BEFORE each write goes out: what an interrupt may leave changed

        def left_behind() -> list[str]:
            left = [f"measurement item {n} may be left switched on (on the display; recorded for the status of a later session)"
                    for n in touched["items"]]
            if touched["source"]:
                left.append(f"the simple-measurement source may be left at {src} (it was {original})")
            if touched["enable"]:
                left.append("measurement may be left switched ON (it was off)")
            return left

        def restore(keep_enable: bool = False) -> list[str]:
            # Driven by `touched` (set BEFORE each write), not by what was confirmed: a switch-on that was reported rejected, or whose
            # confirmation failed, may have taken effect all the same. A source that was never written is not written back.
            # `keep_enable` (`leave_on`, once the items were reached): whatever this call switched on stays on, the measurement master
            # switch included, so the items are not left on a measurement that is off.
            try:
                return self._restore_measure(original if touched["source"] else src, src, touched["enable"] and not keep_enable,
                                             [] if leave_on else list(touched["items"]))
            except BaseException as e:
                if self._is_interrupt(e):  # it landed in the restore itself: the restore ends there
                    self._interrupted(e, "the restore after a measurement", left_behind())
                raise

        try:
            if not self._b(":MEAS?"):
                if not enable:
                    raise ScopeError("measurement is switched off, so there is no value to read (the unit answers 'The number of "
                                     "measurements is zero'). Pass enable=True to switch it on for the read (and off again)")
                touched["enable"] = True
                why, had_old = self._measure_record(names, src, None, True)  # BEFORE the first write that changes anything
                record_notes += [why] if why else []
                recorded = True
                self.write(":MEAS ON", mark=False)
            original = self.query(":MEAS:SIMP:SOUR?").strip()
        except Exception as e:
            if touched["enable"]:  # `:MEAS ON` went out (or may have): switch it off again, as after an error in the body
                problems = restore()
                if not problems:
                    self._measure_done(names, had_old)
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
            # RECORD BEFORE SEND (again, now that the source as found is known): items, source and enable about to be attempted
            why, older = self._measure_record(names, src, original if original.upper() != src else None, touched["enable"])
            had_old = had_old or (older and not recorded)
            if why and why not in record_notes:
                record_notes.append(why)
            if original.upper() != src:
                touched["source"] = True
                self.write(f":MEAS:SIMP:SOUR {src}", mark=False)
            for name in names:
                touched["items"].append(name)
                self.write(f":MEAS:SIMP:ITEM {name},ON", mark=False)
                switched.append(name)
            age = self._change_age()
            problem = self._state_problem()
            rq: dict | None = {} if touched["enable"] else None  # null-text re-queries only after OUR `:MEAS ON` (MEASURE_NULL_TEXT)
            if age is None or age >= MEASURE_LAG_WINDOW_S:
                values, raw, invalid = self._read_items(names, rq)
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
                values, raw, invalid = self._read_items(names, rq)
                stopped = self.trigger_status().strip().lower() in ("stop", "fstop")
                self.sleep(MEASURE_REREAD_S)
                v2, r2, inv2 = self._read_items(names, rq)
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
            if rq:  # at least one value reply was the null text right after our `:MEAS ON`
                # built from the FINAL values, never from the loop's own bookkeeping: an item that ended on `****` or other text has no number
                n_rq = rq.get("requeries", 0)
                no_number = [f"{n} ({raw.get(n, '').strip()[:40]!r})" for n in names if values.get(n) is None]
                head = (f"the first value query of {', '.join(rq.get('items', []))} after this call switched measurement on answered \"The number of "
                        f"measurements is zero\" (observed 2026-12-11 within a few milliseconds of `:MEAS ON`); {n_rq} re-quer{'y' if n_rq == 1 else 'ies'} "
                        f"followed over about {rq.get('waited_s', 0.0):g} s of waiting (every {MEASURE_NULL_POLL_S:g} s; one budget per call, at most "
                        f"{MEASURE_NULL_MAX_POLLS} rounds = {MEASURE_NULL_MAX_POLLS * MEASURE_NULL_POLL_S:g} s of sleeping, plus the replies), so the values of "
                        "different items may have been read up to that much apart")
                mnotes.append(head + (f"; NO NUMBER for: {', '.join(no_number)} (returned as read)" if no_number else "; every item has a number now"))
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
            problems = restore(leave_on)
            if problems:
                e.add_note("measurement restore incomplete: " + "; ".join(problems))
            else:
                self._measure_done(names, had_old)
            if leave_on and touched["enable"]:
                e.add_note("leave_on: measurement was switched on by this call and was left switched on")
            raise
        except BaseException as e:
            self._interrupted(e, "a measurement", left_behind())
            raise
        problems = restore(leave_on)
        if not problems:
            self._measure_done(names, had_old)  # with `leave_on` too: the items then stay on by the caller's choice
        for why in record_notes:
            mnotes.append(f"what this measurement switched could not be recorded before it was sent ({why}): had it been cut off, "
                          "a later session could not have been told what was left on")
        left_on = [n for n in switched if leave_on or any(f"item {n} " in x for x in problems)]
        meas_left_on = touched["enable"] and (leave_on or any(x.startswith("measurement left switched on") for x in problems))
        if invalid:
            mnotes.append("some items returned error text instead of a measurement: they are in `invalid` and their value is null "
                          "(measured: the scope answers this for a while after a range change)")
        return {"source": src, "values": values, "raw": raw, "invalid": invalid, "off_screen_or_stale": implausible,
                "settled": settled and not invalid, "acquiring": acquiring, "evidence": evidence, "notes": mnotes, "items_left_on": left_on, "restore_problems": problems, "partial_restore": bool(problems),
                "measurement_switched_on": touched["enable"], "measurement_left_on": meas_left_on,
                "items_switched_on": list(switched),
                **({"null_requeries": rq.get("requeries", 0), "null_waited_s": rq.get("waited_s", 0.0)} if rq else {})}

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

    def _read_items(self, names: list[str], requery: dict | None = None) -> tuple[dict, dict, dict]:
        """One value query per item. With `requery` (a dict, given only when THIS call switched measurement on), an item whose reply is the null
        text "The number of measurements is zero" is asked again every `MEASURE_NULL_POLL_S` seconds, at most `MEASURE_NULL_MAX_POLLS` times, and
        `requery` accumulates {"requeries": queries sent beyond the first round, "waited_s": the sleeps made, "still_null": items still null}.
        Nothing is slept when no reply is null."""
        values: dict[str, float | None] = {}
        raw: dict[str, str] = {}
        invalid: dict[str, str] = {}

        def ask(name: str) -> None:
            text = self.query(f":MEAS:SIMP:VAL? {name}")
            raw[name] = text
            values[name] = parse_float_or_none(text)
            invalid.pop(name, None)
            if values[name] is None and re.search(r"[A-Za-z]{3,}", text):
                invalid[name] = text.strip()  # measured: "The number of measurements is zero" and similar

        for name in names:
            ask(name)
        if requery is not None:
            pending = [n for n in names if raw[n].strip().lower() == MEASURE_NULL_TEXT]
            for n in pending:
                if n not in requery.setdefault("items", []):
                    requery["items"].append(n)
            while pending and requery.get("polls", 0) < MEASURE_NULL_MAX_POLLS:  # ONE budget for the whole call (both reads of the settle path)
                self.sleep(MEASURE_NULL_POLL_S)
                requery["polls"] = requery.get("polls", 0) + 1
                requery["waited_s"] = round(requery.get("waited_s", 0.0) + MEASURE_NULL_POLL_S, 3)
                for name in list(pending):
                    requery["requeries"] = requery.get("requeries", 0) + 1
                    ask(name)
                    if raw[name].strip().lower() != MEASURE_NULL_TEXT:
                        pending.remove(name)
            if pending or requery.get("requeries"):  # nothing is recorded when no reply was null
                requery["still_null"] = sorted(pending)  # as of the latest read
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
        """The value is only asked for while the DVM is on and its source channel is on. This is not a hang precaution (`:DVM:CURRent?`
        with the DVM off answered `0.00E+00` on 2026-12-08 and the stale last reading, `-2.76E-03`, on 2026-12-09 15:08:17, the unit
        alive both times): it makes the result honest, `value` is None instead of a meaningless zero or a stale reading."""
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
            self.sleep(DVM_SETTLE_S)  # measured: values settled 2.2-2.5 s after a change, stale at 0.25 s (probe log 15:16:47-15:17:02)
        out = self.dvm()
        if cmds:
            out["settled_after_s"] = DVM_SETTLE_S
        return out

    def counter(self) -> dict:
        """The value is only asked for while the counter is on and its source channel is on (not a hang precaution: `:COUNter:CURRent?`
        with the counter off answered `0.00E+00` on 2026-12-08 and the stale last reading, `4.40E+02`, on 2026-12-09 15:08:17, the unit
        alive both times; `value` is None instead).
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
            cmds.append(f":COUN:MODE {choose(mode, COUNTER_MODES, 'counter mode')}")  # FREQuency, PERiod, TOTalizer: all three were set
        was_on = self._b(":COUN?") if enabled else True  # only a counter this call switches ON is waited for
        if enabled is not None:
            cmds.append(f":COUN {onoff(enabled)}")
        for c in cmds:
            self.write(c)
        changed = (source is not None or mode is not None) and not (enabled and not was_on)
        if changed:
            # the reading lags a mode or source change by about 2 s (2026-12-09 15:16:09-15:16:11: a value read within 0.3 s answered the old or a stale number)
            self.sleep(COUNTER_SETTLE_S)
        out = self.counter()
        if changed:
            out["settled_after_s"] = COUNTER_SETTLE_S
        if enabled and not was_on:
            # measured live (2026-12-09, one unit), two switch-ons: 0.0 at once and 0.3 s later; 0.0 at once and 1000.0 (the real value) about 2.3 s later
            waited = 0.0
            while out.get("value") == 0.0 and waited < COUNTER_SETTLE_S:
                self.sleep(0.5)
                waited += 0.5
                out = self.counter()
            out["settled_after_s"] = waited
            if out.get("value") == 0.0:
                out["note"] = (f"the counter still reads 0.0 {waited:g} s after it was switched on: it may not have settled (it read 0.0 "
                               "for at least 0.3 s on a live signal before it showed the frequency), or there is no signal; read it again")
        return out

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

        The channel must be on (reading an off channel is not attempted: selecting an off channel as the waveform source
        switches it on, measured). Sequence: remember
        `:WAV:SOUR/WIDT/STAR/POIN/INT`, set source, width, interval 1 (and, for
        WORD, byte order LSB if the scope accepts it), `:WAV:STAR`/`:WAV:POIN`,
        then `:WAV:PRE?` (346-byte WAVEDESC) and `:WAV:DATA?` pieces of at most
        min(`:WAV:MAXP?`, max_chunk) points, advancing `:WAV:STAR` by the points
        actually received (firmware 1.2.x has been seen to ignore the page size,
        so the announced size is never trusted). The pointers are restored
        afterwards unless `restore=False`. `max_points` refuses before reading
        anything if the record is longer. With `stop_first` the acquisition is
        stopped first (left stopped): the guide advises reading a frozen frame.

        Run state: no waveform command is sent unless the unit reads stopped at that moment (a waveform
        fetch of a running acquisition left this unit unable to acquire until a power
        cycle, 4 of 4: docs/protocol-notes.md, "Dead acquisition"; one unit, one signal). Fail
        closed: only a status the driver knows (stopped: Stop, FStop; running: Auto, Trig'd,
        Ready, Arm, Roll) leads anywhere; an empty, garbled or uncatalogued reply is refused with
        nothing sent. Already stopped: read, left stopped. Running in AUTO or NORMal mode
        (any page count): the read stops it first and sets it running again afterwards (also
        when the stop itself is reported rejected: it may have taken effect); the status
        and trigger mode are read first and no `:WAV:` command, not even a pointer query,
        goes out before the stop. Any other running state (SINGle armed, forced, roll), or
        sequence mode ON while running (untested): refused before anything is sent. After
        the stop (and after the caller's own `stop_first` stop) `:TRIG:STAT?` must read
        Stop or FStop before the first `:WAV:` command, and it is read again before
        `:WAV:MAXP?`, the pointer settings, `:WAV:PRE?` and every `:WAV:DATA?` page; if it does
        not, `WaveformStopLost` is raised before that command and NOTHING more is sent (no
        pointer restore, no run). The restore after the fetch (the last page, or any error
        that reaches it) starts with one more status read: unless it reads stopped, neither
        the pointer restore nor the run is sent and the result or error says what was read.
        The window left is the exchanges between a status read
        and the command after it. After the driver's own run in AUTO the status is watched
        for up to 2 s and the result says whether the acquisition restarted (no retry, no
        second run). The stop is written to the
        leftover record BEFORE it is sent and removed after the confirmed run, so a
        later session can say that the driver left the acquisition stopped; if the
        record cannot be written or is unreadable the read is refused and nothing is
        stopped (pass `stop_first=True`, or clear the record). The six pointers as found
        are recorded there too, before the first `:WAV:` write: a later read restores
        to the RECORDED originals (not to what it finds) while the scope still reads
        what the cut-off read left, and says so in `notes`; if they cannot be recorded
        the read goes ahead with a warning. Every pointer value is validated before
        it is recorded and again before it is written (`leftover.wav_value`): a reply
        that is not a valid pointer value, and a source that is not C1..C4, is never
        written back (a note says which pointer is left as this read set it), and a
        restore the scope rejects is reported in `warnings`. What is NOT put back: after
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
        # asked BEFORE this read's own stop: that stop is a write like any other and would make every fetch of a running acquisition look
        # like one that follows a setting change
        needs_settle = self._recently_changed()
        if stop_first:
            self.stop()
        saved: dict[str, str] = {}
        warnings: list[str] = []
        notes: list[str] = []
        live_note: str | None = None  # the liveness verdict "NOT ACQUIRING", carried on any exception raised later
        acquiring: Any = "unknown"
        was_running = False
        stopped_by_us = False
        wav_keep = wav_undecided = wav_mine = False  # the pointer entry of the leftover record: kept / cannot be judged / written by this read
        byt_found: str | None = None  # the byte order the unit read at the start of this fetch (LAN only uses it), None: not read / unreadable
        byte_order = "LSB"  # the order the WORD data is decoded by: the driver's assumption on USB, the order read back over LAN

        def left_behind(stopped: bool = True) -> list[str]:
            """What an interrupt or an abandoned fetch may have left. `stopped=False`: the caller words the acquisition itself."""
            left = ["the acquisition may be left STOPPED (it was running and was stopped for the fetch: set it running again with "
                    "run; the stop is recorded, and the status of a later session says so)"] if stopped_by_us and stopped else []
            if saved:
                left.append("the :WAV: readout pointers (source, width, start, points, interval, byte order) may be left changed "
                            "(recorded: the next waveform read puts them back if the scope still reads what was left)")
            return left

        def restore_after_fetch(run_too: bool, problems: list[str]) -> str:
            """The pointers back, then (if the driver stopped the acquisition, and not after silence) `:TRIG:RUN`. Both are sent only if
            `:TRIG:STAT?` reads a known stopped status right now (the pointer restore is `:WAV:` too). Returns "ran" (the run was sent
            and confirmed), "left" (not run: the unit read stopped, or nothing was to be sent), "running" (the unit read a running
            status: NOTHING was sent), "unknown" (the status could not be read or is not known: NOTHING was sent), "withheld" (the
            pointer restore did not end with a stopped status read right before the run: no run was sent) or "unconfirmed" (the run
            was tried and its confirmation failed: whether the acquisition runs is not known)."""
            ran = False
            try:
                if (saved or (run_too and stopped_by_us)) and not self.dead:
                    try:
                        seen = self.trigger_status().strip()
                    except SdsError as e:
                        not_done = ([f"the :WAV: pointer restore ({', '.join(saved)} not put back)"] if saved else []) \
                            + (["the run"] if run_too and stopped_by_us else [])
                        problems.append(f"the status could not be read after the read ({e}): no pointer restore and no run were sent, "
                                        "and whether the acquisition is running is not known"
                                        + (f". NOT done: {'; '.join(not_done)}" if not_done else ""))
                        return "unknown"
                    kind = _status_class(seen)
                    if kind != "stopped":
                        problems.append(f"the unit read {seen[:30]!r} after the read ({'running' if kind == 'running' else 'not a status the driver knows'}; "
                                        "restarted during it?): no pointer restore and no run were sent"
                                        + ("; the :WAV: readout pointers are left as the read set them" if saved else ""))
                        return "running" if kind == "running" else "unknown"
                outcome = self._restore_waveform(saved, problems)
                notes.extend(self._restore_info)  # (what is worth a note, not a warning; a replaced `_restore_waveform` leaves it empty)
                self._restore_info = ()
                if outcome in ("confirmed", "rejected") and (wav_mine or wav_keep):
                    # confirmed: the pointers are as found again. REJECTED: the scope queued an error for the restore; an entry whose
                    # restore the scope refuses must not be tried again by every later read, so it goes too (said in the result).
                    self._leftover_update(lambda d: d.pop(_leftover.WAV, None) if self._wav_mine(d.get(_leftover.WAV)) else None)
                if outcome == "running":
                    # the read-back met a running status: nothing more goes out, and the unit is NOT said to be stopped
                    problems.append("the unit read a running status during the read-back of the waveform pointers (restarted during it?): "
                                    "no run was sent and nothing more; the acquisition is left as the unit has it"
                                    + ("; the pointers that were not read back are not known (see above)" if saved else ""))
                    return "running"
                if run_too and stopped_by_us and not self.dead and outcome == "unknown":
                    # a reply of the restore was missed, or its confirmation or read-back could not be completed: the last status read
                    # was not a stopped one right before the run (or none was read after the restore), so no run goes out
                    problems.append("the acquisition was stopped for the fetch and was NOT set running again: the pointer restore could not "
                                    "be completed or confirmed (see above), so the status was not read as stopped right before the run "
                                    "(R51-4). Whether the acquisition is running now is not known: look at the screen, set it running "
                                    "again with run if it should run")
                    return "withheld"
                elif run_too and stopped_by_us and not self.dead:
                    try:
                        self.run()  # put it back as it was found
                        ran = True
                    except CommandRejected as e:  # the unit answered with an error: the run did not take, it stays stopped
                        problems.append(f"the acquisition was stopped for the fetch and could not be set running again ({e})")
                    except SdsError as e:
                        problems.append(f"the acquisition was stopped for the fetch and could not be set running again ({e})")
                        return "unconfirmed"  # the run may have gone out: its confirmation read got no reply (or it was refused before sending)
            except BaseException as e:
                if self._is_interrupt(e):  # it landed in the restore itself: the restore ends there
                    self._interrupted(e, "the restore after a waveform fetch", left_behind())
                raise
            return "ran" if ran else "left"
        mode_then: str | None = None
        if not stop_first:
            # NOTHING waveform-related (no `:WAV:` command of any kind) is sent while the acquisition runs: a waveform fetch of a RUNNING
            # acquisition left this unit unable to acquire after the next stop and run (docs/protocol-notes.md, "Dead acquisition"), and
            # which `:WAV:` command does it is not known. So the state is read first, a running AUTO/NORMal acquisition is stopped
            # (and set running again at the end), and every other running state is refused here, before anything is stopped or sent.
            status_then, kind_then, mode_then, refusal = self._autostop_state()
            if refusal == "unknown":
                raise ScopeError(
                    f"refused, nothing was sent: `:TRIG:STAT?` answered {status_then[:30]!r}, which is not a status the driver knows "
                    f"(stopped: Stop, FStop; running: {', '.join(RUNNING_STATES)}), so it cannot be told whether the acquisition is "
                    "running. Nothing was stopped, read or run. Look at the screen; stop it (stop, or stop_first=true) and fetch again.")
            was_running = kind_then == "running"
            if refusal == "state":
                raise ScopeError(
                    f"refused, nothing was sent: the acquisition is running (status {status_then}, trigger mode {mode_then}) and this "
                    "is not a state the driver can stop and set running again as it was. A waveform fetch of a RUNNING acquisition has "
                    "left this unit unable to acquire until a power cycle, so none is made. Stop it first (stop, or stop_first=true), or "
                    "wait for the single acquisition to complete, then fetch.")
            if refusal == "sequence":
                raise ScopeError(
                    "refused, nothing was sent: sequence mode (`:ACQ:SEQ`) is ON and the acquisition is running. The driver has not "
                    "been tried on a running sequence capture (UNTESTED: a stop and run may restart it), and a waveform fetch of a "
                    "RUNNING acquisition has left this unit unable to acquire until a power cycle. Stop it first (stop, or "
                    "stop_first=true), then fetch.")
            if check_acquisition:
                lv = self._liveness_or_unknown()
                acquiring = lv["acquiring"]
                if acquiring is False:  # flagged, not refused: the record in memory can be read, but it is not live data
                    warnings.append(lv["note"])
                    live_note = lv["note"]
        if was_running:
            # recorded BEFORE the stop goes out (leftover.py): a later session can then say who stopped it. No record, no stop.
            self._record_stop("a waveform read", mode_then,
                              "pass stop_first=true (the acquisition is then stopped, and left stopped, on your instruction)")
        try:
            if was_running:
                stopped_by_us = True  # set BEFORE the stop goes out: an interrupt or a failure in the middle of it may have stopped it
                self.write(":TRIG:STOP")  # not stop(): that is the explicit stop, which forgets the record
            # The first `:WAV:` command goes out only if the unit READS stopped now (the driver's own stop, or the caller's, may not have
            # taken; or it was restarted since the status read above). Not stopped, or a status that is not known: abandoned here.
            self._require_stopped("the first :WAV: command", after_stop=was_running or stop_first)
            if restore:
                # `:WAV:BYT?` answers (measured on hardware), so byte order is restored too
                replies = {k: self.query(f":WAV:{k}?").strip() for k in _leftover.WAV_KEYS}
                # EVERY value is validated before it can be recorded or written back (`leftover.wav_value`): a stray or garbled reply
                # must never become a `:WAV:` set command, now or in any later session. One that fails is left alone: not restored by
                # this read, not recorded as an "original".
                found = {k: _leftover.wav_value(k, v) for k, v in replies.items()}
                saved = {k: v for k, v in found.items() if v is not None}
                byt_found = found.get("BYT")
                for k, v in found.items():
                    if v is None:
                        notes.append(f"`:WAV:{k}?` answered {replies[k][:30]!r}, which is not a value the driver may write "
                                     + ("(it only selects channels C1 to C4 as the source)" if k == "SOUR" else "(not a valid pointer value)")
                                     + f": that pointer is NOT written back after the read and is left as the read sets it")
                status, data = _leftover.read(self._leftover_now())
                recorded = data.get(_leftover.WAV) if status == _leftover.OK else None
                if recorded is not None and not self._wav_mine(recorded):
                    notes.append("the leftover record holds :WAV: pointer originals recorded for ANOTHER instrument on this lock path: "
                                 "they are left alone and say nothing about this one")
                elif recorded is not None:
                    ours = self._wav_still_ours(found, recorded)
                    if ours:
                        wav_keep = True
                        if any(found[k] != v for k, v in recorded["saved"].items()):
                            notes.append("an earlier waveform read was cut off before it restored the :WAV: readout pointers and the "
                                         "scope still reads what it left: they are restored to the values recorded then ("
                                         + ", ".join(f"{k} {v}" for k, v in recorded["saved"].items()) + "), not to what was found")
                        saved = dict(recorded["saved"])  # the originals (validated when read): the leftovers never become "as found"
                    elif ours is None:
                        wav_undecided = True
                        notes.append("the leftover record holds :WAV: pointer originals from an earlier read, but a pointer reply could "
                                     "not be read as a pointer value, so it cannot be told whether the scope still reads what that read "
                                     "left: the entry is kept untouched and this read does not use it")
                    else:
                        notes.append("the leftover record held :WAV: pointer originals from an earlier read, but the scope no longer "
                                     "reads what that read left (a power cycle, another client or the front panel): the pointers are "
                                     "taken as found and the entry is dropped")
                        self._leftover_update(lambda d: d.pop(_leftover.WAV, None))
                originals = dict(saved)  # for the record: the off-channel rule below is applied again at every restore
                prev = re.fullmatch(r"C([1-4])", saved.get("SOUR", ""))
                if prev and not self._channel_on(int(prev.group(1))):
                    # selecting a channel that is off as the source can switch it on (measured on hardware)
                    del saved["SOUR"]
                    notes.append(f"the waveform source is left at {src}: the previous source {prev.group(0)} is off and selecting an "
                                 "off channel would switch it on")
            if needs_settle and not self._settle_acquisition():
                raise ScopeError("the sample rate and point count do not agree with the memory depth and timebase yet (a setting "
                                 "was changed moments ago and the scope still reports the old values): not sizing the transfer "
                                 "from them; wait a few seconds and fetch again")
            total = parse_int(self.query(":ACQ:POIN?"))
            self._require_stopped(":WAV:MAXP?")  # the settle polls and the queries above can take seconds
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
            if restore and not wav_undecided:
                # RECORD BEFORE SEND: the originals and exactly what the driver is about to set, before the first `:WAV:` write. The
                # tier for the pointers: if it cannot be recorded the read goes ahead, with a warning.
                exact = {"SOUR": src, "WIDT": width, "INT": "1"}
                if width == "WORD":
                    exact["BYT"] = "LSB"
                why = self._wav_record(originals, {"exact": exact, "STAR": [start], "POIN": [chunk]}, keep=wav_keep)
                wav_mine = why is None
                if why:
                    warnings.append(f"the :WAV: readout pointers could not be recorded before they were changed ({why}): if this "
                                    "read is cut off they are left changed and a later read cannot put them back")
            self._require_stopped("the :WAV: pointer settings")
            self.write(f":WAV:SOUR {src}")
            self.write(f":WAV:WIDT {width}")
            self.write(":WAV:INT 1")
            if width == "WORD" and self._late_replies_kept():
                # LAN: the unit refused `:WAV:BYT LSB` with -200 while it already read LSB (docs/protocol-notes.md, "Waveform fetch over
                # LAN"), so the write is sent only when the order just read differs, and the data is decoded by the order read back
                if not restore:
                    self._require_stopped(":WAV:BYT?")
                    byt_found = _leftover.wav_value("BYT", self.query(":WAV:BYT?").strip())
                byte_order = self._lan_word_byte_order(byt_found, warnings)
            elif width == "WORD":
                try:
                    self.write(":WAV:BYT LSB")  # LSB is what `:WAV:BYT?` answered (measured); the setter was accepted
                except CommandRejected:
                    warnings.append("the scope does not accept :WAV:BYT; WORD byte order assumed LSB")
            self.write(f":WAV:STAR {start}")
            self.write(f":WAV:POIN {chunk}")
            self._require_stopped(":WAV:PRE?")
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
                    # (only reachable if it was re-armed, e.g. by the front panel, between the status read before `:WAV:PRE?` and the reply)
                    raise ScopeError(f"the acquisition was re-armed during the read and is waiting for a trigger (status {status}): "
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
            set_poin, set_star = chunk, start
            for _ in range(want + 2):  # each pass reads at least one point or raises
                if got >= want:
                    break
                n = min(chunk, want - got)
                # before this page's pointer writes and its `:WAV:DATA?` (the window left is the exchanges between this read and that one)
                self._require_stopped(f":WAV:DATA? (page {1 + (got // chunk if chunk else 0)})")
                if wav_mine and (got or n != set_poin):
                    # before this page's pointer writes: the entry learns the exact values the pointers can now read
                    self._wav_left([set_star, start + got] if got else None, [set_poin, n] if n != set_poin else None)
                if got:
                    self.write(f":WAV:STAR {start + got}")
                    set_star = start + got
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
            if width == "WORD" and byte_order == "MSB" and len(data) % 2 == 0:
                # TODO-VERIFY: that WORD data is sent MSB-first while `:WAV:BYT?` reads MSB (never observed: the unit was only ever read
                # as LSB; docs/protocol-notes.md, "Not yet verified on hardware")
                data[0::2], data[1::2] = bytes(data[1::2]), bytes(data[0::2])  # MSB first on the wire: `decode_samples` reads LSB first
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
            new = InstrumentUnresponsive(f"{e}. The scope's :WAV: pointers may have been left changed.")
            if live_note:
                new.add_note(live_note)
            raise new from None
        except WaveformStopLost as e:
            # the unit does not read stopped where a waveform command was about to go: NOTHING more is sent (no pointer restore, which
            # is `:WAV:` too, and no run: it is not known what state it is in or who restarted it)
            if live_note:
                e.add_note(live_note)
            left = left_behind(stopped=False)
            if stopped_by_us:  # worded from what was READ, not from what the driver did before
                left.insert(0, f"the unit reads {e.status!r} (running): this read does not leave it stopped, and no run was sent"
                            if e.kind == "running" else
                            f"the unit answered {e.status!r}, which is not a status the driver knows: whether it is running is not known")
            e.add_note("nothing was sent after this: no further :WAV: command (the pointer restore included) and no run"
                       + (". Left as it was at that moment: " + "; ".join(left) if left else ""))
            raise
        except Exception as e:
            # a missed reply, a transport error, or a ScopeError raised BECAUSE the error-queue read got no answer: no `:TRIG:RUN`
            try:
                run_too = not self._is_silence(e)
            except BaseException as e2:
                if self._is_interrupt(e2):  # it landed in the classification: nothing has been allowed yet
                    self._interrupted(e2, "a waveform fetch", left_behind())
                raise
            problems: list[str] = []
            if self._has_cause(e, NotApplicableNow):
                # a missed reply the unit then explained with -200: as at the base commit (where it latched) NOTHING more is sent, no
                # pointer restore and no run, whatever the error queue held
                after = "left"
                problems.append("a query got no reply and the scope logged -200: nothing was sent after it (no pointer restore, no run)"
                                + ("; the :WAV: readout pointers may be left as the read set them" if saved else ""))
            else:
                after = restore_after_fetch(run_too, problems)
            if stopped_by_us and not run_too and after == "left":
                # no run goes out after a missed reply: the caller is told what the driver did and where it probably left the unit
                problems.append("the driver had sent `:TRIG:STOP` for this read and no run was sent after the missed reply: the unit is "
                                "probably left stopped (look at the screen; set it running again with run if it should run)")
            if problems:  # the warnings list dies with the exception: say it on the exception
                e.add_note("after this error: " + "; ".join(problems))
            if live_note:  # the verdict lived in `warnings`, which die with the exception
                e.add_note(live_note)
            raise
        except BaseException as e:  # Ctrl-C and its kind: a command may be half in flight, so nothing at all is written after it
            self._interrupted(e, "a waveform fetch", left_behind())
            raise
        after = restore_after_fetch(True, warnings)
        if stopped_by_us:  # worded from what happened, after the run has been tried
            if after in ("running", "unknown"):
                notes.append("the acquisition was running and was stopped for the read; after the read " + (
                    "the unit read as running again (see the warnings)" if after == "running"
                    else "its status could not be read as a known one (see the warnings)")
                    + ": no run was sent (the warnings say what was sent of the pointer restore), and the acquisition is left as the unit has it")
            elif after == "withheld":
                notes.append("the acquisition was running and was stopped for the read; the pointer restore did not end with a status read "
                             "of Stop or FStop right before the run (see the warnings): no run was sent, and whether the acquisition "
                             "is running is not known: look at the screen")
            elif after == "unconfirmed":
                notes.append("the acquisition was running and was stopped for the read; a run was tried but not confirmed (see the "
                             "warnings): whether the acquisition runs is not known: look at the screen")
            elif after == "ran":
                notes.append("the acquisition was running: it was stopped for the read and set running again afterwards (a waveform "
                             "fetch of a running acquisition has left this unit unable to acquire until a power cycle)")
                if (mode_then or "").upper().startswith("AUTO"):
                    self._check_restarted(notes, warnings)
            else:
                notes.append("the acquisition was running and was stopped for the read; it was NOT set running again (see the warnings): "
                             "it is left STOPPED")
        return wf

    def _autostop_state(self) -> tuple[str, str | None, str | None, str | None]:
        """What is read before the driver stops an acquisition on its own initiative (waveform fetch, history read):
        (status, its `_status_class`, trigger mode if running, why not to go on). The last is None (stopped: read, no stop and no run;
        or running and stoppable: stop, read, run), "unknown" (a status the driver does not know: fail closed), "state" (running in a
        state a plain run would not bring back) or "sequence" (running with sequence mode on). The caller words the refusal."""
        status = self.trigger_status().strip()
        kind = _status_class(status)
        if kind is None:  # fail closed: only a status the driver knows leads to a stop, a read or a run
            return status, kind, None, "unknown"
        if kind != "running":
            return status, kind, None, None
        mode = self.query(":TRIG:MODE?").strip()
        # only AUTO and NORMal come back to the state they were in with a plain RUN; SINGle armed (Ready/Arm), forced and roll would not
        if not mode.upper().startswith(("AUTO", "NORM")) or status.lower() == "roll":
            return status, kind, mode, "state"
        if self._b(":ACQ:SEQ?"):  # a stop and a run in the middle of a sequence capture restarts it and cannot be shown to restore it
            return status, kind, mode, "sequence"
        return status, kind, mode, None

    def _require_stopped(self, before: str, *, after_stop: bool = False, raw: bool = False,
                         nothing: str = "Nothing waveform-related was sent") -> None:
        """Read `:TRIG:STAT?` and raise `WaveformStopLost` unless it positively reads Stop or FStop (anything else, an unknown word or an
        empty reply included, counts as not stopped). Called before every waveform command of a fetch: the status is asked here, not
        remembered. The residual window is the exchanges between this read and the command that follows (docs/safety.md)."""
        status = self.trigger_status().strip()
        kind = _status_class(status)
        if kind == "stopped":
            return
        what = f"reads {status!r}" if kind == "running" else f"answered {status[:30]!r}, which is not a status the driver knows"
        if raw:
            e = WaveformStopLost(
                f"refused, nothing was sent: {before} goes out only while the unit reads Stop or FStop, and it {what}. A waveform "
                "fetch of a RUNNING acquisition has left this unit unable to acquire until a power cycle, and which `:WAV:` command "
                "does it is not known. Stop the acquisition first (the stop tool or the Run/Stop key), then send it.")
        elif after_stop:
            e = WaveformStopLost(
                f"the stop did not take effect: after `:TRIG:STOP` the unit {what}. {nothing}, and no run was "
                "sent. Look at the screen; stop it (the Run/Stop key or stop) and try again.")
        else:
            e = WaveformStopLost(
                f"the acquisition no longer reads stopped before {before}: the unit {what} (restarted from the front panel or by another "
                "client?). The fetch is abandoned before that command: nothing more of `:WAV:` was sent and no run was sent. If a page "
                "was already read, do not stop and run it again before checking that it still acquires (a waveform fetch of a RUNNING "
                "acquisition has left this unit unable to acquire until a power cycle).")
        e.status, e.kind = status[:30], kind
        raise e

    def _check_restarted(self, notes: list[str], warnings: list[str]) -> None:
        """After the driver's own run in AUTO: watch `:TRIG:STAT?` for up to POST_RUN_CHECK_S for Auto or Trig'd (the first reading
        after a run is often Ready). No retry and no second run: it only reports."""
        waited, status = 0.0, ""
        try:
            while True:
                status = self.trigger_status().strip()
                if status.lower() in ("auto", "trig'd") or waited >= POST_RUN_CHECK_S:
                    break
                self.sleep(0.25)
                waited += 0.25
        except SdsError as e:
            warnings.append(f"the status after the run could not be read ({e}): whether the acquisition restarted is not known")
            return
        if status.lower() in ("auto", "trig'd"):
            notes[-1] += (f". After the run the status read {status!r}"
                          + (f" ({waited:.2g} s later)" if waited else "") + ": the acquisition restarted")  # (the note just written)
        elif status.lower() == "arm":
            warnings.append(f"the acquisition has not been seen to restart: {waited:.2g} s after the run the status still reads 'Arm'. "
                            "That is how the dead acquisition state looked on this unit at 200 us/div (no trace, the counter flat at 0, "
                            "cured only by a power cycle; docs/protocol-notes.md); at a slow timebase 'Arm' can simply mean that the next "
                            "acquisition is still filling (inferred, not observed). Look at the screen. Nothing more was sent: no retry "
                            "and no second run.")
        else:
            warnings.append(f"{waited:.2g} s after the run the status reads {status!r}, not Auto or Trig'd: whether the acquisition "
                            "restarted is not known. Nothing more was sent.")

    def _lan_word_byte_order(self, found: str | None, warnings: list[str]) -> str:
        """LAN, WORD width, at the start of a fetch: the byte order the data is decoded by. `found` is the order the unit read at the
        start (None: not readable). If it is LSB nothing is written (over LAN the unit answered `:WAV:BYT LSB` with -200 while it
        read LSB: docs/protocol-notes.md); otherwise `:WAV:BYT LSB` is written, the order is READ BACK, and what the unit reports
        is what the data is decoded by, never what was asked for. A reply that is not LSB or MSB ends the fetch before any data."""
        if found == "LSB":
            return "LSB"
        refused: CommandRejected | None = None
        try:
            self.write(":WAV:BYT LSB")
        except CommandRejected as e:
            refused = e
        self._require_stopped(":WAV:BYT?")
        reply = self.query(":WAV:BYT?").strip()
        reads = _leftover.wav_value("BYT", reply)
        if reads is None:
            raise ScopeError(f"`:WAV:BYT?` answered {reply[:30]!r} after `:WAV:BYT LSB`, which is neither LSB nor MSB: the byte order of "
                             "the data is not known, so none was read")
        before = f"it read {found} before" if found else "its byte order was not readable before"
        if refused is not None:
            warnings.append(f"the scope rejected ':WAV:BYT LSB' ({'; '.join(f'{e.code}: {e.message}' for e in refused.errors)}; {before}); "
                            f"it reports {reads} now: the data is decoded as {reads} (never verified on this unit)")
        elif reads != "LSB":
            warnings.append(f"the scope did not take ':WAV:BYT LSB' (no error; {before}); it reports {reads}: the data is decoded as {reads} "
                            "(never verified on this unit)")
        return reads

    def _wav_readback(self, keys: list[str]) -> tuple[dict[str, str | None], list[str], str, str]:
        """Read the pointers `keys` back, each only while the unit READS stopped right before it. Returns (what was read, normalised, None
        for a reply that is not a pointer value; the keys not read; why they were not; how it ended: "" complete, "running" the status
        read a running one, "unknown" a status that is not known, or a missed reply). A missed reply is reported here, not raised: the
        query's own follow-up has already checked that the unit answers, and no second check is made."""
        reads: dict[str, str | None] = {}
        for i, key in enumerate(keys):
            try:
                status = self.trigger_status().strip()
            except NoReply:
                return reads, keys[i:], "the status read before it got no reply, so no further :WAV: command was sent", "unknown"
            kind = _status_class(status)
            if kind != "stopped":
                return (reads, keys[i:], f"the status read before it was {status[:30]!r}, so no further :WAV: command was sent",
                        "running" if kind == "running" else "unknown")
            try:
                reads[key] = _leftover.wav_value(key, self.query(f":WAV:{key}?").strip())
            except NoReply:
                return reads, keys[i:], f"`:WAV:{key}?` got no reply", "unknown"
        return reads, [], "", ""

    # (not a dataclass field: no annotation) set by every `_restore_waveform` call: what is worth a NOTE (not a warning) about that restore
    _restore_info = ()

    def _restore_waveform(self, saved: dict[str, str], notes: list[str]) -> str:
        """Put the waveform pointers back. Skipped once the scope has stopped
        answering (they are then left changed, and the error says so). A restore
        whose confirmation read gets no reply is followed by the sync check, so a
        late reply cannot stay queued and answer the next query.

        Every value is validated AGAIN here, at the last moment before it is written
        (`leftover.wav_value`): one that fails is not sent, and a note says so.

        Over a transport that keeps late replies (LAN) the byte order is read first and `:WAV:BYT` is written only if it differs
        from the value to put back (the unit refused the write of the value it already read, 2026-12-10), and a write that was sent
        is read back. After a NON-EMPTY error queue, on either transport, the written pointers are read back (the queue does not say
        which write drew the error, and reading it after each write would add commands to the clean path): the pointers that do not
        read as written are named with what they read now, and a restore whose read-back says every pointer is as found is
        "confirmed" (said in `info`, not in `notes`).

        Returns "confirmed" (every write went out and the error queue read empty
        afterwards, or a read-back shows the pointers as found), "rejected" (the scope queued an error for the restore, or the
        byte order read back differs: said in `notes`), "unknown" (it could not be told, or a read-back was cut short by a status that
        is not a known stopped one or by a missed reply: judged BEFORE any pointer found wrong, so no run follows), "running" (the
        read-back met a running status: likewise no run), or "nothing" (nothing to restore)."""
        info: list[str] = []
        self._restore_info = info
        if not saved or self.dead:
            return "nothing"
        try:
            writes: dict[str, str] = {}
            for key, value in saved.items():
                safe = _leftover.wav_value(key, value)
                if safe is None:
                    notes.append(f"the waveform pointer {key} was NOT restored: {str(value)[:30]!r} is not a valid value for it")
                    continue
                writes[key] = safe
            if "BYT" in writes and self._late_replies_kept():
                try:
                    reading = self.query(":WAV:BYT?").strip()
                except NoReply:  # the query's own follow-up has checked the unit: no second check, and nothing of the restore was sent
                    notes.append("the pointer restore was NOT sent: `:WAV:BYT?` (read before it) got no reply, so none of the pointers was "
                                 "put back; they are left as the read set them: read them back")
                    return "unknown"
                if _leftover.wav_value("BYT", reading) == writes["BYT"]:
                    del writes["BYT"]  # it already reads what it would be set to: no write
            for key, safe in writes.items():
                self.write(f":WAV:{key} {safe}", check=False)
            errors = self._drain(self.liveness_timeout)
            confirm_byt = "BYT" in writes and self._late_replies_kept()  # LAN: a byte order write that WAS sent is read back (USB: as before)
            if not errors and not confirm_byt:
                return "confirmed"
            reads, unread, why, ended = self._wav_readback([k for k in writes if errors or (confirm_byt and k == "BYT")])
            wrong = [k for k in reads if reads[k] != writes[k]]
            parts = [f"{k} reads {reads[k]!r} now, was {writes[k]!r}" if reads[k] is not None
                     else f"{k} reads an unusable reply, was {writes[k]!r}" for k in wrong]
            if unread:
                parts.append(f"not read back: {', '.join(unread)} ({why})")
            codes = "; ".join(f"{e.code}: {e.message}" for e in errors)
            queued = f"the scope rejected the restore of the waveform pointers ({codes})" if errors else \
                "the scope queued no error, but the restore of the byte order pointer (BYT) did not take"
            if unread:
                # an unfinished read-back is judged FIRST: whatever it found, the status read last was not a stopped one (or a reply
                # was missed), so the caller sends no run. Nothing is said about pointers that were not read.
                notes.append(f"{queued if errors else 'the byte order pointer (BYT) was written'}; the read-back did not complete: "
                             + "; ".join(parts) + ". The pointers not read back are not known: read them back. It is not tried again")
                return "running" if ended == "running" else "unknown"
            if wrong:
                notes.append(f"{queued}. Read back, NOT put back: " + "; ".join(parts)
                             + ("; the others read as found" if len(reads) > len(wrong) else "")
                             + (". The error queue does not say which write drew the error" if errors else "")
                             + ". It is not tried again")
                return "rejected"
            if errors:
                info.append(f"the scope queued an error for the restore of the waveform pointers ({codes}); read back, every pointer "
                            "reads as found. The error queue does not say which write drew it")
            return "confirmed"
        except NoReply:
            dead = self._alive_after_miss("the waveform pointer restore", shown="the error-queue read (':SYST:ERR?') after the waveform pointer restore")
            notes.append("the waveform pointers may not all have been restored (no reply to the "
                         "confirmation read); read them back" + ("; the scope has stopped answering" if dead else ""))
        except (SdsError, ValueError) as e:
            notes.append(f"the waveform pointers may not all have been restored ({e})")
        return "unknown"

    # ------------------------------------------------------------ raw access
    def _gate(self, gate: str | None) -> None:
        """Automatic preconditions of a raw query. None of these is a manual step, and none prevents a hang (only `:CURSor:MITem?`
        hangs this unit, and it is refused by name): they keep a result honest. A feature that is off answers a stale or empty
        value (DVM and counter: zeros or the last reading; statistics `OFF`; decode an empty table), a field of another trigger
        type answers the stored edge value, which is not the trigger in force (observed under SLOPe, UART and INTerval, 2026-12-09
        15:08:16), and some queries get no reply and an execution error. The gate refuses, so that no such value is passed on."""
        if gate == "trig_edge" and self.query(":TRIG:TYPE?").strip().upper() != "EDGE":
            raise NotAllowed("edge-trigger settings are only queried while the trigger type is EDGE (under another type the unit "
                             "answers the stored edge values, which are not the trigger in force; read the type's own settings with "
                             "sds_trigger_config)")
        if gate == "trig_level":
            ttype = self.query(":TRIG:TYPE?").strip().upper()
            if ttype not in ("EDGE", "PULSE", "PULS"):
                raise NotAllowed(f":TRIGger:EDGE:LEVel? is only queried under trigger type EDGE or PULSe; the type is {ttype!r}, "
                                 "under which the unit answers the stored edge level (observed under SLOPe, UART and INTerval), "
                                 "which is not the trigger in force")
        if gate and gate.startswith("trigtype:"):
            want = gate.split(":", 1)[1].upper()
            if self.query(":TRIG:TYPE?").strip().upper() not in (want, want[:4]):
                raise NotAllowed(f"{want.lower()} trigger settings are only queried while that trigger type is selected "
                                 "(a field read while another type is selected is not the trigger in force)")
        if gate and gate.startswith("on:"):
            if not self._b(f":{gate.split(':', 1)[1]}?"):
                raise NotAllowed(f"{gate.split(':', 1)[1]} is off: its settings are only queried while it is on "
                                 "(with it off the unit answers a stale or empty value, which is not a setting in force)")
        # The reading itself: an OFF feature answered 0.00E+00 (2026-12-08) or its last reading (2026-12-09 15:08, DVM and counter);
        # a source channel that is OFF, whatever the feature state, was never tried.
        if gate == "dvm" and not self._source_on(self.query(":DVM:SOUR?")):
            raise NotAllowed("the DVM source channel is off: that combination was never tried, so the reading was not queried "
                             "(the value would be a stale or meaningless one)")
        if gate == "counter" and not self._source_on(self.query(":COUN:SOUR?")):
            raise NotAllowed("the counter source channel is off: that combination was never tried, so the reading was not queried "
                             "(the value would be a stale or meaningless one)")
        # (no cursor gate: the raw path has no cursor value query; `query` still reads `:CURSor?` before any, as defence in depth)

    def raw_query(self, command: str, timeout: float | None = None) -> str:
        """A query that passed the raw allow-list (safety.py), after any
        precondition (gate) has been confirmed on the scope."""
        mnemonics, is_query, gate = check_raw(command)
        if not is_query:
            raise ScopeError("raw_query needs a query (ending in '?'); use raw_write for commands")
        self._gate(gate)
        self._gate_waveform(mnemonics)
        return self.query(command.strip(), timeout=timeout)

    def _gate_waveform(self, mnemonics: list[str]) -> None:
        """Every `WAVeform:` command of the raw path (query or set, any spelling the deny matcher covers) is sent only while the unit
        reads Stop or FStop at that moment: automatic, no flag. A waveform fetch of a RUNNING acquisition has left this unit unable to
        acquire until a power cycle, and which `:WAV:` command does it is not known (docs/protocol-notes.md, "Dead acquisition")."""
        if header_matches("WAVeform", mnemonics, prefix=True, lenient=True):
            self._require_stopped("a raw :WAV: command", raw=True)

    def raw_write(self, command: str) -> None:
        """A command that passed the raw allow-list; the error queue is checked afterwards."""
        mnemonics, is_query, _ = check_raw(command)
        if is_query:
            raise ScopeError("raw_write needs a command, not a query; use raw_query")
        self._gate_waveform(mnemonics)
        head = command.strip().split(" ")[0].lstrip(":").upper().split(":")
        run_state = len(head) == 2 and head[0] in ("TRIG", "TRIGGER") and head[1] in ("RUN", "STOP")
        try:
            self.write(command.strip())
        except ScopeError:
            # as the typed stop(): a raw `:TRIG:STOP` that WENT OUT and only failed its error-queue check was still the caller's
            # choice. (A raw run is like run(): the entry goes only once the run is confirmed.)
            if run_state and head[1] == "STOP" and not self.dead and not self.out_of_step:
                self._clear_stop()
            raise
        if run_state:
            self._clear_stop()  # an explicit run or stop by the raw path is the caller's choice of run state too

    # --------------------------------------------- dedicated destructive ops
    @_in_flight
    def reset(self, confirm: bool = False) -> None:
        """`*RST`: factory defaults. Discards the user's setup."""
        if not confirm:
            raise NotConfirmed("*RST restores factory defaults and discards the current setup: pass confirm=True")
        self._guard()
        self._mark_changed()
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
        # The `*IDN?` below cannot take a late reply for its answer on LAN: the sentinel above went out once and was waited for in full
        # (`_wait_for`), its token read every reply ahead of it, and `query()` re-aligns again if bytes have come since (`_realign`).
        # The order of the commands stays the USB one on both transports.
        ident = self.identify()
        return {"alive": True, "model": ident.model, "errors": [e.to_dict() for e in self.drain_errors()],
                "sync": {**self.sync_info, "method": self.sync_method}}


@contextmanager
def connect(serial: str | None = None, lock_timeout: float = 10.0,
            timeout: float = DEFAULT_TIMEOUT_S, selfcal: str = "refuse", host: str | None = None,
            port: int = DEFAULT_LAN_PORT, mode: str | None = None) -> Iterator[Scope]:
    """Open the scope (over USB, or the raw SCPI socket on the LAN), check it is the wanted Siglent in native SCPI mode, and close
    it again, releasing the cross-process lock. `host` given: LAN to that host. Otherwise `mode` (`auto`, `usb`, `lan`; default
    `auto`): `auto` takes a scope on USB and only if none is there discovers one on the LAN (`open_transport`). Over
    the LAN the first thing sent is an `*IDN?` that must identify an SDS2354X HD (`SocketTransport`); everything after it (sync,
    guards, gates, refusals) is the same code as on USB. The close-out of a self-calibration is USB only.

    While a self-calibration is recorded in the shared state every session is refused, before the USB interface is opened and again
    once the lock is held. `selfcal="finish"` is the one exception (used to close the calibration out): it skips the session sync and
    the identity check, because those send commands and the scope may still be busy; the finishing step sends the one `*IDN?`."""
    mode = resolve_mode(mode, host)
    if selfcal == "finish" and host is None:
        if mode == "lan":
            raise ScopeError("the close-out of a self-calibration is USB only and the transport is lan. Nothing was opened or sent")
        mode = "usb"
    if host is not None and selfcal == "finish":
        # the LAN session opens with its own `*IDN?`, which must not precede the close-out's one `*IDN?` (selfcal.py: no second one)
        raise ScopeError("the close-out of a self-calibration is USB only: it was never tried over the LAN, and the LAN session's "
                         "first `*IDN?` would be a second one before the close-out's. Nothing was opened or sent")
    if selfcal == "refuse":
        _selfcal.gate()
    elif selfcal == "finish":
        _selfcal.precheck_finish(time.time(), _selfcal.monotonic())  # nothing to finish / too early: refuse before ANY USB access
    serial = serial or os.environ.get("SDS2354XHD_SERIAL") or None
    # the self-calibration gate runs under the lock and BEFORE the LAN socket's first `*IDN?` (USB sends nothing between the lock and it)
    gate = _selfcal.gate if selfcal == "refuse" else None
    if host is not None:
        transport = open_transport(serial, lock_timeout=lock_timeout, timeout=timeout, host=host, port=port, after_lock=gate)
    else:
        extra = {} if port == DEFAULT_LAN_PORT else {"port": port}  # for the default announced name only; over USB it draws a warning
        if mode == "usb":
            transport = open_transport(serial, lock_timeout=lock_timeout, timeout=timeout, mode=mode, **extra)
        else:
            transport = open_transport(serial, lock_timeout=lock_timeout, timeout=timeout, after_lock=gate, mode=mode, **extra)
    chosen_by = take_selection()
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
        scope.selected_by = chosen_by
        scope.session_opened()  # the marker of an open session, BEFORE the first command (leftover.py)
        if selfcal != "finish":
            try:
                scope.sync()
                scope.verify_identity(serial)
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

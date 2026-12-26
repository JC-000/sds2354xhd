"""MCP server for the Siglent SDS2354X HD (stdio transport).

The scope is opened per tool call and released afterwards, so the CLI and the
front panel keep working between calls. A process-level lock serialises tool
calls; the cross-process flock in the transport serialises processes. Blocking
instrument I/O runs in a worker thread so the event loop stays free.
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Literal

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.types import Image
from mcp.types import ToolAnnotations
from pydantic import Field

from .errors import hang_guidance, with_notes, InstrumentUnresponsive, LanSilent, NoReply, SdsError, TransportError, WriteTimeout
from .files import CSV_MAX_POINTS, check_waveform_output, resolve_output, save_png, save_waveform
from .groups import describe
from . import selfcal as selfcal_mod
from . import signals
from .scope import Scope, connect
from .surface import DECODE_FORMATS, DECODE_PROTOCOLS, TRIGGER_TYPES

RAW_REPLY_LIMIT = 8000

mcp = MCPServer(
    "sds2354xhd",
    instructions=(
        "Controls one Siglent SDS2354X HD oscilloscope (4 analog channels, 350 MHz) over USB or its LAN socket, chosen anew for every tool "
        "call: by default USB if the scope is there, else the scope is discovered on the network (SDS2354XHD_HOST names it instead; "
        "SDS2354XHD_TRANSPORT=usb or lan limits the choice). sds_identify reports the transport and how it was chosen. The tools and guards are "
        "the same either way, except that self-calibration and some decode results are refused over the LAN; the LAN socket serves one client at a time. "
        "Which options are installed (for example a waveform generator) is reported by sds_identify "
        "under options: do not assume any. Call sds_status first and read what is set before changing "
        "anything: every setting you change alters what the person at the bench sees, so leave the "
        "instrument as you found it unless they ask otherwise. "
        "Input safety: the 50 ohm input setting is limited to about 5 Vrms. Never select 50 ohm "
        "(sds_set_channel impedance) unless the user has confirmed what is connected, and only "
        "then pass confirm_50_ohm_source=true. The 1 Mohm input is rated 400 Vpk; the probe "
        "ratio (probe) must match the probe in use or every voltage will be wrong. "
        "Reading data: sds_screenshot shows the screen (and can save the PNG); sds_measure reads "
        "scope measurements; sds_waveform saves the full record to a file and returns summary "
        "statistics and an optional small preview, never the samples themselves: analyse the "
        "saved file if you need more. Files are only written inside the data directory and never "
        "replace existing ones. For a stable record stop the acquisition first (sds_control stop) or "
        "use single and sds_trigger_status with wait_seconds; a running scope can change between chunks. "
        "ONE command hangs this firmware's whole SCPI processor: :CURSor:MITem? (five of five sends, "
        "cursors off and on); no tool ever sends it. Queries for a feature that is off, or a mode that has "
        "no such field, do not hang it: they answer a stale or empty value (a tool then reports the feature "
        "as off), or get no reply and an execution error (-200) with the unit answering afterwards: cursor "
        "values with cursors off, history time with history off, an invert query under most math operations. The driver reads "
        ":CURSor? itself before every cursor value query a tool sends and refuses unless cursors are on "
        "(that avoids a three-second timeout and an error in the queue), so there is nothing for you to "
        "confirm; sds_raw_query carries no cursor value query at all. A tool that reports a query that "
        "got no reply while the unit logged -200 and then answered everything after it (a tool error that says "
        "so) is what was OBSERVED, not a diagnosis: on this unit it has been seen when the query does not exist "
        "in the current state (a feature that is off, a mode or operation without the field) and once on a "
        "unit that was still starting up; it is not the hang signature (there the follow-up is silent too). "
        "If the unit was just powered on, wait and try again. The session is usable; tell the user what was "
        "asked and what happened, and decide from that whether to go on. sds_raw_query only "
        "allows a short list of queries seen answered. If a tool reports that the scope "
        "is not answering at all (silence on the follow-up checks too), stop: do not retry or try other "
        "commands, tell the user. The hang is total (display frozen, front panel dead, a USB unplug "
        "does not help) and only a forced power-off recovered it; a second state, USB writes timing out "
        "with a responsive front panel, has also been seen (the tool message explains how to tell them apart); use "
        "sds_health_check afterwards. This firmware also ignores queries it "
        "does not recognise and each one costs a multi-second timeout. sds_autoset, sds_reset and "
        "sds_recall_default replace the user's setup and need confirm=true: ask first (sds_recall_setup is refused as "
        "unverified today, whatever is confirmed). Tool results "
        "include read-back values; if they differ from what you asked for, the scope clipped or "
        "ignored the request. Tools only send settings that were verified on this unit; others answer "
        "\"unverified on this firmware\" and send nothing."
    ),
)

_lock = threading.Lock()


def _precheck(check: Callable[..., Any], *args: Any) -> None:
    """A file check made before the scope is opened: the driver's error becomes the ToolError the client sees."""
    try:
        check(*args)
    except SdsError as e:
        raise ToolError(str(e)) from None

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
SAFE_CHANGE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
ACTION = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
# creates new files in the data directory (never replaces one), so it is not read-only
FILE_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)

# Set once a tool call found the scope's SCPI processor silent (or USB transfers to it
# keep failing); every later call fails fast (no more timeouts, no more commands sent)
# until sds_health_check passes. Per process: the CLI and other server instances do not
# see it. Always read and written while holding _lock.
_unresponsive: str | None = None
_transport_failures = 0
TRANSPORT_FAILURES_TO_LATCH = 2


@contextmanager
def session(wait_s: float = 20, allow_latched: bool = False, selfcal: str = "refuse"):
    """Open the scope for one tool call. Every error the driver raises on
    purpose becomes a ToolError, the only exception whose message the SDK
    passes to the client. A scope found unresponsive, or USB transfers that keep
    failing, are latched: later calls fail at once until sds_health_check passes."""
    global _unresponsive, _transport_failures
    _refuse_if_stopping()
    if not _lock.acquire(timeout=wait_s):
        raise ToolError("the scope is busy with another tool call; try again")
    try:
        _refuse_if_stopping()  # a stop asked for while this call waited for the lock
        if _unresponsive and not allow_latched:
            raise ToolError(f"{_unresponsive} (latched: no further commands are sent until the scope answers "
                            "again and sds_health_check passes)")
        opened = None
        try:
            with connect(lock_timeout=max(10.0, wait_s), selfcal=selfcal, **_lan_options()) as scope:
                opened = scope
                signals.checkpoint()  # a stop asked for during the open and the sync: abandon the call before it starts
                yield scope
            _transport_failures = 0
        except ToolError:
            raise
        except signals.StopRequested as e:
            # SIGINT/SIGTERM, raised by `signals.checkpoint()` between two exchanges: the connect() above has already closed the
            # session (the leftover record says "interrupted", nothing was sent after the interrupt). The call is answered with an
            # error; the exit thread (`_exit_after_idle`) ends the process once the lock is free.
            outstanding = ""
            if opened is not None and opened._missed_reply:
                outstanding = (f" The scope had not answered {opened._missed_reply} when the stop came, and whether it still answers "
                               "was not checked: look at its screen before using it again.")
            text = with_notes(e)
            # A stop inside sds_self_cal_finish carries its own advice (the calibration gate refuses sds_status while a record is
            # left, so that pointer is left out; where the record was already removed the note says sds_status works).
            pointer = ("" if "sds_self_cal_finish" in text else
                       "; read back what the call may have left changed (sds_status shows `leftover`)")
            raise ToolError(f"{text}: the call was abandoned between two exchanges with the scope and nothing more was sent "
                            f"to it{pointer}." + outstanding) from None
        except SdsError as e:
            if isinstance(e, InstrumentUnresponsive) or (opened is not None and opened.dead):
                _unresponsive = str(e)
            elif isinstance(e, LanSilent):
                # the first exchange of a LAN session got no reply: latched as a hang is (USB latches silence at session start), so that
                # the next tool call does not send another `*IDN?` to a port that may be held by another client or a unit that is not
                # answering. `sds_health_check` is the deliberate way to look again.
                _unresponsive = f"{e} Run sds_health_check when the other client is gone or the unit has been recovered."
            elif isinstance(e, WriteTimeout):
                # also inside connect() (the session sync): the scope stopped accepting USB writes, the second
                # hang class. The first one may be a hiccup; the second in a row is called a hang.
                _transport_failures += 1
                if _transport_failures >= TRANSPORT_FAILURES_TO_LATCH:
                    _unresponsive = (f"the scope is not accepting commands: USB writes keep timing out ({e}). "
                                     + hang_guidance())
            elif opened is not None and isinstance(e, TransportError) and not isinstance(e, NoReply):
                _transport_failures += 1
                if _transport_failures >= TRANSPORT_FAILURES_TO_LATCH:
                    link = "LAN" if opened.transport.name == "lan" else "USB"  # (`.transport.name` is the one read allowed outside Scope)
                    _unresponsive = (f"{link} transfers to the scope keep failing ({e}); treat it as not "
                                     "answering. " + hang_guidance())
            raise ToolError(with_notes(e)) from e  # the notes say what a failed restore left changed
        except ValueError as e:
            raise ToolError(with_notes(e)) from e
    finally:
        _lock.release()


def _lan_options() -> dict[str, Any]:
    """The connection settings from the environment, read for every call: `SDS2354XHD_TRANSPORT` (auto, usb, lan) and
    `SDS2354XHD_HOST` (with `SDS2354XHD_PORT`, default 5025; a host is LAN to that host, nothing else). Unset: no option is passed
    and `connect` chooses (auto)."""
    mode = (os.environ.get("SDS2354XHD_TRANSPORT") or "").strip().lower()
    options: dict[str, Any] = {"mode": mode} if mode else {}
    host = (os.environ.get("SDS2354XHD_HOST") or "").strip()
    if not host:
        return options
    port_text = (os.environ.get("SDS2354XHD_PORT") or "").strip()
    try:
        port = int(port_text) if port_text else 5025
    except ValueError:
        raise ToolError("SDS2354XHD_PORT must be a number from 1 to 65535") from None
    return {**options, "host": host, "port": port}


def _refuse_if_stopping() -> None:
    sig = signals.requested()
    if sig is not None:
        raise ToolError(f"the server is stopping ({signals.signal_name(sig)} was received): nothing was sent to the scope")


REPLY_GRACE_S = 0.3  # after the scope is released on a stop: time for the reply of the call that just ended to leave the process


def _exit_after_idle(signum: int) -> None:
    """The stop thread (started by the signal handler, which only starts it). Waits until no tool call holds the scope, i.e. the
    call in flight has ended at its next checkpoint between exchanges and its session is closed (record written, USB released,
    lock released), then ends the process without waiting for the stdin reader, which cannot be interrupted. The tool lock is kept
    on purpose: no new call can open a session. A second signal in the meantime is ignored (signals.py)."""
    if not _lock.acquire(blocking=False):
        _lock.acquire()
    time.sleep(REPLY_GRACE_S)  # always: a call that has only just ended may still be writing its reply (best effort)
    signals.exit_now(signum)


def _blocking(fn: Callable[[Scope], Any]) -> Any:
    with session() as scope:
        return fn(scope)


async def _run(fn: Callable[[Scope], Any]) -> Any:
    return await anyio.to_thread.run_sync(_blocking, fn)


# ------------------------------------------------------------------ identity
@mcp.tool(annotations=READ_ONLY)
async def sds_identify() -> dict[str, Any]:
    """Identify the scope: manufacturer, model, serial, firmware, installed
    options (the raw `*OPT?` slots and the non-zero ones), the transport in use (`transport`, and `selected_by`: `explicit host`,
    `auto: usb`, `auto: lan via mDNS`, `auto: lan via default name`, `explicit usb` or `explicit lan: via ...`), and `panel`: the remote lock and the
    touch setting (when the remote lock is ON the front panel and touch screen are locked; see sds_release_panel). Also
    `leftover`: what earlier sessions are known to have left changed (see sds_status)."""
    def act(s: Scope):
        return {**s.identify().to_dict(), "options": s.options(), "transport": s.transport.name, "selected_by": s.selected_by,
                "sync": {**s.sync_info, "method": s.sync_method}, "panel": s.remote_state(), "leftover": s.leftover_report()}
    return await _run(act)


@mcp.tool(annotations=READ_ONLY)
async def sds_health_check() -> dict[str, Any]:
    """Check that the scope's SCPI processor answers (`*IDN?` and the error queue).
    Use it after the owner has recovered a scope that stopped answering (see the message the failing tool gave): when
    it passes, the latch that made every other tool refuse is cleared (the latch
    is per process). A busy scope is given 20 seconds before it is called hung. Also reports
    `link` (the transport and how it was chosen, see sds_identify)."""
    def _check():
        global _unresponsive, _transport_failures
        with session(allow_latched=True) as scope:
            out = scope.health()
            out["link"] = {"transport": scope.transport.name, "selected_by": scope.selected_by}
            _unresponsive = None  # cleared while the lock is held
            _transport_failures = 0
            return out

    return await anyio.to_thread.run_sync(_check)


@mcp.tool(annotations=READ_ONLY)
async def sds_status(channels: list[int] | None = None, check_acquisition: bool = True,
                     clear_leftover: bool = False) -> dict[str, Any]:
    """Full state snapshot: acquisition (type, sample rate, memory depth), timebase,
    all four channels (on/off, scale, offset, coupling, bandwidth limit, probe,
    impedance, invert, unit, skew, label), edge trigger (mode, status, source,
    level, slope, coupling, hold-off), measurement mode and DVM/counter on/off, the remote lock (`panel`) and `acquiring`
    (true / false / "unknown", with `acquiring_note`): whether the scope is really acquiring, judged from its acquisition counter. TRUE
    only if the counter rose. FALSE only if it stayed at 0 through a long wait while running in AUTO at a fast timebase (nothing is
    acquired: stale or empty screen even though the trigger status and rates look normal). "unknown" everywhere else: stopped, a setting
    changed moments ago, NORMal/SINGle, sequence, roll, AVERage/ERES/peak, a math function, a slow timebase (20 ms/div and up), a counter
    that went down, and a counter that is flat at a NON-ZERO value (it may have reached its cap).
    `channels` limits the channel list, e.g. [1, 2]. `check_acquisition=false` skips the acquisition check (it costs a wait of 0.3 to
    3 s the first time and is reused for 15 s while nothing changes).
    `link` is the transport in use and how it was chosen (see sds_identify).
    `leftover` is what the driver knows earlier sessions left changed (a file next to the scope lock, not a query): `stopped_by_driver`
    means the driver stopped the acquisition for a waveform read or a history read and never set it running again (an
    interrupted or killed call): tell the user, and use sds_control run only if they want it running; nothing is restarted
    automatically. `previous_session` means an earlier session was killed or interrupted in mid-command (shown once).
    `wav_pointers_left` and `ese_left` mean a cut-off read or sync left the `:WAV:` readout pointers or `*ESE` changed: the next
    waveform read or session sync puts the recorded originals back by itself if the scope still reads what was left, nothing to do.
    `measure_left` lists measurement items, the source and the enable that a cut-off sds_measure MAY have left on (report only: tell
    the user; an sds_measure of the same items switches them off again). `ese_not_recorded` means the record could not be written
    when this session synced: the sync went ahead, but had it been cut off `*ESE` could not have been put back (see `problem`/`note`).
    `record: "odd"` means the record is unreadable and leftovers are unknown: until it is cleared the driver refuses to stop a
    running acquisition by itself. The driver cannot see the front panel: a Run and Stop pressed there since make `stopped_by_driver`
    out of date. The record lives next to the scope lock (by default in the system temp directory, which the OS empties): an absent
    record means nothing is KNOWN, not that nothing was left. `clear_leftover=true` removes the record's entries (an unreadable record
    included) before the snapshot is taken and returns what they said under `leftover.cleared`; the removal itself sends nothing to
    the scope (the snapshot's own queries follow as usual). It is for after the user has looked at the instrument: do not pass it
    on your own initiative."""
    def act(s: Scope):
        cleared = s.clear_leftover() if clear_leftover else None
        snap = s.snapshot(check_acquisition=check_acquisition)
        snap["link"] = {"transport": s.transport.name, "selected_by": s.selected_by}
        if cleared is not None:
            snap["leftover"]["cleared"] = cleared
        if channels is not None:
            snap["channels"] = [c for c in snap["channels"] if c["channel"] in channels]
        return snap
    return await _run(act)


@mcp.tool(annotations=ACTION)
async def sds_errors() -> dict[str, Any]:
    """Read and clear the scope's error queue (`-113` means it did not recognise
    a command). Returns the entries, oldest first."""
    return await _run(lambda s: {"errors": [e.to_dict() for e in s.errors()]})


# --------------------------------------------------------- acquisition control
@mcp.tool(annotations=ACTION)
async def sds_control(action: Literal["run", "stop", "single", "force"]) -> dict[str, Any]:
    """Run, stop, arm a single acquisition, or force a trigger. Returns the
    trigger mode and status read back. After `single`, poll sds_trigger_status
    (wait_seconds) until it reports Stop. `force` selects the FTRIG trigger
    mode and puts AUTO or NORMal back; check `forced` in the result and restore
    other modes with sds_set_trigger."""
    def act(s: Scope):
        if action == "run":
            s.run()
        elif action == "stop":
            s.stop()
        elif action == "single":
            s.single()
        extra = {}
        if action == "force":
            extra = {"forced": s.force_trigger()}
        t = s.trigger()
        return {"action": action, "mode": t.mode, "status": t.status, **extra}
    return await _run(act)


@mcp.tool(annotations=READ_ONLY)
async def sds_trigger_status(
    wait_seconds: float = Field(default=0.0, ge=0, le=60, description="Wait up to this long for the state"),
    until: Literal["stopped", "triggered"] = "stopped",
) -> dict[str, Any]:
    """Trigger status (Arm, Ready, Auto, Trig'd, Stop, FStop, Roll). With wait_seconds
    it polls until the acquisition has stopped (as after a single) or triggered."""
    states = ("Stop", "FStop") if until == "stopped" else ("Trig'd", "Stop", "FStop")

    def act(s: Scope):
        if wait_seconds > 0:
            reached, status = s.wait_for_trigger(wait_seconds, states=states)
            return {"status": status, "reached": reached, "waited_for": until}
        return {"status": s.trigger_status()}
    return await _run(act)


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_autoset(confirm: bool = False) -> dict[str, Any]:
    """Run autoset. It rewrites the vertical scales, timebase and trigger the user
    has set up: ask first and pass confirm=true. Returns the new snapshot."""
    def act(s: Scope):
        s.autoset(confirm=confirm)
        return s.snapshot()
    return await _run(act)


# ------------------------------------------------------------------- settings
@mcp.tool(annotations=SAFE_CHANGE)
async def sds_set_channel(
    channel: int = Field(ge=1, le=4),
    enabled: bool | None = None,
    scale: float | None = Field(default=None, description="Volts per division"),
    offset: float | None = Field(default=None, description="Volts"),
    coupling: Literal["DC", "AC", "GND"] | None = None,
    bandwidth_limit: Literal["FULL", "20M", "200M"] | None = None,
    probe: float | None = Field(default=None, description="Probe attenuation ratio, e.g. 10 for a 10x probe"),
    impedance: Literal["1M", "50"] | None = Field(
        default=None, description="Input impedance. 50 ohm needs confirm_50_ohm_source"),
    invert: bool | None = None,
    unit: Literal["V", "A", "W", "U"] | None = None,
    label: str | None = Field(default=None, description="Label text: printable ASCII without ; ? ' or \" (refused, nothing sent)"),
    label_visible: bool | None = None,
    skew: float | None = Field(default=None, description="Seconds"),
    confirm_50_ohm_source: bool = Field(
        default=False, description="Only true once the user confirmed the source is safe for 50 ohm (about 5 Vrms max)"),
) -> dict[str, Any]:
    """Change settings of one channel (only the arguments you give) and return
    the channel read back. Selecting 50 ohm is refused unless the user has
    confirmed the source and you pass confirm_50_ohm_source=true. Switching a channel off (enabled=false) is refused while it is the
    edge trigger source (the trigger tool also requires a source that is on): change the trigger source first."""
    def act(s: Scope):
        st = s.set_channel(channel, enabled=enabled, scale=scale, offset=offset, coupling=coupling,
                           bandwidth_limit=bandwidth_limit, probe=probe, impedance=impedance,
                           invert=invert, unit=unit, label=label, label_visible=label_visible,
                           skew=skew, allow_50_ohm=confirm_50_ohm_source)
        return st.to_dict()
    return await _run(act)


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_set_timebase(
    scale: float | None = Field(default=None, description="Seconds per division"),
    delay: float | None = Field(default=None, description="Trigger delay in seconds"),
    reference_position: float | None = Field(default=None, description="Percent, 0-100 (50 = centre)"),
    zoom_enabled: bool | None = None,
    zoom_scale: float | None = Field(default=None, description="Zoom window seconds per division"),
    zoom_delay: float | None = Field(default=None, description="Zoom window delay in seconds"),
) -> dict[str, Any]:
    """Change the timebase and zoom window (only the arguments you give);
    returns the timebase read back."""
    return await _run(lambda s: s.set_timebase(scale=scale, delay=delay, reference_position=reference_position,
                                               zoom_enabled=zoom_enabled, zoom_scale=zoom_scale,
                                               zoom_delay=zoom_delay).to_dict())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_set_acquisition(
    type: Literal["NORMal", "PEAK", "AVERage", "ERES"] | None = None,
    average_count: int | None = Field(default=None, description="With type AVERage: 4 16 32 64 128 256 512 1024 2048 4096 8192 (default 16)"),
    eres_bits: float | None = Field(default=None, description="With type ERES: 0.5, 1.0, 2.0 and 3.0 were accepted as asked (2.5 was also tried in the first live session); 4.0 was coerced to 3.0 at 2 GSa/s (the result says coerced; the limit may depend on the sample rate); 1.5 and 3.5 were never tried. Default 1.0"),
    memory_depth: str | None = Field(default=None, description="For example 2M or 20M"),
    interpolation: bool | None = None,
    sequence: bool | None = None,
    sequence_count: int | None = Field(default=None, ge=1),
) -> dict[str, Any]:
    """Change acquisition type, memory depth, interpolation or sequence mode;
    returns the acquisition state read back. The scope may refuse a memory depth
    change in some run states: check the readback."""
    return await _run(lambda s: s.set_acquisition(type=type, memory_depth=memory_depth,
                                                  interpolation=interpolation, sequence=sequence,
                                                  sequence_count=sequence_count, average_count=average_count,
                                                  eres_bits=eres_bits).to_dict())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_set_trigger(
    mode: Literal["AUTO", "NORMal", "SINGle", "FTRIG"] | None = None,
    source: Literal["C1", "C2", "C3", "C4"] | None = None,
    level: float | None = Field(default=None, description="Volts"),
    slope: Literal["RISing", "FALLing", "ALTernate"] | None = None,
    coupling: Literal["DC", "AC", "LFReject", "HFReject"] | None = None,
    holdoff: float | None = Field(default=None, ge=0, description="Seconds. This tool sends :TRIG:EDGE:HOLD TIME with the time, so the hold-off MODE becomes TIME. 0 sends :TRIG:EDGE:HOLD OFF, which switches the mode back to OFF (observed twice, one unit)"),
) -> dict[str, Any]:
    """Edge-trigger setup (selects the edge trigger type if another is active). The source must
    be a channel that is on. Returns the trigger state read back. With `holdoff`, the result also has
    `holdoff_mode_before` (read before the change; null if it was not read) and `holdoff_mode` (after), plus, for a time above
    zero, a note: this tool sends `:TRIG:EDGE:HOLD TIME` with the time, so the mode is TIME afterwards, and `holdoff=0` switches
    it back to OFF (observed twice, one unit, 2026-12-09)."""
    return await _run(lambda s: s.set_trigger(mode=mode, source=source, level=level, slope=slope,
                                              coupling=coupling, holdoff=holdoff).to_dict())


# --------------------------------------------------------------- measurements
@mcp.tool(annotations=SAFE_CHANGE)
async def sds_measure(
    source: Literal["C1", "C2", "C3", "C4"] = "C1",
    items: list[str] = Field(default_factory=lambda: ["PKPK", "MEAN", "FREQ"],
                             description="Measurement items, e.g. PKPK MAX MIN MEAN RMS FREQ PER DUTY RISE FALL"),
    leave_on: bool = Field(default=False, description="Leave everything this call switched on, still on afterwards: the items (on the screen) and, if it was off, "
                                                                        "measurement itself"),
    check_acquisition: bool = Field(default=True, description="Check that the scope is acquiring and flag the values if it is not"),
) -> dict[str, Any]:
    """Read scope measurements (simple measurement mode) of a channel, which must
    be on. If measurement itself is switched off (the unit then has no value to give; it
    answers "The number of measurements is zero", it does not hang) the tool switches it on for
    the read and off again, with no flag to pass; the result says so: `measurement_switched_on`
    (true if it was off), `measurement_left_on` and `items_switched_on` (every item the call switched on, whether or not it was
    on before: items cannot be read), and a note when measurement was switched on. The items are switched on
    for the reads and off again unless leave_on (items cannot be queried: one the
    user already had on the screen is switched off too). With leave_on everything the call switched on stays on, measurement
    itself included if the call switched it on, and the result says so; the simple-measurement
    source is switched to `source` for the reads and put back. If the call fails,
    every restore step is still tried and the error text says in brackets what could
    not be put back (nothing is sent once the scope has stopped answering).
    A value the scope cannot compute is null; `raw` has the scope's text. Right after `:MEAS ON` the unit answers "The number of measurements is zero" to
    a value query sent in the first few milliseconds (2026-12-11, LAN and USB alike: 41 of 57 LAN and 15 of 25 USB queries under about 18 ms after it, 2 of 113 and
    0 of 35 later): when THIS call switched measurement on and a reply is that text, the tool asks again every 0.1 s, one budget of 15 rounds per call (1.5 s of sleeping; the longest wait seen was 0.746 s), and
    returns `null_requeries` and `null_waited_s` and a note built from the final values (only when a null was seen; it lists any item that still has no number); still null at the bound, the null is returned as read.
    Nothing is retried when measurement was already on, and nothing is waited when no reply is null.
    Also returned: `acquiring` (true / false / "unknown", as in sds_status; FALSE means the counter stayed at 0 while running in AUTO, so
    the values are not live: `settled` is then false and a note says why; a flat non-zero counter is only "unknown"),
    `settled` and `evidence` (see docs/mcp-tools.md: only changes made through this driver are known; front-panel changes are
    invisible), and `off_screen_or_stale`: voltage values that do not fit the current screen range, either legitimately off screen or stale
    after a range change; the number is always returned as read, never dropped or altered. If the settle state cannot be used (unwritable or
    unusable file) no measurement is called settled and a note explains how to recover.
    Valid items: PKPK MAX MIN AMPL TOP BASE MEAN CMEAN STDEV VSTD RMS CRMS MEDIAN
    OVSN FPRE OVSP RPRE PER FREQ TMAX TMIN PWID NWID DUTY NDUTY WID NBWID DELAY
    TIMEL RISE FALL RISE20T80 FALL80T20 CCJ PAREA NAREA AREA ABSAREA CYCLES
    REDGES FEDGES EDGES PPULSES NPULSES PACAREA NACAREA ACAREA ABSACAREA."""
    def act(s: Scope):
        out = s.measure(source, items, enable=True, leave_on=leave_on, check_acquisition=check_acquisition)
        if out["measurement_switched_on"]:
            problems = out["restore_problems"]
            master_failed = any(p.startswith("measurement left switched on") for p in problems)
            items_failed = any(p.startswith("item ") for p in problems)
            if leave_on:
                text = ("measurement was switched off: it was switched on for this read and LEFT ON as asked (leave_on): "
                        "measurement is left on" + (", and the items stay on" if out["items_left_on"] else ""))
            elif master_failed:
                text = ("measurement was switched off: it was switched on for this read, and switching it off again FAILED: "
                        "measurement may still be on (see restore_problems)")
            else:
                text = "measurement was switched off: it was switched on for this read and switched off again"
            if items_failed and not leave_on:
                text += "; some items could not be switched off (see restore_problems and items_left_on)"
            out["notes"].append(text)
        return out
    return await _run(act)


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_dvm(
    enable: bool | None = None,
    source: Literal["C1", "C2", "C3", "C4"] | None = None,
    mode: Literal["DCavg", "DCRMs", "ACRMs", "PKPK", "AMPLitude"] | None = None,
) -> dict[str, Any]:
    """Digital voltmeter: with no arguments, read it; otherwise change it. The
    value is only read while it is enabled (3-digit reading); with it off, `value` is null
    (the unit would answer a meaningless 0.00E+00 or its last reading; that is not a hang)."""
    return await _run(lambda s: s.set_dvm(enabled=enable, source=source, mode=mode)
                      if any(v is not None for v in (enable, source, mode)) else s.dvm())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_counter(
    enable: bool | None = None,
    source: Literal["C1", "C2", "C3", "C4"] | None = None,
    mode: str | None = Field(default=None, description="Counter mode keyword, e.g. FREQuency"),
) -> dict[str, Any]:
    """Hardware frequency counter: with no arguments, read it; otherwise change
    it. The value is only read while it is enabled; with it off, `value` is null (the unit would
    answer a meaningless 0.00E+00 or its last reading; that is not a hang). A counter this call switches ON read, in two switch-ons on the
    live unit, 0.0 at once and 0.3 s later, and 0.0 at once and the real value about 2.3 s later, so the call waits (up to 2.5 s) and reports `settled_after_s`; a value that is still
    0.0 then comes with a note that it may not have settled. A counter that was already on is not waited for."""
    return await _run(lambda s: s.set_counter(enabled=enable, source=source, mode=mode)
                      if any(v is not None for v in (enable, source, mode)) else s.counter())


# ------------------------------------------------- trigger types and serial decode
def _doc(text: str, groups: list[str]) -> str:
    return text + "\n\nSettings (key=allowed values; setters not yet verified on this unit are refused, see docs/surface-status.md):\n" + \
        "\n".join(f"- {g}: {describe(g)}" for g in groups)


async def sds_trigger_config(
    type: Literal[tuple(TRIGGER_TYPES)] | None = Field(default=None, description="Trigger type to select (default: the current one)"),  # type: ignore[valid-type]
    settings: dict[str, Any] | None = Field(default=None, description="Setting keys and values for that type, see the tool description"),
    frequency: bool = Field(default=False, description="Also read the trigger frequency counter (needs a channel source that is on)"),
) -> dict[str, Any]:
    """Read or change the settings of a trigger type (pulse width, slope, video, window, interval,
    dropout, runt, pattern, qualified, Nth edge, delay, setup/hold, and the serial triggers IIC, SPI, UART,
    LIN, CAN, FlexRay, CAN FD, I2S, SENT). With no arguments it reads the current type's settings (only the
    fields of the type in force are queried). Giving `type` selects it first. Sources must be channels that
    are on. Returns the settings read back, with notes where the scope clipped or ignored a value (for
    example pulse times depend on the limit mode). The pulse trigger `tlower` is changed only under limit INNer, GREATerthan or OUTer
    (all observed applied): the tool reads the limit mode itself just before (or takes the `limit` of the same call); under LESSthan
    it is refused (never sent). Under OUTer it applied when the upper limit was set first and was accepted without error but not
    applied once, at 13:57:04, when it had not been: in one call `tupper` is sent first, `tlower` is read back and the result says
    if it was not applied. This unit answers -200 and changes nothing for a type's settings unless that type is the SELECTED type (2026-12-09), so a
    `type` different from the current one is selected first, the result says so, and the previous type is not restored. The time limits of the
    qualified, pattern, delay, runt and setup/hold triggers apply only under some limit modes: `tlower` was seen applied under GREATerthan and `tupper` under LESSthan
    only (the pattern trigger's `tupper` was never applied; the interval trigger's two limits were applied under INNer), so the tool reads the limit in force (or takes the `limit` of the same call, written and
    read back first) and refuses the rest; the lower limit of runt, qualified and setup/hold under LESSthan was accepted by the unit and left unchanged (2026-12-10). The hold-off count (`hldevent`) and time (`hldtime`)
    of the window, interval, dropout, runt and nedge triggers were set only after the hold-off mode was set to EVENts or TIME: they are sent only with that mode read just before (or the `holdoff` of the same call, written and read back first).
    Two-source triggers (qualified `esource`/`qsource`, setup/hold `dsource`/`csource`) silently ignore a source equal to
    the partner source: that is refused before sending, with a message, and a move that would pass through an equal pair writes the partner first; on the qualified trigger only the edge source equal to the qualifier source is ignored, the qualifier source may be set equal to the edge source (two observations).
    The level of the INTerval, RUNT and DROPout triggers belongs to the SELECTED source (2026-12-10: a source change read its own stored levels, and a level written before the source change stayed on the old source): when a call changes the source and a level the source is
    written and read back first, and the level goes out only if the source reads as asked (otherwise it is reported not sent); no other trigger type was seen to do this, and their fields go out in the order of the spec. When the call also writes a hold-off count or time or a time limit (the fields gated on the limit or hold-off mode), the source is written and read back before the limit and hold-off writes.
    The interval trigger's `tupper` under INNer was clamped when it was below the stored `tlower` (`TUPPer 5E-5` over a stored 1E-4 read back 1.01E-4): a single `tupper` or `tlower` is judged against the stored partner and refused, with nothing sent, when it would not keep the upper limit above the lower one (give both in one
    call, or set the other first). With both limits in the call the stored values are read and the order is chosen from them: `tupper` first when it is above the stored `tlower`, otherwise `tlower` first (both orders were observed applied, 2026-12-09 15:22:52 and 15:23:27).
    Everything that can refuse a call (the limit and hold-off mode the gated fields need, the partner sources, the stored partner limit) is read BEFORE the first write of the call, the type write included, so a refusal sends nothing; a refusal that can only come after a write names every write that went out, in order.
    `applied` is true only when the read-back is what was asked, compared in the unit's spelling (text too: `9600` reads `9600bps`, `EQUAL` reads `EQUal`); false when the unit ignored the write, clipped it or put it elsewhere; null when no read-back can tell (decode thresholds within half a 1/60 V step of the old value, a read-back that does not parse): a null is never reported as a top-level true.
    UART `txthreshold` 5.0 applied and 5.9 was accepted and not applied (reported as not applied); trigger thresholds are compared exactly (every one set was already a multiple of 1/60 V and read back exactly; no trigger threshold was seen off that step).
    Settings that had only a same-value write now carry a new value (docs/protocol-notes.md, "The 2026-12-10 probe sweeps"); text-like ones (SPI `cstype`, UART `baud` and `stop`, LIN and CAN `baud`, qualified `type`) take only the values that were set.
    The enum-like settings of the slope coupling, FlexRay, CAN FD and I2S triggers take only the values that were set and read back (baud values
    need their unit token: `5Mbps`, `10Mbps`, CAN FD nominal `100kbps` only). Only settings verified on this unit can be changed; the
    list-valued pattern input setter hung the instrument; the delay source setter takes the same list, was
    never sent, and is denied by analogy. Neither is ever sent. SPI trigger `data` (2026-12-09 and 2026-12-10, one unit): any list of EIGHT values, each 0, 1 or X, one value per bit, comma
    separated (22 patterns incl. mixed X and ten random ones each fired only on their match byte); list index 0 is the FIRST bit on the wire (MSB first
    on that bus). X is always sent in upper case (lower case is normalised). A list of any other length is refused; a list or a string such as `10100101` is
    converted to the comma list and then judged. Only with the SPI type selected and DLENgth 8: the tool refuses before any write when the call gives a dlength other than 8, selects the SPI type without dlength 8, or (type already SPI, no dlength in the call) the unit reads DLENgth other than 8; it reads the type and DLENgth again just before the data, and a refusal at that point says what the call already sent. There is no read-back (`DATA?` gets no reply and no
    error): `applied` for `data` is null, and the value is not confirmed. A single value answered -200 and a number or hex string -224. The I2S trigger value was offset by one bit
    from the decode's word and the SENT trigger did not fire on a signal that decodes: both open. That the SENT trigger ever fires is
    unverified (its condition cannot be set over SCPI); only its source and threshold settings are verified (docs/protocol-notes.md)."""
    return await _run(lambda s: s.trigger_config(type=type, settings=settings, frequency=frequency))


sds_trigger_config.__doc__ = _doc(sds_trigger_config.__doc__ or "", [f"trigger.{x.lower()}" for x in TRIGGER_TYPES])
mcp.tool(annotations=SAFE_CHANGE)(sds_trigger_config)


@mcp.tool(annotations=READ_ONLY)
async def sds_decode_state() -> dict[str, Any]:
    """Serial decode state: decode on/off, event list view and, for each of the two buses, on/off, protocol,
    number format and (only while the bus is on) the protocol settings read back."""
    return await _run(lambda s: s.decode_state())


async def sds_decode(
    bus: Literal[1, 2],
    enabled: bool | None = None,
    protocol: Literal[tuple(DECODE_PROTOCOLS)] | None = None,  # type: ignore[valid-type]
    format: Literal[tuple(DECODE_FORMATS)] | None = None,  # type: ignore[valid-type]
    settings: dict[str, Any] | None = Field(default=None, description="Protocol settings (sources must be channels that are on)"),
    list_view: Literal["OFF", "D1", "D2"] | None = None,
    decode_enabled: bool | None = Field(default=None, description="The global decode on/off (`:DECode`), separate from the bus switch"),
) -> dict[str, Any]:
    """Configure one serial decode bus: on/off, protocol, number format, per-protocol settings (sources,
    thresholds, baud rate, ...), and the event list view. Returns the decode state read back. Changes are
    only possible for settings verified on this unit (docs/surface-status.md); until then this tool reports
    them as unverified and sends nothing. Side effect seen on this unit: enabling decode, a bus and the UART protocol
    rewrote the decode thresholds (0.2 V to 0.041 V on an open input) and switching back did not undo it; the result
    carries a note and the thresholds read back, check them. The protocol, the number format and every protocol setting are sent ONLY with decode
    ON and that bus ON (every one was set in that state only, and the unit ignores decode settings while decode is off): the state is judged after this
    call's own `decode_enabled` and `enabled` writes and read again once they were applied; otherwise the call is refused before the protocol or the
    settings are sent, and the message lists what was already written. `decode_enabled=false` cannot be combined with a bus switch, protocol, format,
    settings or list view. The UART rx and tx thresholds of bus 1 were set live (2026-12-09, one unit): setting the rx threshold also changed the
    tx threshold there (both sources were C1), so check both. The event list view D1 and OFF were set live (2026-12-09 13:38:34) with decode
    and bus 1 on and are allowed only in that state, in a call with `bus=1`; D2 was set too (15:40:40, same state). Protocol selection: the eleven protocols of the
    tool each read back equal on bus 1 (`MANchester` reads back `MANChester`; `A429` is not offered; `USB20` was accepted and not applied: refused).
    The per-protocol settings of bus 1 were each set to a new value and read back (2026-12-09 15:38-15:40), and so were those of bus 2 (2026-12-10, decode ON,
    bus 2 ON, that protocol selected on bus 2, bus 1 OFF; every protocol of the tool, all its fields except the CAN FD nominal baud, which stays bus 1 only; the number format only
    `BINary` and `HEX` on bus 2, UART parity only `NONE` and `ODD` on bus 2). Bus 2 itself: on, off and its protocol need decode ON (read after this call's own
    switches), not bus 1; the bus-2 protocol, format and settings also need bus 2 on. The bus 2 decode RESULT is read by `sds_decode_result` for UART HEX (parity NONE), IIC, SPI and CAN HEX only. Decode thresholds were seen stored
    in steps of about 1/60 V (with every channel that was on at 1 V/div): a read-back within HALF a step of the value asked (0.0083 V, plus a fixed 0.0005 V) is reported with both values only while every channel that is on reads 1 V/div (cause not established); anything else compares exactly. UART baud
    takes `19200` or `9600` and stop `2` or `1` (the values set). Baud values need their unit token for CAN (`100kbps`, `50kbps`), FlexRay
    (`10Mbps`, `5Mbps`) and CAN FD: a bare number answered -224. CAN FD data baud on bus 1 takes `5Mbps`, `10Mbps`, `2Mbps`, `500kbps`, `1Mbps`, `8Mbps`; the nominal baud (bus 1 only) takes
    `100kbps`, `1Mbps`, `250kbps`, `50kbps`, `25kbps`, `10kbps` (each set and read back, 2026-12-09/10); the nominal `500kbps` answered -224 and is never sent; on bus 2 only `5Mbps` and `10Mbps` (data baud); LIN takes `19200` or `9600` (bus 1) and `19200bps` or `9600bps` (bus 2).
    Enum-like values that were not set (SPI cstype other than CS/NCS, I2S annotate RIGHt and avariant RJ, SENT format SSERial/ESERial) are refused. The decode thresholds read back
    in steps of about 1/60 V (0.41 reads back 4.17E-01). The decode RESULT is read by `sds_decode_result` (bus 1 and bus 2, the protocols and formats listed there). The CAN
    `signal` setting (`CANH` = dominant level HIGH on the wire, the found value; `CANL` = dominant LOW) was set and read back on bus 1 (2026-12-09) and
    bus 2 (2026-12-10), with decode and the bus on and CAN selected: with the wrong one the unit decodes a CAN frame as garbage of the same shape; RX, TX and differential
    values answered -224 and are refused. The CAN trigger has no such setting."""
    return await _run(lambda s: s.decode_config(bus, enabled=enabled, protocol=protocol, format=format,
                                                settings=settings, list_view=list_view,
                                                decode_enabled=decode_enabled))


sds_decode.__doc__ = _doc(sds_decode.__doc__ or "", [f"decode.{x.lower()}" for x in DECODE_PROTOCOLS])
mcp.tool(annotations=SAFE_CHANGE)(sds_decode)


@mcp.tool(annotations=ACTION)
async def sds_decode_result(bus: Literal[1, 2], max_chars: int = Field(default=4000, ge=100, le=20000)) -> dict[str, Any]:
    """The decoded frames of a bus: the raw reply in `result` (cut at max_chars) and, when it has the shape observed, the parsed records under a
    key named for the protocol (`uart`, `iic`, `spi`, `lin`, `can`, `iis`, `manchester`, `sent`, `canfd`, `flexray`); any other shape comes back raw with a note.
    Verified on one unit (2026-12-09, real frames from an ESP32) for bus 1, decode on, the bus on, that protocol selected, and a STOPPED
    acquisition (this tool does not stop it), in these number formats: UART in ASCii (an error shows as `Parity Err`), IIC, SPI, LIN, CAN, I2S,
    Manchester and SENT in HEX. Bus 2 (2026-12-10, the same state with bus 2): UART in HEX with parity NONE (read right before), IIC, SPI and CAN in HEX; the IIC, SPI and CAN
    replies were the same text as bus 1 on the same capture, the UART HEX reply has the ASCii layout with `0xNN` tokens (parsed into `uart.rx` and `uart.tx`; an error text in HEX was
    never seen, so such a reply comes back raw with a note); bus 1 UART in HEX stays refused. CAN FD and FlexRay (bus 1 only, HEX, 2026-12-10, frames from an ESP32 generator checked
    offline, no external reference vector; FlexRay at 5 Mbit/s only, the tool has no FlexRay channel field): the full rows seen are parsed under `canfd` (cells 2 to 5 and 9 by position in
    `unexplained_fields`, the line `1,0x7F` as `trailing_text`) and `flexray` (header names, `indicator` as the text seen). THE CRC CELLS ARE THE VALUES RECEIVED, NOT A CRC CHECK: a wrong CAN FD CRC, FlexRay header
    CRC and FlexRay frame CRC were each shown as received with nothing marking them. Partial rows (blank or missing cells, seen at 500 us/div where a new capture at 10 to 50 us/div decoded fully), the
    constant garbage record of CAN FD frames with bit-rate switching that did not decode (`0x123,0,1,1,1,0x40,0xFF`), and anything else not the full row come back raw with a note, not as a frame. CAN FD frames
    with bit-rate switching decoded at nominal 1 Mbit/s with data 2 Mbit/s, and with 5 Mbit/s only when the sender switched rate near the middle of the BRS bit; none decoded at nominal 100 kbit/s with data 5 Mbit/s
    (open, docs/protocol-notes.md). Anything else (other protocols or formats on bus 2, FlexRay and CAN FD on bus 2, other formats,
    MIL-STD-1553, a running acquisition) is refused as unverified. Two bus 2 observations, no cause claimed: a read with the acquisition RUNNING gave the same text as after the stop
    (UART, once; this tool still requires it stopped), and a read with bus 2 OFF still returned the full table (UART, once): that reply is stale, not live, so the tool refuses with the bus off.
    OVER LAN (2026-12-11, one unit, two live runs): read for bus 1 UART, IIC, SPI, CAN, LIN, Manchester, SENT, I2S, CAN FD and FlexRay and for bus 2 UART (parity NONE), IIC, SPI and CAN; the reply has no end marker of its own (14 of 34 case sets ended with a single LF), so a sentinel `*IDN?` is sent behind the query and the result is what comes before
    the identity line (the LAN reply was byte-identical to the USB reply in every case; the sentinel came after the complete result in 840 of 840 trials; one reply took 8.1 s to start, so the wait is up to 30 s). Bus 2 LIN, I2S, Manchester, SENT, CAN FD and FlexRay (not run) and MIL-STD-1553 are refused over LAN with the
    result query not sent (read them over USB); over LAN it also needs the acquisition exactly `Stop`ped, and CAN with the signal type CANH (the run's states). If the sentinel does not come in time, or the result is over 32 KiB, or the connection fails mid-reply, the call fails with
    an incomplete-result error, nothing partial is returned, and the LAN connection is closed (nothing is re-aligned; the next tool call opens a new connection; the unit is not reported as hung). A result that ends with the unit's own identity line could not be told from the sentinel (not observed).
    A state with decode, the bus or a source channel off is refused too (with decode off the unit answers an empty table, `i2c,address,data;`,
    2026-12-09 15:08:07, which says nothing: the tool reports decode as off). CAN: the signal type (`CANH` or `CANL`) is read and returned as
    `can_signal`; with the wrong one the unit returns garbage of the same shape: a reply with that shape (id 0x000, length 0, no data, ack `no`), or whose length does not match its data, is returned raw with a note, not as a record. Fields whose meaning was not worked out come back by position
    (`unexplained_fields` of a CAN record; the text after a CAN record, `trailing_text`), never named by a guess; the LIN `parity`, SENT `sync` columns keep their header names with the text seen and an unknown meaning.

    TRUNCATION: the whole frame must be inside the acquired screen. A frame running past the right edge comes back cut: where the evidence shows
    how that looks the result has `frame_cut_suspected: true` and a `warnings` entry (IIC, CAN FD and FlexRay only: no closing `;`; the cut IIC reply was the address only, the cut CAN FD
    and FlexRay replies ended inside the data cells; a row with no `;` also came back for frames fully on the screen, so it says the reply is incomplete, not why).
    It CANNOT be detected from the reply for CAN (the `1,0x7F` after a complete record is not shown to be a cut frame), UART, SPI and I2S (no cut reply was seen) or LIN,
    Manchester and SENT (their complete replies end without `;`): for those, put the whole frame on the screen (a slower timebase) before trusting
    a short result (the IIC frame came back cut at 500 us/div and whole at 1 ms/div)."""
    return await _run(lambda s: s.decode_result(bus, max_chars=max_chars))


# ------------------------------------------------- settings areas (spec-driven)
def _area_tool(name: str, area: str, groups: list[str], summary: str, has_enable: bool) -> None:
    async def tool(
        settings: dict[str, Any] | None = Field(default=None, description="Setting keys and values (see the description)"),
        enabled: bool | None = Field(default=None, description="Switch the feature on or off") if has_enable else None,
    ) -> dict[str, Any]:
        return await _run(lambda s: s.area_config(area, settings=settings, enabled=enabled))

    tool.__name__ = name
    tool.__doc__ = _doc(summary, groups)
    mcp.tool(name=name, annotations=SAFE_CHANGE)(tool)


_area_tool("sds_display", "display", ["display"],
           "Display settings: persistence, grid style, intensity, transparency, colour grade, menu style and hide time, "
           "type (vectors/dots), axis, backlight, graticule. Returns the settings read back.", False)
_area_tool("sds_mask_test", "mask_test", ["mtest"],
           "Mask test configuration: on/off, source, mask type (pass/fail rule), run state, stop-on-fail and "
           "buzzer options. Returns the settings read back.", True)
_area_tool("sds_history", "history", ["history"],
           "History (waveform recording) on/off, play direction and interval. Settings are read only while history is on. "
           "Switching history ON stops the acquisition and OFF resumes it (observed: ON once, OFF twice, one unit, 2026-12-09); `play` "
           "(FORWards, BACKWards, PAUSe) works with history on and runs to the last or first frame within about 0.3 s, so the read-back may already be PAUSe. "
           "Frame and time: sds_history_frames.", True)
_area_tool("sds_digital", "digital", ["digital"],
           "Digital (MSO) channels: on/off and settings, read only while on. This unit has no logic probe. Every change "
           "(on/off included) is refused as unverified; only reading works.", True)
_area_tool("sds_system", "system", ["system"],
           "System settings: buzzer and screen saver. (Language, network, remote lock and clock source are never "
           "exposed.)", False)
_area_tool("sds_search", "search", ["search", "search.edge", "search.slope", "search.pulse", "search.interval", "search.runt"],
           "Search configuration: on/off, search mode and the mode's own settings (read only while search is on). The settings of a mode go in "
           "`settings.mode_settings` (e.g. {\"mode\": \"SLOPe\", \"mode_settings\": {\"limit\": \"GREATerthan\"}}). The search MODE and the mode settings are sent only with search ON, read after this call's own switch "
           "(`enabled=true` together with settings is allowed: search is read ON after the switch, then the mode is written and read back, and the mode's settings "
           "are sent only against the mode the unit then reports); a call that switches search OFF and gives a mode or mode settings is refused with nothing sent. "
           "The mode's time limits (tupper, tlower) were set under limit LESSthan (2026-12-09) and GREATerthan, INNer and OUTer (2026-12-10; the lower limit under INNer and OUTer only after the upper "
           "limit): the upper limit goes first (except a down move in search INTerval, below), and the lower limit under INNer or OUTer is refused unless `tupper` is in the same call and above it (the upper limit is then written alone, read back, and the lower limit sent only if it applied; judged before anything is written when the call or the unit's current "
           "limit says so; a `mode` equal to the mode in force counts as no change; a call that really changes the mode or switches search on and has a time field that needs the limit or the stored partner limit under INNer/OUTer is refused with nothing sent: change the mode in one call, the time limits in the next). The stored partner limit is read before the first write too: under INNer or OUTer a single `tupper` that is not above the stored `tlower` (the unit stores an upper limit written below the stored lower one just above it) "
           "is refused with nothing written in every search mode, and for SLOPe, PULSe and RUNT also together with `tlower`: writing the lower limit first was never observed there, so lower the limits in steps that were (limit GREATerthan with `tlower`, then INNer or OUTer with `tupper`). "
           "SEARCH INTerval (2026-12-10 13:03; the unit keeps a separate lower/upper pair for each limit mode and writing the limit mode swaps it in; under INNer and OUTer a `tupper` written below the stored `tlower` was stored just above it (2.00E-05 over 9.00E-04 read back 9.01E-04, one value) and a `tlower` written above the stored `tupper` is not applied): "
           "with BOTH limits in the call the limit mode (or search mode) of the call is written first, the pair stored for the mode then in force is read, and `tupper` goes first when it is above the stored `tlower`, otherwise `tlower` goes first (and `tupper` only if `tlower` read back as asked), "
           "so no state has the upper limit at or below the lower one: `mode` INTerval + `limit` INNer or OUTer + both limits works in one call. Under INNer or OUTer, with ONE limit, a call that also changes the limit mode, the search mode or switches search on is refused before any write (the partner stored for the new mode "
           "cannot be known before it is written): two calls work, the mode or limit first. Under LESSthan and GREATerthan the two limits are independent (no order check). A lone `tlower` under INNer or OUTer stays refused. "
           "Limit takes all four values (the result reads the limit back); edge slope RISing and FALLing. "
           "Raising the lower level (`llevel`) above the upper one (SLOPe, RUNT) drags the upper level along (observed in SLOPe, 2026-12-10): the result says when the upper level moved without being written. "
           "`copy` = `FROMtrigger` sends `:SEARch:COPY FROMtrigger`, observed twice in one state: search ON, mode EDGE, trigger type EDGE, the trigger source equal to the search source and the search slope RISing (the trigger slope was not read in the run; the tool requires RISing). It is sent only in that state, read just before (`copy` goes alone in its call): it CHANGES the search level "
           "(0 to 1.65 V, the trigger level), has no read-back, and the result reports the EDGE search source, slope and level before and after and the trigger source and slope; TOTRigger and CANCel are refused. In the SLOPe and INTerval "
           "modes the slope and in the PULSe and RUNT modes the polarity READ BACK INVERTED on this unit (observed, cause unknown): the result shows the value as "
           "written in `mode_settings`, the raw read-back in `raw_readback`, and says so in `notes`. For those four fields the read-back is interpreted through the inversion: "
           "the requested value in force is applied (a same-value write too, with a note), an unchanged read-back showing the other value is NOT applied.", True)
_area_tool("sds_measure_setup", "measure_setup", ["measure", "measure.adv"],
           "Measurement setup: mode (simple/advanced), thresholds, gate, top/base strategy, statistics, display style. "
           "Values are read with sds_measure. The mode, the strategy, the strategy base and top, the threshold triples and the advanced style were set with "
           "measurement OFF only: they are sent only with measurement read OFF just before. Base and top were set only under strategy MANual (read just before, "
           "or read back after the strategy write of the same call, which then goes first and alone).", False)


async def sds_math(
    function: Literal[1, 2, 3, 4],
    settings: dict[str, Any] | None = Field(default=None, description="Setting keys and values (see the description)"),
    enabled: bool | None = Field(default=None, description="Switch the math trace on or off"),
) -> dict[str, Any]:
    """Math function F1-F4 (operators, FFT, filter, integrate, differentiate, ...): read or change. Settings that
    belong to an operator (fft_*, filter_*, integrate_*, ...) are read and written only while the function is
    on and has that operation; set `operation` first. The filter frequency queries are never sent otherwise
    (they answered -200). Settings are refused (nothing sent) while the function is off, because the unit ignores them then: switch it
    on (`enabled=true`, alone or in the same call). `operation` accepts all 22 values of the guide on function 1 (each was set and read back, 2026-12-09);
    functions 2-4 take on/off and (2026-12-10, each with the function ON) all 22 `operation` values, `source1`, `source2` and `position` under ADD (`source1` under ADD only),
    the fft_* fields under FFT (not `fft_autoset`) and `filter_type`, `filter_lfrequency` and `filter_hfrequency` under FILTer; on F2-F4 `fft_search` takes OFF and PEAK, `fft_window` HAMMing
    and HANNing, `filter_type` LPASs, HPASs and BPASs only (the values set there). On function 1 (2026-12-10) `invert`, `position`, `scale`, `source2` and `label` are sent under operation ADD only
    (the operation is read just before; anything else is refused with nothing sent), `scale` only from 5E4 to 1E5 (2E5 was accepted by the unit and left unchanged on F1 to F4), and the
    operation-specific fields `average_num` (4 or 16; 8 answered -224), `integrate_gate`, `integrate_offset`, `eres_bits` (1.0 or 0.5 only, sent as `1.0` or `0.5`), `interpolate_coef` (2 or 5), `maxhold_sweeps` and `minhold_sweeps` under their operation, which are
    read back in the result; `diff_dx` (5 and 2 were accepted and left unchanged), `label_text` (an unquoted text answered -200; one quoted string was sent by accident and accepted, which does NOT lift the rule that
    `quote()` refuses quotes and that nothing sends quoted text), `fft_reset` and `fft_load` stay unverified and are refused. Anything else is refused with nothing sent. `filter_lfrequency` is sent only under filter type LPASs and `filter_hfrequency` only under BPASs (the types
    they were set under), the type read just before, never in a call that also changes the filter type, the operation or the function switch. The read-back depends on the
    operation in force (function on): operation, source1, source2, position, scale, label and label text under every operation, `invert` only under ADD,
    SUBTract, MULTiply and DIVision (it got no reply and -200 under the other 18, the unit alive: listed in `not_read`), the fft_* fields under FFT and, under
    FILTer, filter_type, filter_lfrequency and filter_hfrequency (the last only under BPASs and BREJect); with the function off only ADD reads the generic fields. On F2-F4 the generic fields are read under every operation by extension from F1 (only source1, source2, scale and position were read there, under ADD; label, label text and invert never). On F2-F4 only the FFT fields (without `fft_hscale` and `fft_load`) and the filter fields are read, as read on 2026-12-10: the other operations' fields (average, integrate, differentiate, ERES, interpolate, max/min hold) were read on F1 only and are listed in `not_read` with a note.
    `not_read` lists what was left out. Each operation keeps its own source1 (C1 under ADD, C2 under FFT, C1 under FILTer). `fft_autoset` NORMal (the only value
    sent) changes span, centre frequency and reference level; the result says so. `source1` is verified on functions 1-4 under ADD and on function 1 under FFT
    (2026-12-09); C3 and C4 are allowed by extension, never sent. The tool reads the operation in force just before and refuses `source1`
    under any other operation (nothing sent); in a call that also changes the operation, the operation is applied first, re-read, and
    `source1` is judged on what is then read."""
    return await _run(lambda s: s.math_config(function, settings=settings, enabled=enabled))


sds_math.__doc__ = _doc(sds_math.__doc__ or "", ["function"])
mcp.tool(annotations=SAFE_CHANGE)(sds_math)


_area_tool("sds_counter_settings", "counter", ["counter"],
           "Frequency counter extras: level, mode, source, statistics, totalizer gate/slope/type. Settings are read "
           "only while the counter is on (totalizer ones only in totalizer mode). Use sds_counter for the reading. The totalizer fields and the totalizer reset "
           "are sent only with the counter ON and mode TOTalizer, both read just before, and not in a call that also switches the counter or changes its mode. "
           "`totalizer_reset: true` sends exactly the bare `:COUNter:TOTalizer:RESet` that was observed once (no argument, no read-back).", True)
_area_tool("sds_dvm_settings", "dvm", ["dvm"],
           "Digital voltmeter extras: hold, alarm, auto range, mode, source (read only while the DVM is on). "
           "Use sds_dvm for the reading.", True)
_area_tool("sds_acquisition_extras", "acquire_extra", ["acquire"],
           "Acquisition extras: acquire mode (fast/slow), memory management and the read-only sample rate and "
           "resolution. Type, memory depth, interpolation and sequence are in sds_set_acquisition.", False)


# ---------------------------------------------------- the rest of the surface (extras.py)
@mcp.tool(annotations=SAFE_CHANGE)
async def sds_measure_advanced(
    items: list[dict[str, Any]] | None = Field(default=None, description='Items to set, e.g. [{"item": 3, "type": "FREQ", "source1": "C2", "enabled": true}] (item numbers 1-12; types: PKPK MAX MIN AMPL TOP BASE MEAN RMS FREQ PER RISE FALL PWID NWID DUTY only; source1 C1-C4 that is on, C3 and C4 by extension; source2 refused)'),
    statistics: bool | None = None,
    reset_statistics: bool = False,
    settings: dict[str, Any] | None = Field(default=None, description="Advanced-measurement style / statistics settings"),
    reach: Literal["enter", "leave"] | None = Field(default=None, description="`enter`: reads measurement and mode first; from OFF+SIMPle sends measurement ON then mode ADVanced, from ON+SIMPle only the mode step, each read back (ON+ADVanced: already there, nothing sent); `leave`: from ON+ADVanced sends mode SIMPle then measurement OFF, from ON+SIMPle only OFF, from OFF+ADVanced only mode SIMPle, each read back (OFF+SIMPle: already there). Alone in the call; any other starting state (enter from OFF+ADVanced, an unreadable mode) is refused with nothing sent"),
) -> dict[str, Any]:
    """Advanced measurement setup (mode ADVanced): read the items and statistics state, or configure item type,
    sources and on/off, statistics on/off and reset. Values are read with sds_measure_advanced_values. Verified on one unit
    (2026-12-09): items 3 and 4 were set, so any item 1-12 is allowed; the fifteen types PKPK, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS,
    FREQ, PER, RISE, FALL, PWID, NWID, DUTY; source1 C1 and C2 were set, any of C1-C4 that is on is allowed (C3 and C4 by extension);
    item on/off, statistics on/off and reset, with measurement ON and mode ADVanced; the item setters were observed with statistics ON
    and also OFF (2026-12-09 13:57: TYPE, SOUR1 and ON each read back). Items 1, 2 and 5-12 (2026-12-10): type FREQ, source1 C2 and on/off were set and read back. By extension, never sent: source1 C3 and C4. The result reads the touched
    items' enable, type and source1 back; `source2` is read for items 1, 2 and 12 only (the only items it was ever queried on) and is null with a note for the others.
    A reset only with statistics already on and not in the same call as a statistics switch. Other types (OVSP and ALL are not offered),
    source2 and any other state are refused as unverified with nothing sent; the style (M1 or M2, in `settings`) is sent only with
    measurement OFF.
    `reach` gets to and from the state the item setters need (measurement ON, mode ADVanced), each step sent only in a state it was observed in
    (one unit, 2026-12-09 and 2026-12-10). It reads `:MEAS?` and `:MEAS:MODE?` first. `enter`: from OFF+SIMPle it sends `:MEASure ON`, reads `:MEAS?`
    (must be ON), sends `:MEASure:MODE ADVanced`, reads `:MEAS:MODE?` (must be ADVanced); from ON+SIMPle (a unit that ignored the mode step, or a
    measurement left on) only the mode step; ON+ADVanced is already there and nothing is sent. `leave`: from ON+ADVanced it sends `:MEASure:MODE SIMPle`,
    reads it, sends `:MEASure OFF`, reads it; from ON+SIMPle only `:MEASure OFF`; from OFF+ADVanced only `:MEASure:MODE SIMPle`; OFF+SIMPle is already there.
    Every other start (`enter` from OFF+ADVanced, an unreadable mode) is refused with nothing sent. A step that does not read back as sent stops the sequence,
    and the error says exactly what was written, in order, and what measurement state and mode the unit reads then. `reach` goes alone in its call
    (with items, statistics, reset or settings it is refused, nothing sent). Statistics were not read or set in the 2026-12-10 run."""
    if reach is not None:
        alone = not (items or statistics is not None or reset_statistics or settings)
        return await _run(lambda s: s.advanced_reach(reach, alone=alone))
    return await _run(lambda s: s.advanced_config(items, statistics, reset_statistics, settings)
                      if (items or statistics is not None or reset_statistics or settings) else s.advanced_state())  # reads items 1, 2, 12


@mcp.tool(annotations=ACTION)
async def sds_measure_advanced_values(
    items: list[int] = Field(default_factory=lambda: [1], description="Items 1-12; an item must be on and of a type that was observed answering (see the description), otherwise it is refused as unverified"),
    stats: list[str] | None = Field(default=None, description="CURRent MEAN MAXimum MINimum STDev COUNt are all verified, with statistics on; with statistics off only P1 MEAN is asked"),
) -> dict[str, Any]:
    """Value of advanced measurement items (and optionally statistics), asked for only while measurement is on (with it
    off the item is reported under `skipped`: the unit answers a meaningless 0, no hang), in ADVanced mode, with the item on, ONE
    analog source that is on, no second source and an item type that was observed answering (PKPK, OVSP, MAX, MIN, AMPL, TOP, BASE,
    MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID, DUTY; one unit, 2026-12-09). Other types and items with a second source are refused
    as unverified. A value or statistic the unit answers with `****` (not measurable on the signal, e.g. a duty cycle on a flat
    input) is null with a note. Values were read on items 1-5 (item 5: value and all six statistics, 2026-12-10 11:47): items 6-12 are allowed by extension, never queried. With
    statistics switched off the unit answered the text OFF to P1 MEAN with P1 of type PKPK (observed once, no hang): that is
    reported as `statistics_off` with null values, and nothing else is asked with statistics off (P1 must be on and of type PKPK).
    Statistics are asked for after a 2 s settle wait."""
    return await _run(lambda s: s.advanced_values(items, stats))


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_cursors(
    enabled: bool | None = None,
    mode: Literal["TRACk", "MANual", "MEASure"] | None = None,
    axis: Literal["X", "Y", "XY"] | None = Field(default=None, description="With mode MANual"),
    source1: Literal["C1", "C2", "C3", "C4"] | None = None,
    source2: Literal["C1", "C2", "C3", "C4"] | None = None,
    x1: float | None = Field(default=None, description="Seconds (manual mode)"),
    x2: float | None = None,
    y1: float | None = Field(default=None, description="Volts (manual mode)"),
    y2: float | None = None,
) -> dict[str, Any]:
    """Cursor setup. With no arguments it reads the state (on/off and style; while on the mode, source 1 and, in TRACk and MEASure only, source 2).
    Observed on one unit (2026-12-09): `enabled` in any state; `mode` MANual with axis X, Y or XY, TRACk, and MEASure (set with measurement OFF only: refused
    with measurement on); `source1` in `MANual,XY` and `TRACk`; `source2` in `TRACk` only (silent, -200, in every MANual axis); `y1`/`y2` in `MANual,XY`
    only; `x1`/`x2` in `MANual,X` and `MANual,XY`, and `x1` only in `TRACk`. Anything outside those modes is refused with nothing sent. The mode a setting is
    judged on is the one in the same call, else the one read (cursors must be on); after a switch-on without a mode, an X position the mode does not allow is
    skipped (`positions_set` false, with a note). Values: sds_cursor_values. `:CURSor:SOURce2?` is not sent in the MANual modes (no reply and -200, seven queries and two sets,
    the unit alive). `:CURSor:MITem?` is never sent by any tool (every send hung the unit, five of five: four single sends, three with
    cursors off and one with cursors on, plus the 2026-12-07 sequence)."""
    return await _run(lambda s: s.cursor_config(enabled, mode, axis, source1, source2, x1, x2, y1, y2)
                      if any(v is not None for v in (enabled, mode, axis, source1, source2, x1, x2, y1, y2)) else s.cursor_state())


@mcp.tool(annotations=ACTION)
async def sds_cursor_values() -> dict[str, Any]:
    """Cursor values: x1, x2, xdel, ixdel (= 1/delta) and source1 in every mode, y1, y2 and ydel where the unit answers them, and source2 in TRACk and
    MEASure. Refused unless cursors are on, the mode is one of the five observed (`MANual,X`, `MANual,Y`, `MANual,XY`, `TRACk`, `MEASure`) and cursor
    source 1 is a channel that is on. y1, y2 and ydel are null in `MANual,X` (the unit answers `***` there); in TRACk and MEASure they are the trace values at the
    cursors; in MEASure x1 and x2 read 0. The driver reads `:CURSor?` itself before every cursor value query and
    sends nothing if cursors are not ON: with cursors off such a query gets no reply and an execution error (-200), costs a
    timeout and leaves the error in the queue, and the unit stays alive (X1?, X2?, XDELta?, IXDelta?, Y1?, 2026-12-09 15:08:20 to
    15:08:34). No confirmation is involved and none is accepted. `:CURSor:MITem?` is never sent (every send hung the unit, five of five: four single sends,
    three with cursors off and one with cursors on, plus the 2026-12-07 sequence), and `:CURSor:SOURce2?` is not sent in the MANual modes (no reply and
    -200, it only costs a timeout)."""
    return await _run(lambda s: s.cursor_values())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_reference(
    ref: Literal["A", "B", "C", "D"] | None = None,
    scale: float | None = None, position: float | None = None, label: bool | None = None,
    label_text: str | None = None,
    save_from: Literal["C1", "C2", "C3", "C4"] | None = Field(default=None, description="Save this channel (must be on) as the reference"),
) -> dict[str, Any]:
    """Reference waveforms A-D: read all four (no arguments) or change one (scale, position, label, or save a channel into it).
    `label_text` is printable ASCII without ; ? ' or " (refused, nothing sent). Only reading works today: every change is
    refused as unverified on this unit."""
    return await _run(lambda s: s.reference_config(ref, scale=scale, position=position, label=label,
                                                   label_text=label_text, save_from=save_from)
                      if ref else s.reference_state())


@mcp.tool(annotations=ACTION)
async def sds_mask_counts() -> dict[str, Any]:
    """Mask test pass/fail counts: `counts` is {fail, pass, total} as integers (the unit answers `FAIL,n,PASS,n,TOTAL,n`, observed
    with the mask test on, one unit, 2026-12-09) and `raw` the text; another shape comes back raw with a note. Refused unless mask
    test is on (with it off the unit answers the stale counts of the earlier run, 2026-12-09 15:08:07) and its source channel is on. Start and stop the test with sds_mask_test (`operate`,
    verified only with the mask test already on); creating a mask is sds_mask_create (one margin pair only, no read-back)."""
    return await _run(lambda s: s.mask_counts())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_mask_create(x_margin: float = Field(ge=0.08, le=4.0), y_margin: float = Field(ge=0.08, le=4.0)) -> dict[str, Any]:
    """Create the mask from the current trace with the given horizontal and vertical margins (divisions). Mask test must be on. Sent once on this unit
    with margins 0.50,0.50 (2026-12-09 15:35:52) and no read-back exists (no query shows the mask): only those margins are allowed, any other is
    refused as unverified, and the result says the mask was sent, not verified by read-back."""
    return await _run(lambda s: s.mask_create(x_margin, y_margin))


@mcp.tool(annotations=ACTION)
async def sds_search_results(include_event: bool = Field(default=False, description="Also the central event index (verified with the acquisition STOPPED in EDGE mode; refused while it is running, the tool does not stop it)")) -> dict[str, Any]:
    """Search event count and, with include_event, the central event index (verified in EDGE mode, the event index with the
    acquisition stopped: one unit, 2026-12-09); refused unless search is on and its source channel is on."""
    return await _run(lambda s: s.search_results(include_event=include_event))


@mcp.tool(annotations=ACTION)
async def sds_history_frames(frame: int | None = Field(default=None, ge=1), timestamp: bool = True) -> dict[str, Any]:
    """Current history frame (optionally select one; frames 1, 24 and 48 were set live on a unit with 48 frames, a frame the unit
    clips is reported in `notes`) and its acquisition timestamp (`time` HH:MM:SS.uuuuuu, `time_raw` as the unit sends it:
    `HH: MM: SS. uuuuuu`); refused unless history is on.
    The queries were verified with the acquisition stopped. Already stopped (Stop, FStop): read and left stopped. Running in AUTO or
    NORMal (sequence mode off): stopped first, the stop confirmed by a status read, and set running again only if the status reads
    stopped right before the run (otherwise `warnings` says what it read; if the stop did not take, the call is an error and nothing
    was read or run). Any other running state (armed SINGle, forced trigger, roll, sequence mode) and an unknown status are refused
    before any stop. Never a run after a missed reply or a transport error: it is then left stopped and the error is returned (if it is
    only the status read right before the run that fails, and the unit is not found hung, the data are returned and `warnings` says
    that no run was sent). The stop is recorded on disk first; if that record is unreadable or cannot be written the call is refused
    while the acquisition is running (sds_control stop first, or see `leftover` in sds_status)."""
    return await _run(lambda s: s.history_frames(frame, timestamp))


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_save_setup(slot: int = Field(ge=1, le=10), confirm: bool = False) -> dict[str, Any]:
    """Save the current setup to internal slot 1-10, overwriting it. Needs confirm=true. Unverified on this unit: currently refused, nothing is sent."""
    return await _run(lambda s: s.save_setup(slot, confirm=confirm))


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_recall_setup(slot: int = Field(ge=1, le=10), confirm: bool = False) -> dict[str, Any]:
    """Replace the current setup with internal slot 1-10. Needs confirm=true. Unverified on this unit: currently refused, nothing is sent."""
    return await _run(lambda s: s.recall_setup(slot, confirm=confirm))


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_save_waveform(source: Literal["C1", "C2", "C3", "C4"], name: str,
                            format: Literal["bin", "csv", "ref"] = "bin", confirm: bool = False) -> dict[str, Any]:
    """Save a channel's waveform to the scope's internal storage as local/<name>.<format> (never USB or network
    paths). May overwrite a file of that name: needs confirm=true. Unverified on this unit: currently refused, nothing is sent. Use sds_waveform to get data to the host."""
    return await _run(lambda s: s.save_waveform(source, name, format, confirm=confirm))


@mcp.tool(annotations=READ_ONLY)
async def sds_clock() -> dict[str, Any]:
    """The scope's date (YYYYMMDD) and time (HHMMSS)."""
    return await _run(lambda s: s.clock())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_set_clock() -> dict[str, Any]:
    """Set the scope's clock to this computer's current local time. The firmware has no time-zone command (it is a
    front-panel setting only): the tool writes the date (`:SYSTem:DATE`) and the time (`:SYSTem:TIME`) exactly as
    given, so the result is this computer's wall-clock time. Returns the time before and after."""
    return await _run(lambda s: s.set_clock())


@mcp.tool(annotations=SAFE_CHANGE)
async def sds_release_panel() -> dict[str, Any]:
    """Give the front panel and touch screen back if the remote lock is ON (a red 'Remote' label; `sds_status` and `sds_identify`
    show it under `panel`). Sends `:SYSTem:REMote OFF` only when the lock reads ON, reads it back and reports. It never sends
    REMote ON or any touch setting. Why the lock comes on is unknown (it was on for hours with no client ever setting it); nothing
    releases it automatically."""
    return await _run(lambda s: s.release_panel())


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_self_cal_start(confirm: bool = False, inputs_disconnected: bool = False, quiet_s: float = 900.0) -> dict[str, Any]:
    """START self-calibration and return at once. The scope then ignores SCPI for minutes, so EVERY other tool refuses (nothing
    is sent) until sds_self_cal_finish has closed the calibration out; the calibration is recorded in its own file next to the
    lock, so the refusal also holds across MCP servers and CLI runs that use the same SDS2354XHD_LOCK path (others are not stopped).
    The refusal fails closed: only the absence of that file opens it.

    Needs `confirm=true` AND `inputs_disconnected=true`, which you may only pass after the owner has confirmed that every input
    and the probe compensation output are disconnected and the scope has been warm for at least 30 minutes. Refused unless every
    channel reads 1 MOhm, the error queue is empty, no calibration is recorded and the record can be written.

    Observed on this unit (inputs open): the command was accepted with no reply and the scope answered again after a 900 s quiet
    period; one of the two runs, on a healthy warm unit, was seen to finish in about 6 minutes or less (one observation).
    `quiet_s` (default 900, minimum 300; 300 s is probably shorter than a calibration takes) is how long to leave the scope
    completely alone before calling sds_self_cal_finish. The status query `:SYSTem:SELFCal?` is never sent, by any tool or raw path: it may start a second
    calibration."""
    return await _run(lambda s: s.self_cal_start(confirm=confirm, inputs_disconnected=inputs_disconnected, quiet_s=quiet_s,
                                                 deadline_s=max(1800.0, quiet_s + 900.0)))


@mcp.tool(annotations=ACTION)
async def sds_self_cal_finish(clear: bool = False, owner_checked_screen: bool = False) -> dict[str, Any]:
    """Close a self-calibration out. Call it after the quiet period given by sds_self_cal_start (before that it refuses, sends
    nothing and does not even open the USB device). It writes ONE `*IDN?` and waits for the answer (normally at once; if the
    scope is still busy it blocks until at most 1800 s after the start, with nothing aborted or retried), the reply must be this
    unit's identity, then it reads the error queue, removes the record so the other tools work again, and reads the remote
    lock: if it is ON it SENDS `:SYSTem:REMote OFF` (and reads it back), so the finished dialog can be dismissed by touch.

    Completion is INFERRED from `*IDN?` answering and an empty error queue; the scope is never asked for its calibration status.
    The scope shows a 'Self Cal finished' dialog that needs a touch or key at the front panel; it answers SCPI while that
    dialog is up. A record whose start command was still being sent when its process ended is reported as UNKNOWN, never as
    finished. If the scope does not answer by the deadline this raises and every tool keeps refusing. The record is moved to phase
    `asking` before the `*IDN?` goes out: a close-out that was interrupted or killed after that is NOT repeated (no second `*IDN?` to a
    scope that may still be calibrating); this tool then refuses and the person at the instrument has to look at the screen.

    `clear` is NOT a way to get past a refusal. It exists only for the person at the instrument, after they have looked at the scope's
    screen and confirmed that no calibration is in progress; it needs `owner_checked_screen=true` (never set it yourself) and is
    refused while the calibration may still be running (before the deadline). It sends nothing, so it also works while the server
    is latched; run sds_health_check afterwards."""
    if clear:
        def _clear():
            try:
                return selfcal_mod.clear_record(owner_checked_screen)
            except SdsError as e:
                raise ToolError(str(e)) from e

        return await anyio.to_thread.run_sync(_clear)

    def _finish():
        with session(selfcal="finish") as scope:
            return scope.self_cal_finish()

    return await anyio.to_thread.run_sync(_finish)


@mcp.tool(annotations=ACTION)
async def sds_clear_sweeps() -> dict[str, Any]:
    """Clear the accumulated sweeps (persistence, averaging) and restart the acquisition statistics. Unverified on this unit: currently refused, nothing is sent."""
    return await _run(lambda s: s.clear_sweeps())


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_wavegen(
    waveform: Literal["SINE", "SQUARE", "RAMP", "PULSE", "NOISE", "DC"] | None = None,
    frequency_hz: float | None = Field(default=None, gt=0, le=1e6),
    amplitude_vpp: float | None = Field(default=None, gt=0, le=5.0),
    offset_v: float | None = Field(default=None, ge=-2.5, le=2.5),
    output: bool | None = Field(default=None, description="Switch the generator output on or off"),
    load: Literal["HZ", "50"] = "HZ",
    confirm_output_load: bool = Field(default=False, description="Required to switch the output ON: only after the user confirmed what is connected to it"),
) -> dict[str, Any]:
    """Waveform generator (answers SDG-style commands although *OPT? lists no option; whether it is licensed or
    usable on this unit is unverified). No arguments: report its state, which is all that works now: every set
    command, output OFF included, is refused until the generator has been verified. When enabled later:
    amplitude is limited to 5 Vpp (2.5 Vpp with a 50 ohm load setting) and switching the output on needs
    confirm_output_load=true."""
    return await _run(lambda s: s.wavegen_config(waveform=waveform, frequency_hz=frequency_hz, amplitude_vpp=amplitude_vpp,
                                                 offset_v=offset_v, output=output, load=load,
                                                 confirm_output_load=confirm_output_load)
                      if any(v is not None for v in (waveform, frequency_hz, amplitude_vpp, offset_v, output)) else s.wavegen_status())


# ------------------------------------------------------------------ captures
@mcp.tool(annotations=FILE_WRITE)
async def sds_screenshot(
    path: str | None = Field(default=None, description="Also save the PNG here, inside the data directory "
                                                      "(a relative path is taken inside it; existing files are never replaced)"),
    return_image: bool = True,
) -> list[Image | str]:
    """Capture the screen. Returns the PNG as image content (unless return_image is
    false) and, if `path` is given, also saves it there (a new file inside the data
    directory; an existing file is never replaced: choose another path or omit it). With
    return_image=false and no `path` the PNG is saved to a new timestamped file in the
    data directory, and its path is returned in `saved_to` (a screenshot is never captured
    and thrown away). Takes about two seconds."""
    save = path is not None or not return_image
    if save:
        _precheck(resolve_output, path, "screenshot", "png")  # refuse a bad or existing path before anything is sent to the scope
    def act(s: Scope):
        png = s.screenshot()
        info: dict[str, Any] = {"bytes": len(png)}
        if save:
            info["saved_to"] = str(save_png(png, path))
        return png, info
    png, info = await _run(act)
    out: list[Image | str] = []
    if return_image:
        out.append(Image(data=png, format="png"))
    out.append(json.dumps(info))
    return out


@mcp.tool(annotations=FILE_WRITE)
async def sds_waveform(
    source: Literal["C1", "C2", "C3", "C4"] = "C1",
    width: Literal["BYTE", "WORD"] = Field(
        default="BYTE", description="BYTE = 8-bit samples (fast); WORD = 16-bit words carrying the full 12-bit resolution"),
    start: int = Field(default=0, ge=0, description="First point index"),
    points: int | None = Field(default=None, ge=1, description="Number of points (default: the whole record)"),
    path: str | None = Field(default=None, description="Data file inside the data directory (a relative path is taken "
                                                      "inside it; existing files are never replaced); default is a new timestamped file. "
                                                      "The metadata goes to <file>.json"),
    format: Literal["csv", "npy"] = "csv",
    preview_points: int = Field(default=0, ge=0, le=500, description="Also return up to this many [time, volts] pairs"),
    stop_first: bool = Field(default=False, description="Stop the acquisition first and leave it stopped. (Without it a RUNNING AUTO/NORMal "
                                                       "acquisition is stopped for the read and set running again.)"),
    check_acquisition: bool = Field(default=True, description="Check that the scope is acquiring and say so in the result (acquiring, live_data)"),
) -> dict[str, Any]:
    """Read a channel's waveform memory. No waveform command is sent unless the unit reads stopped at that moment: on the one unit tried
    (one firmware, one signal, one timebase), a waveform fetch of a running acquisition left it unable to acquire after the next stop and run, until a
    power cycle, 4 of 4 (docs/protocol-notes.md, "Dead acquisition"). So the status is read first and no waveform command goes out unless it reads
    Stop/FStop at that moment (read again before the size query, the pointer settings, the preamble, every data page and the pointer restore after the
    last page; if it no longer reads stopped the read is abandoned there, nothing more is sent and no run). Already stopped = read and leave it stopped; running in AUTO or
    NORMal trigger mode = the driver stops it, confirms the stop, reads (any page count) and sets it running again, and the result's `notes` say so
    and whether the acquisition restarted (a warning if it stayed Arm: not seen to restart, as the dead state looked at 200 us/div; never
    set running again after a missed reply, a transport error or an interrupt: it is then left stopped and the error says so; nor when the pointer restore could not be confirmed or its read-back met a status that is not Stop/FStop: the result then says whether the unit runs is not known, or is left as the unit has it); any other running state
    (SINGle armed, forced, roll), sequence mode ON while running (untested), or a status the driver does not know (empty, garbled) = refused before anything is
    sent: stop it first (stop_first=true, or sds_control stop) or wait for the single to complete. Cost of a read of a RUNNING acquisition: the acquisition
    restarts (the counter and any averaging start over; in NORMal trigger mode there is a blind window for the length of the read); to read several
    times from one frozen record use stop_first=true and then sds_control run. The stop is recorded on disk before it is sent, so sds_status can later say that the driver left the acquisition
    stopped; if that record is unreadable or cannot be written the read of a running acquisition is refused (use
    stop_first=true, or see `leftover` in sds_status). The result has `acquiring` and `live_data` at the top level (see sds_status;
    `live_data: false` means the scope was running but not acquiring, so the record may be old). The samples are saved to a file
    (CSV of time and volts, or NPY of raw codes, each with a JSON metadata file)
    and never returned inline: the result has the file paths, sample count and
    rate, time and voltage scaling, min/max/mean/rms/peak-to-peak and an
    optional small decimated preview. Records can be millions of points; CSV is
    limited to 5 million points (use npy). The channel must be on. New files only: an
    existing data file or metadata file is never replaced (choose another path or omit it);
    this is checked before anything is sent to the scope."""
    # refuse a bad path, an existing data file or an existing metadata file BEFORE anything is sent to the scope (nothing is stopped for a
    # save that cannot happen)
    _precheck(check_waveform_output, path, f"waveform-{source}", format)
    def act(s: Scope):
        limit = CSV_MAX_POINTS if format == "csv" else None
        wf = s.fetch_waveform(source, width=width, start=start, points=points, stop_first=stop_first,
                              max_points=limit, check_acquisition=check_acquisition)
        files = save_waveform(wf, path, format)
        meta = wf.metadata()
        out = {
            "source": wf.source, "width": wf.width, "points": wf.count, "start_index": wf.start,
            "sample_rate_hz": wf.sample_rate, "dt_s": wf.dt, "t0_s": wf.t0,
            "stats_volts": meta["stats"], "files": files, "acquiring": wf.acquiring, "live_data": wf.live_data,
            "warnings": wf.warnings, "notes": wf.notes,
        }
        if preview_points:
            out["preview"] = {"columns": ["time_s", "volts"], "rows": wf.preview(preview_points)}
        return out
    return await _run(act)


# --------------------------------------------------------------------- raw
@mcp.tool(annotations=ACTION)
async def sds_raw_query(
    command: str = Field(description="One SCPI query ending in '?', e.g. :TIM:SCAL?"),
    timeout_s: float = Field(default=5.0, ge=1, le=30),
) -> dict[str, Any]:
    """Send one SCPI query from a short allow-list of state and setting queries
    (the ones seen answered). Results, lists, statistics, binary replies and every other
    query not on the list are refused. A `WAVeform:` query is sent only while the unit reads Stop or FStop (the driver reads
    the status first; a waveform fetch of a running acquisition has left this unit unable to acquire). Of the cursor queries only `:CURSor?`, `TAGStyle?`, `XREFerence?` and
    `YREFerence?` (answered with cursors off) are allowed; every cursor VALUE query
    (`MODE?`, `SOURce1/2?`, `X1?` `X2?` `XDELta?` `Y1?` `Y2?` `YDELta?`) is refused here, as
    any query never seen answered is (use `sds_cursor_values`), and `:CURSor:IXDelta?` and
    `:CURSor:MITem?` are refused by name. The query must be one line of printable ASCII.
    The DVM, counter and edge-level readings are allowed, but are checked automatically and
    refused when their source channel is off (never tried: the value would be stale or meaningless) or the trigger type is
    not EDGE/PULSe (edge level: under other types the unit answers the stored edge level, which is not the trigger in force). This tool is not
    marked read-only because two allow-listed queries change instrument state: `:SYSTem:ERRor?`
    pops the error queue (which the driver's setter confirmation and its hang check depend on)
    and `*ESR?` clears the event status register. The reply is cut at 8000 characters."""
    def act(s: Scope):
        text = s.raw_query(command, timeout=timeout_s)
        cut = len(text) > RAW_REPLY_LIMIT
        return {"command": command, "reply": text[:RAW_REPLY_LIMIT], "truncated": cut}
    return await _run(act)


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_raw_write(command: str = Field(description="One SCPI command, not a query, e.g. :TIM:SCAL 1e-6")) -> dict[str, Any]:
    """Send one SCPI command that is not a query. Only the setters on a short allow-list are
    sent: *CLS; channel settings except impedance; acquisition type, memory depth, interpolation and sequence; timebase;
    trigger mode, type, run, stop and the edge level, slope, coupling and hold-off; DVM and counter on/off and mode;
    measurement on/off and the simple items; the waveform start, points and width pointers (sent only while the unit reads
    Stop or FStop: the status is read first); the buzzer. Everything else is refused, among it the input impedance (50 ohm
    goes only through sds_set_channel, with confirmation), every source selection,
    display, math, decode, search, history, mask test, autoset, reset, recall, save, other system settings, network,
    firmware and the legacy command dialect. The error queue
    is checked afterwards and any entry is reported as an error. Prefer the
    specific tools."""
    def act(s: Scope):
        s.raw_write(command)
        return {"command": command, "ok": True}
    return await _run(act)


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_reset(confirm: bool = False) -> dict[str, Any]:
    """Factory reset (`*RST`): discards the user's whole setup. Ask first and
    pass confirm=true. Returns the snapshot afterwards."""
    def act(s: Scope):
        s.reset(confirm=confirm)
        return s.snapshot()
    return await _run(act)


@mcp.tool(annotations=DESTRUCTIVE)
async def sds_recall_default(confirm: bool = False) -> dict[str, Any]:
    """Recall the factory default setup (`:RECall:FDEFault`): discards the user's
    setup. Ask first and pass confirm=true. Returns the snapshot afterwards."""
    def act(s: Scope):
        s.recall_factory_default(confirm=confirm)
        return s.snapshot()
    return await _run(act)


def _start_exit(signum: int) -> None:
    threading.Thread(target=_exit_after_idle, args=(signum,), name="sds-stop", daemon=True).start()


def main() -> None:
    # The handlers are installed here, by the entry point, and nowhere else (docs/safety.md, "Signals"). They only record the signal
    # and start `_exit_after_idle`; the in-flight call stops at its next checkpoint. Installing our own SIGINT handler also keeps the
    # asyncio runner from installing its own (it only does so over the default one), which cancelled the main task but left the
    # process waiting on the stdin reader thread.
    with signals.installed("flag", on_request=_start_exit):
        mcp.run("stdio")


if __name__ == "__main__":
    main()

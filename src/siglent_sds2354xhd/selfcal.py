"""Self-calibration (`:SYSTem:SELFCal`), the one operation that makes the scope unreachable for minutes.

What was observed on this unit (docs/protocol-notes.md): with every input open the command was accepted without any reply, the
scope then answered `*IDN?` again after the 900 s quiet period (nothing is sent during it), the error queue was empty and no setting
had changed. On a second run, on a healthy warm unit, the person at the screen saw it finish in about 6 minutes or less (one
observation; the 300 s minimum quiet period is probably shorter than that). The scope showed a "Self Cal finished" dialog that wants a touch or key at the panel,
and it answered SCPI while that dialog was still up. The status query `:SYSTem:SELFCal?` was NEVER sent (the guide's own example
text blurs the command and the query form, and the same header might start a second calibration): it is refused everywhere.

Shape (an MCP call must not block for 15 minutes):
  start   preconditions, write the CALIBRATION RECORD (phase "sending"), send the command ONCE, record phase "sent", return at once.
  (quiet) NO USB traffic at all. Every other tool and CLI run (using the same lock path) refuses, see `scope.connect`.
  finish  after the quiet period: the record goes to phase "asking" (BEFORE the question is sent: a finish that is cut off after that
          is never followed by a second `*IDN?`), then ONE `*IDN?` written with a deadline-derived timeout and ONE patient read (no abort, no clear, no
          recovery, no latch for silence before the deadline), then the error queue, then the record is removed.
`self_calibrate` runs both in one process for the CLI (holds the lock for the whole time, sleeping in between).

THE RECORD is its own file, `<lock path>.selfcal`, deliberately NOT part of the settle state: it is written once (atomic, fsync-ed, read
back), changes phase only by whole-file atomic replacement, and is judged only by its own content. FAIL CLOSED: the only "no
calibration" state is that the file does not exist. A file that is there but not clean (not a regular file of ours, hard-linked,
oversized, corrupt, odd phase or numbers) refuses everything. Clock steps cannot open the gate: the time since the start is the
SMALLER of the wall-clock time and the monotonic time since the start (a forward wall step cannot end the quiet period early; a backward
one only lengthens it; if the monotonic clock went backwards, i.e. a reboot, the wall clock alone is used; host sleep stalls the
monotonic clock, which also only lengthens the wait).

Releasing a stuck record (`clear_record`) needs the person at the instrument: it is refused while the calibration may still be running
(before the deadline) and always requires `owner_checked_screen=True`. It sends nothing, so it also works while the MCP server is latched.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import subprocess
import tempfile
import time
from typing import Any, Callable

from .transport import usb_hint
from .errors import InstrumentUnresponsive, NoReply, NotAllowed, ScopeError
from .state import SharedState, lock_path

COMMAND = ":SYSTem:SELFCal"  # a set with no argument and no reply. The `?` form is never sent.
QUIET_S = 900.0  # the only figure proven on this unit: the scope answered again before this
MIN_QUIET_S = 300.0
DEADLINE_S = 1800.0  # from the start command
MAX_DEADLINE_S = 3600.0
MAX_QUIET_S = MAX_DEADLINE_S - 900.0
LATE_CHECK_S = 60.0  # the window used when finish is called after the deadline (the unit has finished or is stuck)
RECORD_SUFFIX = ".selfcal"
MAX_BYTES = 4096
ABSENT, OK, ODD = "absent", "ok", "odd"
# `asking`: the close-out `*IDN?` is being sent (written BEFORE it goes out). A finish that finds it does not know whether an earlier
# finish sent its `*IDN?` (it was interrupted or killed): it is read like `unanswered`, so no second `*IDN?` is ever sent.
SENDING, SENT, ASKING, UNANSWERED = "sending", "sent", "asking", "unanswered"
PHASES = (SENDING, SENT, ASKING, UNANSWERED)
# (record path, started_at) of calibrations this process has already given up on: a second finish must not send another `*IDN?` even if
# the record could not be rewritten as `unanswered`
_NO_SECOND_IDN: set[tuple[str, float]] = set()
_BOOT: list[str | None] = []

INFERENCE = ("Completion is INFERRED from `*IDN?` answering again and an empty error queue; the scope was not asked for its "
             "calibration status (`:SYSTem:SELFCal?` was never sent: the guide blurs the command and query forms, and the query might "
             "start a second calibration). The scope shows a 'Self Cal finished' dialog that needs a touch or a key at the front panel, "
             "and it answers SCPI while that dialog is still up: the person at the instrument should look at the screen.")
OWNER = ("Only the person at the instrument can release it: they must look at the scope's screen and confirm that it shows no "
         "calibration in progress (and may need to replug the USB cable or power-cycle first). Do not set owner_checked_screen yourself.")


# ------------------------------------------------------------------------------------------------ clocks
def monotonic() -> float:
    """Monotonic seconds that keep counting while the host sleeps, where the platform has such a clock (Linux CLOCK_BOOTTIME; macOS
    CLOCK_MONOTONIC, unlike `time.monotonic()` there, which stalls in sleep)."""
    for name in ("CLOCK_BOOTTIME", "CLOCK_MONOTONIC"):
        c = getattr(time, name, None)
        if c is not None:
            try:
                return time.clock_gettime(c)
            except OSError:
                pass
    return time.monotonic()


def boot_id() -> str | None:
    """An identifier of the current boot (Linux `boot_id`, macOS `kern.bootsessionuuid`; NOT `kern.boottime`, which the OS shifts when
    the wall clock is set), or None where there is none. Monotonic readings are comparable only within one boot."""
    if not _BOOT:
        val = None
        try:
            with open("/proc/sys/kernel/random/boot_id") as f:
                val = f.read().strip() or None
        except OSError:
            pass
        if val is None:
            try:
                val = subprocess.run(["sysctl", "-n", "kern.bootsessionuuid"], capture_output=True, text=True, timeout=2).stdout.strip() or None
            except (OSError, subprocess.SubprocessError):
                val = None
        _BOOT.append(val)
    return _BOOT[0]


# ------------------------------------------------------------------------------------------------ the record file
def record_path() -> str:
    return lock_path() + RECORD_SUFFIX


def read_record(path: str | None = None) -> tuple[str, dict[str, Any] | None]:
    """("absent", None) | ("ok", record) | ("odd", None). Only a file that does not exist is "absent"; everything else that is not a
    clean, owned, regular, small, un-linked, well-formed file is "odd". Never blocks, never raises."""
    path = path or record_path()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ABSENT, None
    except OSError:
        return ODD, None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > MAX_BYTES or st.st_nlink != 1:
            return ODD, None
        raw = os.read(fd, MAX_BYTES + 1)
    except OSError:
        return ODD, None
    finally:
        os.close(fd)
    if len(raw) > MAX_BYTES:
        return ODD, None
    try:
        d = json.loads(raw)
        if not isinstance(d, dict) or d.get("phase") not in PHASES:
            return ODD, None
        out: dict[str, Any] = {"phase": d["phase"]}
        for k in ("started_at", "quiet_s", "deadline_s"):
            v = d[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                return ODD, None
            out[k] = float(v)
        m = d.get("started_mono")
        if m is not None:
            if isinstance(m, bool) or not isinstance(m, (int, float)) or not math.isfinite(m):
                return ODD, None
            m = float(m)
        out["started_mono"] = m
        if out["quiet_s"] <= 0 or out["deadline_s"] < out["quiet_s"]:
            return ODD, None
        idn = d.get("idn_sha")
        out["idn_sha"] = idn if isinstance(idn, str) else None
        boot = d.get("boot")
        out["boot"] = boot if isinstance(boot, str) else None
        return OK, out
    except (ValueError, KeyError, TypeError):
        return ODD, None


def write_record(rec: dict[str, Any], path: str | None = None) -> bool:
    """Replace the record atomically (mkstemp in the same directory, fsync, rename, fsync of the directory) and READ IT BACK. False
    if any step failed or the read-back differs. Never merges: the whole record is written."""
    path = path or record_path()
    directory = os.path.dirname(path) or "."
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".sds2354xhd-selfcal-", dir=directory)
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = None
        dfd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except (OSError, ValueError):
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    status, back = read_record(path)
    return status == OK and all(back.get(k) == rec.get(k) for k in ("phase", "started_at", "quiet_s", "deadline_s"))


def elapsed(rec: dict[str, Any], wall: float, mono: float) -> float:
    """Seconds since the start, read conservatively: the smaller of the wall and the monotonic elapsed time (never negative). The
    monotonic clock is believed only within the boot that made the record: a record written in another boot (different boot id) is
    read by the wall clock alone, so a reboot cannot make the elapsed time look shorter than it is. Without a boot id on either side
    the monotonic clock is believed unless it ran backwards. The monotonic clock counts through host sleep (`monotonic()`)."""
    w = wall - rec["started_at"]
    m = rec.get("started_mono")
    if m is not None:
        recorded, current = rec.get("boot"), boot_id()
        if recorded is not None and current is not None:
            if recorded == current:
                w = min(w, mono - m)
        elif mono >= m:
            w = min(w, mono - m)
    return max(0.0, w)


# ------------------------------------------------------------------------------------------------ messages
def refusal(status: str, rec: dict[str, Any] | None, el: float = 0.0) -> str:
    """Why every other tool refuses while a calibration is recorded (never points at `clear` while it may still be running)."""
    if status == ODD:
        return ("a self-calibration record exists but is not readable as one, so a calibration may be running and nothing is sent. "
                + OWNER + " Then sds_self_cal_finish(clear=true, owner_checked_screen=true).")
    assert rec is not None
    if rec["phase"] == ASKING:
        return ("a self-calibration close-out was cut off (interrupted or killed) while it was asking the scope `*IDN?`: whether that "
                "question went out and whether the scope answered is UNKNOWN, and no second `*IDN?` is sent to a scope that may "
                "still be calibrating. " + OWNER + " Then sds_self_cal_finish(clear=true, owner_checked_screen=true) (refused until "
                "the calibration's deadline has passed); sds_health_check afterwards.")
    if rec["phase"] == UNANSWERED:
        return ("self-calibration was started but its close-out got no usable answer (silence to the deadline, a reply that was not "
                "this unit's, or a USB error during the close-out). "
                + OWNER + " Then sds_self_cal_finish(clear=true, owner_checked_screen=true); sds_health_check afterwards.")
    wait = max(0.0, rec["quiet_s"] - el)
    when = f"the earliest check is in {wait:.0f} s" if wait > 0 else "the quiet period is over: call sds_self_cal_finish"
    sending = (" (the start command was still being sent when the record was last updated: whether the scope received it is UNKNOWN)"
               if rec["phase"] == SENDING else "")
    return (f"self-calibration is in progress{sending} (started {el:.0f} s ago; the scope ignores SCPI meanwhile and nothing may be "
            f"sent): {when}. Use sds_self_cal_finish; no other tool works until it has closed the calibration out.")


def gate() -> None:
    """Refuse (no USB traffic, nothing opened) while a calibration is recorded. FAIL CLOSED: only the absence of the record file opens it."""
    status, rec = read_record()
    if status == ABSENT:
        return
    raise ScopeError(refusal(status, rec, elapsed(rec, time.time(), monotonic()) if rec else 0.0))


def precheck_finish(wall: float, mono: float) -> None:
    """Before the finishing session opens USB: is there anything to finish, and is the quiet period over?"""
    status, rec = read_record()
    if status == ABSENT:
        raise ScopeError(NOTHING)
    if status == ODD or rec["phase"] in (UNANSWERED, ASKING):
        raise ScopeError(refusal(status, rec))
    el = elapsed(rec, wall, mono)
    if el < rec["quiet_s"]:
        raise ScopeError(f"too early: the quiet period ends in {rec['quiet_s'] - el:.0f} s. Nothing was sent and no USB device was opened.")


NOTHING = "no self-calibration is in progress, so there is nothing to finish (the record is not set)"
USB_ERROR_NOTE = ("the self-calibration close-out failed with a USB error {what}: it is recorded as UNANSWERED (not as cut off), so no "
                  "second `*IDN?` is sent and every tool keeps refusing. " + OWNER + " Then "
                  "sds_self_cal_finish(clear=true, owner_checked_screen=true), which is not held back to the deadline for this "
                  "state; sds_health_check afterwards.")


def clear_record(owner_checked_screen: bool = False, wall: float | None = None, mono: float | None = None) -> dict[str, Any]:
    """Remove the record WITHOUT any USB traffic (no scope, no session). Needs `owner_checked_screen=True` (the person at the
    instrument has looked at the screen) and is refused while the calibration may still be running (before the deadline)."""
    wall = time.time() if wall is None else wall
    mono = monotonic() if mono is None else mono
    status, rec = read_record()
    if status == ABSENT:
        raise ScopeError(NOTHING)
    if not owner_checked_screen:
        raise NotAllowed("refused: clearing the record needs the person at the instrument to look at the scope's screen first and "
                         "pass owner_checked_screen=true (do not set it yourself). While a calibration may be running nothing "
                         "can clear it.")
    if status == ODD:
        # nothing can be read from it, so its age is taken from the file's last-modified time: not before MAX_DEADLINE_S have passed
        try:
            age = wall - os.lstat(record_path()).st_mtime
        except OSError:
            age = 0.0
        if age < MAX_DEADLINE_S:
            raise NotAllowed(f"refused: the record cannot be read and was last written {max(age, 0):.0f} s ago, so it may belong to a "
                             f"calibration that is still running; nothing can clear it before {MAX_DEADLINE_S:.0f} s after it was written. "
                             "Do not set owner_checked_screen yourself.")
    if status == OK and rec["phase"] in (SENDING, SENT, ASKING):
        el = elapsed(rec, wall, mono)
        if el < rec["deadline_s"]:
            raise NotAllowed(f"refused: the calibration may still be running ({rec['deadline_s'] - el:.0f} s to the deadline). "
                             "Use sds_self_cal_finish (it waits out the quiet period); nothing can clear the record before the deadline.")
    try:
        os.unlink(record_path())
    except OSError as e:
        raise ScopeError(f"the record could not be removed ({e.strerror}): see docs/mcp-tools.md for the recovery") from e
    marked = False
    try:  # a calibration may have changed what the readings mean: the settle state must say "changed just now" (best effort; a failed
        marked = SharedState().update(changed_at=wall)  # write is remembered per path and makes measurements unsettled anyway)
    except Exception:  # noqa: BLE001
        pass
    return {"cleared": True, "usb_traffic": False, "settle_state_marked": marked,
            "note": "The record was removed without any USB traffic: the tools work again. Run sds_health_check next."}


# ------------------------------------------------------------------------------------------------ the driver side
def _parse_idn(text: str) -> bool:
    parts = [p.strip() for p in text.split(",", 3)]
    return len(parts) == 4 and "siglent" in parts[0].lower() and "SDS" in parts[1].upper()


def _over_lan(scope) -> bool:
    return scope.transport.name == "lan"  # `SocketTransport` is the only transport called "lan"; reading the name sends nothing


class SelfCalMixin:
    """Mixed into `Scope`; needs `query`, `drain_errors`, `_send`, `_mark_changed`, `wallclock`, `monoclock`, `sleep`, `transport`."""

    def _clocks(self) -> tuple[float, float]:
        return self.wallclock(), self.monoclock()

    def self_cal_start(self, confirm: bool = False, inputs_disconnected: bool = False, quiet_s: float = QUIET_S,
                       deadline_s: float = DEADLINE_S) -> dict[str, Any]:
        """Start self-calibration and return at once. Needs `confirm` AND the caller's statement that every input and the probe
        compensation output are disconnected. Refused unless every channel reads 1 MOhm, the error queue is empty, no calibration
        record exists and this one can be written (atomically, fsync-ed) and read back BEFORE the command is sent."""
        self._require_verified("system.self_calibrate")
        if _over_lan(self):
            # a refusal only (nothing is sent): the close-out is USB only (`connect`), and a socket idle for 15+ minutes while the unit is
            # busy was never observed (the longest idle seen over the LAN was 60 s)
            raise NotAllowed("self-calibration is refused over the LAN: its close-out is USB only and was never tried over a socket. "
                             "Nothing was sent; start it over USB" + usb_hint(self.selected_by))
        if not confirm:
            raise NotAllowed("self-calibration makes the scope ignore everything for minutes: pass confirm=true")
        if not inputs_disconnected:
            raise NotAllowed("self-calibration needs EVERY input and the probe compensation output disconnected: pass "
                             "inputs_disconnected=true only after the owner has confirmed it (and a warm-up of at least 30 minutes)")
        if not (isinstance(quiet_s, (int, float)) and MIN_QUIET_S <= quiet_s <= MAX_QUIET_S):
            raise ValueError(f"quiet_s must be between {MIN_QUIET_S:g} and {MAX_QUIET_S:g} s (default {QUIET_S:g}, the only "
                             "figure proven on this unit)")
        if not (isinstance(deadline_s, (int, float)) and quiet_s + 300 <= deadline_s <= MAX_DEADLINE_S):
            raise ValueError(f"deadline_s must be between quiet_s + 300 and {MAX_DEADLINE_S:g} s (default {DEADLINE_S:g})")
        self._guard()
        status, old = read_record()
        if status != ABSENT:
            raise ScopeError("a self-calibration record already exists (or one that cannot be read): "
                             + refusal(status, old, elapsed(old, *self._clocks()) if old else 0.0))
        errors = self.drain_errors()
        if errors:
            raise ScopeError("self-calibration is refused: the error queue is not empty: "
                             + "; ".join(f"{e.code}: {e.message}" for e in errors))
        wrong = []
        for n in (1, 2, 3, 4):
            imp = self.query(f":CHANnel{n}:IMPedance?").strip()
            if not imp.upper().startswith("ONEM"):
                wrong.append(f"channel {n} reads {imp!r}")
        if wrong:
            raise ScopeError("self-calibration is refused: every channel must read 1 MOhm (" + "; ".join(wrong) + ")")
        idn = self.query("*IDN?").strip()
        wall, mono = self._clocks()
        rec = {"phase": SENDING, "started_at": wall, "started_mono": mono, "quiet_s": float(quiet_s), "deadline_s": float(deadline_s),
               "idn_sha": hashlib.sha256(idn.encode()).hexdigest()[:16], "boot": boot_id()}
        if not write_record(rec):  # BEFORE the command: a half-sent command must still gate the others
            raise ScopeError("self-calibration is refused: the record that makes every other tool wait could not be written and "
                             f"read back at {record_path()} (see docs/mcp-tools.md for the recovery)")
        self._send(COMMAND, self.timeout)  # THE one first-time command; no reply, nothing read, no error-queue check (the unit may be busy)
        warning = None
        if not any(write_record({**rec, "phase": SENT}) for _ in range(2)):
            warning = ("the record could not be moved to phase 'sent' (it stays 'sending', which makes finish report that it is "
                       "unknown whether the command went out)")
        out = {"started": True, "command": COMMAND, "quiet_s": quiet_s, "deadline_s": deadline_s, "check_after_s": quiet_s,
               "note": ("Nothing is sent to the scope from now on until sds_self_cal_finish (every other tool refuses, in every "
                        f"process that uses the same lock path). Call it after {quiet_s:.0f} s (it blocks only if the scope is still "
                        f"busy, until at most {deadline_s:.0f} s after the start). " + INFERENCE)}
        if warning:
            out["warning"] = warning
        return out

    def _unanswered(self, rec: dict[str, Any]) -> bool:
        _NO_SECOND_IDN.add((record_path(), rec["started_at"]))  # even if the write below fails, this process sends no second `*IDN?`
        return write_record({**rec, "phase": UNANSWERED})

    def self_cal_finish(self, clear: bool = False, owner_checked_screen: bool = False) -> dict[str, Any]:
        """Close a self-calibration out. `clear=true` only removes the record (no USB traffic) and needs the person at the instrument
        (`owner_checked_screen=true`); it is refused while the calibration may still be running. Otherwise: refused until the quiet
        period is over (nothing sent); then ONE `*IDN?` (written with timeout = the time left to the deadline, so a scope that NAKs
        bulk-OUT while busy is waited for) and ONE patient read; the reply must be this unit's identity; then the error queue.
        Silence until the deadline is reported, never retried, and leaves every tool refusing."""
        if clear:
            out = clear_record(owner_checked_screen, *self._clocks())
            self._mark_changed()
            return out
        status, rec = read_record()
        if status == ABSENT:
            raise ScopeError(NOTHING)
        if status == ODD or rec["phase"] in (UNANSWERED, ASKING):
            raise ScopeError(refusal(status, rec))  # no second `*IDN?`: the person at the instrument looks at the screen first
        if (record_path(), rec["started_at"]) in _NO_SECOND_IDN:  # this process already gave up on it (and could not record that)
            raise ScopeError(refusal(OK, {**rec, "phase": UNANSWERED}))
        wall, mono = self._clocks()
        el = elapsed(rec, wall, mono)
        if el < rec["quiet_s"]:
            raise ScopeError(f"too early: the quiet period ends in {rec['quiet_s'] - el:.0f} s. Nothing was sent.")
        self._guard()
        left = rec["deadline_s"] - el
        late = left < LATE_CHECK_S
        window = LATE_CHECK_S if late else left
        # `*IDN?` is written with the whole window as its USB timeout (a busy scope may NAK bulk-OUT), through the driver's write choke
        # point: a USB write timeout is a latched hang (hang class 2), silence on the read is not.
        # RECORD BEFORE SEND: the phase becomes `asking` first. A finish that is interrupted or killed from here on leaves it, and the
        # next finish sends nothing. If it cannot be recorded, the `*IDN?` is not sent.
        if not write_record({**rec, "phase": ASKING}):
            raise ScopeError("nothing was sent: the record could not be moved to phase 'asking' before the close-out `*IDN?` (it must "
                             f"be, so that a cut-off close-out is never followed by a second `*IDN?`): {record_path()} is not writable "
                             "(see docs/mcp-tools.md for the recovery)")
        try:
            self._send("*IDN?", window, mark=False, selfcal_close_out_idn=True)  # the one query allowed through the write path
        except InstrumentUnresponsive as e:
            self._unanswered(rec)
            raise InstrumentUnresponsive(
                f"{e} (During the self-calibration close-out the `*IDN?` write was refused until its deadline and cancelled by libusb: "
                "that is the hang-class-2 signature. The person at the instrument should look at the screen; a USB cable replug may be "
                "needed. After that: sds_self_cal_finish(clear=true, owner_checked_screen=true) works even while the server is "
                "latched, then sds_health_check.)") from None
        except Exception as e:
            # an ORDINARY error on the write (a USB error that is not a timeout): like the timeout it is not a cut-off close-out.
            # `unanswered`, which the owner can clear at once, with a text that says what happened; `asking` stays for interrupts
            # and kills only.
            kept = self._unanswered(rec)
            e.add_note(USB_ERROR_NOTE.format(what="while the close-out `*IDN?` was being written (it may not have gone out)")
                       + ("" if kept else " (The record could not be rewritten as 'unanswered': it stays 'asking'.)"))
            raise
        wall2, mono2 = self._clocks()
        left2 = max(1.0, window - (wall2 - wall))
        try:
            data = self._read_patient(left2)  # through the driver: an interrupt in this read marks the object out of step
        except Exception as e:
            kept = self._unanswered(rec)  # an ordinary error in the read: as above, not an interrupt
            e.add_note(USB_ERROR_NOTE.format(what="while the answer to the close-out `*IDN?` was being read")
                       + ("" if kept else " (The record could not be rewritten as 'unanswered': it stays 'asking'.)"))
            raise
        waited = elapsed(rec, *self._clocks())
        if data is None:
            kept = self._unanswered(rec)
            raise ScopeError(f"the scope did not answer `*IDN?` within {waited:.0f} s of the start (the deadline was "
                             f"{rec['deadline_s']:.0f} s). Nothing was aborted, cleared or retried. " + refusal(OK, {**rec, "phase": UNANSWERED})
                             + ("" if kept else " (The record could not be rewritten as 'unanswered': it stays 'asking', which every "
                                "process reads the same way: no second `*IDN?`.)"))
        text = data.decode("ascii", errors="replace").strip()
        sha = hashlib.sha256(text.encode()).hexdigest()[:16]
        # The reply must be THIS unit's identity: a USBTMC unit answers the current request with whatever is queued, so a stale reply
        # queued by an earlier session cannot be told from a fresh one by its tag. The gate is the real defence; this is the backstop.
        if not _parse_idn(text) or (rec.get("idn_sha") and sha != rec["idn_sha"]):
            self._unanswered(rec)
            raise ScopeError(f"the reply to `*IDN?` after the calibration is not this unit's identity ({text[:40]!r}): treated as NOT "
                             "answered, a stale or foreign reply cannot close a calibration out. " + refusal(OK, {**rec, "phase": UNANSWERED}))
        # THE SCOPE HAS ANSWERED: the question is no longer open, so the record leaves `asking` at once, back to the phase it had
        # (`sent`, or `sending`), BEFORE anything else can fail. A lost error-queue reply, an interrupt or a failed removal below
        # then leaves a record that the next finish may simply close out, as before the `asking` phase existed. (If this write
        # fails twice the record stays `asking`: fail closed, and said in the error if something does go wrong below.)
        back = any(write_record(dict(rec)) for _ in range(2))
        try:
            errors = [e.to_dict() for e in self.drain_errors()]
        except (Exception, KeyboardInterrupt) as e:  # an interrupt or a stop request too: it is re-raised after the note
            e.add_note("the scope had answered the close-out `*IDN?` with its identity before this error: "
                       + ("the calibration is NOT yet closed out and its record is kept (sds_status is refused until then): call "
                           "sds_self_cal_finish again to close it out" if back else
                          "but the record could not be moved back from 'asking', so the next finish refuses until the person at "
                          "the instrument has cleared it"))
            raise
        try:
            os.unlink(record_path())
        except OSError as e:
            raise ScopeError(f"the scope answered but the record could not be removed ({e.strerror}): see docs/mcp-tools.md for the "
                             "recovery") from e
        self._mark_changed()  # a calibration may shift readings: measurements right after count as unsettled
        if rec["phase"] == SENDING:
            return {"finished": False, "command_sent": "unknown", "answered_after_s": round(waited, 1), "error_queue": errors,
                    "status_query_used": False,
                    "note": ("The record shows the start command was still being SENT when the process that started the calibration "
                             "ended, so it is UNKNOWN whether the scope ever received `:SYSTem:SELFCal`. The scope answers `*IDN?` now. "
                             "Ask the person at the instrument whether the screen showed a calibration (or the 'Self Cal finished' "
                             "dialog); do not assume a calibration was done.")}
        out: dict[str, Any] = {"finished": not errors, "answered_after_s": round(waited, 1), "error_queue": errors,
                               "inferred_from": "`*IDN?` answered and the error queue was " + ("empty" if not errors else "NOT empty"),
                               "status_query_used": False, "note": INFERENCE}
        try:  # after the calibration: is the panel locked (red "Remote")? A locked panel cannot dismiss the finished dialog
            out["panel"] = self.release_panel()
            if out["panel"]["was_locked"]:
                out["note"] += (" The remote lock was ON and has been released (`:SYSTem:REMote OFF`): the finished dialog now needs a "
                                "touch at the screen." if out["panel"]["released"] else " The remote lock is still ON.")
            else:
                out["note"] += " The remote lock was OFF; the finished dialog needs a touch at the screen."
        except (ScopeError, NoReply) as e:
            out["panel"] = {"error": str(e)}
        except BaseException as e:
            if self._is_interrupt(e):  # a stop or Ctrl-C at the panel-release exchanges: the close-out itself was complete
                e.add_note("the calibration HAD been closed out before this stop (the scope answered `*IDN?`, the record was removed, "
                           f"so do NOT call sds_self_cal_finish again); the error queue read then was {errors!r}, and this result is "
                           "otherwise lost. Not checked: whether the remote lock is ON. Look at the screen: a red 'Remote' label "
                           "means sds_release_panel; the 'Self Cal finished' dialog needs a touch. sds_status works now")
            raise
        if late:
            out["late_check"] = "finish was called after the deadline: the scope was given only a short window"
        return out

    def self_calibrate(self, confirm: bool = False, inputs_disconnected: bool = False, quiet_s: float = QUIET_S,
                       deadline_s: float = DEADLINE_S) -> dict[str, Any]:
        """Both halves in one process (the CLI): start, sleep with no USB traffic, finish. Holds the scope lock the whole time."""
        started = self.self_cal_start(confirm=confirm, inputs_disconnected=inputs_disconnected, quiet_s=quiet_s, deadline_s=deadline_s)
        status, rec = read_record()
        if status != OK:  # cannot happen: the record was just written
            raise ScopeError("the self-calibration record vanished or is unreadable: " + refusal(status, rec))
        while elapsed(rec, *self._clocks()) < rec["quiet_s"]:
            self.sleep(min(1.0, rec["quiet_s"] - elapsed(rec, *self._clocks())))
        out = self.self_cal_finish()
        out["started"] = started
        return out

"""Self-calibration (`:SYSTem:SELFCal`), the one operation that makes the scope unreachable for minutes.

What was observed on this unit (docs/protocol-notes.md): with every input open the command was accepted without any reply, the
scope then answered `*IDN?` again within 900 s (the exact duration is unknown: nothing is sent during the quiet period), the error
queue was empty and no setting had changed. The scope showed a "Self Cal finished" dialog that wants a touch or key at the panel,
and it answered SCPI while that dialog was still up. The status query `:SYSTem:SELFCal?` was NEVER sent (the guide's own example
text blurs the command and the query form, and the same header might start a second calibration): it is refused everywhere.

Shape (an MCP call must not block for 15 minutes):
  start   preconditions, record "calibration in progress" in the shared state, send the command ONCE, return at once.
  (quiet) NO USB traffic at all. Every other tool and CLI run refuses (see `scope.connect`) until the calibration is closed out.
  finish  after the quiet period: ONE `*IDN?` written with a deadline-derived timeout and ONE patient read (no abort, no clear, no
          recovery, no latch for silence before the deadline), then the error queue, then the record is removed.
`self_calibrate` runs both in one process for the CLI (holds the lock for the whole time, sleeping in between).
"""

from __future__ import annotations

import math
from typing import Any

from .errors import InstrumentUnresponsive, NoReply, NotAllowed, ScopeError

COMMAND = ":SYSTem:SELFCal"  # a set with no argument and no reply. The `?` form is never sent.
QUIET_S = 900.0  # the only figure proven on this unit: the scope answered again before this
MIN_QUIET_S = 300.0
DEADLINE_S = 1800.0  # from the start command
MAX_DEADLINE_S = 3600.0
MAX_QUIET_S = MAX_DEADLINE_S - 900.0
LATE_CHECK_S = 60.0  # the window used when finish is called after the deadline (the unit has finished or is stuck)

INFERENCE = ("Completion is INFERRED from `*IDN?` answering again and an empty error queue; the scope was not asked for its "
             "calibration status (`:SYSTem:SELFCal?` was never sent: the guide blurs the command and query forms, and the query might "
             "start a second calibration). The scope shows a 'Self Cal finished' dialog that needs a touch or a key at the front panel, "
             "and it answers SCPI while that dialog is still up: the owner should look at the screen.")


def record(data: dict[str, Any]) -> dict[str, Any] | None:
    """The self-calibration record in a shared-state dict: None if there is none, else a validated dict. A record that is present
    but malformed is treated as 'in progress, unknown' (never as 'none')."""
    rec = data.get("selfcal")
    if rec is None:
        return None
    try:
        out = {"started_at": float(rec["started_at"]), "quiet_until": float(rec["quiet_until"]),
               "deadline": float(rec["deadline"]), "phase": str(rec.get("phase", "running"))}
        if not all(math.isfinite(out[k]) for k in ("started_at", "quiet_until", "deadline")):
            raise ValueError
        return out
    except (KeyError, TypeError, ValueError):
        return {"started_at": 0.0, "quiet_until": math.inf, "deadline": math.inf, "phase": "unreadable"}


def refusal(rec: dict[str, Any], now: float) -> str:
    """Why every other tool refuses while a calibration is recorded."""
    if rec["phase"] == "unanswered":
        return ("self-calibration was started but the scope did not answer by the deadline: the owner must look at the screen first "
                "(and may need to unplug and replug the USB cable or power-cycle). No tool sends anything until the owner has checked: "
                "then call sds_self_cal_finish(clear=true) (no USB traffic) or remove the record by deleting the state file.")
    if rec["phase"] == "unreadable":
        return ("the self-calibration record in the shared state is unreadable, so a calibration may be running: nothing is sent. "
                "Once the owner confirms the scope is idle, call sds_self_cal_finish(clear=true) or delete the state file.")
    ago = max(0.0, now - rec["started_at"])
    wait = max(0.0, rec["quiet_until"] - now)
    when = (f"the earliest check is in {wait:.0f} s" if wait > 0 else "the quiet period is over: call sds_self_cal_finish")
    return (f"self-calibration is in progress (started {ago:.0f} s ago; the scope ignores SCPI meanwhile and nothing may be sent): "
            f"{when}. Use sds_self_cal_finish; no other tool works until it has closed the calibration out.")


class SelfCalMixin:
    """Mixed into `Scope`; needs `query`, `drain_errors`, `_send`, `_state`, `_mark_changed`, `wallclock`, `sleep`, `transport`."""

    def _selfcal_record(self) -> dict[str, Any] | None:
        status, data = self._state().read()
        return record(data) if status == "ok" else None

    def self_cal_start(self, confirm: bool = False, inputs_disconnected: bool = False, quiet_s: float = QUIET_S,
                       deadline_s: float = DEADLINE_S) -> dict[str, Any]:
        """Start self-calibration and return at once. Needs `confirm` AND the caller's statement that every input and the probe
        compensation output are disconnected. Refused unless every channel reads 1 MOhm, the error queue is empty, no calibration is
        recorded and the shared state can record this one (it is what makes every other tool refuse meanwhile)."""
        self._require_verified("system.self_calibrate")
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
        if self._selfcal_record() is not None or self._state().read()[0] == "bad":
            raise ScopeError("a self-calibration is already recorded (or the shared state is unusable): close it out first")
        problem = self._state().problem()
        if problem:
            raise ScopeError(f"self-calibration is refused because it could not be recorded for the other tools ({problem}); "
                             "see docs/mcp-tools.md for the recovery")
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
        now = self.wallclock()
        rec = {"started_at": now, "quiet_until": now + quiet_s, "deadline": now + deadline_s, "phase": "running"}
        if not self._state().update(selfcal=rec):  # recorded BEFORE the command, so a half-sent command still blocks the others
            raise ScopeError("self-calibration is refused: the record that makes every other tool wait could not be written")
        self._send(COMMAND, self.timeout)  # THE one first-time command; no reply, nothing read, no error-queue check (the unit may be busy)
        return {"started": True, "command": COMMAND, "quiet_s": quiet_s, "deadline_s": deadline_s,
                "check_after_s": quiet_s,
                "note": ("Nothing is sent to the scope from now on until sds_self_cal_finish (every other tool refuses). Call it "
                         f"after {quiet_s:.0f} s (it blocks only if the scope is still busy, until at most {deadline_s:.0f} s after "
                         "the start). " + INFERENCE)}

    def self_cal_finish(self, clear: bool = False) -> dict[str, Any]:
        """Close a self-calibration out. `clear=true` only removes the record (no USB traffic): for after the owner has looked at
        the screen. Otherwise: refused until the quiet period is over (nothing sent); then ONE `*IDN?` (written with timeout =
        the time left to the deadline, so a scope that NAKs bulk-OUT while busy is waited for) and ONE patient read; then the error
        queue. Silence until the deadline is reported, never retried, and leaves every tool refusing."""
        rec = self._selfcal_record()
        if rec is None:
            if self._state().read()[0] == "bad":
                raise ScopeError("the shared state is unusable, so a recorded calibration cannot be told from none: see docs/mcp-tools.md")
            raise ScopeError("no self-calibration is in progress, so there is nothing to finish (the record is not set)")
        if clear:
            if not self._state().update(selfcal=None):
                raise ScopeError("the record could not be removed: see docs/mcp-tools.md for the recovery")
            self._mark_changed()
            return {"cleared": True, "usb_traffic": False,
                    "note": "The record was removed without any USB traffic: the tools work again. Check the scope's screen first."}
        if rec["phase"] in ("unanswered", "unreadable"):
            raise ScopeError(refusal(rec, self.wallclock()))  # no second `*IDN?`: the owner looks at the screen, then clear=true
        now = self.wallclock()
        if now < rec["quiet_until"]:
            raise ScopeError(f"too early: the quiet period ends in {rec['quiet_until'] - now:.0f} s. Nothing was sent.")
        self._guard()
        left = rec["deadline"] - now
        late = left < LATE_CHECK_S
        window = LATE_CHECK_S if late else left
        # `*IDN?` is written with the whole window as its USB timeout (a busy scope may NAK bulk-OUT), through the driver's write choke
        # point: a USB write timeout is a latched hang (hang class 2), silence on the read is not.
        try:
            self._send("*IDN?", window, mark=False)
        except InstrumentUnresponsive as e:
            self._state().update(selfcal={**rec, "phase": "unanswered"})
            raise InstrumentUnresponsive(
                f"{e} (During the self-calibration close-out the `*IDN?` write was refused until its deadline and cancelled by libusb: "
                "that is the hang-class-2 signature. The owner should look at the screen; a USB cable replug may be needed.)") from None
        left2 = max(1.0, window - (self.wallclock() - now))
        data = self.transport.read_patient(left2)
        waited = self.wallclock() - rec["started_at"]
        if data is None:
            self._state().update(selfcal={**rec, "phase": "unanswered"})
            raise ScopeError(f"the scope did not answer `*IDN?` within {waited:.0f} s of the start (the deadline was "
                             f"{rec['deadline'] - rec['started_at']:.0f} s). Nothing was aborted, cleared or retried. "
                             + refusal({**rec, "phase": "unanswered"}, self.wallclock()))
        text = data.decode("ascii", errors="replace").strip()
        if "SDS" not in text:
            self._state().update(selfcal={**rec, "phase": "unanswered"})
            raise ScopeError(f"unexpected reply to `*IDN?` after the calibration: {text[:60]!r}; every tool keeps refusing")
        errors = [e.to_dict() for e in self.drain_errors()]
        if not self._state().update(selfcal=None):
            raise ScopeError("the scope answered but the record could not be removed: see docs/mcp-tools.md for the recovery")
        self._mark_changed()  # a calibration may shift readings: measurements right after count as unsettled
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
        if late:
            out["late_check"] = "finish was called after the deadline: the scope was given only a short window"
        return out

    def self_calibrate(self, confirm: bool = False, inputs_disconnected: bool = False, quiet_s: float = QUIET_S,
                       deadline_s: float = DEADLINE_S) -> dict[str, Any]:
        """Both halves in one process (the CLI): start, sleep with no USB traffic, finish. Holds the scope lock the whole time."""
        started = self.self_cal_start(confirm=confirm, inputs_disconnected=inputs_disconnected, quiet_s=quiet_s, deadline_s=deadline_s)
        rec = self._selfcal_record()
        if rec is None:  # cannot happen: the record was just written
            raise ScopeError("the self-calibration record vanished")
        while self.wallclock() < rec["quiet_until"]:
            self.sleep(min(1.0, rec["quiet_until"] - self.wallclock()))
        out = self.self_cal_finish()
        out["started"] = started
        return out

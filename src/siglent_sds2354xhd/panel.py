"""The remote lock (`:SYSTem:REMote`): while it is ON the front panel and the touch screen are dead.

Observed on this unit: after hours of use the red "Remote" label was on screen and `:SYSTem:REMote?` read ON although no client had ever
sent a REMote set (nor a USB488 REN/GTL/LLO request). The cause is unknown. `:SYSTem:REMote OFF` was accepted once, read back OFF,
left the error queue empty and gave the panel and touch back. `:SYSTem:TOUCh?` answers (ON while the panel was dead).

Reachable: the two queries (read-only) and the set OFF (through `release_panel` only). `:SYSTem:REMote ON` and every `:SYSTem:TOUCh` set
are never sent. Nothing releases the panel automatically at session close (the cause is unknown; the debug bracket below collects the data).

Opt-in debug bracket: `SDS2354XHD_DEBUG_REMOTE=1` (stderr) or a file path logs, per session, `:SYSTem:REMote?` at open and at close and
the headers sent in between (never a serial). It is skipped while a self-calibration is recorded and in the close-out session (nothing
may be sent to a busy scope).
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable

from .errors import CommandRejected, NoReply, SdsError
from .transport import Transport

DEBUG_ENV = "SDS2354XHD_DEBUG_REMOTE"
LOCKED_NOTE = ("the remote lock is ON: the front panel and touch screen are locked (a red 'Remote' label shows). Use "
               "sds_release_panel. Why it came on is unknown; a dialog that waits for a touch cannot be dismissed until it is released.")


class PanelMixin:
    """Mixed into `Scope`; needs `query`, `write`, `_b`, `_require_verified`."""

    def remote_state(self) -> dict[str, Any]:
        """The remote lock and the touch setting (two verified queries)."""
        self._require_verified("system.remote_state")
        locked = self._b(":SYSTem:REMote?")
        out: dict[str, Any] = {"remote_lock": locked, "touch_setting": self.query(":SYSTem:TOUCh?").strip()}
        if locked:
            out["note"] = LOCKED_NOTE
        return out

    def release_panel(self) -> dict[str, Any]:
        """Give the front panel and touch screen back: sends `:SYSTem:REMote OFF` (only when the lock reads ON), reads it back."""
        self._require_verified("system.remote_release")
        if not self._b(":SYSTem:REMote?"):
            return {"was_locked": False, "released": False, "remote_lock": False, "note": "the panel was not locked: nothing was sent"}
        # Errors that were already in the queue are drained and reported FIRST, so that only what the write itself queues is
        # attributed to the write; the lock is always read back, whatever the queue held.
        before = [e.to_dict() for e in self.drain_errors()]
        self._guard()
        command = ":SYSTem:REMote OFF"
        self._send(command, self.timeout)
        try:
            new = self.drain_errors(after_write=True)  # the confirmation of the write just sent: no checkpoint between them
            queue_note = None
        except NoReply:
            new, queue_note = [], "the error queue could not be read after the write"
        after = self._b(":SYSTem:REMote?")
        out: dict[str, Any] = {"was_locked": True, "released": not after, "remote_lock": after}
        if before:
            out["errors_before_the_write"] = before  # not caused by the release
        if new:
            out["errors_from_the_write"] = [e.to_dict() for e in new]
        if queue_note:
            out["queue_note"] = queue_note
        if new and after:
            raise CommandRejected(command, new)  # the write was rejected and the lock is still ON
        out["note"] = ("the panel and touch screen are released. A dialog that was waiting for a touch (for example 'Self Cal "
                       "finished! Touch screen or press any key to exit!') now needs one." if not after else
                       "`:SYSTem:REMote OFF` was sent but the lock still reads ON")
        if new:
            out["note"] += " The write queued an error, but the read-back shows the lock is OFF."
        return out


# ------------------------------------------------------------------------------------------ the opt-in debug bracket
def _header(command: str | bytes) -> str:
    text = command.decode("ascii", "replace") if isinstance(command, bytes) else command
    return text.strip().split(" ")[0][:60]


class RecordingTransport(Transport):
    """Delegates everything and remembers the header of every command line written."""

    def __init__(self, inner: Transport):
        self.inner = inner
        self.name = inner.name
        self.sent: list[str] = []

    def write(self, command, timeout=None):
        self.sent.append(_header(command))
        self.inner.write(command, timeout)

    def read_message(self, timeout=None):
        return self.inner.read_message(timeout)

    def query_lf_result(self, command, timeout=None):
        # not the base class's version (it would write through `self.write` and read through `read_message`, which a socket refuses for this
        # query): the inner transport's own path. Over LAN it writes the sentinel `*IDN?` as well, so both headers are recorded.
        self.sent.append(_header(command))
        if getattr(self.inner, "lan", False) is True:
            self.sent.append("*IDN?")
        return self.inner.query_lf_result(command, timeout)

    def read_patient(self, timeout, clock: Callable[[], float] = time.monotonic):
        return self.inner.read_patient(timeout, clock)

    def close(self):
        self.inner.close()

    # these are class attributes of `Transport`, so `__getattr__` below would never be asked for them: forward them by hand
    @property
    def lan(self):
        return self.inner.lan

    @property
    def keeps_late_replies(self):
        return self.inner.keeps_late_replies

    @property
    def stream_suspect(self):
        return self.inner.stream_suspect

    @stream_suspect.setter
    def stream_suspect(self, value):
        self.inner.stream_suspect = value

    def abandon(self, reason):
        self.inner.abandon(reason)

    def __getattr__(self, name):  # holds_lock, serial, ... of the real transport
        return getattr(self.inner, name)


def debug_target() -> str | None:
    v = (os.environ.get(DEBUG_ENV) or "").strip()
    return v or None


def emit(line: str) -> None:
    target = debug_target()
    if target is None:
        return
    if target in ("1", "stderr", "true", "yes", "on"):
        print(line, file=sys.stderr, flush=True)
    else:
        try:
            with open(os.path.expanduser(target), "a") as f:
                f.write(line + "\n")
        except OSError:
            print(line, file=sys.stderr, flush=True)


def _collapse(headers: list[str]) -> list[str]:
    out: list[str] = []
    for h in headers:
        if out and out[-1].split(" x")[0] == h:
            n = int(out[-1].split(" x")[1]) + 1 if " x" in out[-1] else 2
            out[-1] = f"{h} x{n}"
        else:
            out.append(h)
    return out


class Bracket:
    """`:SYSTem:REMote?` at session open and close, with the headers sent in between."""
    count = 0

    def __init__(self, scope, recorder: RecordingTransport):
        Bracket.count += 1
        self.n, self.scope, self.rec = Bracket.count, scope, recorder
        self.at_open = "?"

    def _remote(self) -> str:
        try:
            return "ON" if self.scope._b(":SYSTem:REMote?") else "OFF"
        except SdsError as e:
            return f"unreadable ({type(e).__name__})"

    def opened(self) -> None:
        self.at_open = self._remote()
        self.rec.sent.clear()

    def closing(self, ok: bool, calibrating: bool) -> None:
        sent = _collapse(list(self.rec.sent))
        if not ok or calibrating or getattr(self.scope, "dead", None):
            why = "calibration recorded" if calibrating else "session ended with an error or a latched hang"
            at_close = f"skipped ({why})"
        else:
            at_close = self._remote()
        emit(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} remote-bracket session={self.n} open={self.at_open} close={at_close} "
             f"sent={sent}")

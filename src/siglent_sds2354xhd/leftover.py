"""The leftover record: what the driver knows it left changed on the scope, kept across sessions and processes.

A fetch that stops the acquisition and is then interrupted, a process that is killed in the middle of a command, an MCP server that
dies in the middle of a tool call: none of them can tell the next session anything from memory. This file can. It sits next to the
cross-process lock (`<lock path>.leftover`) and holds ENTRIES:

  session           the session that is open now: written when `connect()` holds the lock, removed at a clean close. A session
                    that finds one already there has found the trace of a session that did not end cleanly (it holds the lock,
                    so the other one is gone).
  previous_session  that trace, kept until a status call has shown it (it is marked shown as the last step of that call, and
                    dropped when the next session opens: a status call that fails cannot use it up).
  stop              the driver stopped the acquisition (for a multi-page fetch or a history read) and has not confirmed a
                    `:TRIG:RUN` since. Report only: nothing is ever restarted from this record.

Rules, the same for every entry (docs/safety.md, "The leftover record"):
- RECORD BEFORE SEND. The entry is written and read back before the command it describes goes out. If it cannot be written the
  command is not sent (the callers refuse; see the tiers in docs/safety.md).
- Only while the scope lock is held (the callers check; this module does no locking of its own).
- Modelled on the self-calibration record, NOT on the settle state: the whole file is replaced atomically (mkstemp in the same
  directory, fsync, rename, fsync of the directory) and read back; never merged in place, never stamped. Read without following a
  symlink and without blocking; only a small regular file of this user with one link and well-formed entries is "ok".
- FAIL CLOSED: only a file that does not exist means "nothing is recorded". Anything else that is not clean is "odd": leftovers
  are then UNKNOWN. An odd file is never replaced, merged or repaired by a session; nothing is concluded from it; it is reported, and
  only the person's explicit act (`clear`) removes it.
- Age and boot id never delete an entry: a host reboot does not change the scope. Every entry carries the wall clock, the
  sleep-proof monotonic clock and the boot id (as the self-calibration record does) so its age is read conservatively.
- An entry may be STALE (a kill can land between a confirmed restore and the removal of the entry), so each one is checked against
  the scope before it is believed: a stop entry is dropped when the trigger status is positively one of the running ones.
- The record is only as durable as its directory. The default lock path is in the system temp directory, which the operating
  system empties (at a reboot, and periodically): an ABSENT record means "nothing is known", never "nothing was left".
- The driver cannot see the front panel: a Run and a Stop pressed there leave a stop entry that is out of date.
"""

from __future__ import annotations

import json
import math
import os
import stat
import tempfile
from typing import Any

from . import selfcal as _selfcal
from .state import FUTURE_S, lock_path

SUFFIX = ".leftover"
MAX_BYTES = 4096
ABSENT, OK, ODD = "absent", "ok", "odd"
SESSION, PREVIOUS, STOP = "session", "previous_session", "stop"
ENTRIES = (SESSION, PREVIOUS, STOP)


def record_path() -> str:
    return lock_path() + SUFFIX


def _num(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _entry_ok(e: Any, now: float) -> bool:
    """An entry: a dict with a finite wall-clock time that is not in the future, and well-typed optional fields."""
    if not isinstance(e, dict) or not _num(e.get("at")) or e["at"] > now + FUTURE_S:
        return False
    if e.get("mono") is not None and not _num(e["mono"]):
        return False
    for key in ("boot", "op", "mode", "idn", "end"):
        if e.get(key) is not None and not isinstance(e[key], str):
            return False
    for key in ("pid", "count"):
        if e.get(key) is not None and (isinstance(e[key], bool) or not isinstance(e[key], int)):
            return False
    return True


def read(now: float, path: str | None = None) -> tuple[str, dict[str, Any]]:
    """("absent", {}) | ("ok", entries) | ("odd", {}). Only a file that does not exist is "absent". Never blocks, never raises.
    `now` is the wall clock (a time further ahead of it than a few seconds is not believed: odd)."""
    path = path or record_path()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ABSENT, {}
    except OSError:
        return ODD, {}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > MAX_BYTES or st.st_nlink != 1:
            return ODD, {}
        raw = os.read(fd, MAX_BYTES + 1)
    except OSError:
        return ODD, {}
    finally:
        os.close(fd)
    if len(raw) > MAX_BYTES:
        return ODD, {}
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return ODD, {}
    if not isinstance(data, dict) or data.get("v") != 1 or not all(isinstance(k, str) for k in data):
        return ODD, {}
    for key in ENTRIES:
        if key in data and not _entry_ok(data[key], now):
            return ODD, {}
    return OK, data


def write(data: dict[str, Any], now: float, path: str | None = None) -> bool:
    """Replace the record atomically and READ IT BACK. False if any step failed or the read-back differs. The caller has checked that
    the file there now is absent or ok (an odd file is never replaced: see `update`)."""
    path = path or record_path()
    directory = os.path.dirname(path) or "."
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".sds2354xhd-leftover-", dir=directory)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = None
        dfd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except (OSError, ValueError, TypeError):
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    status, back = read(now, path)
    return status == OK and back == data


def remove(path: str | None = None) -> str | None:
    """Unlink the record (a symlink is removed, not followed). None if it is gone afterwards; otherwise why not."""
    path = path or record_path()
    try:
        os.unlink(path)
    except FileNotFoundError:
        return None
    except OSError as e:
        return e.strerror or type(e).__name__
    return None


def update(change, now: float, path: str | None = None) -> str | None:
    """Read, apply `change(entries)` (it edits the dict in place), write back; a record left with no entry is removed. None if the
    result is on disk; otherwise the reason it is not. AN ODD FILE IS NEVER TOUCHED: the reason says so."""
    path = path or record_path()
    status, data = read(now, path)
    if status == ODD:
        return odd_text(path)
    before = json.dumps(data, sort_keys=True)
    data.setdefault("v", 1)
    change(data)
    if not any(k in data for k in ENTRIES) and set(data) <= {"v"}:
        why = remove(path)
        return None if why is None else f"the leftover record {path} could not be removed ({why})"
    if json.dumps(data, sort_keys=True) == before:
        return None  # nothing to change, nothing written
    if not write(data, now, path):
        return f"the leftover record {path} could not be written and read back"
    return None


def odd_text(path: str | None = None) -> str:
    return (f"the leftover record {path or record_path()} exists but is not readable as one (not a small regular file of yours with "
            "one link, corrupt, or dated in the future): what earlier sessions left changed on the scope is UNKNOWN, and nothing is "
            "concluded from it or written over it")


CLEAR_HOW = ("after looking at the scope (is the acquisition stopped? is that intended?), clear the record with "
             "sds_status(clear_leftover=true) or `status --clear-leftover`: the removal itself sends nothing to the scope (the status call "
             "around it makes its usual queries) and its result shows what was removed")


def entry(now: float, mono: float, **fields: Any) -> dict[str, Any]:
    """A new entry: wall clock, sleep-proof monotonic clock and boot id (as the self-calibration record), plus `fields`."""
    return {"at": float(now), "mono": float(mono), "boot": _selfcal.boot_id(), **fields}


def age(e: dict[str, Any], now: float, mono: float) -> float:
    """Seconds since the entry was written, read conservatively (`selfcal.elapsed`: the smaller of the wall and the monotonic time,
    the monotonic clock believed only within the boot that wrote the entry)."""
    return _selfcal.elapsed({"started_at": e["at"], "started_mono": e.get("mono"), "boot": e.get("boot")}, now, mono)

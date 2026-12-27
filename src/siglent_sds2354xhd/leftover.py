"""The leftover record: what the driver knows it left changed on the scope, kept across sessions and processes.

A fetch that stops the acquisition and is then interrupted, a process that is killed in the middle of a command, an MCP server that
dies in the middle of a tool call: none of them can tell the next session anything from memory. This file can. It sits next to the
cross-process lock (`<lock path>.leftover`) and holds ENTRIES:

  session           the session that is open now: written when `connect()` holds the lock, removed at a clean close. A session
                    that finds one already there has found the trace of a session that did not end cleanly (it holds the lock,
                    so the other one is gone).
  previous_session  that trace, kept until a status call has shown it (it is marked shown as the last step of that call, and
                    dropped when the next session opens: a status call that fails cannot use it up).
  stop              the driver stopped the acquisition (for a waveform fetch) and has not confirmed a `:TRIG:RUN` since.
                    Report only: nothing is ever restarted from this record. Earlier versions also wrote it for a history read;
                    such an entry is reported in the same way.
  ese               the original `*ESE` and the sentinel token about to be written. The next sync that reads EXACTLY that token
                    writes the original back; any other value is taken as found and the entry is dropped.
  wav               the six `:WAV:` readout pointers as found, and what the driver set them to. The next fetch restores the
                    recorded originals only while the scope still reads what the driver left; otherwise the entry is dropped.
  measure           what `measure` attempted to switch (items, source, the enable). Report only: items cannot be read back.

The two entries that lead to a WRITE (`ese`, `wav`) hold the value the driver LEFT as well as the original, and are acted on only
while the scope still reads the left value: the host cannot see a scope power cycle or a change at the front panel, and a recorded
original must never be written over a state the driver did not leave.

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
import re
import stat
import tempfile
from typing import Any

from . import selfcal as _selfcal
from .state import FUTURE_S, lock_path

SUFFIX = ".leftover"
MAX_BYTES = 4096
ABSENT, OK, ODD = "absent", "ok", "odd"
SESSION, PREVIOUS, STOP = "session", "previous_session", "stop"
ESE, WAV, MEASURE = "ese", "wav", "measure"
# The format stays `"v": 1`: the three entries added later are new KEYS, which a process running the earlier code reads past and
# writes back untouched (it validates only the keys it knows and never removes a record that holds others). A new version number
# would make that process call the record odd and offer to clear it.
ENTRIES = (SESSION, PREVIOUS, STOP, ESE, WAV, MEASURE)
WAV_KEYS = ("SOUR", "WIDT", "STAR", "POIN", "INT", "BYT")
TEXT_MAX = 64  # no text field of an entry is longer (a reply that does not fit is not recorded: the writer checks before it replaces)
_NUMBER = re.compile(r"\+?\d{1,10}(?:\.\d{1,6})?(?:[eE]\+?\d{1,2})?")


def wav_value(key: str, text: Any) -> str | None:
    """THE safety check of the pointer entry: `text` (a reply to `:WAV:<key>?`, or a value read from the record) as the driver may
    WRITE it back with `:WAV:<key> <value>`, or None if it is not a value the setter is known to take. Nothing that fails this is
    ever recorded as an original or written to the scope: a stray or garbled reply must not become a malformed set command (this
    unit has hung on one). Source: a channel `C1`..`C4`, the only source the driver itself ever selects (another source that was
    found selected is NOT written back). Width `BYTE`/`WORD`, byte order `LSB`/`MSB`. Start, points and interval: a non-negative
    whole number (interval at least 1), given back in plain decimal digits whatever form the reply had. Measured on this
    unit (docs/protocol-notes.md): `:WAV:SOUR?` answered `C1`; `:WAV:WIDT?` `BYTE` and `WORD`; `:WAV:STAR?` `0` and `10`;
    `:WAV:POIN?` `5000000` and `0`; `:WAV:INT?` `1`; `:WAV:BYT?` `LSB`; a read-back after a set equalled the value written in
    every logged case. TODO-VERIFY: whether a page-sized points value and a non-zero page start read back as written, and the
    forms after a scope power cycle. A form this does not accept is left alone, never written."""
    if not isinstance(text, str) or len(text) > TEXT_MAX:
        return None
    t = text.strip().upper()
    if key == "SOUR":
        return t if re.fullmatch(r"C[1-4]", t) else None
    if key == "WIDT":
        return t if t in ("BYTE", "WORD") else None
    if key == "BYT":
        return t if t in ("LSB", "MSB") else None
    if key in ("STAR", "POIN", "INT") and _NUMBER.fullmatch(t):
        v = float(t)
        if v == int(v) and (1 if key == "INT" else 0) <= v <= 9_999_999_999:
            return str(int(v))
    return None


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
        if e.get(key) is not None and not (isinstance(e[key], str) and len(e[key]) <= TEXT_MAX):
            return False
    for key in ("pid", "count"):
        if e.get(key) is not None and (isinstance(e[key], bool) or not isinstance(e[key], int)):
            return False
    return True


def _byte(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, int) and 0 <= v <= 255


def _pointers(d: Any) -> bool:
    """A dict of pointer values, each exactly as `wav_value` would give it back (so a planted or damaged value makes the record odd)."""
    return isinstance(d, dict) and all(k in WAV_KEYS and isinstance(v, str) and wav_value(k, v) == v for k, v in d.items())


def _ints(v: Any, most: int) -> bool:
    return isinstance(v, list) and 1 <= len(v) <= most and all(not isinstance(x, bool) and isinstance(x, int) and 0 <= x <= 9_999_999_999 for x in v)


def _extra_ok(key: str, e: dict[str, Any]) -> bool:
    """The fields an entry of this kind must carry, beyond the common ones."""
    if key == ESE:
        also = e.get("also")
        return _byte(e.get("original")) and _byte(e.get("token")) and (also is None or (isinstance(also, list) and len(also) <= 8 and all(_byte(x) for x in also)))
    if key == WAV:
        left = e.get("left")
        return (_pointers(e.get("saved")) and isinstance(left, dict) and _pointers(left.get("exact"))
                and not {"STAR", "POIN"} & set(left["exact"]) and _ints(left.get("STAR"), 4) and _ints(left.get("POIN"), 4))
    if key == MEASURE:
        return (isinstance(e.get("items"), list) and all(isinstance(i, str) and len(i) <= 32 for i in e["items"]) and len(e["items"]) <= 64
                and isinstance(e.get("enable"), bool)
                and all(e.get(k) is None or (isinstance(e[k], str) and len(e[k]) <= TEXT_MAX) for k in ("source", "source_was")))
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
    return (OK, data) if content_ok(data, now) else (ODD, {})


def content_ok(data: Any, now: float) -> bool:
    """Is this what a clean record holds? The ONE check, used by the reader on what it read and by the writer on what it is about to
    write (BEFORE the file is replaced: the driver must never produce a record its own reader calls odd)."""
    if not isinstance(data, dict) or data.get("v") != 1 or not all(isinstance(k, str) for k in data):
        return False
    return all(_entry_ok(data[key], now) and _extra_ok(key, data[key]) for key in ENTRIES if key in data)


def write(data: dict[str, Any], now: float, path: str | None = None) -> bool:
    """Replace the record atomically and READ IT BACK. False if any step failed or the read-back differs. The caller has checked that
    the file there now is absent or ok (an odd file is never replaced: see `update`). The content is validated and sized FIRST:
    data that the reader would call odd, or that does not fit, is not written and the file stays exactly as it was."""
    path = path or record_path()
    try:
        if not content_ok(data, now) or len(json.dumps(data).encode()) > MAX_BYTES:
            return False
    except (ValueError, TypeError, RecursionError):
        return False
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


def update(change, now: float, path: str | None = None, wrote: list | None = None) -> str | None:
    """Read, apply `change(entries)` (it edits the dict in place), write back; a record left with no entry is removed. None if the
    result is on disk; otherwise the reason it is not. AN ODD FILE IS NEVER TOUCHED: the reason says so. `wrote`, if given, gets
    one element when the file was really written or removed (not when there was nothing to change)."""
    path = path or record_path()
    status, data = read(now, path)
    if status == ODD:
        return odd_text(path)
    before = json.dumps(data, sort_keys=True)
    data.setdefault("v", 1)
    change(data)
    if not any(k in data for k in ENTRIES) and set(data) <= {"v"}:
        why = remove(path)
        if why is None and status == OK and wrote is not None:
            wrote.append(True)
        return None if why is None else f"the leftover record {path} could not be removed ({why})"
    if json.dumps(data, sort_keys=True) == before:
        return None  # nothing to change, nothing written
    if not write(data, now, path):
        return f"the leftover record {path} could not be written and read back"
    if wrote is not None:
        wrote.append(True)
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

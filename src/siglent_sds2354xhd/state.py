"""Settle state shared between sessions and processes.

Every MCP tool call and every CLI run opens its own `Scope`, so "when did this driver last change a setting" cannot live on the
object. It is kept in a small JSON file next to the cross-process lock (`<lock path>.state`), read and written only while a
session holds that lock (a session is open for the whole of a tool call).

The file is advisory and FAIL-SAFE: a missing file means "no known change"; anything else that is not a clean, owned, regular,
small, well-formed file (unreadable, a FIFO or symlink, a hard-linked file, another user's, oversized, corrupt, NaN, dated more than a few
seconds in the future) is reported as
"bad", which callers treat as "a change may have just happened". It is never trusted to say that nothing changed.

Reads never block (`O_NONBLOCK`, `O_NOFOLLOW`, regular files only); writes go to an unpredictable temporary name made by
`mkstemp` in the same directory, are fsync-ed, and replace the file atomically.

The lock path is normalised in ONE place (`lock_path()`, used by the lock itself and by this module), so the state file always sits
next to the lock that guards it; a relative `SDS2354XHD_LOCK` becomes an absolute path (relative to the current directory when it
is first used by the process: later `chdir()`s do not move it; `~` is expanded).
"""

from __future__ import annotations

import json
import math
import os
import stat
import tempfile
import time
from typing import Any, Callable

DEFAULT_LOCK = "/tmp/sds2354xhd.lock"
# Process-wide memory, shared by every Scope in this process (a tool call or CLI run makes a new Scope each time): the last
# change this process made, and whether writing the state file has ever failed here.
# `write_failed` maps a state path to (message, changed_at the process had when the write failed): per path, and cleared by the next
# successful write to that path.
PROCESS: dict[str, Any] = {"changed_at": None, "depth_at": None, "write_failed": {}}
WRITE_TRIES = 3
RECOVERY = ("to recover, remove the state file (see the path above) if you own the directory, or point SDS2354XHD_LOCK at a lock "
            "file in a directory you own (the state file lives next to it), then restart the MCP server (a running process cannot "
            "have its environment changed; a transient failure also clears itself after the next successful write). This concerns only the "
            "settle state: a self-calibration record is a separate file (`<lock path>.selfcal`) that none of this touches, and deleting "
            "the state file does not release it")
MAX_BYTES = 4096
FUTURE_S = 5.0  # a timestamp further ahead of the clock than this is not believed
_RESOLVED: dict[str, str] = {}  # raw SDS2354XHD_LOCK value -> absolute path, fixed on first use in this process
ABSENT, OK, BAD = "absent", "ok", "bad"


def lock_path() -> str:
    """The scope lock path: `$SDS2354XHD_LOCK` (or the default), made absolute. The only place this is decided."""
    raw = os.environ.get("SDS2354XHD_LOCK") or DEFAULT_LOCK
    if raw not in _RESOLVED:
        _RESOLVED[raw] = os.path.abspath(os.path.expanduser(raw))
    return _RESOLVED[raw]


def default_path() -> str:
    """`<lock path>.state`, next to the lock that guards it."""
    return lock_path() + ".state"


class SharedState:
    def __init__(self, path: str | None = None, clock: Callable[[], float] = time.time):
        self.path = path or default_path()
        self.clock = clock  # wall clock used to refuse timestamps from the future

    def read(self) -> tuple[str, dict[str, Any]]:
        """("absent", {}) | ("ok", data) | ("bad", {}). Never blocks, never raises."""
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return ABSENT, {}
        except OSError:
            return BAD, {}
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > MAX_BYTES
                    or st.st_nlink != 1):  # a hard link could be another file we must not treat as ours
                return BAD, {}
            raw = os.read(fd, MAX_BYTES + 1)
        except OSError:
            return BAD, {}
        finally:
            os.close(fd)
        if len(raw) > MAX_BYTES:
            return BAD, {}
        try:
            data = json.loads(raw)
        except ValueError:
            return BAD, {}
        if not isinstance(data, dict):
            return BAD, {}
        for key in ("changed_at", "run_at"):
            if key in data:
                v = data[key]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    return BAD, {}
                if v > self.clock() + FUTURE_S:
                    return BAD, {}  # a clock stepped back, or a value planted: never trusted, never preserved
        return OK, data

    def update(self, **kw: Any) -> bool:
        """Merge `kw` into the file atomically. True if it was recorded; False if it could not be (callers then keep the change in
        memory). `changed_at` never moves backwards (a newer value already in the file stays). The atomic write is tried
        `WRITE_TRIES` times; if it keeps failing and the file exists and is yours, the change is stamped into it in place (so other
        processes still see it); otherwise the failure is remembered for this path until a later write succeeds."""
        status, data = self.read()
        if status == BAD:
            data = {}  # a bad file is replaced, not merged
        if "changed_at" in kw and isinstance(data.get("changed_at"), (int, float)) and data["changed_at"] > kw["changed_at"]:
            kw = {**kw, "changed_at": data["changed_at"]}
        data.update(kw)
        err: Exception | None = None
        for attempt in range(WRITE_TRIES):
            try:
                self._write_atomic(data)
            except (OSError, ValueError) as e:
                err = e
                if attempt + 1 < WRITE_TRIES:
                    time.sleep(0.02)
                continue
            failed = PROCESS["write_failed"].get(self.path)
            if failed is not None:  # clear the failure only if this write carries every change that failed to be recorded
                lost = failed[1]
                if lost is None or kw.get("changed_at", -math.inf) >= lost:
                    PROCESS["write_failed"].pop(self.path, None)
            return True
        if "changed_at" in kw and self._stamp_in_place(kw["changed_at"]):
            return True
        PROCESS["write_failed"][self.path] = (f"writing {self.path} failed: {err}", PROCESS["changed_at"])
        return False

    def _write_atomic(self, data: dict[str, Any]) -> None:
        directory = os.path.dirname(self.path) or "."
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".sds2354xhd-state-", dir=directory)  # O_EXCL, mode 0600, unpredictable name
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            tmp = None
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _stamp_in_place(self, changed_at: float) -> bool:
        """Last resort when the atomic write keeps failing: overwrite an existing regular file of ours with `{"changed_at": ...}` (no
        directory write needed), so that other processes see a recent change and wait. A reader that catches it half-written sees
        a bad file, which also means "unsettled". Never follows a symlink or touches another user's file."""
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return False
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1
                    or st.st_size > MAX_BYTES):  # same checks as read(), on the open fd: never write through a hard link
                return False
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({"changed_at": changed_at}).encode())
            os.fsync(fd)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def write_failure(self) -> str | None:
        """The remembered write failure for this path, if any."""
        f = PROCESS["write_failed"].get(self.path)
        return f[0] if f else None

    def heal(self) -> bool:
        """After a failed write: when the location is usable again, write what was lost (the process's last change) so the failure
        clears and other processes see the change. Call only while the scope lock is held. True if there is nothing left to heal."""
        f = PROCESS["write_failed"].get(self.path)
        if f is None:
            return True
        directory = os.path.dirname(self.path) or "."
        if not os.access(directory, os.W_OK | os.X_OK):
            return False
        return self.update(**({} if f[1] is None else {"changed_at": f[1]}))

    def problem(self) -> str | None:
        """Why the state cannot be relied on (None if it can): a write failed earlier in this process, the directory is not
        writable, or the file is unusable (not regular, another user's, corrupt, ...). Each means changes may be going unrecorded."""
        failure = self.write_failure()
        if failure:
            return failure
        directory = os.path.dirname(self.path) or "."
        if not os.access(directory, os.W_OK | os.X_OK):
            return f"the directory of {self.path} is not writable"
        if self.read()[0] == BAD:
            return f"{self.path} is unusable (not a regular file of yours, corrupt, oversized, hard-linked or dated in the future by more than 5 s)"
        return None

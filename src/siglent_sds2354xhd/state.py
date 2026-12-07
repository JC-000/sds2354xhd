"""Settle state shared between sessions and processes.

Every MCP tool call and every CLI run opens its own `Scope`, so "when did this driver last change a setting" cannot live on the
object. It is kept in a small JSON file next to the cross-process lock (`<lock path>.state`), read and written only while a
session holds that lock (a session is open for the whole of a tool call).

The file is advisory and FAIL-SAFE: a missing file means "no known change"; anything else that is not a clean, owned, regular,
small, well-formed file (unreadable, a FIFO or symlink, another user's, oversized, corrupt, NaN, future-dated) is reported as
"bad", which callers treat as "a change may have just happened". It is never trusted to say that nothing changed.

Reads never block (`O_NONBLOCK`, `O_NOFOLLOW`, regular files only); writes go to an unpredictable temporary name made by
`mkstemp` in the same directory, are fsync-ed, and replace the file atomically.
"""

from __future__ import annotations

import json
import math
import os
import stat
import tempfile
from typing import Any

DEFAULT_LOCK = "/tmp/sds2354xhd.lock"
# Process-wide memory, shared by every Scope in this process (a tool call or CLI run makes a new Scope each time): the last
# change this process made, and whether writing the state file has ever failed here.
PROCESS: dict[str, Any] = {"changed_at": None, "write_failed": None}
RECOVERY = ("to recover, remove the state file (see the path above) if you own the directory, or point SDS2354XHD_LOCK at a lock "
            "file in a directory you own (the state file lives next to it)")
MAX_BYTES = 4096
ABSENT, OK, BAD = "absent", "ok", "bad"


def default_path() -> str:
    """`<lock>.state`; an empty or relative `SDS2354XHD_LOCK` falls back to the default (never the current directory)."""
    lock = os.environ.get("SDS2354XHD_LOCK", "")
    if not lock or not os.path.isabs(lock):
        lock = DEFAULT_LOCK
    return lock + ".state"


class SharedState:
    def __init__(self, path: str | None = None):
        self.path = path or default_path()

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
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > MAX_BYTES:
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
        return OK, data

    def update(self, **kw: Any) -> bool:
        """Merge `kw` into the file atomically. True if it was written; False if it could not be (callers then keep the change in memory)."""
        status, data = self.read()
        if status == BAD:
            data = {}  # a bad file is replaced, not merged
        data.update(kw)
        directory = os.path.dirname(self.path) or "."
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".sds2354xhd-state-", dir=directory)  # O_EXCL, mode 0600, unpredictable name
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            return True
        except (OSError, ValueError) as e:
            PROCESS["write_failed"] = f"writing {self.path} failed: {e}"
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            return False

    def problem(self) -> str | None:
        """Why the state cannot be relied on (None if it can): a write failed earlier in this process, the directory is not
        writable, or the file is unusable (not regular, another user's, corrupt, ...). Each means changes may be going unrecorded."""
        if PROCESS["write_failed"]:
            return PROCESS["write_failed"]
        directory = os.path.dirname(self.path) or "."
        if not os.access(directory, os.W_OK | os.X_OK):
            return f"the directory of {self.path} is not writable"
        if self.read()[0] == BAD:
            return f"{self.path} is unusable (not a regular file of yours, corrupt, oversized or future-dated)"
        return None

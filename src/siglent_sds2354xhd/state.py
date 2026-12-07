"""Settle state shared between sessions and processes.

Every MCP tool call and every CLI run opens its own `Scope`, so "when did this driver last change a setting" cannot live on the
object. It is kept in a small JSON file next to the cross-process lock (`<lock path>.state`), read and written only while a
session holds that lock (a session is open for the whole of a tool call). Writes are atomic (temp file and rename). A missing or
unreadable file means "no known change".
"""

from __future__ import annotations

import json
import os
from typing import Any


def default_path() -> str:
    return os.environ.get("SDS2354XHD_LOCK", "/tmp/sds2354xhd.lock") + ".state"


class SharedState:
    def __init__(self, path: str | None = None):
        self.path = path or default_path()

    def read(self) -> dict[str, Any]:
        try:
            with open(self.path) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def update(self, **kw: Any) -> None:
        data = self.read()
        data.update(kw)
        tmp = f"{self.path}.{os.getpid()}.tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except OSError:
            pass  # the state is advisory: never fail an operation because it could not be written

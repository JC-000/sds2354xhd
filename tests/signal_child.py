"""Child process for test_signals.py: the REAL entry point (`cli.main` or `mcp_server.main`) wired to a FakeScope.

    python signal_child.py cli <wire-log> <ready-file> <cli arguments...>
    python signal_child.py mcp <wire-log> <ready-file>

Only the USB opening is replaced (`scope.open_transport` returns the fake), so `connect()` runs in full: the session marker of the
leftover record, the sync, the identity check, and the close. Every write the fake receives is appended to <wire-log> as one JSON
string per line (flushed at once, so a kill cannot lose it). The third `:WAV:DATA?` creates <ready-file> and its reply takes
`THIRD_PAGE_S`, so the test knows when to send its signal: the exchange is in flight at that moment. A self-calibration start
(`:SYSTem:SELFCal`) creates <ready-file> too.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import siglent_sds2354xhd.scope as scope_mod  # noqa: E402
from fake_scope import FakeScope  # noqa: E402

THIRD_PAGE_S = 1.0
PAGE_S = 0.02


class WireFake(FakeScope):
    def __init__(self, wire: str, ready: str, **kw):
        super().__init__(**kw)
        self._wire, self._ready, self._pages, self._slow = wire, ready, 0, False

    def write(self, command, timeout=None):
        text = (command.decode("ascii") if isinstance(command, bytes) else command).strip()
        with open(self._wire, "a") as f:
            f.write(json.dumps(text) + "\n")
            f.flush()
        super().write(command, timeout)
        if text.startswith(":WAV:DATA?"):
            self._pages += 1
            self._slow = self._pages == 3
            if self._slow:
                Path(self._ready).write_text("page 3 requested")
        elif text.upper().startswith(":SYST:SELFC") or text.upper().startswith(":SYSTEM:SELFCAL"):
            Path(self._ready).write_text("self-cal started")

    def read_message(self, timeout=None):
        if self._pages:
            time.sleep(THIRD_PAGE_S if self._slow else PAGE_S)
            self._slow = False
        return super().read_message(timeout)


def main() -> int:
    kind, wire, ready = sys.argv[1:4]
    fake = WireFake(wire, ready, points=5000, maxp=500)
    scope_mod.open_transport = lambda *a, **k: fake
    if kind == "cli":
        import siglent_sds2354xhd.cli as cli

        return cli.main(sys.argv[4:])
    import siglent_sds2354xhd.mcp_server as srv

    srv.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())

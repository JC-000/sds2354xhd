"""Orderly stop on SIGINT and SIGTERM, for the ENTRY POINTS only (`cli.main`, `mcp_server.main`).

Nothing here runs at import and nothing in the driver installs a handler: a program that uses `Scope` as a library keeps its own
handlers. `installed()` is called by an entry point, only does anything in the main thread, and puts the previous handlers back.

The handler either raises in the main thread or sets a flag and starts the stop thread; it never writes to the instrument. A signal
that is ignored (SIG_IGN) when `installed()` is entered is left ignored. Two modes:

* `"raise"` (the CLI, which has one thread): the first signal raises `StopRequested` (a `KeyboardInterrupt`) in the main thread,
  exactly as Ctrl-C does, so every path that handles an interrupt today (nothing more is sent, the object is marked out of step, the
  session is closed with the word "interrupted") handles SIGTERM too.
* `"flag"` (the MCP server, where the instrument I/O runs in a worker thread that cannot be interrupted): the first signal records
  itself and calls `on_request(signum)`; `checkpoint()`, called at the start of every request-reply exchange (`Scope._guard`), then
  raises `StopRequested` in the worker between two exchanges, never inside one.

A second signal while the first is being handled is NOT acted on and not silently lost: it is ignored, with a line on stderr saying
so (the cleanup after an interrupt only closes files and the USB interface and sends nothing; a handler that raised again in the
middle of it would skip it). SIGKILL still works on a stuck process.
"""

from __future__ import annotations

import os
import signal
import threading
from contextlib import contextmanager
from typing import Callable, Iterator

SIGNALS = (signal.SIGINT, signal.SIGTERM)


def signal_name(signum: int) -> str:
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f"signal {signum}"


class StopRequested(KeyboardInterrupt):
    """SIGINT or SIGTERM was received and the entry point asked for an orderly stop. A `KeyboardInterrupt`, so the driver treats it
    as an interrupt: nothing more is sent to the scope after it."""

    def __init__(self, signum: int):
        super().__init__(f"stopped by {signal_name(signum)}")
        self.signum = signum


_first: int | None = None  # the first signal received since `installed()` was entered
_mode: str | None = None
_on_request: Callable[[int], None] | None = None


def requested() -> int | None:
    """The signal number of the stop that was asked for, or None (always None unless an entry point installed the handlers)."""
    return _first


def checkpoint() -> None:
    """Raise `StopRequested` if a stop was asked for in flag mode. Called between exchanges; a no-op everywhere else (library use,
    the CLI's raise mode, tests)."""
    if _mode == "flag" and _first is not None:
        raise StopRequested(_first)


def _say(text: str) -> None:
    try:
        os.write(2, text.encode("utf-8", "replace"))
    except OSError:
        pass


def _handler(signum: int, frame) -> None:
    global _first
    if _first is not None:
        _say(f"{signal_name(signum)} ignored: {signal_name(_first)} was already received and the stop is under way "
             "(the cleanup is not skipped; SIGKILL ends the process at once)\n")
        return
    _first = signum
    if _mode == "raise":
        raise StopRequested(signum)
    if _on_request is not None:
        _on_request(signum)


@contextmanager
def installed(mode: str, on_request: Callable[[int], None] | None = None) -> Iterator[bool]:
    """Install the handlers for SIGINT and SIGTERM for the duration of the block. Yields False and installs nothing outside the
    main thread. The previous handlers are put back, and the state reset, on exit."""
    global _first, _mode, _on_request
    if mode not in ("raise", "flag"):
        raise ValueError(mode)
    if threading.current_thread() is not threading.main_thread():
        yield False
        return
    # A signal that was started ignored (SIG_IGN: a background job of a non-interactive shell has SIGINT ignored so that a Ctrl-C at the
    # terminal does not reach it) stays ignored: the entry point does not take it over. Only what was replaced is put back.
    old = {}
    _first, _mode, _on_request = None, mode, on_request
    try:
        for s in SIGNALS:
            previous = signal.getsignal(s)
            if previous == signal.SIG_IGN or previous is None:
                continue  # ignored, or a handler not installed from Python (getsignal gives None, it cannot be put back): leave it alone
            signal.signal(s, _handler)
            old[s] = previous
        yield True
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        _first, _mode, _on_request = None, None, None


def exit_now(signum: int) -> None:
    """End the process with the conventional status for a stop by `signum` (128 + signal number, as a shell reports a process that
    died of it), without waiting for any thread (the MCP server's stdin reader cannot be interrupted). Only called after the cleanup."""
    import sys

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    os._exit(128 + signum)

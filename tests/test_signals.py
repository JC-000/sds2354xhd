"""SIGINT and SIGTERM to the CLI and to the MCP server end the process in order (docs/safety.md, "Signals").

The subprocess tests run the REAL entry points (`cli.main`, `mcp_server.main`) wired to a FakeScope by `signal_child.py`, send real
signals during a multi-page waveform fetch, and check: the exit is prompt (the MCP server with its stdin STILL OPEN: before, it
stayed alive until stdin closed, 93 s in the live run), the status is the conventional 128 + signal, the leftover record says the
session was interrupted (not "killed or crashed"), the wire log ends at the exchange that was in flight (nothing was written after
it, no `:TRIG:RUN`), and the next session syncs first time and reports the earlier one.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
import siglent_sds2354xhd.selfcal as selfcal
import siglent_sds2354xhd.signals as signals
from fake_scope import FakeScope
from siglent_sds2354xhd import leftover
from siglent_sds2354xhd.errors import ScopeError
from siglent_sds2354xhd.scope import Scope, connect

CHILD = Path(__file__).with_name("signal_child.py")
PROMPT_S = 20.0  # an orderly end takes about 1.5 s here (the slow page is 1 s); the old server waited for stdin: minutes
STOP_OP = "a waveform read"


class Child:
    def __init__(self, kind: str, tmp_path: Path, *args: str, sigint_ignored: bool = False):
        self.wire, self.ready = tmp_path / "wire.log", tmp_path / "ready"
        self.proc = subprocess.Popen([sys.executable, str(CHILD), kind, str(self.wire), str(self.ready), *args],
                                     stdin=subprocess.PIPE if kind == "mcp" else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     # as a non-interactive shell starts a background job: SIGINT ignored, inherited by the child
                                     preexec_fn=(lambda: signal.signal(signal.SIGINT, signal.SIG_IGN)) if sigint_ignored else None)
        self._dog = threading.Timer(120, self.proc.kill)  # never leave a child behind if a test fails
        self._dog.daemon = True
        self._dog.start()

    def wait_ready(self, timeout: float = 40.0) -> None:
        end = time.monotonic() + timeout
        while not self.ready.exists():
            assert self.proc.poll() is None, f"child ended early: {self.proc.stderr.read().decode(errors='replace')}"
            assert time.monotonic() < end, "the exchange to interrupt never started"
            time.sleep(0.01)

    def wires(self) -> list[str]:
        return [json.loads(x) for x in self.wire.read_text().splitlines()] if self.wire.exists() else []

    def send(self, obj: dict) -> None:
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())
        self.proc.stdin.flush()

    def recv(self) -> dict:
        line = self.proc.stdout.readline()
        assert line, f"no reply: {self.proc.stderr.read().decode(errors='replace')}"
        return json.loads(line)

    def handshake(self) -> None:
        self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}})
        assert "result" in self.recv()
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_waveform(self) -> None:
        self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "sds_waveform", "arguments": {"source": "C1", "format": "npy", "check_acquisition": False}}})

    def finish(self, timeout: float = PROMPT_S) -> int:
        try:
            return self.proc.wait(timeout=timeout)
        finally:
            self._dog.cancel()
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()

    def cleanup(self) -> None:
        self._dog.cancel()
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        for f in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if f:
                f.close()


@pytest.fixture
def child(tmp_path):
    made: list[Child] = []

    def make(kind: str, *args: str, sigint_ignored: bool = False) -> Child:
        c = Child(kind, tmp_path, *args, sigint_ignored=sigint_ignored)
        made.append(c)
        return c

    yield make
    for c in made:
        c.cleanup()


def fetch_args() -> list[str]:
    return ["waveform", "C1", "--format", "npy", "--no-acquisition-check"]


def record() -> dict:
    status, data = leftover.read(time.time())
    assert status == leftover.OK, status
    return data


def assert_ended_at_the_exchange_in_flight(c: Child) -> None:
    """The wire log ends at the third page request: nothing was written after the exchange that was in flight, in particular no
    `:TRIG:RUN` (the acquisition the fetch stopped stays stopped, as after a Ctrl-C)."""
    wires = c.wires()
    assert wires[-1].startswith(":WAV:DATA?"), wires[-5:]
    assert sum(w.startswith(":WAV:DATA?") for w in wires) == 3
    assert ":TRIG:STOP" in wires and ":TRIG:RUN" not in wires
    assert not any(w.startswith("*ESE") for w in wires[wires.index(":TRIG:STOP"):])


def assert_recorded_as_interrupted() -> None:
    data = record()
    assert data[leftover.SESSION]["end"] == "interrupted"
    assert data[leftover.STOP]["op"] == STOP_OP  # the stop stays on record: the next status says who stopped it


def assert_next_session_syncs_first_time(monkeypatch, ended: str) -> None:
    fake = FakeScope()
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    with connect(timeout=0.5) as s:
        assert s.sync_method == "ese" and s.sync_info["notes"] == [], s.sync_info
        prev = s.leftover_report()["previous_session"]
    assert prev["ended"].startswith(ended), prev


# --------------------------------------------------------------------------------------------------- the CLI
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_cli_stops_in_order_on_a_signal_during_a_multi_page_fetch(child, monkeypatch, sig):
    c = child("cli", *fetch_args())
    c.wait_ready()
    c.proc.send_signal(sig)
    assert c.finish() == 128 + sig
    err = c.proc.stderr.read().decode()
    assert f"stopped by {sig.name}" in err and "nothing more was sent to the scope" in err
    assert_ended_at_the_exchange_in_flight(c)
    assert_recorded_as_interrupted()
    assert_next_session_syncs_first_time(monkeypatch, "interrupted")


def test_a_kill_is_still_told_apart_from_an_orderly_stop(child, monkeypatch):
    """The control: SIGKILL cannot be handled, so the record has no `end` and the next session says killed or crashed."""
    c = child("cli", *fetch_args())
    c.wait_ready()
    c.proc.send_signal(signal.SIGKILL)
    assert c.finish() == -signal.SIGKILL
    assert "end" not in record()[leftover.SESSION]
    assert_next_session_syncs_first_time(monkeypatch, "not cleanly: killed or crashed")


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_cli_self_cal_quiet_period_is_left_alone_by_a_signal(child, monkeypatch, sig):
    """The quiet period sends nothing. A signal in it ends the command at once, as Ctrl-C always did: the calibration record stays
    (every later session is refused until `self-cal-finish`), nothing is written to the scope after the start command."""
    c = child("cli", "self-cal", "--confirm", "--inputs-disconnected", "--quiet-s", "300")
    c.wait_ready()
    # the child writes the ready file inside the transport write of the start command, BEFORE the driver records phase `sent`: a signal sent
    # right after wait_ready() can land between the two. Poll for the record, then signal.
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        status, rec = selfcal.read_record()
        if status == selfcal.OK and rec["phase"] == selfcal.SENT:
            break
        time.sleep(0.01)
    c.proc.send_signal(sig)
    assert c.finish() == 128 + sig
    wires = c.wires()
    assert wires[-1] == ":SYSTem:SELFCal", wires[-3:]
    status, rec = selfcal.read_record()
    assert status == selfcal.OK and rec["phase"] == selfcal.SENT
    assert record()[leftover.SESSION]["end"] == "interrupted"
    assert "every session is refused until `self-cal-finish`" in c.proc.stderr.read().decode()
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: FakeScope())
    with pytest.raises(ScopeError):
        with connect(timeout=0.5):
            pass


# --------------------------------------------------------------------------------------------- the MCP server
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_mcp_server_ends_in_order_on_a_signal_during_a_multi_page_fetch_with_stdin_open(child, monkeypatch, sig):
    c = child("mcp")
    c.handshake()
    c.call_waveform()
    c.wait_ready()
    t0 = time.monotonic()
    c.proc.send_signal(sig)
    rc = c.finish()  # stdin is STILL OPEN: the old server stayed alive until it closed
    assert rc == 128 + sig
    assert time.monotonic() - t0 < PROMPT_S
    assert_ended_at_the_exchange_in_flight(c)
    assert_recorded_as_interrupted()
    out = [json.loads(x) for x in c.proc.stdout.read().decode().splitlines() if x.strip()]
    for msg in out:  # the error reply is best effort (the process ends right after it); if it came, it is an error that says so
        if msg.get("id") == 2:
            assert msg["result"]["isError"] and "nothing more was sent" in json.dumps(msg)
    assert_next_session_syncs_first_time(monkeypatch, "interrupted")


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_idle_mcp_server_exits_on_a_signal_at_once_with_stdin_open(child, sig):
    c = child("mcp")
    c.handshake()
    time.sleep(0.2)  # the handshake reply is out; the server is idle
    c.proc.send_signal(sig)
    assert c.finish(10) == 128 + sig
    assert c.wires() == []  # no session was ever opened


def test_a_second_signal_during_the_stop_is_ignored_and_the_cleanup_still_runs(child):
    c = child("mcp")
    c.handshake()
    c.call_waveform()
    c.wait_ready()
    c.proc.send_signal(signal.SIGTERM)
    time.sleep(0.15)  # (two signals pending together are handled in signal-number order, so keep them apart)
    c.proc.send_signal(signal.SIGINT)
    assert c.finish() == 128 + signal.SIGTERM  # the first signal handled decides the status
    assert "SIGINT ignored" in c.proc.stderr.read().decode()
    assert_ended_at_the_exchange_in_flight(c)
    assert_recorded_as_interrupted()


def test_a_cli_started_with_sigint_ignored_keeps_ignoring_it(child):
    """R29-4: a background job of a non-interactive shell has SIGINT ignored; the entry point must not take it over."""
    c = child("cli", *fetch_args(), sigint_ignored=True)
    c.wait_ready()
    c.proc.send_signal(signal.SIGINT)
    assert c.finish() == 0  # the fetch ran to its end
    wires = c.wires()
    assert sum(w.startswith(":WAV:DATA?") for w in wires) > 3 and ":TRIG:RUN" in wires
    assert "interrupted" not in c.proc.stderr.read().decode()


def test_an_ignored_signal_stays_ignored_and_only_what_was_replaced_is_put_back():
    old_int, old_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with signals.installed("flag", on_request=lambda n: None) as on:
            assert on is True
            assert signal.getsignal(signal.SIGINT) == signal.SIG_IGN  # left alone
            assert signal.getsignal(signal.SIGTERM) is signals._handler  # the other one is taken over
        assert signal.getsignal(signal.SIGINT) == signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) == old_term
    finally:
        signal.signal(signal.SIGINT, old_int)


# ------------------------------------------------------------------------------------- in-process, no signals
def test_importing_the_library_installs_no_handler_and_checkpoint_does_nothing():
    assert signals.requested() is None
    signals.checkpoint()
    assert signal.getsignal(signal.SIGTERM) is not signals._handler
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_handlers_are_installed_only_inside_the_block_and_put_back():
    old = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
    with signals.installed("flag") as on:
        assert on is True
        assert signal.getsignal(signal.SIGINT) is signals._handler and signal.getsignal(signal.SIGTERM) is signals._handler
    assert (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)) == old
    assert signals.requested() is None


def test_nothing_is_installed_outside_the_main_thread():
    seen = {}

    def run():
        with signals.installed("raise") as on:
            seen["on"] = on

    t = threading.Thread(target=run)
    t.start()
    t.join()
    assert seen["on"] is False
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_raise_mode_raises_the_first_signal_in_the_caller_and_ignores_the_second(capfd):
    with signals.installed("raise"):
        with pytest.raises(signals.StopRequested) as ei:
            signals._handler(signal.SIGTERM, None)
        assert ei.value.signum == signal.SIGTERM and isinstance(ei.value, KeyboardInterrupt)
        signals._handler(signal.SIGINT, None)  # during the cleanup: not raised, not lost silently
        assert signals.requested() == signal.SIGTERM
    assert "SIGINT ignored: SIGTERM was already received" in capfd.readouterr().err


def test_flag_mode_raises_only_at_a_checkpoint_and_starts_the_stop_once():
    started = []
    with signals.installed("flag", on_request=started.append):
        signals.checkpoint()  # nothing asked yet
        signals._handler(signal.SIGTERM, None)  # records, does not raise
        signals._handler(signal.SIGINT, None)
        assert started == [signal.SIGTERM]
        with pytest.raises(signals.StopRequested):
            signals.checkpoint()


def test_a_checkpoint_stops_the_scope_before_anything_is_written():
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None)
    with signals.installed("flag", on_request=lambda n: None):
        signals._handler(signal.SIGINT, None)
        before = len(fake.log)
        with pytest.raises(signals.StopRequested):
            s.query("*IDN?")
        with pytest.raises(signals.StopRequested):
            s.write(":TRIG:RUN")
        assert len(fake.log) == before  # between exchanges: nothing went out
    assert s.out_of_step


def test_no_checkpoint_in_the_raise_mode_of_the_cli():
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None)
    with signals.installed("raise"):
        with pytest.raises(signals.StopRequested):
            signals._handler(signal.SIGINT, None)
        signals.checkpoint()  # cleanup after the raise may still run its (non-writing) code
        assert s.query("*IDN?")


# ------------------------------------------------------------------------------------- MCP server, in process
@pytest.fixture
def stopping_server(monkeypatch):
    fake = FakeScope()
    monkeypatch.setattr(srv, "connect", lambda **kw: scope_mod.connect(**kw))
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    monkeypatch.setattr(srv, "_unresponsive", None)
    monkeypatch.setattr(srv, "REPLY_GRACE_S", 0.0)
    return fake


def test_a_new_tool_call_after_a_stop_was_asked_for_is_refused_and_sends_nothing(stopping_server):
    import asyncio

    from mcp.server.mcpserver.exceptions import ToolError

    with signals.installed("flag", on_request=lambda n: None):
        signals._handler(signal.SIGTERM, None)
        with pytest.raises(ToolError, match="the server is stopping .SIGTERM"):
            asyncio.run(srv.mcp.call_tool("sds_identify", {}))
    assert stopping_server.log == []


def test_a_stop_during_a_call_abandons_it_with_an_error_after_the_session_is_closed(stopping_server):
    import asyncio

    from mcp.server.mcpserver.exceptions import ToolError

    real = Scope.identify

    def identify(self):
        signals._handler(signal.SIGINT, None)  # the signal arrives while the call is in flight
        return real(self)  # its next exchange meets the checkpoint

    with signals.installed("flag", on_request=lambda n: None):
        Scope.identify = identify
        try:
            with pytest.raises(ToolError, match="stopped by SIGINT.*nothing more was sent"):
                asyncio.run(srv.mcp.call_tool("sds_identify", {}))
        finally:
            Scope.identify = real
        status, data = leftover.read(time.time())
        assert status == leftover.OK and data[leftover.SESSION]["end"] == "interrupted"
    assert stopping_server.closed and not srv._lock.locked()


def test_a_signal_during_the_open_stops_before_the_session_sync_writes_anything(stopping_server, monkeypatch):
    """R29-1: the signal comes while the call waits for the cross-process lock or opens USB. The sync used to run in full (`*ESE`
    writes) before the stop was met."""
    import asyncio

    from mcp.server.mcpserver.exceptions import ToolError

    fake = stopping_server
    at_signal = {}

    def opener(*a, **k):
        signals._handler(signal.SIGTERM, None)
        at_signal["n"] = len(fake.log)
        return fake

    monkeypatch.setattr(scope_mod, "open_transport", opener)
    with signals.installed("flag", on_request=lambda n: None):
        with pytest.raises(ToolError, match="stopped by SIGTERM.*nothing more was sent"):
            asyncio.run(srv.mcp.call_tool("sds_identify", {}))
    assert fake.log[at_signal["n"]:] == [] and fake.writes() == []  # the wire log: nothing written, nothing asked
    assert stopping_server.closed and not srv._lock.locked()


class _SilentOnStatus(FakeScope):
    """Goes silent on `:TRIG:STAT?` and, if `signal_on_it`, the signal comes while that read is pending."""

    def __init__(self, signal_on_it: bool):
        super().__init__()
        self.signal_on_it, self.after = signal_on_it, None

    def write(self, command, timeout=None):
        text = (command.decode() if isinstance(command, bytes) else command).strip()
        if text == ":TRIG:STAT?" and self.after is None:
            self.wedged = True
            self.after = len(self.log) + 1  # this command itself was sent; what follows it is "after the signal"
            if self.signal_on_it:
                signals._handler(signal.SIGTERM, None)
        super().write(command, timeout)


def test_a_signal_during_a_missed_reply_stops_before_the_liveness_check_and_says_so(monkeypatch):
    """R29-2: with a stop pending, the liveness check after a missed reply (a dozen commands, two of them `*ESE` writes) is not run."""
    fake = _SilentOnStatus(signal_on_it=True)
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    with signals.installed("flag", on_request=lambda n: None):
        with pytest.raises(signals.StopRequested):
            with connect(timeout=0.5) as s:
                try:
                    s.query(":TRIG:STAT?")
                finally:
                    seen = s  # the Scope object, to look at after the call ended
    assert fake.commands()[fake.after:] == []  # nothing sent after the missed reply: no `*IDN?`, no `*ESE`, no error-queue read
    assert seen.out_of_step and "HAD NOT ANSWERED ':TRIG:STAT?'" in seen.out_of_step and seen.dead is None
    assert record()[leftover.SESSION]["end"] == scope_mod.END_REPLY_OUTSTANDING  # not "interrupted" cleanly, not "hung"
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: FakeScope())
    with connect(timeout=0.5) as s2:  # the next session syncs and says what the record says
        ended = s2.leftover_report()["previous_session"]["ended"]
    assert ended.startswith("interrupted with a reply outstanding") and "not determined" in ended and "hung" not in ended


def test_the_mcp_error_after_a_stop_at_a_missed_reply_says_what_was_not_answered_and_not_that_it_hung(stopping_server, monkeypatch):
    import asyncio

    from mcp.server.mcpserver.exceptions import ToolError

    fake = _SilentOnStatus(signal_on_it=True)
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    with signals.installed("flag", on_request=lambda n: None):
        with pytest.raises(ToolError) as ei:
            asyncio.run(srv.mcp.call_tool("sds_status", {"check_acquisition": False}))
    text = str(ei.value)
    assert "nothing more was sent" in text and "had not answered ':TRIG:STAT?'" in text and "was not checked" in text
    assert "hung" not in text and srv._unresponsive is None  # nothing was determined, so nothing is latched
    assert fake.commands()[fake.after:] == []


def test_without_a_pending_stop_a_missed_reply_is_still_checked_and_reported_as_before():
    """R29-2, the other half: the rule "if a scope stops answering, stop and tell the user" is unchanged without a stop signal."""
    from siglent_sds2354xhd.errors import InstrumentUnresponsive

    fake = _SilentOnStatus(signal_on_it=False)
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    with signals.installed("flag", on_request=lambda n: None):  # handlers installed, no signal received
        with pytest.raises(InstrumentUnresponsive):
            s.query(":TRIG:STAT?")
    assert "*IDN?" in fake.commands()[fake.after:]  # the liveness check ran
    assert s.dead and s._missed_reply is None


def test_a_signal_between_a_write_and_its_error_queue_check_does_not_split_them():
    """R29-7: the confirmation of a write is part of the write's exchange; the stop lands at the next exchange."""
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None)
    with signals.installed("flag", on_request=lambda n: None):
        real = s._send

        def send(*a, **k):
            real(*a, **k)
            signals._handler(signal.SIGINT, None)  # the signal arrives right after the write went out

        s._send = send
        s.write(":TRIG:RUN")  # completes: the error-queue read is not a checkpoint
        assert fake.commands()[-2:] == [":TRIG:RUN", ":SYST:ERR?"]
        assert not s.out_of_step
        with pytest.raises(signals.StopRequested):
            s.query("*IDN?")  # the next exchange meets it
        assert fake.commands()[-1] == ":SYST:ERR?"


def _signal_after_send(s):
    real = s._send

    def send(*a, **k):
        real(*a, **k)
        signals._handler(signal.SIGINT, None)  # the signal arrives right after the write went out

    s._send = send


def test_a_signal_after_slow_writes_command_does_not_split_it_from_its_opc_wait_and_confirmation():
    """R30-3: `slow_write` is write, `*OPC?`, error-queue read: one exchange."""
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None)
    with signals.installed("flag", on_request=lambda n: None):
        _signal_after_send(s)
        s.slow_write("*CLS")  # completes
        assert fake.commands()[-3:] == ["*CLS", "*OPC?", ":SYST:ERR?"]
        with pytest.raises(signals.StopRequested):
            s.query("*IDN?")  # the next exchange meets the stop
        assert fake.commands()[-1] == ":SYST:ERR?"


def test_a_signal_after_the_panel_release_write_does_not_split_it_from_its_confirmation():
    """R30-3: `:SYSTem:REMote OFF` and its error-queue read are one exchange; the stop lands at the read-back."""
    fake = FakeScope()
    fake.state["SYSTem:REMote"] = True
    s = Scope(fake, sleep=lambda x: None)
    s.allow_unverified = True
    with signals.installed("flag", on_request=lambda n: None):
        _signal_after_send(s)
        with pytest.raises(signals.StopRequested):
            s.release_panel()
    assert fake.commands()[-2:] == [":SYSTem:REMote OFF", ":SYST:ERR?"]


class _SilentOnErrorQueue(FakeScope):
    """Goes silent on `:SYST:ERR?` and the signal comes while that read is pending."""

    def write(self, command, timeout=None):
        text = (command.decode() if isinstance(command, bytes) else command).strip()
        if text == ":SYST:ERR?":
            self.wedged = True
            signals._handler(signal.SIGTERM, None)
        super().write(command, timeout)


def test_a_stop_at_a_missed_write_confirmation_leaves_the_scope_out_of_step_with_the_hang_warning():
    """R30-2: the write's confirmation has no `_in_flight` frame, so the stop at the missed reply marks the object itself."""
    fake = _SilentOnErrorQueue()
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    with signals.installed("flag", on_request=lambda n: None):
        with pytest.raises(signals.StopRequested):
            s.write(":TRIG:RUN")
    assert fake.commands()[-1] == ":SYST:ERR?"  # nothing of the liveness check was sent
    assert s.out_of_step and "HAD NOT ANSWERED" in s.out_of_step and s._missed_reply and s.dead is None


def test_installed_leaves_a_signal_alone_whose_previous_handler_was_not_installed_from_python(monkeypatch):
    """R30-6: `signal.getsignal` returns None for a handler installed from C; it cannot be put back, so it is not replaced."""
    real_get = signal.getsignal
    calls = []
    monkeypatch.setattr(signal, "getsignal", lambda s: None if s == signal.SIGTERM else real_get(s))
    monkeypatch.setattr(signal, "signal", lambda s, h: calls.append((s, h)))
    with signals.installed("flag", on_request=lambda n: None) as ok:
        assert ok
        assert [c[0] for c in calls] == [signal.SIGINT] and calls[0][1] is signals._handler
    assert [c[0] for c in calls] == [signal.SIGINT, signal.SIGINT]  # SIGINT put back, SIGTERM never touched
    assert calls[1][1] == real_get(signal.SIGINT)


def test_a_stop_in_the_self_cal_panel_release_says_the_calibration_was_closed_out(monkeypatch):
    """R30-4: the close-out was complete (record removed); the note says so, keeps the error queue, and does not send the user back
    to sds_self_cal_finish."""
    fake = FakeScope()
    fake.selfcal_s = 10.0
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
    s.self_cal_start(confirm=True, inputs_disconnected=True)
    fake.advance(900)

    def stop():
        raise signals.StopRequested(signal.SIGTERM)

    monkeypatch.setattr(s, "release_panel", stop)
    with pytest.raises(signals.StopRequested) as ei:
        s.self_cal_finish()
    note = " ".join(ei.value.__notes__)
    assert "HAD been closed out" in note and "do NOT call sds_self_cal_finish again" in note and "sds_release_panel" in note
    assert "[]" in note  # the error queue read before the stop (empty here)
    assert leftover_selfcal_record_removed()


def leftover_selfcal_record_removed() -> bool:
    return selfcal.read_record()[0] != selfcal.OK


def test_the_mcp_stop_text_does_not_point_at_sds_status_when_the_error_carries_a_self_cal_note(monkeypatch):
    """R30-4: while a self-cal record is left the calibration gate refuses sds_status, so a stop that says to finish again must not
    also say to read `leftover` there."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from mcp.server.mcpserver.exceptions import ToolError

    @contextmanager
    def fake_connect(**kw):
        yield SimpleNamespace(_missed_reply=None, dead=None)

    monkeypatch.setattr(srv, "connect", fake_connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    with pytest.raises(ToolError) as ei:
        with srv.session():
            e = signals.StopRequested(signal.SIGTERM)
            e.add_note("call sds_self_cal_finish again to close it out")
            raise e
    assert "sds_status" not in str(ei.value) and "call sds_self_cal_finish again" in str(ei.value)
    with pytest.raises(ToolError) as ei:
        with srv.session():
            raise signals.StopRequested(signal.SIGTERM)
    assert "sds_status shows `leftover`" in str(ei.value)  # an ordinary stop keeps its pointer


def test_the_stop_thread_exits_at_once_when_idle_and_waits_for_a_call_in_flight(monkeypatch):
    exits = []
    monkeypatch.setattr(signals, "exit_now", exits.append)
    monkeypatch.setattr(srv, "REPLY_GRACE_S", 0.0)
    srv._exit_after_idle(signal.SIGTERM)
    assert exits == [signal.SIGTERM]
    assert srv._lock.locked()  # the stop thread keeps the lock on purpose: no new call may open a session
    srv._lock.release()  # (this test gives it back)
    srv._lock.acquire()  # a call in flight holds it
    try:
        t = threading.Thread(target=srv._exit_after_idle, args=(signal.SIGINT,))
        t.start()
        time.sleep(0.2)
        assert exits == [signal.SIGTERM]  # not yet
        srv._lock.release()  # the call ended
        t.join(5)
        assert exits == [signal.SIGTERM, signal.SIGINT]
    finally:
        if srv._lock.locked():  # never leave the tool lock held: every later MCP test would wait for it
            srv._lock.release()


def test_the_stop_thread_always_gives_a_reply_that_just_left_its_grace_time(monkeypatch):
    sleeps = []
    monkeypatch.setattr(signals, "exit_now", lambda n: None)
    monkeypatch.setattr(srv.time, "sleep", sleeps.append)
    try:
        srv._exit_after_idle(signal.SIGTERM)  # idle: the lock was free
    finally:
        if srv._lock.locked():
            srv._lock.release()
    assert sleeps == [srv.REPLY_GRACE_S]


def test_main_installs_the_flag_handlers_around_the_stdio_loop(monkeypatch):
    seen = {}

    def run(transport):
        seen["handler"] = signal.getsignal(signal.SIGTERM)
        seen["mode"] = signals._mode

    monkeypatch.setattr(srv.mcp, "run", run)
    srv.main()
    assert seen["handler"] is signals._handler and seen["mode"] == "flag"
    assert signal.getsignal(signal.SIGTERM) is not signals._handler


def test_the_conventional_status_is_128_plus_the_signal(monkeypatch):
    called = []
    monkeypatch.setattr(os, "_exit", called.append)
    signals.exit_now(signal.SIGTERM)
    signals.exit_now(signal.SIGINT)
    assert called == [143, 130]

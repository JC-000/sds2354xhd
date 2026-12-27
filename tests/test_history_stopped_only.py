"""The history read reads a stopped acquisition only, and never stops or starts it.

`:HISTory?` first, then `:TRIG:STAT?`: Stop and FStop are read, every other reply is refused before any frame or time command. The
fake models history ON as observed: the status then reads Stop. A running status with history ON was never observed on a unit; the
tests set it by hand."""

import asyncio
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd import leftover
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope

ON = ":HISTory?"
STAT = ":TRIG:STAT?"
FRAME = ":HISTory:FRAMe?"
TIME = ":HISTory:TIME?"
READ = [ON, STAT, FRAME, TIME]
NOT_STOPPED = ["Auto", "Trig'd", "Ready", "Arm", "Roll", "Bogus", "Stopped?", ""]


def mk(status=None):
    """A synced scope with history switched on (the fake then reads Stop). `status`: what `:TRIG:STAT?` answers instead."""
    fake = FakeScope()
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01, health_timeout=0.01)
    fake.advance(100)
    s.sync()
    fake.write(":HISTory ON")
    if status is not None:
        fake.trigger_status = status
    start = len(fake.commands())
    return fake, s, lambda: fake.commands()[start:]


def on_command(fake, fn):
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        fn((cmd.decode("ascii") if isinstance(cmd, bytes) else cmd).strip())

    fake.write = write


def serve(monkeypatch, s):
    @contextmanager
    def connect(**kw):
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)


def test_switching_history_on_stops_the_fake_and_off_resumes_it():
    fake, s, _ = mk()
    assert s.trigger_status() == "Stop"
    fake.write(":HISTory OFF")
    assert s.trigger_status() == "Auto"


@pytest.mark.parametrize("status", ["Stop", "FStop"])
def test_a_stopped_unit_is_read_with_no_stop_and_no_run(status):
    fake, s, sent = mk(status)
    out = s.history_frames()
    assert sent() == READ and out["frame"] == 1 and out["time"] == "07:48:09.253827"
    assert fake.trigger_status == status and leftover.read(fake.now())[1].get(leftover.STOP) is None


def test_a_frame_selection_is_written_after_the_status_read():
    fake, s, sent = mk()
    assert s.history_frames(frame=24)["frame"] == 24
    assert sent() == [ON, STAT, ":HISTory:FRAMe 24", ":SYST:ERR?", FRAME, TIME]


@pytest.mark.parametrize("frame", [None, 1])
@pytest.mark.parametrize("status", NOT_STOPPED)
def test_any_other_status_is_refused_with_only_the_two_reads_sent(status, frame):
    fake, s, sent = mk(status)
    with pytest.raises(ScopeError, match="nothing was stopped or changed") as info:
        s.history_frames(frame=frame)
    text = str(info.value)
    running = status in ("Auto", "Trig'd", "Ready", "Arm", "Roll")
    assert f"answered {status!r}" in text and ("(running)" in text) == running
    assert ("not a status the driver knows" in text) != running and "sds_control stop" in text
    assert sent() == [ON, STAT] and fake.trigger_status == status and s.out_of_step is None
    assert leftover.read(fake.now())[1].get(leftover.STOP) is None


def test_history_off_is_reported_as_off_after_one_query():
    fake, s, sent = mk()
    fake.write(":HISTory OFF")
    start = len(sent())
    with pytest.raises(NotAllowed, match="history is switched off"):
        s.history_frames(frame=1)
    assert sent()[start:] == [ON]


@pytest.mark.parametrize("lost", READ)
def test_a_silent_unit_is_an_error_and_latches_the_mcp_server(lost, monkeypatch):
    fake, s, sent = mk()

    def hang(text):
        if text == lost:
            fake.replies.clear()
            fake.wedged = True

    on_command(fake, hang)
    serve(monkeypatch, s)
    with pytest.raises(ToolError):
        asyncio.run(srv.mcp.call_tool("sds_history_frames", {}))
    assert srv._unresponsive and s.dead
    n = len(sent())
    with pytest.raises(ToolError, match="latched"):
        asyncio.run(srv.mcp.call_tool("sds_history_frames", {}))
    assert len(sent()) == n and ":TRIG:STOP" not in sent() and ":TRIG:RUN" not in sent()


def test_a_silent_unit_raises_the_latching_error_from_the_library():
    fake, s, _ = mk()

    def hang(text):
        if text == STAT:
            fake.replies.clear()
            fake.wedged = True

    on_command(fake, hang)
    with pytest.raises(InstrumentUnresponsive):
        s.history_frames()


def test_the_mcp_tool_returns_the_refusal_text(monkeypatch):
    fake, s, sent = mk("Auto")
    serve(monkeypatch, s)
    with pytest.raises(ToolError) as info:
        asyncio.run(srv.mcp.call_tool("sds_history_frames", {}))
    text = str(info.value)
    assert "answered 'Auto' (running)" in text and "nothing was stopped or changed" in text
    assert sent() == [ON, STAT] and not srv._unresponsive


@pytest.mark.parametrize("at", range(len(READ)), ids=READ)
def test_nothing_is_sent_after_an_interrupt_at_any_exchange(at):
    fake, s, sent = mk()

    def interrupt(text):
        if len(sent()) == at + 1:
            raise KeyboardInterrupt()

    on_command(fake, interrupt)
    with pytest.raises(KeyboardInterrupt):
        s.history_frames()
    assert sent() == READ[:at + 1] and s.out_of_step

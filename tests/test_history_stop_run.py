"""The history read stops and runs the acquisition by the rule of the waveform fetch (review round 58).

Stop/FStop: read, no stop, no run. Running in AUTO or NORMal (sequence off): stop, confirm, read, read the status again, run only if it
reads stopped. Anything else: refused before any stop. A stop that did not take: no read, no run."""

import asyncio
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd import leftover
from siglent_sds2354xhd.errors import CommandRejected, InstrumentUnresponsive, NoReply, ScopeError
from siglent_sds2354xhd.scope import Scope

ON = ":HISTory?"
STAT = ":TRIG:STAT?"
MODE = ":TRIG:MODE?"
SEQ = ":ACQ:SEQ?"
STOP = ":TRIG:STOP"
RUN = ":TRIG:RUN"
ERR = ":SYST:ERR?"
FRAME = ":HISTory:FRAMe?"
TIME = ":HISTory:TIME?"

READ_STOPPED = [ON, STAT, FRAME, TIME]
BEFORE_STOP = [ON, STAT, MODE, SEQ]
READ_RUNNING = BEFORE_STOP + [STOP, ERR, STAT, FRAME, TIME, STAT, RUN, ERR]


def mk(status="Auto", mode="AUTO", *, then=()):
    """A synced scope with history on, the unit reading `status`. `then`: scripted replies to the status reads, first to last (None:
    the fake's own state); after they run out the fake answers from its state."""
    fake = FakeScope()
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01, health_timeout=0.01)
    fake.advance(100)
    s.sync()
    fake.generic[(("HISTORY", ""),)] = "ON"
    fake.trigger_status = status
    fake.state["TRIGger:MODE"] = mode
    script = list(then)
    real = fake.respond

    def respond(cmd):
        if cmd.strip() == STAT and script:
            reply = script.pop(0)
            if reply is not None:
                return reply.encode() + b"\n"
        return real(cmd)

    fake.respond = respond
    start = len(fake.commands())
    return fake, s, lambda: fake.commands()[start:]


def recorded(fake):
    status, data = leftover.read(fake.now())
    return data.get(leftover.STOP) if status == leftover.OK else None


def on_command(fake, fn):
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        fn((cmd.decode("ascii") if isinstance(cmd, bytes) else cmd).strip())

    fake.write = write


# ------------------------------------------------------------------------------------------------------- the classification
@pytest.mark.parametrize("status", ["Stop", "FStop"])
def test_a_stopped_unit_is_read_with_no_stop_and_no_run(status):
    fake, s, sent = mk(status)
    out = s.history_frames()
    assert sent() == READ_STOPPED and "acquisition" not in out and out["frame"] == 1
    assert fake.trigger_status == status and recorded(fake) is None


@pytest.mark.parametrize("mode", ["AUTO", "NORMal"])
@pytest.mark.parametrize("status", ["Auto", "Trig'd", "Ready", "Arm"])
def test_an_accepted_running_status_is_stopped_read_and_run_after_a_status_read(status, mode):
    fake, s, sent = mk(status, mode)
    out = s.history_frames()
    assert sent() == READ_RUNNING
    assert out["acquisition"] == "running again (it was running when found)" and "warnings" not in out
    assert recorded(fake) is None


@pytest.mark.parametrize("status", ["", "Bogus", "Stopped?"])
def test_an_unknown_or_empty_status_is_refused_before_any_stop(status):
    fake, s, sent = mk(then=[status])
    with pytest.raises(ScopeError, match="not a status the driver knows") as info:
        s.history_frames()
    assert repr(status) in str(info.value)
    assert sent() == [ON, STAT] and recorded(fake) is None


@pytest.mark.parametrize("status,mode", [("Ready", "SINGle"), ("Arm", "SINGle"), ("Ready", "FTRIG"), ("Arm", "FTRIG"), ("Roll", "AUTO")])
def test_a_running_state_a_plain_run_would_not_restore_is_refused(status, mode):
    fake, s, sent = mk(status, mode)
    with pytest.raises(ScopeError, match="refused, nothing was stopped") as info:
        s.history_frames()
    assert status in str(info.value) and mode in str(info.value)
    assert sent() == [ON, STAT, MODE] and recorded(fake) is None and fake.trigger_status == status


def test_a_running_sequence_capture_is_refused():
    fake, s, sent = mk()
    fake.state["ACQuire:SEQuence"] = True
    with pytest.raises(ScopeError, match="sequence mode"):
        s.history_frames()
    assert sent() == BEFORE_STOP and recorded(fake) is None


def test_a_refused_state_also_refuses_a_frame_selection():
    fake, s, sent = mk("Ready", "SINGle")
    with pytest.raises(ScopeError, match="refused"):
        s.history_frames(frame=1)
    assert sent() == [ON, STAT, MODE]


def test_the_record_of_the_driver_stop_carries_the_trigger_mode():
    fake, s, _ = mk(mode="NORMal")
    seen = []
    on_command(fake, lambda text: seen.append(recorded(fake)) if text == STOP else None)
    s.history_frames()
    assert seen[0]["op"] == "a history read" and seen[0]["mode"] == "NORMal"


# ------------------------------------------------------------------------------------------------------- the stop did not take
@pytest.mark.parametrize("after", ["Auto", "Ready", "", "Bogus"])
def test_a_stop_that_did_not_take_reads_nothing_and_sends_no_run(after):
    fake, s, sent = mk(then=[None, after])
    with pytest.raises(ScopeError, match="the stop did not take effect") as info:
        s.history_frames(frame=1)
    assert "The history was not read, and no run was sent" in str(info.value)
    assert sent() == BEFORE_STOP + [STOP, ERR, STAT]
    assert recorded(fake) is not None  # the driver sent a stop and no run: a later status says so


def rejected_stop(fake):
    on_command(fake, lambda text: fake.push_error(-200, "Execution error") if text == STOP else None)


def test_a_rejected_stop_that_reads_stopped_is_followed_by_the_run():
    fake, s, sent = mk()
    rejected_stop(fake)
    with pytest.raises(ScopeError):
        s.history_frames()
    got = sent()
    assert got[got.index(STOP):].count(RUN) == 1 and got[got.index(RUN) - 1] == STAT and FRAME not in got


def test_a_rejected_stop_that_reads_running_is_not_followed_by_a_run():
    fake, s, sent = mk()
    real = fake.respond
    fake.respond = lambda c: None if c.strip() == STOP else real(c)  # not acted on ...
    rejected_stop(fake)  # ... and an error queued
    with pytest.raises(ScopeError) as info:
        s.history_frames()
    assert RUN not in sent() and FRAME not in sent() and "no run was sent" in " ".join(info.value.__notes__)


# ------------------------------------------------------------------------------------------------------- the status before the run
@pytest.mark.parametrize("seen", ["Auto", "Trig'd", "Ready", "Arm", "", "Bogus"])
def test_no_run_unless_the_status_reads_stopped_right_before_it(seen):
    fake, s, sent = mk(then=[None, None, seen])
    out = s.history_frames()
    assert sent() == READ_RUNNING[:READ_RUNNING.index(RUN)]
    assert out["frame"] == 1 and out["acquisition"].startswith("NOT set running again")
    assert repr(seen) in out["warnings"][0] and "no run was sent" in out["warnings"][0]


def test_a_missed_status_read_before_the_run_sends_no_run():
    fake, s, sent = mk()
    reads = []

    def lose_third(text):
        if text == STAT:
            reads.append(text)
            if len(reads) == 3:
                fake.replies.clear()

    on_command(fake, lose_third)
    out = s.history_frames()
    assert RUN not in sent() and "could not be read after the history read" in out["warnings"][0]


def garbled_time(fake):
    on_command(fake, lambda text: fake.replies.__setitem__(-1, b"garbage\n") if text == TIME else None)


def test_after_an_ordinary_error_the_run_goes_out_after_a_stopped_status():
    fake, s, sent = mk()
    garbled_time(fake)
    with pytest.raises(ScopeError, match="unexpected"):
        s.history_frames()
    assert sent() == READ_RUNNING


@pytest.mark.parametrize("seen", ["Ready", "Auto", "", "Bogus"])
def test_after_an_ordinary_error_no_run_unless_the_status_reads_stopped(seen):
    fake, s, sent = mk(then=[None, None, seen])
    garbled_time(fake)
    with pytest.raises(ScopeError, match="unexpected") as info:
        s.history_frames()
    assert sent() == READ_RUNNING[:READ_RUNNING.index(RUN)]
    assert "no run was sent" in " ".join(info.value.__notes__)


# ------------------------------------------------------------------------------------------------------- interrupts
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("at", range(len(READ_RUNNING)), ids=[f"{i}-{c}" for i, c in enumerate(READ_RUNNING)])
def test_nothing_is_sent_after_an_interrupt_at_any_exchange(at, exc):
    fake, s, sent = mk()

    def interrupt(text):
        if len(sent()) == at + 1:
            raise exc()

    on_command(fake, interrupt)
    with pytest.raises(exc) as info:
        s.history_frames()
    assert sent() == READ_RUNNING[:at + 1] and s.out_of_step
    stop_at = READ_RUNNING.index(STOP)
    assert (recorded(fake) is not None) == (at >= stop_at)
    assert ("left STOPPED" in " ".join(getattr(info.value, "__notes__", []))) == (at >= stop_at)


@pytest.mark.parametrize("at", range(len(READ_STOPPED)))
def test_an_interrupt_in_a_read_of_a_stopped_unit_sends_nothing_more(at):
    fake, s, sent = mk("Stop")

    def interrupt(text):
        if len(sent()) == at + 1:
            raise KeyboardInterrupt()

    on_command(fake, interrupt)
    with pytest.raises(KeyboardInterrupt):
        s.history_frames()
    assert sent() == READ_STOPPED[:at + 1] and recorded(fake) is None


# ------------------------------------------------------------------------------------------- round 60: a hang, and what was left
def hang_at_the_status_read_before_the_run(fake):
    reads = []

    def hang(text):
        if text == STAT:
            reads.append(text)
            if len(reads) == 3:  # found, stop confirmed, before the run
                fake.replies.clear()
                fake.wedged = True

    on_command(fake, hang)


def test_a_hang_at_the_status_read_before_the_run_is_an_error_not_a_warning():
    fake, s, sent = mk()
    hang_at_the_status_read_before_the_run(fake)
    with pytest.raises(InstrumentUnresponsive) as info:
        s.history_frames()
    assert RUN not in sent() and s.dead and recorded(fake) is not None
    assert "left STOPPED" in " ".join(info.value.__notes__)


def test_a_hang_at_the_status_read_before_the_run_latches_the_mcp_server(monkeypatch):
    fake, s, sent = mk()
    hang_at_the_status_read_before_the_run(fake)

    @contextmanager
    def connect(**kw):
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    with pytest.raises(ToolError):
        asyncio.run(srv.mcp.call_tool("sds_history_frames", {}))
    assert srv._unresponsive
    n = len(sent())
    with pytest.raises(ToolError, match="latched"):
        asyncio.run(srv.mcp.call_tool("sds_history_frames", {}))
    assert len(sent()) == n and RUN not in sent()


@pytest.mark.parametrize("lost", [STOP, FRAME, TIME])
def test_a_missed_reply_after_the_stop_says_the_unit_was_left_stopped(lost):
    fake, s, sent = mk()

    def lose(text):
        if text == lost:
            if lost == STOP:
                fake.busy_for(1)  # the reply to the error-queue read that follows the stop is lost
            else:
                fake.replies.clear()

    on_command(fake, lose)
    with pytest.raises((NoReply, ScopeError)) as info:
        s.history_frames()
    said = " ".join(info.value.__notes__)
    assert RUN not in sent() and "no run was sent" in said and "left STOPPED" in said


def test_a_rejected_run_after_the_read_says_the_unit_was_left_stopped():
    fake, s, sent = mk()
    on_command(fake, lambda text: fake.push_error(-200, "Execution error") if text == RUN else None)
    with pytest.raises(CommandRejected) as info:
        s.history_frames()
    said = " ".join(info.value.__notes__)
    assert "the history was read; the restart after it failed" in said and "left STOPPED" in said

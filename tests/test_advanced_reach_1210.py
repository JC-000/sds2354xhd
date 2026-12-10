"""Reaching the advanced measurement state (measurement ON, mode ADVanced) and coming back, 2026-12-10: the one order and the one starting
state of the live run (OFF and SIMPle: `:MEASure ON`, then `:MEASure:MODE ADVanced`; back from ON and ADVanced: `:MEASure:MODE SIMPle`, then
`:MEASure OFF`). Every other start, the other order and any company in the call are refused with nothing sent (no write, and for the combined
call no query either)."""

import asyncio

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import CMDS, cmd_refusal
import siglent_sds2354xhd.mcp_server as srv
from contextlib import contextmanager


def mk(measure=False, mode="SIMPle"):
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    fake.state["MEASure"] = measure
    fake.state["MEASure:MODE"] = mode
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def trace(fake, upto=None):
    """Every command in order, without the error-queue reads after each write."""
    cmds = [c for c in fake.commands() if not c.upper().startswith(":SYST:ERR")]
    return cmds[:upto] if upto else cmds


def test_enter_sends_on_then_advanced_each_read_back_before_the_next():
    fake, s = mk()
    out = s.advanced_reach("enter")
    assert trace(fake, 6) == [":MEAS?", ":MEAS:MODE?", ":MEASure ON", ":MEAS?", ":MEASure:MODE ADVanced", ":MEAS:MODE?"]
    assert fake.writes() == [":MEASure ON", ":MEASure:MODE ADVanced"]
    assert out["reach"] == "enter" and out["sent"] == [":MEASure ON", ":MEASure:MODE ADVanced"]
    assert out["measure_enabled"] is True and out["mode"] == "ADVanced" and fake.errors == []


def test_leave_sends_simple_then_off_each_read_back_before_the_next():
    fake, s = mk(measure=True, mode="ADVanced")
    out = s.advanced_reach("leave")
    assert trace(fake) == [":MEAS?", ":MEAS:MODE?", ":MEASure:MODE SIMPle", ":MEAS:MODE?", ":MEASure OFF", ":MEAS?"]
    assert out["sent"] == [":MEASure:MODE SIMPle", ":MEASure OFF"] and out["measure_enabled"] is False and out["mode"] == "SIMPle"
    assert fake.state["MEASure"] is False and fake.state["MEASure:MODE"] == "SIMPle"


def test_round_trip_leaves_the_unit_as_found_and_the_item_setters_work_in_between():
    fake, s = mk()
    s.advanced_reach("enter")
    s.advanced_config([{"item": 5, "type": "FREQ", "source1": "C2", "enabled": True}])  # refused before: measurement off
    s.advanced_config([{"item": 5, "enabled": False}])
    s.advanced_reach("leave")
    assert fake.state["MEASure"] is False and fake.state["MEASure:MODE"] == "SIMPle"


@pytest.mark.parametrize("direction,measure,mode", [
    # (R45-1: ON + SIMPle is accepted both ways, OFF + ADVanced for `leave`; ON + ADVanced for `enter` and OFF + SIMPle for `leave` are already there)
    ("enter", False, "ADVanced"), ("enter", True, "XYZ"), ("enter", False, "XYZ"), ("leave", True, "XYZ"), ("leave", False, "XYZ"),
])
def test_any_other_starting_state_is_refused_after_the_two_reads_with_nothing_written(direction, measure, mode):
    fake, s = mk(measure=measure, mode=mode)
    with pytest.raises(NotAllowed, match="nothing was sent"):
        s.advanced_reach(direction)
    assert trace(fake) == [":MEAS?", ":MEAS:MODE?"]
    assert fake.writes() == []
    assert fake.state["MEASure"] is measure and fake.state["MEASure:MODE"] == mode


def test_the_refusal_names_the_unverified_row_and_it_cannot_be_bypassed_by_allow_unverified():
    assert CMDS["measure.reach"][0] == "verified" and cmd_refusal("measure.reach") is None
    assert cmd_refusal("measure.reach.other_state")
    fake, s = mk(measure=False, mode="ADVanced")
    s.allow_unverified = True
    with pytest.raises(NotAllowed):
        s.advanced_reach("enter")
    assert fake.writes() == []


@pytest.mark.parametrize("bad", ["", "both", "mode", None, "ADVanced"])
def test_an_unknown_direction_is_refused_with_nothing_sent(bad):
    fake, s = mk()
    with pytest.raises(ValueError):
        s.advanced_reach(bad)
    assert fake.commands() == []


def test_reach_with_anything_else_in_the_call_is_refused_before_any_command():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="alone"):
        s.advanced_reach("enter", alone=False)
    assert fake.commands() == []


def test_a_step_that_does_not_read_back_stops_the_sequence(monkeypatch):
    fake, s = mk()
    # the unit ignores the measurement switch: the first read-back says OFF, so the mode is never sent
    original_query = s.query

    def query(cmd, *a, **k):
        if cmd == ":MEAS?" and ":MEASure ON" in fake.commands():
            return "OFF"
        return original_query(cmd, *a, **k)

    monkeypatch.setattr(s, "query", query)
    with pytest.raises(ScopeError, match="stopped, nothing further sent"):
        s.advanced_reach("enter")
    assert fake.writes() == [":MEASure ON"]


def test_a_rejected_mode_write_stops_before_anything_else(monkeypatch):
    fake, s = mk()
    original_write = s.write

    def write(cmd, **k):
        original_write(cmd, **k)
        if cmd == ":MEASure:MODE ADVanced":
            raise ScopeError("rejected")

    monkeypatch.setattr(s, "write", write)
    with pytest.raises(ScopeError, match="rejected"):
        s.advanced_reach("enter")
    assert fake.writes() == [":MEASure ON", ":MEASure:MODE ADVanced"]


# ---------------------------------------------------------------- through the tool
@pytest.fixture
def tool_fake(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        fake.advance(10)
        yield Scope(fake, sleep=lambda s: None, wallclock=fake.now, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake


def call(**args):
    return asyncio.run(srv.mcp.call_tool("sds_measure_advanced", args))


def test_tool_enter_then_leave(tool_fake):
    call(reach="enter")
    assert tool_fake.writes() == [":MEASure ON", ":MEASure:MODE ADVanced"]
    call(reach="leave")
    assert tool_fake.writes()[2:] == [":MEASure:MODE SIMPle", ":MEASure OFF"]
    assert tool_fake.state["MEASure"] is False and tool_fake.state["MEASure:MODE"] == "SIMPle"


@pytest.mark.parametrize("extra", [
    {"items": [{"item": 3, "enabled": True}]}, {"statistics": True}, {"statistics": False}, {"reset_statistics": True},
    {"settings": {"style": "M1"}},
])
def test_tool_reach_with_anything_else_is_refused_and_nothing_at_all_goes_out(tool_fake, extra):
    with pytest.raises(Exception, match="alone"):
        call(reach="enter", **extra)
    assert tool_fake.commands() == []


def test_tool_refuses_from_the_wrong_state_with_a_trace_of_two_reads_only(tool_fake):
    tool_fake.state["MEASure:MODE"] = "ADVanced"  # measurement OFF with mode ADVanced: `enter` was never observed from there
    with pytest.raises(Exception, match="nothing was sent"):
        call(reach="enter")
    assert tool_fake.writes() == []
    assert [c for c in tool_fake.commands() if not c.upper().startswith(":SYST:ERR")][-2:] == [":MEAS?", ":MEAS:MODE?"]

"""Self-calibration: start returns at once and makes every other session refuse; finish writes ONE `*IDN?` and does ONE patient read.

The model (fake_scope): the command is accepted with no reply, the unit is then silent for `selfcal_s`, then answers again with an empty
error queue (measured on the real unit: it answered while its 'Self Cal finished' dialog was still up). Virtual time throughout."""

import asyncio
import json
import math

import pytest

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd import selfcal
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.state import SharedState

START = ":SYSTem:SELFCal"
GO = {"confirm": True, "inputs_disconnected": True}


def mk(**attrs):
    fake = FakeScope()
    for k, v in attrs.items():
        setattr(fake, k, v)
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)
    return fake, s


def no_status_query(fake):
    assert not any(c.upper().replace(" ", "").endswith(("SELFC?", "SELFCAL?")) for c in fake.commands() + [c for _, c, _ in fake.selfcal_log])


# ------------------------------------------------------------------------------------------------ start: preconditions
@pytest.mark.parametrize("flags", [{}, {"confirm": True}, {"inputs_disconnected": True}])
def test_start_needs_confirm_and_the_inputs_statement_and_sends_nothing(flags):
    fake, s = mk()
    with pytest.raises(NotAllowed):
        s.self_cal_start(**flags)
    assert fake.writes() == [] and not fake.selfcal_started and SharedState().read()[0] == "absent"


@pytest.mark.parametrize("kw", [{"quiet_s": 299}, {"quiet_s": 10_000}, {"quiet_s": 900, "deadline_s": 1000}, {"deadline_s": 99_999}])
def test_start_refuses_figures_outside_the_proven_range(kw):
    fake, s = mk()
    with pytest.raises(ValueError):
        s.self_cal_start(**GO, **kw)
    assert not fake.selfcal_started


def test_start_refuses_unless_every_channel_reads_one_megohm():
    fake, s = mk()
    fake.state["CHANnel3:IMPedance"] = "FIFTy"
    with pytest.raises(ScopeError, match="channel 3"):
        s.self_cal_start(**GO)
    assert not fake.selfcal_started and SharedState().read()[0] == "absent"


def test_start_refuses_with_a_non_empty_error_queue():
    fake, s = mk()
    fake.push_error(-113, "Undefined header")
    with pytest.raises(ScopeError, match="error queue is not empty"):
        s.self_cal_start(**GO)
    assert not fake.selfcal_started


def test_start_refuses_if_the_record_cannot_be_written(tmp_path, monkeypatch):
    d = tmp_path / "ro"
    d.mkdir()
    monkeypatch.setenv("SDS2354XHD_LOCK", str(d / "x.lock"))
    d.chmod(0o500)
    try:
        fake, s = mk()
        with pytest.raises(ScopeError, match="could not be recorded|not writable"):
            s.self_cal_start(**GO)
        assert not fake.selfcal_started  # nothing is sent that the other tools could not be told about
    finally:
        d.chmod(0o700)


def test_start_refuses_while_another_calibration_is_recorded():
    fake, s = mk()
    s.self_cal_start(**GO)
    with pytest.raises(ScopeError, match="already recorded"):
        s.self_cal_start(**GO)
    assert [c for c in fake.commands() if "SELFC" in c.upper()] == [START]


# ------------------------------------------------------------------------------------------------ start: what it does
def test_start_sends_the_command_once_records_it_and_returns_at_once():
    fake, s = mk()
    t0 = fake.now()
    out = s.self_cal_start(**GO)
    assert out["started"] and out["quiet_s"] == 900 and out["deadline_s"] == 1800
    assert fake.now() == t0  # returns at once
    assert [c for c in fake.commands() if "SELFC" in c.upper()] == [START] and fake.selfcal_started
    assert fake.selfcal_log == []  # not even an error-queue check after it: the unit may be busy
    rec = selfcal.record(SharedState().read()[1])
    assert rec["phase"] == "running" and rec["quiet_until"] - rec["started_at"] == 900 and rec["deadline"] - rec["started_at"] == 1800
    assert "INFERRED" in out["note"] and "Self Cal finished" in out["note"] and "never sent" in out["note"]


# ------------------------------------------------------------------------------------------------ the other sessions refuse
def _patch_open(monkeypatch, fake):
    calls = []
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: calls.append(1) or fake)
    return calls


def test_while_a_calibration_is_recorded_connect_refuses_before_opening_anything(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    fake.selfcal_log.clear()
    n = len(fake.commands())
    calls = _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="self-calibration is in progress"):
        with scope_mod.connect():
            pass
    assert calls == [] and len(fake.commands()) == n and fake.selfcal_log == []  # not even a USB open


def test_the_mcp_tools_all_refuse_meanwhile_and_the_finish_tool_closes_it_out(monkeypatch):
    fake = FakeScope()
    fake.selfcal_s = 300.0
    _patch_open(monkeypatch, fake)
    monkeypatch.setattr(srv, "_unresponsive", None)
    call = lambda name, args: asyncio.run(srv.mcp.call_tool(name, args))  # noqa: E731
    out = call("sds_self_cal_start", {"confirm": True, "inputs_disconnected": True})
    assert json.loads(out.content[0].text)["started"] is True
    n = len(fake.commands())
    for name, args in (("sds_status", {}), ("sds_identify", {}), ("sds_health_check", {}), ("sds_errors", {}), ("sds_clock", {}),
                       ("sds_raw_query", {"command": "*IDN?"}), ("sds_set_channel", {"channel": 1, "scale": 0.5})):
        with pytest.raises(Exception, match="self-calibration is in progress"):
            call(name, args)
    assert len(fake.commands()) == n and fake.selfcal_log == []  # nothing at all reached the unit
    with pytest.raises(Exception, match="too early"):
        call("sds_self_cal_finish", {})
    assert len(fake.commands()) == n and fake.selfcal_log == []
    # the quiet period passes (the record is moved back instead of waiting 15 real minutes)
    rec = selfcal.record(SharedState().read()[1])
    SharedState().update(selfcal={**rec, "quiet_until": rec["started_at"]})
    res = json.loads(call("sds_self_cal_finish", {}).content[0].text)
    assert res["finished"] is True and res["status_query_used"] is False and res["error_queue"] == []
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]  # exactly one `*IDN?` reached the busy unit
    assert SharedState().read()[1].get("selfcal") is None
    json.loads(call("sds_status", {}).content[0].text)  # everything works again
    no_status_query(fake)


# ------------------------------------------------------------------------------------------------ finish
def test_finish_refuses_early_and_sends_nothing():
    fake, s = mk()
    s.self_cal_start(**GO)
    fake.advance(899)
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="too early"):
        s.self_cal_finish()
    assert len(fake.commands()) == n and fake.selfcal_log == []


def test_finish_without_a_calibration_refuses():
    fake, s = mk()
    with pytest.raises(ScopeError, match="nothing to finish"):
        s.self_cal_finish()


def test_finish_writes_one_idn_with_the_time_left_as_its_timeout_and_reads_the_error_queue():
    fake, s = mk(selfcal_s=300.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    out = s.self_cal_finish()
    assert out["finished"] and out["error_queue"] == [] and out["answered_after_s"] == 900.0
    assert fake.selfcal_log == []  # the unit was already back: nothing was queued
    idn = [(c, to) for c, to in [(c, to) for c, to in fake.log] if c == "*IDN?"][-1]
    assert idn[1] == 900.0  # deadline (1800) - elapsed (900)
    assert SharedState().read()[1].get("selfcal") is None and s._recently_changed()  # readings count as unsettled afterwards
    no_status_query(fake)


def test_a_silent_unit_is_waited_for_with_one_write_and_one_patient_read_and_nothing_else():
    fake, s = mk(selfcal_s=1500.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    out = s.self_cal_finish()
    assert out["finished"] and out["answered_after_s"] == 1500.0
    assert [(c, to) for _, c, to in fake.selfcal_log] == [("*IDN?", 900.0)]  # queued while busy, nothing else sent
    assert not s.dead and fake.errors == []


def test_a_unit_that_naks_bulk_out_while_busy_is_waited_for_by_the_write_timeout():
    fake, s = mk(selfcal_s=1500.0, selfcal_mode="nak")
    s.self_cal_start(**GO)
    fake.advance(900)
    out = s.self_cal_finish()  # the write blocks until the unit is back (600 s <= the 900 s allowed), then the reply is read
    assert out["finished"] and out["answered_after_s"] == 1500.0 and not s.dead


def test_a_write_that_is_refused_until_the_deadline_is_a_latched_hang_and_leaves_every_tool_refusing(monkeypatch):
    fake, s = mk(selfcal_s=math.inf, selfcal_mode="nak")
    s.self_cal_start(**GO)
    fake.advance(900)
    with pytest.raises(InstrumentUnresponsive, match="hang-class-2 signature") as e:
        s.self_cal_finish()
    assert "cancelled by libusb" in str(e.value) and "replug" in str(e.value) and s.dead
    assert fake.selfcal_log[-1][1:] == ("*IDN?", 900.0)  # waited the whole time left, nothing cancelled earlier
    assert selfcal.record(SharedState().read()[1])["phase"] == "unanswered"
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="owner must look at the screen"):
        with scope_mod.connect():
            pass


def test_silence_until_the_deadline_is_reported_never_retried_and_cleared_only_by_the_owner(monkeypatch):
    fake, s = mk(selfcal_s=math.inf)
    s.self_cal_start(**GO)
    fake.advance(900)
    with pytest.raises(ScopeError, match="did not answer") as e:
        s.self_cal_finish()
    assert "Nothing was aborted, cleared or retried" in str(e.value) and not s.dead  # silence is not a latched hang
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]
    with pytest.raises(ScopeError, match="owner must look at the screen"):
        s.self_cal_finish()  # no second `*IDN?`
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="owner must look at the screen"):
        with scope_mod.connect():
            pass
    n = len(fake.selfcal_log)
    out = s.self_cal_finish(clear=True)
    assert out["cleared"] and out["usb_traffic"] is False and len(fake.selfcal_log) == n
    assert SharedState().read()[1].get("selfcal") is None


def test_a_calibration_that_ends_with_errors_is_closed_out_but_reported():
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    fake.push_error(-200, "Execution error")
    out = s.self_cal_finish()
    assert out["finished"] is False and out["error_queue"] and "NOT empty" in out["inferred_from"]
    assert SharedState().read()[1].get("selfcal") is None


def test_a_wrong_reply_to_the_idn_keeps_every_tool_refusing():
    fake, s = mk(selfcal_s=10.0)
    fake.idn = "Someone,Else,1,2"
    s.self_cal_start(**GO)
    fake.advance(900)
    with pytest.raises(ScopeError, match="unexpected reply"):
        s.self_cal_finish()
    assert selfcal.record(SharedState().read()[1])["phase"] == "unanswered"


def test_a_malformed_record_counts_as_in_progress():
    fake, s = mk()
    SharedState().update(selfcal={"started_at": "x"})
    rec = selfcal.record(SharedState().read()[1])
    assert rec["phase"] == "unreadable"
    with pytest.raises(ScopeError, match="unreadable"):
        s.self_cal_finish()
    s.self_cal_finish(clear=True)
    assert SharedState().read()[1].get("selfcal") is None


def test_the_blocking_form_has_no_traffic_at_all_during_the_quiet_period():
    fake, s = mk(selfcal_s=1200.0)
    t0 = fake.now()
    out = s.self_calibrate(**GO)
    assert out["finished"] and out["started"]["started"]
    assert [(c, to) for _, c, to in fake.selfcal_log] == [("*IDN?", 900.0)]  # the only write in all that time
    assert fake.selfcal_log[0][0] == t0 + 900  # exactly at the end of the quiet period
    no_status_query(fake)


# ------------------------------------------------------------------------------------------------ the status query stays unsendable
@pytest.mark.parametrize("line", [":SYSTem:SELFCal?", ":SYST:SELFC?", "SYST:SELF?", ":SYSTem:SELFCal", ":SYST:SELFC", "*CAL?", "*TST?"])
def test_neither_form_is_sendable_through_a_raw_path_even_in_live_test_mode(line):
    fake, s = mk()
    s.allow_unverified = True
    with pytest.raises(NotAllowed):
        s.raw_query(line) if line.endswith("?") else s.raw_write(line)
    assert not any("SELF" in c.upper() or "CAL?" in c.upper() or "TST" in c.upper() for c in fake.commands())


def test_the_cli_has_the_blocking_form_and_the_recovery_form():
    from siglent_sds2354xhd.cli import _build_parser

    a = _build_parser().parse_args(["self-cal", "--confirm", "--inputs-disconnected", "--quiet-s", "600"])
    assert a.confirm and a.inputs_disconnected and a.quiet_s == 600
    assert _build_parser().parse_args(["self-cal-finish", "--clear"]).clear

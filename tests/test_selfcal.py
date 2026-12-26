"""Self-calibration: start returns at once and makes every other session refuse; finish writes ONE `*IDN?` and does ONE patient read.

The model (fake_scope): the command is accepted with no reply, the unit is then silent for `selfcal_s`, then answers again with an empty
error queue (measured on the real unit: it answered while its 'Self Cal finished' dialog was still up). Virtual time throughout.

The record is its own file (`<lock>.selfcal`), judged only by its own content, and the gate FAILS CLOSED: only its absence opens it."""

import asyncio
import json
import math
import os
import time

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
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
    return fake, s


def no_status_query(fake):
    assert not any(c.upper().replace(" ", "").endswith(("SELFC?", "SELFCAL?")) for c in fake.commands() + [c for _, c, _ in fake.selfcal_log])


def record():
    return selfcal.read_record()


def age_record(seconds, **change):
    """Move the start of the recorded calibration back in BOTH clocks (the real ones: MCP-level tests cannot wait 15 minutes)."""
    status, rec = record()
    assert status == selfcal.OK
    rec = {**rec, "started_at": rec["started_at"] - seconds, "started_mono": rec["started_mono"] - seconds, **change}
    assert selfcal.write_record(rec)


def age_record_from_now(seconds):
    """Make the recorded calibration `seconds` old as the REAL clocks read now, for the paths that read those (MCP, CLI,
    `clear_record`): a record made by `mk()` carries the fake clock's start, which is no point in this machine's monotonic time."""
    status, rec = record()
    assert status == selfcal.OK
    assert selfcal.write_record({**rec, "started_at": time.time() - seconds, "started_mono": selfcal.monotonic() - seconds})


def _patch_open(monkeypatch, fake):
    calls = []
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: calls.append(1) or fake)
    return calls


# ------------------------------------------------------------------------------------------------ start: preconditions
@pytest.mark.parametrize("flags", [{}, {"confirm": True}, {"inputs_disconnected": True}])
def test_start_needs_confirm_and_the_inputs_statement_and_sends_nothing(flags):
    fake, s = mk()
    with pytest.raises(NotAllowed):
        s.self_cal_start(**flags)
    assert fake.writes() == [] and not fake.selfcal_started and record()[0] == selfcal.ABSENT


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
    assert not fake.selfcal_started and record()[0] == selfcal.ABSENT


def test_start_refuses_with_a_non_empty_error_queue():
    fake, s = mk()
    fake.push_error(-113, "Undefined header")
    with pytest.raises(ScopeError, match="error queue is not empty"):
        s.self_cal_start(**GO)
    assert not fake.selfcal_started


def test_start_refuses_if_the_record_cannot_be_written_and_read_back(tmp_path, monkeypatch):
    d = tmp_path / "ro"
    d.mkdir()
    monkeypatch.setenv("SDS2354XHD_LOCK", str(d / "x.lock"))
    d.chmod(0o500)
    try:
        fake, s = mk()
        with pytest.raises(ScopeError, match="could not be written and read back"):
            s.self_cal_start(**GO)
        assert not fake.selfcal_started  # nothing is sent that the other tools could not be told about
    finally:
        d.chmod(0o700)


def test_start_refuses_if_the_read_back_differs(monkeypatch):
    fake, s = mk()
    real = selfcal.read_record
    monkeypatch.setattr(selfcal, "read_record", lambda path=None: (selfcal.OK, {**(real(path)[1] or {"phase": "sending", "started_at": 0, "quiet_s": 1, "deadline_s": 2}), "started_at": -5.0}) if path else real())
    with pytest.raises(ScopeError, match="could not be written and read back"):
        s.self_cal_start(**GO)
    assert not fake.selfcal_started


def test_start_refuses_while_any_record_exists_even_an_unreadable_one():
    fake, s = mk()
    s.self_cal_start(**GO)
    with pytest.raises(ScopeError, match="already exists"):
        s.self_cal_start(**GO)
    assert [c for c in fake.commands() if "SELFC" in c.upper()] == [START]


# ------------------------------------------------------------------------------------------------ start: what it does
def test_start_records_sending_then_sent_sends_once_and_returns_at_once(monkeypatch):
    fake, s = mk()
    seen = []
    real = Scope._send

    def spy(self, command, timeout, mark=True):
        if command == START:
            seen.append(record()[1]["phase"])  # what the record says at the moment the command goes out
        return real(self, command, timeout, mark)

    monkeypatch.setattr(Scope, "_send", spy)
    t0 = fake.now()
    out = s.self_cal_start(**GO)
    assert seen == ["sending"] and record()[1]["phase"] == "sent"
    assert out["started"] and out["quiet_s"] == 900 and out["deadline_s"] == 1800 and fake.now() == t0
    assert [c for c in fake.commands() if "SELFC" in c.upper()] == [START] and fake.selfcal_started
    assert fake.selfcal_log == []  # not even an error-queue check after it: the unit may be busy
    rec = record()[1]
    assert rec["quiet_s"] == 900 and rec["deadline_s"] == 1800
    assert "INFERRED" in out["note"] and "Self Cal finished" in out["note"] and "never sent" in out["note"]
    assert "same lock path" in out["note"]


# ------------------------------------------------------------------------------------------------ the other sessions refuse
def test_while_a_calibration_is_recorded_connect_refuses_before_opening_anything(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    n = len(fake.commands())
    calls = _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="self-calibration is in progress"):
        with scope_mod.connect():
            pass
    assert calls == [] and len(fake.commands()) == n and fake.selfcal_log == []  # not even a USB open


def test_the_refusal_while_it_may_be_running_does_not_point_at_clear(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    with pytest.raises(ScopeError) as e:
        with scope_mod.connect():
            pass
    assert "clear" not in str(e.value) and "owner_checked_screen" not in str(e.value)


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
    age_record(900)  # the quiet period passes (the record is moved back instead of waiting 15 real minutes)
    res = json.loads(call("sds_self_cal_finish", {}).content[0].text)
    assert res["finished"] is True and res["status_query_used"] is False and res["error_queue"] == []
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]  # exactly one `*IDN?` reached the busy unit
    assert record()[0] == selfcal.ABSENT
    json.loads(call("sds_status", {}).content[0].text)  # everything works again
    no_status_query(fake)


# ------------------------------------------------------------------------------------------------ R17-1: the gate fails CLOSED
def _break_state(how, path):
    if how == "future":
        SharedState(path).update(changed_at=1)
        with open(path, "w") as f:
            json.dump({"changed_at": 9e12}, f)
    elif how == "hardlink":
        SharedState(path).update(changed_at=1)
        os.link(path, path + ".twin")
    elif how == "oversized":
        with open(path, "w") as f:
            f.write("x" * 10_000)
    elif how == "corrupt":
        with open(path, "w") as f:
            f.write("{not json")
    elif how == "deleted":
        SharedState(path).update(changed_at=1)
        os.unlink(path)
    elif how == "stamped":  # what in-place stamping leaves behind
        with open(path, "w") as f:
            json.dump({"changed_at": 1}, f)


@pytest.mark.parametrize("how", ["future", "hardlink", "oversized", "corrupt", "deleted", "stamped"])
def test_whatever_happens_to_the_settle_state_file_the_gate_stays_closed(how, monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    _break_state(how, SharedState().path)
    calls = _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="self-calibration is in progress"):
        with scope_mod.connect():
            pass
    assert calls == [] and fake.selfcal_log == []


def test_the_settle_state_recovery_text_cannot_be_mistaken_for_a_way_to_end_a_calibration():
    from siglent_sds2354xhd.state import RECOVERY

    assert "separate file" in RECOVERY and "deleting the state file does not release it" in RECOVERY


@pytest.mark.parametrize("how", ["hardlink", "oversized", "corrupt", "directory", "symlink", "bad_phase", "nan", "negative"])
def test_a_record_that_is_there_but_not_clean_is_refused_not_ignored(how, tmp_path, monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    p = selfcal.record_path()
    good = open(p).read()
    if how == "hardlink":
        os.link(p, p + ".twin")
    elif how == "oversized":
        open(p, "w").write(good + " " * 10_000)
    elif how == "corrupt":
        open(p, "w").write("{")
    elif how == "directory":
        os.unlink(p)
        os.mkdir(p)
    elif how == "symlink":
        os.unlink(p)
        os.symlink(str(tmp_path / "elsewhere"), p)
    elif how == "bad_phase":
        open(p, "w").write(good.replace('"sent"', '"done"'))
    elif how == "nan":
        open(p, "w").write(good.replace('"quiet_s": 900.0', '"quiet_s": NaN'))
    elif how == "negative":
        open(p, "w").write(good.replace('"quiet_s": 900.0', '"quiet_s": -1'))
    assert record()[0] == selfcal.ODD
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="not readable as one"):
        with scope_mod.connect():
            pass
    with pytest.raises(ScopeError, match="not readable as one"):
        s.self_cal_finish()


def test_only_the_absence_of_the_record_opens_the_gate(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    os.unlink(selfcal.record_path())
    assert record()[0] == selfcal.ABSENT
    fake.advance(400)  # the (fake) unit has finished by itself
    _patch_open(monkeypatch, fake)
    with scope_mod.connect():
        pass


# ------------------------------------------------------------------------------------------------ R17-2: nothing can erase the record
def test_in_place_stamping_of_the_settle_state_cannot_touch_the_record(monkeypatch):
    fake, s = mk()
    monkeypatch.setattr(SharedState, "_write_atomic", lambda self, data: (_ for _ in ()).throw(OSError("disk full")))
    s.self_cal_start(**GO)  # its `_send` marks the settle state; the atomic write fails and the state is stamped in place
    assert record()[0] == selfcal.OK and record()[1]["phase"] == "sent"
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="self-calibration is in progress"):
        with scope_mod.connect():
            pass


def test_the_settle_state_never_holds_the_calibration():
    fake, s = mk()
    s.self_cal_start(**GO)
    assert "selfcal" not in SharedState().read()[1]


# ------------------------------------------------------------------------------------------------ finish
def test_finish_refuses_early_and_sends_nothing():
    fake, s = mk()
    s.self_cal_start(**GO)
    fake.advance(899)
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="too early"):
        s.self_cal_finish()
    assert len(fake.commands()) == n and fake.selfcal_log == []


def test_an_early_or_pointless_finish_refuses_before_any_usb_device_is_opened(monkeypatch):
    fake = FakeScope()
    s = Scope(fake, sleep=fake.advance, liveness_timeout=0.01)  # real clocks: `connect` checks the record with the real ones
    calls = _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="nothing to finish"):
        with scope_mod.connect(selfcal="finish"):
            pass
    s.self_cal_start(**GO)
    with pytest.raises(ScopeError, match="too early.*no USB device was opened"):
        with scope_mod.connect(selfcal="finish"):
            pass
    assert calls == []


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
    idn = [(c, to) for c, to in fake.log if c == "*IDN?"][-1]
    assert idn[1] == 900.0  # deadline (1800) - elapsed (900)
    assert record()[0] == selfcal.ABSENT and s._recently_changed()  # readings count as unsettled afterwards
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
    assert record()[1]["phase"] == "unanswered"
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="person at the instrument"):
        with scope_mod.connect():
            pass


def test_silence_until_the_deadline_is_reported_never_retried_and_cleared_only_by_the_person_at_the_instrument(monkeypatch):
    fake, s = mk(selfcal_s=math.inf)
    s.self_cal_start(**GO)
    fake.advance(900)
    with pytest.raises(ScopeError, match="did not answer") as e:
        s.self_cal_finish()
    assert "Nothing was aborted, cleared or retried" in str(e.value) and not s.dead  # silence is not a latched hang
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]
    with pytest.raises(ScopeError, match="person at the instrument"):
        s.self_cal_finish()  # no second `*IDN?`
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="person at the instrument"):
        with scope_mod.connect():
            pass
    n = len(fake.selfcal_log)
    with pytest.raises(NotAllowed, match="owner_checked_screen"):
        s.self_cal_finish(clear=True)  # the flag is required
    out = s.self_cal_finish(clear=True, owner_checked_screen=True)
    assert out["cleared"] and out["usb_traffic"] is False and len(fake.selfcal_log) == n and record()[0] == selfcal.ABSENT


def test_a_calibration_that_ends_with_errors_is_closed_out_but_reported():
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    fake.push_error(-200, "Execution error")
    out = s.self_cal_finish()
    assert out["finished"] is False and out["error_queue"] and "NOT empty" in out["inferred_from"]
    assert record()[0] == selfcal.ABSENT


# ------------------------------------------------------------------------------------------------ R17-3: clear is for the person at the instrument
@pytest.mark.parametrize("phase", ["sending", "sent"])
@pytest.mark.parametrize("at", [0, 899, 1799])
def test_clear_is_refused_while_the_calibration_may_be_running_even_with_the_flag(phase, at):
    fake, s = mk()
    s.self_cal_start(**GO)
    age_record(0, phase=phase)
    fake.advance(at)
    with pytest.raises(NotAllowed, match="may still be running"):
        s.self_cal_finish(clear=True, owner_checked_screen=True)
    assert record()[0] == selfcal.OK
    fake.advance(1800 - at)  # the deadline has passed: now the person at the instrument can release it
    assert s.self_cal_finish(clear=True, owner_checked_screen=True)["cleared"]


def test_clear_needs_the_flag_whatever_the_state_and_the_message_says_who_must_look():
    fake, s = mk()
    s.self_cal_start(**GO)
    fake.advance(5000)  # long past the deadline
    with pytest.raises(NotAllowed, match="person at the instrument"):
        s.self_cal_finish(clear=True)
    assert record()[0] == selfcal.OK
    assert s.self_cal_finish(clear=True, owner_checked_screen=True)["cleared"]


def test_clear_with_nothing_to_clear_says_so():
    fake, s = mk()
    with pytest.raises(ScopeError, match="nothing to finish"):
        selfcal.clear_record(True)


def test_the_mcp_clear_path_needs_the_flag_and_the_cli_has_it(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    age_record_from_now(5000)
    call = lambda args: asyncio.run(srv.mcp.call_tool("sds_self_cal_finish", args))  # noqa: E731
    with pytest.raises(Exception, match="owner_checked_screen"):
        call({"clear": True})
    assert record()[0] == selfcal.OK
    assert json.loads(call({"clear": True, "owner_checked_screen": True}).content[0].text)["cleared"]
    from siglent_sds2354xhd.cli import _build_parser

    a = _build_parser().parse_args(["self-cal-finish", "--clear", "--owner-checked-screen"])
    assert a.clear and a.owner_checked_screen
    assert not _build_parser().parse_args(["self-cal-finish", "--clear"]).owner_checked_screen


def test_the_cli_clear_needs_no_scope_and_no_usb(monkeypatch, capsys):
    fake, s = mk()
    s.self_cal_start(**GO)
    age_record_from_now(5000)
    calls = _patch_open(monkeypatch, fake)
    from siglent_sds2354xhd.cli import main

    assert main(["self-cal-finish", "--clear"]) == 1  # refused without the flag
    assert record()[0] == selfcal.OK
    assert main(["self-cal-finish", "--clear", "--owner-checked-screen"]) == 0
    assert record()[0] == selfcal.ABSENT and calls == []


# ------------------------------------------------------------------------------------------------ R17-4: no deadlock after a latched hang
def test_a_latched_server_can_be_recovered_without_a_restart(monkeypatch):
    fake, s = mk(selfcal_s=math.inf, selfcal_mode="nak")
    s.self_cal_start(**GO)
    fake.advance(900)
    with pytest.raises(InstrumentUnresponsive):
        s.self_cal_finish()  # the record is now 'unanswered'; the real server would latch `_unresponsive` here
    monkeypatch.setattr(srv, "_unresponsive", "the scope is not accepting commands (latched)")
    fake2 = FakeScope()
    _patch_open(monkeypatch, fake2)
    call = lambda name, args: asyncio.run(srv.mcp.call_tool(name, args))  # noqa: E731
    with pytest.raises(Exception, match="latched|person at the instrument"):
        call("sds_status", {})
    # the person at the instrument has looked: clear works although the server is latched (it sends nothing) ...
    assert json.loads(call("sds_self_cal_finish", {"clear": True, "owner_checked_screen": True}).content[0].text)["cleared"]
    # ... and the health check is no longer blocked by the gate, so it clears the latch
    json.loads(call("sds_health_check", {}).content[0].text)
    assert srv._unresponsive is None
    json.loads(call("sds_status", {}).content[0].text)


# ------------------------------------------------------------------------------------------------ R17-5: a record without the command
def test_a_process_that_died_between_the_record_and_the_command_never_makes_finish_claim_a_calibration(monkeypatch):
    fake, s = mk()
    real = Scope._send

    def boom(self, command, timeout, mark=True):
        if command == START:
            raise KeyboardInterrupt  # the process dies before the command goes out
        return real(self, command, timeout, mark)

    monkeypatch.setattr(Scope, "_send", boom)
    with pytest.raises(KeyboardInterrupt):
        s.self_cal_start(**GO)
    monkeypatch.setattr(Scope, "_send", real)
    assert record()[1]["phase"] == "sending" and not fake.selfcal_started
    _patch_open(monkeypatch, fake)
    with pytest.raises(ScopeError, match="UNKNOWN"):
        with scope_mod.connect():
            pass  # still gated: whether the unit got the command is unknown
    fake.advance(900)
    out = s.self_cal_finish()
    assert out["finished"] is False and out["command_sent"] == "unknown" and "UNKNOWN" in out["note"]
    assert "do not assume a calibration was done" in out["note"] and "person at the instrument" in out["note"]
    assert record()[0] == selfcal.ABSENT


# ------------------------------------------------------------------------------------------------ clocks: the conservative reading
def _rec(**kw):
    return {"phase": "sent", "started_at": 1000.0, "started_mono": 50.0, "quiet_s": 900.0, "deadline_s": 1800.0, **kw}


def test_a_forward_wall_clock_step_cannot_end_the_quiet_period_early():
    assert selfcal.elapsed(_rec(), wall=1000.0 + 5000, mono=50.0 + 10) == 10.0  # wall jumped, monotonic did not


def test_a_backward_wall_clock_step_only_lengthens_the_wait():
    assert selfcal.elapsed(_rec(started_at=9000.0), wall=1000.0, mono=50.0 + 2000) == 0.0  # started "in the future": no time has passed
    assert selfcal.elapsed(_rec(), wall=900.0, mono=50.0 + 2000) == 0.0


def test_after_a_reboot_the_monotonic_clock_is_not_believed():
    assert selfcal.elapsed(_rec(started_mono=5e6), wall=1000.0 + 700, mono=100.0) == 700.0


def test_finish_uses_the_conservative_reading(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    s2 = Scope(fake, sleep=fake.advance, wallclock=lambda: fake.now() + 5000, monoclock=fake.now, liveness_timeout=0.01)  # wall jumped
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="too early"):
        s2.self_cal_finish()
    assert len(fake.commands()) == n


# ------------------------------------------------------------------------------------------------ R17-7: a stale or foreign reply
def test_a_reply_that_is_not_this_units_identity_does_not_close_the_calibration_out():
    fake, s = mk(selfcal_s=10.0)
    fake.idn = "Someone,Else,1,2"
    s.self_cal_start(**GO)
    fake.advance(900)
    with pytest.raises(ScopeError, match="not this unit's identity"):
        s.self_cal_finish()
    assert record()[1]["phase"] == "unanswered"


def test_a_reply_that_differs_from_the_identity_recorded_at_the_start_does_not_close_it_out():
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.idn = "Siglent Technologies,SDS2354X HD,OTHER00000002,2.5.0.1.2.3.4"
    fake.advance(900)
    with pytest.raises(ScopeError, match="not this unit's identity"):
        s.self_cal_finish()
    assert record()[1]["phase"] == "unanswered"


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


# ------------------------------------------------------------------------------------------------ round 17c: the low findings
def test_clear_marks_the_settle_state_changed_even_without_a_scope():
    fake, s = mk()
    s.self_cal_start(**GO)
    age_record_from_now(5000)
    SharedState().update(changed_at=1.0)  # long ago
    out = selfcal.clear_record(True, wall=time.time(), mono=selfcal.monotonic())
    assert out["cleared"] and out["settle_state_marked"] is True
    assert abs(SharedState().read()[1]["changed_at"] - time.time()) < 5


def test_the_mcp_clear_path_marks_the_settle_state(monkeypatch):
    fake, s = mk()
    s.self_cal_start(**GO)
    age_record_from_now(5000)
    SharedState().update(changed_at=1.0)
    asyncio.run(srv.mcp.call_tool("sds_self_cal_finish", {"clear": True, "owner_checked_screen": True}))
    assert abs(SharedState().read()[1]["changed_at"] - time.time()) < 5


def test_a_different_boot_means_the_wall_clock_alone_is_believed(monkeypatch):
    rec = {"phase": "sent", "started_at": 1000.0, "started_mono": 50.0, "quiet_s": 900.0, "deadline_s": 1800.0, "boot": "boot-A"}
    monkeypatch.setattr(selfcal, "boot_id", lambda: "boot-B")  # rebooted: the new uptime has already passed the old started_mono
    assert selfcal.elapsed(rec, wall=1000.0 + 259200, mono=50.0 + 100) == 259200.0  # 3 real days, not 100 s
    monkeypatch.setattr(selfcal, "boot_id", lambda: "boot-A")  # same boot: monotonic is believed (and the smaller reading wins)
    assert selfcal.elapsed(rec, wall=1000.0 + 5000, mono=50.0 + 10) == 10.0


def test_without_a_boot_id_the_old_rule_still_applies(monkeypatch):
    rec = {"phase": "sent", "started_at": 1000.0, "started_mono": 50.0, "quiet_s": 900.0, "deadline_s": 1800.0, "boot": None}
    monkeypatch.setattr(selfcal, "boot_id", lambda: None)
    assert selfcal.elapsed(rec, wall=1000.0 + 5000, mono=50.0 + 10) == 10.0
    assert selfcal.elapsed({**rec, "started_mono": 5e6}, wall=1000.0 + 700, mono=100.0) == 700.0


def test_the_record_carries_the_boot_id_and_the_clock_counts_through_sleep(monkeypatch):
    monkeypatch.setattr(selfcal, "boot_id", lambda: "boot-A")
    fake, s = mk()
    s.self_cal_start(**GO)
    assert record()[1]["boot"] == "boot-A"
    a = selfcal.monotonic()
    assert selfcal.monotonic() >= a


def test_an_unreadable_record_cannot_be_cleared_at_once_but_can_once_it_is_old_enough():
    fake, s = mk()
    s.self_cal_start(**GO)
    open(selfcal.record_path(), "w").write("{")  # odd
    assert record()[0] == selfcal.ODD
    with pytest.raises(NotAllowed, match="last written .* s ago"):
        selfcal.clear_record(True)
    assert record()[0] == selfcal.ODD
    old = time.time() - 2 * selfcal.MAX_DEADLINE_S
    os.utime(selfcal.record_path(), (old, old))
    assert selfcal.clear_record(True)["cleared"] is True
    assert record()[0] == selfcal.ABSENT


def test_if_the_unanswered_mark_cannot_be_written_a_second_finish_still_sends_no_second_idn(monkeypatch):
    fake, s = mk(selfcal_s=math.inf)
    s.self_cal_start(**GO)
    fake.advance(900)
    real = selfcal.write_record
    monkeypatch.setattr(selfcal, "write_record", lambda rec, path=None: False if rec.get("phase") == "unanswered" else real(rec, path))
    with pytest.raises(ScopeError, match="could not be rewritten"):
        s.self_cal_finish()
    assert record()[1]["phase"] == "asking"  # the mark failed: the record stays where it was put BEFORE the `*IDN?` went out
    with pytest.raises(ScopeError, match="person at the instrument"):
        s.self_cal_finish()
    other = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now)  # another process reads the same thing now
    with pytest.raises(ScopeError, match="no second `\\*IDN\\?` is sent"):
        other.self_cal_finish()
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]  # still just the one


def test_the_cli_devices_command_is_gated_while_a_calibration_is_recorded(monkeypatch):
    import siglent_sds2354xhd.transport as tr
    from siglent_sds2354xhd.cli import main

    calls = []
    monkeypatch.setattr(tr, "list_usb", lambda: calls.append(1) or [])
    assert main(["devices"]) == 0 and calls == [1]  # no calibration: it lists
    fake, s = mk()
    s.self_cal_start(**GO)
    assert main(["devices"]) == 1 and calls == [1]  # recorded: refused, no descriptor read


# ------------------------------------------------------------------------------------------ the `asking` phase (record before send)
def test_the_record_says_asking_before_the_close_out_idn_goes_out_and_is_removed_when_the_scope_answers():
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    seen = []
    real = fake.write

    def write(cmd, timeout=None):
        seen.append((cmd, record()[1]["phase"] if record()[0] == selfcal.OK else record()[0]))
        real(cmd, timeout)

    fake.write = write
    out = s.self_cal_finish()
    assert seen[0] == ("*IDN?", "asking") and out["finished"] is True and record()[0] == selfcal.ABSENT


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_a_close_out_cut_off_after_its_idn_is_never_followed_by_a_second_idn(exc):
    """Interrupted (or killed: the record on disk is the same) in the patient read. The next finish, in any process, sends nothing:
    the person at the instrument looks at the screen, and the record can be cleared only after the calibration's deadline."""
    fake, s = mk(selfcal_s=math.inf)  # still busy: nothing is answered
    s.self_cal_start(**GO)
    fake.advance(900)

    def read_patient(timeout, clock=None):
        raise exc()

    real_patient = fake.read_patient
    fake.read_patient = read_patient
    with pytest.raises(exc):
        s.self_cal_finish()
    fake.read_patient = real_patient
    assert record()[1]["phase"] == "asking" and s.out_of_step
    other = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
    with pytest.raises(ScopeError, match="cut off .* no second `\\*IDN\\?` is sent") as info:
        other.self_cal_finish()
    assert "person at the instrument" in str(info.value)
    assert [c for _, c, _ in fake.selfcal_log] == ["*IDN?"]  # still just the one
    with pytest.raises(ScopeError, match="cut off"):
        selfcal.gate()  # every other tool keeps refusing, before any USB access
    with pytest.raises(ScopeError, match="cut off"):
        selfcal.precheck_finish(fake.now(), fake.now())  # and a finishing session is refused before it opens USB
    with pytest.raises(NotAllowed, match="owner_checked_screen"):
        selfcal.clear_record(False, fake.now(), fake.now())
    with pytest.raises(NotAllowed, match="may still be running"):
        selfcal.clear_record(True, fake.now(), fake.now())  # before the deadline: the calibration may still be running
    fake.advance(1000)
    assert selfcal.clear_record(True, fake.now(), fake.now())["cleared"] is True and record()[0] == selfcal.ABSENT


def test_if_asking_cannot_be_recorded_the_close_out_idn_is_not_sent(monkeypatch):
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    mark = len(fake.selfcal_log) + len(fake.log)
    real = selfcal.write_record
    monkeypatch.setattr(selfcal, "write_record", lambda rec, path=None: False if rec.get("phase") == "asking" else real(rec, path))
    with pytest.raises(ScopeError, match="nothing was sent: the record could not be moved to phase 'asking'"):
        s.self_cal_finish()
    assert len(fake.selfcal_log) + len(fake.log) == mark and record()[1]["phase"] == "sent"
    monkeypatch.setattr(selfcal, "write_record", real)
    assert s.self_cal_finish()["finished"] is True  # once it can be recorded, the close-out goes ahead


def test_a_record_left_in_sending_still_reports_the_command_as_unknown_after_the_asking_step():
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    assert selfcal.write_record({**record()[1], "phase": "sending"})
    fake.advance(900)
    out = s.self_cal_finish()
    assert out["finished"] is False and out["command_sent"] == "unknown"


# ------------------------------------------------------------------------------------------ round 22: the scope ANSWERED
@pytest.mark.parametrize("how", ["lost reply", "interrupt", "unlink fails"])
def test_a_close_out_whose_idn_was_answered_can_be_run_again_when_what_follows_fails(how, monkeypatch):
    """R22-1. The scope answered `*IDN?` with its identity: the calibration is over and the question is no longer open. A failure
    AFTER that (the error-queue read, an interrupt there, the removal of the record) must leave a record that a second finish closes
    out, as before the `asking` phase existed; it must not lock every tool out until the deadline with an untrue "cut off"."""
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    state = {"n": 0}
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        if cmd == ":SYST:ERR?" and state["n"] == 0:
            state["n"] = 1
            if how == "lost reply":
                fake.replies.clear()  # one lost reply; the scope is alive
            elif how == "interrupt":
                raise KeyboardInterrupt()

    fake.write = write
    if how == "unlink fails":
        real_unlink = selfcal.os.unlink

        def unlink(p, *a, **k):
            if str(p).endswith(".selfcal") and state["n"] < 2:
                state["n"] = 2
                raise PermissionError(1, "Operation not permitted")
            return real_unlink(p, *a, **k)

        monkeypatch.setattr(selfcal.os, "unlink", unlink)
    with pytest.raises(BaseException) as info:
        s.self_cal_finish()
    fake.write = real
    assert record()[1]["phase"] == "sent"  # not `asking`: the scope had answered
    if how == "lost reply":
        assert "call sds_self_cal_finish again" in " ".join(info.value.__notes__)
    again = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)  # a new session
    fake.replies.clear()
    out = again.self_cal_finish()
    assert out["finished"] is True and record()[0] == selfcal.ABSENT
    selfcal.gate()  # open again


def test_a_close_out_that_cannot_move_the_record_back_says_so_and_stays_closed(monkeypatch):
    """The fail-closed corner of R22-1: the answer came, the record could not leave `asking`, and then the error-queue read failed."""
    fake, s = mk(selfcal_s=10.0)
    s.self_cal_start(**GO)
    fake.advance(900)
    real_write = selfcal.write_record
    monkeypatch.setattr(selfcal, "write_record", lambda rec, path=None: False if rec.get("phase") == "sent" else real_write(rec, path))
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        if cmd == ":SYST:ERR?":
            fake.replies.clear()

    fake.write = write
    with pytest.raises(Exception) as info:
        s.self_cal_finish()
    assert record()[1]["phase"] == "asking" and "could not be moved back from 'asking'" in " ".join(info.value.__notes__)


# ------------------------------------------------------------------------------------------ round 23: an ordinary USB error
@pytest.mark.parametrize("where", ["write", "read"])
def test_a_usb_error_in_the_close_out_is_recorded_as_unanswered_not_as_cut_off(where):
    """R23-1. A plain USB error on the `*IDN?` write or in the patient read is not an interrupt and not a kill: `unanswered` (no
    second `*IDN?`, clearable by the owner at once), with a text that says what happened; `asking` stays for interrupts and kills."""
    from siglent_sds2354xhd.errors import TransportError

    fake, s = mk(selfcal_s=math.inf)
    s.self_cal_start(**GO)
    fake.advance(900)
    if where == "write":
        real = fake.write

        def write(cmd, timeout=None):
            if cmd == "*IDN?":
                raise TransportError("USB write failed: injected")
            real(cmd, timeout)

        fake.write = write
    else:
        def read_patient(timeout, clock=None):
            raise TransportError("USB read failed: injected")

        fake.read_patient = read_patient
    with pytest.raises(TransportError) as info:
        s.self_cal_finish()
    note = " ".join(info.value.__notes__)
    assert "recorded as UNANSWERED (not as cut off)" in note and "not held back to the deadline" in note
    assert ("being written" in note) == (where == "write")
    assert record()[1]["phase"] == "unanswered" and s.out_of_step is None
    other = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
    with pytest.raises(ScopeError, match="a USB error during the close-out") as again:
        other.self_cal_finish()
    assert "cut off" not in str(again.value)
    assert len([c for _, c, _ in fake.selfcal_log if c == "*IDN?"]) == (0 if where == "write" else 1)  # never a second one
    assert selfcal.clear_record(True, fake.now(), fake.now())["cleared"] is True  # at once: not held to the deadline


def test_an_interrupt_in_the_close_out_write_still_leaves_asking():
    fake, s = mk(selfcal_s=math.inf)
    s.self_cal_start(**GO)
    fake.advance(900)
    real = fake.write

    def write(cmd, timeout=None):
        if cmd == "*IDN?":
            raise KeyboardInterrupt()
        real(cmd, timeout)

    fake.write = write
    with pytest.raises(KeyboardInterrupt):
        s.self_cal_finish()
    assert record()[1]["phase"] == "asking"

"""The remote lock: reading it, releasing it (OFF only), the self-calibration close-out, and the opt-in debug bracket."""

import asyncio
import json

import pytest

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.safety import check_raw
from siglent_sds2354xhd.scope import Scope


def mk(locked=False):
    fake = FakeScope()
    fake.state["SYSTem:REMote"] = locked
    return fake, Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)


def test_remote_state_reports_the_lock_with_a_plain_note():
    fake, s = mk(locked=True)
    out = s.remote_state()
    assert out["remote_lock"] is True and out["touch_setting"] == "ON" and "front panel and touch screen are locked" in out["note"]
    fake2, s2 = mk()
    assert "note" not in s2.remote_state() and s2.remote_state()["remote_lock"] is False


def test_the_snapshot_and_the_identify_tool_include_the_panel(monkeypatch):
    fake, s = mk(locked=True)
    assert s.snapshot()["panel"]["remote_lock"] is True
    from contextlib import contextmanager

    @contextmanager
    def connect(**kw):
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    res = asyncio.run(srv.mcp.call_tool("sds_identify", {}))
    assert json.loads(res.content[0].text)["panel"]["remote_lock"] is True


def test_release_sends_off_once_reads_back_and_reports():
    fake, s = mk(locked=True)
    out = s.release_panel()
    assert out == {**out, "was_locked": True, "released": True, "remote_lock": False} and "touch" in out["note"]
    assert [c for c in fake.commands() if "REM" in c.upper() and not c.endswith("?")] == [":SYSTem:REMote OFF"]
    assert fake.errors == [] and fake.state["SYSTem:REMote"] is False


def test_release_sends_nothing_when_the_panel_is_not_locked():
    fake, s = mk(locked=False)
    out = s.release_panel()
    assert out["was_locked"] is False and out["released"] is False
    assert fake.writes() == []


def test_remote_on_and_every_touch_set_are_refused_everywhere_even_in_live_test_mode():
    fake, s = mk()
    s.allow_unverified = True
    for cid in ("system.remote_on", "system.touch_set"):
        with pytest.raises(NotAllowed, match="withheld"):
            s._require_verified(cid)
    for line in (":SYSTem:REMote ON", ":SYST:REM OFF", ":SYST:REM 1", ":SYSTem:TOUCh OFF", ":SYST:TOUC ON"):
        with pytest.raises(NotAllowed):
            check_raw(line)
        with pytest.raises(NotAllowed):
            s.raw_write(line)
    assert [c for c in fake.commands() if "REM" in c.upper() or "TOUC" in c.upper()] == []
    assert check_raw(":SYSTem:REMote?")[1] is True and check_raw(":SYST:TOUC?")[1] is True


def test_the_cli_has_release_panel():
    from siglent_sds2354xhd.cli import _build_parser

    assert _build_parser().parse_args(["release-panel"]).cmd == "release-panel"


def test_the_mcp_tool_releases_the_panel(monkeypatch):
    fake, s = mk(locked=True)
    from contextlib import contextmanager

    @contextmanager
    def connect(**kw):
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    res = json.loads(asyncio.run(srv.mcp.call_tool("sds_release_panel", {})).content[0].text)
    assert res["released"] is True and fake.state["SYSTem:REMote"] is False


# ------------------------------------------------------------------ the self-calibration close-out
GO = {"confirm": True, "inputs_disconnected": True}


def test_finish_releases_a_locked_panel_and_says_the_dialog_needs_a_touch():
    fake, s = mk(locked=True)
    fake.selfcal_s = 10.0
    s.self_cal_start(**GO)
    fake.advance(900)
    out = s.self_cal_finish()
    assert out["panel"]["was_locked"] and out["panel"]["released"]
    assert "needs a touch" in out["note"] and fake.state["SYSTem:REMote"] is False
    assert [c for c in fake.commands() if c.startswith(":SYSTem:REMote") and "OFF" in c] == [":SYSTem:REMote OFF"]


def test_finish_leaves_an_unlocked_panel_alone():
    fake, s = mk(locked=False)
    fake.selfcal_s = 10.0
    s.self_cal_start(**GO)
    fake.advance(900)
    out = s.self_cal_finish()
    assert out["panel"]["was_locked"] is False and "remote lock was OFF" in out["note"]
    assert not any(c.endswith(" OFF") and "REM" in c.upper() for c in fake.commands())


# ------------------------------------------------------------------ the opt-in debug bracket
def _connect_with(monkeypatch, fake):
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)


def test_the_bracket_is_off_by_default(monkeypatch, tmp_path):
    fake, _ = mk()
    _connect_with(monkeypatch, fake)
    with scope_mod.connect() as s:
        s.query(":ACQ:SRAT?")
    assert not (tmp_path / "log.txt").exists()
    assert fake.commands().count(":SYSTem:REMote?") == 0


def test_the_bracket_logs_remote_at_open_and_close_with_the_headers_in_between_and_no_serial(monkeypatch, tmp_path):
    log = tmp_path / "log.txt"
    monkeypatch.setenv("SDS2354XHD_DEBUG_REMOTE", str(log))
    fake, _ = mk()
    _connect_with(monkeypatch, fake)
    with scope_mod.connect() as s:
        s.query(":ACQ:SRAT?")
        s.query(":ACQ:SRAT?")
        s.write(":TIM:SCAL 1e-6")
        fake.state["SYSTem:REMote"] = True  # as if something in between locked it
    line = log.read_text().strip()
    assert "remote-bracket" in line and "open=OFF" in line and "close=ON" in line
    assert ":ACQ:SRAT? x2" in line and ":TIM:SCAL" in line and "SYSTem:REMote" not in line.split("sent=")[1]  # its own queries are not "sent in between"
    assert "SDS" not in line and fake.idn.split(",")[2] not in line


def test_the_bracket_is_skipped_while_a_calibration_is_recorded_and_in_the_finish_session(monkeypatch, tmp_path):
    log = tmp_path / "log.txt"
    monkeypatch.setenv("SDS2354XHD_DEBUG_REMOTE", str(log))
    fake, s0 = mk()
    _connect_with(monkeypatch, fake)
    with scope_mod.connect() as s:
        s.self_cal_start(**GO)  # the session that starts it ends with the unit busy
    assert "close=skipped (calibration recorded)" in log.read_text()
    from siglent_sds2354xhd import selfcal

    status, rec = selfcal.read_record()
    selfcal.write_record({**rec, "started_at": rec["started_at"] - 1000, "started_mono": rec["started_mono"] - 1000})  # quiet period over
    n = len(fake.commands()) + len(fake.selfcal_log)
    with scope_mod.connect(selfcal="finish") as s:  # no bracket, no sync: nothing is sent by the session itself
        assert len(fake.commands()) + len(fake.selfcal_log) == n
    assert log.read_text().count("remote-bracket") == 1


# ------------------------------------------------------------------ R17b-1: old errors are not blamed on the release
def test_release_panel_with_an_old_error_in_the_queue_still_reads_back_and_blames_only_new_errors():
    fake, s = mk(locked=True)
    fake.push_error(-113, "Undefined header")  # left by something earlier
    out = s.release_panel()
    assert out["released"] is True and out["remote_lock"] is False
    assert out["errors_before_the_write"] and out["errors_before_the_write"][0]["code"] == -113
    assert "errors_from_the_write" not in out and "rejected" not in out["note"]
    assert fake.state["SYSTem:REMote"] is False


def test_release_panel_reports_a_rejection_only_when_the_write_itself_queued_an_error_and_the_lock_is_still_on():
    from siglent_sds2354xhd.errors import CommandRejected

    fake, s = mk(locked=True)
    real = fake.respond

    def reject(cmd):
        if cmd.upper().startswith(":SYSTEM:REMOTE OFF"):
            fake.push_error(-221, "Settings conflict")
            return None
        return real(cmd)

    fake.respond = reject
    with pytest.raises(CommandRejected, match="Settings conflict"):
        s.release_panel()
    assert fake.state["SYSTem:REMote"] is True


def test_release_panel_with_a_new_error_but_the_lock_off_still_succeeds_and_says_so():
    fake, s = mk(locked=True)
    real = fake.respond

    def odd(cmd):
        out = real(cmd)
        if cmd.upper().startswith(":SYSTEM:REMOTE OFF"):
            fake.push_error(-200, "Execution error")
        return out

    fake.respond = odd
    out = s.release_panel()
    assert out["released"] is True and out["errors_from_the_write"] and "read-back shows the lock is OFF" in out["note"]


# ------------------------------------------------------------------ R17b-2: the bracket's close read cannot reach a calibrating unit
@pytest.mark.parametrize("how", ["future", "corrupt", "deleted", "hardlink"])
def test_the_bracket_close_read_is_skipped_during_a_calibration_whatever_state_the_settle_file_is_in(monkeypatch, tmp_path, how):
    import os

    from siglent_sds2354xhd.state import SharedState

    log = tmp_path / "log.txt"
    monkeypatch.setenv("SDS2354XHD_DEBUG_REMOTE", str(log))
    fake, _ = mk()
    _connect_with(monkeypatch, fake)
    with scope_mod.connect() as s:
        s.self_cal_start(**GO)
        n = len(fake.commands()) + len(fake.selfcal_log)
        path = SharedState().path  # break the settle state AFTER the start, before the session closes
        if how == "future":
            open(path, "w").write(json.dumps({"changed_at": 9e12}))
        elif how == "corrupt":
            open(path, "w").write("{nope")
        elif how == "deleted" and os.path.exists(path):
            os.unlink(path)
        elif how == "hardlink":
            os.link(path, path + ".twin")
    assert "close=skipped (calibration recorded)" in log.read_text()
    assert len(fake.commands()) + len(fake.selfcal_log) == n  # nothing at all went to the unit after the start command
    assert fake.selfcal_log == []

"""The leftover record (`<lock path>.leftover`): the stop record, the marker of a session that did not end cleanly, how they are
reported and cleared, and what an unreadable or unwritable record does. Offline, against the fake scope; the record lives in the
test's temporary directory (the lock path is redirected there by conftest)."""
import asyncio
import json
import os

import pytest

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd import leftover
from siglent_sds2354xhd.errors import NoReply, ScopeError
from siglent_sds2354xhd.scope import Scope

NOW = 1000.0


def mk(fake=None):
    fake = fake or FakeScope()
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01, health_timeout=0.01)
    s.allow_unverified = True
    fake.advance(100)
    return fake, s


def hook(fake, on_write):
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        on_write((cmd.decode("ascii") if isinstance(cmd, bytes) else cmd).strip())

    fake.write = write
    return real


def on_disk(fake=None):
    return leftover.read(fake.now() if fake else 1e12)


def path():
    return leftover.record_path()


def put(text: str | bytes) -> None:
    with open(path(), "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode())


# ============================================================================== the file and its rules
def test_only_a_file_that_does_not_exist_is_absent_and_a_clean_one_round_trips():
    assert leftover.read(NOW) == (leftover.ABSENT, {})
    data = {"v": 1, "stop": leftover.entry(NOW, 5.0, op="a multi-page waveform read", mode=None, idn=None)}
    assert leftover.write(data, NOW) and leftover.read(NOW) == (leftover.OK, data)
    assert path().endswith(".lock.leftover")  # next to the lock that guards it
    assert leftover.remove() is None and leftover.read(NOW)[0] == leftover.ABSENT and leftover.remove() is None


@pytest.mark.parametrize("content", [
    b"", b"not json", b"[]", b"null", b'{"v": 2}', b'{"stop": {"at": 1}}', b'{"v": 1, "stop": []}', b'{"v": 1, "stop": {}}',
    b'{"v": 1, "stop": {"at": "soon"}}', b'{"v": 1, "stop": {"at": NaN}}', b'{"v": 1, "stop": {"at": true}}',
    b'{"v": 1, "stop": {"at": 1, "mono": "x"}}', b'{"v": 1, "stop": {"at": 1, "op": 3}}', b'{"v": 1, "session": {"at": 1, "pid": "1"}}',
    b'{"v": 1, "previous_session": {"at": 1, "count": 1.5}}', b'{"v": 1, "stop": {"at": 1006}}', b"x" * 5000,
    b'{"v": 1, "stop": ' + b"[" * 3000 + b"]" * 3000 + b"}",
])
def test_anything_that_is_not_a_clean_record_is_odd(content):
    put(content)
    assert leftover.read(NOW) == (leftover.ODD, {})


def test_a_time_slightly_ahead_of_the_clock_is_believed_and_one_far_ahead_is_not():
    put(json.dumps({"v": 1, "stop": {"at": NOW + 4}}))
    assert leftover.read(NOW)[0] == leftover.OK
    put(json.dumps({"v": 1, "stop": {"at": NOW + 6}}))
    assert leftover.read(NOW)[0] == leftover.ODD


def test_a_symlink_a_hard_link_a_directory_and_a_fifo_are_odd_and_never_followed(tmp_path):
    good = json.dumps({"v": 1, "stop": {"at": 1.0}})
    target = tmp_path / "elsewhere"
    target.write_text(good)
    os.symlink(target, path())
    assert leftover.read(NOW)[0] == leftover.ODD
    os.unlink(path())
    os.link(target, path())
    assert leftover.read(NOW)[0] == leftover.ODD  # a second link: it could be another file we must not treat as ours
    os.unlink(path())
    os.mkdir(path())
    assert leftover.read(NOW)[0] == leftover.ODD and leftover.remove() is not None  # and it cannot be unlinked: said, not raised
    os.rmdir(path())
    os.mkfifo(path())
    assert leftover.read(NOW)[0] == leftover.ODD  # and the read did not block
    assert leftover.remove() is None


def test_update_never_touches_an_odd_file_and_says_why():
    put("garbage")
    why = leftover.update(lambda d: d.__setitem__("stop", leftover.entry(NOW, 1.0)), NOW)
    assert why and "UNKNOWN" in why and open(path()).read() == "garbage"


def test_update_removes_a_record_with_no_entry_left_and_does_not_write_when_nothing_changes(monkeypatch):
    assert leftover.update(lambda d: d.__setitem__("stop", leftover.entry(NOW, 1.0, op="x")), NOW) is None
    writes = []
    real = leftover.write
    monkeypatch.setattr(leftover, "write", lambda *a, **k: writes.append(1) or real(*a, **k))
    assert leftover.update(lambda d: None, NOW) is None and writes == []
    assert leftover.update(lambda d: d.pop("stop"), NOW) is None and writes == [] and not os.path.exists(path())


def test_a_write_that_does_not_read_back_is_reported_not_trusted(monkeypatch):
    monkeypatch.setattr(leftover.os, "replace", lambda a, b: None)  # the rename "succeeds" but nothing is there
    why = leftover.update(lambda d: d.__setitem__("stop", leftover.entry(NOW, 1.0)), NOW)
    assert why and "could not be written and read back" in why


def test_a_failed_write_leaves_no_temporary_file_behind(monkeypatch):
    def refuse(a, b):
        raise OSError("read-only file system")

    monkeypatch.setattr(leftover.os, "replace", refuse)
    assert leftover.update(lambda d: d.__setitem__("stop", leftover.entry(NOW, 1.0)), NOW)
    assert not [n for n in os.listdir(os.path.dirname(path())) if "leftover" in n]


def test_the_age_is_the_smaller_of_the_two_clocks_and_only_the_wall_clock_across_boots(monkeypatch):
    from siglent_sds2354xhd import selfcal

    monkeypatch.setattr(selfcal, "_BOOT", ["boot-a"])
    e = leftover.entry(1000.0, 50.0)
    assert e["boot"] == "boot-a"
    assert leftover.age(e, 1100.0, 80.0) == 30.0  # the wall clock stepped forward: the monotonic time is believed
    assert leftover.age(e, 1010.0, 150.0) == 10.0
    monkeypatch.setattr(selfcal, "_BOOT", ["boot-b"])
    assert leftover.age(e, 1100.0, 3.0) == 100.0  # another boot: the monotonic clock is not comparable


# ============================================================================== the stop record
def test_the_stop_is_recorded_before_it_is_sent_and_removed_after_the_confirmed_run():
    fake, s = mk()
    seen = {}

    def on_write(text):
        if text == ":TRIG:STOP":
            seen["at_stop"] = on_disk(fake)
        elif text == ":WAV:DATA?" and "at_data" not in seen:
            seen["at_data"] = on_disk(fake)

    hook(fake, on_write)
    wf = s.fetch_waveform("C1", points=100, max_chunk=40)
    status, data = seen["at_stop"]
    assert status == leftover.OK and data["stop"]["op"] == "a waveform read"  # already on disk when the stop went out
    assert "stop" in seen["at_data"][1]
    assert wf.count == 100 and fake.trigger_status == "Auto" and on_disk(fake) == (leftover.ABSENT, {})


def test_a_single_page_fetch_and_a_fetch_of_a_stopped_acquisition_record_nothing():
    fake, s = mk()
    s.fetch_waveform("C1", points=100)
    assert not os.path.exists(path())
    s.stop()
    fake.advance(10)
    s.fetch_waveform("C1", points=100, max_chunk=40)
    assert not os.path.exists(path())


@pytest.mark.parametrize("how", ["interrupt", "silence", "killed"])
def test_a_later_session_is_told_that_the_driver_left_the_acquisition_stopped_and_nothing_is_restarted(how):
    fake, s = mk()

    class Killed(BaseException):
        """Stands for the process dying: no handler of the driver may be relied on (the test only checks the file)."""

    def on_write(text):
        if text == ":WAV:DATA?":
            if how == "silence":
                fake.replies.clear()
                return
            raise KeyboardInterrupt() if how == "interrupt" else Killed()

    real = hook(fake, on_write)
    with pytest.raises({"interrupt": KeyboardInterrupt, "silence": NoReply, "killed": Killed}[how]) as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    if how == "interrupt":
        assert "the stop is recorded" in " ".join(info.value.__notes__)
    fake.write = real
    fake.replies.clear()
    assert fake.trigger_status == "Stop" and on_disk(fake)[1]["stop"]["op"] == "a waveform read"

    fake.advance(60)
    _, later = mk(fake)  # a new session: nothing in memory
    later.sync()
    mark = len(fake.log)
    snap = later.snapshot(check_acquisition=False)
    told = snap["leftover"]["stopped_by_driver"]
    assert told["operation"] == "a waveform read" and 150 < told["age_s"] < 400 and told["trigger_status"] == "Stop"
    assert "THE DRIVER STOPPED THE ACQUISITION" in told["note"] and "Nothing is restarted automatically" in told["note"]
    assert ":TRIG:RUN" not in fake.commands()[mark:] and fake.trigger_status == "Stop"  # report only
    assert "stopped_by_driver" in later.snapshot(check_acquisition=False)["leftover"]  # it stays until something changes
    later.run()  # the person's explicit act
    assert "stop" not in on_disk(fake)[1] and "stopped_by_driver" not in later.snapshot(check_acquisition=False)["leftover"]
    if how != "silence":  # the cut-off read also left the pointers changed: that entry is the next waveform read's business
        assert set(on_disk(fake)[1]) == {"v", "wav"}
        later.fetch_waveform("C1", points=10)
    assert on_disk(fake) == (leftover.ABSENT, {})


def test_a_stop_entry_is_dropped_when_the_acquisition_is_found_running_again():
    """Someone pressed Run at the front panel (or the kill fell between the confirmed run and the removal of the entry)."""
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    fake.advance(30)
    left = s.snapshot(check_acquisition=False)["leftover"]
    assert "stopped_by_driver" not in left and "no longer reads stopped" in left["stop_record_dropped"] and "Auto" in left["stop_record_dropped"]
    assert "running again" not in left["stop_record_dropped"]  # the status says it is not stopped, no more than that
    assert on_disk(fake) == (leftover.ABSENT, {}) and "stop_record_dropped" not in s.snapshot(check_acquisition=False)["leftover"]


@pytest.mark.parametrize("act", ["stop", "single", "run", "stop_first"])
def test_an_explicit_choice_of_run_state_removes_the_stop_entry(act):
    fake, s = mk()
    s.write(":TRIG:STOP")
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    fake.advance(10)
    if act == "stop_first":
        s.fetch_waveform("C1", points=10, stop_first=True)
    else:
        getattr(s, act)()
    assert on_disk(fake) == (leftover.ABSENT, {})


def test_a_stop_entry_of_another_instrument_is_reported_as_such_and_not_judged_by_this_ones_status():
    fake, s = mk()
    s.identify()
    assert s._leftover_update(lambda d: d.__setitem__(
        "stop", leftover.entry(fake.now(), fake.now(), op="a history read", idn="0123456789abcdef"))) is None
    mark = len(fake.log)
    left = s.leftover_report()
    assert "DIFFERENT instrument" in left["stopped_by_driver"]["note"] and fake.commands()[mark:] == []
    assert "stop" in on_disk(fake)[1]  # kept: this unit running says nothing about the other one
    assert list(s.clear_leftover()["removed"]) == ["stop"] and on_disk(fake) == (leftover.ABSENT, {})


def test_the_identity_is_stored_as_a_hash_never_as_text():
    fake, s = mk()
    s.identify()
    hook(fake, lambda text: None)
    s._record_stop("a history read", None, "x")
    raw = open(path()).read()
    assert s._idn_text.split(",")[2] not in raw and len(json.loads(raw)["stop"]["idn"]) == 16


def test_the_history_read_records_its_stop_too():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    seen = {}

    def on_write(text):
        if text == ":TRIG:STOP":
            seen["at_stop"] = on_disk(fake)
        if text == ":HISTory:TIME?":
            raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.history_frames()
    assert seen["at_stop"][1]["stop"]["op"] == "a history read" and on_disk(fake)[1]["stop"]["op"] == "a history read"
    fake2, s2 = mk()
    os.unlink(path())
    fake2.generic[(("HISTORY", ""),)] = "ON"
    assert s2.history_frames()["frame"] == 1 and not os.path.exists(path())  # a read that completes leaves nothing


# ============================================================================== an unreadable or unwritable record: the tiers
def test_with_an_unreadable_record_the_driver_does_not_stop_a_running_acquisition_by_itself():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    put("garbage")
    for call, instead in ((lambda: s.fetch_waveform("C1", points=100, max_chunk=40), "stop_first=true"),
                          (s.history_frames, "sds_control stop")):
        with pytest.raises(ScopeError, match="refused, nothing was stopped") as info:
            call()
        assert instead in str(info.value) and "clear_leftover" in str(info.value) and "UNKNOWN" in str(info.value)
    assert ":TRIG:STOP" not in fake.commands() and fake.trigger_status == "Auto" and open(path()).read() == "garbage"
    # everything that does not need the driver to stop the acquisition still works
    assert s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)["values"]
    assert s.fetch_waveform("C1", points=100, max_chunk=40, stop_first=True).count == 100  # stopped on the caller's instruction
    s.run()  # an explicit run works; it cannot clear an odd record and does not try to write over it
    assert open(path()).read() == "garbage"
    left = s.snapshot(check_acquisition=False)["leftover"]
    assert left["record"] == "odd" and "UNKNOWN" in left["note"] and "clear_leftover" in left["note"]


def test_the_explicit_clear_removes_an_unreadable_record_and_sends_nothing():
    fake, s = mk()
    put("garbage")
    mark = len(fake.log)
    out = s.clear_leftover()
    assert out["was"] == "odd" and out["cleared"] is True and list(out["removed"]) == ["the unreadable record"]
    assert out["removal_sent_to_scope"].startswith("nothing (the status call itself")
    assert fake.commands()[mark:] == [] and not os.path.exists(path())
    assert s.fetch_waveform("C1", points=100, max_chunk=40).count == 100  # the automatic stop works again


def test_a_record_that_cannot_be_removed_is_said_so():
    fake, s = mk()
    os.mkdir(path())
    out = s.clear_leftover()
    assert out["cleared"] is False and path() in out["note"] and "SDS2354XHD_LOCK" in out["note"]  # the way out, precisely
    assert "self-calibration" in out["note"]


def test_with_an_unwritable_record_the_stop_is_refused_and_nothing_is_stopped(monkeypatch):
    fake, s = mk()
    monkeypatch.setattr(leftover, "write", lambda *a, **k: False)
    with pytest.raises(ScopeError, match="could not be written and read back") as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert "SDS2354XHD_LOCK" in str(info.value) and ":TRIG:STOP" not in fake.commands() and fake.trigger_status == "Auto"
    assert s.snapshot(check_acquisition=False)["leftover"]["problem"]


def test_a_record_update_that_raises_is_a_reason_not_an_exception(monkeypatch):
    fake, s = mk()

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(leftover, "update", boom)
    assert "disk on fire" in s._leftover_update(lambda d: None)
    s.run()  # best-effort clears do not break the command they follow
    assert ":TRIG:RUN" in fake.commands()


def test_the_record_is_only_written_while_the_scope_lock_is_held():
    fake, s = mk()
    fake.holds_lock = False
    assert "lock" in s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(1.0, 1.0)))
    assert not os.path.exists(path())


# ============================================================================== the session marker (connect)
@pytest.fixture
def opened(monkeypatch):
    fake = FakeScope()
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    return fake


def test_the_marker_is_on_disk_before_the_first_command_and_gone_after_a_clean_close(opened):
    seen = []
    hook(opened, lambda text: seen.append(leftover.read(1e12)) if not seen else None)
    with scope_mod.connect() as s:
        status, data = leftover.read(1e12)
        assert status == leftover.OK and data["session"]["pid"] == os.getpid() and "previous_session" not in data
        assert s.snapshot(check_acquisition=False)["leftover"] == {"record": "ok"}
    assert seen[0][1]["session"]["pid"] == os.getpid()  # written before the session sync sent anything
    assert not os.path.exists(path()) and opened.closed


def test_a_session_that_ends_in_an_ordinary_error_is_a_clean_close(opened):
    with pytest.raises(ScopeError):
        with scope_mod.connect() as s:
            s.fetch_waveform("C2")
    assert not os.path.exists(path())


def test_a_session_ended_by_an_interrupt_leaves_its_marker_and_the_next_status_says_so_once(opened):
    with pytest.raises(KeyboardInterrupt):
        with scope_mod.connect():
            raise KeyboardInterrupt()
    assert leftover.read(1e12)[1]["session"]["end"] == "interrupted"
    with scope_mod.connect() as s:
        data = leftover.read(1e12)[1]
        assert data["previous_session"]["end"] == "interrupted" and data["session"].get("end") is None
        prev = s.snapshot(check_acquisition=False)["leftover"]["previous_session"]
        assert prev["ended"].startswith("interrupted") and prev["count"] == 1 and prev["pid"] == os.getpid()
        assert "did not end cleanly" in prev["note"] and "until the next session opens" in prev["note"]
        assert "previous_session" in s.snapshot(check_acquisition=False)["leftover"]  # still there in the same session
    assert leftover.read(1e12)[1]["previous_session"]["shown"] is True
    with scope_mod.connect() as s:  # the next session opens after a status call that completed: it has been seen
        assert "previous_session" not in s.snapshot(check_acquisition=False)["leftover"]
    assert not os.path.exists(path())


def test_a_session_whose_object_is_out_of_step_at_the_close_is_not_a_clean_close(opened):
    with scope_mod.connect() as s:
        real = opened.write

        def write(cmd, timeout=None):
            real(cmd, timeout)
            raise KeyboardInterrupt()

        opened.write = write
        with pytest.raises(KeyboardInterrupt):
            s.query(":ACQ:MDEP?")  # the caller catches the interrupt and leaves the session normally
        opened.write = real
    assert leftover.read(1e12)[1]["session"]["end"] == "interrupted"


def test_killed_sessions_are_counted_and_the_first_one_is_kept_with_its_operation(opened):
    """A killed process runs no handler: its marker simply stays. Two in a row, the first in the middle of a multi-page read."""
    for i in range(2):
        s = Scope(opened, liveness_timeout=0.01, health_timeout=0.01)
        s.session_opened()
        if i == 0:
            s._record_stop("a multi-page waveform read", None, "x")
            opened.trigger_status = "Stop"
    with scope_mod.connect() as s:
        left = s.snapshot(check_acquisition=False)["leftover"]
    prev = left["previous_session"]
    assert prev["count"] == 2 and prev["ended"].startswith("not cleanly: killed or crashed")
    assert prev["operation"] == "a multi-page waveform read" and "stopped_by_driver" in left
    status, data = leftover.read(1e12)
    assert status == leftover.OK and set(data) == {"v", "stop", "previous_session"} and data["previous_session"]["shown"]
    with scope_mod.connect():
        pass
    assert set(leftover.read(1e12)[1]) == {"v", "stop"}  # shown and seen; the stop stays; both sessions closed cleanly


def test_an_unreadable_record_does_not_stop_a_session_from_opening_and_is_left_alone(opened):
    put("garbage")
    with scope_mod.connect() as s:
        assert s.identify().model and open(path()).read() == "garbage"
        assert s.snapshot(check_acquisition=False)["leftover"]["record"] == "odd"
    assert open(path()).read() == "garbage"  # not removed by the close either
    with scope_mod.connect() as s:
        assert s.clear_leftover()["cleared"] is True
        assert leftover.read(1e12)[1]["session"]["pid"] == os.getpid()  # this session's own marker is written again
    assert not os.path.exists(path())


def test_an_unwritable_record_does_not_stop_a_session_from_opening_and_is_reported(opened, monkeypatch):
    monkeypatch.setattr(leftover, "write", lambda *a, **k: False)
    with scope_mod.connect() as s:
        left = s.snapshot(check_acquisition=False)["leftover"]
        assert left["record"] == "absent" and "could not be written" in left["problem"]


def test_a_session_refused_by_the_self_calibration_gate_writes_no_marker(opened):
    from siglent_sds2354xhd import selfcal

    _, s = mk(opened)
    s.self_cal_start(confirm=True, inputs_disconnected=True)
    with pytest.raises(ScopeError, match="self-calibration"):
        with scope_mod.connect():
            pass
    assert not os.path.exists(path()) and selfcal.read_record()[0] == selfcal.OK


# ============================================================================== the front ends
def call(name, args):
    return json.loads(asyncio.run(srv.mcp.call_tool(name, args)).content[0].text)


def test_the_mcp_status_and_identify_show_the_leftovers_and_the_flag_clears_them(opened, monkeypatch):
    monkeypatch.setattr(srv, "_unresponsive", None)
    dead = Scope(opened, liveness_timeout=0.01, health_timeout=0.01)  # a killed call that had stopped the acquisition
    dead.session_opened()
    dead._record_stop("a multi-page waveform read", None, "x")
    opened.trigger_status = "Stop"
    ident = call("sds_identify", {})["leftover"]
    assert "stopped_by_driver" in ident and ident["previous_session"]["operation"] == "a multi-page waveform read"
    status = call("sds_status", {"check_acquisition": False})["leftover"]
    assert "stopped_by_driver" in status and "previous_session" not in status  # the marker was shown once, by identify
    mark = len(opened.log)
    cleared = call("sds_status", {"check_acquisition": False, "clear_leftover": True})["leftover"]
    assert cleared["cleared"]["was"] == "ok" and cleared["cleared"]["cleared"] is True
    assert cleared["cleared"]["removed"]["stop"]["operation"] == "a multi-page waveform read"  # what it said, not only its name
    assert "stopped_by_driver" not in cleared and ":TRIG:RUN" not in opened.commands()[mark:] and opened.trigger_status == "Stop"
    assert not os.path.exists(path())


def test_the_cli_status_shows_the_leftovers_and_has_the_clear_flag(opened, capsys):
    import siglent_sds2354xhd.cli as cli

    dead = Scope(opened, liveness_timeout=0.01, health_timeout=0.01)
    dead._record_stop("a history read", None, "x")
    opened.trigger_status = "Stop"
    assert cli.main(["status", "--no-acquisition-check"]) == 0
    assert "THE DRIVER STOPPED THE ACQUISITION for a history read" in json.loads(capsys.readouterr().out)["leftover"]["stopped_by_driver"]["note"]
    assert cli.main(["status", "--no-acquisition-check", "--clear-leftover"]) == 0
    out = json.loads(capsys.readouterr().out)["leftover"]
    assert out["cleared"]["removed"]["stop"]["operation"] == "a history read" and "age_s" in out["cleared"]["removed"]["stop"]
    assert "stopped_by_driver" not in out and not os.path.exists(path())


def test_a_multi_page_read_through_the_cli_that_is_interrupted_is_reported_by_the_next_status(opened, capsys):
    import siglent_sds2354xhd.cli as cli

    opened.state["WAVeform:MAXPoint"] = 40
    real = hook(opened, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == ":WAV:STAR 40" else None)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["waveform", "C1", "--points", "100", "--no-acquisition-check"])
    opened.write = real
    opened.closed = False
    assert cli.main(["status", "--no-acquisition-check"]) == 0
    left = json.loads(capsys.readouterr().out)["leftover"]
    assert left["stopped_by_driver"]["operation"] == "a waveform read"
    assert left["previous_session"]["ended"].startswith("interrupted") and left["previous_session"]["operation"] == "a waveform read"


# ============================================================================== round 22
def test_a_previous_session_is_not_used_up_by_a_status_call_that_fails_before_it_can_show_it(opened):
    """R22-2. The first status after a killed session is the likeliest one to hit a hiccup: the report is taken LAST in the snapshot,
    and it is dropped only when a later session opens after a status call that completed."""
    with pytest.raises(KeyboardInterrupt):
        with scope_mod.connect():
            raise KeyboardInterrupt()
    with scope_mod.connect() as s:
        real = hook(opened, lambda text: opened.replies.clear() if text == ":SYSTem:TOUCh?" else None)  # the snapshot's LAST query
        with pytest.raises(NoReply):
            s.snapshot(check_acquisition=False)  # the person sees an error, not the report
        opened.write = real
        assert "shown" not in leftover.read(1e12)[1]["previous_session"]
    with scope_mod.connect() as s:
        assert "previous_session" in s.snapshot(check_acquisition=False)["leftover"]


def test_the_snapshot_asks_its_queries_in_the_old_order_and_the_report_adds_none(opened):
    with scope_mod.connect() as s:
        mark = len(opened.log)
        snap = s.snapshot(check_acquisition=False)
        sent = opened.commands()[mark:]
    assert list(snap)[-1] == "leftover" and list(snap)[:4] == ["acquisition", "timebase", "channels", "trigger"]
    first_trigger = next(i for i, c in enumerate(sent) if c.startswith(":TRIG"))
    assert any(c.startswith(":ACQ") for c in sent[:first_trigger]) and any(c.startswith(":CHAN") for c in sent[:first_trigger])
    assert sent.count(":TRIG:STAT?") == 1  # the status read for the trigger block is the one the report uses


@pytest.mark.parametrize("status", ["2.00E+09", "", "20M", "C1", "Stopping?", "0"])
def test_a_reply_that_is_not_a_known_running_status_does_not_drop_the_stop_entry(status):
    """R22-3. A stray or garbled reply must not remove the one record that the driver left the acquisition stopped."""
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    rep = s.leftover_report(status)
    assert "stopped_by_driver" in rep and "stop_record_dropped" not in rep and "stop" in on_disk(fake)[1]
    assert "not a status the driver knows" in rep["stopped_by_driver"]["note"]


@pytest.mark.parametrize("status", ["Auto", "Arm", "Ready", "Trig'd", "Roll", " auto \n"])
def test_each_known_running_status_drops_the_stop_entry(status):
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    rep = s.leftover_report(status)
    assert "no longer reads stopped" in rep["stop_record_dropped"] and on_disk(fake) == (leftover.ABSENT, {})


def test_the_stop_report_says_that_the_front_panel_is_invisible_to_the_driver():
    fake, s = mk()
    fake.trigger_status = "Stop"
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    note = s.leftover_report()["stopped_by_driver"]["note"]
    assert "CANNOT SEE THE FRONT PANEL" in note and "pressed Run and then Stop" in note and "out of date" in note
    assert "not a status the driver knows" not in note


@pytest.mark.parametrize("line", [":TRIG:RUN", ":TRIGger:RUN", ":TRIG:STOP", ":TRIGger:STOP"])
def test_a_run_or_stop_by_the_raw_path_is_an_explicit_choice_too(line):
    """R22-4."""
    fake, s = mk()
    s.write(":TRIG:STOP")
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    s.raw_write(line)
    assert on_disk(fake) == (leftover.ABSENT, {})


def test_other_raw_writes_leave_the_stop_entry_alone():
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    s.raw_write(":TIM:SCAL 1e-3")
    s.raw_write(":TRIG:MODE AUTO")
    assert "stop" in on_disk(fake)[1]


@pytest.mark.parametrize("how", ["rejected", "unconfirmed"])
def test_an_explicit_stop_that_went_out_but_whose_check_failed_still_removes_the_stop_entry(how):
    """R22-4. The stop was sent and it was the caller's choice; only the error-queue check after it failed."""
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None

    def on_write(text):
        if text == ":TRIG:STOP":
            fake.push_error(-221, "Settings conflict")
        elif text == ":SYST:ERR?" and how == "unconfirmed" and not getattr(on_write, "done", False):
            on_write.done = True
            fake.replies.clear()

    hook(fake, on_write)
    with pytest.raises(ScopeError):
        s.stop()
    assert ":TRIG:STOP" in fake.commands() and on_disk(fake) == (leftover.ABSENT, {})


def test_an_explicit_stop_that_was_never_sent_keeps_the_stop_entry():
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    s.out_of_step = "refused: interrupted (a test)"
    with pytest.raises(ScopeError):
        s.stop()
    assert ":TRIG:STOP" not in fake.commands() and "stop" in on_disk(fake)[1]


@pytest.mark.parametrize("how", ["interrupt", "silence", "rejected"])
def test_the_stop_entry_is_removed_only_after_the_run_is_confirmed(how):
    """A reviewer's mutant survived here: the entry cleared BEFORE `:TRIG:RUN` was sent and confirmed. Whatever stops the restart
    of a multi-page read, the entry stays."""
    fake, s = mk()
    state = {"done": False, "at_run": None}

    def on_write(text):
        if text == ":TRIG:RUN" and not state["done"]:
            state["done"] = True
            state["at_run"] = on_disk(fake)
            if how == "interrupt":
                raise KeyboardInterrupt()
            if how == "silence":
                fake.wedged = True
            if how == "rejected":
                fake.push_error(-221, "Settings conflict")

    hook(fake, on_write)
    try:
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    except BaseException:  # noqa: BLE001  (each way ends differently; the record is what is checked)
        pass
    assert "stop" in state["at_run"][1]  # still on disk when the run went out ...
    assert "stop" in on_disk(fake)[1]    # ... and after a run that was not confirmed


def test_an_explicit_run_keeps_the_entry_until_it_is_confirmed_too():
    fake, s = mk()
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    hook(fake, lambda text: fake.push_error(-221, "Settings conflict") if text == ":TRIG:RUN" else None)
    with pytest.raises(ScopeError):
        s.run()
    assert "stop" in on_disk(fake)[1]


def test_an_explicit_run_on_one_instrument_does_not_drop_the_entry_recorded_for_another():
    fake, s = mk()
    s.identify()
    assert s._leftover_update(lambda d: d.__setitem__(
        "stop", leftover.entry(fake.now(), fake.now(), op="a history read", idn="0123456789abcdef"))) is None
    s.run()
    s.stop()
    assert on_disk(fake)[1]["stop"]["idn"] == "0123456789abcdef"


def test_the_trigger_mode_at_the_time_of_the_stop_is_recorded_and_reported():
    fake, s = mk()
    hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == ":WAV:DATA?" else None)
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert on_disk(fake)[1]["stop"]["mode"].upper().startswith("AUTO")
    _, later = mk(fake)
    fake.replies.clear()
    assert later.leftover_report("Stop")["stopped_by_driver"]["trigger_mode_then"].upper().startswith("AUTO")


def test_the_clear_shows_what_the_entries_said_before_it_removes_them(opened):
    """R22-7. Used on the first status after a kill, the flag must not make the report disappear unseen."""
    dead = Scope(opened, liveness_timeout=0.01, health_timeout=0.01)
    dead.session_opened()
    dead._record_stop("a multi-page waveform read", "AUTO", "x")
    opened.trigger_status = "Stop"
    with scope_mod.connect() as s:
        mark = len(opened.log)
        out = s.clear_leftover()
        assert opened.commands()[mark:] == []  # the removal itself sends nothing
    assert out["removed"]["stop"] == {"age_s": out["removed"]["stop"]["age_s"], "operation": "a multi-page waveform read",
                                      "trigger_mode_then": "AUTO"}
    prev = out["removed"]["previous_session"]
    assert prev["operation"] == "a multi-page waveform read" and prev["pid"] == os.getpid() and prev["count"] == 1
    assert "sent_to_scope" not in out and "status call itself makes its usual queries" in out["removal_sent_to_scope"]


def test_a_wall_clock_stepped_back_during_a_session_does_not_keep_it_from_removing_its_own_marker():
    """R22-6. The session's own marker would be 'dated in the future' after the step: odd, never touched, and later read as the trace
    of a killed session. An object never reads the record with a clock earlier than its own last write."""
    t = {"now": 10_000.0}
    fake = FakeScope()
    s1 = Scope(fake, wallclock=lambda: t["now"], monoclock=lambda: t["now"], liveness_timeout=0.01, health_timeout=0.01)
    s1.session_opened()
    t["now"] -= 60.0  # the step
    s1.session_closed(True)  # a clean close
    assert not os.path.exists(path())
    s2 = Scope(fake, wallclock=lambda: t["now"], monoclock=lambda: t["now"], liveness_timeout=0.01, health_timeout=0.01)
    s2.session_opened()
    assert s2.leftover_report("Auto") == {"record": "ok"}  # no false "killed or crashed"


def test_an_entry_left_dated_ahead_by_a_clock_step_is_odd_only_until_the_clock_has_caught_up():
    """What is NOT healed at once (documented): an entry that stays on disk across the step, read by a LATER session."""
    t = {"now": 10_000.0}
    fake = FakeScope()
    s1 = Scope(fake, wallclock=lambda: t["now"], monoclock=lambda: t["now"], liveness_timeout=0.01, health_timeout=0.01)
    s1._record_stop("a history read", None, "x")
    fake.trigger_status = "Stop"
    t["now"] -= 60.0
    s2 = Scope(fake, wallclock=lambda: t["now"], monoclock=lambda: t["now"], liveness_timeout=0.01, health_timeout=0.01)
    assert s2.leftover_report("Stop")["record"] == "odd"
    t["now"] += 56.0
    assert "stopped_by_driver" in s2.leftover_report("Stop")  # it heals by itself; nothing was lost


# ============================================================================== commit B: `*ESE`, the pointers, measure
WAV_STATE = ("WAVeform:SOURce", "WAVeform:WIDTh", "WAVeform:STARt", "WAVeform:POINt", "WAVeform:INTerval", "WAVeform:BYTeorder")


def pointers(fake):
    return {k: fake.state[k] for k in WAV_STATE}


def interrupted_sync(fake, s, at=2):
    """Ctrl-C with the token in the register (the read-back of the token is in flight). Returns the token."""
    seen = {"n": 0}

    def on_write(text):
        if text == "*ESE?":
            seen["n"] += 1
            if seen["n"] == at:
                raise KeyboardInterrupt()

    real = hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.sync()
    fake.write = real
    fake.replies.clear()
    return fake.ese


# ------------------------------------------------------------------------------ the `*ESE` original
def test_the_ese_original_and_token_are_on_disk_before_the_token_is_written_and_gone_after_the_put_back():
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    seen = {}

    def on_write(text):
        if text.startswith("*ESE ") and "token" not in seen:
            seen["token"] = int(text.split()[1])
            seen["disk"] = on_disk(fake)

    hook(fake, on_write)
    assert s.sync() == "ese"
    assert seen["disk"][1]["ese"]["original"] == 24 and seen["disk"][1]["ese"]["token"] == seen["token"]
    assert fake.ese == 24 and on_disk(fake) == (leftover.ABSENT, {})


@pytest.mark.parametrize("how", ["interrupt", "killed", "usb error in the put-back"])
def test_a_later_session_puts_the_recorded_original_back_only_because_it_reads_the_recorded_token(how):
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    if how == "interrupt":
        token = interrupted_sync(fake, s)
    else:
        from siglent_sds2354xhd.errors import TransportError

        class Killed(BaseException):
            pass

        real = fake.write

        def write(cmd, timeout=None):
            if cmd == "*ESE 24":
                raise Killed() if how == "killed" else TransportError("USB write failed: injected")
            real(cmd, timeout)

        fake.write = write
        if how == "killed":
            with pytest.raises(Killed):
                s.sync()
        else:
            s.sync()  # an ordinary failed put-back is noted, not raised
        fake.write = real
        token = fake.ese
    assert token != 24 and on_disk(fake)[1]["ese"] == {**on_disk(fake)[1]["ese"], "original": 24, "token": token}
    fake.advance(3600)
    _, later = mk(fake)  # another process: nothing in memory
    assert later.sync() == "ese" and fake.ese == 24 and later.sync_info["ese_original"] == 24
    assert any(f"*ESE read {token}, the token an interrupted sentinel exchange left behind" in n for n in later.sync_info["notes"])
    assert "ese" not in on_disk(fake)[1]


@pytest.mark.parametrize("found", [0, 36, 255])
def test_an_ese_value_that_is_not_the_recorded_token_is_taken_as_found_and_the_entry_dropped(found):
    """A scope power cycle, another client or a person set it: not the value the driver left, so the recorded original is NOT
    written. 36 is token-shaped (CME | QYE): the old in-memory rule would have overwritten it."""
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    token = interrupted_sync(fake, s)
    if found == token:
        found = 0
    fake.ese = found
    _, later = mk(fake)
    writes = []
    hook(fake, lambda text: writes.append(text) if text.startswith("*ESE ") else None)
    assert later.sync() == "ese" and fake.ese == found and later.sync_info["ese_original"] == found
    assert "*ESE 24" not in writes
    assert any("not the value the driver left, so it is taken as found and the entry is dropped" in n for n in later.sync_info["notes"])
    assert "ese" not in on_disk(fake)[1]


def test_the_idn_route_reports_the_ese_entry_and_leaves_it():
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    token = interrupted_sync(fake, s)
    _, later = mk(fake)
    later.sync_mode = "idn"
    mark = len(fake.log)
    assert later.sync() == "idn" and fake.ese == token
    assert not any(c.upper().startswith("*ESE") for c in fake.commands()[mark:])  # this route does not read or write it
    assert any(f"may have left *ESE at the token {token} (it was 24)" in n for n in later.sync_info["notes"])
    left = later.leftover_report("Auto")["ese_left"]
    assert left["token"] == token and left["original"] == 24 and "puts the original back" in left["note"]
    assert on_disk(fake)[1]["ese"]["original"] == 24
    again = mk(fake)[1]
    assert again.sync() == "ese" and fake.ese == 24  # the next sync by the *ESE route settles it


@pytest.mark.parametrize("why", ["odd", "unwritable"])
@pytest.mark.parametrize("mode", ["auto", "ese"])
def test_when_the_original_cannot_be_recorded_the_sync_keeps_the_ese_route_and_says_so(why, mode, monkeypatch):
    """The tier for `*ESE` (round 24, R24-3): the `*ESE` sentinel is the stronger sync, so it is NOT given up because the record is
    unreadable or unwritable. The exchange goes ahead, and the sync notes and the status report both say that the original was not
    recorded. With the mode forced to `ese` the session opens too (R24-4)."""
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    s.sync_mode = mode
    if why == "odd":
        put("garbage")
    else:
        monkeypatch.setattr(leftover, "write", lambda *a, **k: False)
    assert s.sync() == "ese" and fake.ese == 24  # token written, read back, original put back
    assert any(c.startswith("*ESE ") and c != "*ESE 24" for c in fake.commands())
    assert any("could not be recorded before the sentinel token was written" in n for n in s.sync_info["notes"])
    rep = s.leftover_report("Auto")
    assert "could not be recorded before the sentinel token" in rep["ese_not_recorded"] and "the session sync" in rep["ese_not_recorded"]
    assert Scope._ese_disabled is None and s.trigger_status() == "Auto"
    if why == "odd":
        assert open(path()).read() == "garbage" and rep["record"] == "odd"


def test_three_sessions_with_an_unreadable_record_all_sync_by_the_ese_route():
    fake = FakeScope()
    put("garbage")
    assert [mk(fake)[1].sync() for _ in range(3)] == ["ese", "ese", "ese"]


def test_the_explicit_clear_works_whatever_the_sync_mode(monkeypatch, capsys):
    """R24-4. With SDS2354XHD_SYNC=ese an unreadable record used to keep every session from opening, the clearing one included."""
    import siglent_sds2354xhd.cli as cli

    fake = FakeScope()
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    monkeypatch.setenv("SDS2354XHD_SYNC", "ese")
    put("garbage")
    assert cli.main(["status", "--no-acquisition-check", "--clear-leftover"]) == 0
    out = json.loads(capsys.readouterr().out)["leftover"]
    assert out["cleared"]["cleared"] is True and not os.path.exists(path())
    assert "ese_not_recorded" in out  # this session's own exchange ran before the clear: said, not hidden


def test_the_check_after_a_missed_reply_records_its_token_too_and_goes_ahead_when_it_cannot(monkeypatch):
    fake, s = mk()
    assert s.sync() == "ese"
    seen = {}

    def on_write(text):
        if text == ":NOSUCH:QUERY?":
            seen["armed"] = True
        elif text.startswith("*ESE ") and seen.get("armed") and "disk" not in seen:
            seen["disk"] = on_disk(fake)

    real = hook(fake, on_write)
    with pytest.raises(NoReply):
        s.query(":NOSUCH:QUERY?")
    assert seen["disk"][1]["ese"]["original"] == 0 and "ese" not in on_disk(fake)[1]
    fake.write = real
    monkeypatch.setattr(leftover, "write", lambda *a, **k: False)
    mark = len(fake.log)
    with pytest.raises(NoReply):
        s.query(":NOSUCH:QUERY?")
    after = fake.commands()[mark:]
    assert any(c.startswith("*ESE ") for c in after) and fake.ese == 0 and s.sync_method == "ese"  # the stronger check is kept
    assert "the check after ':NOSUCH:QUERY?'" in s.leftover_report("Auto")["ese_not_recorded"]


def test_two_interrupted_exchanges_in_a_row_keep_the_first_original():
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    first = interrupted_sync(fake, s)
    second = interrupted_sync(fake, s)  # reads the first token, recorded: the original stays 24
    assert second != 24 and on_disk(fake)[1]["ese"]["original"] == 24 and on_disk(fake)[1]["ese"]["token"] == second and first != 24
    assert mk(fake)[1].sync() == "ese" and fake.ese == 24


# ------------------------------------------------------------------------------ the `:WAV:` pointers
def cut_off_fetch(fake, s, at=":WAV:STAR 1040", **kw):
    real = hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == at else None)
    with pytest.raises(KeyboardInterrupt) as info:
        s.fetch_waveform("C1", width="WORD", start=1000, points=100, max_chunk=40, check_acquisition=False, **kw)
    fake.write = real
    fake.replies.clear()
    return info


def test_the_pointers_are_recorded_before_the_first_wav_write_and_the_entry_goes_after_the_confirmed_restore():
    fake, s = mk()
    found = pointers(fake)
    seen = {}

    def on_write(text):
        if text == ":WAV:SOUR C1" and "disk" not in seen:
            seen["disk"] = on_disk(fake)

    hook(fake, on_write)
    wf = s.fetch_waveform("C1", width="WORD", start=1000, points=100, max_chunk=40, check_acquisition=False)
    e = seen["disk"][1]["wav"]
    assert e["saved"] == {"SOUR": "C1", "WIDT": "BYTE", "STAR": "0", "POIN": "0", "INT": "1", "BYT": "LSB"}
    assert e["left"] == {"exact": {"SOUR": "C1", "WIDT": "WORD", "INT": "1", "BYT": "LSB"}, "STAR": [1000], "POIN": [40]}
    assert wf.count == 100 and pointers(fake) == found and on_disk(fake) == (leftover.ABSENT, {})


def test_the_next_fetch_restores_the_recorded_originals_not_what_it_finds():
    """Before the record, the leftovers became "as found" for good: the next fetch restored the pointers to what the cut-off read
    had left."""
    fake, s = mk()
    found = pointers(fake)
    info = cut_off_fetch(fake, s)
    assert "the next waveform read puts them back" in " ".join(info.value.__notes__)
    left = pointers(fake)
    assert left != found and left["WAVeform:WIDTh"] == "WORD" and int(left["WAVeform:STARt"]) == 1040
    fake.advance(60)
    _, later = mk(fake)
    later.sync()
    rep = later.leftover_report("Stop")["wav_pointers_left"]
    assert rep["originals"]["WIDT"] == "BYTE" and "puts the recorded originals back" in rep["note"]
    wf = later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert wf.count == 50 and wf.start == 0 and pointers(fake) == found  # as they were before the cut-off read
    assert any("restored to the values recorded then" in n for n in wf.notes)
    assert "wav" not in on_disk(fake)[1]


@pytest.mark.parametrize("at", [":WAV:SOUR C1", ":WAV:WIDT WORD", ":WAV:INT 1", ":WAV:STAR 1000", ":WAV:POIN 40", ":WAV:DATA?"])
def test_a_read_cut_off_at_any_pointer_write_is_still_recognised_as_the_drivers_leftover(at):
    """Only some of the pointers had been written: each one reads either what the driver set or its original."""
    fake, s = mk()
    found = pointers(fake)
    cut_off_fetch(fake, s, at=at)
    _, later = mk(fake)
    later.sync()
    later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert pointers(fake) == found and "wav" not in on_disk(fake)[1]


@pytest.mark.parametrize("change", [("WAVeform:WIDTh", "BYTE", "WAVeform:STARt", 7), ("WAVeform:STARt", 5000), ("WAVeform:POINt", 41),
                                    ("WAVeform:INTerval", 2), ("WAVeform:BYTeorder", "MSB")])
def test_pointers_that_no_longer_read_what_the_driver_left_are_taken_as_found_and_the_entry_dropped(change):
    """A scope power cycle, another client or the front panel: the host cannot see any of them, so the recorded originals are
    written only while the scope still reads the values the driver left."""
    fake, s = mk()
    cut_off_fetch(fake, s)
    for key, value in zip(change[::2], change[1::2]):
        fake.state[key] = value
    as_found = pointers(fake)
    _, later = mk(fake)
    later.sync()
    wf = later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert pointers(fake) == as_found  # restored to what THIS read found, not to the recorded originals
    assert any("no longer reads what that read left" in n and "taken as found" in n for n in wf.notes)
    assert "wav" not in on_disk(fake)[1]


def test_a_stale_pointer_entry_whose_restore_had_already_happened_changes_nothing():
    """The kill fell between the confirmed restore and the removal of the entry."""
    fake, s = mk()
    found = pointers(fake)
    cut_off_fetch(fake, s)
    for key, value in found.items():
        fake.state[key] = value  # the pointers are as they were; only the entry is left
    _, later = mk(fake)
    later.sync()
    wf = later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert pointers(fake) == found and not any("restored to the values recorded" in n for n in wf.notes) and "wav" not in on_disk(fake)[1]


def test_the_off_channel_rule_applies_to_the_recorded_source():
    """The recorded original source was C2; C2 has been switched off since. Selecting an off channel would switch it on."""
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    fake.state["WAVeform:SOURce"] = "C2"
    cut_off_fetch(fake, s)
    assert on_disk(fake)[1]["wav"]["saved"]["SOUR"] == "C2" and fake.state["WAVeform:SOURce"] == "C1"
    fake.state["CHANnel2:SWITch"] = False
    _, later = mk(fake)
    later.sync()
    wf = later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert ":WAV:SOUR C2" not in fake.commands() and fake.state["WAVeform:SOURce"] == "C1" and fake.state["CHANnel2:SWITch"] is False
    assert any("the previous source C2 is off" in n for n in wf.notes) and fake.state["WAVeform:WIDTh"] == "BYTE"
    assert "wav" not in on_disk(fake)[1]


def test_a_second_cut_off_read_keeps_the_first_originals():
    fake, s = mk()
    found = pointers(fake)
    cut_off_fetch(fake, s)
    _, s2 = mk(fake)
    s2.sync()
    real = hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == ":WAV:DATA?" else None)
    with pytest.raises(KeyboardInterrupt):
        s2.fetch_waveform("C1", points=50, check_acquisition=False)
    fake.write = real
    fake.replies.clear()
    assert on_disk(fake)[1]["wav"]["saved"]["WIDT"] == "BYTE" and on_disk(fake)[1]["wav"]["saved"]["STAR"] == "0"
    _, s3 = mk(fake)
    s3.sync()
    s3.fetch_waveform("C1", points=50, check_acquisition=False)
    assert pointers(fake) == found


@pytest.mark.parametrize("why", ["odd", "unwritable"])
def test_when_the_pointers_cannot_be_recorded_the_read_goes_ahead_with_a_warning(why, monkeypatch):
    """The tier for the pointers."""
    fake, s = mk()
    found = pointers(fake)
    fake.trigger_status = "Stop"  # (a running acquisition would be stopped, and a stop that cannot be recorded is refused)
    if why == "odd":
        put("garbage")
    else:
        monkeypatch.setattr(leftover, "write", lambda *a, **k: False)
    wf =s.fetch_waveform("C1", points=50, check_acquisition=False)
    assert wf.count == 50 and pointers(fake) == found
    assert any("could not be recorded before they were changed" in w for w in wf.warnings)


def test_a_read_with_restore_off_records_nothing_and_a_pointer_entry_of_another_instrument_is_left_alone():
    fake, s = mk()
    s.fetch_waveform("C1", points=50, check_acquisition=False, restore=False)
    assert not os.path.exists(path())
    s.identify()
    now = fake.now()
    assert s._leftover_update(lambda d: d.__setitem__("wav", leftover.entry(
        now, now, idn="0123456789abcdef", saved={"SOUR": "C1", "WIDT": "WORD", "STAR": "9", "POIN": "9", "INT": "1", "BYT": "LSB"},
        left={"exact": {"SOUR": "C1"}, "STAR": [0, 10], "POIN": [1, 10]}))) is None
    assert on_disk(fake)[0] == leftover.OK
    found = pointers(fake)
    hook(fake, lambda text: None)
    wf = s.fetch_waveform("C1", points=50, check_acquisition=False)
    assert pointers(fake) == found and any("recorded for ANOTHER instrument" in n for n in wf.notes)
    assert any("belongs to another instrument on this lock path and is not replaced" in w for w in wf.warnings)
    assert on_disk(fake)[1]["wav"]["idn"] == "0123456789abcdef" and on_disk(fake)[1]["wav"]["saved"]["STAR"] == "9"  # untouched


# ------------------------------------------------------------------------------ measure leftovers (report only)
def cut_off_measure(fake, s, at=":MEAS:SIMP:VAL? PKPK", items=("PKPK", "FREQ"), source="C2"):
    fake.state["CHANnel2:SWITch"] = True
    real = hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == at else None)
    with pytest.raises(KeyboardInterrupt) as info:
        s.measure(source, list(items), enable=True, check_acquisition=False)
    fake.write = real
    fake.replies.clear()
    return info


def test_what_measure_attempts_is_recorded_before_it_is_sent_and_gone_after_a_clean_restore():
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    seen = {}

    def on_write(text):
        if text == ":MEAS ON":
            seen["at_enable"] = on_disk(fake)
        elif text == ":MEAS:SIMP:SOUR C2":
            seen["at_source"] = on_disk(fake)

    hook(fake, on_write)
    out = s.measure("C2", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert seen["at_enable"][1]["measure"]["enable"] is True and seen["at_enable"][1]["measure"]["items"] == ["PKPK", "FREQ"]
    m = seen["at_source"][1]["measure"]
    assert (m["items"], m["source"], m["source_was"], m["enable"]) == (["PKPK", "FREQ"], "C2", "C1", True)
    assert out["values"] and not out["restore_problems"] and on_disk(fake) == (leftover.ABSENT, {})


def test_a_cut_off_measure_is_reported_by_a_later_session_and_nothing_is_repaired_from_it():
    fake, s = mk()
    info = cut_off_measure(fake, s)
    assert "recorded for the status of a later session" in " ".join(info.value.__notes__)
    fake.advance(120)
    _, later = mk(fake)
    later.sync()
    mark = len(fake.log)
    left = later.snapshot(check_acquisition=False)["leftover"]["measure_left"]
    assert left["items"] == ["PKPK", "FREQ"] and left["source"] == "C2" and left["source_was"] == "C1"
    assert left["measurement_switched_on"] is True and "REPORT ONLY" in left["note"] and "MAY be left on" in left["note"]
    assert not any(c.startswith(":MEAS") and "?" not in c.split(" ")[0] for c in fake.commands()[mark:])  # no measurement setter sent
    assert fake.state["MEASure"] is True and fake.measure_items == {"PKPK", "FREQ"}  # still as it was left
    assert "measure_left" in later.snapshot(check_acquisition=False)["leftover"]  # it stays until dealt with or cleared


def test_a_later_measure_of_the_same_items_takes_them_off_the_entry_but_not_the_source_or_the_enable():
    """No repair: the later call switches off ITS items and restores the source to what IT found. The earlier call's source and
    enable stay reported."""
    fake, s = mk()
    cut_off_measure(fake, s)
    _, later = mk(fake)
    later.sync()
    out = later.measure("C2", ["PKPK"], check_acquisition=False)
    assert not out["restore_problems"]
    m = on_disk(fake)[1]["measure"]
    assert m["items"] == ["FREQ"] and m["source_was"] == "C1" and m["enable"] is True
    later.measure("C2", ["FREQ", "MEAN"], check_acquisition=False)
    m = on_disk(fake)[1]["measure"]
    assert m["items"] == [] and m["source_was"] == "C1" and m["enable"] is True  # only the items have been dealt with
    cleared = later.clear_leftover()["removed"]["measure"]
    assert cleared["source_was"] == "C1" and cleared["measurement_switched_on"] is True and "measure" not in on_disk(fake)[1]


def test_a_measure_whose_restore_reports_a_problem_keeps_its_entry_and_leave_on_removes_it():
    fake, s = mk()
    hook(fake, lambda text: fake.push_error(-221, "Settings conflict") if text == ":MEAS:SIMP:ITEM PKPK,OFF" else None)
    out = s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert out["partial_restore"] and on_disk(fake)[1]["measure"]["items"] == ["PKPK"]
    fake2, s2 = mk()
    os.unlink(path())
    out = s2.measure("C1", ["PKPK"], enable=True, leave_on=True, check_acquisition=False)
    assert out["items_left_on"] == ["PKPK"] and not os.path.exists(path())  # left on by the caller's choice: not a leftover


def test_an_ordinary_error_in_measure_that_restores_cleanly_leaves_no_entry(monkeypatch):
    fake, s = mk()

    def implausible(self, src, values):
        raise RuntimeError("an ordinary error")

    monkeypatch.setattr(Scope, "_implausible", implausible)
    with pytest.raises(RuntimeError):
        s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert not os.path.exists(path()) and fake.state["MEASure"] is False


@pytest.mark.parametrize("why", ["odd", "unwritable"])
def test_when_measure_cannot_record_it_goes_ahead_with_a_note(why, monkeypatch):
    """The tier for measure."""
    fake, s = mk()
    if why == "odd":
        put("garbage")
    else:
        monkeypatch.setattr(leftover, "write", lambda *a, **k: False)
    out = s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert out["values"] and fake.state["MEASure"] is False
    assert sum("could not be recorded before it was sent" in n for n in out["notes"]) == 1


def test_a_measure_that_changes_nothing_but_items_records_and_clears_them():
    fake, s = mk()
    fake.state["MEASure"] = True  # already on, source already C1
    seen = {}
    hook(fake, lambda text: seen.setdefault("disk", on_disk(fake)) if text == ":MEAS:SIMP:ITEM PKPK,ON" else None)
    s.measure("C1", ["PKPK"], check_acquisition=False)
    m = seen["disk"][1]["measure"]
    assert (m["items"], m["source"], m["source_was"], m["enable"]) == (["PKPK"], None, None, False)
    assert not os.path.exists(path()) and fake.state["MEASure"] is True


# ------------------------------------------------------------------------------ the format, the report, the clear
def test_the_format_stays_v1_and_code_that_knows_only_the_first_entries_reads_past_the_new_ones(monkeypatch):
    """An older process (the first version of the record) must not call a newer record odd and offer to clear it. Emulated by
    cutting the known entries down to the first three."""
    fake, s = mk()
    cut_off_fetch(fake, s)
    cut_off_measure(mk(fake)[0], mk(fake)[1])
    raw = json.loads(open(path()).read())
    assert raw["v"] == 1 and {"wav", "measure", "stop"} <= set(raw)
    monkeypatch.setattr(leftover, "ENTRIES", ("session", "previous_session", "stop"))
    status, data = leftover.read(fake.now())
    assert status == leftover.OK and "wav" in data and "measure" in data
    assert leftover.update(lambda d: d.pop("stop", None), fake.now()) is None  # the older code removes ITS entry ...
    assert {"wav", "measure"} <= set(json.loads(open(path()).read()))  # ... and writes the others back untouched, file kept


@pytest.mark.parametrize("entry", [
    {"ese": {"at": 1, "original": 24}}, {"ese": {"at": 1, "original": 24, "token": 256}}, {"ese": {"at": 1, "original": True, "token": 33}},
    {"wav": {"at": 1, "saved": {"SOUR": "garbage"}, "left": {"exact": {}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {"SOUR": "F1"}, "left": {"exact": {}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {"WIDT": "byte"}, "left": {"exact": {}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {"STAR": "1e3"}, "left": {"exact": {}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {"INT": "0"}, "left": {"exact": {}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {}, "left": {"exact": {"STAR": "5"}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {}, "left": {"exact": {}, "STAR": [0, 1, 2, 3, 4], "POIN": [1]}}},
    {"wav": {"at": 1, "saved": {}, "left": {"exact": {}, "STAR": [0.5], "POIN": [1]}}},
    {"ese": {"at": 1, "original": 24, "token": 33, "also": [300]}}, {"ese": {"at": 1, "original": 24, "token": 33, "also": "40"}},
    {"stop": {"at": 1, "mode": "x" * 65}}, {"measure": {"at": 1, "items": [], "enable": True, "source_was": "x" * 65}},
    {"wav": {"at": 1, "saved": {k: "x" for k in leftover.WAV_KEYS}, "left": {"exact": {"NOPE": "x"}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {k: "x" for k in leftover.WAV_KEYS}, "left": {"exact": {}, "STAR": [0], "POIN": [1, 1]}}},
    {"wav": {"at": 1, "saved": {k: 5 for k in leftover.WAV_KEYS}, "left": {"exact": {}, "STAR": [0, 1], "POIN": [1, 1]}}},
    {"measure": {"at": 1, "items": "PKPK", "enable": True}}, {"measure": {"at": 1, "items": ["PKPK"], "enable": "yes"}},
    {"measure": {"at": 1, "items": ["PKPK"], "enable": True, "source_was": 3}},
])
def test_a_malformed_new_entry_makes_the_record_odd(entry):
    put(json.dumps({"v": 1, **entry}))
    assert leftover.read(NOW) == (leftover.ODD, {})


def test_the_clear_removes_the_new_entries_and_says_what_they_held():
    fake = FakeScope(ese=24)
    _, s = mk(fake)
    cut_off_fetch(fake, s)
    cut_off_measure(fake, mk(fake)[1])
    token = interrupted_sync(fake, mk(fake)[1])
    _, later = mk(fake)
    later.sync_mode = "idn"
    later.sync()
    mark = len(fake.log)
    removed = later.clear_leftover()["removed"]
    assert fake.commands()[mark:] == []
    assert removed["ese"]["original"] == 24 and removed["ese"]["token"] == token
    assert removed["wav"]["originals"]["WIDT"] == "BYTE" and removed["measure"]["items"] == ["PKPK", "FREQ"]
    assert set(removed) == {"stop", "ese", "wav", "measure"} and not os.path.exists(path())


# ------------------------------------------------------------------------------ round 23
@pytest.mark.parametrize("act", ["force_trigger", "set_trigger single", "set_trigger ftrig"])
def test_forcing_a_trigger_or_arming_a_single_through_the_driver_removes_the_stop_entry(act):
    """R23-2. Both are the person's explicit run-state acts, like `single()`."""
    fake, s = mk()
    s.write(":TRIG:STOP")
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    if act == "force_trigger":
        s.force_trigger()
    else:
        s.set_trigger(mode="SINGle" if act.endswith("single") else "FTRIG")
    assert on_disk(fake) == (leftover.ABSENT, {})


@pytest.mark.parametrize("mode", ["AUTO", "NORMal"])
def test_setting_auto_or_normal_changes_no_run_state_and_keeps_the_stop_entry(mode):
    fake, s = mk()
    s.write(":TRIG:STOP")
    assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None
    s.set_trigger(mode=mode, level=0.1)
    assert "stop" in on_disk(fake)[1]


def test_a_raw_stop_whose_check_fails_behaves_like_the_typed_stop_and_a_raw_run_like_the_typed_run():
    """R23-2."""
    fake, s = mk()

    def arm():
        assert s._leftover_update(lambda d: d.__setitem__("stop", leftover.entry(fake.now(), fake.now(), op="a history read"))) is None

    arm()
    real = hook(fake, lambda text: fake.push_error(-221, "Settings conflict") if text in (":TRIG:STOP", ":TRIG:RUN") else None)
    with pytest.raises(ScopeError):
        s.raw_write(":TRIG:STOP")
    assert on_disk(fake) == (leftover.ABSENT, {})  # it went out: the caller's choice
    arm()
    with pytest.raises(ScopeError):
        s.raw_write(":TRIG:RUN")
    assert "stop" in on_disk(fake)[1]  # a run that is not confirmed keeps the entry
    fake.write = real
    s.out_of_step = "refused: interrupted (a test)"
    with pytest.raises(ScopeError):
        s.raw_write(":TRIG:STOP")  # refused before sending: nothing went out
    assert "stop" in on_disk(fake)[1]


# ============================================================================== round 24
def test_these_tests_do_not_use_the_default_lock_path():
    """A live session may be using the default lock path while the suite runs: every record of the suite is in pytest's directory."""
    from siglent_sds2354xhd import state

    assert leftover.record_path() != state.DEFAULT_LOCK + leftover.SUFFIX and os.environ["SDS2354XHD_LOCK"] != state.DEFAULT_LOCK
    assert not leftover.record_path().startswith(("/tmp/", "/private/tmp/sds"))


def garble_once(fake, query, reply):
    """The next reply to `query` is `reply` instead of the scope's (a stray, a stream one reply off, a garbled read)."""
    done = []

    def on_write(text):
        if text == query and not done:
            done.append(1)
            fake.replies[-1] = reply

    return hook(fake, on_write)


# ------------------------------------------------------------------------------ R24-1: the safety property of the pointer entry
@pytest.mark.parametrize("text,ok", [
    ("C1", "C1"), ("c4", "C4"), (" C2 \n", "C2"), ("C5", None), ("C0", None), ("F1", None), ("D0", None), ("C1;*RST", None), ("garbage", None),
    ("", None), ("C1 C2", None), ("x" * 80, None)])
def test_only_a_channel_is_a_source_the_driver_may_write(text, ok):
    assert leftover.wav_value("SOUR", text) == ok


@pytest.mark.parametrize("key,text,ok", [
    ("WIDT", "BYTE", "BYTE"), ("WIDT", "word", "WORD"), ("WIDT", "BYTES", None), ("WIDT", "8", None), ("BYT", "LSB", "LSB"),
    ("BYT", "msb", "MSB"), ("BYT", "garbage", None), ("STAR", "0", "0"), ("STAR", "1040", "1040"), ("STAR", "+12", "12"),
    ("STAR", "1.00E+03", "1000"), ("STAR", "2.5E+06", "2500000"), ("STAR", "1.5", None), ("STAR", "-1", None), ("STAR", "1e99", None),
    ("STAR", "12 34", None), ("STAR", "0x10", None), ("STAR", "NaN", None), ("STAR", "inf", None), ("STAR", "99999999999", None),
    ("POIN", "0", "0"), ("POIN", "5.00E+06", "5000000"), ("POIN", "Auto", None), ("INT", "1", "1"), ("INT", "0", None), ("INT", "2", "2"),
    ("INT", "garbage", None), ("NOPE", "1", None), ("STAR", 5, None), ("STAR", None, None)])
def test_what_counts_as_a_pointer_value(key, text, ok):
    assert leftover.wav_value(key, text) == ok


@pytest.mark.parametrize("width", ["BYTE", "WORD"])
@pytest.mark.parametrize("query", [":WAV:SOUR?", ":WAV:WIDT?", ":WAV:STAR?", ":WAV:POIN?", ":WAV:INT?", ":WAV:BYT?"])
@pytest.mark.parametrize("reply", [b"garbage\n", b"2.00E+09 extra\n", b"Siglent Technologies,SDS2354X HD,FAKE0000000001,2.5.0.1.2.3.4\n", b"\n"])
def test_a_garbled_pointer_reply_is_never_written_to_the_scope_by_this_read_or_any_later_one(width, query, reply):
    """R24-1. A reply that is not a pointer value must not become a `:WAV:` set command: not at this read's restore, and not as a
    recorded "original" that every later read in every session writes again. This unit has hung on a malformed set command."""
    key = query[5:-1]
    allowed = {"SOUR": r":WAV:SOUR C[1-4]", "WIDT": r":WAV:WIDT (BYTE|WORD)", "BYT": r":WAV:BYT (LSB|MSB)", "STAR": r":WAV:STAR \d+",
               "POIN": r":WAV:POIN \d+", "INT": r":WAV:INT [1-9]\d*"}
    import re

    def every_wav_write_is_well_formed():
        for c in fake.commands():
            if c.startswith(":WAV:") and "?" not in c.split(" ")[0]:
                assert re.fullmatch(allowed[c.split(" ")[0][5:]], c), c

    fake, s = mk()
    s.sync()
    real = garble_once(fake, query, reply)
    wf = s.fetch_waveform("C1", width=width, points=50, check_acquisition=False)
    fake.write = real
    assert wf.count == 50 and any(f"`:WAV:{key}?` answered" in n and "NOT written back" in n for n in wf.notes)
    every_wav_write_is_well_formed()
    assert on_disk(fake) == (leftover.ABSENT, {})  # the restore of the other five was confirmed: nothing stays
    for _ in range(3):  # three later sessions
        _, later = mk(fake)
        later.sync()
        later.fetch_waveform("C1", width=width, points=50, check_acquisition=False)
    every_wav_write_is_well_formed()
    assert on_disk(fake) == (leftover.ABSENT, {})


def test_a_garbled_reply_followed_by_a_cut_off_read_records_only_the_valid_originals():
    fake, s = mk()
    real = garble_once(fake, ":WAV:BYT?", b"garbage\n")
    hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == ":WAV:DATA?" else None)
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", width="WORD", start=10, points=50, check_acquisition=False)
    fake.write = real
    fake.replies.clear()
    saved = on_disk(fake)[1]["wav"]["saved"]
    assert "BYT" not in saved and saved == {"SOUR": "C1", "WIDT": "BYTE", "STAR": "0", "POIN": "0", "INT": "1"}
    _, later = mk(fake)
    later.sync()
    later.fetch_waveform("C1", points=20, check_acquisition=False)
    assert not any("garbage" in c for c in fake.commands()) and fake.state["WAVeform:WIDTh"] == "BYTE" and "wav" not in on_disk(fake)[1]


def test_a_source_that_is_not_a_channel_is_not_written_back():
    """The driver only ever selects C1..C4 as the source, the one form verified on the unit. A math or digital source found selected
    is left as the read sets it, with a note (it used to be written back as it was read)."""
    fake, s = mk()
    real = garble_once(fake, ":WAV:SOUR?", b"F1\n")
    wf = s.fetch_waveform("C1", points=50, check_acquisition=False)
    fake.write = real
    assert not any(c.startswith(":WAV:SOUR F") for c in fake.commands())
    assert any("it only selects channels C1 to C4 as the source" in n for n in wf.notes)


def test_a_planted_pointer_value_in_the_record_makes_it_odd_and_is_never_written():
    fake, s = mk()
    put(json.dumps({"v": 1, "wav": {"at": 1.0, "saved": {"SOUR": "C1;:SYST:REB", "WIDT": "BYTE"},
                                    "left": {"exact": {"SOUR": "C1"}, "STAR": [0], "POIN": [50]}}}))
    assert on_disk(fake)[0] == leftover.ODD
    fake.trigger_status = "Stop"  # (a running acquisition would be stopped, and a stop that cannot be recorded is refused)
    wf = s.fetch_waveform("C1", points=50, check_acquisition=False)
    assert not any("REB" in c for c in fake.commands()) and any("could not be recorded" in w for w in wf.warnings)


def test_the_restore_validates_again_at_the_last_moment():
    fake, s = mk()
    notes = []
    assert s._restore_waveform({"SOUR": "C1", "WIDT": "garbage", "STAR": "0;*RST", "POIN": "10"}, notes) == "confirmed"
    sent = [c for c in fake.commands() if c.startswith(":WAV:")]
    assert sent == [":WAV:SOUR C1", ":WAV:POIN 10"] and len(notes) == 2 and all("NOT restored" in n for n in notes)


@pytest.mark.parametrize("outcome", ["confirmed", "rejected", "unknown"])
def test_the_pointer_entry_is_removed_after_a_confirmed_restore_dropped_after_a_rejected_one_and_kept_otherwise(outcome):
    """A reviewer's mutant survived here ("confirmed" whatever the error queue said). CONFIRMED: every write out and the error
    queue empty. REJECTED: the scope queued an error for the restore; such an entry must not be tried again by every later read, so
    it is dropped and the result says so. UNKNOWN (the confirmation read got no reply): the entry stays for the next read."""
    fake, s = mk()
    state = {"restore": False}

    def on_write(text):
        if text == ":WAV:DATA?":
            state["restore"] = True  # everything after the data page is the restore
        elif state["restore"] and text == ":WAV:POIN 0" and outcome == "rejected":
            fake.push_error(-222, "Data out of range")
            fake.state["WAVeform:POINt"] = 50  # the unit really refused it (an error whose pointers read back as found is no rejection)
        elif state["restore"] and text == ":SYST:ERR?" and outcome == "unknown" and not state.get("lost"):
            state["lost"] = True
            fake.replies.clear()

    hook(fake, on_write)
    wf = s.fetch_waveform("C1", points=50, check_acquisition=False)
    if outcome == "confirmed":
        assert on_disk(fake) == (leftover.ABSENT, {}) and not wf.warnings
    elif outcome == "rejected":
        assert on_disk(fake) == (leftover.ABSENT, {})
        assert any("the scope rejected the restore of the waveform pointers (-222: Data out of range)" in w and "not tried again" in w
                   for w in wf.warnings)
    else:
        assert "wav" in on_disk(fake)[1] and any("may not all have been restored" in w for w in wf.warnings)


def test_restore_waveform_reports_rejected_when_the_error_queue_has_an_entry():
    fake, s = mk()
    def refuse(text):
        if text == ":WAV:STAR 7":
            fake.push_error(-222, "Data out of range")
            fake.state["WAVeform:STARt"] = 0  # the unit really refused it: the pointer reads back as it was

    hook(fake, refuse)
    fake.trigger_status = "Stop"  # (the read-back is sent only while the unit reads stopped)
    notes = []
    assert s._restore_waveform({"STAR": "7"}, notes) == "rejected" and "-222" in notes[0] and "STAR reads '0' now, was '7'" in notes[0]
    fake, s = mk()
    fake.trigger_status = "Stop"
    hook(fake, lambda text: fake.push_error(-222, "Data out of range") if text == ":WAV:STAR 7" else None)
    notes = []
    assert s._restore_waveform({"STAR": "7"}, notes) == "confirmed" and notes == []  # an error, and the read-back says it is as found
    assert "-222" in s._restore_info[0]  # said as a note, not as a warning
    assert s._restore_waveform({}, notes) == "nothing"


# ------------------------------------------------------------------------------ R24-2: the writer validates before it replaces
def test_content_that_the_reader_would_call_odd_is_never_put_on_disk():
    good = {"v": 1, "stop": leftover.entry(NOW, 1.0, op="x")}
    assert leftover.write(good, NOW)
    before = open(path()).read()
    for bad in ({"v": 1, "stop": leftover.entry(NOW, 1.0, op="x" * 65)}, {"v": 2}, {"v": 1, "ese": leftover.entry(NOW, 1.0, original=1)},
                {"v": 1, "wav": leftover.entry(NOW, 1.0, saved={"SOUR": "garbage"}, left={"exact": {}, "STAR": [0], "POIN": [1]})},
                {"v": 1, "stop": leftover.entry(NOW + 60, 1.0)}, {"v": 1, "junk": "x" * 5000}, {"v": 1, "stop": {"at": float("nan")}}):
        assert leftover.write(bad, NOW) is False
        assert open(path()).read() == before and leftover.read(NOW) == (leftover.OK, good)
    assert leftover.update(lambda d: d.__setitem__("stop", leftover.entry(NOW, 1.0, op="y" * 100)), NOW)  # said, as a reason
    assert leftover.read(NOW) == (leftover.OK, good)


def test_a_reply_that_does_not_fit_the_record_does_not_leave_an_unreadable_record():
    """R24-2. An 80-character reply to a pointer query (the identity string, in a stream one reply off)."""
    fake, s = mk()
    s.sync()
    real = garble_once(fake, ":WAV:SOUR?", b"Siglent Technologies,SDS2354X HD,FAKE0000000001,2.5.0.1.2.3.4 and then some more\n")
    wf = s.fetch_waveform("C1", points=50, check_acquisition=False)
    fake.write = real
    assert on_disk(fake)[0] != leftover.ODD and wf.count == 50
    assert mk(fake)[1].sync() == "ese"


def test_a_long_trigger_mode_or_source_reply_cannot_make_the_record_odd():
    fake, s = mk()
    real = garble_once(fake, ":TRIG:MODE?", b"AUTO" + b"x" * 200 + b"\n")
    hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == ":WAV:DATA?" else None)
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    fake.write = real
    fake.replies.clear()
    status, data = on_disk(fake)
    assert status == leftover.OK and len(data["stop"]["mode"]) == 32
    fake2, s2 = mk()
    os.unlink(path())
    fake2.state["CHANnel2:SWITch"] = True
    garble_once(fake2, ":MEAS:SIMP:SOUR?", b"C" + b"9" * 200 + b"\n")
    out = s2.measure("C2", ["PKPK"], enable=True, check_acquisition=False)
    assert on_disk(fake2)[0] != leftover.ODD and any("could not be recorded before it was sent" in n for n in out["notes"])


def test_the_largest_record_the_driver_can_write_fits_the_cap():
    from siglent_sds2354xhd.scpi import MEASURE_ITEMS

    now = 1.7e9
    e = lambda **k: leftover.entry(now, 123456.789, idn="0123456789abcdef", **k)  # noqa: E731
    data = {"v": 1, "session": e(pid=99999, op="a multi-page waveform read"),
            "previous_session": {**e(pid=99999, op="a multi-page waveform read", end="interrupted"), "count": 9, "shown": True},
            "stop": e(op="a multi-page waveform read", mode="x" * 32), "ese": e(original=255, token=61, also=[60, 57, 56, 53, 52, 49, 48, 45]),
            "wav": e(saved={"SOUR": "C4", "WIDT": "WORD", "STAR": "9999999999", "POIN": "9999999999", "INT": "9999999999", "BYT": "MSB"},
                     left={"exact": {"SOUR": "C4", "WIDT": "WORD", "INT": "1", "BYT": "LSB"}, "STAR": [9999999999] * 4, "POIN": [9999999999] * 4}),
            "measure": e(items=list(MEASURE_ITEMS), source="C4", source_was="x" * 64, enable=True)}
    assert leftover.content_ok(data, now) and len(json.dumps(data).encode()) < leftover.MAX_BYTES
    assert leftover.write(data, now) and leftover.read(now) == (leftover.OK, data)


# ------------------------------------------------------------------------------ R24-5: first writer wins for the `*ESE` original
def test_the_ese_original_survives_two_cut_off_exchanges_in_a_row():
    """A is cut off with its token in the register. B reads that token, takes the recorded original, records ITS token and is cut
    off BEFORE that token is written: the register still holds A's token, and the entry must still know it."""
    fake = FakeScope(ese=24)
    _, a = mk(fake)
    token_a = interrupted_sync(fake, a)
    _, b = mk(fake)
    real = fake.write

    def write(cmd, timeout=None):
        if cmd.startswith("*ESE ") and cmd != "*ESE 24":
            raise KeyboardInterrupt()  # B: cut off before its own token goes out
        real(cmd, timeout)

    fake.write = write
    with pytest.raises(KeyboardInterrupt):
        b.sync()
    fake.write = real
    fake.replies.clear()
    e = on_disk(fake)[1]["ese"]
    assert fake.ese == token_a and e["original"] == 24 and e["also"] == [token_a] and e["token"] != token_a
    _, c = mk(fake)
    assert c.sync() == "ese" and fake.ese == 24 and "ese" not in on_disk(fake)[1]


def test_the_sync_token_is_never_the_value_found_in_the_register_even_when_the_draw_would_pick_it(monkeypatch):
    """Deterministic: the draw always takes the lowest allowed value, so A's token and, without the exclusion, B's would both be 32.
    B reads A's token from `*ESE?` and must pick another one."""
    monkeypatch.setattr(scope_mod.secrets, "randbelow", lambda n: 0)
    fake = FakeScope(ese=24)
    _, a = mk(fake)
    token_a = interrupted_sync(fake, a)
    assert token_a == 32 and fake.ese == 32
    _, b = mk(fake)
    assert b.sync() == "ese"
    assert b._last_token != token_a and b._last_token != 24
    assert fake.ese == 24


def test_token_excludes_the_values_it_is_given():
    _, s = mk(FakeScope(ese=24))
    s._ese_original = 24
    drawn = {s._token(exclude=(32, 33, 36, 37)) for _ in range(200)}
    assert not drawn & {32, 33, 36, 37, 24}
    assert drawn <= Scope._token_values()


def test_a_chain_of_cut_off_exchanges_keeps_the_original_and_a_bounded_list():
    fake = FakeScope(ese=24)
    for _ in range(12):
        interrupted_sync(fake, mk(fake)[1])
    e = on_disk(fake)[1]["ese"]
    assert e["original"] == 24 and len(e["also"]) <= 8 and fake.ese == e["token"]
    assert mk(fake)[1].sync() == "ese" and fake.ese == 24


# ------------------------------------------------------------------------------ R24-6: two instruments on one lock path
def test_another_instruments_pointer_entry_is_not_replaced_updated_or_dropped_by_this_one():
    a_fake = FakeScope(idn="Siglent Technologies,SDS2354X HD,FAKEAAAAAAAAAA,1.0")
    _, a = mk(a_fake)
    a.sync()
    a.identify()
    cut_off_fetch(a_fake, a, at=":WAV:POIN 40")
    theirs = on_disk(a_fake)[1]["wav"]
    b_fake = FakeScope(idn="Siglent Technologies,SDS2354X HD,FAKEBBBBBBBBBB,1.0")
    _, b = mk(b_fake)
    b_fake._vt = a_fake.now()
    b.sync()
    b.identify()
    found = pointers(b_fake)
    wf = b.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)  # several pages: the per-page update too
    assert wf.count == 100 and pointers(b_fake) == found and on_disk(a_fake)[1]["wav"] == theirs
    assert any("ANOTHER instrument" in n for n in wf.notes) and any("is not replaced" in w for w in wf.warnings)
    _, a2 = mk(a_fake)
    a2.sync()
    a2.identify()
    a2.fetch_waveform("C1", points=20, check_acquisition=False)  # its own instrument still gets its originals back
    assert a_fake.state["WAVeform:WIDTh"] == "BYTE" and "wav" not in on_disk(a_fake)[1]


def test_a_session_on_another_instrument_that_drops_the_ese_entry_says_whose_it_may_have_been():
    """The `*ESE` entry carries no identity (it is written before the identity is known). On a shared lock path another
    instrument's sync reads its own value, which is not the token, and drops the entry: documented, and said in its sync notes."""
    a_fake = FakeScope(ese=24)
    interrupted_sync(a_fake, mk(a_fake)[1])
    b_fake = FakeScope(ese=0)
    _, b = mk(b_fake)
    b_fake._vt = a_fake.now()
    assert b.sync() == "ese" and b_fake.ese == 0
    assert any("If another instrument uses this lock path the entry may have been its" in n for n in b.sync_info["notes"])


# ------------------------------------------------------------------------------ the match is against what the driver really set
def test_the_entry_learns_the_exact_start_and_points_before_each_page():
    fake, s = mk()
    seen = []

    def on_write(text):
        if text.startswith((":WAV:STAR ", ":WAV:POIN ")):
            left = on_disk(fake)[1]["wav"]["left"]
            seen.append((text, left["STAR"], left["POIN"]))

    hook(fake, on_write)
    s.fetch_waveform("C1", start=1000, points=100, max_chunk=40, check_acquisition=False)
    during = [x for x in seen if x[0] in (":WAV:STAR 1040", ":WAV:STAR 1080", ":WAV:POIN 20")]
    assert during == [(":WAV:STAR 1040", [1000, 1040], [40]), (":WAV:STAR 1080", [1040, 1080], [20, 40]), (":WAV:POIN 20", [1040, 1080], [20, 40])]


def test_a_later_window_set_by_someone_else_is_not_taken_for_the_leftover():
    """With ranges, another client's window inside [start, start + want] was taken for the leftover and replaced by the first
    originals. The match is now against the values the driver wrote."""
    fake, s = mk()
    fake.state["WAVeform:STARt"], fake.state["WAVeform:POINt"] = 7, 9
    real = hook(fake, lambda text: (_ for _ in ()).throw(KeyboardInterrupt()) if text == ":WAV:PRE?" else None)
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", points=5000, max_chunk=1000, check_acquisition=False)
    fake.write = real
    fake.replies.clear()
    fake.state["WAVeform:STARt"], fake.state["WAVeform:POINt"] = 2500, 300  # another client sets its own window afterwards
    _, later = mk(fake)
    later.sync()
    wf = later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert (fake.state["WAVeform:STARt"], fake.state["WAVeform:POINt"]) == (2500, 300)  # the other client's, as found
    assert any("taken as found and the entry is dropped" in n for n in wf.notes)


def test_a_change_to_exactly_a_value_the_driver_set_cannot_be_told_from_the_leftover():
    """The known limit, documented: here another client sets the start to the very value the cut-off read had written."""
    fake, s = mk()
    fake.state["WAVeform:STARt"] = 7
    cut_off_fetch(fake, s, at=":WAV:STAR 1040")
    fake.state["WAVeform:STARt"] = 1000  # a value the driver had set earlier in that read
    _, later = mk(fake)
    later.sync()
    later.fetch_waveform("C1", points=50, check_acquisition=False)
    assert fake.state["WAVeform:STARt"] == 7


def test_a_pointer_reply_that_cannot_be_read_leaves_an_existing_entry_untouched_and_unused():
    fake, s = mk()
    found = pointers(fake)
    cut_off_fetch(fake, s)
    before = on_disk(fake)[1]["wav"]
    _, later = mk(fake)
    later.sync()
    real = garble_once(fake, ":WAV:WIDT?", b"garbage\n")
    wf = later.fetch_waveform("C1", points=50, check_acquisition=False)
    fake.write = real
    assert on_disk(fake)[1]["wav"] == before and any("the entry is kept untouched and this read does not use it" in n for n in wf.notes)
    assert not any("garbage" in c for c in fake.commands())
    _, third = mk(fake)
    third.sync()
    third.fetch_waveform("C1", points=50, check_acquisition=False)  # the next read with clean replies settles it
    assert "wav" not in on_disk(fake)[1] and pointers(fake) == {**found, "WAVeform:WIDTh": "BYTE"}

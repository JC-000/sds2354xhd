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
    assert status == leftover.OK and data["stop"]["op"] == "a multi-page waveform read"  # already on disk when the stop went out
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
    assert fake.trigger_status == "Stop" and on_disk(fake)[1]["stop"]["op"] == "a multi-page waveform read"

    fake.advance(60)
    _, later = mk(fake)  # a new session: nothing in memory
    later.sync()
    mark = len(fake.log)
    snap = later.snapshot(check_acquisition=False)
    told = snap["leftover"]["stopped_by_driver"]
    assert told["operation"] == "a multi-page waveform read" and 150 < told["age_s"] < 400 and told["trigger_status"] == "Stop"
    assert "THE DRIVER STOPPED THE ACQUISITION" in told["note"] and "Nothing is restarted automatically" in told["note"]
    assert ":TRIG:RUN" not in fake.commands()[mark:] and fake.trigger_status == "Stop"  # report only
    assert "stopped_by_driver" in later.snapshot(check_acquisition=False)["leftover"]  # it stays until something changes
    later.run()  # the person's explicit act
    assert on_disk(fake) == (leftover.ABSENT, {}) and "stopped_by_driver" not in later.snapshot(check_acquisition=False)["leftover"]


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
    assert s.fetch_waveform("C1", points=100).count == 100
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
    assert left["stopped_by_driver"]["operation"] == "a multi-page waveform read"
    assert left["previous_session"]["ended"].startswith("interrupted") and left["previous_session"]["operation"] == "a multi-page waveform read"


# ============================================================================== round 22
def test_a_previous_session_is_not_used_up_by_a_status_call_that_fails_before_it_can_show_it(opened):
    """R22-2. The first status after a killed session is the likeliest one to hit a hiccup: the report is taken LAST in the snapshot,
    and it is dropped only when a later session opens after a status call that completed."""
    with pytest.raises(KeyboardInterrupt):
        with scope_mod.connect():
            raise KeyboardInterrupt()
    with scope_mod.connect() as s:
        real = hook(opened, lambda text: opened.replies.clear() if text == ":DVM?" else None)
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

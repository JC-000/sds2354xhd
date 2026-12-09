"""The shared settle state is fail-safe: whatever is wrong with it counts as "a change may have just happened"."""

import json
import os
import signal
import stat

import pytest

import siglent_sds2354xhd.state as state_mod
from fake_scope import FakeScope
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.state import SharedState, default_path


def vmk(lag=0.0, jitter=True, state_path=None):
    fake = FakeScope()
    fake.measure_lag_s, fake.measure_jitter = lag, jitter
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)
    if state_path:
        s._shared = SharedState(state_path)
    return fake, s


def state_path():
    return SharedState().path


# ------------------------------------------------------------------------------------- reading
def test_absent_means_no_known_change():
    fake, s = vmk()
    assert s._change_age() is None
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is True and "no setting change by this driver is on record" in out["evidence"]
    assert "front panel" in out["evidence"]


@pytest.mark.parametrize("content", [b"{not json", b"[1, 2]", b'{"changed_at": NaN}', b'{"changed_at": Infinity}',
                                     b'{"changed_at": true}', b'{"changed_at": "yesterday"}', b"x" * 5000, b"", b"\xff\xfe"])
def test_a_bad_file_counts_as_recently_changed(content):
    fake, s = vmk()
    open(state_path(), "wb").write(content)
    assert SharedState().read()[0] == "bad"
    assert s._change_age() == 0.0 and s._recently_changed()
    t0 = fake.now()
    out = s.measure("C1", ["PKPK"], enable=True)
    assert fake.now() - t0 >= 1.5  # it waited out the settle time
    assert "no setting change" not in out["evidence"]


def test_a_future_dated_file_is_not_trusted():
    fake, s = vmk()
    json.dump({"changed_at": fake.now() + 3600}, open(state_path(), "w"))
    assert s._change_age() == 0.0


def test_an_old_change_is_old():
    fake, s = vmk()
    json.dump({"changed_at": fake.now() - 100}, open(state_path(), "w"))
    assert round(s._change_age()) == 100 and not s._recently_changed()


def test_a_fifo_at_the_path_does_not_block_and_counts_as_recent():
    os.mkfifo(state_path())
    fake, s = vmk()
    signal.alarm(5)  # the old code blocked forever here
    try:
        assert SharedState().read()[0] == "bad" and s._recently_changed()
    finally:
        signal.alarm(0)
    assert SharedState().update(changed_at=1.0) is True  # replacing it is allowed (it is not followed or opened for writing)
    assert stat.S_ISREG(os.stat(state_path()).st_mode)


def test_a_symlink_at_the_path_is_not_followed(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text('{"changed_at": 1}')
    os.symlink(victim, state_path())
    assert SharedState().read()[0] == "bad"
    SharedState().update(changed_at=2.0)
    assert victim.read_text() == '{"changed_at": 1}'  # the target was not written through the link


def test_another_users_file_is_not_trusted(monkeypatch):
    SharedState().update(changed_at=1.0)
    assert SharedState().read()[0] == "ok"
    monkeypatch.setattr(os, "getuid", lambda: os.stat(state_path()).st_uid + 1)
    assert SharedState().read()[0] == "bad"


# ------------------------------------------------------------------------------------- writing
def test_writes_use_an_unpredictable_temporary_name_and_leave_nothing_behind(tmp_path):
    path = state_path()
    decoy = tmp_path / "victim"
    decoy.write_text("keep")
    os.symlink(decoy, f"{path}.{os.getpid()}.tmp")  # the name the old code used
    SharedState().update(changed_at=5.0)
    assert decoy.read_text() == "keep"
    leftovers = [n for n in os.listdir(tmp_path) if n.startswith(".sds2354xhd-state-")]
    assert leftovers == [] and SharedState().read() == ("ok", {"changed_at": 5.0})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_a_change_that_cannot_be_recorded_is_still_recent_in_this_process(tmp_path):
    fake, s = vmk(state_path=str(tmp_path / "no" / "such" / "dir" / "x.state"))
    s.set_channel(1, scale=0.5)
    assert SharedState(str(tmp_path / "no" / "such" / "dir" / "x.state")).read()[0] == "absent"
    assert state_mod.PROCESS["changed_at"] is not None and state_mod.PROCESS["write_failed"] and s._recently_changed()
    t0 = fake.now()
    out = s.measure("C1", ["PKPK"], enable=True)
    assert fake.now() - t0 >= 1.5 and "no setting change" not in out["evidence"]


def test_lock_and_state_are_always_paired_whatever_the_lock_setting(monkeypatch, tmp_path):
    """One normalisation (state.lock_path) serves the lock and the state file: a relative or empty setting can no longer give a
    cwd-relative lock next to a /tmp state file."""
    from siglent_sds2354xhd.transport import _FileLock

    monkeypatch.chdir(tmp_path)
    for value, want in (("", state_mod.DEFAULT_LOCK), ("lock", str(tmp_path / "lock")), ("./x.lock", str(tmp_path / "x.lock")),
                        ("../x", str(tmp_path.parent / "x")), ("/var/tmp/custom.lock", "/var/tmp/custom.lock")):
        monkeypatch.setenv("SDS2354XHD_LOCK", value)
        assert str(_FileLock(1.0).path) == want and default_path() == want + ".state" and state_mod.lock_path() == want
    monkeypatch.delenv("SDS2354XHD_LOCK")
    assert str(_FileLock(1.0).path) == state_mod.DEFAULT_LOCK and default_path() == state_mod.DEFAULT_LOCK + ".state"


def test_two_processes_with_the_same_relative_lock_setting_in_one_directory_share_lock_and_state(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SDS2354XHD_LOCK", "rel.lock")
    from siglent_sds2354xhd.transport import _FileLock

    lk = _FileLock(0.2)
    lk.acquire()
    try:
        with pytest.raises(Exception, match="in use"):
            _FileLock(0.1).acquire()  # the relative setting really locks (the same absolute file)
        assert SharedState().update(changed_at=3.0) and (tmp_path / "rel.lock.state").exists()
    finally:
        lk.release()
    assert not (tmp_path.parent / "sds2354xhd.lock.state").exists()


# ----------------------------------------------------------------- every write path marks a change
@pytest.mark.parametrize("name,call", [
    ("set_channel", lambda s: s.set_channel(1, scale=0.5)),
    ("set_timebase", lambda s: s.set_timebase(scale=2e-6)),
    ("set_acquisition", lambda s: s.set_acquisition(type="PEAK")),
    ("set_trigger", lambda s: s.set_trigger(level=0.1)),
    ("raw_write", lambda s: s.raw_write(":TIM:DEL 0")),
    ("run", lambda s: s.run()), ("stop", lambda s: s.stop()), ("single", lambda s: s.single()),
    ("force", lambda s: s.force_trigger()),
    ("autoset", lambda s: s.autoset(confirm=True)),
    ("recall_default", lambda s: s.recall_factory_default(confirm=True)),
    ("reset", lambda s: s.reset(confirm=True)),
    ("dvm", lambda s: s.set_dvm(enabled=True)), ("counter", lambda s: s.set_counter(enabled=True)),
    ("trigger_config", lambda s: s.trigger_config(type="PULSe", settings={"polarity": "NEGative"})),
    ("area_config", lambda s: s.area_config("display", settings={"axis": True})),
    ("math_config", lambda s: s.math_config(1, enabled=True)),
    ("decode_config", lambda s: s.decode_config(1, decode_enabled=True)),
])
def test_every_kind_of_write_marks_a_change(name, call):
    fake, s = vmk()
    s.allow_unverified = True
    assert s._change_age() is None
    call(s)
    assert s._change_age() is not None, name
    assert SharedState().read()[0] == "ok"


def test_waveform_pointers_and_measurement_plumbing_do_not_mark_a_change():
    fake, s = vmk()
    fake.trigger_status = "Stop"  # (a fetch of a running acquisition stops and runs it: those writes do mark a change)
    s.fetch_waveform("C1", points=10)
    s.measure("C1", ["PKPK"], enable=True)
    assert s._change_age() is None


@pytest.fixture
def tools_all(monkeypatch):
    from contextlib import contextmanager

    import siglent_sds2354xhd.mcp_server as srv

    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)  # a NEW Scope per call
        s.allow_unverified = True
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    return fake


def test_every_tool_that_writes_leaves_the_mark(tools_all):
    import asyncio

    import siglent_sds2354xhd.mcp_server as srv
    from test_wedge import TOOL_CALLS

    fake = tools_all
    missed = []
    for name, args in TOOL_CALLS:
        for p in (state_path(),):
            if os.path.exists(p):
                os.unlink(p)
        n = len(fake.log)
        try:
            asyncio.run(srv.mcp.call_tool(name, args))
        except Exception:  # refusals are fine: only what was SENT matters
            pass
        if fake.wedged:
            fake.reset_wedge()
        writes = [c for c, _ in fake.log[n:] if "?" not in c.split(" ")[0] and Scope._affects_readings(c)
                  and not c.startswith((":MEAS:SIMP", ":MEAS ", "*ESE"))]
        if writes and SharedState().read()[0] != "ok":
            missed.append((name, args, writes[:2]))
    assert not missed, missed


# ------------------------------------------------------------------------------- the settled rule
def test_ten_seconds_after_the_last_known_change_a_single_read_is_settled():
    fake, s = vmk(lag=1.0)
    s.set_channel(1, scale=0.5)
    fake.advance(11)
    t0 = fake.now()
    out = s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)  # (the liveness check waits an interval of its own)
    assert fake.now() == t0 and out["settled"] is True and "11 s since the last setting change" in out["evidence"]


def test_a_bad_state_never_yields_settled_on_the_ten_second_rule():
    fake, s = vmk(lag=0.0, jitter=False)  # identical reads
    open(state_path(), "wb").write(b"junk")
    fake.advance(100)
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and "cannot be relied on" in out["evidence"]


def test_a_stale_reading_that_does_not_fit_the_screen_range_is_flagged():
    fake, s = vmk(jitter=True)
    fake.state["CHANnel1:SCALe"] = 0.002
    fake.measure_values["PKPK"] = 0.017  # the stale 17 mV reading at 2 mV/div from the live check
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and "PKPK" in out["off_screen_or_stale"] and "screen height" in out["off_screen_or_stale"]["PKPK"]
    assert any("off screen or stale" in n for n in out["notes"])
    fake.measure_values["PKPK"] = 0.0005
    assert s.measure("C1", ["PKPK"], enable=True)["off_screen_or_stale"] == {}


# ----------------------------------------------------------- R15-1: the memory is process-wide, not per Scope
@pytest.fixture
def unwritable_dir(tmp_path, monkeypatch):
    d = tmp_path / "ro"
    d.mkdir()
    monkeypatch.setenv("SDS2354XHD_LOCK", str(d / "scope.lock"))
    os.chmod(d, 0o500)
    yield d
    os.chmod(d, 0o700)


def test_an_unwritable_state_directory_is_never_reported_as_no_change_on_record(unwritable_dir):
    fake = FakeScope()
    sc = lambda: Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)  # a new Scope per call
    out = sc().measure("C1", ["PKPK"], enable=True)  # nothing was ever changed, the directory simply cannot hold state
    assert out["settled"] is False and "no setting change" not in out["evidence"] and "not writable" in out["evidence"]
    assert any("SDS2354XHD_LOCK" in n for n in out["notes"])
    sc().set_channel(1, scale=0.5)  # one Scope...
    assert state_mod.PROCESS["write_failed"]
    out = sc().measure("C1", ["PKPK"], enable=True)  # ...another Scope, same process
    assert out["settled"] is False and "no setting change" not in out["evidence"]


def test_through_the_mcp_layer_an_unwritable_state_location_makes_every_measurement_unsettled(unwritable_dir, monkeypatch):
    import asyncio
    from contextlib import contextmanager

    import siglent_sds2354xhd.mcp_server as srv

    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    asyncio.run(srv.mcp.call_tool("sds_set_channel", {"channel": 1, "scale": 0.5}))
    for _ in range(2):
        res = asyncio.run(srv.mcp.call_tool("sds_measure", {"enable": True}))
        out = res.structured_content or json.loads(res.content[0].text)
        assert out["settled"] is False and "settle state" in out["evidence"] and any("recover" in n for n in out["notes"])


def test_a_foreign_state_file_gets_the_recovery_hint(monkeypatch):
    fake, s = vmk()
    SharedState().update(changed_at=1.0)
    monkeypatch.setattr(os, "getuid", lambda: os.stat(state_path()).st_uid + 1)
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and any("remove the state file" in n and "SDS2354XHD_LOCK" in n for n in out["notes"])


def test_state_updates_require_the_scope_lock():
    class Unlocked(FakeScope):
        holds_lock = False

    s = Scope(Unlocked(), sleep=lambda x: None)
    with pytest.raises(Exception, match="lock is held"):
        s.set_channel(1, scale=0.5)


def test_a_legitimately_off_screen_value_is_returned_as_read_and_flagged():
    fake, s = vmk(jitter=False)
    fake.state["CHANnel1:SCALe"] = 0.002
    fake.measure_values["PKPK"] = 0.017
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["values"]["PKPK"] == 0.017 and out["raw"]["PKPK"] and "PKPK" in out["off_screen_or_stale"]


# ------------------------------------------------------------------------- failure and recovery (round 16)
def break_replace(monkeypatch, times):
    real = os.replace
    left = {"n": times}

    def replace(a, b, *args, **kw):
        if left["n"] > 0:
            left["n"] -= 1
            raise OSError(28, "No space left on device")
        return real(a, b, *args, **kw)

    monkeypatch.setattr(os, "replace", replace)
    return left


def test_a_transient_write_failure_clears_itself_with_the_next_successful_write(monkeypatch, tmp_path):
    path = str(tmp_path / "t.state")
    st = SharedState(path)
    state_mod.PROCESS["changed_at"] = 100.0
    left = break_replace(monkeypatch, 99)
    assert st.update(changed_at=100.0) is False
    assert "No space" in st.write_failure() and "No space" in st.problem()
    left["n"] = 0  # the location is healthy again
    assert st.update(changed_at=101.0) is True
    assert st.write_failure() is None and st.problem() is None and st.read() == ("ok", {"changed_at": 101.0})


def test_a_later_write_that_does_not_carry_the_lost_change_does_not_clear_the_failure(monkeypatch, tmp_path):
    st = SharedState(str(tmp_path / "t.state"))
    state_mod.PROCESS["changed_at"] = 100.0
    break_replace(monkeypatch, 3)
    assert st.update(changed_at=100.0) is False
    assert st.update(run_at=1.0) is True  # an unrelated key: the lost change is still missing from the file
    assert st.write_failure() is not None
    assert st.heal() is True and st.write_failure() is None and st.read()[1]["changed_at"] == 100.0


def test_scope_heals_after_a_transient_failure_and_measurements_settle_again(monkeypatch, tmp_path):
    fake, s = vmk(state_path=str(tmp_path / "t.state"))
    left = break_replace(monkeypatch, 99)
    s.set_channel(1, scale=0.5)  # the write of the change fails (in memory only)
    assert state_mod.PROCESS["write_failed"] and s._recently_changed()
    left["n"] = 0  # the location is healthy again
    out = s.measure("C1", ["PKPK"], enable=True)  # the measurement itself heals the state first
    assert SharedState(str(tmp_path / "t.state")).read()[0] == "ok" and not state_mod.PROCESS["write_failed"]
    assert "cannot be relied on" not in " ".join(out["notes"])
    fake.advance(60)
    out = s.measure("C1", ["PKPK"], enable=True)  # long after the change: a clean single read, settled
    assert out["settled"] is True and "no setting change" not in out["evidence"] and "s since the last setting change" in out["evidence"]


def test_the_failure_flag_is_per_state_path(monkeypatch, tmp_path):
    bad = SharedState(str(tmp_path / "no" / "such" / "dir" / "x.state"))
    good = SharedState(str(tmp_path / "good.state"))
    assert bad.update(changed_at=1.0) is False
    assert bad.problem() and good.problem() is None and good.write_failure() is None
    assert good.update(changed_at=2.0) is True  # a good path's success does not clear the other path's failure
    assert bad.write_failure() is not None


def test_a_failing_atomic_write_is_retried_and_then_stamped_in_place(monkeypatch, tmp_path):
    path = tmp_path / "t.state"
    st = SharedState(str(path))
    st.update(changed_at=1.0)
    left = break_replace(monkeypatch, 2)  # two failures, the third try works
    assert st.update(changed_at=5.0) is True and st.read() == ("ok", {"changed_at": 5.0}) and left["n"] == 0
    break_replace(monkeypatch, 99)  # the atomic write never works: the existing file is stamped in place
    assert st.update(changed_at=9.0) is True
    assert st.read() == ("ok", {"changed_at": 9.0}) and st.write_failure() is None
    assert [n for n in os.listdir(tmp_path) if n.startswith(".sds2354xhd-state-")] == []


def test_in_place_stamping_never_follows_a_symlink_or_touches_another_users_file(monkeypatch, tmp_path):
    target = tmp_path / "target"
    target.write_text("keep")
    link = tmp_path / "t.state"
    link.symlink_to(target)
    st = SharedState(str(link))
    break_replace(monkeypatch, 99)
    assert st.update(changed_at=1.0) is False and target.read_text() == "keep"


def test_changed_at_never_moves_backwards(tmp_path):
    st = SharedState(str(tmp_path / "t.state"))
    st.update(changed_at=50.0)
    st.update(changed_at=10.0)  # an older value (a healing write) must not hide a newer change by another process
    assert st.read()[1]["changed_at"] == 50.0


def test_the_recovery_text_says_to_restart_the_server():
    assert "restart the MCP server" in state_mod.RECOVERY


def test_the_real_transport_lock_is_what_allows_the_state_to_be_written(tmp_path):
    """No patched connect: a real UsbtmcTransport (fake USB device behind it) holds the real flock."""
    from fake_usb import FakeUsbDevice
    from siglent_sds2354xhd.errors import ScopeError
    from siglent_sds2354xhd.transport import UsbtmcTransport

    fake = FakeScope()
    t = UsbtmcTransport(device=FakeUsbDevice(fake.respond), timeout=0.05)
    assert t.holds_lock is True
    s = Scope(t, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.05)
    s.set_channel(1, scale=0.5)
    assert SharedState().read()[0] == "ok" and "changed_at" in SharedState().read()[1]
    t.close()
    assert t.holds_lock is False
    with pytest.raises(ScopeError, match="lock is held"):
        s._mark_changed()  # after close, the guard refuses


# ------------------------------------------------------------------------------- round 16b
def test_a_hard_linked_state_file_is_bad_and_is_never_stamped_through(monkeypatch, tmp_path):
    other = tmp_path / "other-file"
    other.write_text("precious " * 1000)  # bigger than MAX_BYTES, owned by us
    path = tmp_path / "t.state"
    os.link(other, path)
    st = SharedState(str(path))
    assert st.read()[0] == "bad" and "unusable" in st.problem()
    break_replace(monkeypatch, 99)  # the atomic write fails, as on a full disk: stamping in place is the fallback
    assert st.update(changed_at=123.0) is False
    assert other.read_text() == "precious " * 1000  # not truncated, not overwritten
    small = tmp_path / "small"
    small.write_text("x")
    path2 = tmp_path / "t2.state"
    os.link(small, path2)
    assert SharedState(str(path2)).read()[0] == "bad"
    assert SharedState(str(path2))._stamp_in_place(1.0) is False and small.read_text() == "x"  # nlink 2
    big = tmp_path / "big.state"
    big.write_text("x" * (state_mod.MAX_BYTES + 1))
    assert SharedState(str(big))._stamp_in_place(1.0) is False and big.read_text() == "x" * (state_mod.MAX_BYTES + 1)


def test_a_normal_single_link_file_is_still_stamped_in_place(monkeypatch, tmp_path):
    st = SharedState(str(tmp_path / "t.state"))
    st.update(changed_at=1.0)
    break_replace(monkeypatch, 99)
    assert st.update(changed_at=2.0) is True and st.read() == ("ok", {"changed_at": 2.0})


@pytest.mark.parametrize("future", [3600.0, 1e9, 1e300])
def test_a_future_timestamp_is_bad_with_a_recovery_note_and_is_replaced_on_the_next_write(tmp_path, future):
    clock = lambda: 1000.0
    path = tmp_path / "t.state"
    path.write_text(json.dumps({"changed_at": 1000.0 + future}))
    st = SharedState(str(path), clock=clock)
    assert st.read()[0] == "bad" and "unusable" in st.problem() and "in the future" in st.problem()
    assert st.update(changed_at=1001.0) is True  # not preserved
    assert st.read() == ("ok", {"changed_at": 1001.0}) and st.problem() is None


def test_a_timestamp_a_few_seconds_ahead_is_tolerated_and_run_at_is_checked_too(tmp_path):
    clock = lambda: 1000.0
    path = tmp_path / "t.state"
    path.write_text(json.dumps({"changed_at": 1003.0}))
    assert SharedState(str(path), clock=clock).read()[0] == "ok"
    path.write_text(json.dumps({"changed_at": 1000.0, "run_at": 5000.0}))
    assert SharedState(str(path), clock=clock).read()[0] == "bad"


def test_a_scope_with_an_injected_clock_judges_future_by_that_clock(tmp_path):
    fake, s = vmk(state_path=None)
    s._shared = None
    path = state_path()
    pathlib = __import__("pathlib")
    pathlib.Path(path).write_text(json.dumps({"changed_at": fake.now() + 3600}))
    assert s._state().read()[0] == "bad"
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and any("SDS2354XHD_LOCK" in n for n in out["notes"])


def test_the_lock_path_is_resolved_once_and_expands_the_home_directory(monkeypatch, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)
    monkeypatch.setenv("SDS2354XHD_LOCK", "rel.lock")
    p1 = state_mod.lock_path()
    monkeypatch.chdir(second)  # a later chdir must not move it
    assert state_mod.lock_path() == p1 == str(first / "rel.lock") and default_path() == p1 + ".state"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SDS2354XHD_LOCK", "~/home.lock")
    assert state_mod.lock_path() == str(tmp_path / "home.lock")

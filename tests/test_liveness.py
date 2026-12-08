"""Acquisition liveness: `acquiring: true | false | "unknown"` from the acquisition counter.

Observed on the real unit for hours: trigger status Auto (Arm after a stop/run), normal sample rate and points, settings accepted, yet no
trace and a counter flat at 0. The counter may also SATURATE on a healthy unit (it read 9644 once, the same number as the history-frame
count), so a flat NON-ZERO counter is never "dead". The fake models both (`acq_dead`, `numacq_cap`)."""

import asyncio
import json
from contextlib import contextmanager

import pytest

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd import liveness
from siglent_sds2354xhd.errors import ScopeError
from siglent_sds2354xhd.scope import Scope


def mk(dead=False, **state):
    fake = FakeScope()
    fake.acq_dead = dead
    for k, v in state.items():
        fake.state[k.replace("__", ":")] = v
    slept = []

    def sleep(x):
        slept.append(x)
        fake.advance(x)

    s = Scope(fake, sleep=sleep, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
    fake.advance(100)  # no driver change is "recent" at the start
    return fake, s, slept


# ------------------------------------------------------------------------------------------ the verdicts
def test_a_rising_counter_is_acquiring():
    fake, s, slept = mk()
    out = s.acquisition_liveness()
    assert out["acquiring"] is True and out["numacq"][1] > out["numacq"][0] and "rose" in out["note"]
    assert slept == [liveness.MIN_INTERVAL_S]  # 1 us/div: the minimum interval


def test_a_flat_non_zero_counter_may_be_a_cap_and_is_never_called_dead():
    fake, s, slept = mk()
    fake.numacq = fake.numacq_cap  # a healthy unit that has reached the cap
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and "cap" in out["note"] and "9644" in out["note"] and "NOT ACQUIRING" not in out["note"]
    assert out["numacq"] == [9644, 9644] and len(slept) == 1  # no extra wait either: nothing more to learn


def test_flat_at_zero_through_the_whole_wait_in_auto_at_a_fast_timebase_is_not_acquiring():
    fake, s, slept = mk(dead=True)
    assert s.trigger_status() == "Auto" and s.acquisition().sample_rate == 2e9 and s.acquisition().points == 20000  # all normal
    out = s.acquisition_liveness()
    assert out["acquiring"] is False and out["numacq"] == [0, 0, 0] and out["trigger_status"] == "Auto"
    assert "NOT ACQUIRING (on current evidence)" in out["note"] and "climbs from 0" in out["note"] and "person at the instrument" in out["note"]
    assert slept == [liveness.MIN_INTERVAL_S, liveness.extra_wait_for(20_000_000)]  # 20M: 2 s + 4 s


def test_a_counter_that_is_still_zero_after_the_first_wait_but_rises_in_the_longer_one_is_acquiring():
    fake, s, slept = mk()
    fake.numacq_script = [0, 0, 7]
    out = s.acquisition_liveness()
    assert out["acquiring"] is True and "restarting" in out["note"] and out["numacq"] == [0, 0, 7]


def test_a_counter_that_goes_down_is_a_reset_not_activity():
    fake, s, slept = mk()
    fake.numacq_script = [9644, 0]
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and "DOWN" in out["note"]


def test_after_stop_and_run_the_dead_unit_shows_arm_and_is_still_not_acquiring():
    fake, s, slept = mk(dead=True)
    s.stop()
    assert s.acquisition_liveness()["acquiring"] == "unknown"  # stopped: nothing to check
    s.run()
    assert fake.trigger_status == "Arm"
    fake.advance(10)
    assert s.acquisition_liveness()["acquiring"] is False  # Arm in AUTO with a counter that stays at 0


def test_a_forced_trigger_never_completes_on_the_dead_unit_but_does_on_a_live_one():
    live, s, _ = mk()
    live.write(":TRIG:MODE FTRIG")
    assert [live.respond(":TRIG:STAT?") for _ in range(3)][-1] == b"Stop\n"
    dead, s2, _ = mk(dead=True)
    dead.write(":TRIG:MODE FTRIG")
    assert {dead.respond(":TRIG:STAT?") for _ in range(10)} == {b"Ready\n"}


def test_stopped_is_unknown_and_reads_the_counter_once_without_waiting():
    fake, s, slept = mk()
    s.stop()
    fake.advance(10)
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and len(out["numacq"]) == 1 and slept == [] and "stopped" in out["note"]


@pytest.mark.parametrize("setup,word", [
    ({"TRIGger:MODE": "NORMal"}, "NORMAL"),
    ({"TRIGger:MODE": "SINGle"}, "SINGLE"),
    ({"ACQuire:SEQuence": True}, "sequence"),
    ({"TIMebase:SCALe": 0.02}, "slow timebase"),
    ({"TIMebase:SCALe": 0.5}, "slow timebase"),
    ({"ACQuire:TYPE": "AVERage,16"}, "average"),
    ({"ACQuire:TYPE": "ERES,1.0"}, "eres"),
    ({"ACQuire:TYPE": "PEAK"}, "peak"),
    ({"ACQuire:MODE": "ROLL"}, "roll"),
    ({"FUNCtion1": True}, "math"),
])
def test_where_a_flat_counter_is_legitimate_the_answer_is_unknown_never_false(setup, word):
    fake, s, slept = mk(dead=True)
    for k, v in setup.items():
        fake.state[k] = v
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and "cannot tell" in out["note"] and word.lower() in out["note"].lower(), out


def test_roll_by_the_trigger_status_is_unknown():
    fake, s, slept = mk(dead=True)
    fake.trigger_status = "Roll"
    assert s.acquisition_liveness()["acquiring"] == "unknown"


def test_just_below_the_slow_threshold_a_dead_unit_is_still_called_dead():
    fake, s, slept = mk(dead=True, **{"TIMebase__SCALe": 0.01})
    assert s.acquisition_liveness()["acquiring"] is False


def test_a_setting_changed_moments_ago_is_unknown_because_the_counter_restarts_with_it():
    fake, s, slept = mk(dead=True)
    s.set_channel(1, scale=0.5)
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and "moments ago" in out["note"] and slept == []


@pytest.mark.parametrize("tdiv,first_wait", [(1e-6, 0.3), (1e-3, 0.3), (0.01, 0.3), (0.0004, 0.3)])
def test_the_first_wait_scales_with_the_timebase_and_is_clamped(tdiv, first_wait):
    fake, s, slept = mk(**{"TIMebase__SCALe": tdiv})
    s.acquisition_liveness()
    assert slept[0] == pytest.approx(first_wait)
    assert liveness.interval_for(0.1) == 2.5 and liveness.interval_for(1.0) == 3.0


@pytest.mark.parametrize("depth,extra", [("20M", 6.0), ("2M", 2.4), ("200k", 2.04), ("10k", 2.002)])
def test_the_longer_second_wait_scales_with_the_memory_depth(depth, extra):
    fake, s, slept = mk(dead=True, **{"ACQuire:MDEPth": depth})
    s.acquisition_liveness()
    assert slept[1] == pytest.approx(extra)


# ------------------------------------------------------------------------------------------ cost: the verdict is cached
def test_a_verdict_is_reused_until_a_setting_changes_or_it_is_too_old_and_a_false_is_always_rechecked():
    fake, s, slept = mk()
    s.acquisition_liveness()
    n = len(slept)
    out = s.acquisition_liveness()
    assert out["cached"] is True and len(slept) == n  # no second wait
    s.set_channel(1, scale=0.5)
    fake.advance(10)
    assert "cached" not in s.acquisition_liveness() and len(slept) == n + 1  # a change invalidated it
    fake.advance(liveness.CACHE_S + 1)
    assert "cached" not in s.acquisition_liveness()  # too old


def test_a_false_verdict_is_never_cached_it_is_rechecked_every_time():
    fake, s, slept = mk(dead=True)
    assert s.acquisition_liveness()["acquiring"] is False
    m = len(slept)
    again = s.acquisition_liveness()
    assert again["acquiring"] is False and "cached" not in again and len(slept) > m


def test_the_cache_is_shared_by_the_scope_objects_of_one_process():
    fake, s, slept = mk()
    s.acquisition_liveness()
    s2 = Scope(fake, sleep=slept.append, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
    assert s2.acquisition_liveness()["cached"] is True


# ------------------------------------------------------------------------------------------ where it is exposed
def test_snapshot_carries_acquiring_and_the_flag_turns_it_off_but_health_does_not_carry_it():
    fake, s, _ = mk(dead=True)
    snap = s.snapshot()
    assert snap["acquiring"] is False and "NOT ACQUIRING" in snap["acquiring_note"] and snap["acquisition_check"]["numacq"] == [0, 0, 0]
    n = len(fake.commands())
    off = s.snapshot(check_acquisition=False)
    assert off["acquiring"] == "unknown" and "not checked" in off["acquiring_note"]
    assert ":ACQ:NUMACq?" not in fake.commands()[n:]
    h = s.health()
    assert "acquiring" not in h and "acquisition_check" not in h  # the latch-recovery path stays minimal


def test_measure_flags_its_values_only_when_the_verdict_is_false_and_keeps_the_numbers():
    fake, s, _ = mk(dead=True)
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["acquiring"] is False and out["settled"] is False and out["values"]["PKPK"] is not None
    assert "not acquiring" in out["evidence"] and any("NOT ACQUIRING" in n for n in out["notes"])
    ok = mk()[1].measure("C1", ["PKPK"], enable=True)
    assert ok["acquiring"] is True and ok["settled"] is True
    capped, sc, _ = mk()
    capped.numacq = capped.numacq_cap  # a healthy unit with a saturated counter: the values are NOT flagged
    flat = sc.measure("C1", ["PKPK"], enable=True)
    assert flat["acquiring"] == "unknown" and flat["settled"] is True
    skipped = mk(dead=True)[1].measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert skipped["acquiring"] == "unknown" and skipped["settled"] is True


def test_a_check_that_fails_is_unknown_and_never_breaks_the_call_it_guards(monkeypatch):
    fake, s, _ = mk()
    monkeypatch.setattr(Scope, "acquisition_liveness", lambda self, use_cache=True: (_ for _ in ()).throw(ScopeError("boom")))
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["acquiring"] == "unknown" and out["values"]["PKPK"] is not None
    assert s.snapshot()["acquiring"] == "unknown"


# ------------------------------------------------------------------------------------------ the fetch
def test_the_fetch_result_says_acquiring_and_live_data_at_the_top_level():
    fake, s, _ = mk(dead=True)
    wf = s.fetch_waveform("C1", points=100)
    assert wf.acquiring is False and wf.live_data is False and any("NOT ACQUIRING" in w for w in wf.warnings)
    assert wf.metadata()["acquiring"] is False and wf.metadata()["live_data"] is False
    live = mk()[1].fetch_waveform("C1", points=100)
    assert live.acquiring is True and live.live_data is True and not any("NOT ACQUIRING" in w for w in live.warnings)
    f3, s3, _ = mk(dead=True)
    stopped = s3.fetch_waveform("C1", points=100, stop_first=True)  # stopped on purpose: nothing to flag, no counter read
    assert stopped.acquiring == "unknown" and stopped.live_data is None and ":ACQ:NUMACq?" not in f3.commands()


def test_a_multi_page_fetch_of_a_running_acquisition_stops_it_and_sets_it_running_again():
    fake, s, _ = mk()
    assert fake.trigger_status == "Auto"
    wf = s.fetch_waveform("C1", points=100, max_chunk=40)  # three pages
    cmds = fake.commands()
    assert cmds.count(":TRIG:STOP") == 1 and cmds.count(":TRIG:RUN") == 1 and cmds.index(":TRIG:STOP") < cmds.index(":WAV:DATA?") < cmds.index(":TRIG:RUN")
    assert fake.trigger_status == "Auto" and wf.count == 100
    assert any("3 pages" in n and "stopped for the fetch" in n for n in wf.notes)


def test_a_multi_page_fetch_of_a_stopped_acquisition_does_not_touch_the_run_state():
    fake, s, _ = mk()
    s.stop()
    fake.advance(10)
    wf = s.fetch_waveform("C1", points=100, max_chunk=40)
    assert ":TRIG:RUN" not in fake.commands() and fake.trigger_status == "Stop" and wf.count == 100


def test_a_single_page_fetch_of_a_running_acquisition_goes_ahead_with_a_note():
    fake, s, _ = mk()
    wf = s.fetch_waveform("C1", points=100)
    assert ":TRIG:STOP" not in fake.commands() and any("single page" in n for n in wf.notes)


def test_a_running_fetch_right_after_a_depth_change_is_refused_with_the_reason_and_nothing_is_read():
    fake, s, _ = mk()
    s.set_acquisition(memory_depth="2M")
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="was changed .* ago.*front panel.*leading \\(unproven\\) suspect.*stop_first"):
        s.fetch_waveform("C1", points=100)
    assert not any(c.startswith(":WAV:") for c in fake.commands()[n:])


def test_the_depth_change_is_remembered_across_scope_objects_like_one_shot_mcp_calls():
    fake, s, _ = mk()
    s.set_acquisition(memory_depth="2M")
    fake.advance(2)
    other = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)  # a new call, a new Scope
    with pytest.raises(ScopeError, match="was changed"):
        other.fetch_waveform("C1", points=100)


def test_the_refusal_ends_after_five_seconds_and_does_not_apply_to_a_stopped_acquisition_or_stop_first():
    fake, s, _ = mk()
    s.set_acquisition(memory_depth="2M")
    s.stop()
    assert s.fetch_waveform("C1", points=100).count == 100  # stopped: fine at once
    s.run()
    with pytest.raises(ScopeError, match="was changed"):
        s.fetch_waveform("C1", points=100)
    assert s.fetch_waveform("C1", points=100, stop_first=True).count == 100  # stop_first: fine
    s.run()
    fake.advance(liveness_after := 5.1)
    assert s.fetch_waveform("C1", points=100).count == 100


@pytest.mark.parametrize("op", ["reset", "recall_factory_default"])
def test_a_reset_or_factory_default_counts_as_a_depth_change(op):
    fake, s, _ = mk()
    getattr(s, op)(confirm=True)
    with pytest.raises(ScopeError, match="was changed"):
        s.fetch_waveform("C1", points=100)


def test_the_dead_state_survives_a_factory_default_in_the_fake_as_it_did_on_the_unit():
    fake, s, _ = mk(dead=True)
    s.recall_factory_default(confirm=True)
    fake.advance(10)
    assert fake.acq_dead and s.acquisition_liveness()["acquiring"] is False


# ------------------------------------------------------------------------------------------ MCP and CLI
@pytest.fixture
def tools(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    fake.advance(100)
    return fake


def call(name, args):
    return json.loads(asyncio.run(srv.mcp.call_tool(name, args)).content[0].text)


def test_the_mcp_tools_show_it_and_expose_the_flag(tools):
    tools.acq_dead = True
    assert call("sds_status", {})["acquiring"] is False
    assert call("sds_status", {"check_acquisition": False})["acquiring"] == "unknown"
    assert call("sds_measure", {"enable": True, "items": ["PKPK"]})["acquiring"] is False
    assert call("sds_measure", {"enable": True, "items": ["PKPK"], "check_acquisition": False})["acquiring"] == "unknown"
    w = call("sds_waveform", {"points": 50})
    assert w["acquiring"] is False and w["live_data"] is False and any("NOT ACQUIRING" in x for x in w["warnings"])
    assert "acquiring" not in call("sds_health_check", {})


def test_the_cli_has_the_flag():
    from siglent_sds2354xhd.cli import _build_parser

    assert _build_parser().parse_args(["status", "--no-acquisition-check"]).no_acquisition_check
    assert _build_parser().parse_args(["waveform", "C1", "--no-acquisition-check"]).no_acquisition_check
    assert not _build_parser().parse_args(["status"]).no_acquisition_check


# ------------------------------------------------------------------------------------------ round 18b
@pytest.mark.parametrize("make", [
    lambda s: s.write(":ACQ:MDEP 2M"),  # what sds_raw_write does
    lambda s: s.write(":ACQ:MMAN FMDepth"),
    lambda s: s.set_channel(2, enabled=True),  # the depth set depends on the channels that are on
    lambda s: s.set_channel(2, enabled=True) or s.set_channel(2, enabled=False),
])
def test_every_route_to_a_depth_or_channel_set_change_arms_the_refusal(make):
    fake, s, _ = mk()
    make(s)
    other = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)  # another call
    with pytest.raises(ScopeError, match="was changed .* ago"):
        other.fetch_waveform("C1", points=100)


def test_a_query_or_an_unrelated_write_does_not_arm_it():
    fake, s, _ = mk()
    s.query(":ACQ:MDEP?")
    s.write(":TIM:SCAL 1e-6")
    s.set_channel(1, scale=0.5)
    assert s._depth_change_age() is None
    fake.advance(10)
    assert s.fetch_waveform("C1", points=100).count == 100


@pytest.mark.parametrize("head,expected", [
    (":ACQ:MDEP 20M", True), (":ACQuire:MDEPth 2M", True), (":ACQ:MMAN AUTO", True), (":CHAN3:SWIT ON", True), (":CHANnel1:SWITch OFF", True),
    ("*RST", True), (":RECall:FDEFault", True), (":REC:SET INT,1", True), (":ACQ:MDEP?", False), (":ACQ:SRAT?", False),
    (":TIM:SCAL 1e-3", False), (":CHAN1:SCAL 1", False), (":TRIG:RUN", False), ("*CLS", False)])
def test_which_writes_count_as_a_depth_change(head, expected):
    assert Scope._changes_depth(head) is expected


def test_no_run_is_sent_after_silence_during_a_multi_page_fetch(monkeypatch):
    from siglent_sds2354xhd.errors import NoReply

    fake, s, _ = mk()
    real = Scope._query_bytes

    def silent_data(self, command, timeout):
        if command == ":WAV:DATA?":
            raise NoReply("no reply from the scope (timed out)")
        return real(self, command, timeout)

    monkeypatch.setattr(Scope, "_query_bytes", silent_data)
    with pytest.raises(NoReply):
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert ":TRIG:STOP" in fake.commands()  # it had stopped the acquisition for the fetch ...
    assert ":TRIG:RUN" not in fake.commands()  # ... and does NOT write to the scope after the missed reply


def test_run_is_restored_after_a_plain_error_that_is_not_silence():
    fake, s, _ = mk()
    with pytest.raises(ValueError):
        s.fetch_waveform("C1", points=0)  # refused before anything is stopped
    assert ":TRIG:STOP" not in fake.commands()


def test_normal_mode_is_stopped_for_a_multi_page_fetch_and_run_again():
    fake, s, _ = mk(**{"TRIGger__MODE": "NORMal"})
    s.fetch_waveform("C1", points=100, max_chunk=40)
    assert fake.commands().count(":TRIG:STOP") == 1 and fake.commands().count(":TRIG:RUN") == 1


def test_a_single_trigger_is_never_turned_into_continuous_running():
    fake, s, _ = mk(**{"TRIGger__MODE": "SINGle"})
    fake.trigger_status = "Stop"  # triggered and frozen: nothing to stop
    s.fetch_waveform("C1", points=100, max_chunk=40)
    assert ":TRIG:STOP" not in fake.commands() and ":TRIG:RUN" not in fake.commands()
    fake2, s2, _ = mk(**{"TRIGger__MODE": "SINGle"})
    fake2.stop_after_polls = 100
    fake2.trigger_status = "Ready"  # armed, waiting for a trigger
    with pytest.raises(ScopeError, match="armed and waiting"):
        s2.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    assert ":TRIG:STOP" not in fake2.commands() and ":TRIG:RUN" not in fake2.commands()


def test_history_on_is_a_legitimate_flat_reason():
    fake, s, _ = mk(dead=True)
    fake.generic[(("HISTORY", ""),)] = "ON"
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and "history is on" in out["note"]


def test_the_cache_can_serve_a_true_for_up_to_its_age_after_the_unit_dies_and_is_rechecked_after():
    fake, s, slept = mk()
    assert s.acquisition_liveness()["acquiring"] is True
    fake.acq_dead = True
    fake.advance(10)
    assert s.acquisition_liveness()["cached"] is True  # the documented bound: up to CACHE_S seconds stale
    fake.advance(liveness.CACHE_S)
    assert s.acquisition_liveness()["acquiring"] is False


def test_no_run_is_sent_when_the_error_queue_read_after_a_fetch_write_gets_no_answer(monkeypatch):
    """`_confirm` raises a ScopeError (not a TransportError) when the error-queue read after a write is not answered: that is silence too."""
    from siglent_sds2354xhd.errors import NoReply

    fake, s, _ = mk()
    real = Scope._confirm

    def confirm(self, command):
        if command.startswith(":WAV:POIN"):
            try:
                raise NoReply("no reply from the scope (timed out)")
            except NoReply as e:
                raise ScopeError(f"sent {command!r} but the scope did not answer the error-queue check") from e
        return real(self, command)

    monkeypatch.setattr(Scope, "_confirm", confirm)
    with pytest.raises(ScopeError, match="did not answer the error-queue check"):
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert ":TRIG:STOP" in fake.commands() and ":TRIG:RUN" not in fake.commands()


def test_a_plain_scope_error_after_the_stop_still_gets_the_run_restored(monkeypatch):
    fake, s, _ = mk()
    real = Scope._confirm

    def confirm(self, command):
        if command.startswith(":WAV:POIN"):
            raise ScopeError("some ordinary refusal that is not silence")
        return real(self, command)

    monkeypatch.setattr(Scope, "_confirm", confirm)
    with pytest.raises(ScopeError, match="ordinary refusal"):
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert ":TRIG:STOP" in fake.commands() and fake.commands().count(":TRIG:RUN") == 1 and fake.trigger_status == "Auto"


def test_is_silence_walks_the_cause_chain():
    from siglent_sds2354xhd.errors import NoReply

    try:
        try:
            raise NoReply("x")
        except NoReply as e:
            raise ScopeError("y") from e
    except ScopeError as outer:
        assert Scope._is_silence(outer) is True
    assert Scope._is_silence(ScopeError("plain")) is False
    assert Scope._is_silence(ValueError("v")) is False


# ------------------------------------------------------------------------------------------ round 18d: an interrupt mid-fetch
def interrupt_after(fake, command, exc):
    """The fake takes `command` (it is logged: the scope has it) and then `exc` is raised in the driver, as a Ctrl-C between the USB write
    and the read of the reply would. Returns a list that receives the length of the command log at that moment."""
    real = fake.write
    fired = []

    def write(cmd, timeout=None):
        real(cmd, timeout)
        text = cmd.decode("ascii") if isinstance(cmd, bytes) else cmd
        if text.strip() == command and not fired:
            fired.append(len(fake.log))
            raise exc()

    fake.write = write
    return fired


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("where", [":TRIG:STOP", ":WAV:PRE?", ":WAV:DATA?", ":WAV:STAR 40"])
def test_nothing_is_sent_after_an_interrupt_in_the_middle_of_a_multi_page_fetch(exc, where):
    """A Ctrl-C (or a SystemExit raised by a signal handler) is not an Exception: a command may be half in flight and its reply unread, so
    it is treated like silence. No `:TRIG:RUN`, no pointer restore: nothing at all."""
    fake, s, _ = mk()
    fired = interrupt_after(fake, where, exc)
    with pytest.raises(exc) as info:  # it still reaches the caller
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert fired and ":TRIG:STOP" in fake.commands()[:fired[0]]  # the acquisition had been stopped for the fetch ...
    assert fake.commands()[fired[0]:] == []  # ... and nothing was written to the scope after the interrupt
    assert ":TRIG:RUN" not in fake.commands() and fake.trigger_status == "Stop"
    notes = " ".join(getattr(info.value, "__notes__", []))
    assert "left STOPPED" in notes and "nothing more was sent" in notes  # the person at the keyboard is told what was left behind


def test_an_interrupt_in_a_single_page_fetch_sends_nothing_more_and_does_not_claim_a_stop():
    fake, s, _ = mk()
    fired = interrupt_after(fake, ":WAV:DATA?", KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt) as info:
        s.fetch_waveform("C1", points=100)
    assert fake.commands()[fired[0]:] == [] and ":TRIG:STOP" not in fake.commands() and fake.trigger_status == "Auto"
    notes = " ".join(getattr(info.value, "__notes__", []))
    assert "nothing more was sent" in notes and "STOPPED" not in notes and ":WAV:" in notes


@pytest.mark.parametrize("where", [":WAV:SOUR C1", ":TRIG:RUN"])
def test_an_interrupt_during_the_restore_after_a_fetch_ends_the_restore(where):
    """The fetch itself worked; the Ctrl-C lands in the pointer restore or in the restart. Nothing follows it."""
    fake, s, _ = mk()
    real = fake.write
    seen = []
    fired = []

    def write(cmd, timeout=None):
        real(cmd, timeout)
        seen.append(cmd)
        # the pointer restore is the SECOND `:WAV:SOUR C1` of the fetch (the first selects the source)
        if cmd == where and not fired and (where == ":TRIG:RUN" or seen.count(cmd) == 2):
            fired.append(len(fake.log))
            raise KeyboardInterrupt()

    fake.write = write
    with pytest.raises(KeyboardInterrupt) as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert fired and fake.commands()[fired[0]:] == []
    assert fake.commands().count(":TRIG:RUN") == (1 if where == ":TRIG:RUN" else 0)
    assert "nothing more was sent" in " ".join(getattr(info.value, "__notes__", []))


def test_an_ordinary_exception_that_is_not_silence_still_gets_the_restore_and_the_run(monkeypatch):
    """The other side of the rule: only silence and interrupts suppress the restart."""
    fake, s, _ = mk()
    monkeypatch.setattr(scope_mod, "decode_samples", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("a bug, not the scope")))
    with pytest.raises(RuntimeError):
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert fake.commands().count(":TRIG:RUN") == 1 and fake.trigger_status == "Auto"

"""Acquisition liveness: `acquiring: true | false | "unknown"` from two reads of `:ACQuire:NUMAcq?`.

Observed on the real unit for hours: trigger status Auto (Arm after a stop/run), normal sample rate and points, settings accepted, yet no
trace and a flat counter. The fake models it (`acq_dead`)."""

import asyncio
import json
from contextlib import contextmanager

import pytest

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd import liveness
from siglent_sds2354xhd.scope import Scope


def mk(dead=False, **state):
    fake = FakeScope()
    fake.acq_dead = dead
    for k, v in state.items():
        fake.state[k.replace("__", ":")] = v
    slept = []
    s = Scope(fake, sleep=slept.append, liveness_timeout=0.01)
    return fake, s, slept


def test_a_running_scope_is_acquiring():
    fake, s, slept = mk()
    out = s.acquisition_liveness()
    assert out["acquiring"] is True and out["numacq"][1] != out["numacq"][0] and "moved" in out["note"]
    assert slept == [liveness.MIN_INTERVAL_S]  # 1 us/div: the minimum interval


def test_a_dead_acquisition_with_every_label_normal_is_called_not_acquiring():
    fake, s, slept = mk(dead=True)
    # everything else a status tool used to look at is normal
    assert s.trigger_status() == "Auto" and s.acquisition().sample_rate == 2e9 and s.acquisition().points == 20000
    out = s.acquisition_liveness()
    assert out["acquiring"] is False and out["numacq"] == [0, 0] and out["trigger_status"] == "Auto"
    assert "NOT ACQUIRING" in out["note"] and "still looked normal" in out["note"] and "person at the instrument" in out["note"]


def test_after_stop_and_run_the_dead_unit_shows_arm_and_is_still_not_acquiring():
    fake, s, slept = mk(dead=True)
    s.stop()
    assert s.acquisition_liveness()["acquiring"] == "unknown"  # stopped: nothing to check
    s.run()
    assert fake.trigger_status == "Arm"
    assert s.acquisition_liveness()["acquiring"] is False  # Arm in AUTO with a flat counter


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
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and len(out["numacq"]) == 1 and slept == [] and "stopped" in out["note"]


@pytest.mark.parametrize("setup,why", [
    ({"TRIGger:MODE": "NORMal"}, "trigger mode NORMAL"),
    ({"TRIGger:MODE": "SINGle"}, "trigger mode SINGLE"),
    ({"ACQuire:SEQuence": True}, "sequence mode"),
    ({"TIMebase:SCALe": 0.5}, "slow timebase"),
])
def test_where_a_flat_counter_is_legitimate_the_answer_is_unknown_never_false(setup, why):
    fake, s, slept = mk(dead=True)
    for k, v in setup.items():
        fake.state[k] = v
    out = s.acquisition_liveness()
    assert out["acquiring"] == "unknown" and "cannot tell" in out["note"] and why.split()[0].lower() in out["note"].lower(), out


def test_roll_mode_is_unknown():
    fake, s, slept = mk(dead=True)
    fake.trigger_status = "Roll"
    assert s.acquisition_liveness()["acquiring"] == "unknown"


def test_an_advancing_counter_is_true_in_every_mode():
    fake, s, slept = mk(**{"TRIGger__MODE": "NORMal"})
    assert s.acquisition_liveness()["acquiring"] is True


@pytest.mark.parametrize("tdiv,expected", [(1e-6, 0.3), (1e-3, 0.3), (0.02, 0.5), (0.1, 2.5), (0.15, 3.0)])
def test_the_interval_scales_with_the_timebase_and_is_clamped(tdiv, expected):
    fake, s, slept = mk(**{"TIMebase__SCALe": tdiv})
    s.acquisition_liveness()
    assert slept == [pytest.approx(expected)]


# ------------------------------------------------------------------------------------------ where it is exposed
def test_snapshot_and_health_carry_acquiring_and_a_plain_note():
    fake, s, _ = mk(dead=True)
    snap, h = s.snapshot(), s.health()
    for out in (snap, h):
        assert out["acquiring"] is False and "NOT ACQUIRING" in out["acquiring_note"] and out["acquisition_check"]["numacq"] == [0, 0]
    fake2, s2, _ = mk()
    assert s2.snapshot()["acquiring"] is True and s2.health()["acquiring"] is True


def test_measure_flags_its_values_when_the_scope_is_not_acquiring_and_keeps_the_numbers():
    fake, s, _ = mk(dead=True)
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["acquiring"] is False and out["settled"] is False and out["values"]["PKPK"] is not None
    assert "not acquiring" in out["evidence"] and any("NOT ACQUIRING" in n for n in out["notes"])
    ok = mk()[1].measure("C1", ["PKPK"], enable=True)
    assert ok["acquiring"] is True and ok["settled"] is True
    skipped = mk(dead=True)[1].measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert skipped["acquiring"] == "unknown" and skipped["settled"] is True


def test_fetch_waveform_flags_the_result_when_the_scope_is_not_acquiring():
    fake, s, _ = mk(dead=True)
    wf = s.fetch_waveform("C1", points=100)
    assert wf.count == 100 and any("NOT ACQUIRING" in w for w in wf.warnings)
    assert not any("NOT ACQUIRING" in w for w in mk()[1].fetch_waveform("C1", points=100).warnings)
    # stop_first: stopped on purpose, so nothing to flag (and no counter reads at all)
    f2, s2, _ = mk(dead=True)
    wf2 = s2.fetch_waveform("C1", points=100, stop_first=True)
    assert not any("NOT ACQUIRING" in w for w in wf2.warnings) and ":ACQ:NUMACq?" not in f2.commands()


def test_a_check_that_fails_is_unknown_and_never_breaks_the_call_it_guards(monkeypatch):
    from siglent_sds2354xhd.errors import ScopeError

    fake, s, _ = mk()
    monkeypatch.setattr(Scope, "acquisition_liveness", lambda self: (_ for _ in ()).throw(ScopeError("boom")))
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["acquiring"] == "unknown" and out["values"]["PKPK"] is not None
    assert s.snapshot()["acquiring"] == "unknown"


def test_the_mcp_tools_show_it(monkeypatch):
    fake = FakeScope()
    fake.acq_dead = True

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=lambda s: None, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    call = lambda name, args: json.loads(asyncio.run(srv.mcp.call_tool(name, args)).content[0].text)  # noqa: E731
    assert call("sds_status", {})["acquiring"] is False
    assert call("sds_health_check", {})["acquiring"] is False
    assert call("sds_measure", {"enable": True, "items": ["PKPK"]})["acquiring"] is False


def test_the_dead_state_survives_a_factory_default_in_the_fake_as_it_did_on_the_unit():
    fake, s, _ = mk(dead=True)
    s.recall_factory_default(confirm=True)
    assert fake.acq_dead and s.acquisition_liveness()["acquiring"] is False

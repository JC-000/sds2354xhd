"""Driver fixes from the function check, part A (measured on the unit with the inputs open)."""

import pytest

from fake_scope import FakeScope, patch_descriptor
from siglent_sds2354xhd.errors import ScopeError
from siglent_sds2354xhd.scope import Scope, allowed_depths


def mk(**kw):
    fake = FakeScope(**kw)
    sleeps = []
    s = Scope(fake, sleep=sleeps.append, liveness_timeout=0.01)
    s.sleeps = sleeps
    return fake, s


# ------------------------------------------------------------------------------ B1 measure
def test_measure_returns_error_text_as_invalid_not_as_a_value():
    fake, s = mk()
    orig = fake.respond
    text = "The number of measurements is zero"
    fake.respond = lambda c: (text + "\n").encode() if c.startswith(":MEAS:SIMP:VAL? PKPK") else orig(c)
    out = s.measure("C1", ["PKPK", "MEAN"], enable=True)
    assert out["values"]["PKPK"] is None and out["invalid"] == {"PKPK": text} and out["values"]["MEAN"] is not None
    assert out["settled"] is False and any("error text" in n for n in out["notes"])


def vmk(lag=0.0, jitter=True):
    """A scope with a virtual clock: sleeps advance the fake's time, the measurement lag model runs without waiting."""
    fake = FakeScope()
    fake.measure_lag_s, fake.measure_jitter = lag, jitter
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)
    return fake, s


def test_measure_after_a_change_waits_the_settle_time_and_reports_its_evidence():
    fake, s = vmk(lag=1.0)
    s.set_channel(1, scale=0.5)
    t0 = fake.now()
    out = s.measure("C1", ["PKPK"], enable=True)
    assert fake.now() - t0 >= 1.5  # it waited out the settle time
    assert out["settled"] is True and "readout was updating" in out["evidence"] and out["notes"] == []
    again = s.measure("C1", ["PKPK"], enable=True)  # still within 10 s of the change: it reads twice again
    assert again["settled"] is True and "changed between two reads" in again["evidence"]


def test_a_readout_that_is_still_stale_is_reported_unsettled_and_later_calls_can_settle_it():
    fake, s = vmk(lag=4.0)  # longer than the settle time plus the re-read interval
    s.set_channel(1, scale=0.5)
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and "not evidence of freshness" in out["evidence"]
    assert any("can lag for several seconds" in n for n in out["notes"])
    fake.advance(4.0)
    assert s.measure("C1", ["PKPK"], enable=True)["settled"] is True


def test_measure_with_a_stopped_acquisition_after_a_change_says_it_may_be_stale():
    fake, s = vmk(lag=0.5)
    s.set_channel(1, scale=0.5)
    s.stop()
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and "stopped" in out["evidence"]


def test_no_recent_change_means_a_single_read_and_no_wait():
    fake, s = vmk(lag=3.0)
    t0 = fake.now()
    out = s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)  # (the liveness check waits an interval of its own)
    assert fake.now() == t0 and out["settled"] is True and "no setting change" in out["evidence"]


# ---------------------------------------- B-1: the settle state lives where every session and process can see it
def test_a_fresh_scope_per_call_still_waits_after_a_change_made_by_another():
    fake, a = vmk(lag=1.0)
    a.set_channel(1, scale=0.5)
    b = Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)  # a new session, as every tool call is
    t0 = fake.now()
    out = b.measure("C1", ["PKPK"], enable=True)
    assert fake.now() - t0 >= 1.5 and out["settled"] is True


def test_the_settle_state_is_shared_across_processes(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    tests = Path(__file__).parent
    code = ("from fake_scope import FakeScope\nfrom siglent_sds2354xhd.scope import Scope\n"
            "Scope(FakeScope(), sleep=lambda x: None).set_channel(1, scale=0.5)\n")
    env = {**__import__("os").environ, "PYTHONPATH": f"{tests}:{tests.parent / 'src'}"}  # SDS2354XHD_LOCK is already the test's
    subprocess.run([sys.executable, "-c", code], cwd=tests, env=env, check=True, timeout=60)
    fake, s = mk()
    assert s._recently_changed() is True  # a different process changed the scale moments ago
    assert s.measure("C1", ["PKPK"], enable=True)["evidence"]


def test_through_the_mcp_layer_each_call_gets_a_new_scope_and_still_waits(monkeypatch):
    import asyncio
    from contextlib import contextmanager

    import siglent_sds2354xhd.mcp_server as srv

    fake = FakeScope()
    fake.measure_lag_s, fake.measure_jitter = 1.0, True

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=fake.advance, wallclock=fake.now, liveness_timeout=0.01)  # a NEW Scope per tool call

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    asyncio.run(srv.mcp.call_tool("sds_set_channel", {"channel": 1, "scale": 0.5}))
    t0 = fake.now()
    res = asyncio.run(srv.mcp.call_tool("sds_measure", {"enable": True}))
    out = res.structured_content or __import__("json").loads(res.content[0].text)
    assert fake.now() - t0 >= 1.5 and out["settled"] is True and "readout was updating" in out["evidence"]


# ----------------------------------------------------------------------- B2 acquisition settling
def test_set_acquisition_polls_until_rate_and_points_follow_the_depth():
    fake, s = mk()
    s.set_timebase(scale=1e-3)
    fake.stale_reads = 6  # six rate/point queries answer the old values after a depth change
    st = s.set_acquisition(memory_depth="2M")
    assert st.settled is True and st.sample_rate == 2e8 and st.points == 2_000_000
    assert s.sleeps  # it waited
    assert "settled" not in st.to_dict()


def test_set_acquisition_reports_unsettled_and_fetch_refuses_to_size_pages_from_stale_values():
    fake, s = mk()
    s.set_timebase(scale=1e-3)
    fake.stale_reads = 10 ** 6
    st = s.set_acquisition(memory_depth="2M")
    assert st.settled is False and "do not (yet) agree" in st.notes[0] and st.to_dict()["settled"] is False
    n = len(fake.commands())
    fake.trigger_status = "Stop"  # (a fetch on a RUNNING acquisition right after a depth change is refused for its own reason)
    with pytest.raises(ScopeError, match="do not agree"):
        s.fetch_waveform("C1", points=10)
    assert not any(c.startswith(":WAV:DATA?") for c in fake.commands()[n:])


def test_fetch_after_a_settled_change_uses_the_settled_values():
    fake, s = mk()
    s.set_timebase(scale=1e-3)
    fake.stale_reads = 3
    s.set_acquisition(memory_depth="2M")
    fake.trigger_status = "Stop"
    wf = s.fetch_waveform("C1", points=10)
    assert wf.sample_rate == 2e8 and wf.dt == pytest.approx(5e-9)


# ---------------------------------------------------------------------------------- B3 ERES
def test_eres_above_the_observed_limit_is_reported_as_coerced():
    fake, s = mk()
    st = s.set_acquisition(type="ERES", eres_bits=4.0)
    assert st.type == "ERES,3.0" and st.coerced is True and "coerced" in st.notes[0]
    ok = s.set_acquisition(type="ERES", eres_bits=3.0)
    assert ok.coerced is False and "coerced" not in ok.to_dict()


# ------------------------------------------------------------------------------ B4 timebase
def test_timebase_request_beyond_the_minimum_at_the_minimum_is_coerced_not_an_error():
    fake, s = mk()
    s.set_timebase(scale=1e-9)
    st = s.set_timebase(scale=5e-10)
    assert st.scale == 1e-9 and st.coerced is True and "clipped at the limit" in st.notes[0]


# -------------------------------------------------------------------- B5 fetch after run, stop
def test_fetch_right_after_run_then_stop_explains_the_cleared_record():
    fake, s = mk()
    s.run()
    s.stop()
    fake._preamble = lambda: b"#9000000346" + patch_descriptor(horizontal_interval=float("nan")) + b"\n"
    with pytest.raises(ScopeError, match="restarted the acquisition, which clears the record"):
        s.fetch_waveform("C1", points=10)


# ---------------------------------------------------------------------------------- B6 DVM
def test_dvm_mode_change_waits_for_the_reading_to_settle():
    fake, s = mk()
    s.set_channel(1, enabled=True)
    s.set_dvm(enabled=True)
    s.sleeps.clear()
    out = s.set_dvm(mode="ACRMs")
    assert 2.5 in s.sleeps and out["settled_after_s"] == 2.5  # the reading lags a mode or source change by about 2 s (2026-12-09)
    s.sleeps.clear()
    assert "settled_after_s" not in s.dvm() and 2.5 not in s.sleeps


# -------------------------------------------------------------------------------- B7 counter
def test_counter_one_hertz_means_below_range():
    fake, s = mk()
    s.set_counter(enabled=True)
    fake.state["COUNter:CURRent"] = 1.0
    out = s.counter()
    assert out["below_range"] is True and out["value"] is None and out["raw_value"] == 1.0 and "2.0 Hz" in out["note"]
    fake.state["COUNter:CURRent"] = 1000.0
    assert s.counter()["value"] == 1000.0 and "below_range" not in s.counter()


# --------------------------------------------------------------------------- B8 memory depth
@pytest.mark.parametrize("on,allowed", [((1,), "20k"), ((1, 3), "20M"), ((2, 4), "2M"), ((1, 4), "200k"), ((2, 3), "20k"),
                                        ((1, 2), "10k"), ((3, 4), "1M"), ((1, 2, 3), "100k"), ((1, 2, 3, 4), "10M")])
def test_allowed_depths_follow_the_channel_combination(on, allowed):
    assert allowed in allowed_depths(list(on))


def test_depth_not_available_with_these_channels_is_refused_before_sending():
    fake, s = mk()
    s.set_channel(2, enabled=True)  # C1 + C2: the slow set
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="accepts 10k, 100k, 1M, 10M"):
        s.set_acquisition(memory_depth="2M")
    assert not any(c.startswith(":ACQ:MDEP ") for c in fake.commands()[n:]) and fake.errors == []
    assert s.set_acquisition(memory_depth="1M").memory_depth == "1M"
    s.set_channel(2, enabled=False)
    s.set_channel(3, enabled=True)  # C1 + C3: the fast set
    assert s.set_acquisition(memory_depth="2M").memory_depth == "2M"


# ------------------------------------------------------------------------- B9 informational note
def test_previous_source_that_is_off_is_one_informational_note_not_a_warning():
    fake, s = mk()
    fake.state["WAVeform:SOURce"] = "C2"
    wf = s.fetch_waveform("C1", points=10)
    assert wf.warnings == [] and sum("left at C1" in n for n in wf.notes) == 1
    other = [n for n in wf.notes if "left at C1" not in n]  # the fake is running: the fetch stopped it and ran it again, and says so
    assert len(other) == 1 and "stopped for the read and set running again" in other[0]
    assert wf.metadata()["notes"] == wf.notes

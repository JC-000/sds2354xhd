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


def test_measure_after_a_setting_change_waits_for_two_new_acquisitions():
    fake, s = mk()
    s.set_channel(1, scale=0.5)
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is True and not out["invalid"]
    assert any(0 < x <= 1.5 for x in s.sleeps)  # it waited out the settle time since the change
    assert sum(c.startswith(":ACQ:NUMACq?") for c in fake.commands()) >= 3  # polled for fresh acquisitions
    n = len(fake.commands())
    s.measure("C1", ["PKPK"], enable=True)  # a later call without a change does not poll
    assert not any(c.startswith(":ACQ:NUMACq?") for c in fake.commands()[n:])


def test_measure_with_a_stopped_acquisition_after_a_change_says_it_may_be_stale():
    fake, s = mk()
    s.set_channel(1, scale=0.5)
    s.stop()
    out = s.measure("C1", ["PKPK"], enable=True)
    assert out["settled"] is False and any("stopped" in n for n in out["notes"])


def test_measure_that_repeats_its_value_right_after_a_change_is_flagged():
    fake, s = mk()
    s.measure("C1", ["PKPK"], enable=True)
    s.set_channel(1, scale=0.5)
    out = s.measure("C1", ["PKPK"], enable=True)  # the fake answers the same text again
    assert out["settled"] is False and any("identical to the previous call" in n for n in out["notes"])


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
    with pytest.raises(ScopeError, match="do not agree"):
        s.fetch_waveform("C1", points=10)
    assert not any(c.startswith(":WAV:DATA?") for c in fake.commands()[n:])


def test_fetch_after_a_settled_change_uses_the_settled_values():
    fake, s = mk()
    s.set_timebase(scale=1e-3)
    fake.stale_reads = 3
    s.set_acquisition(memory_depth="2M")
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
    assert 1.5 in s.sleeps and out["settled_after_s"] == 1.5
    s.sleeps.clear()
    assert "settled_after_s" not in s.dvm() and 1.5 not in s.sleeps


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
    assert wf.warnings == [] and len(wf.notes) == 1 and "left at C1" in wf.notes[0]
    assert wf.metadata()["notes"] == wf.notes

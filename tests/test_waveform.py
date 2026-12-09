import math
from array import array

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import BlockError, CommandRejected, InstrumentUnresponsive, ScopeError
from siglent_sds2354xhd.scope import Scope


def mk(**kw):
    fake = FakeScope(**kw)
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def test_fetch_byte_waveform_single_chunk(scope, fake):
    wf = scope.fetch_waveform("C1")
    assert wf.count == 20000 and list(wf.codes) == fake.codes(1, 0, 20000)
    assert wf.width == "BYTE" and wf.source == "C1" and wf.warnings == []
    assert wf.gain == pytest.approx(1.0 / 30) and wf.offset == 0.0  # real descriptor: 7680 / 256
    assert wf.dt == pytest.approx(5e-10, rel=1e-12) and wf.sample_rate == pytest.approx(2e9, rel=1e-12)
    assert wf.t0 == pytest.approx(-1e-6 * 10 / 2)  # delay - timebase * 10 / 2
    v = wf.volts()
    assert v[0] == pytest.approx(wf.codes[0] / 30) and max(v) == pytest.approx(99 / 30)
    t = wf.times()
    assert t[1] - t[0] == pytest.approx(5e-10) and len(t) == 20000


def test_sample_rate_comes_from_acq_srat_not_float32():
    fake, s = mk(points=100)
    from fake_scope import patch_descriptor
    fake.state["ACQuire:SRATe"] = 1e9
    fake._preamble = lambda: b"#9000000346" + patch_descriptor(horizontal_interval=5e-10) + b"\n"
    wf = s.fetch_waveform("C1")
    assert wf.sample_rate == 1e9 and wf.dt == 1e-9  # exact, not the float32 interval
    assert any("disagrees" in w for w in wf.warnings)  # the descriptor still says 2 GSa/s


def test_fetch_chunked_assembly_is_exact():
    fake, s = mk(points=10_500)
    fake.state["CHANnel2:SWITch"] = True
    wf = s.fetch_waveform("C2", max_chunk=4000)
    assert list(wf.codes) == fake.codes(2, 0, 10_500)
    stars = [c.split()[1] for c in fake.commands() if c.startswith(":WAV:STAR ")]
    assert stars[:3] == ["0", "4000", "8000"]  # the first page uses the setup STAR
    assert fake.commands().count(":WAV:DATA?") == 3


def test_fetch_repaginates_when_scope_ignores_page_size():
    fake, s = mk(points=5000, page_cap=1200)
    wf = s.fetch_waveform("C1", max_chunk=3000)
    assert list(wf.codes) == fake.codes(1, 0, 5000)
    assert any("fewer points" in w for w in wf.warnings)
    assert fake.commands().count(":WAV:DATA?") == 5  # 1200 * 4 + 200


def test_fetch_honours_maxp():
    fake, s = mk(points=3000, maxp=1000)
    wf = s.fetch_waveform("C1", max_chunk=10**6)
    assert fake.commands().count(":WAV:DATA?") == 3 and wf.count == 3000


def test_fetch_start_and_points(scope, fake):
    wf = scope.fetch_waveform("C1", start=100, points=50)
    assert list(wf.codes) == fake.codes(1, 100, 50) and wf.start == 100
    assert wf.t0 == pytest.approx(-5e-6 + 100 * 5e-10)
    with pytest.raises(ScopeError, match="nothing to read"):
        scope.fetch_waveform("C1", start=20000)
    with pytest.raises(ValueError):
        scope.fetch_waveform("C1", points=0)
    with pytest.raises(ValueError):
        scope.fetch_waveform("C7")


def test_fetch_word_matches_byte_volts():
    fake = FakeScope(points=2000)
    s = Scope(fake, sleep=lambda x: None, wallclock=fake.now, liveness_timeout=0.01)
    byte = s.fetch_waveform("C1")
    fake.advance(10)  # the first fetch stopped the running acquisition and ran it again: a write, so a "recent change" for 5 s
    word = s.fetch_waveform("C1", width="word")
    assert word.width == "WORD" and word.warnings == [] and word.alignment == "n/a"
    assert word.gain == pytest.approx(1.0 / 7680)
    assert [c >> 8 for c in word.codes] == list(byte.codes)
    # WORD carries the low nibble too: it agrees with BYTE to within one BYTE code
    assert list(word.volts()) == pytest.approx(list(byte.volts()), abs=1 / 30)
    assert all(c & 0xF == 0 for c in word.codes)  # 12-bit values left-aligned in 16 bits (measured)
    assert ":WAV:BYT LSB" in fake.commands()


def test_word_without_byte_order_command_warns_but_reads():
    fake, s = mk(points=100, byte_order_command=False)
    wf = s.fetch_waveform("C1", width="WORD")
    assert wf.count == 100 and any(":WAV:BYT" in w for w in wf.warnings)
    assert fake.errors == []  # the rejection was drained


def test_fetch_forces_interval_one_and_restores_pointers(scope, fake):
    fake.state["CHANnel3:SWITch"] = True
    fake.state["WAVeform:SOURce"] = "C3"
    fake.state["WAVeform:BYTeorder"] = "MSB"
    fake.state["WAVeform:INTerval"] = 7
    fake.state["WAVeform:STARt"] = 5
    wf = scope.fetch_waveform("C1", width="WORD", points=100)
    assert ":WAV:INT 1" in fake.commands() and wf.dt == pytest.approx(5e-10)
    assert fake.state["WAVeform:SOURce"] == "C3" and fake.state["WAVeform:WIDTh"] == "BYTE"
    assert fake.state["WAVeform:STARt"] == 5 and fake.state["WAVeform:POINt"] == 0
    assert fake.state["WAVeform:INTerval"] == 7 and fake.state["WAVeform:BYTeorder"] == "MSB"
    scope.fetch_waveform("C1", points=100, restore=False)
    assert fake.state["WAVeform:INTerval"] == 1 and fake.state["WAVeform:SOURce"] == "C1"


def test_interval_other_than_one_scales_dt():
    fake, s = mk(points=100)
    real = fake._preamble
    from fake_scope import patch_descriptor
    fake._preamble = lambda: b"#9000000346" + patch_descriptor(data_interval=4) + b"\n"
    wf = s.fetch_waveform("C1")
    assert wf.dt == pytest.approx(4 / 2e9) and any("interval 4" in w for w in wf.warnings)
    fake._preamble = real


def test_fetch_scaling_uses_channel_settings(scope, fake):
    scope.set_channel(1, scale=0.2, offset=0.5, probe=10)
    wf = scope.fetch_waveform("C1", points=100)
    assert wf.gain == pytest.approx(0.2 * 10 / 30) and wf.offset == pytest.approx(-0.5 * 10)
    wf2 = scope.fetch_waveform("C1", points=100, width="WORD", adc_bits=12)
    assert wf2.warnings == [] and wf2.alignment == "right"


def test_fetch_time_axis_with_delay(scope, fake):
    scope.set_timebase(scale=1e-3, delay=2e-3)
    wf = scope.fetch_waveform("C1", points=10)
    assert wf.t0 == pytest.approx(2e-3 - 1e-3 * 5)


def test_fetch_stop_first_stops_and_keeps_stopped(scope, fake):
    scope.fetch_waveform("C1", points=10, stop_first=True)
    assert fake.trigger_status == "Stop"


def test_fetch_refuses_early_when_the_record_is_too_long(fake):
    s = Scope(fake, sleep=lambda x: None)
    with pytest.raises(ScopeError, match="more than the limit"):
        s.fetch_waveform("C1", max_points=1000)
    assert ":WAV:DATA?" not in fake.commands() and ":WAV:PRE?" not in fake.commands()
    assert s.fetch_waveform("C1", points=500, max_points=1000).count == 500


def test_fetch_zero_length_chunk_raises(fake):
    s = Scope(fake, sleep=lambda x: None)
    fake._data = lambda: b"#10\n\n"
    with pytest.raises(ScopeError, match="no data"):
        s.fetch_waveform("C1", points=10)
    assert fake.state["WAVeform:SOURce"] == "C1"


def test_fetch_odd_word_chunk_raises(fake):
    s = Scope(fake, sleep=lambda x: None)
    fake._data = lambda: b"#13abc\n\n"
    with pytest.raises(ScopeError, match="whole number"):
        s.fetch_waveform("C1", width="WORD", points=10)


def test_fetch_truncated_block_raises(fake):
    s = Scope(fake, sleep=lambda x: None)
    fake._data = lambda: b"#210abc"
    with pytest.raises(BlockError):
        s.fetch_waveform("C1", points=10)


def test_fetch_large_record_is_exact():
    fake, s = mk(points=1_200_000)
    wf = s.fetch_waveform("C1", max_chunk=500_000)
    assert wf.count == 1_200_000 and wf.codes[-1] == fake.codes(1, 1_199_999, 1)[0]
    assert fake.commands().count(":WAV:DATA?") == 3


def test_rejected_setup_write_surfaces_and_restores(scope, fake):
    fake.state["WAVeform:WIDTh"] = "BYTE"
    orig = fake._entry

    def reject(pattern, kind, writable, command, is_query, args):
        if pattern == "WAVeform:POINt" and not is_query:
            fake.push_error(-224, "Illegal parameter value")
            return None
        return orig(pattern, kind, writable, command, is_query, args)

    fake._entry = reject
    with pytest.raises(CommandRejected):
        scope.fetch_waveform("C1", width="WORD", points=10)
    assert fake.state["WAVeform:WIDTh"] == "BYTE"


def test_wedge_between_pages_reports_unresponsive_and_latches():
    fake, s = mk(points=3000)
    orig = fake._data
    calls = {"n": 0}

    def data():
        calls["n"] += 1
        if calls["n"] == 2:
            fake._wedge("simulated")
            return None
        return orig()

    fake._data = data
    with pytest.raises(InstrumentUnresponsive, match="forced power-off") as ei:
        s.fetch_waveform("C1", max_chunk=1000)
    assert "pointers may have been left changed" in str(ei.value)
    n = len(fake.log)
    with pytest.raises(InstrumentUnresponsive):
        s.query("*IDN?")
    assert len(fake.log) == n  # nothing more is sent once latched


# ------------------------------------------------------------------- stats
def test_stats_match_direct_computation(scope, fake):
    scope.set_channel(1, scale=0.5, offset=0.1)
    wf = scope.fetch_waveform("C1")
    v = list(wf.volts())
    s = wf.stats()
    mean = sum(v) / len(v)
    assert s.count == len(v) and s.min == pytest.approx(min(v)) and s.max == pytest.approx(max(v))
    assert s.mean == pytest.approx(mean)
    assert s.rms == pytest.approx(math.sqrt(sum(x * x for x in v) / len(v)))
    assert s.pk_pk == pytest.approx(max(v) - min(v))


def test_stats_with_negative_gain_and_empty():
    fake, s = mk(points=100)
    wf = s.fetch_waveform("C1")
    wf.gain = -wf.gain
    assert wf.stats().min <= wf.stats().max
    wf.codes = array("b")
    with pytest.raises(ScopeError):
        wf.stats()


def test_preview_is_small_and_bounded(scope):
    wf = scope.fetch_waveform("C1")
    pv = wf.preview(50)
    assert 0 < len(pv) <= 50 and pv[0][0] == pytest.approx(wf.t0)
    assert wf.preview(0) == []


def test_a_channel_that_is_off_is_never_selected_as_the_source_nor_read(fake):
    """Measured on the real unit: selecting an off channel and reading it switched it on
    (halving the sample rate) and answered with a short non-block text. So the check
    comes before `:WAV:SOUR` is ever sent."""
    s = Scope(fake, sleep=lambda x: None)
    for ch in ("C2", "C3", "C4"):
        with pytest.raises(ScopeError, match="is off"):
            s.fetch_waveform(ch)
    assert not any(c.startswith(":WAV:SOUR ") for c in fake.commands())
    assert fake.off_channel_reads == 0 and fake.state["ACQuire:SRATe"] == 2e9
    assert [fake.state[f"CHANnel{n}:SWITch"] for n in (2, 3, 4)] == [False] * 3


def test_the_fake_models_the_off_channel_side_effect():
    fake = FakeScope()
    fake.write(":WAV:SOUR C2")
    fake.write(":WAV:DATA?")
    assert fake.read_message() == b"C2:WF DAT2,#90000000\n"
    assert fake.state["CHANnel2:SWITch"] is True and fake.state["ACQuire:SRATe"] == 1e9


def test_previous_source_that_is_off_is_not_selected_again(fake):
    s = Scope(fake, sleep=lambda x: None)
    fake.state["WAVeform:SOURce"] = "C2"  # left over from earlier; C2 is off
    wf = s.fetch_waveform("C1", points=10)
    assert fake.state["WAVeform:SOURce"] == "C1" and any("is off" in w for w in wf.notes) and not wf.warnings
    assert fake.state["CHANnel2:SWITch"] is False and fake.off_channel_reads == 0

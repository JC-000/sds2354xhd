"""The preamble and sample scaling, anchored on a descriptor captured from the
real instrument (tests/fixtures/wavedesc_c1_byte.bin: CH1, 1 V/div, 0 V offset,
1x probe, DC, full bandwidth, 2 GSa/s, 20 kpts, 1 us/div, :WAV:WIDT BYTE) and on
20000 real BYTE samples of an open input (first 256 kept)."""

import struct

import pytest

from fake_scope import REAL_DESCRIPTOR, patch_descriptor
from siglent_sds2354xhd.errors import BlockError, ScopeError
from siglent_sds2354xhd.wavedesc import DESC_LEN, decode_preamble
from siglent_sds2354xhd.waveform import decode_samples

from pathlib import Path

REAL_BYTES = (Path(__file__).parent / "fixtures" / "wav_c1_byte_head.bin").read_bytes()


def test_real_descriptor_decodes_to_the_known_state():
    p = decode_preamble(REAL_DESCRIPTOR)
    assert len(REAL_DESCRIPTOR) == DESC_LEN
    assert p.descriptor_name == "WAVEDESC" and p.template_name == "WAVEACE" and p.instrument == "Siglent SDS"
    assert p.comm_type == 0 and p.descriptor_length == 346
    assert p.wave_array_bytes == 20000 and p.wave_array_count == 20000
    assert (p.first_point, p.data_interval) == (0, 1)
    assert p.vertical_gain == 1.0 and p.vertical_offset == 0.0 and p.probe_attenuation == 1.0
    assert p.code_per_div == 7680.0 and p.adc_bits == 16  # 16-bit units: 480 * 16
    assert p.horizontal_interval == pytest.approx(5e-10, rel=1e-6)
    assert (p.coupling_code, p.bandwidth_limit_code, p.wave_source, p.timebase_index) == (0, 0, 0, 11)


def test_byte_scaling_is_thirty_codes_per_division():
    p = decode_preamble(REAL_DESCRIPTOR)
    assert p.codes_per_div("BYTE") == 30.0 and p.codes_per_div("WORD") == 7680.0
    gain, offset = p.volts_scaling("BYTE")
    assert gain == pytest.approx(1.0 / 30) and offset == 0.0
    assert 90 * gain == pytest.approx(3.0)  # three divisions at 1 V/div, not 12 mV
    assert p.volts_scaling("WORD")[0] == pytest.approx(1.0 / 7680)
    # the same 3 divisions, as a 16-bit word (top byte = the 8-bit code)
    assert (90 << 8) * p.volts_scaling("WORD")[0] == pytest.approx(3.0)
    assert p.volts_scaling("BYTE", adc_bits=12)[0] == pytest.approx(1.0 / 480)  # override: 7680 / 2**4


def test_scaling_follows_vdiv_probe_and_offset():
    p = decode_preamble(patch_descriptor(vertical_gain=0.2, vertical_offset=0.5, probe_attenuation=10.0))
    gain, offset = p.volts_scaling("BYTE")
    assert gain == pytest.approx(0.2 * 10 / 30) and offset == pytest.approx(-5.0)


def test_real_open_input_samples_are_millivolt_scale_noise():
    codes, _ = decode_samples(REAL_BYTES, "BYTE", 16)
    assert set(codes) <= {-1, 0}
    gain, _ = decode_preamble(REAL_DESCRIPTOR).volts_scaling("BYTE")
    assert max(abs(c) for c in codes) * gain < 0.05  # one code is 33 mV at 1 V/div


@pytest.mark.parametrize("mutate,msg", [
    (lambda b: b[:100], "expected 346"),
    (lambda b: b"XAVEDESC" + b[8:], "WAVEDESC"),
    (lambda b: b[:164] + struct.pack("<f", 0.0) + b[168:], "code_per_div"),
    (lambda b: b[:156] + struct.pack("<f", float("nan")) + b[160:], "not finite"),
    (lambda b: b[:36] + struct.pack("<i", 100) + b[40:], "declares length"),
    (lambda b: b[:172] + struct.pack("<h", 0) + b[174:], "adc_bits"),
    (lambda b: b[:172] + struct.pack("<h", 40) + b[174:], "adc_bits"),
])
def test_preamble_rejects_bad_descriptors(mutate, msg):
    with pytest.raises(BlockError, match=msg):
        decode_preamble(mutate(REAL_DESCRIPTOR))


def test_bad_probe_attenuation_falls_back_to_one():
    p = decode_preamble(patch_descriptor(probe_attenuation=0.0, vertical_gain=2.0))
    assert p.volts_scaling("BYTE")[0] == pytest.approx(2.0 / 30)


# ----------------------------------------------------------------- samples
def test_byte_samples_are_signed():
    codes, _ = decode_samples(bytes([0, 255, 128, 127]), "BYTE", 16)
    assert list(codes) == [0, -1, -128, 127]


def test_word_samples_in_16_bit_units_are_used_as_they_are():
    raw = struct.pack("<4h", 0, 7680, -7680, -32768)
    codes, used = decode_samples(raw, "WORD", 16)
    assert list(codes) == [0, 7680, -7680, -32768] and used == "n/a"


def test_word_samples_narrower_than_16_bits_follow_the_descriptor_not_the_data():
    # right-aligned 12-bit codes that happen to be multiples of 16 stay what they are
    raw = struct.pack("<4h", 32, -16, 48, 0)
    assert list(decode_samples(raw, "WORD", 12)[0]) == [32, -16, 48, 0]
    assert list(decode_samples(struct.pack("<h", 160), "WORD", 12)[0]) == [160]
    assert list(decode_samples(struct.pack("<3H", 0x0FFF, 0x0800, 0x07FF), "WORD", 12)[0]) == [-1, -2048, 2047]
    # an explicit override is honoured
    vals = [5, -7, 2047, -2048]
    left = struct.pack("<4h", *[v << 4 for v in vals])
    codes, used = decode_samples(left, "WORD", 12, "left")
    assert list(codes) == vals and used == "left"


def test_alignment_override_is_not_silently_ignored():
    with pytest.raises(ScopeError, match="alignment only applies"):
        decode_samples(struct.pack("<2h", 1, 2), "WORD", 16, "left")
    with pytest.raises(ScopeError):
        decode_samples(b"\x00\x00", "WORD", 12, "sideways")


def test_word_errors():
    with pytest.raises(ScopeError, match="odd"):
        decode_samples(b"\x00\x00\x00", "WORD", 16)
    with pytest.raises(ScopeError):
        decode_samples(b"\x00", "FLOAT", 16)
    with pytest.raises(ScopeError, match="out of range"):
        decode_samples(b"\x00\x00", "WORD", 0)

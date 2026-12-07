"""The 346-byte WAVEDESC preamble returned by `:WAV:PRE?`.

Layout (little endian) after the `#9000000346` block header. Offsets are from
the Siglent SDS Series Programming Guide, rev EN11D pp.670-672, cross-checked
with the ngscopeclient driver. One real descriptor was captured from the
instrument (CH1, 1 V/div, 0 V offset, 1x probe, DC, full bandwidth, 2 GSa/s,
20 kpts, 1 us/div, `:WAV:WIDT BYTE`); it is the test fixture
`tests/fixtures/wavedesc_c1_byte.bin`. Tags: [capture] = the value in that
capture is consistent with the known state (so the offset is right, though a
value that is 0 or 1.0 cannot prove it); TODO-VERIFY = the guide only.

    0   char[16]  descriptor name "WAVEDESC"                     [capture]
    16  char[16]  template name "WAVEACE"                        [capture]
    32  short     comm_type: 0 = byte, 1 = word                  [capture: 0 for BYTE]; WORD TODO-VERIFY
    34  short     comm_order (guide: 0 LSB / 1 MSB; ignored)     TODO-VERIFY
    36  long      descriptor length (346)                        [capture]
    60  long      wave array 1 length in bytes (20000)           [capture]
    76  char[16]  instrument name "Siglent SDS"                  [capture]
    116 long      wave array count, points (20000)               [capture]
    132 long      first point (= :WAV:STAR)                      [capture: 0]
    136 long      data interval (= :WAV:INT)                     [capture: 1]
    144 long      frames read (sequence mode)                    TODO-VERIFY
    148 long      frames acquired (sequence mode)                TODO-VERIFY
    156 float     vertical gain, V/div, without probe attenuation  [capture: 1.0 at 1 V/div]
    160 float     vertical offset, V, without probe attenuation  TODO-VERIFY (0 in the capture)
    164 float     codes per division, **in 16-bit units**        [capture: 7680.0]
    172 short     ADC bits of those units                        [capture: 16]
    174 short     frame index (sequence mode)                    [capture: -1]
    176 float     horizontal interval = 1 / sample rate (float32) [capture: 5e-10]
    180 double    horizontal offset (trigger delay), s           TODO-VERIFY (0 in the capture)
    324 short     timebase index (guide table 2)                 [capture: 11 = 1 us/div]
    326 short     vertical coupling 0 DC / 1 AC / 2 GND          [capture: 0]
    328 float     probe attenuation                              [capture: 1.0]
    332 short     fixed vertical gain index                      TODO-VERIFY
    334 short     bandwidth limit 0 off / 1 20 MHz / 2 200 MHz   [capture: 0]
    344 short     wave source, 0 = C1 ...                        [capture: 0]

Scaling. The real descriptor says 7680 codes per division at 16 bits: that is
the 12-bit ADC's 480 codes per division left-aligned into 16 bits (480 * 16).
A `BYTE` sample is the top 8 bits of that 16-bit value, so BYTE codes span
-128..127 at `code_per_div / 2**(adc_bits - 8)` = 30 codes per division. WORD
samples are 16-bit values and use `code_per_div` as it stands; BYTE equals the
WORD value >> 8 (all measured on the instrument: the descriptor reads 7680 and
16 bits in both widths; WORD is little endian with the low nibble zero). Voltage, with the probe attenuation
multiplying both terms as the guide's own Python does (EN11D pp.675, 743-744):

    volts = code * (vdiv * probe / codes_per_div) - voffset * probe
"""

from __future__ import annotations

import math
import struct
from dataclasses import asdict, dataclass

from .errors import BlockError

DESC_LEN = 346


@dataclass
class Preamble:
    descriptor_name: str
    template_name: str
    comm_type: int
    comm_order: int
    descriptor_length: int
    wave_array_bytes: int
    instrument: str
    wave_array_count: int
    first_point: int
    data_interval: int
    read_frames: int
    sum_frames: int
    vertical_gain: float
    vertical_offset: float
    code_per_div: float
    adc_bits: int
    frame_index: int
    horizontal_interval: float
    horizontal_offset: float
    timebase_index: int
    coupling_code: int
    probe_attenuation: float
    fixed_gain_index: int
    bandwidth_limit_code: int
    wave_source: int

    def to_dict(self) -> dict:
        return asdict(self)

    def codes_per_div(self, width: str, adc_bits: int | None = None) -> float:
        """Codes per division for samples of `width` ("BYTE" or "WORD"). The
        descriptor's figure is in `adc_bits`-wide units; BYTE keeps the top 8
        bits of them. `adc_bits` overrides the descriptor's value."""
        bits = self.adc_bits if adc_bits is None else adc_bits
        if width == "BYTE":
            return self.code_per_div / 2 ** max(bits - 8, 0)
        return self.code_per_div

    def volts_scaling(self, width: str = "BYTE", adc_bits: int | None = None) -> tuple[float, float]:
        """(gain, offset) so that volts = code * gain + offset."""
        probe = self.probe_attenuation
        if not math.isfinite(probe) or probe <= 0:
            probe = 1.0
        cpd = self.codes_per_div(width, adc_bits)
        return (self.vertical_gain * probe / cpd, 0.0 - self.vertical_offset * probe)


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii", errors="replace")


def decode_preamble(buf: bytes) -> Preamble:
    """Decode the 346-byte descriptor. Raises BlockError if it is not one, or
    if the scaling fields are unusable (which would divide by zero later)."""
    if len(buf) < DESC_LEN:
        raise BlockError(f"preamble is {len(buf)} bytes, expected {DESC_LEN}")
    if not buf.startswith(b"WAVEDESC"):
        raise BlockError(f"preamble does not start with WAVEDESC: {buf[:16]!r}")
    u = struct.unpack_from
    p = Preamble(
        descriptor_name=_text(buf[0:16]),
        template_name=_text(buf[16:32]),
        comm_type=u("<h", buf, 32)[0],
        comm_order=u("<h", buf, 34)[0],
        descriptor_length=u("<i", buf, 36)[0],
        wave_array_bytes=u("<i", buf, 60)[0],
        instrument=_text(buf[76:92]),
        wave_array_count=u("<i", buf, 116)[0],
        first_point=u("<i", buf, 132)[0],
        data_interval=u("<i", buf, 136)[0],
        read_frames=u("<i", buf, 144)[0],
        sum_frames=u("<i", buf, 148)[0],
        vertical_gain=u("<f", buf, 156)[0],
        vertical_offset=u("<f", buf, 160)[0],
        code_per_div=u("<f", buf, 164)[0],
        adc_bits=u("<h", buf, 172)[0],
        frame_index=u("<h", buf, 174)[0],
        horizontal_interval=u("<f", buf, 176)[0],
        horizontal_offset=u("<d", buf, 180)[0],
        timebase_index=u("<h", buf, 324)[0],
        coupling_code=u("<h", buf, 326)[0],
        probe_attenuation=u("<f", buf, 328)[0],
        fixed_gain_index=u("<h", buf, 332)[0],
        bandwidth_limit_code=u("<h", buf, 334)[0],
        wave_source=u("<h", buf, 344)[0],
    )
    if p.descriptor_length != DESC_LEN:
        raise BlockError(f"preamble declares length {p.descriptor_length}, expected {DESC_LEN}")
    for name in ("vertical_gain", "vertical_offset", "code_per_div", "horizontal_interval"):
        if not math.isfinite(getattr(p, name)):
            raise BlockError(f"preamble field {name} is not finite")
    if p.code_per_div <= 0:
        raise BlockError(f"preamble code_per_div is {p.code_per_div}; cannot scale samples")
    if not 1 <= p.adc_bits <= 16:
        raise BlockError(f"preamble adc_bits is {p.adc_bits}; cannot scale samples")
    return p

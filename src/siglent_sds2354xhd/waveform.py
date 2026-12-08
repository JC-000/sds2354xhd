"""Waveform sample decoding, scaling and summary statistics (stdlib only).

numpy is deliberately not a dependency: the reference project has none, the
conversions here are linear, and the statistics are computed on the integer
codes with C-level builtins (`sum`, `min`, `max`, `map`) and scaled
analytically, so a 10 Mpt record costs a second or two, not minutes.
"""

from __future__ import annotations

import math
import operator
import sys
from array import array
from typing import Any
from dataclasses import dataclass, field

from .errors import ScopeError
from .wavedesc import Preamble

ALIGNMENTS = ("descriptor", "right", "left")


def decode_samples(payload: bytes, width: str, adc_bits: int,
                   alignment: str = "descriptor") -> tuple[array, str]:
    """Raw `:WAV:DATA?` payload -> signed sample codes.

    BYTE: signed 8-bit (seen on the instrument: an open input gave only -1 and 0).
    WORD (measured on the instrument): little-endian signed 16-bit (`:WAV:BYT?`
    answers LSB) with the 12-bit value left-aligned in the word, low nibble zero.
    The descriptor's `adc_bits` says how wide the codes are: 16 on this unit
    (7680 codes per division, in both widths), and then the words are used as
    they are. Below 16, "descriptor" follows the guide's Python (right aligned,
    sign-extended from `adc_bits`); "left" and "right" force an alignment, and
    only apply when `adc_bits` < 16 (pass `adc_bits` to treat a 16-bit
    descriptor's words as narrower). Nothing is guessed from the data.
    Returns (codes, alignment used).
    """
    if alignment not in ALIGNMENTS:
        raise ScopeError(f"alignment must be one of {ALIGNMENTS}")
    if width == "BYTE":
        codes = array("b")
        codes.frombytes(payload)
        return codes, "n/a"
    if width != "WORD":
        raise ScopeError(f"unknown waveform width {width!r}")
    if len(payload) % 2:
        raise ScopeError(f"WORD data has an odd length ({len(payload)} bytes)")
    words = array("h")
    words.frombytes(payload)
    if sys.byteorder == "big":
        words.byteswap()
    if not 1 <= adc_bits <= 16:
        raise ScopeError(f"adc_bits {adc_bits} is out of range")
    if adc_bits == 16:
        if alignment != "descriptor":
            raise ScopeError("alignment only applies when adc_bits < 16 (the descriptor says 16-bit units)")
        return words, "n/a"
    used = "right" if alignment == "descriptor" else alignment
    if used == "left":
        shift = 16 - adc_bits
        return array("h", [w >> shift for w in words]), "left"
    full, half, low = 1 << adc_bits, 1 << (adc_bits - 1), (1 << adc_bits) - 1
    return array("h", [(w & low) - full if (w & low) >= half else (w & low) for w in words]), "right"


@dataclass
class Stats:
    count: int
    min: float
    max: float
    mean: float
    rms: float
    pk_pk: float

    def to_dict(self) -> dict:
        return {"count": self.count, "min": self.min, "max": self.max, "mean": self.mean,
                "rms": self.rms, "pk_pk": self.pk_pk}


@dataclass
class Waveform:
    """Samples of one channel with everything needed to scale them.

    volts = code * gain + offset  (see wavedesc.py for the formula and its source)
    time  = t0 + i * dt           (t0 includes the trigger delay, see Scope.fetch_waveform)
    """

    source: str
    width: str
    codes: array
    gain: float
    offset: float
    t0: float
    dt: float
    start: int
    preamble: Preamble
    alignment: str = "n/a"
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # informational, not problems
    sample_rate_hz: float | None = None  # from :ACQ:SRAT? when known; else 1 / dt
    acquiring: Any = "unknown"  # true / false / "unknown": was the scope acquiring when this was read (see liveness.py)
    live_data: bool | None = None  # False: the record may be old (the scope was running but not acquiring); True: acquiring; None: not known

    @property
    def count(self) -> int:
        return len(self.codes)

    @property
    def sample_rate(self) -> float:
        """Samples per second (from `:ACQ:SRAT?` and the data interval)."""
        if self.sample_rate_hz is not None:
            return self.sample_rate_hz
        return 1.0 / self.dt if self.dt > 0 else float("nan")

    def volts(self) -> array:
        g, o = self.gain, self.offset
        return array("d", [c * g + o for c in self.codes])

    def times(self) -> array:
        t0, dt = self.t0, self.dt
        return array("d", [t0 + i * dt for i in range(len(self.codes))])

    def stats(self) -> Stats:
        n = len(self.codes)
        if n == 0:
            raise ScopeError("the waveform is empty")
        lo, hi = min(self.codes), max(self.codes)
        s1 = sum(self.codes)
        s2 = sum(map(operator.mul, self.codes, self.codes))
        g, o = self.gain, self.offset
        mean_c, mean_c2 = s1 / n, s2 / n
        mean = g * mean_c + o
        ms = g * g * mean_c2 + 2 * g * o * mean_c + o * o
        vmin, vmax = sorted((lo * g + o, hi * g + o))
        return Stats(n, vmin, vmax, mean, math.sqrt(max(ms, 0.0)), vmax - vmin)

    def preview(self, points: int) -> list[list[float]]:
        """At most `points` [time, volts] pairs, thinned by a fixed stride (the
        last sample is always included). For a glance, not for analysis."""
        n = len(self.codes)
        if points <= 0 or n == 0:
            return []
        stride = max(1, math.ceil(n / points))
        idx = list(range(0, n, stride))
        if idx[-1] != n - 1 and len(idx) < points:
            idx.append(n - 1)
        return [[self.t0 + i * self.dt, self.codes[i] * self.gain + self.offset] for i in idx]

    def metadata(self) -> dict:
        s = self.stats()
        return {
            "source": self.source,
            "width": self.width,
            "alignment": self.alignment,
            "start_index": self.start,
            "points": self.count,
            "sample_rate_hz": self.sample_rate,
            "dt_s": self.dt,
            "t0_s": self.t0,
            "volts_per_code": self.gain,
            "volts_offset": self.offset,
            "scaling": "volts = code * volts_per_code + volts_offset; time = t0_s + index * dt_s",
            "stats": s.to_dict(),
            "preamble": self.preamble.to_dict(),
            "acquiring": self.acquiring,
            "live_data": self.live_data,
            "warnings": list(self.warnings),
            "notes": list(self.notes),
        }

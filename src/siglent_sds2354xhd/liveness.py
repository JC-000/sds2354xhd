"""Is the scope actually acquiring? (`acquiring: true | false | "unknown"`)

Observed on this unit: for hours `:TRIG:STAT?` read `Auto` (and `Arm` after a stop/run), the sample rate and point count looked normal, the
channel and trigger settings were all accepted, yet nothing was acquired: no trace on the screen, and `:ACQuire:NUMAcq?` flat (0 after a
run). Every status the driver used to look at was normal in that state. The acquisition counter is the one reading that showed it, so this
compares two reads of it a short interval apart. Cause unknown.

A flat counter only means "not acquiring" where the scope should certainly be acquiring: running (not stopped, not rolling) in AUTO trigger
mode, not in sequence mode, at a timebase fast enough for several acquisitions per interval. Where a flat counter is legitimate (stopped;
NORMal or SINGle with no trigger event; sequence; roll mode; a slow timebase) the answer is "unknown", never "false". An advancing counter is
"true" in every mode. The figures below (interval, slow-timebase threshold) are proposals, not measurements: this unit's counter was read
live only in the dead state (flat) and, by another client, climbing fast while it was alive.
"""

from __future__ import annotations

from typing import Any

from .errors import NoReply, ScopeError
from .scpi import parse_float

SLOW_TDIV_S = 0.2  # at or above this (200 ms/div) a flat counter proves nothing
MIN_INTERVAL_S = 0.3
MAX_INTERVAL_S = 3.0


def interval_for(tdiv: float) -> float:
    """Seconds between the two counter reads: a couple of screen widths of the timebase (25 x the per-division time), clamped."""
    return min(max(25.0 * tdiv, MIN_INTERVAL_S), MAX_INTERVAL_S)


class LivenessMixin:
    """Mixed into `Scope`; needs `query`, `_b`, `_f`, `sleep`."""

    def _numacq(self) -> int:
        return int(parse_float(self.query(":ACQ:NUMACq?")))

    def acquisition_liveness(self) -> dict[str, Any]:
        """Two reads of `:ACQ:NUMACq?` an interval apart (none when stopped). `acquiring` is True if the counter advanced (or was reset),
        False only if it stayed flat in a state where it must advance (AUTO, running, no sequence, a timebase below 200 ms/div), else
        "unknown"."""
        status = self.query(":TRIG:STAT?").strip()
        mode = self.query(":TRIG:MODE?").strip().upper()
        tdiv = self._f(":TIM:SCAL?")
        seq = self._b(":ACQ:SEQ?")
        first = self._numacq()
        out: dict[str, Any] = {"trigger_status": status, "trigger_mode": mode, "timebase_s_per_div": tdiv, "sequence": seq, "numacq": [first]}
        s = status.upper()
        if s in ("STOP", "FSTOP"):
            out.update(acquiring="unknown", note="the acquisition is stopped, so a flat counter is expected: nothing to check")
            return out
        interval = interval_for(tdiv)
        self.sleep(interval)
        second = self._numacq()
        out["numacq"] = [first, second]
        out["interval_s"] = interval
        if second != first:
            out.update(acquiring=True, note=f"the acquisition counter moved ({first} to {second} in {interval:g} s)")
            return out
        reasons = []
        if mode != "AUTO":
            reasons.append(f"trigger mode {mode}: with no trigger event no acquisition completes")
        if s == "ROLL":
            reasons.append("roll mode")
        if seq:
            reasons.append("sequence mode")
        if tdiv >= SLOW_TDIV_S:
            reasons.append(f"a slow timebase ({tdiv:g} s/div)")
        if reasons:
            out.update(acquiring="unknown", note=f"the acquisition counter did not move in {interval:g} s, which is legitimate here ("
                       + "; ".join(reasons) + "): cannot tell")
            return out
        out.update(acquiring=False, note=(
            f"NOT ACQUIRING: the acquisition counter stayed at {first} for {interval:g} s although the scope is running in AUTO at "
            f"{tdiv:g} s/div (trigger status {status}). Waveforms, measurements and the screen are stale or empty. In this state the "
            "trigger status, sample rate and point count still looked normal (observed), so only this check shows it. The cause is "
            "unknown: the person at the instrument should look at the screen."))
        return out

    def _liveness_or_unknown(self) -> dict[str, Any]:
        """`acquisition_liveness`, but a failed check is "unknown" with the reason (a check must never break the call it guards)."""
        try:
            return self.acquisition_liveness()
        except (ScopeError, NoReply) as e:
            return {"acquiring": "unknown", "note": f"the acquisition check could not be made: {e}"}

"""Is the scope actually acquiring? (`acquiring: true | false | "unknown"`)

Observed on this unit: for hours `:TRIG:STAT?` read `Auto` (and `Arm` after a stop/run), the sample rate and point count looked normal, the
channel and trigger settings were all accepted, yet nothing was acquired: no trace on the screen, and `:ACQuire:NUMAcq?` flat at 0 after a
run. Every status the driver used to look at was normal in that state. The acquisition counter is the one reading that showed it.
Cause unknown.

WHAT THE COUNTER IS NOT KNOWN TO DO. It read 9644 on a live unit in the mapping scan, and `:HISTory:FRAMe?` later read the same number: the
counter may saturate at the history-frame capacity. A healthy, long-running unit may therefore also read FLAT, at a non-zero value. Observed
since on the healthy unit (live trace, trigger status `Auto`): 9644 on ten reads in a row. That it is a cap, and how it depends on depth and
timebase, is not characterised. So, on today's evidence:
- `true`  only if the counter ROSE between the reads (a fall is a reset: "unknown");
- `false` only if the counter is flat AT ZERO through the whole wait and a longer second wait, while running in AUTO at a fast timebase with
          none of the legitimate-flat conditions below: a live unit climbs away from 0 within moments, which is what was never seen in the dead
          state (it read 0). A flat non-zero value is "unknown" ("it may have reached its cap"), never "dead".
- `"unknown"` everywhere else: stopped, a setting changed moments ago, NORMal or SINGle trigger, roll, sequence, AVERage/ERES/peak
          acquisition, a math function on, a slow timebase (>= 20 ms/div), a counter that went down, a counter that is flat and not zero.
The figures (interval, thresholds, extra wait) are proposals, not measurements. Revise them after the live characterisation of the counter on a
healthy unit (see the plan in the runner).
"""

from __future__ import annotations

import re
from typing import Any

from .errors import NoReply, ScopeError
from .scpi import parse_float
from .state import PROCESS, lock_path

SLOW_TDIV_S = 0.02  # at or above this (20 ms/div) a flat counter proves nothing
MIN_INTERVAL_S = 0.3
MAX_INTERVAL_S = 3.0
CACHE_S = 15.0  # a verdict other than `false` is reused this long, until a setting changes
_CACHE: dict[str, dict[str, Any]] = {}


def interval_for(tdiv: float) -> float:
    """Seconds between the first two counter reads: a couple of screen widths of the timebase (25 x the per-division time), clamped."""
    return min(max(25.0 * tdiv, MIN_INTERVAL_S), MAX_INTERVAL_S)


def extra_wait_for(points: int) -> float:
    """The longer second wait before a counter that is flat at 0 is called dead: the first acquisition after a restart takes longer at
    deep memory (2 s + points / 5e6, at most 8 s)."""
    return min(2.0 + points / 5e6, 8.0)


def depth_points(text: str) -> int:
    """`20M` -> 20_000_000, `200k` -> 200_000, `10k` -> 10_000; 0 if it does not parse."""
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKmM]?)\s*", text or "")
    if not m:
        return 0
    return int(float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6}[m.group(2).lower()])


class LivenessMixin:
    """Mixed into `Scope`; needs `query`, `_b`, `_f`, `sleep`, `_state`, `wallclock`, `_recently_changed`."""

    def _numacq(self) -> int:
        return int(parse_float(self.query(":ACQ:NUMACq?")))

    def _liveness_stamp(self) -> tuple:
        """What the cache is valid against: the last change this process made and the last one recorded in the shared state."""
        status, data = self._state().read()
        return (PROCESS["changed_at"], data.get("changed_at") if status == "ok" else status)

    def acquisition_liveness(self, use_cache: bool = True) -> dict[str, Any]:
        """See the module docstring. The verdict is cached per lock path for `CACHE_S` seconds and until a setting changes, except `false`,
        which is always re-checked."""
        key = lock_path()
        now = self.wallclock()
        hit = _CACHE.get(key)
        if use_cache and hit and 0 <= now - hit["t"] < CACHE_S and hit["stamp"] == self._liveness_stamp():
            return {**hit["result"], "cached": True, "cached_age_s": round(now - hit["t"], 1)}
        out = self._acquisition_liveness()
        if out["acquiring"] is not False and "interval_s" in out:  # only a verdict that cost a wait is worth keeping; a false is re-checked
            _CACHE[key] = {"t": self.wallclock(), "stamp": self._liveness_stamp(), "result": out}
        else:
            _CACHE.pop(key, None)
        return out

    def _acquisition_liveness(self) -> dict[str, Any]:
        status = self.query(":TRIG:STAT?").strip()
        mode = self.query(":TRIG:MODE?").strip().upper()
        tdiv = self._f(":TIM:SCAL?")
        seq = self._b(":ACQ:SEQ?")
        acq_type = self.query(":ACQ:TYPE?").strip().upper()
        acq_mode = self.query(":ACQ:MODE?").strip().upper()
        points = depth_points(self.query(":ACQ:MDEP?"))
        math_on = self._b(":FUNC1?")
        history_on = self._b(":HISTory?")
        first = self._numacq()
        out: dict[str, Any] = {"trigger_status": status, "trigger_mode": mode, "timebase_s_per_div": tdiv, "sequence": seq,
                               "acquisition_type": acq_type, "acquisition_mode": acq_mode, "memory_points": points, "math_f1": math_on,
                               "history": history_on, "numacq": [first]}
        s = status.upper()
        if s in ("STOP", "FSTOP"):
            out.update(acquiring="unknown", note="the acquisition is stopped, so a flat counter is expected: nothing to check")
            return out
        if self._recently_changed():
            out.update(acquiring="unknown", note="a setting was changed moments ago and the counter restarts with it: not checked")
            return out
        interval = interval_for(tdiv)
        self.sleep(interval)
        second = self._numacq()
        out["numacq"] = [first, second]
        out["interval_s"] = interval
        if second > first:
            out.update(acquiring=True, note=f"the acquisition counter rose ({first} to {second} in {interval:g} s)")
            return out
        if second < first:
            out.update(acquiring="unknown", note=f"the counter went DOWN ({first} to {second}): it was reset by a setting change or a "
                                                 "run, so nothing can be concluded")
            return out
        reasons = []
        if mode != "AUTO":
            reasons.append(f"trigger mode {mode}: with no trigger event no acquisition completes")
        if s == "ROLL" or acq_mode == "ROLL":
            reasons.append("roll mode")
        if seq:
            reasons.append("sequence mode")
        if acq_type.startswith(("AVER", "ERES", "PEAK")):
            reasons.append(f"{acq_type.split(',')[0].lower()} acquisition (slow to complete)")
        if math_on:
            reasons.append("a math function is on")
        if history_on:
            reasons.append("history is on")
        if tdiv >= SLOW_TDIV_S:
            reasons.append(f"a slow timebase ({tdiv:g} s/div)")
        if reasons:
            out.update(acquiring="unknown", note=f"the acquisition counter did not move in {interval:g} s, which is legitimate here ("
                       + "; ".join(reasons) + "): cannot tell")
            return out
        if first != 0:
            out.update(acquiring="unknown", note=(
                f"the acquisition counter is flat at {first} ({interval:g} s). That may mean it has reached its cap (it read 9644 on a live "
                "unit once, the same number as the history-frame count), so a flat non-zero counter is not taken as evidence either way; "
                "look at the screen."))
            return out
        extra = extra_wait_for(points)
        self.sleep(extra)
        third = self._numacq()
        out["numacq"] = [first, second, third]
        out["interval_s"] = interval + extra
        if third > 0:
            out.update(acquiring=True, note=f"the counter was still 0 after {interval:g} s but rose to {third} after {interval + extra:g} s "
                                            "(the acquisition was restarting)")
            return out
        out.update(acquiring=False, note=(
            f"NOT ACQUIRING (on current evidence): the acquisition counter stayed at 0 for {interval + extra:g} s although the scope is "
            f"running in AUTO at {tdiv:g} s/div (trigger status {status}), and a live scope's counter climbs from 0 within moments. Waveforms, "
            "measurements and the screen are then stale or empty. In the one case seen, the trigger status, sample rate and point count "
            "still looked normal, so only this check shows it. The cause is unknown: the person at the instrument should look at the screen."))
        return out

    def _liveness_or_unknown(self, use_cache: bool = True) -> dict[str, Any]:
        """`acquisition_liveness`, but a failed check is "unknown" with the reason (a check must never break the call it guards)."""
        try:
            return self.acquisition_liveness(use_cache)
        except (ScopeError, NoReply) as e:
            return {"acquiring": "unknown", "note": f"the acquisition check could not be made: {e}"}

"""The rest of the instrument surface: advanced measurements, cursors, references, mask test, search and
history results, internal storage, clock, self-calibration, wavegen status.

Every setter here is looked up in `status.CMDS` and refused until it has been verified live on this unit
(or `Scope.allow_unverified` is set by a live-test script). Every value, result or mode-specific query is
preceded by a read of the owning feature's on/off (and mode, and source channel) and not sent if it is
not in force. None of these checks prevents a hang: ONE command hangs this unit, `:CURSor:MITem?`, which is never sent
(docs/safety.md). With the feature off the unit answers a stale or empty value (DVM and counter: zeros, or the last reading;
simple and advanced measurement value, statistics, search count and event, history frame, mask counts, decode result, edge fields
under another trigger type: 2026-12-09 15:08 and earlier), or gets no reply and logs an execution error with the unit alive
(history time; cursor value queries with cursors off: they cost a timeout and leave -200 in the queue). So the check keeps the
result honest and saves the timeout, and the tool reports the feature as off instead.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any

from .errors import InstrumentUnresponsive, NotAllowed, NotConfirmed, ScopeError, SdsError
from .groups import coerce_bool, source_name
from .scpi import MEASURE_ITEMS as MEASURE_ITEMS_ADV
from .scpi import canon_reply, choose, fmt_num, onoff, parse_float_or_none, quote
from .status import ADV_READ_TYPES, ADV_SET_TYPES
from .surface import AreasMixin

ADV_LINES = 12
ADV_SAMPLED = (1, 2, 12)  # the only P<n> the matrix queried
ADV_STATS = ("CURRent", "MEAN", "MAXimum", "MINimum", "STDev", "COUNt")
CURSOR_MODES = ("TRACk", "MANual", "MEASure")
CURSOR_AXES = ("X", "Y", "XY")
REFS = ("A", "B", "C", "D")
WAVEGEN_TYPES = ("SINE", "SQUARE", "RAMP", "PULSE", "NOISE", "DC")
WAVEGEN_MAX_VPP = 5.0  # the generator's own idle setting is 3 Vpp with a 6 V maximum; stay well below
WAVEGEN_MAX_HZ = 1e6  # conservative: the sine of a 350 MHz scope's generator is a few MHz at most
_NAME = re.compile(r"[A-Za-z0-9_\-]{1,32}")


_CMODES = {"MANUAL,X": "MANual,X", "MAN,X": "MANual,X", "MANUAL,Y": "MANual,Y", "MAN,Y": "MANual,Y", "MANUAL,XY": "MANual,XY",
           "MAN,XY": "MANual,XY", "TRACK": "TRACk", "TRAC": "TRACk", "MEASURE": "MEASure", "MEAS": "MEASure"}


def _cmode(mode: str) -> str | None:
    """The cursor mode in its canonical spelling when it is one of the five observed on this unit (2026-12-09 15:20), else None."""
    return _CMODES.get(str(mode).upper().replace(" ", ""))


def _is_manual_x(mode: str) -> bool:
    """`MANual,X`, short or long form, any case."""
    return _cmode(mode) == "MANual,X"


def _item(n: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= ADV_LINES:
        raise ValueError(f"measurement item must be 1-{ADV_LINES}")
    return n


def _ref(ref: str) -> str:
    r = str(ref).strip().upper().removeprefix("REF")
    if r not in REFS:
        raise ValueError("reference must be A, B, C or D")
    return r


def parse_sdg(text: str) -> dict[str, Any]:
    """`C1:BSWV WVTP,SINE,FRQ,1000HZ,...` -> {"channel": "C1", "command": "BSWV", "values": {...}}."""
    head, _, body = text.strip().partition(" ")
    ch, _, cmd = head.partition(":")
    items = [p.strip() for p in body.split(",")]
    vals: dict[str, str] = {}
    flags: list[str] = []
    if cmd.upper().startswith("OUTP") and items:  # `OFF,LOAD,HZ,PLRT,NOR`: the state comes first, alone
        flags.append(items.pop(0))
    i = 0
    while i < len(items):
        if i + 1 < len(items) and re.fullmatch(r"[A-Z_]{2,16}", items[i]):
            vals[items[i]] = items[i + 1]
            i += 2
        else:
            flags.append(items[i])
            i += 1
    return {"channel": ch, "command": cmd, "flags": flags, "values": vals, "raw": text.strip()}


class ExtrasMixin(AreasMixin):
    # ------------------------------------------------- advanced measurements
    def advanced_state(self, items: list[int] | None = None) -> dict:
        """Advanced measurement setup. The items' type and sources are read only for items that are on. Only
        items 1, 2 and 12 have ever been queried on this unit (the matrix sampled those), so those are the default;
        pass `items` to read others."""
        out: dict[str, Any] = {"measure_enabled": self._b(":MEAS?"), "mode": self.query(":MEAS:MODE?").strip(),
                               "lines": int(self._f(":MEAS:ADV:LIN?")),
                               "statistics": self._b(":MEAS:ADV:STATistics?"), "items": []}
        unread_src2: list[int] = []
        for n in [_item(i) for i in (items or ADV_SAMPLED)]:
            on = self._b(f":MEAS:ADV:P{n}?")
            item: dict[str, Any] = {"item": n, "enabled": on}
            if on:
                item["type"] = self.query(f":MEAS:ADV:P{n}:TYPE?").strip()
                item["source1"] = self.query(f":MEAS:ADV:P{n}:SOUR1?").strip()
                if n in ADV_SAMPLED:
                    item["source2"] = self.query(f":MEAS:ADV:P{n}:SOUR2?").strip()
                else:
                    item["source2"] = None  # `SOURce2?` was sent live for items 1, 2 and 12 only: not read back for the others
                    unread_src2.append(n)
            out["items"].append(item)
        if unread_src2:
            out["notes"] = [f"source2 not read back for item(s) {', '.join(str(i) for i in unread_src2)}: `:MEASure:ADVanced:P<n>:SOURce2?` was sent on the unit for items 1, 2 and 12 only "
                            "(the 2026-12-10 run read enable, type and source1 of all twelve items, not source2)"]
        return out

    def advanced_config(self, items: list[dict[str, Any]] | None = None, statistics: bool | None = None,
                        reset_statistics: bool = False, settings: dict[str, Any] | None = None) -> dict:
        """Configure advanced measurement items (`{"item": 3, "type": "FREQ", "source1": "C2", "enabled": true}`),
        statistics on/off and reset. Sources must be channels that are on. Verified on this unit (one unit, 2026-12-09) for: item
        numbers 3 and 4, the fifteen types in `status.ADV_SET_TYPES`, source1 C1 and C2, item on/off, statistics on/off and reset, with
        measurement ON and mode ADVanced, the item setters with statistics ON (12:53, 13:37) and OFF (13:57:01); and (2026-12-10, measurement ON,
        mode ADVanced) for items 1, 2 and 5-12: type FREQ, source1 C2 and enable (P1 and P2 OFF and back ON, P5-P12 ON and back OFF); the
        other types on those items were not set (they are allowed as for items 3 and 4). Allowed BY EXTENSION, never sent: source1 C3 and C4. A reset is refused unless statistics are already ON (read just before) and
        no statistics switch is in the same call. The style (`settings`) was set with measurement OFF only and is sent only with it read
        OFF just before. Anything else (other types such as OVSP or ALL, source2, another state) is refused as unverified and nothing is sent."""
        settings = dict(settings or {})
        if "statistics" in settings:  # the same command as the argument: one path, one set of checks
            if statistics is not None:
                raise ValueError("statistics given twice (argument and settings)")
            statistics = settings.pop("statistics")
        self._require_verified("advanced.config") if items else None
        cmds: list[str] = []
        for it in items or []:
            n = _item(it.get("item"))
            if "type" in it:
                ty = str(it["type"]).strip().upper()
                if ty not in MEASURE_ITEMS_ADV:
                    raise ValueError(f"unknown measurement type {it['type']!r}")
                if ty not in ADV_SET_TYPES:
                    self._require_verified("advanced.config.other_types")  # only the fifteen set on 2026-12-09 13:37
                cmds.append(f":MEASure:ADVanced:P{n}:TYPE {ty}")  # the long form of the 2026-12-10 run (the short form worked on 2026-12-09)
            for k, hdr in (("source1", "SOURce1"), ("source2", "SOURce2")):
                if it.get(k) is not None:
                    src = source_name(it[k])
                    if k == "source2":
                        self._require_verified("advanced.config.source2")  # never sent
                    if not self._source_on(src):
                        raise ScopeError(f"channel {src} is off: switch it on before measuring it")
                    cmds.append(f":MEASure:ADVanced:P{n}:{hdr} {src}")
            if "enabled" in it:
                cmds.append(f":MEASure:ADVanced:P{n} {onoff(coerce_bool(it['enabled']))}")
        if statistics is not None or reset_statistics:
            self._require_verified("advanced.statistics")
        if cmds or statistics is not None or reset_statistics:
            # observed only with measurement ON and mode ADVanced
            if not self._b(":MEAS?") or not self.query(":MEAS:MODE?").strip().upper().startswith("ADV"):
                self._require_verified("advanced.other_state")
        if statistics is not None:
            cmds.append(f":MEAS:ADV:STATistics {onoff(coerce_bool(statistics))}")
        if reset_statistics:
            # the reset was sent with statistics already ON for a while: judged on the state read now, and not together with a switch
            if statistics is not None or not self._b(":MEAS:ADV:STATistics?"):
                self._require_verified("advanced.statistics.reset_when_off")
            cmds.append(":MEAS:ADV:STATistics:RESet")
        plan = self._plan("measure.adv", settings) if settings else []
        if plan and self._b(":MEAS?"):
            # the style was set (M2 then M1, 2026-12-09 15:15:15) with measurement OFF only, read just before
            self._require_verified("measure.setup.other_state")
        for c in cmds:
            self.write(c)
        self._gwrite(plan)
        # the items this call touched are read back too: enable, type and source1 of every item were read on 2026-12-10 (P1-P12); `SOURce2?` only for items 1, 2 and 12
        touched = {_item(it.get("item")) for it in items or []}
        return self.advanced_state(sorted(touched | set(ADV_SAMPLED)) if touched else None)

    def advanced_reach(self, direction: str, alone: bool = True) -> dict:
        """Get to the state the advanced item setters need (measurement ON, mode ADVanced), or back to measurement OFF and mode SIMPle. The state
        is read first (`:MEAS?`, `:MEAS:MODE?`) and each step is sent only in a state it was observed in (2026-12-10 09:27:53-54 and 09:28:17,
        2026-12-09 13:37, 13:57, 15:15:16, 15:15:50-51). `enter` accepts OFF+SIMPle (`:MEASure ON`, then `:MEASure:MODE ADVanced`) and ON+SIMPle
        (only `:MEASure:MODE ADVanced`; the second step of the pair was sent from exactly that state); ON+ADVanced is already there (nothing sent).
        `leave` accepts ON+ADVanced (`:MEASure:MODE SIMPle`, then `:MEASure OFF`), ON+SIMPle (only `:MEASure OFF`) and OFF+ADVanced (only
        `:MEASure:MODE SIMPle`, sent in that state at 15:15:16); OFF+SIMPle is already there (nothing sent). Every other state, and an unreadable
        mode, is refused with nothing sent. Each step is read back before the next; a step that does not read back as sent stops the sequence
        there (nothing further is sent) and the error says exactly what was written and what state the unit reads. Nothing else is sent."""
        from .status import cmd_refusal

        if not alone:
            raise NotAllowed("refused, nothing was sent: `reach` goes alone in its call (the sequence was observed without items, statistics, reset or settings)")
        d = str(direction).strip().lower()
        if d not in ("enter", "leave"):
            raise ValueError(f"reach must be 'enter' or 'leave', not {direction!r}")
        mode_adv = (":MEASure:MODE ADVanced", ":MEAS:MODE?", "ADVANCED")
        mode_sim = (":MEASure:MODE SIMPle", ":MEAS:MODE?", "SIMPLE")
        meas_on = (":MEASure ON", ":MEAS?", True)
        meas_off = (":MEASure OFF", ":MEAS?", False)
        if d == "enter":
            table = {(False, "SIMPLE"): [meas_on, mode_adv], (True, "SIMPLE"): [mode_adv], (True, "ADVANCED"): []}
            accepted = "measurement OFF with mode SIMPle (both steps), measurement ON with mode SIMPle (only the mode step), or already ON with ADVanced (nothing sent)"
        else:
            table = {(True, "ADVANCED"): [mode_sim, meas_off], (True, "SIMPLE"): [meas_off], (False, "ADVANCED"): [mode_sim], (False, "SIMPLE"): []}
            accepted = ("measurement ON with mode ADVanced (both steps), ON with SIMPle (only the OFF step), OFF with ADVanced (only the mode step), "
                        "or already OFF with SIMPle (nothing sent)")
        on = self._b(":MEAS?")
        mode = self.query(":MEAS:MODE?").strip()
        steps = table.get((on, mode.upper()))
        if steps is None:
            raise NotAllowed(f"refused, nothing was sent: measurement is {'ON' if on else 'OFF'} and the mode reads {mode!r}; `{d}` is sent only from {accepted}. "
                             + (cmd_refusal("measure.reach.other_state") or ""))
        sent: list[str] = []
        for cmd, read, expect in steps:
            self.write(cmd)
            sent.append(cmd)
            try:
                got = self._b(read) if isinstance(expect, bool) else self.query(read).strip()
                ok = (got == expect) if isinstance(expect, bool) else (got.upper() == expect)
                seen = ("ON" if got else "OFF") if isinstance(got, bool) else repr(got)
            except ValueError as e:  # a reply that does not parse: the write went out, so the error still says so
                ok, seen = False, f"an unparsable reply ({e})"
            if not ok:
                try:
                    now_on = self._b(":MEAS?")
                    now_mode = self.query(":MEAS:MODE?").strip()
                    state = f"the unit now reads measurement {'ON' if now_on else 'OFF'} and mode {now_mode!r}"
                except (ScopeError, ValueError):
                    state = "the state could not be read again"
                raise ScopeError(f"sent {cmd!r} but {read} reads {seen}: stopped, nothing further sent. Written by this call, in order: {', '.join(sent)}. "
                                 f"Started from measurement {'ON' if on else 'OFF'} and mode {mode!r}; {state}")
        out = self.advanced_state() if d == "enter" else {"measure_enabled": False, "mode": "SIMPle"}
        out["reach"] = d
        out["sent"] = sent
        if not sent:
            out["note"] = f"already in the requested state (measurement {'ON' if on else 'OFF'}, mode {mode}): nothing was sent"
        return out

    def _advanced_gate(self, n: int) -> str:
        """Everything that must hold before a value of item n is asked for, equal to the state the query was verified in:
        measurement on (checked by the caller, which reports it as "off" rather than refusing), ADVanced mode, the item on, ONE
        analog source that is on and no second source. Returns the source."""
        if not self.query(":MEAS:MODE?").strip().upper().startswith("ADV"):
            raise NotAllowed("measurement mode is not ADVanced")
        if not self._b(f":MEAS:ADV:P{n}?"):
            raise NotAllowed(f"measurement item P{n} is off: switch it on first")
        mtype = self.query(f":MEAS:ADV:P{n}:TYPE?").strip().upper()
        if mtype not in {t.upper() for t in ADV_READ_TYPES}:
            self._require_verified("query.advanced_value.other_type")  # only the sixteen types observed answering
        src = self.query(f":MEAS:ADV:P{n}:SOUR1?").strip()
        m = re.fullmatch(r"C([1-4])", src.upper())
        if not m:
            raise NotAllowed(f"P{n} measures {src!r}: only a single analog channel source was verified (math, memory and "
                             "reference sources were not)")
        if not self._channel_on(int(m.group(1))):
            raise NotAllowed(f"P{n} measures {src}, which is off")
        src2 = self.query(f":MEAS:ADV:P{n}:SOUR2?").strip()
        if src2 and not re.fullmatch(r"\*+", src2):
            self._require_verified("query.advanced_value.with_source2")  # a two-source item was never queried
        return src

    def advanced_values(self, items: list[int] | None = None, stats: list[str] | None = None) -> dict:
        """Value (and optionally statistics) of advanced items, with the gate: measurement on, ADVanced mode, item on, one analog
        source that is on, no second source, and an item type that was observed answering (PKPK, OVSP, MAX, MIN, AMPL, TOP, BASE,
        MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID, DUTY; one unit, 2026-12-09). All six statistics kinds are allowed on such an item
        while statistics are ON. Other types and items with a second source are refused as unverified. Values were read on items 1-5 (item 5:
        value and all six statistics, 2026-12-10 11:47): items 6-12 are allowed by extension, never queried. With statistics off, only P1 MEAN may be asked, with P1 on and of type PKPK
        (read, not assumed): the unit answered the text `OFF` (reported as `statistics_off`, not as a number). A value or statistic the unit
        answers with `****` (not measurable on the current signal) is returned as null with a note. Statistics are asked for after a
        2 s settle wait (what the live run used)."""
        self._require_verified("query.advanced_value")
        want = [_item(i) for i in (items if items is not None else [])]
        want = want or list(range(1, ADV_LINES + 1))
        stat_types = [choose(s, ADV_STATS, "statistic") for s in (stats or [])]
        if stat_types:
            self._require_verified("query.advanced_statistics")
        out: dict[str, Any] = {"values": {}, "statistics": {}, "skipped": {}}
        stats_on = True
        if stat_types:
            stats_on = self._b(":MEAS:ADV:STATistics?")
            if not stats_on and (set(want) != {1} or set(stat_types) != {"MEAN"} or not (
                    self._b(":MEAS?") and self._b(":MEAS:ADV:P1?")
                    and self.query(":MEAS:ADV:P1:TYPE?").strip().upper() == "PKPK")):
                # only P1 MEAN with P1 on and of type PKPK was asked with statistics off (the type is read, not assumed)
                self._require_verified("query.advanced_statistics.when_off")
        if not self._b(":MEAS?"):
            # `:MEAS:ADV:P1:VAL?` with measurement off answered 0.000000E+00 and the unit stayed alive (one run, 2026-12-08): no hang,
            # but the zero is not a measurement, so it is reported as "off" instead of being passed on as a value.
            for n in want:
                out["skipped"][f"P{n}"] = "measurement is switched off: no value was asked for (the unit would answer a meaningless 0)"
            return out
        for n in want:
            try:
                src = self._advanced_gate(n)
            except NotAllowed as e:
                if items:
                    raise
                out["skipped"][f"P{n}"] = str(e)
                continue
            vreply = self.query(f":MEAS:ADV:P{n}:VAL?")
            out["values"][f"P{n}"] = {"source": src, "value": parse_float_or_none(vreply)}
            if re.fullmatch(r"\*+", vreply.strip()):
                out.setdefault("notes", []).append(
                    f"P{n}: the unit answered {vreply.strip()!r}: not measurable on the current signal (observed once: a flat input "
                    "with type DUTY); the value is null")
            elif out["values"][f"P{n}"]["value"] is None:
                out.setdefault("notes", []).append(f"P{n}: the unit answered {vreply.strip()!r}: not a number; the value is null")
            if stat_types and stats_on:
                self.sleep(2.0)  # measured live: a short wait after statistics ON before the first statistics query
            for st in stat_types:
                reply = self.query(f":MEAS:ADV:P{n}:STAT? {st}")
                if reply.strip().upper() == "OFF":
                    # observed (one unit, 2026-12-09 12:53:45): with statistics off the unit answers the text OFF, no hang
                    out["statistics"].setdefault(f"P{n}", {})[st] = None
                    out["statistics_off"] = True
                    continue
                val = parse_float_or_none(reply)
                out["statistics"].setdefault(f"P{n}", {})[st] = val
                if val is None:
                    why = "not measurable on the current signal" if re.fullmatch(r"\*+", reply.strip()) else "not a number"
                    out.setdefault("notes", []).append(f"P{n} {st}: the unit answered {reply.strip()!r}: {why}; the value is null")
        if out.get("statistics_off"):
            out.setdefault("notes", []).append(
                "statistics are switched off: the unit answered the text OFF (observed once, P1 MEAN, one unit, 2026-12-09); "
                "the statistics values are null. Switch them on with sds_measure_advanced(statistics=true)")
        return out

    # -------------------------------------------------------------- cursors
    def cursor_state(self) -> dict:
        """Cursor on/off and the always-answered style settings; mode and sources only while cursors are on.

        Observed on one unit (2026-12-09 15:20): with cursors on, SOURce1? answers in all five modes (MANual,X / MANual,Y / MANual,XY /
        TRACk / MEASure); SOURce2? answers in TRACk and MEASure and is silent (no reply, -200, the unit alive) in all three MANual axes,
        so it is sent only in TRACk and MEASure."""
        on = self._b(":CURS?")
        out: dict[str, Any] = {"enabled": on, "tag_style": self.query(":CURS:TAGS?").strip(),
                               "x_reference": self.query(":CURS:XREF?").strip(),
                               "y_reference": self.query(":CURS:YREF?").strip()}
        if on:
            out["mode"] = self.query(":CURS:MODE?").strip()
            cm = _cmode(out["mode"])
            out["source2"] = None
            if cm is None:
                out["source1"] = None
                out["notes"] = [f"source1 and source2 are null: nothing more than the mode is read in mode {out['mode']!r} "
                                "(a mode that none of the five observed answers)"]
                return out
            out["source1"] = self.query(":CURS:SOUR1?").strip()
            if cm in ("TRACk", "MEASure"):
                out["source2"] = self.query(":CURS:SOUR2?").strip()
            else:
                out["notes"] = ["source2 is null: `:CURSor:SOURce2?` is not sent in the MANual modes (no reply and -200 in MANual,X, "
                                "MANual,Y and MANual,XY, the unit alive each time, 2026-12-09; it answers in TRACk and MEASure)"]
        return out

    def cursor_config(self, enabled: bool | None = None, mode: str | None = None, axis: str | None = None,
                      source1: str | None = None, source2: str | None = None, x1: float | None = None,
                      x2: float | None = None, y1: float | None = None, y2: float | None = None) -> dict:
        """Cursors on/off, mode and axis, sources and positions, each only in the mode where it was observed (one unit, 2026-12-09):

        - on/off: any state. Mode `MANual` with axis X, Y or XY, `TRACk`, `MEASure` (set with measurement OFF only).
        - source1: in `MANual,XY` and `TRACk`. source2: in `TRACk` only (silent, -200, in every MANual axis; never set in MEASure).
        - X positions: in `MANual,X` and `MANual,XY`; in `TRACk` x1 only. Y positions: in `MANual,XY` only.
        Anything else is refused with nothing sent ("unverified"). The mode the settings are judged on is the one in this call, else
        the one read (cursors must be on); with the switch-on in the same call and no mode given, the mode is read after the switch-on
        and a position the mode does not allow is skipped with a note (as before)."""
        if enabled is not None:
            self._require_verified("cursor.enable")
        has_other = any(v is not None for v in (mode, axis, source1, source2, y1, y2))
        if mode is not None or axis is not None:
            self._require_verified("cursor.config")
        if x1 is not None or x2 is not None:
            self._require_verified("cursor.positions")
        on = self._b(":CURS?")
        will_on = on if enabled is None else bool(coerce_bool(enabled))
        if (has_other or x1 is not None or x2 is not None) and not will_on:
            raise ScopeError("cursors are off: switch them on (enabled=true) before setting mode, sources or positions")
        cmds_x = [(name, fmt_num(v)) for name, v in (("X1", x1), ("X2", x2)) if v is not None]  # validates the numbers
        cmds_y = [(name, fmt_num(v)) for name, v in (("Y1", y1), ("Y2", y2)) if v is not None]
        cmds_s = []
        for k, hdr in ((source1, "SOUR1"), (source2, "SOUR2")):
            if k is not None:
                src = source_name(k)
                if not self._source_on(src):
                    raise ScopeError(f"channel {src} is off: switch it on before putting a cursor on it")
                cmds_s.append((hdr, src))
        want_mode: str | None = None
        if mode is not None:
            m = choose(mode, CURSOR_MODES, "cursor mode")
            if m == "MANual":
                want_mode = f"MANual,{choose(axis or 'X', CURSOR_AXES, 'cursor axis')}"
            else:
                if axis is not None:
                    raise ValueError("axis only applies to manual cursors")
                want_mode = m
            if m == "MEASure" and self._b(":MEAS?"):
                self._require_verified("cursor.mode.measure_with_measurement_on")  # set with measurement OFF only
        elif axis is not None:
            raise ValueError("axis needs mode='MANual'")
        # the mode the settings are judged on, known before anything is sent when it is given or the cursors are already on
        eff = want_mode
        if eff is None and (cmds_s or cmds_y or cmds_x) and on:
            eff = self.query(":CURS:MODE?").strip()
        deferred = eff is None and bool(cmds_s or cmds_y or cmds_x)
        skipped: str | None = None
        skip_note = ("positions NOT set: the cursor mode reads {m!r}; X positions were observed in MANual,X and MANual,XY (x1 only in TRACk), "
                     "every other mode is unverified")
        if not deferred:
            if want_mode is None and eff is not None:  # the mode was only read: a position it does not allow is skipped with a note
                self._cursor_gate(eff, cmds_s, cmds_y, [], sent="")
                allowed = self._cursor_positions_allowed(eff, cmds_x)
                if len(allowed) < len(cmds_x):
                    skipped = skip_note.format(m=eff)
                cmds_x = allowed
            else:
                self._cursor_gate(eff, cmds_s, cmds_y, cmds_x, sent="")
        writes: list[str] = []
        if enabled is not None and will_on != on:
            writes.append(f":CURS {onoff(will_on)}")
        if want_mode is not None:
            writes.append(f":CURS:MODE {want_mode}")
        for c in writes:
            self.write(c)
        if want_mode is not None and (cmds_s or cmds_y or cmds_x):
            # the mode write is not trusted: the mode is read back and the dependent settings are judged on what was read, before any is sent
            mode_back = self.query(":CURS:MODE?").strip()
            late = (" The write(s) " + ", ".join(writes) + f" WERE sent (the cursor mode now reads {mode_back!r}); "
                    "the sources and positions of this call were not sent.")
            try:
                self._cursor_gate(mode_back, cmds_s, cmds_y, cmds_x, sent="")
            except NotAllowed as e:
                raise NotAllowed(f"{e}{late}") from e
        if deferred:
            mode_now = self.query(":CURS:MODE?").strip()  # after the switch-on: `Scope.query` itself reads :CURSor? first
            self._cursor_gate(mode_now, cmds_s, cmds_y, [], sent=" The `:CURS ON` write WAS sent.")
            cmds_x2 = self._cursor_positions_allowed(mode_now, cmds_x)
            if cmds_x and len(cmds_x2) < len(cmds_x):
                skipped = skip_note.format(m=mode_now)
            cmds_x = cmds_x2
        for hdr, src in cmds_s:
            self.write(f":CURS:{hdr} {src}")
        for name, v in cmds_y + cmds_x:
            self.write(f":CURS:{name} {v}")
        out = self.cursor_state()
        if skipped:
            out["positions_set"] = False
            out.setdefault("notes", []).append(skipped)
        if want_mode is not None and want_mode.upper().startswith("MEASURE"):
            out.setdefault("notes", []).append("in MEASure mode X1 and X2 read 0 and XDELta has more digits (observed 2026-12-09 15:20:44)")
        return out

    def _cursor_positions_allowed(self, eff: str, xs: list[tuple[str, str]]) -> list[tuple[str, str]]:
        cm = _cmode(eff)
        if cm in ("MANual,X", "MANual,XY"):
            return list(xs)
        if cm == "TRACk":
            return [x for x in xs if x[0] == "X1"]
        return []

    def _cursor_gate(self, eff: str | None, srcs, ys, xs, sent: str) -> list[tuple[str, str]]:
        """Refuse (nothing sent beyond `sent`) what the mode `eff` was not observed to accept; return the X positions that may go out."""
        cm = _cmode(eff) if eff else None
        what = f" in cursor mode {eff!r}" if eff else ""
        for hdr, _ in srcs:
            if hdr == "SOUR1" and cm not in ("MANual,XY", "TRACk"):
                self._require_verified("cursor.source1.other_mode")
            if hdr == "SOUR2":
                if cm is not None and cm.startswith("MANual"):
                    raise NotAllowed(f"cursor source2{what}: the unit answers no reply and an execution error (-200) and does nothing in the three "
                                     f"MANual modes (observed, 2026-12-09); it works in TRACk only (set){sent}")
                if cm != "TRACk":
                    self._require_verified("cursor.source2.other_mode")
        if ys and cm != "MANual,XY":
            self._require_verified("cursor.y.other_mode")
        if xs and (not self._cursor_positions_allowed(eff or "", xs) or len(self._cursor_positions_allowed(eff or "", xs)) < len(xs)):
            self._require_verified("cursor.positions.other_mode")
        return xs

    def cursor_values(self) -> dict:
        """The cursor values, asked for only while cursors are on and the mode is one of the five that were observed to answer
        (`MANual,X`, `MANual,Y`, `MANual,XY`, `TRACk`, `MEASure`; one unit, 2026-12-09). X1?, X2?, XDELta?, IXDelta? and SOURce1? answered in
        every one. Y1?, Y2? and YDELta? answered `***` in `MANual,X` (not asked here: null with a note) and numbers in the other four (in TRACk
        and MEASure they read the trace value at the cursor, 3.35 V on the one signal observed). SOURce2? answers in TRACk and MEASure only.
        In MEASure mode X1 and X2 read 0 and the delta has more digits. With cursors off every cursor value query gets no reply and -200 (the
        unit stays alive), so none is sent. `:CURSor:MITem?` is never sent (it hung the unit every time, five of five). `Scope.query`
        independently reads `:CURSor?` before EACH cursor value query it sends."""
        self._require_verified("query.cursor_values")
        if not self._b(":CURS?"):
            raise NotAllowed("cursors are off: with cursors off a cursor value query gets no reply and an execution error (-200) "
                             "and costs a timeout (the unit stays alive), so none was sent (switch the cursors on first)")
        mode = self.query(":CURS:MODE?").strip()
        cm = _cmode(mode)
        if cm is None:
            self._require_verified("query.cursor_values.other_modes")  # a mode none of the five observed ones
            raise NotAllowed(f"cursor mode {mode!r} is not one of the five observed modes")
        src = self.query(":CURS:SOUR1?").strip()
        if not self._source_on(src):
            raise NotAllowed(f"cursor source {src!r} is not a channel that is on")
        out: dict[str, Any] = {"mode": mode, "source1": src, "source2": None}
        notes: list[str] = []
        names = [("X1", "x1"), ("X2", "x2"), ("XDEL", "xdel"), ("IXD", "ixdel")]
        if cm != "MANual,X":
            names += [("Y1", "y1"), ("Y2", "y2"), ("YDEL", "ydel")]
        for nm, key in names:
            out[key] = parse_float_or_none(self.query(f":CURS:{nm}?"))
        if cm in ("TRACk", "MEASure"):
            out["source2"] = self.query(":CURS:SOUR2?").strip()
        else:
            notes.append("source2 is null: `:CURSor:SOURce2?` is silent (no reply and -200, the unit alive) in the MANual modes")
        if self.query(":CURS:MODE?").strip() != mode:  # a panel change between the first read and the values: discard them
            raise ScopeError(f"the cursor mode changed from {mode!r} while the values were read (front panel?): the values were "
                             "discarded; read again")
        if cm == "MANual,X":
            out["y1"] = out["y2"] = out["ydel"] = None
            notes.append("y1, y2 and ydel are null: not applicable in X mode (the unit answers `***`; 2026-12-09, one unit)")
        if cm == "MEASure":
            notes.append("in MEASure mode x1 and x2 read 0 and xdel has more digits (observed 2026-12-09 15:20:44)")
        if cm in ("TRACk", "MEASure"):
            notes.append("in this mode y1 and y2 read the trace value at each cursor (observed 2026-12-09 15:20:37 and 15:20:44)")
        out["notes"] = notes
        return out

    # ----------------------------------------------------------- references
    def reference_state(self) -> dict:
        refs = {}
        for r in REFS:
            refs[r] = {"label": self._b(f":REF{r}:LAB?"), "label_text": self.query(f":REF{r}:LAB:TEXT?").strip().strip('"'),
                       "source": self.query(f":REF{r}:DATA:SOUR?").strip(),
                       "scale": self._f(f":REF{r}:DATA:SCAL?"), "position": self._f(f":REF{r}:DATA:POS?")}
        return refs

    def reference_config(self, ref: str, *, scale: float | None = None, position: float | None = None,
                         label: bool | None = None, label_text: str | None = None,
                         save_from: str | None = None) -> dict:
        r = _ref(ref)
        cmds = []
        if scale is not None or position is not None or label is not None or label_text is not None:
            self._require_verified("reference.config")
        if scale is not None:
            cmds.append(f":REF{r}:DATA:SCAL {fmt_num(scale)}")
        if position is not None:
            cmds.append(f":REF{r}:DATA:POS {fmt_num(position)}")
        if label is not None:
            cmds.append(f":REF{r}:LAB {onoff(coerce_bool(label))}")
        if label_text is not None:
            cmds.append(f":REF{r}:LAB:TEXT {quote(label_text)}")
        if save_from is not None:
            self._require_verified("reference.save")
            src = source_name(save_from)
            if not self._source_on(src):
                raise ScopeError(f"channel {src} is off: switch it on before saving it as a reference")
            cmds.append(f":REF{r}:DATA SAVE,{src}")
        for c in cmds:
            self.write(c)
        return self.reference_state()[r]

    # ------------------------------------------------------------ mask test
    def mask_counts(self) -> dict:
        """Pass/fail counts, asked for only while mask test is on and its source channel is on. The unit answered
        `FAIL,<n>,PASS,<n>,TOTAL,<n>` (one unit, 2026-12-09 12:55, mask test ON, with operate OFF and ON): returned as three integers
        in `counts` plus the raw text in `raw`; any other shape is returned raw with a note."""
        self._require_verified("query.mask_counts")
        if not self._b(":MTES?"):
            raise NotAllowed("mask test is switched off: its counters were not queried (with mask test off the unit answers the stale "
                             "counts of the earlier run, which are not a result now)")
        src = self.query(":MTES:SOUR?").strip()
        if not self._source_on(src):
            raise NotAllowed(f"the mask test source {src!r} is not a channel that is on")
        operating = self._b(":MTES:OPER?")
        raw = self.query(":MTES:COUN?").strip()
        m = re.fullmatch(r"FAIL,\s*(\d+),\s*PASS,\s*(\d+),\s*TOTAL,\s*(\d+)", raw, re.IGNORECASE)
        out: dict[str, Any] = {"source": src, "operating": operating, "raw": raw, "counts": None}
        if m:
            out["counts"] = {"fail": int(m.group(1)), "pass": int(m.group(2)), "total": int(m.group(3))}
        else:
            out["notes"] = [f"the count reply {raw!r} is not the `FAIL,n,PASS,n,TOTAL,n` shape that was observed: returned raw, `counts` is null"]
        return out

    def mask_create(self, x_margin: float, y_margin: float) -> dict:
        """Create the mask from the current trace (`:MTESt:MASK:CREate <x>,<y>`, margins 0.08-4.00 divisions)."""
        for v in (x_margin, y_margin):
            if not 0.08 <= float(v) <= 4.0:
                raise ValueError("mask margins are 0.08 to 4.00")
        self._require_verified("mask_test.create")
        if (float(x_margin), float(y_margin)) != (0.5, 0.5):
            self._require_verified("mask_test.create.other_margins")  # exactly 0.50,0.50 was sent (a command with no read-back)
        if not self._b(":MTES?"):
            raise ScopeError("mask test is off: switch it on before creating a mask")
        self.write(f":MTES:MASK:CRE {float(x_margin):.2f},{float(y_margin):.2f}")
        out = self.area_config("mask_test")
        out.setdefault("notes", []).append(
            "the mask was created from the current trace of the mask test source: SENT, NOT verified by read-back (no query shows the mask itself; the unit "
            "answered without error at 15:35:52 and the counts did not change until operate was switched on)")
        return out

    # ---------------------------------------------------- search and history
    def search_results(self, include_event: bool = False) -> dict:
        """Event count (and, with `include_event`, the central event index), asked for only while search is on, with a channel source
        on. The event index was verified in EDGE mode with the acquisition STOPPED (one unit, 2026-12-09 12:54:07); with it running
        the event query is refused as unverified (this method does not stop the acquisition)."""
        self._require_verified("query.search_count")
        if include_event:
            self._require_verified("query.search_event")
        if not self._b(":SEAR?"):
            raise NotAllowed("search is switched off: its results were not queried (with search off the unit answers 0 for the "
                             "count and the event, which says nothing about the signal)")
        mode = canon_reply(self.query(":SEAR:MODE?"), ("EDGE", "SLOPe", "PULSe", "INTerval", "RUNT"))
        if mode != "EDGE":
            self._require_verified("query.search_count.other_modes")  # verified in EDGE mode only
        src = self.query(f":SEAR:{mode}:SOUR?").strip()  # the long spelling: INTerval has no 4-letter form
        if not self._source_on(src):
            raise NotAllowed(f"the search source {src!r} is not a channel that is on")
        out = {"mode": mode, "source": src, "count": int(self._f(":SEAR:COUN?"))}
        if include_event:
            # observed with the acquisition STOPPED only (12:54:07); the tool does not stop it. The status is read right before the
            # event query (after the count), so a Run at the panel in between cannot slip past
            if self.trigger_status().strip().lower() not in ("stop", "fstop"):
                self._require_verified("query.search_event.running")
            out["event"] = int(self._f(":SEAR:EVEN?"))
        return out

    def history_frames(self, frame: int | None = None, timestamp: bool = True) -> dict:
        """Number of the current history frame and its acquisition timestamp; only while history is on, and only with the
        acquisition STOPPED, the state the queries were verified in. The rule of the waveform fetch (`_autostop_state`): Stop or
        FStop is read as it is (no stop, no run); running in AUTO or NORMal with sequence mode off, the driver stops it, confirms
        that by a status read, reads, and sends the run only if the status reads Stop or FStop right before it; any other running
        state and a status the driver does not know are refused before any stop. The stop is written to the leftover record before
        it is sent, and the read is refused if that cannot be done (stop the acquisition yourself first). A stop that did not take:
        no read and no run. Not after silence (a missed reply, a transport error) and not after an interrupt (Ctrl-C): nothing
        is sent then and the acquisition is left stopped (an interrupt carries a note saying so, and this object then refuses commands
        until `sync()`)."""
        self._require_verified("query.history_frame")
        if timestamp:
            self._require_verified("query.history_time")
        if not self._b(":HISTory?"):
            raise NotAllowed("history is switched off: its frame and time were not queried (with history off the unit answers 0 "
                             "for the frame and gives no reply to the time query, with an execution error: nothing usable)")
        if frame is not None:
            if isinstance(frame, bool) or int(frame) < 1:
                raise ValueError("frame must be a positive integer")
            self._require_verified("history.frame")
        status, kind, mode, refusal = self._autostop_state()
        if refusal == "unknown":
            raise ScopeError(
                f"refused, nothing was stopped, read or run: `:TRIG:STAT?` answered {status[:30]!r}, which is not a status the driver "
                "knows, so it cannot be told whether the acquisition is running. Look at the screen; stop it (sds_control stop) and "
                "call again.")
        if refusal == "state":
            raise ScopeError(
                f"refused, nothing was stopped, read or run: the acquisition is running (status {status}, trigger mode {mode}) and "
                "this is not a state the driver can stop and set running again as it was. Stop it first (sds_control stop), or wait "
                "for the single acquisition to complete, then call again.")
        if refusal == "sequence":
            raise ScopeError(
                "refused, nothing was stopped, read or run: sequence mode (`:ACQ:SEQ`) is ON and the acquisition is running, and a "
                "stop and run has not been tried on a running sequence capture. Stop it first (sds_control stop), then call again.")
        was_running = kind == "running"
        from .scope import WaveformStopLost  # here: scope.py imports this module
        out: dict[str, Any] = {}
        stopping = False

        def left_behind() -> list[str]:
            return ["the acquisition may be left STOPPED (it was running and was stopped for the history read: set it running again "
                    "with run; the stop is recorded, and the status of a later session says so)"] if stopping else []

        def run_again() -> str | None:
            """The run after the driver's own stop, sent only if the unit reads stopped right before it. None: sent and confirmed.
            Otherwise why nothing was sent."""
            try:
                self._require_stopped(":TRIG:RUN")
            except WaveformStopLost as lost:
                seen = "running" if lost.kind == "running" else "not a status the driver knows"
                return (f"the unit read {lost.status!r} after the history read ({seen}; restarted during it?): no run was sent, and the "
                        "acquisition is left as the unit has it")
            except InstrumentUnresponsive:
                raise  # not answering at all: an error (the MCP server latches on it), never a warning in a normal result
            except SdsError as e_status:
                return (f"the status could not be read after the history read ({e_status}): no run was sent, and whether the "
                        "acquisition is running is not known")
            self.run()
            return None

        try:
            # TODO-VERIFY: history ON with a running status was never observed (docs/protocol-notes.md), so this stop and run were never
            # sent to the unit
            if was_running:
                # recorded BEFORE the stop goes out (leftover.py). No record, no stop.
                self._record_stop("a history read", mode, "stop the acquisition yourself first (sds_control stop) and call again")
                stopping = True
                self.write(":TRIG:STOP")  # not stop(): that is the explicit stop, which forgets the record
                self._require_stopped("the history queries", after_stop=True, nothing="The history was not read")
            if frame is not None:
                self.write(f":HISTory:FRAMe {int(frame)}")
            out["frame"] = int(self._f(":HISTory:FRAMe?"))
            if frame is not None and out["frame"] != int(frame):
                out["notes"] = [f"asked for frame {int(frame)}, the unit reports frame {out['frame']} (clipped or ignored; "
                                "frames 1, 24 and 48 were verified on a unit that had 48)"]
            if timestamp:
                raw = self.query(":HISTory:TIME?")
                m = re.fullmatch(r"\s*(\d{1,2}):\s*(\d{2}):\s*(\d{2})\.\s*(\d{1,6})\s*", raw)
                if not m:
                    raise ScopeError(f"unexpected :HISTory:TIME? reply {raw!r} (expected HH: MM: SS. uuuuuu)")
                out["time"] = f"{int(m.group(1)):02d}:{m.group(2)}:{m.group(3)}.{m.group(4)}"
                out["time_raw"] = raw.strip()  # as the unit sent it: `HH: MM: SS. uuuuuu`, spaces after the colons and the point
        # The restart is default-deny (no `finally`): `:TRIG:RUN` is sent only below, once the body has completed, and in the handler of
        # an Exception that has been classified as not silence. The stop rule: nothing is sent after silence (a missed reply, a transport
        # error, a ScopeError raised because the error-queue read got no answer) nor after an interrupt (Ctrl-C: a command may be half
        # in flight), which reaches neither place.
        except WaveformStopLost:
            raise  # the stop did not take: the unit does not read stopped, so nothing more is sent
        except Exception as e:
            try:
                if stopping and not self.dead and not self._is_silence(e):
                    try:
                        not_run = run_again()
                        if not_run:
                            e.add_note(f"after this error: {not_run}")
                    except SdsError as e_run:
                        e.add_note(f"after this error the acquisition could not be set running again ({e_run}): it may be left stopped")
                elif stopping:
                    e.add_note(f"no run was sent after this: {left_behind()[0]}")
            except BaseException as e2:
                if self._is_interrupt(e2):
                    self._interrupted(e2, "the restart after a history read", left_behind())
                raise
            raise
        except BaseException as e:
            self._interrupted(e, "a history read", left_behind())
            raise
        if stopping and not self.dead:
            try:
                not_run = run_again()
            except BaseException as e:
                if self._is_interrupt(e):
                    self._interrupted(e, "the restart after a history read", left_behind())
                else:
                    e.add_note(f"the history was read; the restart after it failed: {left_behind()[0]}")
                raise
            if not_run:
                out.setdefault("warnings", []).append(not_run)
                out["acquisition"] = "NOT set running again by this call (it was running when found): see warnings"
            else:
                out["acquisition"] = "running again (it was running when found)"
        return out

    # ------------------------------------------------------------- storage
    def save_setup(self, slot: int, confirm: bool = False) -> dict:
        """Store the current setup in internal slot 1-10 (overwrites that slot)."""
        if isinstance(slot, bool) or slot not in range(1, 11):
            raise ValueError("setup slot must be 1-10")
        if not confirm:
            raise NotConfirmed(f"saving to internal setup slot {slot} overwrites what is stored there: pass confirm=True")
        self._require_verified("storage.save_setup")
        self.write(f":SAVE:SET INT,{slot}")
        return {"saved": f"internal setup {slot}"}

    def recall_setup(self, slot: int, confirm: bool = False) -> dict:
        """Replace the current setup with internal slot 1-10."""
        if isinstance(slot, bool) or slot not in range(1, 11):
            raise ValueError("setup slot must be 1-10")
        if not confirm:
            raise NotConfirmed("recalling a stored setup replaces the current setup: pass confirm=True")
        self._require_verified("storage.recall_setup")
        self.write(f":RECall:SET INT,{slot}", check=True)
        return {"recalled": f"internal setup {slot}"}

    def save_waveform(self, source: str, name: str, fmt: str = "bin", confirm: bool = False) -> dict:
        """Save a channel's waveform to the scope's INTERNAL local storage as `local/<name>.<ext>` (never a
        USB disk or network path). Overwrites a file of the same name, so it needs confirm=True."""
        if not _NAME.fullmatch(name):
            raise ValueError("name: letters, digits, - and _ only (at most 32 characters)")
        f = choose(fmt, ("bin", "csv", "ref"), "format").lower()
        src = source_name(source)
        if not confirm:
            raise NotConfirmed("saving may overwrite a file of the same name in the scope's internal storage: pass confirm=True")
        self._require_verified("storage.save_waveform")
        if not self._source_on(src):
            raise ScopeError(f"channel {src} is off: switch it on before saving it")
        header = {"bin": "BIN", "csv": "CSV", "ref": "REF"}[f]
        path = f"local/{name}.{f}"
        self.write(f":SAVE:{header} {quote(path)},{src}")
        return {"saved": path, "source": src}

    # --------------------------------------------------------- clock, system
    def clock(self) -> dict:
        return {"date": self.query(":SYST:DATE?").strip(), "time": self.query(":SYST:TIME?").strip()}

    def set_clock(self, now: datetime | None = None) -> dict:
        """Set the scope's date and time to the host's local time (or `now`), written as given. The firmware has no
        time-zone command (front panel only)."""
        self._require_verified("system.set_clock")
        before = self.clock()
        now = now or datetime.now()
        self.write(f":SYST:DATE {now:%Y%m%d}")
        self.write(f":SYST:TIME {now:%H%M%S}")
        after = self.clock()
        out: dict[str, Any] = {"before": before, "after": after, "requested": f"{now:%Y%m%d} {now:%H%M%S}"}
        try:
            got = datetime.strptime(after["date"] + after["time"][:6], "%Y%m%d%H%M%S")
            out["difference_s"] = round((got - now).total_seconds())
        except ValueError:
            out["note"] = "the clock read-back is not in YYYYMMDD / HHMMSS form"
        return out

    def clear_sweeps(self) -> dict:
        self._require_verified("display.clear_sweeps")
        self.write(":ACQ:CSW")
        return {"cleared": True}

    # -------------------------------------------------------------- wavegen
    def wavegen_status(self) -> dict:
        """The generator's state through the SDG-style queries this firmware answers. They answered although
        `*OPT?` lists no option: whether the generator can be used is a separate question (see sds_wavegen)."""
        out: dict[str, Any] = {}
        for key, q in (("basic_wave", "C1:BSWV?"), ("output", "C1:OUTP?"), ("arbitrary", "C1:ARWV?"), ("sync", "C1:SYNC?")):
            out[key] = parse_sdg(self.query(q))
        out["output_on"] = out["output"]["flags"][:1] == ["ON"] if out["output"]["flags"] else None
        return out

    def wavegen_config(self, *, waveform: str | None = None, frequency_hz: float | None = None,
                       amplitude_vpp: float | None = None, offset_v: float | None = None,
                       output: bool | None = None, load: str = "HZ", confirm_output_load: bool = False) -> dict:
        """Basic-wave setup and output on/off. Amplitude is limited to WAVEGEN_MAX_VPP and frequency to
        WAVEGEN_MAX_HZ; enabling the output needs `confirm_output_load` (the caller has been told what is
        connected to the generator output and that it tolerates the level and load setting)."""
        parts: list[str] = []
        ld0 = str(load).strip().upper()
        cap = WAVEGEN_MAX_VPP if ld0 != "50" else WAVEGEN_MAX_VPP / 2  # a 50 ohm setting into a high-impedance load doubles the swing
        if waveform is not None:
            parts += ["WVTP", choose(waveform, WAVEGEN_TYPES, "waveform").upper()]
        if frequency_hz is not None:
            if not 0 < float(frequency_hz) <= WAVEGEN_MAX_HZ:
                raise ValueError(f"frequency must be above 0 and at most {WAVEGEN_MAX_HZ:g} Hz")
            parts += ["FRQ", f"{float(frequency_hz):.6g}"]
        if amplitude_vpp is not None:
            if not 0 < float(amplitude_vpp) <= cap:
                raise ValueError(f"amplitude must be above 0 and at most {cap:g} Vpp with load {ld0} "
                                 "(a 50 ohm setting into a high-impedance load doubles the voltage)")
            parts += ["AMP", f"{float(amplitude_vpp):.6g}"]
        if offset_v is not None:
            if abs(float(offset_v)) > cap / 2:
                raise ValueError(f"offset must be within +/-{cap / 2:g} V")
            parts += ["OFST", f"{float(offset_v):.6g}"]
        ld = str(load).strip().upper()
        if ld not in ("HZ", "50"):
            raise ValueError("load is HZ (high impedance) or 50")
        if parts or output is not None:  # any set command, `output=False` included
            self._require_verified("wavegen.config" if parts else "wavegen.output")
        if output:
            self._require_verified("wavegen.output")
            if not confirm_output_load:
                raise NotConfirmed("enabling the generator output needs confirm_output_load=True: confirm what is "
                                   "connected to the output, that it tolerates the amplitude, and the load setting")
        if parts:
            self.write("C1:BSWV " + ",".join(parts))
        if output is not None:
            self.write(f"C1:OUTP {'ON' if output else 'OFF'},LOAD,{ld}")
        return self.wavegen_status()

"""Which setters of the spec-driven tools have been verified on the real unit.

Policy: an MCP tool (or raw write) may send a set command only if it was verified live on this
firmware: accepted, read back, and the health check passed afterwards. Setters implemented from
the guide but not yet verified are refused with "unverified on this firmware"; setters that hung
the instrument are refused with the hang described. Reads are not affected (the matrix shows
them answered, and callers gate them on the owning feature).

One table, here, drives the refusal and the generated docs table (`python -m siglent_sds2354xhd.status`
prints it; tests keep docs/surface-status.md equal to it). To verify a setter: send it live (with
`Scope.allow_unverified = True`, which no tool sets), read it back, check the instrument still
answers, then add it to `VERIFIED` with the date-free note of what was observed.
"""

from __future__ import annotations

from .groups import group
from .specs import SPECS

# group name -> keys verified live (accepted, read back, health check passed)
VERIFIED: dict[str, set[str]] = {
    "trigger.pulse": {"polarity", "limit", "tupper", "level", "coupling", "nreject"},
    "trigger.slope": {"slope", "limit", "tupper", "tlower", "hlevel", "llevel"},
    # live stage 2 (accepted, read back, health ok, original restored); see NOTES for same-value-only writes
    "display": {"axis", "axis_mode", "axis_position", "color", "graticule", "gridstyle", "intensity", "menu", "menu_hide",
                "persistence", "transparence", "type"},
    "acquire": {"amode", "mmanagement"},
    "system": {"buzzer", "ssaver"},
    # live stage 3, steps that completed before the first miss
    "measure": {"astrategy", "rdisplay", "threshold_source", "threshold_type"},
    "mtest": {"source", "type"},
    "search.edge": {"source", "slope", "level"},
    "history": {"interval"},
    "counter": {"level", "mode", "source", "statistics"},
    "dvm": {"mode", "source"},
}

# (group, key) -> what happened
KNOWN_HANG: dict[tuple[str, str], str] = {
    ("trigger.pattern", "input"): (
        "this setter was followed by USB bulk-OUT write timeouts for a long period (it was sent as 20 comma-separated "
        "L/X/H values on a 4-channel unit with no logic probe; the front panel stayed responsive): never sent"),
    ("trigger.delay", "source"): (
        "this is the same list-valued X/L/H setter as :TRIGger:PATTern:INPut, which hung the instrument's USB "
        "writes; it was never sent as a set and is denied by analogy with that setter"),
}

# One-off (non-group) commands. id -> (status, note). `withheld`: never sendable, by any tool, raw path or live-test switch
# (the self-calibration status query). Ids not listed are unverified.
CMDS: dict[str, tuple[str, str]] = {
    "trigger.type": ("verified", "all 22 types accepted and read back"),
    "decode.enable": ("verified", ":DECode ON|OFF and :DECode:BUS1 ON|OFF (BUS 1 ONLY): accepted, read back; NOTE it rewrote the decode thresholds (see decode.uart)"),
    "decode.protocol.other_values": ("unverified", ":DECode:BUS<n>:PROTocol with a protocol other than UART or IIC: never sent"),
    "decode.enable.other_bus": ("unverified", ":DECode:BUS2 ON|OFF: never sent"),
    "decode.list_view": ("unverified", ":DECode:LIST OFF|D1|D2"),
    "math.enable": ("verified", ":FUNCtion1 ON|OFF (F1 ONLY): accepted, read back"),
    "math.enable.other_function": ("unverified", ":FUNCtion2-4 ON|OFF: never sent"),
    "mask_test.enable": ("verified", ":MTESt ON|OFF: accepted, read back"),
    "history.enable": ("unverified", ":HISTory ON|OFF"),
    "digital.enable": ("unverified", ":DIGital ON|OFF"),
    "search.enable": ("verified", ":SEARch ON|OFF: accepted, read back"),
    "advanced.config": ("unverified", ":MEASure:ADVanced:P<n> and its TYPE/SOURce1/SOURce2"),
    "advanced.statistics": ("unverified", ":MEASure:ADVanced:STATistics ON|OFF and :RESet"),
    "cursor.config": ("unverified", ":CURSor ON|OFF, :MODE, :SOURce1/2, :X1.. (tested last)"),
    "reference.config": ("unverified", ":REF<r>:LABel/:DATA:SCALe/:POSition"),
    "reference.save": ("unverified", ":REF<r>:DATA SAVE,<source>"),
    "mask_test.create": ("unverified", ":MTESt:MASK:CREate <x>,<y>"),
    "history.frame": ("unverified", ":HISTory:FRAMe <n>"),
    "storage.save_setup": ("unverified", ":SAVE:SETup INTernal,<n>"),
    "storage.recall_setup": ("unverified", ":RECall:SETup INTernal,<n>"),
    "storage.save_waveform": ("unverified", ":SAVE:BINary/CSV/REFerence to the internal local path"),
    "system.set_clock": ("verified", ":SYSTem:DATE <YYYYMMDD> then :SYSTem:TIME <HHMMSS>: accepted, read back, health ok"),
    "system.self_calibrate": ("verified", ":SYSTem:SELFCal (no argument, a set with no reply), once, every input open: accepted; the scope answered `*IDN?` again before 900 s (exact duration unknown), error queue empty, no setting changed. Only through sds_self_cal_start/finish"),
    "system.remote_state": ("verified", ":SYSTem:REMote? and :SYSTem:TOUCh? answer ON/OFF (REMote read ON while the panel was dead; TOUCh read ON)"),
    "system.remote_release": ("verified", ":SYSTem:REMote OFF, sent once while the lock read ON: accepted, read back OFF, error queue empty, panel and touch came back. Only through sds_release_panel"),
    "system.remote_on": ("withheld", ":SYSTem:REMote ON was never sent (it locks the panel); refused by every tool and raw path"),
    "system.touch_set": ("withheld", ":SYSTem:TOUCh <state> was never sent; refused by every tool and raw path"),
    "system.self_calibrate_status": ("withheld", ":SYSTem:SELFCal? was NEVER sent (the guide blurs the command and query forms; the same header may start a second calibration): refused by every tool and raw path"),
    "display.clear_sweeps": ("unverified", ":DISPlay:CLEar and :ACQuire:CSWeep"),
    "counter.config": ("unverified", ":COUNter extras: totalizer, statistics, level"),
    "dvm.config": ("unverified", ":DVM extras: hold, alarm, autorange"),
    "wavegen.config": ("unverified", "C1:BSWV waveform, frequency, amplitude, offset"),
    "wavegen.output": ("unverified", "C1:OUTP ON|OFF (any state, including OFF); needs confirm_output_load to switch on"),
    # value / result queries: never sent to this unit yet (the matrix did not send them). Refused like setters.
    "query.advanced_value": ("verified", ":MEASure:ADVanced:P<n>:VALue? answered a number in NR3 form (7.708E-04 on an open input) with measurement on, ADVanced mode, item on, source on"),
    "query.advanced_value.other_items": ("unverified", "items other than P1, or all items: never queried"),
    "query.advanced_value.other_type": ("unverified", "an item whose measurement type is not PKPK: never queried"),
    "query.advanced_value.with_source2": ("unverified", "an item with a second source: never queried"),
    "query.advanced_statistics.other_types": ("unverified", "CURRent, MAXimum, MINimum, STDev, COUNt: never sent (only MEAN)"),
    "query.search_count.other_modes": ("unverified", ":SEARch:COUNt? in a mode other than EDGE: never sent"),
    "query.advanced_statistics": ("verified", ":MEASure:ADVanced:P<n>:STATistics? MEAN answered a number with more digits (8.93229E-04); other types not sent"),
    "query.cursor_values": ("verified", "with cursors ON in mode `MANual,X` only (one unit, 2026-12-09): :CURSor:MODE?, SOURce1?, X1?, X2?, XDELta?, IXDelta? each answered once with the unit alive and the error queue empty. Y1?/Y2?/YDELta? answered `***` (not applicable in X mode; the tool returns null). Every cursor value query is preceded by an automatic `:CURSor?` read and not sent unless it answers ON"),
    "query.cursor_values.other_modes": ("unverified", "cursor value queries in any mode other than `MANual,X` (track, measure, Y and XY manual), and :CURSor:SOURce2? in any mode (no reply and -200 in MANual,X, the unit stayed alive): never observed answering, and no tool sends them (in any other mode the state read sends only the mode, and the value read is refused after the mode read). :CURSor:MITem? is not in this list: every send hung the unit (four single sends, three with cursors off and one with cursors ON in MANual,X, plus the 2026-12-07 sequence) and it is never sent by any path, set form included"),
    "query.mask_counts": ("unverified", ":MTESt:COUNt?"),
    "query.search_count": ("verified", ":SEARch:COUNt? answered an integer (0 on an open input) with search on, EDGE mode, source on"),
    "query.search_event": ("unverified", ":SEARch:EVENt?: the guide defines it with the acquisition stopped; a flat trace may have no events (needs a signal)"),
    "query.history_frame": ("verified", ":HISTory:FRAMe? answered an integer with history on and the acquisition stopped"),
    "query.history_time": ("verified", ":HISTory:TIME? answered `HH: MM: SS. uuuuuu` WITH spaces after the colons; the driver strips them"),
    "query.decode_result": ("unverified", ":DECode:BUS<n>:RESult?"),
}

NOTES: dict[tuple[str, str], str] = {
    ("function", "operation"): "NOT verified: `:FUNCtion1:OPERation FFT` was accepted but read back ADD while F1 was off (ignored until the function is on)",
    ("mtest", "source"): "verified with a same-value write only (C1)",
    ("search.edge", "source"): "verified with a same-value write only (C1); written with search off",
    ("search.edge", "level"): "verified with a same-value write only (0 V); written with search off",
    ("search", "mode"): "NOT verified: `:SEARch:MODE SLOPe` was accepted but read back EDGE while search was off (ignored)",
    ("mtest", "idisplay"): "accepted, read back unchanged (ignored while mask test is off): not verified",
    ("history", "interval"): "verified with a same-value write only (1e-06)",
    ("counter", "level"): "verified with a same-value write only (0 V)",
    ("counter", "source"): "verified with a same-value write only (C1)",
    ("dvm", "source"): "verified with a same-value write only (C1)",
    ("dvm", "alarm"): "accepted, read back unchanged (ignored while the DVM is off): not verified",
    ("dvm", "arange"): "accepted, read back unchanged (ignored while the DVM is off): not verified",
    ("dvm", "hold"): "accepted, read back unchanged (ignored while the DVM is off): not verified",
    ("display", "graticule"): "verified with a same-value write only (40)",
    ("display", "intensity"): "verified with a same-value write only (50)",
    ("display", "persistence"): "verified with a same-value write only (OFF)",
    ("display", "transparence"): "verified with a same-value write only (80)",
    ("measure", "threshold_source"): "verified with a same-value write only (C1)",
    ("measure", "gate"): "accepted without error but read back OFF after ON (ignored in the default state): not verified",
    ("mtest", "function_buzzer"): "accepted without error but read back OFF after ON (ignored while mask test is off): not verified",
    ("mtest", "function_cof"): "ON rejected with -200 (Execution error) in the default state (mask test off): nothing changed; not verified",
    ("trigger.pulse", "tupper"): "accepted; the scope ignores it unless the limit mode uses it (read-back shows 2e-09)",
    ("trigger.slope", "tlower"): "accepted; clipped or ignored depending on limit mode and tupper",
}


# Groups whose verification covers only some indices (decode bus 1, math F1): the same setting of bus 2 / F2-F4 was never sent.
VERIFIED_INDEX: dict[str, set[int]] = {"decode.bus": {1}, "decode.uart": {1}, "function": {1}}


def same_value_only(gname: str, key: str) -> bool:
    return NOTES.get((gname, key), "").startswith("verified with a same-value write only")


def setter_status(gname: str, key: str, n: int | None = None) -> str:
    """known-hang | unverified | verified | verified_same_value (the setting was verified only by writing back the value it
    already had: other values are accepted, but the read-back / `applied` flag of the result is the safety net)."""
    if (gname, key) in KNOWN_HANG:
        return "known-hang"
    if key not in VERIFIED.get(gname, ()):
        return "unverified"
    if gname in VERIFIED_INDEX and n is not None and n not in VERIFIED_INDEX[gname]:
        return "unverified"
    return "verified_same_value" if same_value_only(gname, key) else "verified"


def refusal(gname: str, key: str, n: int | None = None) -> str | None:
    """None if the setter may be sent, else why not."""
    st = setter_status(gname, key, n)
    if st in ("verified", "verified_same_value"):
        return None
    if st == "known-hang":
        return f"{gname} {key}: {KNOWN_HANG[(gname, key)]}"
    if key in VERIFIED.get(gname, ()) and gname in VERIFIED_INDEX:
        return (f"{gname} {key}: verified on this unit for index {sorted(VERIFIED_INDEX[gname])} only; index {n} is "
                "unverified on this firmware (never sent): refused until it has been verified live")
    return (f"{gname} {key}: unverified on this firmware (implemented from the programming guide, never sent "
            "to the instrument): refused until it has been verified live")


def cmd_refusal(cid: str) -> str | None:
    """None if the one-off command may be sent, else why not. `withheld` commands are allowed here: their
    callers demand an explicit confirm."""
    st = CMDS.get(cid, ("unverified", ""))[0]
    if st == "verified":
        return None
    if st == "withheld":
        return (f"{cid}: withheld: never sent to this unit and not callable through any tool or raw path (the self-calibration status "
                "query shares its header with the start command and might start a second calibration)")
    return (f"{cid}: unverified on this firmware (implemented from the programming guide, never sent to the "
            "instrument): refused until it has been verified live")


def table() -> str:
    """Markdown table of every writable field and its status."""
    rows = ["| Group | Setting | Status | Note |", "|---|---|---|---|"]
    for name in SPECS:
        g = group(name)
        for f in g.fields:
            if not f.writable:
                continue
            st = setter_status(name, f.key, (sorted(VERIFIED_INDEX[name])[0] if name in VERIFIED_INDEX else None))
            if name in VERIFIED_INDEX and st.startswith("verified"):
                st += f" (index {','.join(map(str, sorted(VERIFIED_INDEX[name])))} only)"
            rows.append(f"| {name} | {f.key} | {st} | {NOTES.get((name, f.key), '')} |")
    rows += ["", "| Command | Status | Note |", "|---|---|---|"]
    for cid, (st, note) in CMDS.items():
        rows.append(f"| {cid} | {st} | {note} |")
    return "\n".join(rows) + "\n"


DOC_HEADER = """# Setter status (generated)

Generated from `src/siglent_sds2354xhd/status.py` (`python -m siglent_sds2354xhd.status > docs/surface-status.md`);
a test keeps it in step. **verified**: sent live on this unit, read back, health check passed. **verified_same_value**: verified only by
writing back the value the setting already had; other values are accepted, but the result's read-back / `applied` flag is the safety net and the
first use of a new value carries a caution. `(index 1 only)`: decode bus 1 / math F1 only. **unverified**:
implemented from the programming guide, refused by every tool and raw path until verified. **known-hang**:
hung the instrument, or is the same setter as one that did (see the note); never sent.

"""


def doc() -> str:
    return DOC_HEADER + table()




# Enum options that mean hardware, inputs or options this unit lacks, or that need the user's confirmation
# (50 ohm). The settings engine refuses them on every tool and the live-test runner never synthesises them.
# Deny by meaning: a test walks every enum in specs.py against this.
import re as _re

BLOCKED_OPTION = _re.compile(
    r"^(D\d+|ZD\d*|ZD0_ZD15|D0_D15|EX5?|EXT\d*|EXTERNAL|LINE|FIFT\w*|50(OHM)?|DIGITAL|HISTOGRAM|"
    r"FLEXRAY|CANFD|IIS|M1553|SENT|MANCHESTER|A429|CUSTOM)$", _re.I)


def blocked_option(opt: object) -> bool:
    """True for an option that implies hardware or an input the unit does not have (digital channels, the
    external trigger input and the AC line, the 50 ohm input, option-gated protocols)."""
    text = str(opt).strip()
    return bool(BLOCKED_OPTION.match(text))

# stage 6 live run (accepted, read back, health ok, original restored); generated from the run records
_STAGE6_VERIFIED: dict[str, set[str]] = {
    'trigger.can': ['baud', 'condition', 'dat2', 'data', 'id', 'source', 'threshold'],
    'trigger.dropout': ['coupling', 'hldevent', 'hldtime', 'holdoff', 'hstart', 'level', 'nreject', 'slope', 'source', 'time', 'type'],
    'trigger.iic': ['address', 'condition', 'dat2', 'data', 'dlength', 'limit', 'rwbit', 'sclsource', 'sclthreshold', 'sdathreshold'],
    'trigger.interval': ['coupling', 'hldevent', 'hldtime', 'holdoff', 'hstart', 'level', 'limit', 'nreject', 'slope', 'source', 'tlower', 'tupper'],
    'trigger.lin': ['baud', 'condition', 'dat2', 'data', 'error_checksum', 'error_dlength', 'error_id', 'error_parity', 'error_sync', 'id', 'source', 'standard', 'threshold'],
    'trigger.nedge': ['edge', 'hldevent', 'hldtime', 'holdoff', 'idle', 'level', 'nreject', 'slope', 'source'],
    'trigger.qualified': ['elevel', 'eslope', 'esource', 'limit', 'qlevel', 'qsource', 'tlower', 'tupper', 'type'],
    'trigger.runt': ['coupling', 'hldevent', 'hldtime', 'hlevel', 'holdoff', 'hstart', 'limit', 'llevel', 'nreject', 'polarity', 'source', 'tlower', 'tupper'],
    'trigger.shold': ['csource', 'cthreshold', 'dthreshold', 'level', 'limit', 'slope', 'tlower', 'tupper', 'type'],
    'trigger.spi': ['bitorder', 'clksource', 'clkthreshold', 'csthreshold', 'cstype', 'dlength', 'latchedge', 'misothreshold', 'mosithreshold', 'ncsthreshold', 'ttype'],
    'trigger.uart': ['baud', 'bitorder', 'condition', 'data', 'dlength', 'idle', 'limit', 'parity', 'rxsource', 'rxthreshold', 'stop', 'txthreshold'],
    'trigger.video': ['field', 'frate', 'interlace', 'lcnt', 'level', 'line', 'source', 'standard', 'sync'],
    'trigger.window': ['coupling', 'hldevent', 'hldtime', 'hlevel', 'holdoff', 'hstart', 'llevel', 'nreject', 'source', 'type'],
}
_STAGE6_SAME_VALUE_ONLY: dict[str, set[str]] = {
    'trigger.can': ['baud', 'dat2', 'data', 'id', 'source', 'threshold'],
    'trigger.dropout': ['hldevent', 'hldtime', 'level', 'source', 'time'],
    'trigger.iic': ['address', 'dat2', 'data', 'dlength', 'sclsource', 'sclthreshold', 'sdathreshold'],
    'trigger.interval': ['hldevent', 'hldtime', 'level', 'source', 'tlower', 'tupper'],
    'trigger.lin': ['baud', 'dat2', 'data', 'error_dlength', 'error_id', 'id', 'source', 'threshold'],
    'trigger.nedge': ['edge', 'hldevent', 'hldtime', 'idle', 'level', 'source'],
    'trigger.qualified': ['elevel', 'esource', 'qlevel', 'qsource', 'tlower', 'tupper', 'type'],
    'trigger.runt': ['hldevent', 'hldtime', 'hlevel', 'llevel', 'source', 'tlower', 'tupper'],
    'trigger.shold': ['csource', 'cthreshold', 'dthreshold', 'tlower', 'tupper'],
    'trigger.spi': ['clksource', 'clkthreshold', 'csthreshold', 'cstype', 'dlength', 'misothreshold', 'mosithreshold', 'ncsthreshold'],
    'trigger.uart': ['baud', 'data', 'dlength', 'rxsource', 'rxthreshold', 'stop', 'txthreshold'],
    'trigger.video': ['lcnt', 'level', 'line', 'source'],
    'trigger.window': ['hldevent', 'hldtime', 'hlevel', 'llevel', 'source'],
}
for _g, _ks in _STAGE6_VERIFIED.items():
    VERIFIED.setdefault(_g, set()).update(_ks)
for _g, _ks in _STAGE6_SAME_VALUE_ONLY.items():
    for _k in _ks:
        NOTES.setdefault((_g, _k), "verified with a same-value write only")
NOTES[('trigger.video', 'fcnt')] = "accepted but read back unchanged (ignored in the found state, e.g. a custom-only setting): not verified"



# feature-on stage and corrected decode stage (live; accepted, read back, health ok, original restored)
_ON_VERIFIED: dict[str, set[str]] = {
    'decode.bus': ['format', 'protocol'],
    'decode.uart': ['baud', 'bitorder', 'dlength', 'idle', 'parity', 'rxsource', 'stop', 'txsource'],
    'dvm': ['alarm', 'arange', 'hold'],
    'measure': ['gate', 'gate_ga', 'gate_gb'],
    'mtest': ['function_buzzer', 'function_sof', 'idisplay'],
    'search': ['mode'],
    'search.interval': ['level', 'limit', 'source', 'tlower', 'tupper'],
    'search.pulse': ['level', 'limit', 'source', 'tlower', 'tupper'],
    'search.runt': ['hlevel', 'limit', 'llevel', 'source', 'tlower', 'tupper'],
    'search.slope': ['hlevel', 'limit', 'llevel', 'source', 'tlower', 'tupper'],
}
_ON_SAME_VALUE_ONLY: dict[str, set[str]] = {
    'decode.uart': ['baud', 'dlength', 'rxsource', 'stop', 'txsource'],
    'measure': ['gate_ga', 'gate_gb'],
    'search.interval': ['level', 'source', 'tlower', 'tupper'],
    'search.pulse': ['level', 'source', 'tlower', 'tupper'],
    'search.runt': ['hlevel', 'llevel', 'source', 'tlower', 'tupper'],
    'search.slope': ['hlevel', 'llevel', 'source', 'tlower', 'tupper'],
}
for _g, _ks in _ON_VERIFIED.items():
    VERIFIED.setdefault(_g, set()).update(_ks)
for _g, _ks in _ON_SAME_VALUE_ONLY.items():
    for _k in _ks:
        NOTES[(_g, _k)] = "verified with a same-value write only"
NOTES[('mtest', 'function_cof')] = 'rejected with -200,Execution error even with the feature on: not verified'
NOTES[('mtest', 'function_fth')] = 'accepted but read back unchanged EVEN with the feature on: not verified'
NOTES[('search.pulse', 'polarity')] = 'accepted but read back unchanged EVEN with the feature on: not verified'
NOTES[('search.runt', 'polarity')] = 'accepted but read back unchanged EVEN with the feature on: not verified'
NOTES[("decode.uart", "rxthreshold")] = ("NOT verified: switching decode and the bus on and the protocol to UART rewrote the decode thresholds "
                                          "(0.2 V -> 0.041 V) and restoring the protocol did not undo it")
NOTES[("decode.uart", "txthreshold")] = NOTES[("decode.uart", "rxthreshold")]



# stage 4b (math F1, live): the operation and its fields after the function was switched on
VERIFIED.setdefault("function", set()).update(['fft_hcenter', 'fft_mode', 'fft_points', 'fft_rlevel', 'fft_scale', 'fft_search', 'fft_search_excursion', 'fft_search_porder', 'fft_search_table', 'fft_search_table_delta', 'fft_search_table_frequency', 'fft_search_threshold', 'fft_span', 'fft_window', 'filter_type'])
VERIFIED["function"].add("operation")
for _k in ['fft_hcenter', 'fft_mode', 'fft_points', 'fft_rlevel', 'fft_scale', 'fft_search_excursion', 'fft_search_threshold', 'fft_span']:
    NOTES.setdefault(("function", _k), "verified with a same-value write only")
NOTES[("function", "operation")] = "verified (FFT, FILTer, ADD) only while the function is ON: ignored while it is off"

# 2026-12-09, one unit: `:TRIG:EDGE:HOLD TIME` and `:TRIG:EDGE:HOLD OFF` were each sent live, but the row stays UNVERIFIED: this
# table cannot limit a setter to some of its values, and EVENts was never sent on the edge trigger. sds_set_trigger has no table
# gate and sends only TIME (with a hold-off time) and OFF (holdoff=0); sds_trigger_config refuses the setter.
NOTES[("trigger.edge", "holdoff")] = ("NOT verified: TIME and OFF were each sent live (observed twice each, 2026-12-09) through sds_set_trigger "
                                      "(TIME by setting a hold-off time, OFF by holdoff=0); EVENts was never sent on the edge trigger. "
                                      "sds_trigger_config refuses this setter")


if __name__ == "__main__":
    print(doc(), end="")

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
    "trigger.pulse": {"polarity", "limit", "tupper", "tlower", "source", "level", "coupling", "nreject"},
    "trigger.slope": {"slope", "limit", "tupper", "tlower", "hlevel", "llevel", "source"},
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
    "decode.list_view": ("verified", ":DECode:LIST D1 then OFF (one unit, 2026-12-09 13:38:34, decode ON and bus 1 ON; through the driver's own decode_config with allow_unverified, so the command spelling is the driver's, not a quoted wire line): each read back, error queue empty, unit alive. D2 was never set"),
    "decode.list_view.d2": ("unverified", ":DECode:LIST D2: never set"),
    "decode.list_view.other_state": ("unverified", ":DECode:LIST with decode off, bus 1 off or for another bus: never set (observed with decode and bus 1 ON)"),
    "math.source1.other_operation": ("unverified", ":FUNCtion<x>:SOURce1 with an operation IN FORCE (read by the driver just before) other than ADD or FFT: never set (observed on F1 with the function ON, under ADD 2026-12-09 13:38:33 and under FFT 13:57:06-13:57:07)"),
    "math.operation.other_values": ("unverified", ":FUNCtion<x>:OPERation with a value other than ADD, FFT or FILTer: never set (the other 19 values of the guide were never sent to this unit)"),
    "math.enable": ("verified", ":FUNCtion1 ON|OFF (F1 ONLY): accepted, read back"),
    "math.enable.other_function": ("unverified", ":FUNCtion2-4 ON|OFF: never sent"),
    "mask_test.enable": ("verified", ":MTESt ON|OFF: accepted, read back"),
    "history.enable": ("verified", ":HISTory ON (once) and :HISTory OFF (twice) (one unit, 2026-12-09 12:50), each read back, error queue empty, unit alive. ON stops the acquisition (status Stop, the newest frames are shown); OFF resumes it (status Trig'd)"),
    "digital.enable": ("unverified", ":DIGital ON|OFF"),
    "search.enable": ("verified", ":SEARch ON|OFF: accepted, read back"),
    # advanced measurement setters: observed on item P3 only, with measurement ON and mode ADVanced (one unit, 2026-12-09 12:53)
    "advanced.config": ("verified", "NARROW (one unit, 2026-12-09, measurement ON, mode ADVanced): with statistics ON, 12:53 item P3 TYPE FREQ, SOURce1 C2, ON and OFF (the item's value and statistics answered); 13:37:32-13:37:41 P3 TYPE set and read back for PKPK, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID and DUTY, P3 SOURce1 C1 (read back) and C2, P3 ON and OFF, and P4 TYPE FREQ, SOURce1 C2, ON and OFF (P4 OFF read back; the other items were followed by a value answering, not by a read-back of the setting); with statistics OFF (13:57:01-13:57:03) P3 TYPE PKPK, SOURce1 C2 and ON each read back, :P3:VAL? answered a number, then P3 OFF; unit alive and error queue empty throughout. By extension, never sent: items 1, 2 and 5-12 as setters (the item number is numeric, the driver allows 1-12), source1 C3 and C4 (any of C1-C4 that is on), types only the fifteen above (see the advanced.config.* rows)"),
    "advanced.config.other_types": ("unverified", "an item type other than the fifteen set on 2026-12-09 13:37 (for example OVSP, which was only read, or ALL): never set"),
    "advanced.config.source2": ("unverified", ":MEASure:ADVanced:P<n>:SOURce2: never sent"),
    "advanced.other_state": ("unverified", "an advanced-measurement or statistics setter with measurement off or the mode not ADVanced: never sent"),
    "advanced.statistics": ("verified", ":MEASure:ADVanced:STATistics ON, OFF and :STATistics:RESet (one unit, 2026-12-09 12:53, measurement ON, mode ADVanced, statistics ON before the reset): each read back or followed by a count, unit alive, error queue empty"),
    "advanced.statistics.reset_when_off": ("unverified", ":MEASure:ADVanced:STATistics:RESet with statistics off, or in the same call as a statistics switch: never sent (observed only with statistics already ON for a while)"),
    # cursor setters: observed in `MANual,X` only (one unit, 2026-12-09 13:22:40)
    "cursor.enable": ("verified", ":CURSor OFF and :CURSor ON (one unit, 2026-12-09 13:22:40), read back; after ON the mode still read `MANual,X`; unit alive, error queue empty"),
    "cursor.positions": ("verified", "X positions in `MANual,X` only (one unit, 2026-12-09 13:22:41): `:CURSor:X1 -2.00E-04` and `:CURSor:X2 3.00E-04` read back, `:CURSor:XDELta?` 5.00E-04; unit alive. The tool sets them only after reading the mode `MANual,X` with cursors ON"),
    "cursor.config": ("unverified", ":CURSor:MODE, :AXIS, :SOURce1/2 and the Y positions (:Y1, :Y2): never sent"),
    "reference.config": ("unverified", ":REF<r>:LABel/:DATA:SCALe/:POSition"),
    "reference.save": ("unverified", ":REF<r>:DATA SAVE,<source>"),
    "mask_test.create": ("unverified", ":MTESt:MASK:CREate <x>,<y>"),
    "mask_test.operate.other_state": ("unverified", ":MTESt:OPERate with the mask test off, with the mask test switched on in the same call, or together with other mask test settings in the same call: never sent (observed alone, with the mask test already ON, switched on at the panel)"),
    "history.frame": ("verified", ":HISTory:FRAMe 1, 24 and 48 (one unit, 2026-12-09 12:50), each read back and each followed by its own :HISTory:TIME?, history ON, acquisition stopped. Numeric: the driver accepts any positive integer; the unit had 48 frames and a frame above that was never sent"),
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
    "query.advanced_value": ("verified", ":MEASure:ADVanced:P<n>:VALue? answered a number in NR3 form (7.708E-04 on an open input) with measurement on, ADVanced mode, item on, source on; 2026-12-09 13:37 a number for each of the fifteen types on P3 and for FREQ on P4; a flat input (C1, type DUTY) answered `****`, returned as null with a note. Values were read on items 1-4 only; items 5-12 (and their :TYPE?, :SOUR1?, :SOUR2? state reads) are allowed by extension, never queried"),
    "query.advanced_value.other_type": ("unverified", "an item whose measurement type is none of PKPK, OVSP, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID, DUTY (observed 2026-12-09: P3, P4 and P1/P2 at the panel): never queried"),
    "query.advanced_value.with_source2": ("unverified", "an item with a second source: never queried"),
    "query.advanced_statistics.when_off": ("unverified", ":MEASure:ADVanced:P<n>:STATistics? with statistics off, for anything but P1 MEAN with P1 ON and of type PKPK: never sent (P1 MEAN answered the text OFF with P1 PKPK, 2026-12-09 12:53, one observation)"),
    "trigger.pulse.tlower.other_limit": ("unverified", ":TRIGger:PULSe:TLOWer under limit LESSthan, or when the limit mode cannot be established before sending (a different trigger type selected in the same call without `limit`): never sent. Observed applied under INNer (13:38:32, 1.8e-4), GREATerthan (13:57:05, 1.5E-04) and OUTer (15:22:06, with the upper limit set first)"),
    "query.search_count.other_modes": ("unverified", ":SEARch:COUNt? in a mode other than EDGE: never sent"),
    "query.advanced_statistics": ("verified", ":MEASure:ADVanced:P<n>:STATistics? MEAN answered a number with more digits (8.93229E-04); 2026-12-09 12:53: MEAN on P1, P2, P3 and CURRent, MAXimum, MINimum, STDev, COUNt on P1 (PKPK) answered numbers; 13:37: MEAN for each of the fifteen types on P3, all six kinds on P3 (DUTY), MEAN and COUNt on P4 (FREQ); with statistics OFF, MEAN on P1 answered the text OFF (no hang)"),
    "query.cursor_values": ("verified", "with cursors ON in mode `MANual,X` only (one unit, 2026-12-09): :CURSor:MODE?, SOURce1?, X1?, X2?, XDELta?, IXDelta? each answered once with the unit alive and the error queue empty. Y1?/Y2?/YDELta? answered `***` (not applicable in X mode; the tool returns null). Every cursor value query is preceded by an automatic `:CURSor?` read and not sent unless it answers ON"),
    "query.cursor_values.other_modes": ("unverified", "cursor value queries in any mode other than `MANual,X` (track, measure, Y and XY manual), and :CURSor:SOURce2? in any mode (no reply and -200 in MANual,X, MANual,Y and MANual,XY, seven times 2026-12-09 12:13:36 to 15:20:32, the unit alive each time; it answered in TRACk and MEASure modes at 15:2x, per the probe log): the value queries were never observed answering in these modes, and no tool sends any of them (in any other mode the state read sends only the mode, and the value read is refused after the mode read). :CURSor:MITem? is not in this list: every send hung the unit (four single sends, three with cursors off and one with cursors ON in MANual,X, plus the 2026-12-07 sequence) and it is never sent by any path, set form included"),
    "query.mask_counts": ("verified", ":MTESt:COUNt? with the mask test ON (one unit, 2026-12-09 12:55; the mask was made and the test switched on at the panel) answered `FAIL,0,PASS,0,TOTAL,0` with operate OFF and `FAIL,0,PASS,38,TOTAL,38` after :MTESt:OPERate ON (and again after OFF). With the mask test OFF it was NOT sent"),
    "query.search_count": ("verified", ":SEARch:COUNt? answered an integer (0 on an open input) with search on, EDGE mode, source on"),
    "query.search_event": ("verified", ":SEARch:EVENt? answered `1` (count 2) with search ON, mode EDGE and the acquisition STOPPED (one unit, 2026-12-09 12:54:07)"),
    "query.search_event.running": ("unverified", ":SEARch:EVENt? with the acquisition running: never sent (the guide defines it with the acquisition stopped)"),
    "query.history_frame": ("verified", ":HISTory:FRAMe? answered an integer with history on and the acquisition stopped"),
    "query.history_time": ("verified", ":HISTory:TIME? answered `HH: MM: SS. uuuuuu` WITH spaces after the colons; the driver strips them"),
    "query.decode_result": ("verified", ":DECode:BUS1:RESult? (one unit, 2026-12-09 13:06): UART on bus 1, format ASCii, 9600 baud, source C1, decode ON, bus ON, acquisition stopped, a real signal sending \"SDS2\"; answered `uart,rx,rx_err;` and `uart,tx,tx_err;` blocks with one `<char>,;` record per character. The code allows exactly that state (see the query.decode_result.* rows)"),
    "query.decode_result.other_bus": ("unverified", ":DECode:BUS2:RESult?: never sent"),
    "query.decode_result.other_protocol": ("unverified", ":DECode:BUS<n>:RESult? for a protocol other than UART: never sent"),
    "query.decode_result.other_format": ("unverified", ":DECode:BUS<n>:RESult? with a number format other than ASCii: never sent"),
    "query.decode_result.running": ("unverified", ":DECode:BUS<n>:RESult? with the acquisition running: never sent (the observed query was made with it stopped)"),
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
    note = CMDS.get(cid, ("", ""))[1]
    return (f"{cid}: unverified on this firmware (implemented from the programming guide, never sent to the "
            "instrument): refused until it has been verified live" + (f". What is known: {note}" if note else ""))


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
VERIFIED["decode.uart"].update(["rxthreshold", "txthreshold"])
NOTES[("decode.uart", "rxthreshold")] = ("verified on bus 1 UART with 1.65 V (one unit, 2026-12-09 13:05, decode and bus ON, both sources C1): "
                                          "setting the rx threshold ALSO changed the tx threshold (both read 1.65). Bus 2 is unverified")
NOTES[("decode.uart", "txthreshold")] = ("verified on bus 1 UART with 1.65 V (one unit, 2026-12-09 13:05, decode and bus ON, both sources C1): "
                                          "the read-back showed rx and tx both 1.65. Bus 2 is unverified")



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


# 2026-12-09 12:53-12:55, one unit (see CMDS for the advanced-measurement, history, search and mask rows)
VERIFIED["mtest"].add("operate")
NOTES[("mtest", "operate")] = ("verified ON and OFF (one unit, 2026-12-09 12:55:31) with the mask test already ON and a mask made at the panel; "
                               "sds_mask_test refuses it unless the mask test reads ON before the call and is not switched in the same call")

# 2026-12-09 13:38:32-13:38:34, one unit: set through the driver's own trigger_config / math_config / decode_config with allow_unverified
# (the command spellings are the driver's for those fields; the evidence is the step log, each step read back, error queue empty, unit alive).
VERIFIED["trigger.uart"].add("ttype")
NOTES[("trigger.uart", "ttype")] = "verified, both values RX and TX set and read back (one unit, 2026-12-09 13:38:33)"
NOTES[("trigger.pulse", "source")] = ("verified: C1 then C2 set and read back (one unit, 2026-12-09 13:38:32); C3 and C4 by extension "
                                      "(never sent; the tool requires the channel to be on)")
NOTES[("trigger.slope", "source")] = ("verified: C2 then C1 set and read back (one unit, 2026-12-09 13:38:33); C3 and C4 by extension "
                                      "(never sent; the tool requires the channel to be on)")
NOTES[("trigger.pulse", "tlower")] = ("verified numerically (one unit): 1.8e-4 under limit INNer (read back 0.00018, tupper 0.00024, 2026-12-09 13:38:32) "
                                      "and 1.5E-04 under limit GREATerthan (read back 1.50E-04, 13:57:05). Under OUTer: not applied at 13:57:04 (1.0E-04 "
                                      "accepted without error, read back 2.00E-09, the upper limit had not been set first), applied at 15:22:06 with "
                                      "tupper set first (2E-4, then tlower 1E-4, read back 1.00E-04); in one call the driver sends tupper first and "
                                      "reads tlower back, and says so if it was not applied. Under LESSthan never sent: refused "
                                      "(trigger.pulse.tlower.other_limit). sds_trigger_config reads the limit mode itself just before. "
                                      "Numeric values other than the ones above are by extension")
VERIFIED["function"].add("source1")
NOTES[("function", "source1")] = ("verified on function 1 only (the index rule), function ON, operation ADD (C2 then C1 set and read back, one unit, "
                                  "2026-12-09 13:38:33) and operation FFT (C2 read back, then C1, 13:57:06-13:57:07); channels C3 and C4 by "
                                  "extension (never sent). The tool reads the operation IN FORCE just before and refuses the setter unless it is "
                                  "ADD or FFT (math.source1.other_operation), and while the function is off")
NOTES[("function", "operation")] = ("verified for ADD, FFT and FILTer only (the only values ever set on this unit), only while the function is ON: ignored "
                                    "while it is off. FILTer: stage 4b, 2026-12-07 16:00:05 (set, read back, F1 ON). FFT and ADD with F1 ON: "
                                    "2026-12-09 13:29:48 (ADD, with FFT shown on the unit's screen) and 13:57:06-13:57:07 (FFT then ADD, each read back). "
                                    "The tool refuses every other value (math.operation.other_values), and reads the generic fields (invert, position, "
                                    "scale, source2, label, label text, source1) under ADD; under FFT with the function on it reads only the "
                                    "operation, source1, label, label text and the fft_* fields")
VERIFIED["measure.adv"] = {"statistics"}
NOTES[("measure.adv", "statistics")] = ("verified ON and OFF (one unit, 2026-12-09 12:53), measurement ON and mode ADVanced only: "
                                        "sds_measure_advanced sends it through the `statistics` argument and refuses it in any other state")
NOTES[("measure.adv", "style")] = "NOT verified: :MEASure:ADVanced:STYLe was never sent"

# The 15 measurement types SET and read (value and MEAN) on P3 on 2026-12-09 13:37, one unit. extras.py allows setting exactly these.
ADV_SET_TYPES = ("PKPK", "MAX", "MIN", "AMPL", "TOP", "BASE", "MEAN", "RMS", "FREQ", "PER", "RISE", "FALL", "PWID", "NWID", "DUTY")
# Types a value or statistic may be read for: those 15, plus OVSP (P2, set at the panel, read 12:53). Nothing else was read.
ADV_READ_TYPES = ADV_SET_TYPES + ("OVSP",)

# The only math operations ever SET on this unit (ADD, FFT: 2026-12-09 13:57; FILTer: stage 4b, 2026-12-07 16:00). surface.math_config refuses the
# other values through the math.operation.other_values row.
MATH_SET_OPERATIONS = ("ADD", "FFT", "FILTer")


if __name__ == "__main__":
    print(doc(), end="")

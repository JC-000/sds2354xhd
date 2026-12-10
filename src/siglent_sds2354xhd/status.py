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
    "query.decode_result": ("verified", ":DECode:BUS1:RESult? (one unit, 2026-12-09, real frames from an ESP32, decode ON, bus 1 ON, that protocol selected, the acquisition stopped, every source channel on): UART in ASCii (13:06 \"SDS2\" at 9600 baud, and 16:18-16:25 \"Ab#7\" at 19200 8E1, with `Parity Err` once under parity ODD); IIC, SPI, LIN, CAN in HEX (16:18-16:25); I2S (IIS), Manchester (MANChester) and SENT in HEX (16:27-16:38). Each answered a `<protocol>,...;` header line and the records parsed in decode_results.py. The code checks exactly this state: those protocol and format pairs, decode and the bus on, the protocol selected, the source channels on, the CAN signal type read, the trigger status stop or fstop (every read followed `:TRIG:STOP`); it does not check settings that were in force and shape the reply (IIC RWBit, SENT LENGth, Manchester STARt and BITorder), and FStop was never the status of an observation (see the query.decode_result.* rows)"),
    "query.decode_result.other_bus": ("unverified", ":DECode:BUS2:RESult?: never sent"),
    "query.decode_result.other_protocol": ("unverified", ":DECode:BUS<n>:RESult? for FlexRay, CAN FD or MIL-STD-1553: never sent (not tried: no frame could be generated with confidence)"),
    "query.decode_result.other_format": ("unverified", ":DECode:BUS<n>:RESult? with a number format other than the one seen for the protocol: never sent (UART only in ASCii; IIC, SPI, LIN, CAN, I2S, Manchester and SENT only in HEX; IIC also answered with DECimal and ASCii, but only the cut address `160(W) A` and `0xA0(W) A`, no complete frame)"),
    "query.decode_result.running": ("unverified", ":DECode:BUS<n>:RESult? with the acquisition running: never sent (the observed queries were made with it stopped)"),
    "query.decode_result.can_signal": ("unverified", ":DECode:BUS<n>:RESult? for CAN with a signal type other than CANH or CANL: never seen (the unit accepted only those two)"),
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
# (group, key) -> indices, where a key was verified on more indices than its group (math F2-F4: operation ADD and source1 only)
VERIFIED_INDEX_KEYS: dict[tuple[str, str], set[int]] = {}


def index_set(gname: str, key: str) -> set[int] | None:
    return VERIFIED_INDEX_KEYS.get((gname, key), VERIFIED_INDEX.get(gname))


def same_value_only(gname: str, key: str) -> bool:
    return NOTES.get((gname, key), "").startswith("verified with a same-value write only")


def setter_status(gname: str, key: str, n: int | None = None) -> str:
    """known-hang | unverified | verified | verified_same_value (the setting was verified only by writing back the value it
    already had: other values are accepted, but the read-back / `applied` flag of the result is the safety net)."""
    if (gname, key) in KNOWN_HANG:
        return "known-hang"
    if key not in VERIFIED.get(gname, ()):
        return "unverified"
    idx = index_set(gname, key)
    if idx is not None and n is not None and n not in idx:
        return "unverified"
    return "verified_same_value" if same_value_only(gname, key) else "verified"


def refusal(gname: str, key: str, n: int | None = None) -> str | None:
    """None if the setter may be sent, else why not."""
    st = setter_status(gname, key, n)
    if st in ("verified", "verified_same_value"):
        return None
    if st == "known-hang":
        return f"{gname} {key}: {KNOWN_HANG[(gname, key)]}"
    if key in VERIFIED.get(gname, ()) and index_set(gname, key) is not None:
        return (f"{gname} {key}: verified on this unit for index {sorted(index_set(gname, key))} only; index {n} is "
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
            idx = index_set(name, f.key)
            st = setter_status(name, f.key, (sorted(idx)[0] if idx else None))
            if idx is not None and st.startswith("verified"):
                st += f" (index {','.join(map(str, sorted(idx)))} only)"
            note = NOTES.get((name, f.key), "")
            if (name, f.key) in OBSERVED_VALUES and st.startswith("verified"):
                note += (" " if note else "") + "Allowed values: " + ", ".join(OBSERVED_VALUES[(name, f.key)]) + "."
            rows.append(f"| {name} | {f.key} | {st} | {note} |")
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
MATH_SET_OPERATIONS = ("ADD", "SUBTract", "MULTiply", "DIVision", "INTegrate", "DIFF", "FFT", "SQRT", "ERES", "AVERage", "ABSolute", "SIGN",
                       "IDENtity", "NEGation", "EXP", "TEN", "LN", "LOG", "INTErpolate", "MAXHold", "MINHold", "FILTer")  # all 22 were set


# ----------------------------------------------------------------------------------------------------------------------
# Sweep of 2026-12-09 15:10-15:48 (five probe runs, about 3,400 single commands, each followed by an error-queue read and a
# liveness query; nothing hung; raw log kept outside the repo). Trigger types first.
#
# Rules used for every row below: a row gates a whole setter, so a row is marked only with an explicit narrowing wherever it
# would unlock something never sent. Allowed by extension (stated in each note): channel sources C1-C4 that are on, where at
# least two channels were set; numeric setters over the range the driver validates, where at least one new value was set and
# read back; item numbers of the same kind where at least two were set. Enum-like setters are NOT generalised:
# OBSERVED_VALUES lists exactly the values set and read back, and `_plan` refuses every other value before anything is sent.
# ----------------------------------------------------------------------------------------------------------------------

# (group, key) -> the only values set and read back on this unit (compared case-insensitively)
OBSERVED_VALUES: dict[tuple[str, str], tuple[str, ...]] = {}

# Time-limit fields that were seen APPLIED only under some limit modes (trigger types whose setter is gated on the limit mode
# actually read, 2026-12-09): (group, key) -> limit modes under which the field was observed applied
TIME_LIMIT_OBSERVED: dict[tuple[str, str], tuple[str, ...]] = {
    ("trigger.qualified", "tlower"): ("GREATerthan",),  # 15:43:38 under LESSthan: accepted, read back 2.00E-09 (not applied); 15:43:49 under GREATerthan: 5.00E-07
    ("trigger.qualified", "tupper"): ("LESSthan",),     # 15:43:38 1E-6 read back 1.00E-06 under LESSthan (the found limit)
    ("trigger.pattern", "tlower"): ("GREATerthan",),    # 15:13:34 under GREATerthan: 5.00E-07
    ("trigger.delay", "tupper"): ("LESSthan",),         # 15:44:25 under LESSthan: 1.00E-06
    ("trigger.delay", "tlower"): ("GREATerthan",),      # 15:44:26 under GREATerthan: 5.00E-07
}
# Two-source triggers that silently ignore a source equal to the partner source (accepted, no error, read back unchanged)
PARTNER_SOURCES: dict[str, tuple[str, str]] = {
    "trigger.qualified": ("esource", "qsource"),  # 15:43:36 ESOURCE C1 with QSOURCE C1 read back C2
    "trigger.shold": ("dsource", "csource"),      # 15:13:01 and 15:45:13 DSOURCE C1 with CSOURCE C1 read back C2
}

_SWEEP_TRIGGER = "the trigger type must be the SELECTED type (the unit answers -200 and changes nothing otherwise; sds_trigger_config selects it first)"


def _sweep(gname: str, keys, note: str) -> None:
    VERIFIED.setdefault(gname, set()).update(keys)
    for k in keys:
        NOTES[(gname, k)] = note


def _observed(gname: str, key: str, *values: str) -> None:
    OBSERVED_VALUES[(gname, key)] = tuple(values)


# --- edge (through sds_trigger_config; sds_set_trigger is separate and not table-gated)
_sweep("trigger.edge", {"coupling", "hldevent", "hldtime", "level", "nreject", "slope", "source"},
       "verified (one unit, 2026-12-09 15:10:26-15:10:43, EDGE selected, each new value read back, error queue empty, unit alive): "
       "coupling AC, LFREJect, HFREJect and DC; hold-off event count 3 and time 1e-6; level 1.2 then 1.5; slope FALLing, ALTernate, RISing; "
       "nreject ON and OFF; source C1 and C2 (other channels that are on by extension)")
_sweep("trigger.edge", {"holdoff"},
       "verified, all three values (one unit, 2026-12-09 15:10:41): EVENts, TIME and OFF each set and read back, with HLDEVent 3 and 1 and "
       "HLDTime 1e-6 and 2e-2")
_sweep("trigger.edge", {"hstart"}, "verified, both values (one unit, 2026-12-09 15:10:28): LAST_TRIG and ACQ_START")
# impedance (50 ohm) is not marked

# --- pulse / slope / nedge hold-off group
_hold = ("verified (one unit, 2026-12-09, error queue empty, unit alive): EVENts, TIME and OFF each set and read back with hldevent 3 and 1 "
         "and hldtime 1e-6 and 8e-8, ONLY while this trigger type is the selected type (with EDGE selected every one of them answered -200 "
         "and changed nothing: 15:11:08 pulse, 15:11:11-15:11:13 slope)")
_sweep("trigger.pulse", {"hldevent", "hldtime", "holdoff"}, _hold.replace("2026-12-09,", "2026-12-09 15:11:32,"))
_sweep("trigger.slope", {"hldevent", "hldtime", "holdoff"}, _hold.replace("2026-12-09,", "2026-12-09 15:11:34,"))
_sweep("trigger.pulse", {"hstart"}, "verified, both values LAST_TRIG and ACQ_START (one unit, 2026-12-09 15:11:11; applied even with EDGE selected)")
_sweep("trigger.slope", {"hstart", "nreject"}, "verified (one unit, 2026-12-09 15:11:20-15:11:21; applied even with EDGE selected): hstart LAST_TRIG and ACQ_START, "
       "nreject ON and OFF")
_sweep("trigger.slope", {"coupling"}, "verified, AC and DC only (one unit, 2026-12-09 15:11:37, SLOPe selected; with EDGE selected AC answered -200): "
       "LFREJect and HFREJect were never set on the slope trigger and are refused")
_observed("trigger.slope", "coupling", "AC", "DC")
_sweep("trigger.nedge", {"hstart"}, "verified, both values LAST_TRIG and ACQ_START (one unit, 2026-12-09 15:11:23, applied even with EDGE selected)")
_sweep("trigger.window", {"clevel", "dlevel"},
       "verified (one unit, 2026-12-09 15:11:44-15:11:45) with WINDow selected, window type ABSolute and RELative: clevel 0.1 and dlevel 0.05 read back; "
       "with EDGE selected both answered -200. The levels are coupled and quantised (1/60 V steps at 1 V/div, a 0.05 V minimum span between high and low)")

# --- serial trigger sources and small enums
_sweep("trigger.iic", {"alength", "sdasource"}, "verified (one unit, 2026-12-09 15:12:51, IIC selected): alength 10BIT and 7BIT; sdasource C1 and C2 "
       "(other channels that are on by extension)")
_sweep("trigger.spi", {"cssource", "misosource", "mosisource", "ncssource"},
       "verified (one unit, 2026-12-09 15:13:01-15:13:14, SPI selected): C1 and C2 on misosource, C1 on the others and the found C3/C4 restored once the channel "
       "was switched ON; the tool requires the channel to be on (an off channel answered -200 on cssource and mosisource, and was accepted but "
       "not applied on ncssource). Other channels that are on by extension. `data` has its own row")
_sweep("trigger.uart", {"txsource"}, "verified (one unit, 2026-12-09 15:13:05, UART selected): C1 and C2 (other channels that are on by extension)")
_sweep("trigger.can", {"idlength"}, "verified, both values (one unit, 2026-12-09 15:13:06, CAN selected): 29BITS and 11BITS")

# --- pattern (the list setter `input` stays denied; `tupper` was accepted but not applied)
_sweep("trigger.pattern", {"logic", "limit", "level", "hstart", "holdoff", "hldevent", "hldtime"},
       "verified (one unit, 2026-12-09 15:13:31-15:13:43, PATTern selected, each value read back): logic AND, OR, NAND, NOR; limit LESSthan, INNer, OUTer, "
       "GREATerthan; level per channel (`LEV C1,1.5` and `LEV C1,0`, read with `LEV? C1`); hstart both values; holdoff EVENts, TIME, OFF with hldevent 3 and 1 "
       "and hldtime 1e-6 and 8e-8")
_sweep("trigger.pattern", {"tlower"}, "verified under limit GREATerthan only (one unit, 2026-12-09 15:13:34: 5e-7 then 2e-9 read back); the tool reads the limit "
       "first and refuses the setter under any other limit (trigger.time_limit.other_limit)")
NOTES[("trigger.pattern", "level")] = ("verified for channel C1 ONLY (one unit, 2026-12-09 15:13:35: `LEV C1,1.5` and `LEV C1,0`, read with `LEV? C1`); every other channel is refused as "
                                       "unverified before sending (trigger.level.other_channel): no other channel was ever set")
NOTES[("trigger.pattern", "tupper")] = ("NOT verified: accepted under limit GREATerthan but NOT applied (15:13:34 `TUPP 1E-6` read back 2.00E-09); never tried under another limit")

# --- delay (the list setter `source` stays denied)
_sweep("trigger.delay", {"source2", "slope", "slope2", "level", "level2", "limit"},
       "verified (one unit, 2026-12-09 15:44:22-15:44:27, DELay selected, each read back): source2 C1 and C2 (other channels that are on by extension); slope and slope2 "
       "RISing and FALLing; level per channel (`LEV C1,1.0`, read with `LEV? C1`) and level2 1.0 and 0; limit GREATerthan and LESSthan only")
_observed("trigger.delay", "limit", "GREATerthan", "LESSthan")
NOTES[("trigger.delay", "level")] = ("verified for channel C1 ONLY (one unit, 2026-12-09 15:44:24: `LEV C1,1.0` and `LEV C1,0`, read with `LEV? C1`); every other channel is refused as "
                                     "unverified before sending (trigger.level.other_channel): no other channel was ever set")
_sweep("trigger.delay", {"tupper"},"verified under limit LESSthan only (one unit, 2026-12-09 15:44:25: 1e-6 then 2e-9 read back); refused under any other limit "
       "(trigger.time_limit.other_limit)")
_sweep("trigger.delay", {"tlower"}, "verified under limit GREATerthan only (one unit, 2026-12-09 15:44:26: 5e-7 then 2e-9 read back); refused under any other limit "
       "(trigger.time_limit.other_limit)")

# --- two-source triggers already marked: the partner rule and the limit gate
NOTES[("trigger.qualified", "esource")] = ("verified with a same-value write only; C2 was set and read back at 15:43:36, but C1 with the partner source also C1 was accepted "
                                           "and NOT applied (read back C2): the tool refuses a source equal to its partner before sending")
NOTES[("trigger.qualified", "qsource")] = ("verified with a same-value write only; C2 and C1 set and read back (15:43:37); the tool refuses a source equal to its partner "
                                           "before sending")
NOTES[("trigger.qualified", "tlower")] = ("verified with a same-value write only; under limit LESSthan 5e-7 was accepted and NOT applied (15:43:38, read back 2.00E-09), "
                                          "under GREATerthan it applied (15:43:49): refused under any other limit")
NOTES[("trigger.shold", "csource")] = "verified with a same-value write only; C2 set and read back (15:45:13); the tool refuses a source equal to dsource before sending"
_sweep("trigger.shold", {"dsource"}, "verified (one unit, 2026-12-09 15:45:13-15:45:14): C1 and C2 set and read back, but ONLY while different from csource "
       "(15:13:01 and 15:45:13: C1 with csource C1 was accepted and read back C2); the tool refuses a source equal to its partner before sending. "
       "Other channels that are on by extension")

# --- FlexRay, CAN FD, I2S, SENT triggers (one unit, 2026-12-09 15:45-15:47, each type selected first). The enum-like and text fields allow only what was set.
_sweep("trigger.flexray", {"baud", "condition", "frame_compare", "frame_cycle", "frame_id", "frame_repetition", "source", "threshold"},
       "verified (one unit, 2026-12-09 15:45:44-15:45:56, FLEXray selected, each read back); only the observed values of the enum-like fields are allowed: "
       "baud `5Mbps` and `10Mbps` (a unit token is required), condition TSS and FRAMe, frame_compare ANY and EQUal (the unit answers `EQUal`), frame_repetition 1 and 2; "
       "frame_cycle 5, frame_id 5, threshold 1.0 and 4.10 numerically; source C1 and C2")
_observed("trigger.flexray", "baud", "5Mbps", "10Mbps")
_observed("trigger.flexray", "condition", "TSS", "FRAMe")
_observed("trigger.flexray", "frame_compare", "ANY", "EQUal")
_observed("trigger.flexray", "frame_repetition", "1", "2")
_sweep("trigger.canfd", {"bauddata", "baudnominal", "condition", "dat2", "data", "ftype", "id", "idlength", "source", "threshold"},
       "verified (one unit, 2026-12-09 15:46:01-15:46:14, CANFd selected, each read back); enum-like fields allow only what was set: bauddata `5Mbps` and `10Mbps`, "
       "baudnominal `100kbps` ONLY (the found value written back; 500kbps was rejected with -224 at 15:46:09), condition ID and STARt, ftype CAN and BOTH, "
       "idlength 11BITS and 29BITS; dat2/data 100, id 100, threshold 1.0 and 4.10 numerically; source C1 and C2")
_observed("trigger.canfd", "bauddata", "5Mbps", "10Mbps")
_observed("trigger.canfd", "baudnominal", "100kbps")
_observed("trigger.canfd", "condition", "ID", "STARt")
_observed("trigger.canfd", "ftype", "CAN", "BOTH")
_sweep("trigger.iis", {"avariant", "bclksource", "bclkthreshold", "bitorder", "channel", "compare", "condition", "dlength", "dthreshold",
                       "latchedge", "lch", "value", "wssource", "wsthreshold"},
       "verified (one unit, 2026-12-09 15:46:42-15:46:57, IIS selected, each read back); enum-like fields allow only what was set: avariant LJ and I2S, condition MUTE and DATA; "
       "bitorder, channel, compare (EQUal, GREaterthan), latchedge and lch both values; dlength 16 and 24, value 5, thresholds 1.0 and the found value; "
       "sources C1 and C2. `dsource` stays unverified")
_observed("trigger.iis", "avariant", "LJ", "I2S")
_observed("trigger.iis", "condition", "MUTE", "DATA")
_observed("trigger.iis", "compare", "GREaterthan", "EQUal")
NOTES[("trigger.iis", "dsource")] = ("NOT verified: the found source was C3 (an OFF channel) and a write of C4 or of C3 itself answered -200 (15:46:47-15:46:48); "
                                     "a source on an ON channel was never tried")
_sweep("trigger.sent", {"source", "threshold"}, "verified (one unit, 2026-12-09 15:47:05-15:47:06, SENT selected): source C1 and C2; threshold 1.0 and 0")

CMDS["trigger.time_limit.other_limit"] = ("unverified", "tlower/tupper of the qualified, pattern and delay triggers under a limit mode other than the one the field "
                                          "was observed applied under (tlower: GREATerthan; tupper: LESSthan; the pattern trigger's tupper was never applied): never sent")


# --- cursors (probe part 2, 2026-12-09 15:20:00-15:20:49, cursors ON; each step read back, error queue empty, unit alive except where noted)
CMDS["cursor.config"] = ("verified", "mode `MANual` with axis X, Y and XY, `TRACk`, and `MEASure` (set with measurement OFF only), each set and read back (15:20:10, "
                         ":13, :37, :44, :49); `:CURSor:SOURce1` C1 and C2 in MANual,XY (15:20:24) and TRACk (15:20:38); `:CURSor:SOURce2` C2 and C1 in TRACk only "
                         "(15:20:38); `:CURSor:Y1`/`Y2` 1.0 and 0.5 then 1.77 and 1.35 in MANual,XY only (15:20:22). Each setter is allowed in exactly those "
                         "modes (the cursor.*.other_mode rows); other channels that are on by extension")
CMDS["cursor.positions"] = ("verified", "X positions: `MANual,X` (13:22:41, -2.00E-04 and 3.00E-04, XDELta 5.00E-04) and `MANual,XY` (15:20:23, X1 -1E-4 and X2 2E-4, "
                            "restored) with x1 and x2, and `TRACk` with x1 only (15:20:39, -1E-4 then -3E-4); the tool sets them only in those modes")
CMDS["cursor.mode.measure_with_measurement_on"] = ("unverified", "`:CURSor:MODE MEASure` with measurement ON: never sent (the one set, 15:20:44, was made with "
                                                   "measurement OFF)")
CMDS["cursor.source1.other_mode"] = ("unverified", "`:CURSor:SOURce1` in `MANual,X`, `MANual,Y` or `MEASure`: never set (observed in MANual,XY and TRACk)")
CMDS["cursor.source2.other_mode"] = ("unverified", "`:CURSor:SOURce2` outside TRACk: in MANual,X/Y/XY the unit logs -200 and does nothing (15:20:25-15:20:32, "
                                                   "alive); in MEASure it was never set")
CMDS["cursor.y.other_mode"] = ("unverified", "`:CURSor:Y1`/`Y2` outside `MANual,XY`: never set (in MANual,X the Y values read `***`)")
CMDS["cursor.positions.other_mode"] = ("unverified", "`:CURSor:X1`/`X2` in MANual,Y, MEASure, or x2 in TRACk: never set")
CMDS["query.cursor_values"] = ("verified", "with cursors ON in each of the five modes `MANual,X`, `MANual,Y`, `MANual,XY`, `TRACk` and `MEASure` (one unit, 2026-12-09 "
                               "15:20:00-15:20:49): MODE?, SOURce1?, X1?, X2?, XDELta?, IXDelta? answered; Y1?/Y2?/YDELta? answered `***` in MANual,X and numbers in "
                               "the other four; SOURce2? answered in TRACk and MEASure and was silent (-200, alive) in the three MANual modes. In MEASure X1/X2 read 0 "
                               "and XDELta has more digits. Every cursor value query is preceded by an automatic `:CURSor?` read and not sent unless it answers ON")
CMDS["query.cursor_values.other_modes"] = ("unverified", "cursor value queries in a mode other than the five above, and `:CURSor:SOURce2?` in a MANual mode (no reply "
                                           "and -200, alive, seven queries and two sets 2026-12-09): never sent. `:CURSor:MITem?` is not in this list: every send hung the unit and it is "
                                           "never sent by any path, set form included")


# --- math (probe parts 2 and 3, 2026-12-09, F1 ON unless stated; each step read back, error queue empty, unit alive)
CMDS["math.operation.other_values"] = ("unverified", ":FUNCtion<x>:OPERation with a value that is not one of the 22 of the guide: never sent (all 22 were set on F1: "
                                       "ADD, FFT, FILTer earlier; SUBTract 15:25:54; the 18 others 15:29:02-15:29:58; each read back equal)")
CMDS["math.enable.other_function"] = ("verified", ":FUNCtion2, :FUNCtion3 and :FUNCtion4 ON and OFF (one unit, 2026-12-09 15:31:44-15:31:49), each read back")
CMDS["math.function2to4.other_settings"] = ("unverified", "any setting of F2-F4 other than operation ADD written while the operation read ADD (a same-value write) and source1 C2 then C1 "
                                            "under an operation read as ADD: never sent (observed with the function ON, 15:31:44-15:31:49; each read `OPER? ADD` before `OPER ADD`)")
VERIFIED_INDEX_KEYS[("function", "operation")] = {1, 2, 3, 4}
VERIFIED_INDEX_KEYS[("function", "source1")] = {1, 2, 3, 4}
NOTES[("function", "operation")] = ("verified for all 22 values on F1 (one unit, 2026-12-09: ADD, FFT and FILTer earlier; SUBTract 15:25:54; MULTiply, DIVision, "
                                    "INTegrate, DIFF, SQRT, ERES, AVERage, ABSolute, SIGN, IDENtity, NEGation, EXP, TEN, LN, LOG, INTErpolate, MAXHold, MINHold "
                                    "15:29:02-15:29:58), each read back equal, only while the function is ON (ignored while it is off). On F2-F4 only ADD written while the "
                                    "operation read ADD (a same-value write, 15:31:44-15:31:49): the tool reads the operation just before and refuses anything else there "
                                    "(math.function2to4.other_settings), including ADD over another operation. Each operation keeps its own source1")
NOTES[("function", "source1")] = ("verified on F1 under operation ADD (C2 then C1, 13:38:33) and FFT (C2 then C1, 13:57:06-13:57:07), and on F2, F3 and F4 under ADD "
                                  "(C2 then C1 each, 15:31:44-15:31:49); channels C3 and C4 by extension (never sent). The tool reads the operation IN FORCE just before "
                                  "and refuses the setter under any other operation (math.source1.other_operation) and while the function is off. Each operation keeps "
                                  "its own source1 (C1 under ADD, C2 under FFT, C1 under FILTer)")
for _k in ("fft_hcenter", "fft_mode", "fft_points", "fft_rlevel", "fft_scale", "fft_search_excursion", "fft_search_threshold", "fft_span"):
    NOTES[("function", _k)] = ("verified with new values (one unit, 2026-12-09 15:30:40-15:30:50, F1 ON, operation FFT, each read back and the original restored); "
                               "F1 only. fft_span moves the horizontal scale (span/10); the centre is limited by the span")
VERIFIED["function"].update({"fft_unit", "fft_autoset", "filter_lfrequency", "filter_hfrequency"})
NOTES[("function", "fft_unit")] = "verified, Vrms and DBVrms only (one unit, 2026-12-09 15:30:44; DBm was never set); F1, operation FFT, function ON"
_observed("function", "fft_unit", "Vrms", "DBVrms")
NOTES[("function", "fft_autoset")] = ("verified, NORMal only (one unit, 2026-12-09 15:30:50, write-only: no read-back; accepted without error and CHANGED span, centre and "
                                      "reference level: span 5.00E+08, centre 9.54E+02, reference level +14); SPAN and PEAK were never sent. The tool says so in its result")
_observed("function", "fft_autoset", "NORMal")
NOTES[("function", "filter_lfrequency")] = ("verified under filter type LPASs ONLY (one unit, 2026-12-09 15:31:16-17: 1e7 then 2.5e7 read back); the query answers under every filter type, "
                                             "but the setter was never sent under another type: the tool reads the filter type just before and refuses it elsewhere "
                                             "(math.filter_frequency.other_type), and in a call that also changes the filter type, the operation or the function switch; F1 only")
NOTES[("function", "filter_hfrequency")] = ("verified under filter type BPASs ONLY (one unit, 2026-12-09 15:31:42-43: 5e7 then 1e8 read back); the query answers only under BPASs and BREJect "
                                             "(-200 and no reply under LPASs and HPASs): the tool reads it only under those two, and the setter only under BPASs, the type read "
                                             "just before (math.filter_frequency.other_type), never in a call that also changes the filter type, the operation or the function switch; F1 only")
_observed("function", "fft_mode", "MAXHold", "NORMal")      # 15:30:41
_observed("function", "fft_points", "1M", "2M")             # 15:30:42
NOTES[("function", "fft_search_mon")] = "NOT verified: accepted without error (HARMonics then PEAK, 15:30) but write-only, no read-back"
NOTES[("function", "fft_load")] = "NOT verified: never sent (the 50 ohm reference load of the dBm unit)"
NOTES[("function", "fft_reset")] = "NOT verified: never sent"



# --- search (probe part 3, 2026-12-09 15:32:05-15:33:01, search ON; every field set to a new value, read back, the found value written back and read back)
_search_note = ("verified with new values (one unit, 2026-12-09 15:32:25-15:32:46, search ON, this mode selected, each read back and the found value restored); "
                "channel sources C1-C4 that are on by extension")
_sweep("search.edge", {"source", "slope", "level"}, _search_note + ". slope: RISing and FALLing only (the EDGE slope reads back as written; ALTernate never sent)")
_observed("search.edge", "slope", "RISing", "FALLing")
for _g, _ks in (("search.slope", {"source", "hlevel", "llevel", "limit", "tupper", "tlower"}), ("search.pulse", {"source", "level", "limit", "tupper", "tlower"}),
                ("search.interval", {"source", "level", "limit", "tupper", "tlower"}), ("search.runt", {"source", "hlevel", "llevel", "limit", "tupper", "tlower"})):
    _sweep(_g, _ks, _search_note + ". limit: LESSthan and GREATerthan only; the time limits tupper and tlower were set and applied under limit LESSthan "
           "only, and are refused under any other limit (search.time_limit.other_limit)")
    _observed(_g, "limit", "LESSthan", "GREATerthan")
for _g, _k in (("search.slope", "slope"), ("search.interval", "slope"), ("search.pulse", "polarity"), ("search.runt", "polarity")):
    _sweep(_g, {_k}, "verified (one unit, 2026-12-09 15:32:25-15:33:01) but the unit READS BACK THE OPPOSITE of the value written (RISing reads FALLing, POSitive reads "
                     "NEGative, and the reverse; checked repeatedly, not a toggle or a lag; the EDGE slope is not inverted; cause unknown): the tool maps the read-back "
                     "for exactly these four fields, says so in the result and keeps the raw read-back (`raw_readback`)")
CMDS["search.time_limit.other_limit"] = ("unverified", "search tlower/tupper under a limit mode other than LESSthan (INNer, OUTer, GREATerthan): never sent as a time field")
CMDS["query.search_count.other_modes"] = ("unverified", ":SEARch:COUNt? in a mode other than EDGE: never sent (the probe runs did not read the count in the other modes)")
NOTES[("search", "mode")] = "verified, all five values (one unit, 2026-12-09 15:32:05): EDGE, SLOPe, PULSE (reads PULSe), INTerval, RUNT, each read back, search ON"



# --- decode (probe part 4, 2026-12-09 15:37:52-15:40:41; decode ON and bus 1 ON; each field set to a new value, read back, the found value written back and read back)
BLOCKED_OPTION_ALLOWED: dict[tuple[str, str], set[str]] = {
    # the decode protocol selection: these read back equal on this unit (no option gate was met); `blocked_option` still applies everywhere else
    ("decode.bus", "protocol"): {"FLEXRAY", "CANFD", "IIS", "M1553", "SENT", "MANCHESTER", "A429"},
    # the measurement top/base strategy value HISTogram was set and read back (2026-12-09 15:15:12)
    ("measure", "astrategy_base"): {"HISTOGRAM"}, ("measure", "astrategy_top"): {"HISTOGRAM"},
}
_dec = ("verified (one unit, 2026-12-09 15:38:40-15:40:19, decode ON, bus 1 ON, this protocol selected, each new value read back and the found value written back); "
        "BUS 1 ONLY (bus 2 fields were never set); channel sources C1-C4 that are on by extension; a threshold is quantised by the unit (0.41 reads 4.17E-01)")
for _g, _ks in (("decode.iic", {"rwbit", "sclsource", "sclthreshold", "sdasource", "sdathreshold"}),
                ("decode.spi", {"bitorder", "clksource", "clkthreshold", "cssource", "csthreshold", "cstype", "dlength", "latchedge", "misosource", "misothreshold",
                                "mosisource", "mosithreshold", "ncssource", "ncsthreshold"}),
                ("decode.can", {"baud", "source", "threshold"}), ("decode.lin", {"baud", "source", "threshold"}),
                ("decode.flexray", {"baud", "source", "threshold"}), ("decode.canfd", {"bauddata", "baudnominal", "source", "threshold"}),
                ("decode.iis", {"annotate", "avariant", "bclksource", "bclkthreshold", "bitorder", "dlength", "dsource", "dthreshold", "latchedge", "lch", "sbit",
                                "wssource", "wsthreshold"}),
                ("decode.m1553", {"lthreshold", "source", "uthreshold"}),
                ("decode.sent", {"source", "threshold", "format", "clock", "tolerance", "idle", "length", "crc", "ppulse"}),
                ("decode.manchester", {"source", "threshold", "baud", "polarity", "idle", "ibits", "start", "ssize", "hsize", "tsize", "wsize", "dsize", "display", "bitorder"})):
    _sweep(_g, _ks, _dec)
    VERIFIED_INDEX[_g] = {1}
for _k in ("baud", "dlength", "rxsource", "stop", "txsource"):
    NOTES[("decode.uart", _k)] = _dec
_observed("decode.spi", "cstype", "CS", "NCS")
_observed("decode.can", "baud", "100kbps", "50kbps")  # a bare number was rejected with -224 (15:39:43)
_observed("decode.lin", "baud", "19200", "9600")
_observed("decode.uart", "baud", "19200", "9600")  # 15:38:53 (read back `19200bps`, `9600bps`)
_observed("decode.uart", "stop", "2", "1")         # 15:38:57-58
_observed("decode.flexray", "baud", "10Mbps", "5Mbps")  # a bare number was rejected with -224
_observed("decode.canfd", "bauddata", "5Mbps", "10Mbps")
_observed("decode.canfd", "baudnominal", "100kbps")  # only the found value; 500kbps and the bare numbers were rejected with -224
_observed("decode.iis", "annotate", "LEFT", "ALL")
_observed("decode.iis", "avariant", "LJ", "I2S")
_observed("decode.sent", "format", "FSIGnal", "NIBBles")
NOTES[("decode.can", "baud")] = _dec + ". Needs the unit token (`100kbps`, `50kbps`): a bare number answered -224"
NOTES[("decode.flexray", "baud")] = _dec + ". Needs the unit token (`10Mbps`, `5Mbps`): a bare number answered -224"
NOTES[("decode.canfd", "bauddata")] = _dec + ". Needs the unit token (`5Mbps`, `10Mbps`): a bare number answered -224"
NOTES[("decode.canfd", "baudnominal")] = _dec + ". Only the found value `100kbps` (written back, 15:40:39); `500kbps` and the bare numbers answered -224"
NOTES[("decode.lin", "baud")] = _dec + ". 19200 and 9600 as bare numbers (read back `19200bps`)"
NOTES[("decode.manchester", "baud")] = _dec + ". Bare numbers 250000 and 125000"
# protocol selection: all but USB20 read back; MANchester reads back MANChester; bus 2 only IIC and SPI
VERIFIED_INDEX_KEYS[("decode.bus", "protocol")] = {1, 2}
_observed("decode.bus", "protocol", "IIC", "SPI", "UART", "CAN", "LIN", "FLEXray", "CANFd", "IIS", "M1553", "SENT", "MANchester", "A429")
NOTES[("decode.bus", "protocol")] = ("verified (one unit, 2026-12-09 15:37:52-15:40:41): IIC, SPI, UART, CAN, LIN, FLEXray, CANFd, IIS, M1553, SENT, MANchester (the unit reads back "
                                     "`MANChester`) and A429 each read back equal on bus 1; `USB20` was accepted without error and read back A429 (NOT applied: refused). Bus 2: "
                                     "SPI and back to IIC only, with decode and bus 1 on (15:40:41)")
CMDS["decode.protocol.other_values"] = ("unverified", ":DECode:BUS<n>:PROTocol USB20: accepted without error and read back A429 (15:37:56, not applied); never retried")
CMDS["decode.protocol.bus2.other_values"] = ("unverified", ":DECode:BUS2:PROTocol with a value other than IIC and SPI: never sent")
CMDS["decode.bus2.other_state"] = ("unverified", ":DECode:BUS2 ON|OFF or its protocol with decode or bus 1 off, read by the driver after this call's own switches: never sent (observed with both on, 15:40:40-15:40:41)")
CMDS["decode.settings.other_state"] = ("unverified", "a decode protocol selection, number format or protocol setting with decode off or that bus off, read by the driver after this call's own "
                                       "on/off writes and just before the setter (all 50 bus-1 protocol sets, both bus-2 protocol sets and all 266 field sets of the sweep were made with "
                                       "decode ON and that bus ON; the unit ignores decode settings while decode is off): never sent in any other state")
CMDS["trigger.level.other_channel"] = ("unverified", ":TRIGger:PATTern:LEVel and :TRIGger:DELay:LEVel for a channel other than C1: never sent (only `C1,<volts>` was set, 2026-12-09 15:13:35 and 15:44:24)")
CMDS["counter.totalizer.other_state"] = ("unverified", "a counter totalizer setter (slope, gate, gate type, gate slope, gate level) or the totalizer reset with the counter off or the mode not TOTalizer, "
                                         "read just before: never sent (all were sent with the counter ON in mode TOTalizer, 2026-12-09 15:16:10-15:16:18)")
CMDS["counter.totalizer_reset"] = ("verified", "the bare `:COUNter:TOTalizer:RESet` (no argument), once, counter ON in mode TOTalizer (one unit, 2026-12-09 15:16:18.953): the reading went from 4.44E+03 to 0.00E+00. "
                                   "Sent through the counter settings tool as `totalizer_reset: true` and in no other spelling (a form with an argument was never sent)")
CMDS["measure.strategy.other_state"] = ("unverified", ":MEASure:ASTRategy:BASE or :TOP while the strategy is not MANual (read just before, or after the same call's own strategy write): never sent "
                                        "(set at 15:15:12-15:15:13 after `ASTR MANual`, 15:15:12)")
CMDS["measure.setup.other_state"] = ("unverified", "a measurement-setup setter (mode, strategy, strategy base and top, threshold triples, advanced style) with measurement ON, read just before: never sent "
                                     "(all were set with measurement OFF, 15:15:05-15:15:16)")
CMDS["math.filter_frequency.other_type"] = ("unverified", ":FUNCtion<n>:FILTer:HFRequency under a filter type other than BPASs, or :LFRequency under a type other than LPASs, read just before: never set "
                                            "(HFRequency 5e7 and 1e8 under BPASs, 15:31:42-43; LFRequency 1e7 and 2.5e7 under LPASs, 15:31:16-17)")
CMDS["search.mode_settings.other_state"] = ("unverified", "search mode settings or a search mode change with search off, read after this call's own switch, or with the mode not the one written "
                                            "(read back after the mode write): never sent (every search field was set with search ON, 15:32:05-15:33:02)")
CMDS["decode.enable.other_bus"] = ("verified", ":DECode:BUS2 ON then OFF (one unit, 2026-12-09 15:40:40-15:40:41, decode ON and bus 1 ON), each read back")
CMDS["decode.list_view.d2"] = ("verified", ":DECode:LIST D2 then OFF (one unit, 2026-12-09 15:40:40, decode ON and bus 1 ON), each read back")


# --- mask test and history (probe part 4, 2026-12-09 15:35:36-15:37:35; the mask test switched on by the probe, acquisition running)
_mask = ("verified with new values (one unit, 2026-12-09 15:35:47-15:35:53, mask test ON, each value read back); with the mask test OFF the unit accepted these and "
         "ignored them (part 1), so the tool refuses them in that state")
for _k in ("idisplay", "function_buzzer", "function_sof"):
    NOTES[("mtest", _k)] = _mask + " (ON and OFF both set)"
NOTES[("mtest", "type")] = "verified, ANY_IN and ALL_IN only (one unit, 2026-12-09 15:35:47); ALL_OUT and ANY_OUT were never set"
_observed("mtest", "type", "ANY_IN", "ALL_IN")
NOTES[("mtest", "source")] = "verified, C2 then C1 (one unit, 2026-12-09 15:35:51-15:35:53, mask test ON)"
NOTES[("mtest", "function_cof")] = "NOT verified: ON answered -200 (Execution error) even with the mask test ON (15:35:49), the read-back stayed OFF; OFF was accepted"
NOTES[("mtest", "function_fth")] = "NOT verified: ON was accepted without error and read back OFF even with the mask test ON (15:35:49)"
CMDS["mask_test.enable"] = ("verified", ":MTESt ON then OFF (one unit, 2026-12-09 15:35:36 and 15:35:54, acquisition running; ON from OFF over the remote), each read back")
CMDS["mask_test.options.other_state"] = ("unverified", "mask test idisplay, buzzer and stop-on-fail with the mask test off (they were accepted and ignored, part 1): never retried")
CMDS["mask_test.create"] = ("verified", ":MTESt:MASK:CREate 0.50,0.50 with the mask test ON, source C2 (one unit, 2026-12-09 15:35:52): accepted without error; NO read-back exists "
                            "(no query shows the mask; the counts moved only after operate ON: 38 to 50). Only these margins: see mask_test.create.other_margins")
CMDS["mask_test.create.other_margins"] = ("unverified", ":MTESt:MASK:CREate with margins other than 0.50,0.50: never sent (no read-back exists to extend a numeric range by)")
CMDS["mask_test.operate.other_state"] = ("unverified", "\":MTESt:OPERate\" with the mask test off, with the mask test switched on in the same call, or together with other mask test settings in "
                                         "the same call: never sent (observed alone, with the mask test already ON, 12:55:31 and 15:35:53)")
VERIFIED["history"].add("play")
NOTES[("history", "play")] = ("verified, FORWards, BACKWards and PAUSe (one unit, 2026-12-09 15:37:23-15:37:35, history ON): playback runs to the last or first frame within about 0.3 s and then "
                              "stops, so the read-back may show PAUSe or the end frame; the result says so")
NOTES[("history", "interval")] = "verified with a new value (one unit, 2026-12-09 15:37:33): 2e-6 then 1e-6 read back"
CMDS["history.play.other_state"] = ("unverified", ":HISTory:PLAY with history off: never sent (observed with history ON)")


# --- acquisition extras, display, measurement setup, counter (probe part 1, 2026-12-09 15:10-15:17; one unit)
TOLERATED_ERRORS: dict[tuple[str, str], set[int]] = {
    # the comma-list threshold setters log -108 (Parameter not allowed) and apply (15:15:14-15:15:15): the error is drained, the read-back reported
    ("measure", "threshold_percent"): {-108}, ("measure", "threshold_absolute"): {-108},
}
VERIFIED["acquire"].update({"mode", "interpolation", "mdepth", "sequence", "sequence_count", "type"})
NOTES[("acquire", "mode")] = ("verified, YT, XY and ROLL (one unit, 2026-12-09 15:14:18-15:14:23): XY read back with the status `Trig'd` and the timebase unchanged; ROLL read back with the "
                              "status `Roll` and FORCED the timebase to 50 ms/div (2.00E-04 before), and going back to YT did NOT restore it (restored with `:TIMebase:SCALe`): the tool "
                              "reports the timebase before and after")
NOTES[("acquire", "interpolation")] = "verified ON and OFF (one unit, 2026-12-09 15:14:32); sds_set_acquisition sends it"
NOTES[("acquire", "mdepth")] = ("verified for 10K, 100K, 1M and 10M with two channels on (one unit, 2026-12-09 15:14:02; the unit answers lower-case `100k`, `10k`); earlier sessions: 2M, 20M. "
                                "sds_set_acquisition sends it after checking the depth against the channels that are on")
NOTES[("acquire", "sequence")] = "verified ON and OFF (one unit, 2026-12-09 15:14:13); the acquisition stayed alive; sds_set_acquisition sends it"
NOTES[("acquire", "sequence_count")] = "verified, 4, 3 and 2 (one unit, 2026-12-09 15:14:12); sds_set_acquisition sends it"
NOTES[("acquire", "type")] = "verified, NORMal and PEAK (one unit, 2026-12-09 15:14:33); AVERage and ERES earlier; sds_set_acquisition sends it"
NOTES[("acquire", "resolution")] = ("NOT verified: 8Bits and 10Bits were accepted without error and read back 16Bits (15:14:33-15:14:38, not applied); the unit reports `16Bits` "
                                    "in this state and the reader accepts it")
NOTES[("acquire", "srate")] = "NOT verified: 5E8 was accepted without error and read back 1.00E+09 (15:14:34, not applied)"
VERIFIED["display"].add("backlight")
NOTES[("display", "backlight")] = "verified (one unit, 2026-12-09 15:14:49): 80 then 100 read back"
NOTES[("display", "persistence")] = ("verified, OFF, `1S`, `5S`, `30S` and `INFinite` only (one unit, 2026-12-09 15:14:46-15:15:05): the value needs the unit suffix S; `1`, `5`, `AUTO` and `1.0` "
                                     "answered -224 and changed nothing")
_observed("display", "persistence", "OFF", "1S", "5S", "30S", "INFinite")
NOTES[("display", "graticule")] = "verified with a new value (one unit, 2026-12-09 15:14:48): 20 then 40 read back"
NOTES[("display", "intensity")] = "verified with a new value (one unit, 2026-12-09 15:14:48): 60 then 50 read back"
NOTES[("display", "clear")] = "NOT verified: `:DISPlay:CLEar` was accepted without error (15:14:50), no read-back exists"
VERIFIED["measure"].update({"astrategy_base", "astrategy_top", "mode", "threshold_absolute", "threshold_percent"})
_MOFF = "; only with measurement OFF, read just before (measure.setup.other_state)"
NOTES[("measure", "astrategy_base")] = ("verified, MIN and HISTogram (one unit, 2026-12-09 15:15:12), strategy MANual, measurement OFF; sent only with the strategy read as MANual "
                                        "just before, or read back as MANual after this call's own strategy write (measure.strategy.other_state)" + _MOFF)
NOTES[("measure", "astrategy_top")] = ("verified, MAX and HISTogram (one unit, 2026-12-09 15:15:12), strategy MANual, measurement OFF; sent only with the strategy read as MANual "
                                       "just before, or read back as MANual after this call's own strategy write (measure.strategy.other_state)" + _MOFF)
NOTES[("measure", "astrategy")] = "verified, MANual and AUTO (one unit, 2026-12-09 15:15:12-15:15:13, measurement OFF)" + _MOFF
NOTES[("measure", "mode")] = "verified, ADVanced and SIMPle (one unit, 2026-12-09 15:15:16, measurement OFF)" + _MOFF
NOTES[("measure", "threshold_percent")] = ("verified (one unit, 2026-12-09 15:15:14): `80,50,20` and `90,50,10` read back (`8.00E+01,5.00E+01,2.00E+01`), BUT each set logged -108 (Parameter "
                                           "not allowed) and applied: the tool drains the error, reports it and the read-back. Only while the threshold type is PERCent; the unit answers the "
                                           "one stored triple of the active type to both queries" + _MOFF)
NOTES[("measure", "threshold_absolute")] = ("verified (one unit, 2026-12-09 15:15:15): `2.0,1.0,0.5` read back (`2.00E+00,1.00E+00,5.00E-01`), BUT it logged -108 and applied: the tool drains "
                                            "the error, reports it and the read-back. Only while the threshold type is ABSolute (set first)" + _MOFF)
NOTES[("measure", "gate")] = "verified ON and OFF with measurement ON (one unit, 2026-12-09 15:15:50); ignored with measurement off (earlier)"
NOTES[("measure", "gate_ga")] = "verified with new values (one unit, 2026-12-09 15:15:50, measurement ON, gate ON): -2e-4 then -4e-4 read back"
VERIFIED["measure.adv"].add("style")
NOTES[("measure.adv", "style")] = "verified, M2 then M1 (one unit, 2026-12-09 15:15:15, measurement OFF)" + _MOFF
CMDS["measure.threshold.other_type"] = ("unverified", "a threshold triple while the other threshold type is in force: never sent (each triple was set with its own type active)")
VERIFIED["counter"].update({"totalizer_gate", "totalizer_gate_level", "totalizer_gate_slope", "totalizer_gate_type", "totalizer_slope"})
_TOT = "; only with the counter ON and mode TOTalizer, both read just before (counter.totalizer.other_state)"
NOTES[("counter", "totalizer_slope")] = "verified, FALLing and RISing (one unit, 2026-12-09 15:16:11)" + _TOT
NOTES[("counter", "totalizer_gate")] = "verified ON and OFF (one unit, 2026-12-09 15:16:11)" + _TOT
NOTES[("counter", "totalizer_gate_type")] = "verified, AEDGe and LEVel (one unit, 2026-12-09 15:16:11)" + _TOT
NOTES[("counter", "totalizer_gate_slope")] = "verified, FALLing and RISing (one unit, 2026-12-09 15:16:11)" + _TOT
NOTES[("counter", "totalizer_gate_level")] = "verified, 0.5 and 0 (one unit, 2026-12-09 15:16:11)" + _TOT
NOTES[("counter", "totalizer_reset")] = ("NOT verified as a field setter: the one send observed (2026-12-09 15:16:18.953) was the bare `:COUNter:TOTalizer:RESet` with no argument, and the group "
                                         "engine can only send this header WITH an argument (never sent). The bare command is sent by the counter settings tool as `totalizer_reset: true` "
                                         "(counter.totalizer_reset), in the state it was seen in" + _TOT)
NOTES[("counter", "statistics_reset")] = "NOT verified: `:COUNter:STATistics:RESet` was accepted without error (15:16:19), no read-back exists"
NOTES[("counter", "level")] = "verified with a new value (one unit, 2026-12-09 15:16:20): 1.0 then 0 read back"
NOTES[("counter", "source")] = "verified, C2, C3 (on) and back (one unit, 2026-12-09 15:16:09-15:16:32); a source channel that is off stays refused"
NOTES[("counter", "mode")] = ("verified, FREQuency, PERiod and TOTalizer (one unit, 2026-12-09 15:16:09): the reading lags a mode or source change by about 2 s, so the tool waits before reading")
NOTES[("dvm", "source")] = "verified, C2, C3 (on) and C1 (one unit, 2026-12-09 15:15:57-15:16:32); a source channel that is off stays refused"
NOTES[("dvm", "mode")] = ("verified, all five modes (one unit, 2026-12-09 15:15:57-15:15:59): DCRMs, ACRMs, PKPK, AMPLitude, DCavg; the reading lags a mode or source change by about 2 s, "
                          "so the tool waits before reading")
NOTES[("dvm", "alarm")] = "verified ON and OFF with the DVM on (one unit, 2026-12-09 15:16:00)"
NOTES[("dvm", "arange")] = "verified ON and OFF with the DVM on (one unit, 2026-12-09 15:16:00; the status read `Ready` once)"
NOTES[("dvm", "hold")] = "verified ON and OFF with the DVM on (one unit, 2026-12-09 15:16:01)"
NOTES[("counter", "statistics")] = "verified ON and OFF (one unit, 2026-12-09 15:16:19)"


# --- serial decode results, CAN signal type and the SPI data trigger (live decode runs, 2026-12-09 16:18-16:38, one unit, real frames from an ESP32)
# The decode result reads that were seen, as protocol (canonical spelling of the driver) -> the number format it was read in. Bus 1, decode ON,
# bus ON, that protocol selected, every source channel on, the acquisition stopped: the code allows no other state (query.decode_result.* rows).
DECODE_RESULT_FORMATS: dict[str, str] = {"UART": "ASCii", "IIC": "HEX", "SPI": "HEX", "LIN": "HEX", "CAN": "HEX", "IIS": "HEX",
                                         "MANChester": "HEX", "SENT": "HEX"}

# CAN signal type (`:DECode:BUS1:CAN:SIGNal`, 16:27-16:38, decode ON, bus 1 ON, CAN selected): CANH was the found value; CANH and CANL were each
# set and read back equal; RX, TX, DIFFerential, DIFF, TXRX and CAN_L answered -224 (unit alive). CANH decoded a dominant-HIGH frame, CANL a
# dominant-LOW frame; the wrong one gave a garbage result. Bus 1 only (VERIFIED_INDEX decode.can).
VERIFIED["decode.can"].add("signal")
_observed("decode.can", "signal", "CANH", "CANL")
NOTES[("decode.can", "signal")] = ("verified, CANH and CANL (one unit, 2026-12-09 16:27-16:38, decode ON, bus 1 ON, CAN selected, each read back equal; RX, TX, "
                                   "DIFFerential, DIFF, TXRX and CAN_L answered -224). CANH = dominant HIGH on the wire (the found value), CANL = dominant LOW: "
                                   "with the wrong one the same frame decoded as garbage. BUS 1 ONLY. The CAN TRIGGER has no such setting (`:TRIGger:CAN:SIGNal` is an "
                                   "undefined header)")

# SPI data trigger (`:TRIGger:SPI:DATA`, 16:27-16:38, trigger type SPI selected, DLENgth 8, TTYPe MOSI/MISO, 10 kbit/s mode 0 MSB first, MOSI 0xA5):
# the unit takes one 0, 1 or X per bit, comma separated, in wire order (MSB first for 0xA5). Exactly three lists were accepted (the probe log): `1,0,1,0,0,1,0,1`
# (fired on MOSI 0xA5, not with TTYPe MISO), `1,1,1,1,1,1,1,1` (did not fire) and `X,X,X,X,X,X,X,X` (accepted, not fire-tested). Refused by the unit: `1`, `X`,
# `0,1`, `1,1`, `1,X` (-200), `10100101`, `165`, `0xA5`, `A5`, `7,1`, `8,1`, `2,0` (-224). There is no read-back (`DATA?` gets no reply and no error), so a numeric or
# per-bit range cannot be extended from it (the same rule as the mask margins): ONLY these three lists are sent; the owner widens it from a live run.
VERIFIED["trigger.spi"].add("data")
CMDS["trigger.spi.data.other_state"] = ("unverified", ":TRIGger:SPI:DATA with the trigger type not SPI, or DLENgth not 8, read before any write of the call and again just before the "
                                        "data is sent (and a dlength of the same call other than 8, or a type selected in the same call without dlength 8): never sent (the three "
                                        "lists were observed with the SPI type selected and DLENgth 8; with another type every setter of the type answered -200)")
BIT_LISTS_OBSERVED: dict[tuple[str, str], tuple[str, ...]] = {("trigger.spi", "data"): ("1,0,1,0,0,1,0,1", "1,1,1,1,1,1,1,1", "X,X,X,X,X,X,X,X")}
NOTES[("trigger.spi", "data")] = ("verified for exactly three lists, each sent as comma separated values in wire order: `1,0,1,0,0,1,0,1`, `1,1,1,1,1,1,1,1` and `X,X,X,X,X,X,X,X`, with the "
                                  "trigger type SPI selected and DLENgth 8 (one unit, 2026-12-09 16:27-16:38): the first fired on MOSI 0xA5 and not on TTYPe MISO, the second did not "
                                  "fire, the third was accepted (not fire-tested). Any other list is refused (the unit refused a single value, `0,1`, `1,1`, `1,X`, and the forms "
                                  "`10100101`, `165`, `0xA5`, `A5`, `7,1`, `8,1`, `2,0`; no other length was accepted). There is NO read-back (`DATA?` gets no reply and no "
                                  "error), so `applied` is None. Gate: the tool refuses before any write when the call gives a dlength other than 8, selects the SPI type without dlength 8, or (type already SPI, no dlength in the call) the unit reads DLENgth other than 8; it reads the type and DLENgth again just before the data, and a refusal at that point says what the call already sent")


if __name__ == "__main__":
    print(doc(), end="")

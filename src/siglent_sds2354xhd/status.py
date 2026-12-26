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
    "measure.reach": ("verified", "NARROW (one unit, 2026-12-10, live sweep): from measurement OFF and mode SIMPle (read first) `:MEASure ON` then `:MEASure:MODE ADVanced` (09:27:53-54, read back ON and ADVanced after the pair); and back from ON and ADVanced `:MEASure:MODE SIMPle` then `:MEASure OFF` (09:28:17, read back OFF and SIMPle after the pair); unit alive, error queue empty. The tool reads each step back before the next (the run read once after each pair; `:MEAS?` and `:MEAS:MODE?` were both read before and after). `:MEASure ON` in mode SIMPle alone was also seen 2026-12-09 15:15:50 (gate test). Each SECOND step was also sent from exactly the state the first step leaves: `:MEASure:MODE ADVanced` with measurement ON and mode SIMPle (09:27:54.203, and 2026-12-09 13:37:32, 13:57:01), `:MEASure OFF` with measurement ON and mode SIMPle (09:28:17.446, 13:37:41, 13:57:03, 15:15:51), and `:MEASure:MODE SIMPle` with measurement OFF and mode ADVanced (15:15:16.791). So the tool sends, after reading the state: ENTER from OFF+SIMPle both steps, from ON+SIMPle only the mode step (ON+ADVanced: already there, nothing sent); LEAVE from ON+ADVanced both steps, from ON+SIMPle only the OFF step, from OFF+ADVanced only the mode step (OFF+SIMPle: already there). Statistics were not read or set in the run"),
    "measure.reach.other_state": ("unverified", "entering the advanced measurement state from measurement OFF with mode ADVanced (`:MEASure ON` was only ever sent with mode SIMPle), either direction with a mode that does not read SIMPle or ADVanced, the other order (mode first when measurement is OFF and the mode SIMPle), or any other step: never sent"),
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
    "system.self_calibrate": ("verified", ":SYSTem:SELFCal (no argument, a set with no reply), every input open: accepted; the scope answered `*IDN?` again after the 900 s quiet period, error queue empty, no setting changed; a second run (2026-12-08, healthy warm unit) was seen to finish in about 6 minutes or less (one observation). Only through sds_self_cal_start/finish"),
    "system.remote_state": ("verified", ":SYSTem:REMote? and :SYSTem:TOUCh? answer ON/OFF (REMote read ON while the panel was dead; TOUCh read ON)"),
    "system.remote_release": ("verified", ":SYSTem:REMote OFF, sent once while the lock read ON: accepted, read back OFF, error queue empty, panel and touch came back. Only through sds_release_panel"),
    "system.remote_on": ("withheld", ":SYSTem:REMote ON was never sent (it locks the panel); refused by every tool and raw path"),
    "system.touch_set": ("withheld", ":SYSTem:TOUCh <state> was never sent; refused by every tool and raw path"),
    "system.self_calibrate_status": ("withheld", ":SYSTem:SELFCal? was NEVER sent (the guide blurs the command and query forms; the same header may start a second calibration): refused by every tool and raw path"),
    "display.clear_sweeps": ("unverified", ":DISPlay:CLEar and :ACQuire:CSWeep"),
    "wavegen.config": ("unverified", "C1:BSWV waveform, frequency, amplitude, offset"),
    "wavegen.output": ("unverified", "C1:OUTP ON|OFF (any state, including OFF); needs confirm_output_load to switch on"),
    # value / result queries: never sent to this unit yet (the matrix did not send them). Refused like setters.
    "query.advanced_value": ("verified", ":MEASure:ADVanced:P<n>:VALue? answered a number in NR3 form (7.708E-04 on an open input) with measurement on, ADVanced mode, item on, source on; 2026-12-09 13:37 a number for each of the fifteen types on P3 and for FREQ on P4; a flat input (C1, type DUTY) answered `****`, returned as null with a note. Values were read on items 1-5 (item 5: the value and all six statistics, 2026-12-10 11:47); the values of items 6-12 are allowed by extension, never queried"),
    "query.advanced_value.other_type": ("unverified", "an item whose measurement type is none of PKPK, OVSP, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID, DUTY (observed 2026-12-09: P3, P4 and P1/P2 at the panel): never queried"),
    "query.advanced_value.with_source2": ("unverified", "an item with a second source: never queried"),
    "query.advanced_statistics.when_off": ("unverified", ":MEASure:ADVanced:P<n>:STATistics? with statistics off, for anything but P1 MEAN with P1 ON and of type PKPK: never sent (P1 MEAN answered the text OFF with P1 PKPK, 2026-12-09 12:53, one observation)"),
    "trigger.pulse.tlower.other_limit": ("unverified", ":TRIGger:PULSe:TLOWer under limit LESSthan, or when the limit mode cannot be established before sending (a different trigger type selected in the same call without `limit`): never sent. Observed applied under INNer (13:38:32, 1.8e-4), GREATerthan (13:57:05, 1.5E-04) and OUTer (15:22:06, with the upper limit set first)"),
    "query.search_count.other_modes": ("unverified", ":SEARch:COUNt? in a mode other than EDGE: it read 0 in SLOPe, PULSe, INTerval and RUNT "
                                       "with search ON and the acquisition RUNNING, error queue empty (one unit, 2026-12-10); not read with the "
                                       "acquisition stopped in those modes, and not added to the verified reads"),
    "query.advanced_statistics": ("verified", ":MEASure:ADVanced:P<n>:STATistics? MEAN answered a number with more digits (8.93229E-04); 2026-12-09 12:53: MEAN on P1, P2, P3 and CURRent, MAXimum, MINimum, STDev, COUNt on P1 (PKPK) answered numbers; 13:37: MEAN for each of the fifteen types on P3, all six kinds on P3 (DUTY), MEAN and COUNt on P4 (FREQ); with statistics OFF, MEAN on P1 answered the text OFF (no hang)"),
    "query.cursor_values": ("verified", "with cursors ON in mode `MANual,X` only (one unit, 2026-12-09): :CURSor:MODE?, SOURce1?, X1?, X2?, XDELta?, IXDelta? each answered once with the unit alive and the error queue empty. Y1?/Y2?/YDELta? answered `***` (not applicable in X mode; the tool returns null). Every cursor value query is preceded by an automatic `:CURSor?` read and not sent unless it answers ON"),
    "query.cursor_values.other_modes": ("unverified", "cursor value queries in any mode other than `MANual,X` (track, measure, Y and XY manual), and :CURSor:SOURce2? in any mode (no reply and -200 in MANual,X, MANual,Y and MANual,XY, seven times 2026-12-09 12:13:36 to 15:20:32, the unit alive each time; it answered in TRACk and MEASure modes at 15:2x, per the probe log): the value queries were never observed answering in these modes, and no tool sends any of them (in any other mode the state read sends only the mode, and the value read is refused after the mode read). :CURSor:MITem? is not in this list: every send hung the unit (four single sends, three with cursors off and one with cursors ON in MANual,X, plus the 2026-12-07 sequence) and it is never sent by any path, set form included"),
    "query.mask_counts": ("verified", ":MTESt:COUNt? with the mask test ON (one unit, 2026-12-09 12:55; the mask was made and the test switched on at the panel) answered `FAIL,0,PASS,0,TOTAL,0` with operate OFF and `FAIL,0,PASS,38,TOTAL,38` after :MTESt:OPERate ON (and again after OFF). With the mask test OFF it was NOT sent"),
    "query.search_count": ("verified", ":SEARch:COUNt? answered an integer (0 on an open input) with search on, EDGE mode, source on"),
    "query.search_event": ("verified", ":SEARch:EVENt? answered `1` (count 2) with search ON, mode EDGE and the acquisition STOPPED (one unit, 2026-12-09 12:54:07)"),
    "query.search_event.running": ("unverified", ":SEARch:EVENt? with the acquisition RUNNING: it read 1 in SLOPe with search ON while the count read 0, "
                                   "error queue empty (one unit, 2026-12-10); with search ON not read running in EDGE mode, and not added to the verified reads (the guide defines it "
                                   "with the acquisition stopped)"),
    "query.history_frame": ("verified", ":HISTory:FRAMe? answered an integer with history on and the acquisition stopped"),
    "query.history_time": ("verified", ":HISTory:TIME? answered `HH: MM: SS. uuuuuu` WITH spaces after the colons; the driver strips them"),
    "query.decode_result": ("verified", ":DECode:BUS1:RESult? (one unit, 2026-12-09, real frames from an ESP32, decode ON, bus 1 ON, that protocol selected, the acquisition stopped, every source channel on): UART in ASCii (13:06 \"SDS2\" at 9600 baud, and 16:18-16:25 \"Ab#7\" at 19200 8E1, with `Parity Err` once under parity ODD); IIC, SPI, LIN, CAN in HEX (16:18-16:25); I2S (IIS), Manchester (MANChester) and SENT in HEX (16:27-16:38). Each answered a `<protocol>,...;` header line and the records parsed in decode_results.py. The code checks exactly this state: those protocol and format pairs, decode and the bus on, the protocol selected, the source channels on, the CAN signal type read, the trigger status stop or fstop (every read followed `:TRIG:STOP`); it does not check settings that were in force and shape the reply (IIC RWBit, SENT LENGth, Manchester STARt and BITorder), and FStop was never the status of an observation (see the query.decode_result.* rows). "
                               "BUS 2 (2026-12-10 13:01-13:03, one unit, `:DECode:BUS2:RESult?`, same state with bus 2 ON): UART in HEX with parity NONE (19200 8N1, `uart,rx,rx_err;\\n0x41,;\\n0x62,;\\n0x23,;\\n0x37,;\\nuart,tx,tx_err;` and the same four on tx), "
                               "IIC, SPI and CAN in HEX (the same text as bus 1 on the same capture); the tool allows exactly those pairs on bus 2, UART only with parity NONE read right before. Bus 1 UART HEX stays refused. "
                               "CAN FD AND FLEXRAY, BUS 1 ONLY, HEX (2026-12-10 14:39-15:08, one unit, `:DECode:BUS1:RESult?` through a one-query probe, not through this tool, the same state: decode ON, bus 1 ON, "
                               "that protocol selected, source C1 on, acquisition stopped, every reply read with `*IDN?` answering and the error queue empty; frames from a bit-banged ESP32 generator checked offline, no "
                               "external reference vector): CAN FD answered `canfd,id,brs,esi,length,data,crc,ack;` and a row of ten cells and `1,0x7F` (frames 1 to 20 bytes, with and without bit-rate switching, "
                               "decoded as sent at nominal 100 kbit/s without switching, and with switching at nominal 1 Mbit/s with data 2 Mbit/s and with 5 Mbit/s); FlexRay answered "
                               "`flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;` and a row of nine cells (5 Mbit/s, 2 to 8 payload bytes decoded in full, a 240-byte frame came back cut, other ids and cycles, a null frame, sync and startup bits). A wrong CRC "
                               "(CAN FD, FlexRay header, FlexRay frame) was shown as received and not marked. Parsed only for the full rows seen; partial rows, the CAN FD constant garbage record and cut rows come back "
                               "raw with a note. Bus 2 for these two was NEVER read and is refused (query.decode_result.other_bus)"),
    "query.decode_result.other_bus": ("unverified", ":DECode:BUS2:RESult? for a protocol and number format pair other than UART, IIC, SPI and CAN in HEX (UART with parity NONE): never sent (FlexRay and CAN FD were read on bus 1 only)"),
    "query.decode_result.other_protocol": ("unverified", ":DECode:BUS<n>:RESult? for MIL-STD-1553: never sent (not tried: no frame could be generated with confidence). FlexRay and CAN FD were read on bus 1 on 2026-12-10"),
    "query.decode_result.other_format": ("unverified", ":DECode:BUS<n>:RESult? with a number format other than the one seen for the protocol: never sent (UART only in ASCii; IIC, SPI, LIN, CAN, CAN FD, FlexRay, I2S, Manchester and SENT only in HEX; IIC also answered with DECimal and ASCii, but only the cut address `160(W) A` and `0xA0(W) A`, no complete frame)"),
    "query.decode_result.running": ("unverified", ":DECode:BUS<n>:RESult? with the acquisition running: the tool does not send it (the bus 1 queries were made with it stopped). The one read made with it running (bus 2 UART, by probe, not by the tool, 2026-12-10 13:00:52, `Trig'd`) gave the same text as the read after the stop; no cause is claimed, the gate stays"),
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

# the known-hang rows of the status page (its legend says "see the note")
NOTES[("trigger.pattern", "input")] = ("a set of 20 comma-separated X/L/H values was followed by USB write timeouts "
                                       "(docs/protocol-notes.md, \"Second event\")")
NOTES[("trigger.delay", "source")] = ("takes the same list as trigger.pattern input; never sent as a set, denied by analogy "
                                      "(docs/protocol-notes.md, \"Second event\")")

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
    why = ("not verified live in this state or with this value" if note else
           "implemented from the programming guide, never sent to the instrument")
    return (f"{cid}: unverified on this firmware ({why}): refused until it has been verified live"
            + (f". What is known: {note}" if note else ""))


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
first use of a new value carries a caution. `(index 1 only)`, `(index 1,2 only)`, `(index 1,2,3,4 only)`: only the listed decode buses / math functions (the others were never sent). **unverified**:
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

# 2026-12-09, one unit: `:TRIG:EDGE:HOLD TIME` and `:TRIG:EDGE:HOLD OFF` were each sent live, but the row stayed UNVERIFIED until the 15:10:41 sweep below (which verifies all three values and replaces this note): this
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

# The math operations SET on this unit: all 22 of the guide (F1 by 2026-12-09 15:29:58, F2-F4 on 2026-12-10). surface.math_config refuses any
# other value through the math.operation.other_values row.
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
_observed("trigger.flexray", "frame_compare", "ANY", "EQUAL")  # the text sent was `EQUAL` (the unit reads back `EQUal`)
_observed("trigger.flexray", "frame_repetition", "1", "2")
_sweep("trigger.canfd", {"bauddata", "baudnominal", "condition", "dat2", "data", "ftype", "id", "idlength", "source", "threshold"},
       "verified (one unit, 2026-12-09 15:46:01-15:46:14, CANFd selected, each read back); enum-like fields allow only what was set: bauddata `5Mbps` and `10Mbps`, "
       "baudnominal `100kbps` (the only value written on the TRIGGER: the found value written back; 500kbps was rejected with -224 at 15:46:09; the decode setter took more values on 2026-12-10, see decode.canfd), condition ID and STARt, ftype CAN and BOTH, "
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
    _sweep(_g, _ks, _search_note + ". The limit and the time limits tupper and tlower have their own notes (2026-12-10 widened them; search.time_limit.other_limit)")
    _observed(_g, "limit", "LESSthan", "GREATerthan")  # widened below (2026-12-10)
for _g, _k in (("search.slope", "slope"), ("search.interval", "slope"), ("search.pulse", "polarity"), ("search.runt", "polarity")):
    _sweep(_g, {_k}, "verified (one unit, 2026-12-09 15:32:25-15:33:01) but the unit READS BACK THE OPPOSITE of the value written (RISing reads FALLing, POSitive reads "
                     "NEGative, and the reverse; checked repeatedly, not a toggle or a lag; the EDGE slope is not inverted; cause unknown): the tool maps the read-back "
                     "for exactly these four fields, says so in the result and keeps the raw read-back (`raw_readback`)")
CMDS["search.time_limit.other_limit"] = ("unverified", "search tlower/tupper under a limit mode other than LESSthan (INNer, OUTer, GREATerthan): never sent as a time field")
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
# bus 1, 2026-12-09 15:39-15:40: bauddata 5Mbps and 10Mbps, baudnominal 100kbps (the found value); 2026-12-10 14:54-15:02 (live-fd-flexray-1210-part2.md, Part A, long header spelling
# `:DECode:BUS1:CANFd:BAUDNominal <v>` / `:DECode:BUS1:CANFd:BAUDData <v>`, decode ON, bus 1 ON, CAN FD selected, each value read back equal): nominal 1Mbps, 250kbps, 50kbps, 25kbps, 10kbps,
# 100kbps; data 2Mbps, 500kbps, 1Mbps, 8Mbps, 5Mbps (10Mbps read back equal in the run of 14:46). The nominal 500kbps answered -224 (`Illegal parameter value`) and the value stayed 50kbps: refused.
# Bus 2 (2026-12-10) took bauddata 5Mbps (found 10Mbps) only, see OBSERVED_VALUES_INDEX below; the nominal baud was never tried on bus 2.
_observed("decode.canfd", "bauddata", "5Mbps", "10Mbps", "2Mbps", "500kbps", "1Mbps", "8Mbps")
_observed("decode.canfd", "baudnominal", "100kbps", "1Mbps", "250kbps", "50kbps", "25kbps", "10kbps")
_observed("decode.iis", "annotate", "LEFT", "ALL")
_observed("decode.iis", "avariant", "LJ", "I2S")
_observed("decode.sent", "format", "FSIGnal", "NIBBles")
NOTES[("decode.can", "baud")] = _dec + ". Needs the unit token (`100kbps`, `50kbps`): a bare number answered -224"
NOTES[("decode.flexray", "baud")] = _dec + ". Needs the unit token (`10Mbps`, `5Mbps`): a bare number answered -224"
_FD_BAUD = ("; bus 1 on 2026-12-10 14:54-15:03 (decode ON, bus 1 ON, CAN FD selected, each value set and read back equal, error queue empty, unit alive; values sent in the spelling shown, "
            "long header spelling `:DECode:BUS1:CANFd:BAUD...`)")
NOTES[("decode.canfd", "bauddata")] = (_dec + ". Needs the unit token: a bare number answered -224. Bus 1 values set and read back: `5Mbps`, `10Mbps` (2026-12-09), `2Mbps`, `500kbps`, `1Mbps`, `8Mbps` and "
                                       "`5Mbps` again (2026-12-10 14:54:24-14:57:40)" + _FD_BAUD + ". Bus 2: `5Mbps` and the found `10Mbps` only")
NOTES[("decode.canfd", "baudnominal")] = (_dec + ". Needs the unit token: a bare number answered -224. Values set and read back: `100kbps` (the found value, 2026-12-09), `1Mbps`, `250kbps`, `50kbps`, "
                                          "`25kbps`, `10kbps` and `100kbps` again (2026-12-10 14:54:32-14:57:40)" + _FD_BAUD + ". REFUSED BY THE UNIT: `500kbps` answered -224 `Illegal parameter value` "
                                          "(14:54:33) and the value stayed `50kbps`; it is not in the guide's nominal list (10k, 25k, 50k, 100k, 250k, 1M) and the tool never sends it. "
                                          "The earlier note that only `100kbps` works was wrong: the earlier runs had written only the found value and `500kbps`")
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
                                         "MANChester": "HEX", "SENT": "HEX",
                                         # 2026-12-10 14:39-15:08 (live-fd-flexray-1210.md and -part2.md, `:DECode:BUS1:RESult?`, decode ON, bus 1 ON, that protocol selected, source C1
                                         # on, acquisition stopped, format HEX): CAN FD and FlexRay, bus 1 only
                                         "CANFd": "HEX", "FLEXray": "HEX"}
# Bus 2 (2026-12-10 13:00-13:03, live-probe-results-1210b, `:DECode:BUS2:RESult?` through probe.py, decode ON, bus 2 ON, that protocol selected, acquisition stopped, every
# source channel on): UART in HEX with parity NONE (19200 8N1), IIC, SPI and CAN in HEX. The replies of IIC, SPI and CAN were identical to the bus 1 replies; the UART reply is
# the same layout with `0xNN` tokens. Bus 1 is NOT widened: UART HEX on bus 1 is still refused (query.decode_result.other_format).
DECODE_RESULT_FORMATS_BUS2: dict[str, str] = {"UART": "HEX", "IIC": "HEX", "SPI": "HEX", "CAN": "HEX"}
# THE ONE TABLE of what the decode result may be read as over the LAN socket (protocol in the driver's canonical spelling, bus). Over a socket the
# end of the reply is found with a sentinel `*IDN?` behind it (`SocketTransport.query_lf_result`), observed on 2026-12-11 for exactly these pairs, one unit,
# decode ON, the bus ON, the protocol selected, acquisition stopped, the LAN reply byte-identical to the USB reply (10 of 10 per case) and the sentinel
# answered after the complete result in every trial:
#   bus 1 UART (ASCii), IIC, SPI, CAN (CANH) in HEX: live-lan-probe3 A3, 200 of 200;
#   bus 1 LIN, Manchester, SENT, I2S, CAN FD (no bit-rate switch), FlexRay (5 Mbit/s) and bus 2 UART (HEX, parity NONE), IIC, SPI, CAN (CANH), each populated,
#   empty and long: live-lan-probe4 B1, 640 of 640 together with the stopped and running UART/CAN cases (the report states the number format only for UART).
# NOT in it, so refused over LAN with the result query not sent: bus 2 LIN, I2S, Manchester, SENT, CAN FD and FlexRay (not run), MIL-STD-1553 (never read).
# `Scope.query_lf_result` enforces it from the unit's own state right before the query (`SurfaceMixin._lan_decode_gate`: the table, the number format
# of DECODE_RESULT_FORMATS (bus 1) or DECODE_RESULT_FORMATS_BUS2, UART on bus 2 with parity NONE, CAN signal CANH, status exactly Stop), so
# `allow_unverified` cannot widen it. To lift one, add its (protocol, bus) here AFTER a live run has covered it, and say so in docs/protocol-notes.md.
DECODE_RESULT_LAN: frozenset[tuple[str, int]] = frozenset(
    {(p, 1) for p in ("UART", "IIC", "SPI", "CAN", "LIN", "MANChester", "IIS", "SENT", "CANFd", "FLEXray")} | {(p, 2) for p in ("UART", "IIC", "SPI", "CAN")})
# The total wait for the sentinel over LAN (`decode_result`; USB keeps its 10 s read timeout). One bus-2 UART reply took 8104 ms to its first byte (complete
# and correct, cause not established; the only reply in 1360 over 0.6 s), which a 10 s deadline passes with 1.9 s to spare: 30 s leaves about 3.7 times
# that. A caller's shorter timeout is still honoured and fails closed (`DecodeResultIncomplete`), never as a truncated result.
DECODE_RESULT_LAN_TIMEOUT_S = 30.0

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
# the unit takes one 0, 1 or X per bit, comma separated, in wire order (MSB first for 0xA5). 2026-12-09 three lists were accepted: `1,0,1,0,0,1,0,1`
# (fired on MOSI 0xA5, not with TTYPe MISO), `1,1,1,1,1,1,1,1` (did not fire) and `X,X,X,X,X,X,X,X` (accepted, not fire-tested). Refused by the unit: `1`, `X`,
# `0,1`, `1,1`, `1,X` (-200), `10100101`, `165`, `0xA5`, `A5`, `7,1`, `8,1`, `2,0` (-224). There is no read-back (`DATA?` gets no reply and no error).
# 2026-12-10 a live sweep (22 pattern sets, 91 bytes, see the NOTES row) showed every list of eight 0/1/X values firing on its match byte only, so any such
# list is sent (list index 0 = first bit on the wire); a list of another length is still refused.
VERIFIED["trigger.spi"].add("data")
CMDS["trigger.spi.data.other_state"] = ("unverified", ":TRIGger:SPI:DATA with the trigger type not SPI, or DLENgth not 8, read before any write of the call and again just before the "
                                        "data is sent (and a dlength of the same call other than 8, or a type selected in the same call without dlength 8): never sent (the lists "
                                        "were observed with the SPI type selected and DLENgth 8; with another type every setter of the type answered -200)")
BIT_LIST_LENGTH: dict[tuple[str, str], int] = {("trigger.spi", "data"): 8}  # a list of exactly this many values, each 0, 1 or X
NOTES[("trigger.spi", "data")] = ("verified for any list of eight values, each 0, 1 or X, comma separated, with the trigger type SPI selected and DLENgth 8. 2026-12-09 16:27-16:38: "
                                  "`1,0,1,0,0,1,0,1` fired on MOSI 0xA5 and not on TTYPe MISO, `1,1,1,1,1,1,1,1` did not fire, `X,X,X,X,X,X,X,X` was accepted. 2026-12-10 "
                                  "(live SPI sweep, 22 pattern sets, 91 bytes sent, each pattern fired only on its match byte, error queue empty after every set): twelve fixed patterns, six fully specified "
                                  "(`0,0,0,0,0,0,0,0`, `0,1,0,1,1,0,1,0`, `1,1,1,1,0,0,0,0`, `0,0,0,0,1,1,1,1`, `1,0,0,0,0,0,0,1`, `0,0,1,1,1,1,0,0`) and six with X (`1,X,X,X,X,X,X,X`, "
                                  "`X,X,X,X,X,X,X,1`, `1,X,0,X,0,X,0,X`, `X,1,X,0,X,1,X,0`, `1,0,1,0,X,X,X,X`, `X,X,X,X,0,1,0,1`), and ten random ones (seed 1210: five fully specified, five "
                                  "with X). List index 0 is the FIRST bit on the wire (MSB first on that bus: `1,1,1,1,0,0,0,0` fired on 0xF0, not on 0x0F). The tool "
                                  "always sends upper-case X (lower-case input is normalised; the unit also took `1,x,0,x,0,x,0,x`, but that is not what is sent). Any other length "
                                  "is refused (the unit refused a single value, `0,1`, `1,1`, `1,X`, and the forms `10100101`, `165`, `0xA5`, `A5`, `7,1`, `8,1`, `2,0`; no other "
                                  "length was accepted). There is NO read-back (`DATA?` gets no reply and no "
                                  "error), so `applied` is None. Gate: the tool refuses before any write when the call gives a dlength other than 8, selects the SPI type without dlength 8, or (type already SPI, no dlength in the call) the unit reads DLENgth other than 8; it reads the type and DLENgth again just before the data, and a refusal at that point says what the call already sent")


# ----------------------------------------------------------------------------------------------------------------------
# 2026-12-10 live sweep, part 1 (one unit; probes C1..C4 on idle ESP32 pins; each field set to ONE new value, read back, the found value written back;
# every set followed by an error-queue read and a liveness query: error queue empty, nothing hung). Trigger setters that had been verified by a
# same-value write only now carry a new value. State of each observation: the trigger type SELECTED (the tool selects it first), the limit mode and
# the hold-off mode as listed per row. Evidence file: live-probe-results-1210.md, part 1.
# ----------------------------------------------------------------------------------------------------------------------
HOLD_MODES = ("OFF", "EVENts", "TIME")

# Hold-off fields seen applied only after the hold-off mode was set to the matching mode (found OFF, EVENts or TIME written first; not tried in
# another mode): (group, key) -> hold-off modes under which the field was observed applied
HOLDOFF_OBSERVED: dict[tuple[str, str], tuple[str, ...]] = {}
for _g in ("trigger.window", "trigger.interval", "trigger.dropout", "trigger.runt", "trigger.nedge"):
    HOLDOFF_OBSERVED[(_g, "hldevent")] = ("EVENts",)
    HOLDOFF_OBSERVED[(_g, "hldtime")] = ("TIME",)

# Time limits observed applied (2026-12-10, interval/runt/shold tupper and interval tlower; 2026-12-09 runt and shold tlower under GREATerthan);
# the lower limit of runt, qualified and setup/hold was ACCEPTED BUT UNCHANGED under LESSthan (2026-12-10: 1.000E-07 sent, 2.00E-09 read back)
TIME_LIMIT_OBSERVED.update({
    ("trigger.interval", "tupper"): ("INNer",), ("trigger.interval", "tlower"): ("INNer",),
    ("trigger.runt", "tupper"): ("LESSthan",), ("trigger.runt", "tlower"): ("GREATerthan",),
    ("trigger.shold", "tupper"): ("LESSthan",), ("trigger.shold", "tlower"): ("GREATerthan",),
})

# The qualified trigger: an EDGE source equal to the qualifier source is accepted without error and ignored (2026-12-09 15:43:36, and 2026-12-10: ESource C1
# restore ignored while QSource read C1), but the QUALIFIER source set equal to the edge source applied (2026-12-10: QSource C3 over ESource C3 read back C3).
# So only a write of the key named here is refused when it would equal its partner; the other key of the pair may equal it.
PARTNER_ONE_WAY: dict[str, str] = {"trigger.qualified": "esource"}

_STATE_1210 = "(one unit, 2026-12-10, {t} selected, each new value read back, the found value written back, error queue empty, unit alive)"
_HOLD_1210 = ("; the hold-off mode was set first (EVENts for the event count, TIME for the time, found OFF) and put back, so the tool sends it only with the "
              "hold-off mode read as that mode just before (trigger.holdoff.other_mode)")
_SRC_1210 = "; C3 set (found C1) and C1 written back, other channels that are on by extension (never sent)"
_THR_1210 = ("; the new threshold was already a multiple of 1/60 V and read back exactly: no TRIGGER threshold was seen stored off that step (only DECODE thresholds were, at 1 V/div), "
             "so the tool compares a trigger threshold exactly and a read-back that differs is reported as it is")
# group -> key -> what was set (new value and found value)
_NEW_1210: dict[str, dict[str, str]] = {
    "trigger.video": {"lcnt": "301 (found 300)", "level": "-1.2 V (found -1.5)", "line": "2 (found 1)", "source": "C3 (found C1)" + _SRC_1210},
    "trigger.window": {"hldevent": "2 (found 1)" + _HOLD_1210, "hldtime": "1e-6 (found 8e-8)" + _HOLD_1210, "hlevel": "0.3833 V (found 0.0833)",
                       "llevel": "-0.2833 V (found 0.0167)", "source": "C3 (found C1)" + _SRC_1210},
    "trigger.interval": {"hldevent": "2 (found 1)" + _HOLD_1210, "hldtime": "1e-6 (found 8e-8)" + _HOLD_1210, "level": "0.3 V (found 0)",
                         "source": "C3 (found C1)" + _SRC_1210, "tupper": "2e-3 (found 1.1e-3) under limit INNer", "tlower": "1e-7 (found 9e-4) under limit INNer"},
    "trigger.dropout": {"hldevent": "2 (found 1)" + _HOLD_1210, "hldtime": "1e-6 (found 8e-8)" + _HOLD_1210, "level": "0.3 V (found 0)",
                        "source": "C3 (found C1)" + _SRC_1210, "time": "3e-4 (found 2e-9)"},
    "trigger.runt": {"hldevent": "2 (found 1)" + _HOLD_1210, "hldtime": "1e-6 (found 8e-8)" + _HOLD_1210, "hlevel": "0.3 V (found 0)", "llevel": "-0.35 V (found -0.05)",
                     "source": "C3 (found C1)" + _SRC_1210, "tupper": "2e-3 (found 2e-9) under limit LESSthan"},
    "trigger.qualified": {"elevel": "0.3 V (found 0)", "esource": "C3 (found C1, qualifier source C1)" + _SRC_1210, "qlevel": "0.3 V (found 0)",
                          "qsource": "C3 (found C1)" + _SRC_1210, "tupper": "2e-3 (found 2e-9) under limit LESSthan", "type": "STATE_DLY,HIGH (found STATE_DLY,LOW)"},
    "trigger.nedge": {"source": "C3 (found C1)" + _SRC_1210, "idle": "1e-6 (found 8e-9)", "edge": "2 (found 1)", "level": "0.3 V (found 0)",
                      "hldtime": "1e-6 (found 8e-9)" + _HOLD_1210, "hldevent": "2 (found 1)" + _HOLD_1210},
    "trigger.shold": {"csource": "C3 (found C1)" + _SRC_1210, "cthreshold": "0.3 V (found 0)" + _THR_1210, "dthreshold": "0.3 V (found 0)" + _THR_1210,
                      "tupper": "2e-3 (found 2e-9) under limit LESSthan"},
    "trigger.iic": {"address": "82 (found 81)", "dat2": "100 (found 256)", "data": "100 (found 256)", "dlength": "2 (found 12)",
                    "sclsource": "C3 (found C1)" + _SRC_1210, "sclthreshold": "1.95 V (found 1.65)" + _THR_1210, "sdathreshold": "1.95 V (found 1.65)" + _THR_1210},
    "trigger.spi": {"clkthreshold": "1.95 V (found 1.65)" + _THR_1210, "csthreshold": "1.95 V (found 1.65)" + _THR_1210, "cstype": "CS (found NCS)",
                    "dlength": "16 (found 8)", "misothreshold": "1.95 V (found 1.65)" + _THR_1210, "mosithreshold": "1.95 V (found 1.65)" + _THR_1210,
                    "ncsthreshold": "1.95 V (found 1.65)" + _THR_1210},
    "trigger.uart": {"baud": "`9600` read back `9600bps` (found `19200bps`)", "data": "99 (found 98)", "dlength": "7 (found 8)",
                     "rxsource": "C3 (found C1)" + _SRC_1210, "rxthreshold": "1.95 V (found 1.65)" + _THR_1210, "stop": "2 (found 1)"},
    "trigger.lin": {"baud": "`9600bps` (found `19200bps`)", "dat2": "100 (found 256)", "data": "100 (found 256)", "error_dlength": "3 (found 4)", "error_id": "5 (found 0)",
                    "id": "32 (found 17)", "source": "C3 (found C1)" + _SRC_1210, "threshold": "1.95 V (found 1.65)" + _THR_1210},
    "trigger.can": {"baud": "`100kbps` (found `50kbps`)", "dat2": "100 (found 256)", "data": "100 (found 256)", "id": "292 (found 291)",
                    "source": "C3 (found C1)" + _SRC_1210, "threshold": "1.95 V (found 1.65)" + _THR_1210},
}
for _g, _keys in _NEW_1210.items():
    for _k, _what in _keys.items():
        VERIFIED.setdefault(_g, set()).add(_k)
        NOTES[(_g, _k)] = f"verified with a new value {_STATE_1210.format(t=_g.split('.')[1].upper())}: {_what}"
# enum-like text fields: only the values that were set and read back
_observed("trigger.spi", "cstype", "CS", "NCS")
_observed("trigger.uart", "baud", "19200", "9600")  # the tool sends the bare number; the unit answers `9600bps`
_observed("trigger.uart", "stop", "2", "1")
_observed("trigger.lin", "baud", "9600bps", "19200bps")
_observed("trigger.can", "baud", "100kbps", "50kbps")
_observed("trigger.qualified", "type", "STATE_DLY,LOW", "STATE_DLY,HIGH")
# the SPI clock source was not in the sweep: it stays a same-value write (NOTES keep the earlier text)

NOTES[("trigger.runt", "tlower")] = ("verified under limit GREATerthan only (one unit, 2026-12-09 15:24:38, results file: 1E-6 read back, levels 5.0/1.0, trigger fired). "
                                     "Under LESSthan 1.000E-07 was ACCEPTED WITHOUT ERROR AND NOT APPLIED (2026-12-10: read back 2.00E-09, unchanged, upper limit 2e-3 set before); "
                                     "the tool reads the limit first and refuses the setter under any other limit (trigger.time_limit.other_limit)")
NOTES[("trigger.shold", "tlower")] = ("verified under limit GREATerthan only (one unit, 2026-12-09 15:45:14: 5e-7 then 2e-9 read back). Under LESSthan 1.000E-07 was ACCEPTED "
                                      "WITHOUT ERROR AND NOT APPLIED (2026-12-10: read back 2.00E-09, unchanged); the tool reads the limit first and refuses the setter under "
                                      "any other limit (trigger.time_limit.other_limit)")
NOTES[("trigger.qualified", "tlower")] = ("verified under limit GREATerthan only (one unit, 2026-12-09 15:43:49: 5e-7 then 2e-9 read back). Under LESSthan it was ACCEPTED "
                                          "WITHOUT ERROR AND NOT APPLIED (2026-12-09 15:43:38 with 5e-7 and 2026-12-10 with 1e-7: read back 2.00E-09, unchanged); the tool reads "
                                          "the limit first and refuses the setter under any other limit (trigger.time_limit.other_limit)")
NOTES[("trigger.qualified", "tupper")] = NOTES[("trigger.qualified", "tupper")] + "; refused under any other limit (trigger.time_limit.other_limit)"
NOTES[("trigger.qualified", "esource")] = ("verified with a new value (one unit, 2026-12-09 15:43:36 and 2026-12-10, QUALified selected): C2 and C3 set and read back. An edge "
                                           "source EQUAL to the qualifier source is accepted without error and IGNORED (read back unchanged; 2026-12-10: `ESource C1` with "
                                           "QSource C1 read back C3): the tool refuses that before sending. Other channels that are on by extension (never sent)")
NOTES[("trigger.qualified", "qsource")] = ("verified with a new value (one unit, 2026-12-09 15:43:37 and 2026-12-10, QUALified selected): C2, C3 and C1 set and read back. The "
                                           "qualifier source MAY be set equal to the edge source (2026-12-10: `QSource C3` over `ESource C3` read back C3, applied; and the hand restore `QSource C1` over `ESource C1` read back C1: two observations); "
                                           "an edge source equal to it is ignored, see esource. Other channels that are on by extension (never sent)")
NOTES[("trigger.uart", "txthreshold")] = ("verified with a new value (one unit, 2026-12-10, UART selected): 5.0 V applied (read back 5.00E+00, found 5.60E+00, 5.60 written back); "
                                          "5.9 V was ACCEPTED WITHOUT ERROR AND NOT APPLIED (read back 5.60E+00, unchanged, rx threshold unchanged at 1.65): the unit applied 5.0 and "
                                          "the found 5.6 and did not apply 5.9; the cause is not established. A value that reads back unchanged is reported as not applied"
                                          + _THR_1210)
# (group, key) -> the cause text of a "NOT applied" result, where the generic one ("the feature is off, or another mode is selected") is not what was observed
NOT_APPLIED_NOTES: dict[tuple[str, str], str] = {
    ("trigger.uart", "txthreshold"): "the UART trigger was selected; 5.9 V was accepted and left unchanged on 2026-12-10 (5.0 and the found 5.6 applied); the cause is not established",
}
CMDS["trigger.holdoff.other_mode"] = ("unverified", "hldevent of the window, interval, dropout, runt and nedge triggers with the hold-off mode not EVENts, and hldtime with "
                                      "the hold-off mode not TIME (read just before, or read back after this call's own hold-off write): never sent (each was set after the "
                                      "hold-off mode was set to the matching mode, 2026-12-10)")
CMDS["trigger.time_limit.other_limit"] = ("unverified", "tlower/tupper of the interval, runt, qualified, setup/hold, pattern and delay triggers under a limit mode other than the "
                                          "one the field was observed applied under (interval tlower and tupper: INNer; runt, setup/hold and qualified tlower: GREATerthan; "
                                          "their tupper, and the delay and pattern fields as in their rows: LESSthan; the pattern trigger's tupper was never applied); the lower "
                                          "limit of runt, qualified and setup/hold under LESSthan was accepted and NOT applied (2026-12-10): never sent")


# ----------------------------------------------------------------------------------------------------------------------
# 2026-12-10 live sweep, part 2: decode bus 2 (one unit; decode ON, bus 2 ON, that protocol selected on bus 2, bus 1 OFF; each field set to one new value,
# read back, the found value written back; error queue empty and unit alive after every set). Evidence file: live-probe-results-1210.md, part 2.
# ----------------------------------------------------------------------------------------------------------------------
_DEC_BUS2_FIELDS: dict[str, tuple[str, ...]] = {
    "decode.iic": ("rwbit", "sclsource", "sclthreshold", "sdasource", "sdathreshold"),
    "decode.spi": ("bitorder", "clksource", "clkthreshold", "cssource", "csthreshold", "cstype", "dlength", "latchedge", "misosource", "misothreshold",
                   "mosisource", "mosithreshold", "ncssource", "ncsthreshold"),
    "decode.uart": ("baud", "bitorder", "dlength", "idle", "parity", "rxsource", "rxthreshold", "stop", "txsource", "txthreshold"),
    "decode.can": ("baud", "signal", "source", "threshold"),
    "decode.lin": ("baud", "source", "threshold"),
    "decode.flexray": ("baud", "source", "threshold"),
    "decode.canfd": ("bauddata", "source", "threshold"),  # baudnominal was NOT tried on bus 2
    "decode.iis": ("annotate", "avariant", "bclksource", "bclkthreshold", "bitorder", "dlength", "dsource", "dthreshold", "latchedge", "lch", "sbit",
                   "wssource", "wsthreshold"),
    "decode.m1553": ("lthreshold", "source", "uthreshold"),
    "decode.sent": ("source", "threshold", "format", "clock", "tolerance", "idle", "length", "crc", "ppulse"),
    "decode.manchester": ("source", "threshold", "baud", "polarity", "idle", "ibits", "start", "ssize", "hsize", "tsize", "wsize", "dsize", "display", "bitorder"),
}
_DEC_BUS2 = ("; BUS 2 (one unit, 2026-12-10, decode ON, bus 2 ON, this protocol selected on bus 2, bus 1 OFF, each new value read back and the found value written "
             "back, error queue empty, unit alive)")
_DEC_BUS2_SRC = "; the source was set to C3 (found C1) and written back, other channels that are on by extension (never sent)"
_DEC_BUS2_THR = ("; thresholds were set to 0.5, 0.71, 0.433, 0.3 or 0.11 V with every channel that was on at 1 V/div and read back within one storage step of about 1/60 V (the stored "
                 "values of the found 0.41 V could not be written back: every restore read 0.417; the cause is not established). The tool compares a decode threshold read-back with "
                 "a tolerance of half a step (0.0083 V, plus a fixed 0.0005 V) only while every channel that is on reads 1 V/div (read when a difference needs it), and reports both values")
for _g, _keys in _DEC_BUS2_FIELDS.items():
    VERIFIED_INDEX[_g] = {1, 2}
    for _k in _keys:
        _old = NOTES.get((_g, _k), "")
        _old = (_old.replace("BUS 1 ONLY (bus 2 fields were never set)", "bus 1 (2026-12-09) and bus 2 (2026-12-10, below)")
                    .replace("a threshold is quantised by the unit (0.41 reads 4.17E-01)", "a threshold was stored in steps of about 1/60 V (0.41 read back 0.417; "
                             "the cause is not established)"))
        if (_g, _k) == ("decode.can", "signal"):
            _old = _old.replace("BUS 1 ONLY.", "Bus 1 (2026-12-09) and bus 2 (CANL set, CANH written back, 2026-12-10).")
        NOTES[(_g, _k)] = _old + _DEC_BUS2 + (_DEC_BUS2_SRC if _k.endswith("source") else "") + (_DEC_BUS2_THR if _k.endswith("threshold") else "")
VERIFIED_INDEX_KEYS[("decode.canfd", "baudnominal")] = {1}
NOTES[("decode.canfd", "baudnominal")] = (NOTES[("decode.canfd", "baudnominal")].split("; BUS 2 (")[0]
                                           .replace("BUS 1 ONLY (bus 2 fields were never set)", "bus 1 only here")
                                           .replace("a threshold is quantised by the unit (0.41 reads 4.17E-01)", "thresholds were stored in steps of about 1/60 V")
                                           + "; BUS 1 ONLY: on bus 2 it was NOT tried (the 2026-12-10 bus 2 run skipped it because only the found value had been seen accepted on 2026-12-09)")
NOTES[("decode.uart", "rxthreshold")] = ("verified on bus 1 UART with 1.65 V (one unit, 2026-12-09 13:05, decode and bus ON, both sources C1): setting the rx threshold ALSO changed "
                                         "the tx threshold (both read 1.65). Bus 2 (2026-12-10, UART selected on bus 2, bus 1 OFF, decode ON, bus 2 ON): rx 0.5 V read back 0.5 and the "
                                         "found 0.2 was written back; whether the tx threshold moved with it on bus 2 was not read")
NOTES[("decode.uart", "txthreshold")] = ("verified on bus 1 UART with 1.65 V (one unit, 2026-12-09 13:05, decode and bus ON, both sources C1): the read-back showed rx and tx both 1.65. "
                                         "Bus 2 (2026-12-10, UART selected on bus 2, bus 1 OFF, decode ON, bus 2 ON): tx 0.5 V read back 0.5 and the found 0.2 was written back")
NOTES[("decode.uart", "baud")] = NOTES[("decode.uart", "baud")] + (". Bus 2: `19200` read back `19200bps` and `9600` read back `9600bps` (retried by hand after a chooser "
                                                                    "that sent the found value `9600` first, which showed no change)")
# bus 2 protocol selection and number format (the protocol row keeps its bus 1 note)
NOTES[("decode.bus", "protocol")] = ("verified (one unit, 2026-12-09 15:37:52-15:40:41 and 2026-12-10): IIC, SPI, UART, CAN, LIN, FLEXray, CANFd, IIS, M1553, SENT, MANchester (the unit reads back "
                                     "`MANChester`) and A429 each read back equal on bus 1; `USB20` was accepted without error and read back A429 (NOT applied: refused). Bus 2 "
                                     "(2026-12-10, decode ON, bus 2 ON, bus 1 OFF): the same twelve each read back equal (A429 read back A429), then the found IIC was written back; USB20 was never sent on bus 2. "
                                     "`sds_decode` does not offer A429 (this driver has no settings and no result reading for it): only the library "
                                     "call `Scope.decode_config` selects it.")
VERIFIED_INDEX_KEYS[("decode.bus", "format")] = {1, 2}
OBSERVED_VALUES_INDEX: dict[tuple[str, str, int], tuple[str, ...]] = {
    # bus 2 only: the values of the multi-valued enums that were set and read back there
    ("decode.bus", "format", 2): ("BINary", "HEX"),
    ("decode.uart", "parity", 2): ("NONE", "ODD"),
}  # (iis annotate and avariant, sent format, spi cstype and the bauds are already limited on both buses by OBSERVED_VALUES)
NOTES[("decode.bus", "format")] = ("verified on bus 1 (earlier runs); bus 2 (2026-12-10, decode ON, bus 2 ON, bus 1 OFF): `HEX` set (found `BINary`) and `BINary` written back, each read back. "
                                   "Only BINary and HEX were set on bus 2: the other formats are refused there")
_observed("decode.lin", "baud", "19200", "9600", "19200bps", "9600bps")  # the union; per bus below
# bus 1 took the bare numbers (2026-12-09 15:39), bus 2 only the form with the unit token (2026-12-10): the spelling of the other bus was never sent there
OBSERVED_VALUES_INDEX[("decode.lin", "baud", 1)] = ("19200", "9600")
OBSERVED_VALUES_INDEX[("decode.lin", "baud", 2)] = ("19200bps", "9600bps")
# CAN FD data baud: bus 1 took six values (2026-12-09/10), bus 2 only `5Mbps` (found `10Mbps`, 2026-12-10): the other bus's values were never sent there. The nominal baud is bus 1 only (VERIFIED_INDEX_KEYS)
OBSERVED_VALUES_INDEX[("decode.canfd", "bauddata", 1)] = ("5Mbps", "10Mbps", "2Mbps", "500kbps", "1Mbps", "8Mbps")
OBSERVED_VALUES_INDEX[("decode.canfd", "bauddata", 2)] = ("5Mbps", "10Mbps")
# Values that WERE sent and that the unit refused: the refusal text of the tool says so instead of "never sent" ((group, key) -> lower-case value -> what happened)
REFUSED_BY_UNIT: dict[tuple[str, str], dict[str, str]] = {
    ("decode.canfd", "baudnominal"): {"500kbps": "it was sent on 2026-12-10 and the unit refused it with -224 `Illegal parameter value` (the value stayed 50kbps); the tool does not send it again"},
}
CMDS.pop("decode.protocol.bus2.other_values", None)
CMDS["decode.protocol.usb20"] = ("unverified", ":DECode:BUS<n>:PROTocol USB20: accepted without error and read back A429 (bus 1, 15:37:56, not applied); never retried and never sent on bus 2")
CMDS["decode.bus2.other_state"] = ("unverified", ":DECode:BUS2 ON|OFF or its protocol with decode OFF, read by the driver after this call's own switches: never sent (observed with decode ON, "
                                   "with bus 1 ON on 2026-12-09 15:40:40-15:40:41 and with bus 1 OFF on 2026-12-10)")
CMDS["decode.settings.other_state"] = ("unverified", "a decode protocol selection, number format or protocol setting with decode off or that bus off, read by the driver after this call's own "
                                       "on/off writes and just before the setter (all 50 bus-1 protocol sets, the twelve bus-2 protocol sets and all field sets of the sweeps were made with "
                                       "decode ON and that bus ON; the unit ignores decode settings while decode is off): never sent in any other state")
CMDS["query.decode_result.other_bus"] = ("unverified", ":DECode:BUS2:RESult? for a protocol and number format pair other than UART, IIC, SPI and CAN in HEX (UART with parity NONE): never sent "
                                         "(bus 2 was read in the 2026-12-10 run for exactly those four: see DECODE_RESULT_FORMATS_BUS2; FlexRay and CAN FD were read on bus 1 only)")


# ----------------------------------------------------------------------------------------------------------------------
# 2026-12-10 live sweep, part 3: math (one unit, F1 and F2 to F4 ON with the named operation selected, each field set to one new value, read back, the
# found value written back; error queue checked after every set, unit alive). Evidence file: live-probe-results-1210-math.md.
# ----------------------------------------------------------------------------------------------------------------------
OBSERVED_RANGES: dict[tuple[str, str], tuple[float, float]] = {}  # numeric setters limited to the range between the values that were set
RANGE_WHY: dict[tuple[str, str], str] = {}
VERIFIED["function"].update({"invert", "position", "scale", "source2", "label", "average_num", "integrate_gate", "integrate_offset", "eres_bits",
                             "interpolate_coef", "maxhold_sweeps", "minhold_sweeps"})
_ST = "(one unit, 2026-12-10, F1 ON, operation {op}, new value read back and the found value written back, error queue empty, unit alive)"
NOTES[("function", "invert")] = ("verified ON (found OFF) under operation ADD on F1 only " + _ST.format(op="ADD") + "; the setter was never tried under SUBTract, MULTiply "
                                 "or DIVision (the other operations under which the query answers) and is refused there (math.generic.other_operation)")
NOTES[("function", "label")] = "verified ON (found OFF) under operation ADD on F1 only " + _ST.format(op="ADD") + "; refused under any other operation (math.generic.other_operation)"
NOTES[("function", "position")] = ("verified 1.0 (found 0) under operation ADD on F1, F2, F3 and F4 (2026-12-10, each function ON, read back, found value written back); refused under any "
                                   "other operation (math.generic.other_operation)")
NOTES[("function", "source2")] = ("verified C2 (found C1) under operation ADD on F1, F2, F3 and F4 (2026-12-10, each function ON, read back, found value written back); other "
                                  "channels that are on by extension (never sent); refused under any other operation (math.generic.other_operation)")
NOTES[("function", "scale")] = ("verified on F1 under operation ADD only: 5E4 applied (found 1E5, read back 5.00E+04, written back 1.00E+05, 2026-12-10). 2E5 was ACCEPTED WITHOUT ERROR AND "
                                "NOT APPLIED (read back unchanged, error queue empty) on F1, F2, F3 and F4. The tool sends only values from 5E4 to 1E5 (the range between the two values "
                                "that were set and read back); F2-F4 scale was never applied (only 2E5 was tried there) and is refused (index rule); refused under any other operation "
                                "(math.generic.other_operation)")
OBSERVED_RANGES[("function", "scale")] = (5e4, 1e5)
RANGE_WHY[("function", "scale")] = "2E5 was accepted without error and read back unchanged on F1 to F4"
NOTES[("function", "average_num")] = ("verified on F1 under operation AVERage, only 4 and 16 (found 4: 16 applied, 4 written back; 2026-12-10). 8 was REFUSED by the unit with -224 (Illegal "
                                      "parameter value, read back 4): the tool allows 4 and 16 only")
_observed("function", "average_num", "4", "16")
NOTES[("function", "integrate_gate")] = "verified ON (found OFF) on F1 under operation INTegrate " + _ST.format(op="INTegrate")
NOTES[("function", "integrate_offset")] = "verified 0.1 (found 0) on F1 under operation INTegrate " + _ST.format(op="INTegrate")
NOTES[("function", "eres_bits")] = ("verified 1.0 (found 0.5) on F1 under operation ERES " + _ST.format(op="ERES") + "; only 1.0 and 0.5 were sent (0.5 as the restore). "
                                     "The tool accepts a number equal to one of them, sends it as `1.0` or `0.5`, and refuses any other value")
_observed("function", "eres_bits", "0.5", "1.0")
NOTES[("function", "interpolate_coef")] = "verified 5 (found 2) on F1 under operation INTErpolate, only 2 and 5 " + _ST.format(op="INTErpolate") + "; 10 and 20 were never set"
_observed("function", "interpolate_coef", "2", "5")
NOTES[("function", "maxhold_sweeps")] = "verified 1 (found 0) on F1 under operation MAXHold " + _ST.format(op="MAXHold")
NOTES[("function", "minhold_sweeps")] = "verified 1 (found 0) on F1 under operation MINHold " + _ST.format(op="MINHold")
NOTES[("function", "diff_dx")] = ("NOT verified: `:FUNCtion1:DIFF:DX 5` and `2` (found 4) were accepted without error and read back 4, unchanged, under operation DIFF (2026-12-10, F1 ON)")
NOTES[("function", "label_text")] = ("NOT verified: `:FUNCtion1:LABel:TEXT FA` (unquoted) answered -200 (Execution error) and the label stayed `\"F1\"` (2026-12-10). One QUOTED string was sent by "
                                     "accident (the sweep's generic restore wrote the found text `\"F1\"` back with its quotes): it was accepted, the error queue stayed empty and it read "
                                     "back `\"F1\"`. That does NOT lift the rule that `quote()` refuses quotes and that nothing sends quoted text; no new label text was ever applied")
NOTES[("function", "fft_reset")] = ("NOT verified: the bare `:FUNCtion1:FFT:RESET` was sent once under FFT (F1 ON, 2026-12-10): accepted, error queue empty, none of the 13 FFT fields read "
                                   "changed (they may already have been the defaults); no read-back exists")
# functions 2 to 4: the operations, source1 (as before), source2 and position under ADD, the FFT fields under FFT and the filter fields under FILTer
_MATH_F2_4 = ("source2", "position", "fft_span", "fft_hcenter", "fft_mode", "fft_points", "fft_rlevel", "fft_scale", "fft_search", "fft_search_excursion", "fft_search_porder",
              "fft_search_table", "fft_search_table_delta", "fft_search_table_frequency", "fft_search_threshold", "fft_unit", "fft_window", "filter_type", "filter_lfrequency",
              "filter_hfrequency")
for _k in _MATH_F2_4:
    VERIFIED_INDEX_KEYS[("function", _k)] = {1, 2, 3, 4}
    if _k not in ("source2", "position"):
        NOTES[("function", _k)] = (NOTES.get(("function", _k), "verified").replace("F1 only", "F1 on 2026-12-09")
                                   + "; F2, F3 and F4 (one unit, 2026-12-10, that function ON with " + ("FILTer" if _k.startswith("filter_") else "FFT")
                                   + " selected on it, each new value read back and the found value written back): the same setting on each of the three")
VERIFIED_INDEX_KEYS[("function", "operation")] = {1, 2, 3, 4}
NOTES[("function", "operation")] = ("verified for all 22 values on F1 (one unit, 2026-12-09: ADD, FFT and FILTer earlier; SUBTract 15:25:54; the 18 others 15:29:02-15:29:58) and on F2, F3 "
                                    "and F4 (2026-12-10: each of the 22 sent with that function ON and read back equal, then ADD written back and the function switched off), only while the "
                                    "function is ON (ignored while it is off). Each operation keeps its own source1")
for _k, _vals in (("fft_search", ("OFF", "PEAK")), ("fft_window", ("HAMMing", "HANNing")), ("filter_type", ("LPASs", "HPASs", "BPASs"))):
    for _n in (2, 3, 4):
        OBSERVED_VALUES_INDEX[("function", _k, _n)] = _vals  # the values set on F2-F4 (BPASs as the prerequisite of the high-pass frequency)
CMDS.pop("math.function2to4.other_settings", None)


# ----------------------------------------------------------------------------------------------------------------------
# 2026-12-10 live sweep, part 4: search modes, `SEARch:COPY`, advanced measurement items (one unit, search ON, mode named, each field set to a new value,
# read back, found value written back; error queue and liveness checked). Evidence file: live-probe-results-1210-math.md.
# ----------------------------------------------------------------------------------------------------------------------
for _g in ("search.slope", "search.pulse", "search.interval", "search.runt"):
    _observed(_g, "limit", "LESSthan", "GREATerthan", "INNer", "OUTer")  # INNer and OUTer were set as the state of the time-field rows (their own read-back is not listed)
    NOTES[(_g, "limit")] = (f"verified, LESSthan and GREATerthan (one unit, search ON, mode {_g.split('.')[1].upper()} selected, 2026-12-09 15:32:25-15:32:46, each read back and the found "
                            "value restored; channel sources C1-C4 that are on by extension). INNer and OUTer (2026-12-10): written as the state of the time-field rows and NEVER READ BACK "
                            "as a value in that run (the next query after each write was TUPPer?, which read 3.00E-09, changed from 2.00E-09; the time fields then applied under them). "
                            "The tool reads the limit back in its own result, so a limit that did not take shows there. The time fields follow search.time_limit.other_limit")
    for _k in ("tlower", "tupper"):
        NOTES[(_g, _k)] = (f"verified with new values (one unit, search ON, mode {_g.split('.')[1].upper()} selected, each value read back and the found value written back): under limit LESSthan "
                           "(2026-12-09, 1E-6 and 5E-7), GREATerthan (tlower 1E-7, tupper 3E-3, 2026-12-10), INNer and OUTer (tupper 3E-3; tlower 1E-7 only after tupper had been set to 2E-3). "
                           "The tool sends the upper limit first and refuses the lower limit under INNer and OUTer unless `tupper` is in the same call (written alone, read back, and the lower limit "
                           "only if the upper one applied and is above it). Under INNer and OUTer the unit read tupper 3.00E-09 where it read 2.00E-09 under LESSthan and GREATerthan "
                           "(observed; no cause was established)")
CMDS["search.time_limit.other_limit"] = ("unverified", "search tlower alone (no `tupper` in the call) under limit INNer or OUTer, and any time field under a limit mode that does not read as one of "
                                         "LESSthan, GREATerthan, INNer, OUTer: never sent (the lower limit under INNer and OUTer was set after tupper 2E-3 only). Search INTerval only, "
                                         "2026-12-10 13:03 (live-probe-results-1210b): the lower limit written first, below the stored upper limit, was applied under INNer and OUTer too; "
                                         "the tool still refuses a lone tlower there and sends tlower first only with both limits in the call")
_PAIR_1210B = ("SEARCH INTerval ONLY (one unit, 2026-12-10 13:03-13:04, search ON, mode INTerval, each write read back, error queue empty after every write; live-probe-results-1210b): the unit stores a "
               "SEPARATE (tlower, tupper) pair for each of the four limit modes, and writing `LIMit` swaps in that mode's pair (the pairs of the other modes stay): after `LIMit OUTer` the pair read "
               "2.00E-09 3.00E-09, after `LIMit INNer` 9.00E-04 1.10E-03 (the INNer pair kept), after `LIMit LESSthan` 2.00E-09 2.00E-09 and after `LIMit GREATerthan` 2.00E-09 2.00E-09. Under INNer and "
               "OUTer, with the stored pair in order: a down move written lower then upper applied (tlower 1.00E-05 over a stored 1.10E-03, then tupper 2.00E-05; steps 1-2, 17-18, 34-35 and 37-38), an up move "
               "written upper then lower applied (steps 3-4, 15-16, 19-20); INNer and OUTer were read back as limit values in this run; a tupper written BELOW the stored tlower was accepted without error and stored just above it (2.00E-05 written over 9.00E-04 read back 9.01E-04, "
               "one value; the rule at other values is not established); tlower then "
               "moved down on its own write and tupper stayed at 9.01E-04; a tupper 1E-9 above the stored tlower 2.00E-09 (3.00E-09) applied under INNer and OUTer (13:04:28-29); tlower written above the stored tupper (1.00E-05 over 3.00E-09) was accepted without error and NOT applied. "
               "Under LESSthan and GREATerthan the two limits are independent: tupper below tlower applied, no clamp. Search slope reads inverted in INTerval mode (known). "
               "The tool, with BOTH limits in a call under INNer or OUTer: writes the limit mode of the call (if any), reads the pair stored for the mode then in force, and writes tupper first "
               "when the new tupper is above the stored tlower, otherwise tlower first (tupper only if tlower read back as asked), so no state has the upper limit at or below the lower one; with "
               "ONE limit it keeps refusing when the call also changes the limit mode or the search mode (the stored partner is not knowable before the write: two calls work). Never sent: a "
               "value equal to the stored partner, a stored pair that is not in order under INNer or OUTer")
for _k in ("limit", "tlower", "tupper"):
    NOTES[("search.interval", _k)] = NOTES[("search.interval", _k)] + "; " + _PAIR_1210B
for _g, _k in (("search.slope", "hlevel"), ("search.slope", "llevel"), ("search.runt", "hlevel"), ("search.runt", "llevel")):
    NOTES[(_g, _k)] = (NOTES.get((_g, _k), "") + "; 2026-12-10: new values 0.3 V (SLOPe hlevel and llevel; RUNT hlevel 0.3, llevel -0.3) were read back. Raising the LOWER level above the UPPER one "
                       "drags the upper level along (SLOPe: `LLEVel 0.3` with both levels 0 left HLEVel at 0.3, and writing LLEVel 0 back did not undo it; with llevel -0.3 in RUNT nothing moved): the result "
                       "says so when the upper level moved without being written").lstrip("; ")
# advanced measurement items 1, 2 and 5 to 12 (measurement ON, mode ADVanced, statistics OFF; one unit, 2026-12-10, each set read back and the found value written back)
_ADV_OLD = ("By extension, never sent: items 1, 2 and 5-12 as setters (the item number is numeric, the driver allows 1-12), source1 C3 and C4 (any of C1-C4 that is on), "
            "types only the fifteen above (see the advanced.config.* rows)")
_ADV_NEW = ("2026-12-10 (measurement ON, mode ADVanced, one unit, each read back, error queue empty except as stated, the found value written back): items 1 and 2 type FREQ (found PKPK and OVSP; PKPK and "
            "OVSP were written back and read back), source1 C2 (found C1) and the item switched OFF and back ON; items 5 to 12 type FREQ (found ALL; ALL was written back and read back), "
            "source1 C2 (found `***`) and the item switched ON and back OFF. The found source `***` (no source) CANNOT be written back: `SOURce1 ***` answers -101 (Invalid character) twice, so "
            "items 5 to 12 read source1 C2 afterwards (they are OFF). The tool sends the types of ADV_SET_TYPES only (OVSP and ALL were written back as restores and are not added). By extension, never sent: source1 C3 and C4 "
            "(C1 and C2 were set; any of C1 to C4 that is on is allowed), see the advanced.config.* rows")
_old = CMDS["advanced.config"]
CMDS["advanced.config"] = (_old[0], _old[1].replace(_ADV_OLD, _ADV_NEW))
assert _ADV_NEW in CMDS["advanced.config"][1]
VERIFIED["search"].add("copy")
_observed("search", "copy", "FROMtrigger")
NOTES[("search", "copy")] = ("verified ONLY as observed (one unit, 2026-12-10, the same result twice: the script ran twice by accident): `SEARch:COPY FROMtrigger` with search ON, search mode EDGE and "
                             "trigger type EDGE was accepted, the error queue stayed empty and the search EDGE LEVEL changed from 0 to 1.65 V (the trigger level). The state read before was: search EDGE "
                             "source C1, slope RISing, level 0; trigger EDGE source C1, level 1.65 V (the trigger slope was NOT read in the run; the bench's trigger slope was RISing before). Search "
                             "source and slope read unchanged after it. There is no read-back for the command; the tool reads the search EDGE source, slope and level and the trigger EDGE source and "
                             "slope right before and the search ones after, and reports all of them. It sends the command only when the trigger source equals the search source and both slopes read "
                             "RISing (the observed state was source C1; another channel equal on both is allowed by extension, never sent); with any other source or slope the effect was never observed. `TOTRigger` and `CANCel` were never sent; `copy` is sent alone in its "
                             "call and only in that state (search.copy.other_state)")
CMDS["search.copy.other_state"] = ("unverified", ":SEARch:COPY with search off, the search mode not EDGE, the trigger type not EDGE, the trigger EDGE source not equal to the search EDGE source, "
                                   "either slope not RISing, or together with another search setting or switch: never sent (observed twice with search ON, mode EDGE, trigger EDGE, source C1 on both, "
                                   "search slope RISing, alone)")
CMDS["math.operation.other_values"] = ("unverified", ":FUNCtion<x>:OPERation with a value that is not one of the 22 of the guide: never sent (all 22 were set on F1 and on F2-F4, each read back equal)")
CMDS["math.generic.other_operation"] = ("unverified", ":FUNCtion<n>:INVert, POSition, SCALe, SOURce2 and LABel with an operation IN FORCE (read just before) other than ADD: never set "
                                        "(set under ADD on F1, and position and source2 on F2-F4; 2026-12-10)")
CMDS["math.source1.other_operation"] = ("unverified", ":FUNCtion<x>:SOURce1 with an operation IN FORCE (read by the driver just before) other than ADD or FFT on F1, or other than ADD on F2-F4: never "
                                        "set (observed on F1 under ADD 2026-12-09 13:38:33 and under FFT 13:57:06-13:57:07, on F2-F4 under ADD 15:31:44-15:31:49)")


if __name__ == "__main__":
    print(doc(), end="")

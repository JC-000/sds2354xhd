"""Policy for raw SCPI passthrough: parsed structurally, allow-listed, default-deny.

Raw commands skip the driver's validation, and this firmware can hang its whole
SCPI processor (display and front panel included, until a forced power-off): ONE command
did, a single `:CURSor:MITem?`, every time it was sent, five of five: four
single sends (cursors off three times, 2026-12-08 22:12, 2026-12-09 03:33 and 03:41; cursors ON
once, 2026-12-09 12:16) and the 2026-12-07 sequence that included it (cursors off); no software
recovery. `Scope` never sends it in any cursor state (`is_cursor_mitem`). Other queries that
"do not apply" (a feature that is off, a cursor value with cursors off) answer a stale or empty
value, or get no reply and an execution error (-200) with the unit alive.
The raw path carries NO cursor value query (only `:CURSor?` and the three other
queries that answered with cursors off). As defence in depth for the typed methods,
`Scope.query` reads `:CURSor?` itself right before any cursor value query
(`is_cursor_value_query` below) and refuses unless the answer is ON (no flag, no
switch; with cursors off such a query only costs a timeout and leaves -200 in the
queue), and `query`, `_query_bytes` and `_send` refuse anything that is not one
printable-ASCII line (`require_one_line`). A raw command is parsed into header
mnemonics (a name and an optional numeric suffix each) and arguments, the
decision is made on the parsed form, and anything ambiguous is refused:

- **Queries** must match an entry of `READ_ALLOW` exactly (the short or the long
  form of every mnemonic, no other abbreviation, a numeric suffix only where the
  entry has one, within its range). The entries are queries the first hardware
  probe saw answered; some are `gate`d: the driver confirms the owning feature is
  on (or the trigger type is the one the field belongs to) before sending, so the
  reply means something. Computed values, results, lists, statistics and binary
  replies (waveform, screenshot) are not on the list, and neither is any cursor
  value query (X1, Y1, MODE, SOURce, ...: answered with cursors ON in all five modes, SOURce2 only in TRACk and
  MEASure; the typed `sds_cursor_values` reads them); `:CURSor:IXDelta?` and
  `:CURSor:MITem?` are denied by name.
- **Writes** must match an entry of `WRITE_ALLOW` the same way. These are the
  configuration setters the driver itself uses, except impedance, autoset,
  waveform interval and byte order, which only the typed methods may send
  (`set_channel(allow_50_ohm=True)`, `autoset(confirm=True)`, `fetch_waveform`).
  Everything else is refused: `*RST`, recall, save, memory, firmware, network,
  clock, touch and remote lock, the generator, and the whole legacy LeCroy-style
  dialect (`C1:CPL`, `ASET`, ...) that this firmware also answers.
- `DENY_RULES` run first, with lenient abbreviation matching and numeric suffixes
  ignored, only to give a specific reason for the things that matter most.
"""

from __future__ import annotations

import re

from .errors import NotAllowed
from .scpi import forms, header_matches, header_parts
from .specs import SPECS

# (pattern, kind, why): refused first, with a specific reason. "any" = command
# and query forms, "set" = write form only. Matched leniently (any abbreviation of
# three letters or more, any numeric suffix).
DENY_RULES: tuple[tuple[str, str, str], ...] = (
    ("*RST", "any", "factory reset: use reset(confirm=True)"),
    ("*RCL", "any", "recalls a stored setup over the current one"),
    ("*SAV", "any", "overwrites a stored setup"),
    ("*TST", "any", "self-test was never exercised on this unit"),
    ("*CAL", "any", "self-calibration"),
    ("*LRN", "any", "learn string dump was never exercised on this unit"),
    ("AUToset", "any", "autoset rewrites the user's setup: use autoset(confirm=True)"),
    ("CHANnel<n>:IMPedance", "set", "input impedance goes through set_channel (50 ohm needs confirmation)"),
    ("SYSTem:REBoot", "any", "reboots the scope"),
    ("SYSTem:SHUTdown", "any", "powers the scope off"),
    ("SYSTem:SELFCal", "any", "self-calibration goes through sds_self_cal_start / sds_self_cal_finish (every input disconnected, "
     "the scope is unreachable meanwhile); its status query was never sent and may start a second calibration"),
    ("SYSTem:PON", "any", "changes the power-on behaviour"),
    ("SYSTem:COMMunicate", "set", "network or interface reconfiguration can lock this link out"),
    ("SYSTem:NSTorage", "any", "network-storage configuration"),
    ("SYSTem:REMote", "set", "REMote ON locks the touch screen and front panel; the only set ever sent is OFF, by sds_release_panel"),
    ("SYSTem:TOUCh", "set", "locks the touch screen; never sent"),
    ("SYSTem:CLOCk", "any", "changes the clock source"),
    ("SYSTem:EDUMode", "any", "changes the instrument mode"),
    ("SYSTem:LANGuage", "set", "changes the user interface language"),
    ("SYSTem:BOARd", "any", "undocumented query that froze another Siglent model"),
    ("SYSTem:SET", "any", "settings dump or load was never exercised on this unit"),
    ("SAVE", "any", "writes to scope or USB storage"),
    ("RECall", "any", "recalls state or erases storage (use recall_factory_default)"),
    ("MEMory", "any", "storage file operations"),
    ("WGEN", "any", "would energise the generator output"),
    ("WAVeform:INTerval", "set", "a non-1 interval silently corrupts later waveform reads"),
    ("WAVeform:BYTeorder", "set", "silently corrupts later WORD waveform reads"),
    ("WAVeform:PREamble", "any", "binary reply: use the waveform tools"),
    ("WAVeform:DATA", "any", "binary reply: use the waveform tools"),
    ("PRINt", "any", "binary reply: use the screenshot tool"),
    ("TRIGger:PATTern:INPut", "set", "this list setter hung the instrument (20 X/L/H values on a unit with no logic "
     "probe; USB writes then timed out for a long period): never sent"),
    ("TRIGger:DELay:SOURce", "set", "the same X/L/H list setter as TRIGger:PATTern:INPut, which hung the instrument's USB writes: "
     "never sent"),
    ("CURSor:IXDelta", "any", "with cursors off it gets no reply and -200 (2026-12-07, twice; 2026-12-09 15:08:31), the unit kept "
     "answering; with cursors ON it answered (1.429E+03, MANual,X, 2026-12-09), but the raw path carries no cursor value query: "
     "sds_cursor_values reads it"),
    ("CURSor:MITem", "any", "this query hung the whole instrument every time it was sent: four single sends (cursors off three times, "
     "2026-12-08 22:12, 2026-12-09 03:33 and 03:41; cursors ON once, MANual,X, 2026-12-09 12:16) and the 2026-12-07 sequence; never "
     "sent by any path, in any cursor state. The set form was never sent either"),
)

# Cursor queries that answered with cursors OFF (`:CURSor?` OFF, `:CURSor:TAGStyle?`, `XREFerence?`, `YREFerence?`: docs/research/
# command-matrix.md; the first two again, immediately before each of the three hangs). Every OTHER cursor query counts as a
# cursor value/result query (with cursors off the value queries X1?, X2?, XDELta?, IXDelta?, Y1? got no reply and -200, and
# `:CURSor:MITem?` hung the unit), and is read only through the typed methods behind the cursor gate. These four are exact
# matches (short or long form), no other abbreviation.
CURSOR_SAFE_QUERIES = ("CURSor", "CURSor:TAGStyle", "CURSor:XREFerence", "CURSor:YREFerence")


_ONE_LINE = re.compile(r"[\x20-\x7e]*")


def require_one_line(command: object) -> None:
    """Raise NotAllowed unless `command` is exactly one line of printable ASCII: no CR, LF, NUL, TAB or other control character,
    nothing outside 0x20..0x7e. The instrument's parser may treat a line break as the end of a program message and run what follows
    (never tested, and it must not be), so the cursor matcher below only ever sees one line, and the transport only ever sends one."""
    if not isinstance(command, str) or not _ONE_LINE.fullmatch(command):
        raise NotAllowed("refused, nothing was sent: a command is exactly one line of printable ASCII (no line break, NUL, tab or "
                         "other control character)")


# Older Siglent (LeCroy-style) cursor commands, which this unit's firmware may also answer: CRVA (CURSOR_VALUE), CRMS (CURSOR_MEASURE),
# CRST (CURSOR_SET), CRAU (CURSOR_AUTO), with or without a `C1:` style prefix, and the long `CURSOR_...` spellings. Matched as the
# start of any `:`-separated mnemonic. No modern header of this driver starts with one of these (`:MTESt:MASK:CREate` is CRE, and
# the measurement item CRMS is an argument, after the space, never a header mnemonic).
LEGACY_CURSOR_PREFIXES = ("CRVA", "CRMS", "CRST", "CRAU", "CURSOR_")


def _cursorish(segment: str) -> bool:
    """Does this `;`-separated segment address the cursor subsystem, in any spelling the firmware might accept: under CURSor (a leading
    colon or none, a prefix of CURSOR of two or more letters, a numeric suffix), or, in ANY `:`-separated mnemonic of the segment, one
    of the older-dialect names in `LEGACY_CURSOR_PREFIXES` (`CRVA?`, `C1:CRMS?`, `C1:CURSOR_VALUE? HREL`)?"""
    token = re.match(r"[\s:]*([A-Za-z]+)\d*", segment)
    if token and len(token.group(1)) >= 2 and "CURSOR".startswith(token.group(1).upper()):
        return True
    for part in segment.split(":"):
        word = re.match(r"\s*([A-Za-z_]+)", part)
        if word and word.group(1).upper().startswith(LEGACY_CURSOR_PREFIXES):
            return True
    return False


def _is_safe_cursor_query(segment: str) -> bool:
    """Exactly one of `CURSOR_SAFE_QUERIES` as a bare query: short or long form of each mnemonic, at most one leading colon, no
    space anywhere inside (a detached `?`, an argument or any text after `?` is NOT the safe query), no numeric suffix."""
    text = segment.strip()
    if not text.endswith("?") or "?" in text[:-1] or re.search(r"\s", text):
        return False
    parts = text[:-1].removeprefix(":").split(":")
    return any(len(parts) == len(p.split(":")) and all(m.upper() in forms(s) for m, s in zip(parts, p.split(":")))
               for p in CURSOR_SAFE_QUERIES)


def is_cursor_value_query(command: str) -> bool:
    """True when `command` may be a query under :CURSor that is not exactly one of `CURSOR_SAFE_QUERIES`. Fails closed: EVERY
    `;`-separated segment is examined; a segment under CURSor (any abbreviation of two letters or more, any suffix) that has a `?`
    anywhere (detached, with an argument, with text after it) and is not exactly a safe query counts; and when the text has more than
    one segment and any of them is under CURSor it counts as a whole (a later segment may be relative to the cursor path). A cursor
    SET (no `?`) is not a query. `Scope` reads `:CURSor?` before sending such a query and refuses unless cursors are ON. The text is
    one line of printable ASCII (`require_one_line`); this function does not rely on that for its own answer."""
    segments = command.replace("\r", "\n").replace("\n", ";").replace("\x00", ";").split(";")
    cursor = [s for s in segments if _cursorish(s)]
    if not cursor:
        return False
    if len(segments) > 1:
        return "?" in command
    return "?" in cursor[0] and not _is_safe_cursor_query(cursor[0])


def is_cursor_mitem(command: str) -> bool:
    """True when `command` addresses `:CURSor:MITem` in any form: query or set, any abbreviation of two letters or more
    (`MI`, `MIT`, `MITE`, `MITEM`: the firmware's parser may accept any of them), any case, and the older-style spelling
    `CURSOR_MITEM` (and its abbreviations), anywhere in a `;`, line-break or NUL separated text that has a segment under CURSor. The
    query hung the unit every time it was sent (five hangs: four single sends, three with cursors OFF and one with cursors ON in
    `MANual,X` on 2026-12-09 12:16, plus the 2026-12-07 sequence that included it with cursors off), so `Scope` refuses it before
    anything is sent, in every cursor state. Fails closed: when the text has several segments and any is under CURSor, every mnemonic
    of every segment is looked at (a later segment may be relative to the cursor path). Text with no segment under CURSor (`:MEAS:MIT?`)
    is not caught. The set form `:CURSor:MITem <...>` was never sent and there is no evidence for it either: refused too."""
    segments = command.replace("\r", "\n").replace("\n", ";").replace("\x00", ";").split(";")
    if not any(_cursorish(s) for s in segments):
        return False
    for seg in segments:
        for part in seg.split(":"):
            word = re.match(r"\s*(?:CURSOR_)?([A-Za-z]+)", part, re.IGNORECASE)
            if word and len(word.group(1)) >= 2 and "MITEM".startswith(word.group(1).upper()):
                return True
    return False

# Mnemonic prefixes refused anywhere in a header: firmware update, deleting.
# Prefixes (not SCPI short forms) so that :TIMebase:DELay is not caught by DELete.
DENY_PREFIXES = ("UPGR", "UPDA", "FIRM", "FWUP", "DELE", "ERAS")

# Entry syntax: SCPI-style mnemonics separated by ':'; `<1-4>` after a mnemonic
# requires a numeric suffix in that range, `<1>` exactly that one. Queries seen
# answered by the probe (CHAN<n>:LABel:TEXT only on channel 1).
READ_ALLOW: tuple[tuple[str, str | None], ...] = (
    ("*IDN", None), ("*OPC", None), ("*OPT", None), ("*ESR", None), ("*STB", None),
    ("SYSTem:ERRor", None), ("SYSTem:VERSion", None), ("SYSTem:DATE", None), ("SYSTem:TIME", None),
    ("SYSTem:LANGuage", None), ("SYSTem:BUZZer", None), ("SYSTem:REMote", None), ("SYSTem:TOUCh", None),
    ("SYSTem:COMMunicate:LAN:IPADdress", None), ("SYSTem:COMMunicate:LAN:SMASk", None),
    ("SYSTem:COMMunicate:LAN:GATeway", None), ("SYSTem:COMMunicate:LAN:MAC", None),
    ("ACQuire:TYPE", None), ("ACQuire:MODE", None), ("ACQuire:SRATe", None), ("ACQuire:MDEPth", None),
    ("ACQuire:POINts", None), ("ACQuire:RESolution", None), ("ACQuire:SEQuence", None),
    ("ACQuire:INTerpolation", None), ("ACQuire:SEQuence:COUNt", None),
    ("TIMebase:SCALe", None), ("TIMebase:DELay", None), ("TIMebase:REFerence:POSition", None),
    ("TIMebase:WINDow", None), ("TIMebase:WINDow:SCALe", None),
    ("CHANnel<1-4>:SWITch", None), ("CHANnel<1-4>:SCALe", None), ("CHANnel<1-4>:OFFSet", None),
    ("CHANnel<1-4>:COUPling", None), ("CHANnel<1-4>:BWLimit", None), ("CHANnel<1-4>:PROBe", None),
    ("CHANnel<1-4>:IMPedance", None), ("CHANnel<1-4>:UNIT", None), ("CHANnel<1-4>:INVert", None),
    ("CHANnel<1-4>:SKEW", None), ("CHANnel<1-4>:VISible", None), ("CHANnel<1-4>:LABel", None),
    ("CHANnel<1>:LABel:TEXT", None),
    ("TRIGger:MODE", None), ("TRIGger:TYPE", None), ("TRIGger:STATus", None),
    # `:TRIGger:EDGE:LEVel?` answered under type EDGE (verified), under PULSe (`0.00E+00`, 2026-12-08) and under SLOPe, UART and
    # INTerval (`1.50E+00`, the stored edge level, 2026-12-09 15:08:16; the unit stayed alive): under any type but EDGE and PULSe the
    # gate "trig_level" refuses, because the stored edge level is not the trigger in force (the raw path is not widened). The other
    # edge fields keep the EDGE-only check.
    ("TRIGger:EDGE:LEVel", "trig_level"),
    ("TRIGger:EDGE:SOURce", "trig_edge"),
    ("TRIGger:EDGE:SLOPe", "trig_edge"), ("TRIGger:EDGE:COUPling", "trig_edge"),
    ("TRIGger:EDGE:HLDTime", "trig_edge"), ("TRIGger:EDGE:HOLDoff", "trig_edge"),
    ("WAVeform:SOURce", None), ("WAVeform:STARt", None), ("WAVeform:INTerval", None),
    ("WAVeform:POINt", None), ("WAVeform:WIDTh", None), ("WAVeform:MAXPoint", None),
    ("WAVeform:BYTeorder", None),
    ("DVM", None), ("DVM:SOURce", None), ("DVM:MODE", None),
    # Answered with the feature OFF: `0.00E+00` (2026-12-08, healthy unit) and the stale last reading (2026-12-09 15:08:17). So an
    # off feature is not a reason to refuse: the reply is returned as is (a meaningless zero or a stale reading; the typed `dvm()` /
    # `counter()` report None then). In those runs the source channel was NOT read (the default source, presumably on). The gates
    # refuse, whatever the feature state, when the source channel is OFF: that combination was never tried.
    ("DVM:CURRent", "dvm"), ("COUNter:CURRent", "counter"),
    ("COUNter", None), ("COUNter:SOURce", None), ("COUNter:MODE", None),
    ("MEASure", None), ("MEASure:MODE", None), ("MEASure:SIMPle:SOURce", None), ("MEASure:ADVanced:STATus", None),
    ("DISPlay:TYPE", None), ("DISPlay:GRID", None), ("DISPlay:INTensity", None),
    ("DISPlay:PERSistence", None), ("DISPlay:TRANsparency", None), ("DISPlay:MENU", None),
    ("DISPlay:COLor", None),
    ("DIGital", None), ("DIGital:THReshold", None), ("DECode", None), ("SEARch", None), ("MTESt", None),
    ("FUNCtion<1>", None), ("FUNCtion<1>:OPERation", None), ("FUNCtion<1>:SOURce", None),
    # Cursors: only the four that answered with cursors OFF. NO cursor value query is here (X1, X2, XDELta, Y1, Y2, YDELta, MODE,
    # SOURce1/2, ...): with cursors OFF all but MODE? and SOURce1? got no reply and -200 (the unit stayed alive); the others were
    # answered only with cursors ON, in all five modes, SOURce2? only in TRACk and MEASure (the typed `sds_cursor_values` reads them).
    # `Scope.query` still reads `:CURSor?` before any cursor value query as defence in depth for the typed methods.
    ("CURSor", None), ("CURSor:TAGStyle", None), ("CURSor:XREFerence", None), ("CURSor:YREFerence", None),
    # (TRIGger:PATTern:INPut and TRIGger:DELay:SOURce are readable through the generated, type-gated entries;
    # their setters hung the instrument and are denied above)
)

def _generated_reads() -> tuple[tuple[str, str | None], ...]:
    """Setting queries the matrix shows answered, from the spec tables. Trigger-type fields are gated on that
    type being the active one; the fields of features with an on/off (history, digital, counter, DVM) on the
    feature being on. Value, result and srcval (argument-taking) queries are never generated."""
    out: list[tuple[str, str | None]] = []
    plain = {"display": None, "mtest": None, "measure": None, "acquire": None, "system": None,
             "history": "on:HISTory", "digital": "on:DIGital", "counter": "on:COUNter", "dvm": "on:DVM", "search": None}
    for name, (prefix, fields) in SPECS.items():
        for key, tail, kind, opts, flags in fields:
            if "w" in flags or "n" in flags or kind == "srcval" or "{" in prefix and not name.startswith(("decode.bus",)):
                if not (name == "function" and key in ("operation", "source1", "source2", "scale", "position", "invert", "label")):
                    if not name.startswith("decode.bus"):
                        continue
            if name.startswith("trigger."):
                out.append((f"{prefix}:{tail}", "trigtype:" + prefix.split(":")[1]))
            elif name == "function":
                out.append((f"FUNCtion<1-4>:{tail}", None))
            elif name == "decode.bus":
                out.append((f"DECode:BUS<1-2>:{tail}", None))
            elif name in plain and "{" not in prefix and kind != "ro" or (name in plain and key in ("numacq", "points", "srate")):
                out.append((f"{prefix}:{tail}", plain[name]))
    fixed = [(re.sub(r"([A-Za-z])(\d)(?=:|$)", r"\1<\2>", e), g) for e, g in out]  # SOURce2 -> SOURce<2>
    return tuple(dict.fromkeys(fixed))


_have = {e for e, _ in READ_ALLOW}
READ_ALLOW = READ_ALLOW + tuple(x for x in _generated_reads() if x[0] not in _have)

# Writes: the configuration setters the driver uses (measured on hardware, except where noted in docs/protocol-notes.md).
# Not here, on purpose (typed methods only): impedance, autoset, waveform interval and byte
# order, and every *source* selection (waveform, DVM, counter, measurement, trigger): a source
# that is a channel that is off is checked by the typed methods first.
WRITE_ALLOW: tuple[str, ...] = (
    "*CLS",
    "CHANnel<1-4>:SWITch", "CHANnel<1-4>:SCALe", "CHANnel<1-4>:OFFSet", "CHANnel<1-4>:COUPling",
    "CHANnel<1-4>:BWLimit", "CHANnel<1-4>:PROBe", "CHANnel<1-4>:UNIT", "CHANnel<1-4>:INVert",
    "CHANnel<1-4>:SKEW", "CHANnel<1-4>:LABel", "CHANnel<1-4>:LABel:TEXT",
    "ACQuire:TYPE", "ACQuire:MDEPth", "ACQuire:INTerpolation", "ACQuire:SEQuence", "ACQuire:SEQuence:COUNt",
    "TIMebase:SCALe", "TIMebase:DELay", "TIMebase:REFerence:POSition", "TIMebase:WINDow",
    "TIMebase:WINDow:SCALe", "TIMebase:WINDow:DELay",
    "TRIGger:MODE", "TRIGger:TYPE", "TRIGger:RUN", "TRIGger:STOP",
    "TRIGger:EDGE:LEVel", "TRIGger:EDGE:SLOPe", "TRIGger:EDGE:COUPling", "TRIGger:EDGE:HLDTime",
    "TRIGger:EDGE:HOLDoff",
    "DVM", "DVM:MODE", "COUNter", "COUNter:MODE",
    "MEASure", "MEASure:SIMPle:ITEM",
    "WAVeform:STARt", "WAVeform:POINt", "WAVeform:WIDTh",
    "SYSTem:BUZZer",
)

_TOKEN = re.compile(r"^([A-Za-z_]+)(\d*)$")
_PAT = re.compile(r"^([A-Za-z]+)(?:<(\d)(?:-(\d))?>)?$")


def _structure(mnemonics: list[str]) -> list[tuple[str, str]] | None:
    """[(name, digits)] for every mnemonic, or None if any is not letters plus an
    optional numeric suffix (then the command is ambiguous and is refused)."""
    out = []
    for m in mnemonics:
        t = _TOKEN.match(m)
        if not t:
            return None
        out.append((t.group(1), t.group(2)))
    return out


def _entry_matches(entry: str, parsed: list[tuple[str, str]], mnemonics: list[str]) -> bool:
    """Exact match: short or long form of each mnemonic, suffix only where the
    entry has one and within its range."""
    if entry.startswith("*"):
        return mnemonics == [entry.upper()]
    parts = entry.split(":")
    if len(parts) != len(parsed):
        return False
    for part, (name, digits) in zip(parts, parsed):
        p = _PAT.match(part)
        assert p, part
        spelling, lo, hi = p.group(1), p.group(2), p.group(3)
        if name.upper() not in forms(spelling):
            return False
        if lo is None:
            if digits:
                return False
        else:
            if (not digits or not digits.isdigit() or digits != str(int(digits))
                    or not int(lo) <= int(digits) <= int(hi or lo)):
                return False  # missing, out of range, or written with a leading zero
    return True


def check_raw(command: str) -> tuple[list[str], bool, str | None]:
    """Raise NotAllowed if `command` is not fit for raw passthrough; otherwise
    return (mnemonics, is_query, gate). A gate is a condition the driver must
    confirm on the scope before the query is sent."""
    if "\n" in command or "\r" in command or "\x00" in command:
        raise NotAllowed("raw commands are one line: no line breaks")
    if not _ONE_LINE.fullmatch(command):
        raise NotAllowed("refused, nothing was sent: a command is exactly one line of printable ASCII (no line break, NUL, tab or "
                         "other control character)")
    if ";" in command:
        raise NotAllowed("raw commands are one command: no ';' separators")
    if not command.isascii():
        raise NotAllowed("raw commands must be ASCII")
    mnemonics, is_query, args = header_parts(command)
    if not mnemonics:
        raise NotAllowed("empty command")
    shown = command.strip().split()[0]
    if not is_query and "?" in args:
        raise NotAllowed(f"{shown}: a '?' anywhere in a write (quoted or not) is ambiguous (a detached "
                         "query mark); refused")
    if shown.startswith("::"):
        raise NotAllowed(f"{shown}: more than one leading colon; refused")
    for pattern, kind, why in DENY_RULES:
        if kind == "set" and is_query:
            continue
        if header_matches(pattern, mnemonics, prefix=True, lenient=True):
            raise NotAllowed(f"{pattern} is denied in raw mode: {why}")
    if not mnemonics[0].startswith("*"):
        for m in mnemonics:
            if m.upper().startswith(DENY_PREFIXES):
                raise NotAllowed(f"{m} is denied in raw mode: firmware or storage operations")
        parsed = _structure(mnemonics)
        if parsed is None:
            raise NotAllowed(f"{shown}: cannot parse the header (mnemonics are letters with an optional "
                             "numeric suffix); refused")
    else:
        parsed = [(mnemonics[0], "")]
    if is_query:
        for entry, gate in READ_ALLOW:
            if _entry_matches(entry, parsed, mnemonics):
                if args:
                    raise NotAllowed(f"{shown}: the allowed queries take no arguments; refused")
                return mnemonics, True, gate
        raise NotAllowed(
            f"{shown} is not in the raw query allow-list (queries seen answered by the probe, spelt in "
            "full or in the standard short form). An unknown query gets no reply and costs a full "
            "timeout (and one query, `:CURSor:MITem?`, hung this firmware): use the specific tools")
    if any(_entry_matches(entry, parsed, mnemonics) for entry in WRITE_ALLOW):
        return mnemonics, False, None
    raise NotAllowed(f"{shown} is not in the raw write allow-list (the driver's own configuration setters "
                     "only; impedance, autoset, waveform interval and byte order, system and legacy "
                     "commands are refused)")

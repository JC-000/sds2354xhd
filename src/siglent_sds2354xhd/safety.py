"""Policy for raw SCPI passthrough: parsed structurally, allow-listed, default-deny.

Raw commands skip the driver's validation, and this firmware can hang its whole
SCPI processor (display and front panel included, until a forced power-off) on a
query it dislikes: cursor value queries sent while cursors were off logged
`-200` and then stopped everything. So a raw command is parsed into header
mnemonics (a name and an optional numeric suffix each) and arguments, the
decision is made on the parsed form, and anything ambiguous is refused:

- **Queries** must match an entry of `READ_ALLOW` exactly (the short or the long
  form of every mnemonic, no other abbreviation, a numeric suffix only where the
  entry has one, within its range). The entries are queries the first hardware
  probe saw answered; some are `gate`d: the driver confirms the owning feature is
  on before sending. Computed values, results, lists, statistics, cursors and
  binary replies (waveform, screenshot) are not on the list.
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
    ("CURSor", "any", "cursor queries hung this firmware's SCPI processor while cursors were off"),
)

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
    ("TRIGger:EDGE:SOURce", "trig_edge"), ("TRIGger:EDGE:LEVel", "trig_edge"),
    ("TRIGger:EDGE:SLOPe", "trig_edge"), ("TRIGger:EDGE:COUPling", "trig_edge"),
    ("TRIGger:EDGE:HLDTime", "trig_edge"), ("TRIGger:EDGE:HOLDoff", "trig_edge"),
    ("WAVeform:SOURce", None), ("WAVeform:STARt", None), ("WAVeform:INTerval", None),
    ("WAVeform:POINt", None), ("WAVeform:WIDTh", None), ("WAVeform:MAXPoint", None),
    ("WAVeform:BYTeorder", None),
    ("DVM", None), ("DVM:SOURce", None), ("DVM:MODE", None), ("DVM:CURRent", "dvm"),
    ("COUNter", None), ("COUNter:SOURce", None), ("COUNter:MODE", None),
    ("MEASure", None), ("MEASure:MODE", None), ("MEASure:SIMPle:SOURce", None), ("MEASure:ADVanced:STATus", None),
    ("DISPlay:TYPE", None), ("DISPlay:GRID", None), ("DISPlay:INTensity", None),
    ("DISPlay:PERSistence", None), ("DISPlay:TRANsparency", None), ("DISPlay:MENU", None),
    ("DISPlay:COLor", None),
    ("DIGital", None), ("DIGital:THReshold", None), ("DECode", None), ("SEARch", None), ("MTESt", None),
    ("FUNCtion<1>", None), ("FUNCtion<1>:OPERation", None), ("FUNCtion<1>:SOURce", None),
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
    if not re.fullmatch(r"[\x20-\x7e\t]*", command):
        raise NotAllowed("raw commands may contain printable ASCII, spaces and tabs only")
    if ";" in command:
        raise NotAllowed("raw commands are one command: no ';' separators")
    if not command.isascii():
        raise NotAllowed("raw commands must be ASCII")
    mnemonics, is_query, args = header_parts(command)
    if not mnemonics:
        raise NotAllowed("empty command")
    shown = command.strip().split()[0]
    if not is_query and "?" in re.sub(r'"[^"]*"', "", args):
        raise NotAllowed(f"{shown}: a '?' outside a quoted string in a write is ambiguous (a detached "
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
            "full or in the standard short form). This firmware hangs on some queries it does not "
            "expect: use the specific tools")
    if any(_entry_matches(entry, parsed, mnemonics) for entry in WRITE_ALLOW):
        return mnemonics, False, None
    raise NotAllowed(f"{shown} is not in the raw write allow-list (the driver's own configuration setters "
                     "only; impedance, autoset, waveform interval and byte order, system and legacy "
                     "commands are refused)")

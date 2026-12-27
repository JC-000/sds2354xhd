"""A fake SDS2354X HD that models the behaviour documented in
docs/research/probe-findings.md: silent unknown queries with a -113 queue entry,
`*ESR?` bit 5, reply shapes, the `#9`/`#5` blocks with the double LF, and the raw
PNG with one LF. The `:WAV:PRE?` reply is the descriptor captured from the real
instrument (tests/fixtures/wavedesc_c1_byte.bin) patched for the current state.

It is a `Transport`, so the driver runs on it unchanged, and `respond()` can
stand behind a fake USB device (fake_usb.py).

The wedge. ONE command hangs the real scope: `:CURSor:MITem?` (five of five sends: cursors off three times, cursors ON in
`MANual,X` once, and the 2026-12-07 sequence). It stops the whole SCPI processor answering (display frozen, front panel dead)
until forcibly powered off, and no USBTMC abort helped. The fake reproduces that for `:CURSor:MITem?` in EVERY cursor state
(`wedge_delay` makes its -200 readable for a few more commands first; that -200 is an ASSUMPTION: the unit never answered the
error queue afterwards). The fake parses like a (forgiving) real parser: line breaks, NUL and `;` split the text and EVERY
segment is answered, so a MITem query hidden behind another command wedges it. Once wedged it answers nothing, whatever is
sent or aborted, until `reset_wedge()`.
Everything else that was once assumed to hang does NOT (live evidence 2026-12-09, probe log 15:08, and 12:13 to 13:27): a query
that does not apply gets NO REPLY and a -200 in the error queue, and the unit stays alive and answers the next query. The fake
does that for cursor value queries with cursors off (X1?, X2?, XDELta?, IXDelta?, Y1? observed; Y2?, YDELta?, SOURce2? modelled
alike), `:CURSor:SOURce2?` in a MANual mode, `:HISTory:TIME?` with history off and `:FUNCtion1:INVert?` under FFT. With cursors
off `:CURSor:MODE?` and `:CURSor:SOURce1?` answer. Y1?/Y2?/YDELta? answer `***` in `MANual,X` with cursors on; IXDelta? answers
1/XDELta; the other cursor values answered with cursors ON are made up.
The other feature-off queries ANSWER, as they did on the real unit: advanced statistics with measurement off (the text OFF),
search count and event (0), history frame (0), mask count (the stale counts), decode result (an empty `i2c,address,data;`
table), edge level/source/slope under other trigger types, `:DVM:CURRent?` and `:COUNter:CURRent?` with the function off (zeros
on 2026-12-08, stale last readings at 15:08: the fake answers zeros), `:MEASure:SIMPle:VALue? PKPK` with measurement off ("The
number of measurements is zero"), `:MEASure:ADVanced:P1:VALue?` with measurement off (0.000000E+00). Variants that were never
sent (measurement on with the item off, other statistics, the history list) are modelled like the observed ones.

Measured on the real scope and modelled: reading a waveform whose channel is off
switches that channel on (and halves the sample rate), and the reply is the short
non-block text `C2:WF DAT2,#90000000` plus LF (24 bytes on the real unit; the fake
uses the text as quoted). WORD samples are 12-bit values
left-aligned in 16-bit little-endian words (low nibble zero); BYTE is word >> 8.

Busy. `busy_for(n)` makes the next n reads time out, and the replies pending at that
moment are lost, as measured on the instrument: a reply whose request timed out is
dropped, it does not come back with a later request (so a sentinel has to be re-sent).
"""

from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path

from siglent_sds2354xhd.errors import NoReply, WriteTimeout
from siglent_sds2354xhd.scpi import choose, header_matches, header_parts, parse_float
from siglent_sds2354xhd.transport import Transport

import json

from siglent_sds2354xhd.specs import SPECS

FAKE_IDN = "Siglent Technologies,SDS2354X HD,FAKE0000000001,2.5.0.1.2.3.4"
FIXTURES = Path(__file__).parent / "fixtures"
REAL_DESCRIPTOR = (FIXTURES / "wavedesc_c1_byte.bin").read_bytes()


def make_png(width: int = 8, height: int = 4) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes((x * 7 + y) % 256 for x in range(width)) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def patch_descriptor(base: bytes = REAL_DESCRIPTOR, **f) -> bytes:
    """The real descriptor with some fields changed (offsets as in wavedesc.py)."""
    buf = bytearray(base)
    fmt = {"comm_type": ("<h", 32), "wave_array_bytes": ("<i", 60), "wave_array_count": ("<i", 116),
           "first_point": ("<i", 132), "data_interval": ("<i", 136), "vertical_gain": ("<f", 156),
           "vertical_offset": ("<f", 160), "code_per_div": ("<f", 164), "adc_bits": ("<h", 172),
           "horizontal_interval": ("<f", 176), "probe_attenuation": ("<f", 328),
           "wave_source": ("<h", 344)}
    for k, v in f.items():
        code, off = fmt[k]
        struct.pack_into(code, buf, off, v)
    return bytes(buf)


def _norm(mnemonics: list[str]) -> tuple[tuple[str, str], ...]:
    out = []
    for m in mnemonics:
        k = re.fullmatch(r"([A-Za-z_]+)(\d*)", m)
        out.append((k.group(1).upper(), k.group(2)) if k else (m.upper(), ""))
    return tuple(out)


def _load_generic() -> tuple[dict, dict]:
    """Defaults for every query the real unit answered (docs/research matrix, redacted) and the enum options
    of the spec tables, so that the spec-driven tools run against a fake that has the instrument's shapes."""
    raw = json.loads((FIXTURES / "defaults.json").read_text())
    entries = {}
    for q, reply in raw.items():
        mn, _, _ = header_parts(q)
        entries[_norm(mn)] = (mn, reply)
    options = {}
    for gname, (prefix, fields) in SPECS.items():
        for key, tail, kind, opts, flags in fields:
            if opts:
                mn, _, _ = header_parts(":" + prefix.format(n=1) + ":" + tail)
                options[tuple(a for a, _ in _norm(mn))] = tuple(opts.split("|"))
    return entries, options


_GENERIC, _OPTIONS = _load_generic()
# answered on the real unit (2026-12-09 15:31) but not in the matrix the defaults come from: the filter frequencies and the write-only FFT autoset
_GENERIC[(("FUNCTION", "1"), ("FILTER", ""), ("LFREQUENCY", ""))] = (["FUNCtion1", "FILTer", "LFRequency"], "2.50E+07")
_GENERIC[(("FUNCTION", "1"), ("FILTER", ""), ("HFREQUENCY", ""))] = (["FUNCtion1", "FILTer", "HFRequency"], "1.00E+08")
_GENERIC[(("FUNCTION", "1"), ("FFT", ""), ("AUTOSET", ""))] = (["FUNCtion1", "FFT", "AUToset"], "NORMal")
# observed 2026-12-09 16:27-16:38 (CAN selected, decode ON): `:DECode:BUS1:CAN:SIGNal?` answers CANH (the found value); CANH and CANL are accepted
# (the options come from the spec table, anything else answers -224)
_GENERIC[(("DECODE", ""), ("BUS", "1"), ("CAN", ""), ("SIGNAL", ""))] = (["DECode", "BUS1", "CAN", "SIGNal"], "CANH")
# observed 2026-12-10: `SEARch:COPY FROMtrigger` accepted (write-only: the command has no query form in the fake either); the options come from the spec table
_GENERIC[(("SEARCH", ""), ("COPY", ""))] = (["SEARch", "COPY"], "FROMtrigger")
_OPTIONS[("DECODE", "LIST")] = ("OFF", "D1", "D2")  # the list view reads back `D1` (observed 2026-12-09 13:38:34), not just ON/OFF


# The decode result replies observed on 2026-12-09 (real frames from an ESP32, bus 1, decode ON, acquisition stopped), verbatim (the I2S entry is the first four of the twelve lines observed); the key is the
# upper-cased protocol the unit reports. `can_wrong_signal`: the same CAN frame read with the wrong signal type (garbage of the same shape).
# `iic_cut`: the IIC frame running past the right edge of the screen (the address only, no comma, no `;`).
OBSERVED_RESULTS = {
    "UART": "uart,rx,rx_err;\nS,;\nD,;\nS,;\n2,;\nuart,tx,tx_err;\nS,;\nD,;\nS,;\n2,;",
    "IIC": "i2c,address,data;\n0xA0(W) A,0x12 A 0x34 A ;",
    "SPI": "spi,miso;\n0x5A;\n0xC3;\nspi,mosi;\n0xA5;\n0x3C;",
    "LIN": "lin,sync,id,parity,data,checksum;\n0x55,0x10,1,0x11 0x22,0xCC",
    "CAN": "can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;\n1,0x7F",
    "IIS": "i2s,type,data;\nRight CH,0x3C5A;\nLeft CH,0xA5C3;\nRight CH,0x3C5A;\nLeft CH,0xA5C3;",
    "MANCHESTER": "manchester,header,data,trailer,error;\nB4,69,",
    "SENT": "sent,sync,state,id,data,crc,pause;\n0000,0010,,1 2 3 4 5 A,7",
    # 2026-12-10, bus 1, HEX (live-fd-flexray-1210.md / -part2.md; probe log 14:49:21 and 15:02:19), verbatim
    "CANFD": "canfd,id,brs,esi,length,data,crc,ack;\n0x123,0,1,0,0,0x08,0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0,0x004BCF,0x01,yes;\n1,0x7F",
    "FLEXRAY": "flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;\n,TSS,00100,0x123,0x04,0x3B4,0x05,0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0,0x6E2112;",
}
# UART in HEX on BUS 2 (2026-12-10 13:01, parity NONE, 19200 8N1, the bytes of "Ab#7"): the same layout as the ASCii reply with `0xNN` tokens. Read on bus 2 only; the fake answers
# it for a UART result in HEX on bus 2 (bus 1 UART HEX was never read: the fake keeps the ASCii text there, a fixture the tool never reaches because it refuses that pair).
OBSERVED_UART_HEX_BUS2 = "uart,rx,rx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;\nuart,tx,tx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;"
OBSERVED_RESULT_VARIANTS = {
    "iic_cut": "i2c,address,data;\n0xA0(W) A",
    "can_wrong_signal": "can,id,length,data,crc,ack;\n0x000,0,,0,0x00,,0x76E7,1,no;\n0",
    "uart_parity_err": "uart,rx,rx_err;\nA,Parity Err;\nb,Parity Err;\n#,Parity Err;\n7,Parity Err;\nuart,tx,tx_err;\nA,Parity Err;\nb,Parity Err;\n#,Parity Err;\n7,Parity Err;",
}


def _f(v: float) -> str:
    return f"{v:.2E}"


_OFF_ON_CH = ("C1", "C2", "C3", "C4")

# pattern, default, kind ("float", "bool", "str", "quoted", "int", "probe") or tuple of enum options, writable
_ENTRIES: list[tuple[str, object, object, bool]] = []
for _n in (1, 2, 3, 4):
    _ENTRIES += [
        (f"CHANnel{_n}:SWITch", _n == 1, "bool", True),
        (f"CHANnel{_n}:SCALe", 1.0, "float", True),
        (f"CHANnel{_n}:OFFSet", 0.0, "float", True),
        (f"CHANnel{_n}:COUPling", "DC", ("DC", "AC", "GND"), True),
        (f"CHANnel{_n}:BWLimit", "FULL", ("FULL", "20M", "200M"), True),
        (f"CHANnel{_n}:PROBe", 1.0, "probe", True),
        (f"CHANnel{_n}:IMPedance", "ONEMeg", ("ONEMeg", "FIFTy"), True),
        (f"CHANnel{_n}:UNIT", "V", ("V", "A", "W", "U"), True),
        (f"CHANnel{_n}:INVert", False, "bool", True),
        (f"CHANnel{_n}:SKEW", 0.0, "float", True),
        (f"CHANnel{_n}:VISible", True, "bool", True),
        (f"CHANnel{_n}:LABel", False, "bool", True),
        (f"CHANnel{_n}:LABel:TEXT", str(_n), "quoted", True),
    ]
_ENTRIES += [
    ("ACQuire:TYPE", "NORMal", "acqtype", True),
    ("ACQuire:SEQuence:COUNt", 2, "int", True),
    ("ACQuire:MODE", "YT", "str", True),  # YT, XY, ROLL set and read back (2026-12-09 15:14:18); ROLL forces 50 ms/div, see _entry
    ("ACQuire:SRATe", 2e9, "float", False),
    ("ACQuire:MDEPth", "20M", "str", True),
    ("ACQuire:RESolution", "16Bits", "str", False),
    ("ACQuire:INTerpolation", True, "bool", True),
    ("ACQuire:SEQuence", False, "bool", True),
    ("TIMebase:SCALe", 1e-6, "float", True),
    ("TIMebase:DELay", 0.0, "float", True),
    ("TIMebase:REFerence:POSition", 50.0, "float", True),
    ("TIMebase:WINDow", False, "bool", True),
    ("TIMebase:WINDow:SCALe", 5e-7, "float", True),
    ("TRIGger:MODE", "AUTO", ("AUTO", "NORMal", "SINGle", "FTRIG"), True),
    ("TRIGger:TYPE", "EDGE", ("EDGE", "PULSe", "SLOPe", "INTerval", "PATTern", "RUNT", "WINDow", "DROPout", "VIDeo",
                     "QUALified", "NEDGe", "DELay", "SHOLd", "IIC", "SPI", "UART", "LIN", "CAN", "FLEXray", "CANFd",
                     "IIS", "SENT"), True),
    ("TRIGger:EDGE:SOURce", "C1", _OFF_ON_CH, True),
    ("TRIGger:EDGE:LEVel", 0.0, "float", True),
    ("TRIGger:EDGE:SLOPe", "RISing", ("RISing", "FALLing", "ALTernate"), True),
    ("TRIGger:EDGE:COUPling", "DC", ("DC", "AC", "LFReject", "HFReject"), True),
    ("TRIGger:EDGE:HLDTime", 8e-9, "float", True),
    ("TRIGger:EDGE:HOLDoff", "OFF", ("OFF", "EVENts", "TIME"), True),
    ("DVM", False, "bool", True),
    ("DVM:SOURce", "C1", _OFF_ON_CH, True),
    ("DVM:MODE", "DCavg", ("DCavg", "DCRMs", "ACRMs", "PKPK", "AMPLitude"), True),
    ("DVM:CURRent", 1.234, "float", False),
    ("COUNter", False, "bool", True),
    ("COUNter:SOURce", "C1", _OFF_ON_CH, True),
    ("COUNter:MODE", "FREQuency", "str", True),
    ("COUNter:CURRent", 1000.0, "float", False),
    ("MEASure", False, "bool", True),
    ("MEASure:MODE", "SIMPle", ("SIMPle", "ADVanced"), True),
    ("MEASure:SIMPle:SOURce", "C1", _OFF_ON_CH, True),
    ("MEASure:ADVanced:STATus", False, "bool", True),
    ("MEASure:ADVanced:STATistics", False, "bool", True),
    ("CURSor", False, "bool", True),
    ("CURSor:TAGStyle", "FOLLowing", ("FIXed", "FOLLowing"), True),
    ("CURSor:XREFerence", "DELay", ("DELay", "POSition"), True),
    ("CURSor:YREFerence", "OFFSet", ("OFFSet", "POSition"), True),
    ("CURSor:MODE", "MANual,X", "str", True),
    ("CURSor:SOURce1", "C1", _OFF_ON_CH, True),
    ("CURSor:SOURce2", "C1", _OFF_ON_CH, True),
    ("CURSor:X1", -2e-6, "float", True), ("CURSor:X2", 2e-6, "float", True),
    ("CURSor:Y1", -1.0, "float", True), ("CURSor:Y2", 1.0, "float", True),
    ("CURSor:XDELta", 4e-6, "float", False), ("CURSor:YDELta", 2.0, "float", False),
    ("DISPlay:TYPE", "VECTor", "str", True),
    ("DISPlay:GRID", "FULL", "str", True),
    ("DISPlay:INTensity", 50, "int", True),
    ("DISPlay:PERSistence", "OFF", "str", True),
    ("DISPlay:TRANsparency", 80, "int", True),
    ("DISPlay:MENU", "EMBedded", "str", True),
    ("DISPlay:COLor", False, "bool", True),
    ("DIGital", False, "bool", True),
    ("DIGital:THReshold", "TTL", "str", True),
    ("DECode", False, "bool", True),
    ("SEARch", False, "bool", True),
    ("MTESt", False, "bool", True),
    ("FUNCtion1", False, "bool", True),
    ("FUNCtion1:OPERation", "ADD", "str", True),
    ("FUNCtion1:SOURce", "C1", _OFF_ON_CH, True),
    ("SYSTem:VERSion", "1999.0", "str", False),
    ("SYSTem:DATE", "20000101", "str", True),
    ("SYSTem:TIME", "000000", "str", True),
    ("SYSTem:LANGuage", "ENGLish", "str", True),
    ("SYSTem:BUZZer", True, "bool", True),
    ("SYSTem:REMote", False, "bool", True),  # measured: read ON while the panel was dead; `OFF` was accepted
    ("SYSTem:TOUCh", True, "bool", False),
    ("WAVeform:SOURce", "C1", _OFF_ON_CH, True),
    ("WAVeform:WIDTh", "BYTE", ("BYTE", "WORD"), True),
    ("WAVeform:BYTeorder", "LSB", ("LSB", "MSB"), True),
    ("WAVeform:STARt", 0, "int", True),
    ("WAVeform:POINt", 0, "int", True),
    ("WAVeform:INTerval", 1, "int", True),
    ("WAVeform:MAXPoint", 5000000, "int", False),
]


class FakeScope(Transport):
    name = "fake"

    def __init__(self, *, points: int | None = None, idn: str = FAKE_IDN, page_cap: int | None = None,
                 maxp: int = 5000000, byte_order_command: bool = True, ese_supported: bool = True,
                 ese: int = 0):
        self.state: dict[str, object] = {}
        self.entries: list[tuple[str, object, bool]] = []
        for pattern, default, kind, writable in _ENTRIES:
            self.state[pattern] = default
            self.entries.append((pattern, kind, writable))
        self.state["WAVeform:MAXPoint"] = maxp
        self._points_fixed = points  # None: the point count follows the depth and timebase (as the real unit does)
        self._vt = 1_000_000.0  # virtual time: Scope(sleep=fake.advance, wallclock=fake.now) runs the lag models without waiting
        # OBSERVED 2026-12-11 (live-lan-probe4 B2, LAN and USB alike): a value query sent less than about 18 ms after `:MEAS ON` answers "The number of
        # measurements is zero" (41 of 57 LAN trials, 15 of 25 USB), one sent 18 ms or later almost never (2 of 113 LAN, 0 of 35 USB); after a null a number
        # came within 100 ms in 107 of 128 LAN null cases and after 0.647 to 0.746 s in the other 21 (a slow reply of the second re-query; raw b2.jsonl). The fake models a window in VIRTUAL time (`now()`; a test
        # that wants it to run out passes `sleep=fake.advance` to the Scope): `meas_null_window_s` seconds after `:MEAS ON` every value query answers the null text.
        # 0.0 (default): never, as before.
        self.meas_null_window_s = 0.0
        self._meas_on_vt: float | None = None
        self.measure_lag_s = 0.0  # after a vertical or timebase change `:MEAS:SIMP:VAL?` answers a stale constant for this long (measured: seconds)
        self.measure_jitter = False  # fresh readings differ slightly from read to read, as a noisy signal's do
        self._meas_change_vt: float | None = None
        self._jit = 0
        self.stale_reads = 0  # after a depth change, this many rate/point queries answer the OLD values (measured: ~1-1.5 s)
        self._stale: tuple[float, int, int] | None = None
        self.numacq = 9000
        self.idn = idn
        self.ese_supported = ese_supported  # *ESE is IEEE 488.2 but was never tried on the real unit
        self.ese = ese
        self.page_cap = page_cap  # quirk: never return more than this per DATA?
        self.byte_order_command = byte_order_command  # :WAV:BYT is EN11G only
        self.errors: list[str] = []
        self._src_levels: dict = {}  # (names, source) -> level written while that source was selected (interval, runt, dropout)
        self.esr = 0
        self.png = make_png()
        self.log: list[tuple[str, float | None]] = []
        self.replies: list[bytes] = []
        self.busy_reads = 0
        self.countdown: int | None = None
        self._dead = False
        self._write_dead = False  # hang class 2: USB bulk-OUT writes time out
        self.off_channel_reads = 0
        self.closed = False
        self.trigger_status = "Auto"
        self.stop_after_polls = 2
        self._armed_polls = 0
        self.measure_items: set[str] = set()
        self.measure_values = {"PKPK": 2.0, "MEAN": 0.5, "FREQ": 1000.0, "RMS": None}
        self.wedge_cause: str | None = None
        self.ignore_timebase_writes = 0  # timebase scale writes silently ignored (settling)
        self.wedge_delay = 0  # commands still answered after the -200 of a cursor wedge
        self.stored: list[str] = []  # SAVE/RECall commands received
        self.cleared = 0
        self.history_frame = 1
        self.adv_unmeasurable: set[int] = set()  # advanced items whose value/statistics answer `****`
        self.mask_total = 0 # the mask-test pass/total count the fake reports; 38 once operate has been ON (observed)
        self.selfcal_started = False
        # DEAD ACQUISITION (observed for hours on the real unit): every status and setting looks normal, but nothing is acquired: the
        # counter is flat at 0, a run leaves the status at `Arm`, and a forced or single trigger never completes. It survives a reset.
        self.acq_dead = False
        # THE FINDING OF 2026-12-09 (one unit, 4 of 4): a waveform fetch of a RUNNING acquisition leaves the unit apparently fine, but
        # the next stop followed by a run never acquires again (dead acquisition, until a power cycle). `poisoned` is set by a
        # `:WAV:DATA?` answered while running; the next `:TRIG:STOP` turns it into `acq_dead`. Which `:WAV:` command does it is not
        # known: the fake models the data query only.
        self.poisoned = False
        self.running_data_reads = 0  # how many `:WAV:DATA?` the fake answered while running
        # Observed once (2026-12-09 11:59:49-50, fresh boot): the REMOTE lock switched ON at the fetch of a running acquisition. The fake
        # switches `SYSTem:REMote` ON when `:WAV:DATA?` is answered while running; every fetch test asserts it stays OFF.
        # `stop_ignored`: `:TRIG:STOP` is accepted and changes nothing (a stop that did not take). `after_data_hook(fake)`: called after
        # every `:WAV:DATA?` answer (a test can restart the unit mid-read with it). `counter_settle_s`: after `:COUN ON` the counter reads
        # 0.0 for this long (virtual seconds; observed on the real unit: 0.0 at 0.3 s, the real value two seconds later).
        self.stop_ignored = False
        self.after_data_hook = None
        self.counter_settle_s = 0.0
        self._counter_on_vt: float | None = None
        # The counter may SATURATE: it read 9644 on a live unit, the same number `:HISTory:FRAMe?` read later. The fake caps it, so a healthy,
        # long-running fake reads flat at the cap. `numacq_script`: the next replies, first to last (tests: a restart, a reset).
        self.numacq_cap = 9644
        self.numacq_script: list[int] = []
        # Self-calibration model (measured: the command is accepted with no reply, the unit is then silent for minutes, answers again
        # while its "Self Cal finished" dialog is still up, with the error queue empty and no setting changed). `selfcal_s`: how long
        # it is busy (inf: never comes back). `selfcal_mode`: "silent" (bulk-OUT accepted and queued, nothing answered) or "nak"
        # (bulk-OUT writes block until it is over, or time out).
        self.selfcal_s = 300.0
        self.selfcal_mode = "silent"
        self.selfcal_until: float | None = None
        self.selfcal_queue: list[str] = []
        self.selfcal_log: list[tuple[float, str, float | None]] = []  # (virtual time, command, timeout) of every write after the start
        self.wave = {"WVTP": "SINE", "FRQ": "1000", "AMP": "3", "OFST": "0"}
        self.wave_output = False
        self.generic: dict[tuple, str] = {}  # values written to queries that only the defaults fixture knows
        self.levels: dict[str, float] = {}  # source,level style settings (PATTern/DELay LEVel)
        # decode result model: the reply text per upper-cased protocol (tests can replace an entry), `iic_cut` returns the cut IIC reply, and the CAN
        # result is the garbage reply unless the unit's CAN signal type equals `can_dominant` (the wire: CANH = dominant HIGH, observed)
        self.decode_results: dict[str, str] = dict(OBSERVED_RESULTS)
        self.iic_cut = False
        self.can_dominant = "CANH"
        self.spi_data: list[str] | None = None  # the last accepted `:TRIGger:SPI:DATA` list
        self.spi_data_sent: list[str] = []      # every argument text received by `:TRIGger:SPI:DATA`, accepted or not
        # search INTerval limit pairs (observed 2026-12-10 13:03-13:04): the (tlower, tupper) stored for each limit mode OTHER than the one in force, keyed by the upper-cased limit mode
        self.search_interval_pairs: dict[str, tuple[str, str]] = {}

    def now(self) -> float:
        return self._vt

    def advance(self, seconds: float) -> None:
        self._vt += seconds

    @property
    def points(self) -> int:
        if self._points_fixed is not None:
            return self._points_fixed
        return int(self._model()[1])

    @points.setter
    def points(self, value: int) -> None:
        self._points_fixed = value

    def _on_channels(self) -> list[int]:
        return [n for n in (1, 2, 3, 4) if self.state[f"CHANnel{n}:SWITch"]]

    def _model(self) -> tuple[float, float]:
        """(sample rate, points) the unit reports once settled: rate = min(max rate, depth / window), points = min(depth, rate x window)."""
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([KM]?)", str(self.state["ACQuire:MDEPth"]).upper())
        depth = float(m.group(1)) * {"": 1, "K": 1e3, "M": 1e6}[m.group(2)]
        window = 10 * float(self.state["TIMebase:SCALe"])
        on = self._on_channels()
        maxrate = 2e9 if len(on) == 1 or tuple(on) in ((1, 3), (2, 4), (1, 4), (2, 3)) else 1e9
        rate = min(maxrate, depth / window)
        return rate, min(depth, rate * window)

    @property
    def wedged(self) -> bool:
        """Hung, or about to hang (a delayed wedge whose -200 is still readable)."""
        return self._dead or self._write_dead or self.countdown is not None

    @wedged.setter
    def wedged(self, value: bool) -> None:
        self._dead = bool(value)

    # ---- Transport
    def _selfcal_flush(self) -> None:
        if self.selfcal_until is not None and self._vt >= self.selfcal_until:
            self.selfcal_until = None
            queued, self.selfcal_queue = self.selfcal_queue, []
            for c in queued:
                reply = self.respond(c)
                if reply is not None:
                    self.replies.append(reply)

    def write(self, command, timeout=None):
        if self._write_dead:
            raise WriteTimeout("USB write timed out: [Errno 60] Operation timed out")  # measured after the list setter
        text = command.decode("ascii") if isinstance(command, bytes) else command
        self._selfcal_flush()
        if self.selfcal_until is not None:
            self.selfcal_log.append((self._vt, text.strip(), timeout))
            if self.selfcal_mode == "nak":
                wait = self.selfcal_until - self._vt
                if timeout is None or timeout < wait:
                    self._vt += 5.0 if timeout is None else timeout  # the transfer is cancelled at its timeout
                    raise WriteTimeout("USB write timed out: [Errno 60] Operation timed out")
                self._vt = self.selfcal_until  # blocked until the unit is back, then accepted
                self._selfcal_flush()
            else:
                self.selfcal_queue.append(text.strip())  # accepted by the USB layer, processed when the unit is back
                return
        self.log.append((text.strip(), timeout))
        reply = self.respond(text.strip())
        if reply is not None:
            self.replies.append(reply)

    def read_patient(self, timeout, clock=None):
        """One patient wait: the reply if the unit answers within `timeout`, else None (virtual time moves on); no recovery."""
        self._selfcal_flush()
        if self.selfcal_until is not None:
            if self._vt + timeout < self.selfcal_until:
                self._vt += timeout
                return None
            self._vt = self.selfcal_until
            self._selfcal_flush()
        if self.replies:
            return self.replies.pop(0)
        self._vt += timeout
        return None

    def read_message(self, timeout=None):
        self._selfcal_flush()
        if self.selfcal_until is not None:
            self._vt += timeout if timeout is not None else 5.0
            raise NoReply("no reply from the scope (timed out)")
        if self.busy_reads > 0:
            self.busy_reads -= 1  # busy: this read times out and the reply it was waiting for is lost
            self.replies.clear()
            raise NoReply("no reply from the scope (timed out)")
        if not self.replies:
            raise NoReply("no reply from the scope (timed out)")
        return self.replies.pop(0)

    def busy_for(self, reads: int) -> None:
        self.busy_reads = reads

    def close(self):
        self.closed = True

    # ---- helpers for tests
    def commands(self) -> list[str]:
        return [c for c, _ in self.log]

    def writes(self) -> list[str]:
        return [c for c in self.commands() if "?" not in c.split(" ")[0]]

    def push_error(self, code: int, text: str) -> None:
        self.errors.append(f'{code},"{text}"')
        self.esr |= 32 if -200 < code <= -100 else 0

    def _factory_reset(self, buzzer: bool | None) -> None:
        """Measured on the unit: `*RST` and `:RECall:FDEFault` restore the channel, timebase,
        acquisition, trigger, DVM and counter settings (each takes 8-9 s and `*OPC?` waits), but
        leave `*ESE`, the `:WAV:*` readout pointers, the display and the language alone; recall
        default also switches the buzzer off."""
        keep = {k: v for k, v in self.state.items() if k.startswith("WAVeform:")}
        ese, log, replies, dead, vt = self.ese, self.log, self.replies, self.acq_dead, self._vt
        self.__init__(points=self._points_fixed, idn=self.idn, page_cap=self.page_cap,
                      byte_order_command=self.byte_order_command, ese_supported=self.ese_supported)
        self.state.update(keep)
        self.ese, self.log, self.replies = ese, log, replies
        self.acq_dead = dead
        self._vt = vt  # a reset does not turn the clock back
        if buzzer is not None:
            self.state["SYSTem:BUZZer"] = buzzer

    def reset_wedge(self) -> None:
        self._dead = False
        self._write_dead = False
        self.countdown = None
        self.wedge_cause = None
        self.replies.clear()

    def _wedge(self, cause: str, delay: int = 0) -> None:
        """Log -200 and hang: at once, or after answering `delay` more commands."""
        self.push_error(-200, "Execution error")
        self.wedge_cause = cause
        if delay:
            self.countdown = delay
        else:
            self._dead = True

    # ---- the instrument
    _SAFE_CURSOR = re.compile(r"\s*:?(CURS|CURSOR)(:(TAGS|TAGSTYLE|XREF|XREFERENCE|YREF|YREFERENCE))?\s*\?\s*")

    def respond(self, command: str) -> bytes | None:
        """One program message. Like the instrument's parser (as assumed): a line break (CR, LF) or NUL ends a message and the rest
        runs as a new one, `;` separates commands inside one (a segment without a leading colon is relative to the previous one's
        path), every segment is answered, and the replies of a compound are joined with `;`. Segments are never skipped: a cursor
        value query hidden anywhere in the text wedges the fake whatever precedes it."""
        if len(re.split(r"[;\r\n\x00]", command)) == 1:
            return self._respond_one(command)
        replies = []
        for line in re.split(r"[\r\n\x00]", command):
            path: list[str] = []
            for seg in line.split(";"):
                if not seg.strip():
                    continue
                if not seg.lstrip().startswith((":", "*")) and len(path) > 1:
                    seg = ":" + ":".join(path[:-1]) + ":" + seg.strip()
                head = seg.strip().split(" ")[0].rstrip("?").lstrip(":")
                path = head.split(":") if head and not head.startswith("*") else []
                r = self._respond_one(seg)
                if r:
                    replies.append(r.rstrip(b"\n"))
        return b";".join(replies) + b"\n" if replies else None

    def _respond_one(self, command: str) -> bytes | None:
        if self._dead:
            return None  # the SCPI processor is gone: nothing is ever answered
        if self.countdown is not None:
            if self.countdown <= 0:
                self._dead, self.countdown = True, None
                return None
            self.countdown -= 1
        return self._respond(command)

    def _respond(self, command: str) -> bytes | None:
        if "?" in command and re.search(r"(?i)CURSOR_MI", command):
            # the older-style long spelling (`CURSOR_MITEM?`), and any abbreviation of the MITem part from two letters: the fake is
            # more forgiving than the driver's matcher on purpose
            self._wedge("cursor MITem? in the older-style spelling", delay=self.wedge_delay)
            return None
        if self._is_mitem_query(command):
            # THE ONE command that hangs the real unit: five of five sends (cursors off three times, ON in MANual,X once, plus the
            # 2026-12-07 sequence): no reply, and then nothing, whatever follows. Forgiving on purpose (any abbreviation from two
            # letters, a numeric suffix, any text after it), so that a spelling the driver misses wedges the fake.
            self._wedge("cursor MITem? (hung the real unit with cursors on and off)", delay=self.wedge_delay)
            return None
        if self._cursor_value_query_with_cursors_off(command) and not self._answers_with_cursors_off(command):
            # observed 2026-12-09 15:08 (cursors off): X1?, X2?, XDELta?, IXDelta?, Y1? got no reply and -200 and the unit stayed alive
            # every time; MODE? and SOURce1? answered. The other cursor queries (Y2?, YDELta?, SOURce2?) are assumed alike.
            self.push_error(-200, "Execution error")
            return None
        cm = re.match(r"\s*:*\s*([A-Za-z]+)\d*\s*:+\s*([A-Za-z]+)(\d*)_?\s*(\?)?", command)
        if cm and len(cm.group(1)) >= 2 and "CURSOR".startswith(cm.group(1).upper()):
            word, suffix, q = cm.group(2).upper(), cm.group(3), bool(cm.group(4))
            if q and word.startswith("SOUR") and suffix == "2" and self.state["CURSor:MODE"].upper().startswith("MAN"):
                # observed with cursors ON in MANual,X (12:13:36 and 12:15:58): no reply and -200, the unit stays alive
                self.push_error(-200, "Execution error")
                return None
            if q and self.state["CURSor:MODE"].upper().replace(" ", "") == "MANUAL,X" and (word + suffix) in ("Y1", "Y2", "YDEL", "YDELTA"):
                return b"***\n"  # observed: not applicable in X mode
            if q and word in ("IXD", "IXDEL", "IXDELTA"):
                x = self.state["CURSor:XDELta"]
                return (_f(1.0 / x) if x else "***").encode() + b"\n"
        mnemonics, is_query, args = header_parts(command)
        if not mnemonics:
            return None
        head = mnemonics[0]
        if head.upper() == "HIST":
            # observed 2026-12-09 (15:17 to 15:37, five times, and 17:38 through the MCP server): the history subsystem answers only the
            # full spelling `HISTory`; the short form `HIST` is an undefined header for every query and set (no reply, -113)
            return self._undefined(command, is_query)
        if head == "*IDN":
            return self.idn.encode() + b"\n"
        if head == "*OPT":
            return b"0,0,0,0,0,0,0,0,0,0,0\n"
        if head == "*OPC":
            return b"1\n"
        if head == "*ESE":
            if not self.ese_supported:
                return self._undefined(command, is_query)
            if is_query:
                return f"{self.ese}\n".encode()
            try:
                value = int(parse_float(args))
                if not 0 <= value <= 255:
                    raise ValueError
            except ValueError:
                self.push_error(-224, "Illegal parameter value")
                return None
            self.ese = value
            return None
        if head == "*STB":
            return b"0\n"
        if head == "*ESR":
            value, self.esr = self.esr, 0
            return f"{value}\n".encode()
        if head == "*CLS":
            self.errors.clear()
            self.esr = 0
            return None
        if head == "*RST":
            self._factory_reset(buzzer=None)
            return None
        if header_matches("SYSTem:ERRor", mnemonics) and is_query:
            return (self.errors.pop(0) if self.errors else '0,"No error"').encode() + b"\n"
        computed = self._computed_query(mnemonics, is_query, args, command)
        if computed is not NotImplemented:
            return computed
        sdg = self._sdg(command, mnemonics, is_query, args)
        if sdg is not NotImplemented:
            return sdg
        if header_matches("AUToset", mnemonics) and not is_query:
            return None
        if header_matches("RECall:FDEFault", mnemonics) and not is_query:
            self._factory_reset(buzzer=False)
            return None
        if header_matches("COUNter:TOTalizer:RESet", mnemonics) and not is_query:
            if args.strip():
                # never sent to the real unit: only the BARE command was (2026-12-09 15:16:18.953); a form with an argument is not modelled
                self.push_error(-113, f"Undefined header;{command}")
                return None
            self.totalizer_resets = getattr(self, "totalizer_resets", 0) + 1  # observed: the counter reading went to 0
            return None
        if header_matches("TRIGger:RUN", mnemonics) and not is_query:
            self.trigger_status = "Arm" if self.acq_dead else "Auto"
            self.numacq = 0  # measured: it reads 0 after a run
            return None
        if header_matches("TRIGger:STOP", mnemonics) and not is_query:
            if self.stop_ignored:
                return None
            self.trigger_status = "Stop"
            if self.poisoned:
                self.acq_dead = True  # the unit looks fine until this stop; the run after it never acquires
            return None
        if header_matches("TRIGger:STATus", mnemonics) and is_query:
            if self.trigger_status == "Ready" and not self.acq_dead:
                self._armed_polls += 1
                if self._armed_polls >= self.stop_after_polls:
                    self.trigger_status = "Stop"
            return self.trigger_status.encode() + b"\n"
        if header_matches("TRIGger:EDGE", mnemonics, prefix=True) and is_query \
                and self.state["TRIGger:TYPE"] != "EDGE":
            if header_matches("TRIGger:EDGE:LEVel", mnemonics) and self.state["TRIGger:TYPE"].upper() in ("PULSE", "PULS"):
                return b"0.00E+00\n"  # observed (2026-12-08, once): answered under type PULSe, the unit stayed alive
            # observed 2026-12-09 15:08:16 under SLOPe, UART and INTerval: LEVel?, SOURce?, SLOPe? all answered (no hang); the generic
            # entries below answer with the stored values
        if header_matches("ACQuire:POINts", mnemonics) and is_query:
            if self._stale and self._stale[2] > 0:
                self._stale = (self._stale[0], self._stale[1], self._stale[2] - 1)
                return (_f(float(self._stale[1])) + "\n").encode()
            return (_f(float(self.points)) + "\n").encode()
        if header_matches("ACQuire:SRATe", mnemonics) and is_query and self._points_fixed is None:
            if self._stale and self._stale[2] > 0:
                return (_f(self._stale[0]) + "\n").encode()
            return (_f(self._model()[0]) + "\n").encode()
        if header_matches("ACQuire:NUMACq", mnemonics) and is_query:
            if self.numacq_script:
                return f"{self.numacq_script.pop(0)}\n".encode()
            if self.acq_dead:
                return b"0\n"
            if self.trigger_status not in ("Stop", "FStop"):
                self.numacq = min(self.numacq + 1, self.numacq_cap)
            return f"{self.numacq}\n".encode()
        if header_matches("PRINt", mnemonics) and is_query:
            return self.png + b"\n" if args.upper() == "PNG" else self._undefined(command, is_query)
        if header_matches("WAVeform:PREamble", mnemonics) and is_query:
            return self._preamble()
        if header_matches("WAVeform:DATA", mnemonics) and is_query:
            return self._data()
        if header_matches("WAVeform:BYTeorder", mnemonics) and not is_query and not self.byte_order_command:
            return self._undefined(command, is_query)
        if header_matches("HISTory", mnemonics) and not is_query and args.strip().upper() in ("ON", "OFF"):
            # observed (2026-12-26, one unit): a running AUTO scope read Stop after history ON and Auto after OFF
            # not observed: OFF after a scope that was already stopped before ON; the fake answers Auto there too
            on = args.strip().upper() == "ON"
            if on != self._on("HISTory"):  # only a change of the switch moves the status
                self.trigger_status = "Stop" if on else "Auto"  # (no return: the generic setter does the rest)
        if header_matches("MEASure", mnemonics) and not is_query and args.strip().upper() == "ON":
            self._meas_on_vt = self._vt  # (no return: the generic setter below does the rest)
        if header_matches("MEASure:SIMPle:ITEM", mnemonics) and not is_query:
            name, _, flag = args.partition(",")
            (self.measure_items.add if flag.strip().upper() == "ON" else self.measure_items.discard)(
                name.strip().upper())
            return None
        if header_matches("MEASure:SIMPle:VALue", mnemonics) and is_query:
            item = args.upper()
            if not self.state["MEASure"]:
                return b"The number of measurements is zero\n"  # observed (2026-12-08, PKPK, measurement OFF): no hang
            if self.meas_null_window_s and self._meas_on_vt is not None and self._vt < self._meas_on_vt + self.meas_null_window_s:
                return b"The number of measurements is zero\n"  # observed 2026-12-11: right after `:MEAS ON`, error queue empty
            if item not in self.measure_items:
                # never tried with measurement on and the item off; modelled like the observed measurement-off answer (no wedge)
                return b"The number of measurements is zero\n"
            if item not in self.measure_values:
                return self._undefined(command, is_query)
            v = self.measure_values[item]
            if self.measure_lag_s and self._meas_change_vt is not None and self._vt < self._meas_change_vt + self.measure_lag_s:
                return b"5.208E-02\n"  # measured: the previous range's value, unchanged read after read
            if self.measure_jitter and v is not None:
                self._jit += 1
                v = v * (1 + 0.05 * self._jit)  # visible in the fake's 3-digit formatting
            return b"****\n" if v is None else _f(v).encode() + b"\n"
        if header_matches("DVM:CURRent", mnemonics) and is_query and not self.state["DVM"]:
            return b"0.00E+00\n"  # observed (2026-12-08): answered with the DVM off, no hang
        if header_matches("COUNter:CURRent", mnemonics) and is_query and not self.state["COUNter"]:
            return b"0.00E+00\n"  # observed (2026-12-08): answered with the counter off, no hang
        if header_matches("COUNter:CURRent", mnemonics) and is_query and self._counter_on_vt is not None \
                and self._vt < self._counter_on_vt + self.counter_settle_s:
            return b"0.00E+00\n"  # observed (2026-12-09): 0.0 at once and 0.3 s after switching the counter on
        if header_matches("COUNter", mnemonics) and not is_query and args.strip().upper() in ("ON", "1"):
            self._counter_on_vt = self._vt  # (the entry below still sets it)
        for pattern, kind, writable in self.entries:
            if self._matches(pattern, mnemonics):
                return self._entry(pattern, kind, writable, command, is_query, args)
        if self._is_hang_setter(mnemonics, is_query):
            # measured: the 20-value list setter was followed by USB bulk-OUT write timeouts
            self._write_dead = True  # the setter itself was accepted; every LATER write times out
            self.wedge_cause = "list-valued X/L/H trigger setter (measured hang)"
            return None
        g = self._generic(mnemonics, is_query, args, command)
        if g is not NotImplemented:
            return g
        return self._undefined(command, is_query)

    @staticmethod
    def _is_mitem_query(segment: str) -> bool:
        m = re.match(r"\s*:*\s*([A-Za-z]+)\d*\s*:+\s*([A-Za-z]+)\d*_?", segment)
        return bool(m and "?" in segment and len(m.group(1)) >= 2 and "CURSOR".startswith(m.group(1).upper())
                    and len(m.group(2)) >= 2 and "MITEM".startswith(m.group(2).upper()))

    @staticmethod
    def _answers_with_cursors_off(segment: str) -> bool:
        """MODE? and SOURce1? answered with cursors off (observed 2026-12-09 15:08:17); they are handled by the generic entries."""
        m = re.match(r"\s*:*\s*[A-Za-z]+\d*\s*:+\s*([A-Za-z]+)(\d*)_?\s*\?\s*$", segment)
        if not m:
            return False
        word, suffix = m.group(1).upper(), m.group(2)
        return ("MODE".startswith(word) and len(word) >= 2) or (word.startswith("SOUR") and "SOURCE".startswith(word) and suffix == "1")

    def _cursor_value_query_with_cursors_off(self, segment: str) -> bool:
        if self.state["CURSor"]:
            return False
        m = re.match(r"\s*:*\s*([A-Za-z]+)\d*", segment)
        if not m or len(m.group(1)) < 2 or not "CURSOR".startswith(m.group(1).upper()):
            return False
        return "?" in segment and not self._SAFE_CURSOR.fullmatch(segment.upper())

    def _gq(self, query: str) -> str:
        mn, _, _ = header_parts(query)
        r = self._generic(mn, True, "", query)
        return r.decode().strip() if isinstance(r, bytes) else ""

    def _on(self, name: str) -> bool:
        if name in self.state:
            return bool(self.state[name])
        return self._gq(f":{name}?").upper() == "ON"

    def _computed_query(self, mnemonics, is_query, args, command):
        """Value/result queries of features that are off (they answer a stale or empty value, as observed 2026-12-09 15:08; history
        TIME? gets no reply and -200) and the one-off commands of the surface tools."""
        n = tuple(a for a, _ in _norm(mnemonics))
        digits = [d for _, d in _norm(mnemonics)]
        up = [m.upper() for m in mnemonics]
        if len(up) == 4 and up[0].startswith("DEC") and up[2] == "CAN" and up[3] == "SIGN" or \
                len(up) == 3 and up[0].startswith("TRIG") and up[1] == "SPI" and up[2] == "DLEN":
            # TEST FIXTURE, NOT OBSERVED: these short forms were never sent; the rule keeps the driver on the logged long forms (the decode subsystem did
            # answer `DEC:BUS1:SPI:DLEN?`)
            return self._undefined(command, is_query)
        if is_query and len(n) == 4 and n[0].startswith("MEAS") \
                and n[1].startswith("ADV") and re.fullmatch(r"P", n[2]) and n[3].startswith(("VAL", "STAT", "SHI")):
            k = digits[2]
            if n[3].startswith("VAL") and not self.state["MEASure"]:
                return b"0.000000E+00\n"  # observed (2026-12-08, P1, measurement OFF, mode SIMPle): no hang
            ok = self.state["MEASure"] and self._gq(":MEAS:ADV:LIN?") != "" and self.state["MEASure:MODE"] == "ADVanced" \
                and self._gq(f":MEASure:ADVanced:P{k}?").upper() == "ON"
            if n[3].startswith("STAT") and ok and not self.state["MEASure:ADVanced:STATistics"]:
                # observed (2026-12-09 12:53:45): P1 STAT? MEAN with statistics OFF answered the text OFF. The other statistics were
                # never sent with statistics off; modelled alike (the text OFF), below
                ok = False
            if not ok:
                # observed 2026-12-09 15:08:03 (measurement OFF): P1 STAT? MEAN answered the text OFF. The other off states were never
                # sent; modelled alike (the text OFF for a statistic, zeros for a value), never a wedge
                return b"OFF\n" if n[3].startswith("STAT") else b"0.000000E+00\n"
            if int(k) in self.adv_unmeasurable:
                return b"****\n"  # observed 2026-12-09 13:37:39: type DUTY on a flat input answered `****`
            return (b"1.50E+00\n" if n[3].startswith("VAL") else b"1.50E+00\n")
        if not is_query and len(n) == 4 and n[0].startswith("MEAS") and n[1].startswith("ADV") and n[2].startswith("STAT") \
                and n[3].startswith("RES"):
            return None  # observed 2026-12-09 12:53:43: accepted, the statistics count restarted (2E+00 afterwards)
        if is_query and len(n) == 2 and n[0].startswith("MTES") and n[1].startswith("COUN"):
            if not self.state["MTESt"]:
                # observed 2026-12-09 15:08:07 (mask test OFF): the STALE counts of the earlier run, no hang
                return f"FAIL,0,PASS,{self.mask_total},TOTAL,{self.mask_total}\n".encode()
            # observed 2026-12-09 12:55: `FAIL,0,PASS,0,TOTAL,0` with operate OFF at first, `FAIL,0,PASS,38,TOTAL,38` once
            # operate had been ON, and the same after it went OFF again
            if self._on("MTESt:OPERate"):
                self.mask_total = 38
            return f"FAIL,0,PASS,{self.mask_total},TOTAL,{self.mask_total}\n".encode()
        if is_query and len(n) == 2 and n[0].startswith("SEAR") and n[1].startswith(("COUN", "EVEN")):
            if not self.state["SEARch"]:
                return b"0\n"  # observed 2026-12-09 15:08:03 (search OFF): COUNt? and EVENt? both answered 0, no hang
            return b"3\n" if n[1].startswith("COUN") else b"1\n"
        if is_query and len(n) == 2 and n[0].startswith("HIST") and n[1].startswith(("FRAM", "TIME", "LIST")):
            if not self._on("HISTORy"):
                if n[1].startswith("FRAM"):
                    return b"0\n"  # observed 2026-12-09 15:08:03 (history OFF): FRAMe? answered 0
                # observed 15:08:07: TIME? got no reply and -200 and the unit stayed alive. LIST? was never sent: modelled alike
                self.push_error(-200, "Execution error")
                return None
            # observed 2026-12-09: the frame reads back as set, and the time comes as `HH: MM: SS. uuuuuu`
            return f"{self.history_frame}\n".encode() if n[1].startswith("FRAM") else b"07: 48: 09. 253827\n"
        if not is_query and len(n) == 2 and n[0].startswith("HIST") and n[1].startswith("FRAM"):
            self.history_frame = max(1, min(48, int(float(args))))  # the observed unit had 48 frames
            return None
        if is_query and len(n) == 3 and n[0].startswith("DEC") and n[1].startswith("BUS") and n[2].startswith("RES"):
            if not self._on("DECode") or not self._on(f"DECode:BUS{digits[1]}"):
                # observed 2026-12-09 15:08:07 (decode OFF): an empty table, `i2c,address,data;`, no hang
                return b"i2c,address,data;\n"
            proto = self._gq(f":DECode:BUS{digits[1]}:PROTocol?").upper()
            text = self.decode_results.get(proto)
            if text is None:
                return b"\n"
            if proto == "UART" and digits[1] == "2" and self._gq(":DECode:BUS2:FORMat?").upper() == "HEX" and text == OBSERVED_RESULTS["UART"]:
                text = OBSERVED_UART_HEX_BUS2
            if proto == "IIC" and self.iic_cut:
                text = OBSERVED_RESULT_VARIANTS["iic_cut"]
            if proto == "CAN" and self._gq(f":DECode:BUS{digits[1]}:CAN:SIGNal?").upper() != self.can_dominant:
                text = OBSERVED_RESULT_VARIANTS["can_wrong_signal"]
            return text.encode() + b"\n"
        if len(n) == 3 and n[0].startswith("TRIG") and n[1] == "SPI" and n[2] == "DATA":
            # observed 2026-12-09 16:27-16:38 (type SPI, DLENgth 8): DATA? gets no reply and no error; the set takes one 0, 1 or X per bit, comma
            # separated, DLENgth values (`1,0,1,0,0,1,0,1` accepted); `1`, `0,1`, `1,1`, `1,X` answered -200, `10100101`, `165`, `0xA5`, `A5`,
            # `7,1`, `8,1`, `2,0` answered -224; with another trigger type every setter of the type answers -200
            if is_query:
                return None
            self.spi_data_sent.append(args.strip())
            if str(self.state["TRIGger:TYPE"]).upper() != "SPI":
                self.push_error(-200, "Execution error")
                return None
            items = [x.strip().upper() for x in args.split(",")]
            if any(x not in ("0", "1", "X") for x in items):
                self.push_error(-224, "Illegal parameter value")
                return None
            if len(items) != int(parse_float(self._gen_value("TRIGGER", "SPI", "DLENGTH") or "8")):
                self.push_error(-200, "Execution error")
                return None
            self.spi_data = items
            return None
        if is_query and len(n) == 2 and n[0].startswith("FUNC") and n[1].startswith("INV") \
                and not str(self.state.get(f"FUNCtion{digits[0]}:OPERation", "ADD")).upper().startswith(("ADD", "SUBT", "MULT", "DIV")):
            # observed 2026-12-09 13:27:37 (FFT) and 15:29:03-15:29:58 (16 more operations and FILTer): `:FUNCtion1:INVert?` got no reply
            # and -200 under every operation except ADD, SUBTract, MULTiply and DIVision; the unit stayed alive
            self.push_error(-200, "Execution error")
            return None
        if is_query and len(n) == 4 and n[0].startswith("FUNC") and n[2].startswith("FILT") and n[3].startswith(("HFR", "LFR")):
            ftype = self._gq(f":FUNCtion{digits[0]}:FILTer:TYPe?").upper()
            if not str(self.state.get(f"FUNCtion{digits[0]}:OPERation", "ADD")).upper().startswith("FILT") or \
                    (n[3].startswith("HFR") and not ftype.startswith(("BPAS", "BREJ"))):
                # measured: not under another operator; observed 2026-12-09 15:31: HFRequency? answers under BPASs and BREJect only
                self.push_error(-200, "Execution error")
                return None
        if not is_query and len(n) == 2 and n[0].startswith("REF") and n[1].startswith("DATA"):
            self.stored.append(command)
            return None
        if not is_query and len(n) == 3 and n[0].startswith("MTES") and n[1].startswith("MASK") and n[2].startswith("CRE"):
            self.stored.append(command)
            return None
        if not is_query and len(n) == 2 and n[0].startswith("SYST") and n[1].startswith("SELFC"):
            self.selfcal_started = True
            self.selfcal_until = self._vt + self.selfcal_s
            return None
        if is_query and len(n) == 2 and n[0].startswith("SYST") and n[1].startswith("SELFC"):
            return b"DONE\n"
        if not is_query and len(n) == 2 and n[0].startswith(("SAVE", "RECA")) and not n[1].startswith("FDEF"):
            self.stored.append(command)
            return None
        if not is_query and ((len(n) == 2 and n[0].startswith("ACQ") and n[1].startswith("CSW"))
                             or (len(n) == 2 and n[0].startswith("DISP") and n[1].startswith("CLE"))):
            self.cleared += 1
            return None
        return NotImplemented

    def _sdg(self, command, mnemonics, is_query, args):
        """The SDG-style generator commands (`C1:BSWV?`): answered on the real unit although *OPT? lists no option."""
        if not mnemonics or not re.fullmatch(r"C1", mnemonics[0].upper()) or len(mnemonics) != 2:
            return NotImplemented
        which = mnemonics[1].upper()
        if which.startswith("BSWV") or which.startswith("BASIC"):
            if is_query:
                v = self.wave
                return (f"C1:BSWV WVTP,{v['WVTP']},FRQ,{v['FRQ']}HZ,PERI,0.001S,AMP,{v['AMP']}V,AMPVRMS,1.0605Vrms,"
                        f"MAX_OUTPUT_AMP,6V,OFST,{v['OFST']}V,HLEV,1.5V,LLEV,-1.5V,PHSE,0\n").encode()
            items = [x.strip() for x in args.split(",")]
            for k, v in zip(items[::2], items[1::2]):
                self.wave[k.upper()] = v
            return None
        if which.startswith("OUTP"):
            if is_query:
                return f"C1:OUTP {'ON' if self.wave_output else 'OFF'},LOAD,HZ,PLRT,NOR\n".encode()
            self.wave_output = args.split(",")[0].strip().upper() == "ON"
            return None
        if is_query and which.startswith("ARWV"):
            return b"C1:ARWV INDEX,2,NAME,StairUp\n"
        if is_query and which.startswith("SYNC"):
            return b"C1:SYNC OFF,TYPE,CH1\n"
        return NotImplemented

    @staticmethod
    def _is_hang_setter(mnemonics, is_query) -> bool:
        if is_query:
            return False
        norm = _norm(mnemonics)
        n = tuple(a for a, _ in norm)
        # the list setters only: `:TRIGger:DELay:SOURce2` (a channel) is a different setter and was set on 2026-12-09 15:44:22
        return any(len(n) == 3 and n[0].startswith("TRIG") and n[1].startswith(a) and n[2].startswith(b) and not norm[2][1]
                   for a, b in (("PATT", "INP"), ("DEL", "SOUR")))

    def _generic(self, mnemonics, is_query, args, command):
        norm = _norm(mnemonics)
        hit = None
        for key, (mn, default) in _GENERIC.items():
            if len(key) != len(norm):
                continue
            ok = True
            for (kn, kd), (cn, cd) in zip(key, norm):
                if kd != cd or not (kn == cn or (len(cn) >= 3 and kn.startswith(cn))):
                    ok = False
                    break
            if ok:
                hit = key, default
                break
        if hit is None:  # a numbered item the matrix only sampled (P3 when P1, P2 and P12 were asked)
            for key, (mn, default) in _GENERIC.items():
                if len(key) == len(norm) and all(kn == cn or (len(cn) >= 3 and kn.startswith(cn)) for (kn, _), (cn, _) in zip(key, norm)):
                    # TEST FIXTURE, not an observation: an item number nobody sampled borrows the default of a sampled item but keeps its OWN state (R43-13: the digits of
                    # the command are part of the key, so P5 no longer shares its value with P12)
                    hit = tuple((kn, cd) for (kn, _), (_, cd) in zip(key, norm)), default
                    break
        if hit is None:
            return NotImplemented
        key, default = hit
        names = tuple(a for a, _ in key)
        if names[-1] == "LEVEL" and names[0] == "TRIGGER" and names[1] in ("PATTERN", "DELAY") and not key[-1][1]:
            if is_query:
                if not args:
                    if self.state["TRIGger:TYPE"].upper().startswith(names[1][:4]):
                        self.push_error(-200, "Execution error")  # measured: bare query refused while the type is active
                        return None
                    return default.encode() + b"\n"
                src = args.strip().upper()
                if names[1] == "DELAY":  # observed 2026-12-09 15:44:24: `LEV? C1` -> 1.00E+00 (the bare number)
                    return _f(self.levels.get(src, 0.0)).encode() + b"\n"
                return f"{src},{_f(self.levels.get(src, 0.0))}".encode() + b"\n"
            src, _, val = args.partition(",")
            self.levels[src.strip().upper()] = parse_float(val)
            return None
        per_source = len(names) == 3 and names[0] == "TRIGGER" and names[1] in ("INTERVAL", "RUNT", "DROPOUT") and names[2] in ("LEVEL", "HLEVEL", "LLEVEL")
        if per_source:
            # observed 2026-12-10 (live check): the level of the interval, runt and dropout triggers belongs to the SELECTED SOURCE (C3 read its own 0 / 0.0 and -0.05 while C1
            # kept 0.3 or 0.6 and -0.4); a level written while another source was selected stays on that source. Modelled for those three types and these level fields only.
            src_now = self._gen_value("TRIGGER", names[1], "SOURCE").strip().upper()
            if is_query:
                return self._src_levels.get((names, src_now), default).encode() + b"\n"
        if is_query:
            if names == ("TRIGGER", "INTERVAL", "TUPPER") and self._gen_value("TRIGGER", "INTERVAL", "LIMIT").upper().startswith("INN"):
                # REPORT-ONLY clamp. Observed 2026-12-10 11:26 (live check): `TUPPer 5E-5` under INNer with the stored tlower 1E-4 read back 1.01E-4. NOT observed: whether the unit
                # stores the raw value (2026-12-09 15:23:27: tlower 2E-3 stored, `TUPP 1.1E-3` then `TLOW 9E-4` read back tupper 1.10E-03, which is what a raw store with a
                # report-only clamp gives, and not what a permanent clamp gives). So the raw value is kept and only the answer is clamped: max(raw, 1.01 x tlower) where the raw
                # value is not above the stored lower limit. The factor 1.01 is a FIXTURE fitted to the one observation.
                raw = parse_float(self.generic.get(key, default))
                tl = parse_float(self._gen_value("TRIGGER", "INTERVAL", "TLOWER"))
                if raw <= tl:
                    return _f(tl * 1.01).encode() + b"\n"
            return self.generic.get(key, default).encode() + b"\n"
        a = args.strip()
        try:
            if names in _OPTIONS:
                a = choose(a, _OPTIONS[names], "value")
            elif re.fullmatch(r"[-+]?\d\.\d+E[-+]\d+", default):
                a = _f(parse_float(a))
                if names[-1].endswith("THRESHOLD") and names[0] == "DECODE" and not is_query:
                    # observed 2026-12-10 (decode bus 2, every channel at 1 V/div): thresholds are stored in steps of 1/60 V (0.41 reads 0.417, 0.71 reads 0.717,
                    # 0.11 reads 0.117); applied here to every DECODE `*THRESHOLD` field on both buses and at any V/div (a test fixture beyond what was observed; the
                    # cause is not established). Trigger thresholds stay exact: none was ever seen off the step
                    a = _f(round(parse_float(a) * 60) / 60)
            elif default in ("ON", "OFF"):
                if a.upper() not in ("ON", "OFF", "1", "0"):
                    raise ValueError
                a = "ON" if a.upper() in ("ON", "1") else "OFF"
            elif re.fullmatch(r"[-+]?\d+", default):
                a = str(int(parse_float(a)))
        except ValueError:
            self.push_error(-224, "Illegal parameter value")
            return None
        if len(names) == 3 and names[0] == "TRIGGER" and self._trigger_quirk(names, a):
            return None
        if names in (("MEASURE", "THRESHOLD", "PERCENT"), ("MEASURE", "THRESHOLD", "ABSOLUTE")) and not is_query:
            # observed 15:15:14-15:15:15: the comma-list setters log -108 (Parameter not allowed) and apply; both queries answer the one stored triple
            trip = ",".join(_f(parse_float(x)) for x in args.split(","))
            for k in [k for k in _GENERIC if tuple(x for x, _ in k) in (("MEASURE", "THRESHOLD", "PERCENT"), ("MEASURE", "THRESHOLD", "ABSOLUTE"))]:
                self.generic[k] = trip
            self.push_error(-108, "Parameter not allowed")
            return None
        if len(names) == 3 and names[0] == "SEARCH" and (names[1], names[2]) in (("SLOPE", "SLOPE"), ("INTERVAL", "SLOPE"), ("PULSE", "POLARITY"),
                                                                              ("RUNT", "POLARITY")):
            # observed 2026-12-09 15:32:59-15:33:01: these four read back the OPPOSITE of what was written
            a = {"RISING": "FALLing", "FALLING": "RISing", "POSITIVE": "NEGative", "NEGATIVE": "POSitive"}.get(a.upper(), a)
        if names == ("TRIGGER", "PULSE", "TLOWER"):
            lim = next((self.generic.get(k, d) for k, (_mn, d) in _GENERIC.items()
                        if tuple(x for x, _ in k) == ("TRIGGER", "PULSE", "LIMIT")), "")
            if lim.upper().startswith("OUT") and not getattr(self, "_pulse_tupper_first", False):
                return None  # observed 2026-12-09 13:57:04: under OUTer 1.0E-04 was accepted without error and read back 2.00E-09
                # (applied at 15:22:06 when the upper limit had been set first)
        if len(names) == 3 and names[:2] == ("SEARCH", "INTERVAL") and names[2] in ("LIMIT", "TLOWER", "TUPPER"):
            return self._search_interval_write(names[2], a, key)
        if names == ("SEARCH", "COPY"):
            # observed 2026-12-10 (search ON, mode EDGE, trigger EDGE C1 1.65 V): `SEARch:COPY FROMtrigger` changed the search EDGE level (0 to 1.65, the trigger
            # level); source, slope and the trigger fields stayed. The other copy values were never sent (no model).
            if a.strip().upper().startswith("FROM"):
                tl = _f(float(self.state["TRIGger:EDGE:LEVel"]))
                for k in [k for k in _GENERIC if tuple(x for x, _ in k) == ("SEARCH", "EDGE", "LEVEL")]:
                    self.generic[k] = tl
            return None
        if names[0] == "SEARCH" and len(names) == 3 and names[1] in ("SLOPE", "RUNT") and names[2] == "LLEVEL":
            # observed 2026-12-10 (SLOPe, both levels 0): LLEVel 0.3 left HLEVel at 0.3 (a lower level raised above the upper one drags it); with a lower level
            # below the upper (RUNT -0.3) nothing moved. Applied to RUNT too as a TEST FIXTURE (the drag was seen in SLOPe).
            for k in [k for k in _GENERIC if tuple(x for x, _ in k) == ("SEARCH", names[1], "HLEVEL")]:
                if parse_float(a) > parse_float(self.generic.get(k, _GENERIC[k][1])):
                    self.generic[k] = a
        if names[0] == "FUNCTION":
            # observed 2026-12-10 (F1 to F4, function ON): SCALe 2E5 accepted and read back unchanged (5E4 applied; the 1E5 boundary is a TEST FIXTURE),
            # AVERage:NUM 8 answered -224 (4 and 16 applied), DIFF:DX 5 and 2 accepted and read back unchanged, LABel:TEXT FA (unquoted) answered -200
            if names[1:] == ("SCALE",) and parse_float(a) > 1e5 * (1 + 1e-9):
                return None
            if names[1:] == ("AVERAGE", "NUM") and a.strip() == "8":
                self.push_error(-224, "Illegal parameter value")
                return None
            if names[1:] == ("DIFF", "DX"):
                return None
            if names[1:] == ("LABEL", "TEXT") and not a.strip().startswith('"'):
                self.push_error(-200, "Execution error")
                return None
        if per_source:
            self._src_levels[(names, self._gen_value("TRIGGER", names[1], "SOURCE").strip().upper())] = a
        if names == ("TRIGGER", "PULSE", "TUPPER"):
            self._pulse_tupper_first = True
        if names == ("TRIGGER", "PULSE", "LIMIT"):
            self._pulse_tupper_first = False  # a new limit mode: the upper limit must be set again before the lower one
        self.generic[key] = a
        return None

    # The search INTerval limit pairs, as observed on 2026-12-10 13:03-13:04 (live-probe-results-1210b), SEARCH INTERVAL only (the other search modes keep the plain model: never run that way):
    #  - the unit stores a separate (tlower, tupper) pair for each of the four limit modes, and writing LIMit swaps in that mode's pair (steps 9, 13, 14, 23, 27, 33, 36, 39);
    #  - first selection of a mode: OUTer read 2.00E-09 3.00E-09 (step 9), LESSthan 2.00E-09 2.00E-09 (the found pair), GREATerthan 2.00E-09 2.00E-09 (step 27); INNer read 9.00E-04 1.10E-03 in
    #    the run (left by the run before), and 2.00E-09 3.00E-09 in the 2026-12-10 sweep, which this fake takes (a FIXTURE: the original pair is unknown);
    #  - under INNer and OUTer an upper limit written BELOW the stored lower limit is stored just above it (observed at one value: 2.00E-05 over 9.00E-04 read 9.01E-04, steps 5 and 21; an upper 1E-9 above the lower, 3.00E-09 over 2.00E-09, applied, steps 34-38), the lower limit then moves down
    #    on its own write and the upper stays at the clamped value (steps 6 and 22); a lower limit written above the stored upper limit is accepted without error and NOT applied (step 10);
    #  - under LESSthan and GREATerthan the two limits are independent (steps 24-26, 28-30).
    #  FIXTURES, not observed: a value EQUAL to the partner (an upper at the lower, a lower at the upper) is treated as at-or-below / at-or-above, and the stored value is exactly lower + 1e-6 at every value.
    _SEARCH_INTERVAL_FIRST_PAIRS = {"GREATERTHAN": ("2.00E-09", "2.00E-09"), "INNER": ("2.00E-09", "3.00E-09"), "OUTER": ("2.00E-09", "3.00E-09"), "LESSTHAN": ("2.00E-09", "2.00E-09")}

    def _search_interval_write(self, field: str, a: str, key) -> None:
        keys = {f: next(k for k in _GENERIC if tuple(x for x, _ in k) == ("SEARCH", "INTERVAL", f)) for f in ("LIMIT", "TLOWER", "TUPPER")}
        cur = self._gen_value("SEARCH", "INTERVAL", "LIMIT").upper()
        lower, upper = self._gen_value("SEARCH", "INTERVAL", "TLOWER"), self._gen_value("SEARCH", "INTERVAL", "TUPPER")
        if field == "LIMIT":
            self.search_interval_pairs[cur] = (lower, upper)
            new = a.upper()
            self.generic[keys["TLOWER"]], self.generic[keys["TUPPER"]] = self.search_interval_pairs.get(new, self._SEARCH_INTERVAL_FIRST_PAIRS.get(new, (lower, upper)))
            self.generic[key] = a
            return None
        if cur in ("INNER", "OUTER"):
            if field == "TUPPER" and parse_float(a) <= parse_float(lower):
                a = _f(parse_float(lower) + 1e-6)
            elif field == "TLOWER" and parse_float(a) >= parse_float(upper):
                return None
        self.generic[key] = a
        return None

    def _gen_value(self, *names: str) -> str:
        for k, (_mn, d) in _GENERIC.items():
            if tuple(x for x, _ in k) == names:
                return self.generic.get(k, d)
        return ""

    # type-specific trigger setters (2026-12-09 15:11-15:47): hstart (and slope nreject) applied whatever the type
    _TRIGGER_ANY_TYPE = {("PULSE", "HSTART"), ("SLOPE", "HSTART"), ("NEDGE", "HSTART"), ("SLOPE", "NREJECT")}
    # qualified: only an ESOURCE equal to QSOURCE is ignored (2026-12-10: QSOURCE C3 over ESOURCE C3 applied); setup/hold: both directions as in 2026-12-09
    _PARTNERS = {("QUALIFIED", "ESOURCE"): "QSOURCE",
                 ("SHOLD", "DSOURCE"): "CSOURCE", ("SHOLD", "CSOURCE"): "DSOURCE"}

    def _trigger_quirk(self, names, a: str) -> bool:
        """True when the unit accepted a trigger setter without applying it (the caller returns, nothing is stored):
        -200 unless the setter's type is the selected type; a source equal to its partner source is ignored silently; a time limit
        is ignored under the limit modes that do not use it."""
        grp, field = names[1], names[2]
        if grp != "EDGE" and (grp, field) not in self._TRIGGER_ANY_TYPE and str(self.state["TRIGger:TYPE"]).upper() != grp:
            self.push_error(-200, "Execution error")  # observed: the type must be selected; read back unchanged
            return True
        partner = self._PARTNERS.get((grp, field))
        if partner is not None and a.strip().upper() == self._gen_value("TRIGGER", grp, partner).strip().upper():
            return True  # observed 15:43:36 / 15:45:13: accepted, no error, read back unchanged
        if grp in ("QUALIFIED", "PATTERN", "DELAY"):
            lim = self._gen_value("TRIGGER", grp, "LIMIT").upper()
            if (field == "TLOWER" and lim.startswith("LESS")) or (field == "TUPPER" and lim.startswith("GREAT")):
                return True  # observed 15:43:38 (qualified tlower, LESSthan) and 15:13:34 (pattern tupper, GREATerthan)
        if grp in ("RUNT", "SHOLD") and field == "TLOWER" and self._gen_value("TRIGGER", grp, "LIMIT").upper().startswith("LESS"):
            return True  # observed 2026-12-10: runt and setup/hold tlower under LESSthan accepted without error, read back unchanged
        if (grp, field) == ("UART", "TXTHRESHOLD") and parse_float(a) > 5.6 + 1e-9:
            return True  # observed 2026-12-10: 5.9 accepted, read back 5.60 (5.0 applied); the 5.6 boundary is a TEST FIXTURE, only 5.9 was observed
        return False

    @staticmethod
    def _matches(pattern: str, mnemonics: list[str]) -> bool:
        """Entries for channels are stored as CHANnel1:..; match them as CHANnel<n>
        and require the digit to agree (likewise FUNCtion1)."""
        m = re.match(r"(CHANnel|FUNCtion)(\d)(.*)", pattern)
        if m:
            if not mnemonics or not mnemonics[0][-1:] == m.group(2):
                return False
            return header_matches(m.group(1) + "<n>" + m.group(3), mnemonics)
        parts = pattern.split(":")
        if parts and re.fullmatch(r"[A-Za-z]+\d", parts[-1]) and len(mnemonics) == len(parts):
            # a numbered leaf such as CURSor:SOURce1: the digit must agree
            if mnemonics[-1][-1:] != parts[-1][-1]:
                return False
            return header_matches(":".join(parts[:-1] + [parts[-1][:-1] + "<n>"]), mnemonics)
        return header_matches(pattern, mnemonics)

    def _undefined(self, command: str, is_query: bool) -> None:
        self.push_error(-113, f"Undefined header;{command}")
        return None

    def _entry(self, pattern, kind, writable, command, is_query, args):
        if is_query:
            v = self.state[pattern]
            if kind in ("float", "probe"):
                return _f(v).encode() + b"\n"
            if kind == "bool":
                return b"ON\n" if v else b"OFF\n"
            if kind == "quoted":
                return f'"{v}"\n'.encode()
            return f"{v}\n".encode()
        if not writable:
            self.push_error(-203, "Command protected")
            return None
        try:
            if kind == "float":
                value = parse_float(args)
            elif kind == "probe":
                # guide EN11D p.57: {DEFault|VALue}[,<value>]; a bare number is a syntax error
                word, _, num = args.partition(",")
                if word.strip().upper() in ("DEF", "DEFAULT") and not num:
                    value = 1.0
                elif word.strip().upper() in ("VAL", "VALUE") and num:
                    value = parse_float(num)
                else:
                    raise ValueError
            elif kind == "acqtype":
                # measured: AVERage and ERES need their argument (-200 without), and read back with it
                import re as _re

                a = args.strip()
                if a.upper() in ("NORMAL", "NORM", "PEAK"):
                    value = "NORMal" if a.upper().startswith("NORM") else "PEAK"
                elif _re.fullmatch(r"(?i)AVER(age)?,(4|16|32|64|128|256|512|1024|2048|4096|8192)", a):
                    value = "AVERage," + a.split(",")[1]
                elif _re.fullmatch(r"(?i)ERES,(0\.5|1\.0|1\.5|2\.0|2\.5|3\.0|3\.5|4\.0)", a):
                    value = "ERES," + a.split(",")[1]
                    if float(a.split(",")[1]) > 3.0:
                        value = "ERES,3.0"  # measured at 2 GSa/s: 4.0 is coerced to 3.0 without an error
                else:
                    self.push_error(-200, "Execution error")
                    return None
            elif kind == "int":
                value = int(parse_float(args))
            elif kind == "bool":
                a = args.strip().upper()
                if a not in ("ON", "OFF", "1", "0"):
                    raise ValueError
                value = a in ("ON", "1")
            elif kind == "quoted":
                value = args.strip().strip('"')
            elif kind == "str":
                value = args.strip()
            else:
                value = choose(args, kind, "value")
        except ValueError:
            self.push_error(-224, "Illegal parameter value")
            return None
        if pattern == "ACQuire:MDEPth":
            on = self._on_channels()
            fast = ("20K", "200K", "2M", "20M") if len(on) == 1 or tuple(on) in ((1, 3), (2, 4), (1, 4), (2, 3)) else ("10K", "100K", "1M", "10M")
            if str(value).upper() not in fast:
                self.push_error(-224, "Illegal parameter value")  # measured
                return None
            if self.stale_reads:
                self._stale = (self._model()[0], int(self._model()[1]), self.stale_reads)
        if pattern == "ACQuire:MODE":
            if str(value).strip().upper() not in ("YT", "XY", "ROLL"):
                self.push_error(-224, "Illegal parameter value")
                return None
            value = {"YT": "YT", "XY": "XY", "ROLL": "ROLL"}[str(value).strip().upper()]
            if value == "ROLL":
                self.state["TIMebase:SCALe"] = 5e-2  # observed 15:14:19: entering ROLL forces 50 ms/div; going back to YT does not restore it
        if pattern == "DISPlay:PERSistence" and not re.fullmatch(r"(?i)OFF|INF(INITE)?|\d+S", str(value).strip()):
            self.push_error(-224, "Illegal parameter value")  # observed 15:14:46: a bare number and AUTO are rejected; the unit wants the suffix S
            return None
        if pattern == "FUNCtion1:OPERation" and not self.state["FUNCtion1"]:
            return None  # measured: accepted but ignored while the function is off
        if pattern == "TRIGger:EDGE:SOURce":
            n = int(str(value)[1])
            if not self.state[f"CHANnel{n}:SWITch"]:
                self.push_error(-200, "Execution error")  # measured: an off channel is refused
                return None
        if pattern == "TIMebase:SCALe" and self.ignore_timebase_writes > 0:
            self.ignore_timebase_writes -= 1  # measured: silently ignored right after autoset
            return None
        if pattern.endswith((":SCALe", ":OFFSet")) and pattern.startswith(("CHANnel", "TIMebase")):
            self._meas_change_vt = self._vt
        if pattern == "TIMebase:SCALe":
            value = max(value, 1e-9)  # measured: 1 ns/div is the minimum; a smaller request is clipped
        self.state[pattern] = value
        if pattern == "TRIGger:MODE" and value in ("SINGle", "FTRIG"):
            self.trigger_status = "Ready"  # alive: `FStop` follows (measured for a forced trigger); dead: never
            self._armed_polls = 0
        return None

    # ---- waveform
    def source_index(self) -> int:
        return int(str(self.state["WAVeform:SOURce"])[1])

    def codes(self, source: int, start: int, count: int) -> list[int]:
        """Deterministic 8-bit samples: a sawtooth whose phase depends on the channel."""
        return [((i + 17 * source) % 200) - 100 for i in range(start, start + count)]

    def _off_channel_reply(self) -> bytes | None:
        """Measured: reading a channel that is off switches it on (halving the sample
        rate) and answers with a short non-block text."""
        n = self.source_index()
        if self.state[f"CHANnel{n}:SWITch"]:
            return None
        self.off_channel_reads += 1
        self.state[f"CHANnel{n}:SWITch"] = True
        self.state["ACQuire:SRATe"] = float(self.state["ACQuire:SRATe"]) / 2
        return f"C{n}:WF DAT2,#90000000\n".encode()

    def _preamble(self) -> bytes | None:
        off = self._off_channel_reply()
        if off is not None:
            return off
        n = self.source_index()
        word = self.state["WAVeform:WIDTh"] == "WORD"
        desc = patch_descriptor(
            comm_type=1 if word else 0,
            wave_array_bytes=self.points * (2 if word else 1),
            wave_array_count=self.points,
            first_point=int(self.state["WAVeform:STARt"]),
            data_interval=int(self.state["WAVeform:INTerval"]),
            vertical_gain=float(self.state[f"CHANnel{n}:SCALe"]),
            vertical_offset=float(self.state[f"CHANnel{n}:OFFSet"]),
            probe_attenuation=float(self.state[f"CHANnel{n}:PROBe"]),
            # measured: while armed and waiting for a trigger the descriptor has no finite interval
            # (and in the dead acquisition state, observed 2026-12-09 12:02:38: "preamble field horizontal_interval is not finite")
            horizontal_interval=(float("nan") if self.trigger_status in ("Ready", "Arm") or self.acq_dead
                                 else 1.0 / float(self.state["ACQuire:SRATe"])),
            wave_source=n - 1,
        )
        return b"#9000000346" + desc + b"\n"

    def _data(self) -> bytes | None:
        off = self._off_channel_reply()
        if off is not None:
            return off
        if self.trigger_status not in ("Stop", "FStop"):
            self.poisoned = True
            self.running_data_reads += 1
            self.state["SYSTem:REMote"] = True  # the lock switched ON at the running fetch (observed once)
        n = self.source_index()
        word = self.state["WAVeform:WIDTh"] == "WORD"
        start = int(self.state["WAVeform:STARt"])
        count = int(self.state["WAVeform:POINt"]) or (self.points - start)
        count = max(0, min(count, self.points - start))
        if self.page_cap is not None:
            count = min(count, self.page_cap)
        codes = self.codes(n, start, count)
        if word:  # 12-bit values left-aligned in 16 bits: the 8-bit code is the top byte, low nibble 0
            order = ">" if self.state["WAVeform:BYTeorder"] == "MSB" else "<"  # (a modelled byte order: the unit's own was only ever read as LSB)
            data = struct.pack(f"{order}{len(codes)}h", *[(c << 8) | (((start + i) % 16) << 4) for i, c in enumerate(codes)])
        else:
            data = struct.pack(f"<{len(codes)}b", *codes)
        reply = b"#" + str(len(str(len(data)))).encode() + str(len(data)).encode() + data + b"\n\n"
        if self.after_data_hook is not None:
            self.after_data_hook(self)
        return reply

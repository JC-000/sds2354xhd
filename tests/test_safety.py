import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.scope import Scope

from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.safety import READ_ALLOW, WRITE_ALLOW, check_raw

DENIED = [
    # resets, recalls, saves
    "*RST", "*rst", " *RST", "*RST ", "*RST?", "*RCL 1", "*SAV 1", "*TST?", "*CAL?", "*LRN?",
    ":RECall:FDEFault", ":REC:FDEF", "rec:fdef", "RECALL:FDEFAULT", ":RECA:FDEF", ":REC?", ":RECALL:SERASE",
    ":REC:SET \"x\"", ":SAVE:SET INT,1", ":SAV:SET", ":SAV:DEF", ":SAVe:IMAGe", ":SAVE?", ":REF:SAV?",
    ":MEM:DEL \"x\"", ":MEM:CLE", ":MEM:CURR?", ":MEMory:SOMETHING 1",
    # autoset (guarded method) and 50 ohm (guarded method), any spelling
    ":AUToset", ":AUT", "AUTOSET", ":AUTOS", ":CHAN1:IMP FIFT", ":CHANnel1:IMPedance FIFTy", ":CHAN2:IMP FIFTY",
    ":CHAN3:IMP 50", ":chan4:impedance fifty", ":CHAN1:IMP  FIFT",
    # system: reboot, network, clock, touch, lock
    ":SYSTem:REBoot", "SYST:REB", ":syst:reboot", ":SYST:REBO", ":SYST:SHUT", ":SYSTem:SHUTdown",
    ":SYST:SELFC", ":SYSTem:SELFCal", ":SYST:SELFC?", ":SYST:PON LAST", ":SYST:NST:ENAB ON",
    ":SYST:REM ON", ":SYST:REM OFF", ":SYSTem:REMote OFF", ":SYST:TOUC OFF", ":SYST:TOUC ON", ":SYSTem:TOUCh OFF", ":SYST:CLOC EXT", ":SYSTem:CLOCk:SOURce EXT",
    ":SYST:EDUM ON", ":SYST:BOARD?", ":SYST:SET?", ":SYST:SET #10", ":SYST:DATE 20200101", ":SYST:TIME 120000",
    ":SYST:COMM:LAN:IPAD \"1.2.3.4\"", ":SYSTem:COMMunicate:LAN:GATeway \"x\"", ":SYST:COMM:LAN:SMAS \"x\"",
    ":SYST:LANG GERM", ":SYST:MENU OFF",
    # firmware, delete, generator
    ":SYST:UPGRADE", ":SYSTem:UPDate:START", ":FIRMWARE:UPDATE", ":ANYTHING:DELETE \"x\"", ":DISK:ERASE",
    ":WGEN:OUTP ON", ":WGEN:FREQ 1000", ":WGEN:OUTP?",
    # waveform settings that corrupt later reads, and binary replies
    ":WAV:INT 100", ":WAV:INTerval 2", ":WAV:BYT MSB", ":WAV:BYTeorder MSB", ":WAV:DATA?", ":WAV:PRE?",
    ":PRIN? PNG", ":PRIN? BMP",
    # the hang class: cursors, measurement values/statistics, results, lists
    ":CURS:IXD?", ":CURSor:IXDelta?", ":CURS:MIT?", ":CURSor:MITem?", ":CURS:XDEL?", ":CURS:MODE?", ":CURS:SOUR?",
    ":CURS:SOUR1?", ":CURS:SOUR2?", ":CURS:X1?", ":CURS:X2?", ":CURS:Y1?", ":CURS:Y2?", ":CURS:YDEL?",
    ":CURS:MODE OFF", ":CURS ON", ":CURS:X1 0", ":CURS:AXV?", ":CURS:MIT? 1", ":MEAS:SIMP:VAL? PKPK", ":MEAS:SIMP:VAL? ALL", ":MEAS:ADV:P1:VAL?", ":MEAS:ADV:STAT:VAL?",
    ":MEAS:ADV:P1?", ":MTES:COUN?", ":SEAR:COUN?", ":DEC:LIST?", ":DEC:BUS1:RES?", ":HIST:LIST?", ":HIST?",
    ":FUNC1:FFT:SEAR:RES?", ":MEAS:STAT?",
    # the legacy LeCroy-style dialect, which this firmware also answers
    "C1:CPL D50", "C1:CPL?", "C1:VDIV?", "ASET", "AUTO_SETUP", "RCL 1", "PNSU", "RCPN", "STPN", "DELF", "CONET 1,2,3,4",
    "COMM_NET 1,2,3,4", "ACAL ON", "CAL?", "SCSV", "TDIV?", "SARA?", "CHDR?", "RST", "PANEL_SETUP", "FORMAT_VOLUME",
    "STORE_PANEL", "SCDP", "WF? DAT2", "BUZZ ON",
    # other unknowns
    ":FORMat:DATA SINGle", ":FORM:DATA?", ":FOO:BAR?", ":FOO 1",
    # raw writes may not touch impedance / interval / byte order in any form
    ":CHAN1:IMP ONEM", ":CHAN1:IMP ONEMeg", ":CHAN1:IMP 5.0E1", ':CHAN1:IMP "FIFTy"', ":CHAN1:IMP FIF",
    ":CHAN1:IMP F50", ":CHAN1:IMP 050", ":CHAN1:IMP,FIFT", ":CHAN1:IMP1 FIFT", ":CHAN1:IM FIFT",
    ":CHAN1:IMPEDANCE FIFTY", ":CHANnel1:IMPedance1 FIFTy", ":CHAN1:IMPED FIFT",
    ":WAV:INT1 100", ":WAV:BYT1 MSB", ":WAV:INTE 100", ":WAV:BYTE MSB", ":WAVeform:BYTeorder1 MSB",
    ":DISP:TYPE VECTor", ":TRIG:EDGE:LEV1 0",
    # source selections go through the typed methods (which check the channel is on)
    ":WAV:SOUR C2", ":WAVeform:SOURce C1", ":DVM:SOUR C3", ":COUN:SOUR C2", ":MEAS:SIMP:SOUR C2",
    ":TRIG:EDGE:SOUR C4", ":TRIG:EDGE:SOUR C2",
    # a detached '?' after a header is not a write, and odd whitespace is not whitespace
    ":TRIG:EDGE:SOUR ?", ":TRIG:EDGE:SOUR  ?", ":TRIG:EDGE:SOUR\t?", ":TRIG:EDGE:SOUR\x0b?", ":TRIG:EDGE:SOUR\x0c?",
    ":MEAS:SIMP:ITEM ?", ":CHAN1:SWIT ?", ":CHAN1:SWIT\x1f?", ":CHAN1:SWIT\xa0?", ":TIM:SCAL 1 ?", ":CHAN1:LAB:TEXT \"a\" ?",
    # indices out of range, missing or wrong where none is taken
    ":CHAN0:SWIT?", ":CHAN5:SWIT?", ":CHAN:SWIT?", ":CHAN10:SWIT?", ":FUNC9?", ":FUNC?", ":FUNC2?", ":FUNC1:OPER1?",
    ":TIM1:SCAL?", ":ACQ2:TYPE?", ":CHAN2:LAB:TEXT?", ":CHAN3:LAB:TEXT?", ":COUN1:CURR?", ":CURS:X3?", ":CURS:SOUR3?",
    # abbreviations that are neither the short nor the long form, odd tokens
    ":TIMEB:SCAL?", ":TIME:SCAL?", ":CHANN1:SCAL?", ":CHAN1:SC?", ":CHAN1:SCA?", ":T1M:SCAL?", ":CHAN1:SCAL!?",
    ":CHAN1::SCAL?", "::CHAN1:SCAL?", ":CHAN 1:SCAL?", ":CHAN-1:SCAL?", ":CHAN1.5:SCAL?",
    ":CHAN01:SWIT?", ":CHAN001:SWIT?", ":FUNC01?", "*IDN? extra", ":FUNC1:SOUR? x", ":CHAN1:LAB:TEXT? junk", ":TIM:SCAL? 1",
    "*ESE 255", "*SRE 255", "*PSC 0", "*TRG", "*WAI", "*OPC", "*IDN",
]


@pytest.mark.parametrize("cmd", DENIED)
def test_denied(cmd):
    with pytest.raises(NotAllowed):
        check_raw(cmd)


ALLOWED = [
    "*IDN?", "*OPC?", "*OPT?", "*ESR?", "*STB?", "*CLS",
    ":SYST:ERR?", "SYST:ERR?", ":SYST:VERS?", ":SYST:DATE?", ":SYST:TIME?", ":SYST:LANG?", ":SYST:BUZZ?", ":SYST:REM?", ":SYSTem:REMote?", ":SYST:TOUC?", ":SYSTem:TOUCh?",
    ":SYST:COMM:LAN:IPAD?", ":SYST:COMM:LAN:MAC?", ":SYSTem:BUZZer ON",
    ":ACQ:TYPE?", ":ACQ:SRAT?", ":ACQ:MDEP?", ":ACQ:POIN?", ":ACQ:RES?", ":ACQ:SEQ?", ":ACQ:INT?", ":ACQ:TYPE PEAK",
    ":TIM:SCAL?", ":TIM:DEL?", ":TIMebase:DELay 1e-6", ":TIM:DEL 0", ":TIM:REF:POS?", ":TIM:WIND?", ":TIM:WIND:SCAL?",
    ":CHAN1:SCAL 1", ":CHAN2:SCAL?", ":CHAN4:SWIT?", ":CHAN3:PROB?", ":CHAN1:IMP?", ":CHAN1:LAB:TEXT?", ":CHAN1:LAB:TEXT \"CLK\"", ":CHAN1:COUP AC", ":CHAN1:PROB VAL,10",
    ":TRIG:MODE?", ":TRIG:TYPE?", ":TRIG:STAT?", ":TRIG:EDGE:LEV 0.5", ":TRIG:RUN", ":TRIG:STOP", ":TRIG:MODE SING",
    ":WAV:SOUR?", ":WAV:WIDT BYTE", ":WAV:STAR 0", ":WAV:POIN 100", ":WAV:MAXP?", ":WAV:INT?",
    ":DVM?", ":DVM:SOUR?", ":DVM:MODE?", ":DVM ON", ":COUN?", ":COUN:MODE?", ":COUN ON", ":COUNter:SOURce?", ":CHANnel1:SCALE?", ":CHANnel2:SWITch?",
    ":MEAS:MODE?", ":MEAS:SIMP:SOUR?", ":MEAS:ADV:STAT?", ":MEAS ON", ":MEAS:SIMP:ITEM PKPK,ON",
    ":DISP:TYPE?", ":DISP:GRID?", ":DISP:INT?", ":DISP:PERS?", ":DISP:TRAN?", ":DISP:MENU?", ":DISP:COL?",
    ":DIG?", ":DIG:THR?", ":DEC?", ":SEAR?", ":MTES?", ":FUNC1?", ":FUNC1:OPER?", ":FUNC1:SOUR?",
    # answered with the feature off / under another trigger type (2026-12-08): readable, nothing to confirm
    ":DVM:CURR?", ":COUN:CURR?", ":TRIG:EDGE:LEV?",
    # cursors: only the four that answered with cursors off (every cursor value query is in DENIED)
    ":CURS?", ":CURSor?", ":CURS:TAGS?", ":CURS:XREF?", ":CURS:YREF?",
]


@pytest.mark.parametrize("cmd", ALLOWED)
def test_allowed(cmd):
    check_raw(cmd)


def test_gates_name_the_precondition():
    assert check_raw(":TRIG:EDGE:LEV?")[2] == "trig_level"  # EDGE (verified) or PULSe (once): other types refused as untested
    assert check_raw(":TRIG:EDGE:SOUR?")[2] == "trig_edge"  # never queried under another type: automatic precaution
    assert check_raw(":DVM:CURR?")[2] == "dvm"  # the source channel must not be off (untested)
    assert check_raw(":COUN:CURR?")[2] == "counter"
    assert [check_raw(f":CURS{t}?")[2] for t in ("", ":TAGS", ":XREF", ":YREF")] == [None] * 4
    assert check_raw(":CHAN1:SCAL?")[2] is None and check_raw(":TRIG:MODE?")[2] is None
    assert check_raw(":TRIG:EDGE:LEV 0.5")[2] is None  # writes carry no gate


def test_one_command_per_call():
    for bad in (":CHAN1:SCAL 1;*RST", ":TIM:SCAL 1\n*RST", "*IDN?\r*RST", ":A\x00", "é?", "   ", ""):
        with pytest.raises(NotAllowed):
            check_raw(bad)


def test_returns_header_info():
    assert check_raw(":CHAN2:SCAL?") == (["CHAN2", "SCAL"], True, None)
    assert check_raw(":CHAN2:SCAL 1")[1] is False


def test_every_allow_list_entry_is_reachable():
    # an entry that the deny rules shadow would be dead weight and a sign of drift
    import re
    for pattern, _ in READ_ALLOW:
        cmd = ":" + re.sub(r"<(\d)(?:-\d)?>", r"\1", pattern) + "?" if not pattern.startswith("*") else pattern + "?"
        check_raw(cmd)
    for pattern in WRITE_ALLOW:
        if pattern == "*CLS":
            check_raw("*CLS")
        else:
            check_raw(":" + re.sub(r"<(\d)(?:-\d)?>", r"\1", pattern) + " 1")


def test_numbered_entries_accept_exactly_their_range():
    for n in (1, 2, 3, 4):
        check_raw(f":CHAN{n}:SWIT?")
        check_raw(f":CHANnel{n}:SWITch ON")
    check_raw(":FUNC1?")
    check_raw(":CHAN1:LAB:TEXT?")


def test_allow_lists_hold_nothing_that_was_never_answered():
    """READ_ALLOW only has queries that answered on the unit (docs/research/probe-findings.md, the 2026-12-08 runs). No cursor value
    query is on it (never seen answered, with cursors on or off): only the four that answered with cursors off."""
    never_probed = ("MEASure:SIMPle:VALue", "TRIGger:RUN")
    for pattern, _ in READ_ALLOW:
        assert not any(pattern == n or pattern.startswith(n + ":") for n in never_probed), pattern
    answered_with_cursors_off = {"CURSor", "CURSor:TAGStyle", "CURSor:XREFerence", "CURSor:YREFerence"}
    assert {p for p, _ in READ_ALLOW if p.startswith("CURSor")} == answered_with_cursors_off
    for pattern, _ in READ_ALLOW:
        assert "IXDelta" not in pattern and "MITem" not in pattern, pattern  # the two that hung: denied by name


@pytest.mark.parametrize("cmd", [
    ":TRIGger:PATTern:INPut L,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,H", ":TRIG:PATT:INP X", ":trig:patt:inp 1",
    "TRIGger:DELay:SOURce X,X", ":TRIG:DEL:SOUR L", ":TRIGger:DELay:SOURce2 C1", "TRIG:PATT:INPUT H",
])
def test_the_list_setters_that_hung_the_scope_are_refused_in_every_spelling(cmd):
    with pytest.raises(NotAllowed, match="hung the instrument|never sent"):
        check_raw(cmd)


def test_the_hang_class_setters_can_still_be_read_raw():
    assert check_raw(":TRIGger:PATTern:INPut?")[1] is True
    assert check_raw(":TRIG:DEL:SOUR?")[1] is True


SYSTEM_REFUSED = ["REBoot", "SHUTdown", "PON", "EDUMode", "NSTorage", "NSTorage:CONNect", "NSTorage:DISConnect", "REMote",
                  "TOUChing", "TOUCh", "CLOCk", "LANGuage", "COMMunicate:LAN:IPADdress", "COMMunicate:LAN:TYPE",
                  "COMMunicate:VNCPort"]


@pytest.mark.parametrize("mn", SYSTEM_REFUSED)
@pytest.mark.parametrize("form", ["{long}", "{short}"])
def test_system_mnemonics_that_reboot_lock_or_reconfigure_are_refused_raw(mn, form):
    from siglent_sds2354xhd.scpi import forms

    parts = mn.split(":")
    short = ":".join(forms(p)[0] for p in parts)
    cmd = ":SYSTem:" + form.format(long=mn, short=short)
    for arg in ("", " ON", " 1", ' "x"', " ENGLish"):
        with pytest.raises(NotAllowed):
            check_raw(cmd + arg)
        with pytest.raises(NotAllowed):
            check_raw(":SYST:" + short + arg)


def test_no_tool_exposes_a_system_setting_other_than_buzzer_and_screen_saver():
    from siglent_sds2354xhd.groups import group

    assert sorted(group("system").keys()) == ["buzzer", "ssaver"]
    fake, s = FakeScope(), None
    s = Scope(fake, sleep=lambda x: None)
    s.allow_unverified = True
    for key in ("language", "reboot", "shutdown", "pon", "edumode", "nstorage", "remote", "touch", "clock", "ipaddress"):
        with pytest.raises(ValueError, match="unknown setting"):
            s.area_config("system", settings={key: "x"})
    assert fake.writes() == []

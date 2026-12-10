"""2026-12-10 live sweep, part 2: decode bus 2 (one unit; decode ON, bus 2 ON, that protocol selected on bus 2, bus 1 OFF; each field set to a new value,
read back, the found value written back). Exact wire headers, the gates (decode and bus 2 on, nothing sent otherwise), the quirks (threshold storage step,
bus-2-only value lists) and what stays unverified (CAN FD nominal baud on bus 2, bus 2 decode RESULT). The fake treats bus 2 like bus 1 (a fixture)."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def bus2(s, proto):
    s.decode_config(2, decode_enabled=True, enabled=True, protocol=proto)  # decode ON, bus 2 ON, the protocol selected (bus 1 stays OFF)


P = ":DECode:BUS2:"
ROWS = [
    ("IIC", "rwbit", "ON", P + "IIC:RWBit"), ("IIC", "sclsource", "C3", P + "IIC:SCLSource"), ("IIC", "sclthreshold", 0.5, P + "IIC:SCLThreshold"),
    ("IIC", "sdasource", "C3", P + "IIC:SDASource"), ("IIC", "sdathreshold", 0.5, P + "IIC:SDAThreshold"),
    ("SPI", "bitorder", "LSB", P + "SPI:BITorder"), ("SPI", "clksource", "C3", P + "SPI:CLKSource"), ("SPI", "clkthreshold", 0.5, P + "SPI:CLKThreshold"),
    ("SPI", "cssource", "C3", P + "SPI:CSSource"), ("SPI", "csthreshold", 0.5, P + "SPI:CSThreshold"), ("SPI", "cstype", "CS", P + "SPI:CSTYpe"),
    ("SPI", "dlength", 16, P + "SPI:DLENgth"), ("SPI", "latchedge", "FALLing", P + "SPI:LATChedge"), ("SPI", "misosource", "C3", P + "SPI:MISOSource"),
    ("SPI", "misothreshold", 0.5, P + "SPI:MISOThreshold"), ("SPI", "mosisource", "C3", P + "SPI:MOSISource"), ("SPI", "mosithreshold", 0.5, P + "SPI:MOSIThreshold"),
    ("SPI", "ncssource", "C3", P + "SPI:NCSSource"), ("SPI", "ncsthreshold", 0.5, P + "SPI:NCSThreshold"),
    ("UART", "baud", "19200", P + "UART:BAUD"), ("UART", "bitorder", "LSB", P + "UART:BITorder"), ("UART", "dlength", 7, P + "UART:DLENgth"),
    ("UART", "idle", "LOW", P + "UART:IDLE"), ("UART", "parity", "NONE", P + "UART:PARity"), ("UART", "rxsource", "C3", P + "UART:RXSource"),
    ("UART", "rxthreshold", 0.5, P + "UART:RXTHreshold"), ("UART", "stop", "2", P + "UART:STOP"), ("UART", "txsource", "C3", P + "UART:TXSource"),
    ("UART", "txthreshold", 0.5, P + "UART:TXTHreshold"),
    ("CAN", "baud", "100kbps", P + "CAN:BAUD"), ("CAN", "signal", "CANL", P + "CAN:SIGNal"), ("CAN", "source", "C3", P + "CAN:SOURce"),
    ("CAN", "threshold", 0.71, P + "CAN:THReshold"),
    ("LIN", "baud", "19200bps", P + "LIN:BAUD"), ("LIN", "source", "C3", P + "LIN:SOURce"), ("LIN", "threshold", 0.5, P + "LIN:THReshold"),
    ("FLEXray", "baud", "10Mbps", P + "FLEXray:BAUD"), ("FLEXray", "source", "C3", P + "FLEXray:SOURce"), ("FLEXray", "threshold", 0.71, P + "FLEXray:THReshold"),
    ("CANFd", "bauddata", "5Mbps", P + "CANFd:BAUDData"), ("CANFd", "source", "C3", P + "CANFd:SOURce"), ("CANFd", "threshold", 0.71, P + "CANFd:THReshold"),
    ("IIS", "annotate", "LEFT", P + "IIS:ANNotate"), ("IIS", "avariant", "LJ", P + "IIS:AVARiant"), ("IIS", "bclksource", "C3", P + "IIS:BCLKSource"),
    ("IIS", "bclkthreshold", 0.433, P + "IIS:BCLKThreshold"), ("IIS", "bitorder", "MSB", P + "IIS:BITorder"), ("IIS", "dlength", 16, P + "IIS:DLENgth"),
    ("IIS", "dsource", "C3", P + "IIS:DSource"), ("IIS", "dthreshold", 0.433, P + "IIS:DTHReshold"), ("IIS", "latchedge", "FALLing", P + "IIS:LATChedge"),
    ("IIS", "lch", "HIGH", P + "IIS:LCH"), ("IIS", "sbit", 1, P + "IIS:SBIT"), ("IIS", "wssource", "C3", P + "IIS:WSSource"),
    ("IIS", "wsthreshold", 0.433, P + "IIS:WSTHreshold"),
    ("M1553", "lthreshold", 0.11, P + "M1553:LTHReshold"), ("M1553", "source", "C3", P + "M1553:SOURce"), ("M1553", "uthreshold", 0.71, P + "M1553:UTHReshold"),
    ("SENT", "source", "C3", P + "SENT:SOURce"), ("SENT", "threshold", 0.3, P + "SENT:THReshold"), ("SENT", "format", "FSIGnal", P + "SENT:FORMat"),
    ("SENT", "clock", 1e-6, P + "SENT:CLOCk"), ("SENT", "tolerance", 20, P + "SENT:TOLerance"), ("SENT", "idle", "HIGH", P + "SENT:IDLE"),
    ("SENT", "length", 6, P + "SENT:LENGth"), ("SENT", "crc", "ON", P + "SENT:CRC"), ("SENT", "ppulse", "ON", P + "SENT:PPULse"),
    ("MANChester", "source", "C3", P + "MANChester:SOURce"), ("MANChester", "threshold", 0.3, P + "MANChester:THReshold"),
    ("MANChester", "baud", 250000, P + "MANChester:BAUD"), ("MANChester", "polarity", "FALLing", P + "MANChester:POLarity"),
    ("MANChester", "idle", "HIGH", P + "MANChester:IDLE"), ("MANChester", "ibits", 5, P + "MANChester:IBITs"), ("MANChester", "start", 2, P + "MANChester:STARt"),
    ("MANChester", "ssize", 1, P + "MANChester:SSIZe"), ("MANChester", "hsize", 1, P + "MANChester:HSIZe"), ("MANChester", "tsize", 1, P + "MANChester:TSIZe"),
    ("MANChester", "wsize", 4, P + "MANChester:WSIZe"), ("MANChester", "dsize", 2, P + "MANChester:DSIZe"), ("MANChester", "display", "BIT", P + "MANChester:DISPlay"),
    ("MANChester", "bitorder", "MSB", P + "MANChester:BITorder"),
]


@pytest.mark.parametrize("proto,key,value,header", ROWS, ids=[f"{r[0]}-{r[1]}" for r in ROWS])
def test_each_bus_2_field_goes_out_under_its_own_header_with_decode_and_bus_2_on(proto, key, value, header):
    fake, s = mk()
    assert setter_status(f"decode.{proto.lower()}", key, 2) == "verified"
    bus2(s, proto)
    out = s.decode_config(2, settings={key: value})
    sent = [c for c in fake.writes() if c.split(" ")[0] == header]
    assert len(sent) == 1 and fake.errors == []
    assert out["applied_detail"][key] is True and out["buses"][1]["protocol"].upper() == proto.upper()
    assert ":DECode:BUS1 ON" not in fake.writes()  # bus 1 was never switched on: it is not a gate


PROTOCOLS = ["IIC", "SPI", "UART", "CAN", "LIN", "FLEXray", "CANFd", "IIS", "M1553", "SENT", "MANchester", "A429"]


@pytest.mark.parametrize("proto", PROTOCOLS)
def test_bus_2_takes_each_protocol_the_run_selected(proto):
    fake, s = mk()
    s.decode_config(2, decode_enabled=True, enabled=True)
    out = s.decode_config(2, protocol=proto)
    assert f":DECode:BUS2:PROTocol {proto}" in fake.writes() and out["buses"][1]["protocol"].upper() == proto.upper()
    assert out["applied_detail"]["protocol"] is True and fake.errors == []


def test_bus_2_number_format_hex_and_binary_only():
    fake, s = mk()
    s.decode_config(2, decode_enabled=True, enabled=True)
    out = s.decode_config(2, format="HEX")
    assert ":DECode:BUS2:FORMat HEX" in fake.writes() and out["buses"][1]["format"] == "HEX"
    s.decode_config(2, format="BINary")
    n = len(fake.writes())
    for other in ("DECimal", "ASCii"):
        with pytest.raises(NotAllowed, match="index 2"):
            s.decode_config(2, format=other)
    assert len(fake.writes()) == n
    assert setter_status("decode.bus", "format", 2) == "verified"


# ------------------------------------------------------------------------------------------------------------------ gates
def test_bus_2_settings_with_decode_off_are_refused_with_nothing_sent():
    fake, s = mk()
    fake.generic[(("DECODE", ""), ("BUS", "2"))] = "ON"  # the bus is on but decode is off: the unit ignored decode settings in that state
    for kw in (dict(protocol="SPI"), dict(format="HEX"), dict(settings={"sclthreshold": 0.5})):
        with pytest.raises(NotAllowed, match="other_state"):
            s.decode_config(2, **kw)
    assert fake.writes() == []


def test_bus_2_settings_with_bus_2_off_are_refused_with_nothing_sent():
    fake, s = mk()
    s.decode_config(2, decode_enabled=True)  # decode ON, bus 2 OFF
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="other_state"):
        s.decode_config(2, protocol="SPI")
    with pytest.raises(NotAllowed, match="other_state"):
        s.decode_config(2, format="HEX")
    assert len(fake.writes()) == n


def test_bus_2_switch_with_decode_off_is_refused_and_with_decode_on_bus_1_off_it_goes_out():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="other_state"):
        s.decode_config(2, enabled=True)
    assert fake.writes() == []
    s.decode_config(2, decode_enabled=True, enabled=True)
    assert fake.writes() == [":DEC ON", ":DEC:BUS2 ON"]  # the switch spellings of the driver; nothing for bus 1
    assert "bus_1" not in " ".join(fake.writes()).lower()


def test_bus_2_a_switch_the_unit_ignored_stops_the_setters_and_lists_what_was_written():
    fake, s = mk()
    orig = fake.respond
    fake.respond = lambda cmd: None if cmd.startswith(":DEC:BUS2 ON") else orig(cmd)  # accepted, ignored
    with pytest.raises(NotAllowed, match="Already written by this call"):
        s.decode_config(2, decode_enabled=True, enabled=True, protocol="SPI")
    assert not any("PROT" in c.upper() for c in fake.writes())


def test_usb20_is_still_refused_on_bus_2_and_the_can_fd_nominal_baud_stays_unverified():
    fake, s = mk()
    bus2(s, "CANFd")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(2, protocol="USB20")
    with pytest.raises(NotAllowed, match="verified on this unit for index"):
        s.decode_config(2, settings={"baudnominal": "100kbps"})
    assert len(fake.writes()) == n


@pytest.mark.parametrize("key,value", [("parity", "EVEN"), ("parity", "MARK")])
def test_a_bus_2_enum_value_that_was_not_set_there_is_refused(key, value):
    fake, s = mk()
    bus2(s, "UART")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="index 2"):
        s.decode_config(2, settings={key: value})
    assert len(fake.writes()) == n
    s.decode_config(1, decode_enabled=True, enabled=True, protocol="UART")
    s.decode_config(1, settings={key: value})  # on bus 1 the value was observed (bus 1 is unchanged)


def test_bus_2_iis_annotate_right_is_refused():
    fake, s = mk()
    bus2(s, "IIS")
    with pytest.raises(NotAllowed, match="only LEFT, ALL were set"):
        s.decode_config(2, settings={"annotate": "RIGHt"})


def test_bus_2_decode_result_for_a_pair_not_read_stays_unverified():  # (bus 2 UART in the stored format here, not HEX; see tests/test_bus2_results_1210.py)
    assert "never sent" in cmd_refusal("query.decode_result.other_bus")
    fake, s = mk()
    bus2(s, "UART")
    fake.trigger_status = "Stop"
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="other_bus"):
        s.decode_result(2)
    assert len(fake.writes()) == n and not any("RESULT" in c.upper() or c.upper().endswith(":RES?") for c in fake.commands())


# ------------------------------------------------------------------------------------------------------------------ quirks
def test_a_threshold_stored_one_step_away_is_applied_with_both_values_reported():
    fake, s = mk()
    bus2(s, "CAN")
    out = s.decode_config(2, settings={"threshold": 0.71})  # 2026-12-10: 0.71 read back 0.717, 0.41 read back 0.417
    assert out["applied_detail"]["threshold"] is True
    assert out["buses"][1]["settings"]["threshold"] == pytest.approx(0.717, abs=1e-4)
    text = " ".join(out["notes"])
    assert "asked 0.71 V" in text and "reports 0.717 V" in text and "1/60 V" in text and "not established" in text


def test_m1553_lower_threshold_0_11_reads_one_step_away_and_is_applied():
    fake, s = mk()
    bus2(s, "M1553")
    out = s.decode_config(2, settings={"lthreshold": 0.11})  # 2026-12-10: read back 1.17E-01
    assert out["applied_detail"]["lthreshold"] is True and out["buses"][1]["settings"]["lthreshold"] == pytest.approx(0.117, abs=1e-4)


def test_manchester_selection_reads_back_the_unit_spelling():
    fake, s = mk()
    s.decode_config(2, decode_enabled=True, enabled=True)
    out = s.decode_config(2, protocol="MANchester")
    assert out["buses"][1]["protocol"].upper() == "MANCHESTER" and out["applied_detail"]["protocol"] is True


def test_the_status_rows_say_which_index_they_cover():
    for g, k in (("decode.iic", "rwbit"), ("decode.uart", "txthreshold"), ("decode.manchester", "bitorder"), ("decode.can", "signal")):
        assert setter_status(g, k, 1) == "verified" and setter_status(g, k, 2) == "verified" and setter_status(g, k, 3) == "unverified"
    assert setter_status("decode.canfd", "baudnominal", 2) == "unverified"

"""The serial-decode results, the CAN signal type and the SPI data trigger, as observed on 2026-12-09 (one unit, real frames from an ESP32,
16:18-16:38): each parser on the exact reply text, each gate's refusal with nothing sent, the SPI data wire form, the CAN SIGNal setter."""

import pytest

from fake_scope import OBSERVED_RESULT_VARIANTS, OBSERVED_RESULTS, FakeScope, _norm
from siglent_sds2354xhd.decode_results import (cut_warnings, parse_can_result, parse_iic_result, parse_iis_result, parse_lin_result,
                                               parse_manchester_result, parse_spi_result, parse_sent_result, parse_uart_result)
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.groups import group
from siglent_sds2354xhd.scpi import header_parts
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import DECODE_RESULT_FORMATS, DECODE_RESULT_FORMATS_BUS2, cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ready(fake, proto, fmt, stopped=True, bus=1):
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", str(bus)))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("FORMAT", ""))] = fmt
    if stopped:
        fake.trigger_status = "Stop"


def res_queries(fake):
    return [c for c in fake.commands() if "RES?" in c.upper()]


# ---------------------------------------------------------------------------------------------------------- parsers on the exact replies
UART_TEXT = "uart,rx,rx_err;\nA,;\nb,;\n#,;\n7,;\nuart,tx,tx_err;\nA,;\nb,;\n#,;\n7,;"


def test_uart_observed_19200_8e1_text_and_the_parity_error_text():
    ok = parse_uart_result(UART_TEXT)
    assert ok == {"rx": list("Ab#7"), "tx": list("Ab#7"), "rx_text": "Ab#7", "tx_text": "Ab#7"}
    bad = parse_uart_result(OBSERVED_RESULT_VARIANTS["uart_parity_err"])
    assert bad["rx_text"] == "Ab#7" and bad["rx_errors"] == ["Parity Err"] * 4 and bad["tx_errors"] == ["Parity Err"] * 4
    assert parse_uart_result("uart,rx,rx_err;\nA,Framing;\nuart,tx,tx_err;\nA,;") is None  # only the text seen is accepted


def test_iic_observed_complete_and_cut_replies():
    full = parse_iic_result("i2c,address,data;\n0xA0(W) A,0x12 A 0x34 A ;")
    assert full == {"transactions": [{"address": "0xA0", "direction": "W", "address_ack": True,
                                      "data": [{"value": "0x12", "ack": True}, {"value": "0x34", "ack": True}]}], "complete": True}
    cut = parse_iic_result("i2c,address,data;\n0xA0(W) A")
    assert cut["complete"] is False and cut["transactions"][0]["address"] == "0xA0" and cut["transactions"][0]["data"] == []


@pytest.mark.parametrize("text", [
    "i2c,address,data;",  # the empty table (observed with decode off), not a frame
    "i2c,address,data;\n0xA1(R) A,0x12 A ;",  # a read: never seen
    "i2c,address,data;\n0xA0(W) N,0x12 A ;",  # a NACK: never seen
    "i2c,address,data;\n0xA0(W) A,0x12 N ;",
    "i2c,address,data;\n0xA0(W) A,;",  # no data bytes: never seen
    "i2c,address,data;\n0xA0(W) A,0x12 A 0x34 A ;\n0xA0(W) A,0x12 A ;",  # two transactions: the separator was never seen
    "i2c,address,data;\n160(W) A",  # the DECimal cut reply: only the HEX form was parsed
    "i2c,address,data;\n0xA0(W) A,0x12 A 0x34",  # cut inside the data: never seen
])
def test_iic_other_shapes_stay_raw(text):
    assert parse_iic_result(text) is None


def test_spi_observed_reply():
    assert parse_spi_result(OBSERVED_RESULTS["SPI"]) == {"miso": ["0x5A", "0xC3"], "mosi": ["0xA5", "0x3C"]}
    for bad in ("spi,mosi;\n0xA5;\nspi,miso;\n0x5A;", "spi,miso;\n0x5A;", "spi,miso;\n0x5A\nspi,mosi;\n0xA5;", "spi,miso;\n0x5A;\nspi,miso;\n0x5A;"):
        assert parse_spi_result(bad) is None


def test_lin_observed_reply():
    assert parse_lin_result(OBSERVED_RESULTS["LIN"]) == {"frames": [{"sync": "0x55", "id": "0x10", "parity": "1", "data": ["0x11", "0x22"],
                                                                      "checksum": "0xCC"}]}
    assert parse_lin_result(OBSERVED_RESULTS["LIN"] + ";") is None
    assert parse_lin_result(OBSERVED_RESULTS["LIN"] + "\n0x55,0x11,0,0x01,0x02") is None  # a second frame: the separator was never seen


def test_can_observed_reply_with_its_trailing_text():
    out = parse_can_result(OBSERVED_RESULTS["CAN"])
    assert out["records"] == [{"id": "0x123", "length": 2, "length_field": "0x02", "data": ["0xA5", "0x5A"], "crc": "0x495C", "ack": "yes",
                               "unexplained_fields": {"2": "0", "3": "", "4": "0", "8": "1"}}]
    assert out["trailing_text"] == "1,0x7F"
    assert parse_can_result("can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;") is None  # no trailing text was never seen (round 42)
    for bad in ("can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,maybe;", "can,id,length,data;\n0x123,0;", "can,id,length,data,crc,ack;"):
        assert parse_can_result(bad) is None


def test_i2s_observed_reply():
    out = parse_iis_result(OBSERVED_RESULTS["IIS"])
    assert out["words"][0] == {"channel": "Right CH", "value": "0x3C5A"} and out["words"][1] == {"channel": "Left CH", "value": "0xA5C3"}
    assert len(out["words"]) == 4
    assert parse_iis_result("i2s,type,data;\nCenter CH,0x1;") is None and parse_iis_result("i2s,type,data;") is None


def test_manchester_observed_replies():
    for text, words in (("manchester,header,data,trailer,error;\nB4,69,", ["B4", "69"]), ("manchester,header,data,trailer,error;\n2D,96,", ["2D", "96"]),
                        ("manchester,header,data,trailer,error;\n4B,79,", ["4B", "79"]), ("manchester,header,data,trailer,error;\nD2,9E,", ["D2", "9E"]),
                        ("manchester,header,data,trailer,error;\nerr,err,", ["err", "err"])):
        assert parse_manchester_result(text) == {"words": words}
    assert parse_manchester_result("manchester,header,data,trailer,error;\nB4,69") is None
    assert parse_manchester_result("manchester,header,data,trailer,error;\nB4,69,;") is None


def test_sent_observed_replies():
    one = parse_sent_result("sent,sync,state,id,data,crc,pause;\n0000,0010,,1 2 3 4 5 A,7")
    assert one == {"frames": [{"sync": "0000", "state": "0010", "id": "", "data": ["1", "2", "3", "4", "5", "A"], "crc": "7"}]}
    six = parse_sent_result("sent,sync,state,id,data,crc,pause;\n0000,0010,,1 2 3 4,5")
    assert six["frames"][0]["data"] == ["1", "2", "3", "4"] and six["frames"][0]["crc"] == "5"
    assert parse_sent_result("sent,sync,state,id,data,crc,pause;\n0000,0010,,1 2 3 4 5 A,7;") is None


# ---------------------------------------------------------------------------------------------------------- the tool result
KEYS = {"UART": ("uart", "ASCii"), "IIC": ("iic", "HEX"), "SPI": ("spi", "HEX"), "LIN": ("lin", "HEX"), "CAN": ("can", "HEX"), "IIS": ("iis", "HEX"),
        "MANChester": ("manchester", "HEX"), "SENT": ("sent", "HEX"), "CANFd": ("canfd", "HEX"), "FLEXray": ("flexray", "HEX")}


@pytest.mark.parametrize("proto", list(KEYS))
def test_every_observed_protocol_is_read_parsed_and_the_raw_text_kept(proto):
    key, fmt = KEYS[proto]
    fake, s = mk()
    ready(fake, proto, fmt)
    out = s.decode_result(1)
    assert out["result"] == OBSERVED_RESULTS[proto.upper()] and out["protocol"] == proto and out["format"] == fmt
    assert key in out and out["truncated"] is False
    assert len(res_queries(fake)) == 1 and fake.errors == [] and not fake.wedged
    assert DECODE_RESULT_FORMATS[proto] == fmt


def test_the_verified_pairs_are_exactly_the_observed_ones():
    assert DECODE_RESULT_FORMATS == {p: f for p, (_k, f) in KEYS.items()}


@pytest.mark.parametrize("proto,wrong", [(p, f) for p, (_k, fmt) in KEYS.items() for f in ("BINary", "DECimal", "HEX", "ASCii") if f != fmt])
def test_other_number_formats_are_refused_with_the_result_not_queried(proto, wrong):
    fake, s = mk()
    ready(fake, proto, wrong)
    with pytest.raises(NotAllowed, match="other_format"):
        s.decode_result(1)
    assert res_queries(fake) == []


@pytest.mark.parametrize("proto", ["M1553"])  # FlexRay and CAN FD were read on bus 1 on 2026-12-10 (tests/test_fd_flexray_1210.py)
def test_protocols_never_tried_are_refused_with_the_result_not_queried(proto):
    fake, s = mk()
    ready(fake, proto, "HEX")
    with pytest.raises(NotAllowed, match="other_protocol"):
        s.decode_result(1)
    assert res_queries(fake) == []


@pytest.mark.parametrize("proto", list(KEYS))
def test_a_running_acquisition_is_refused_for_every_protocol(proto):
    fake, s = mk()
    ready(fake, proto, KEYS[proto][1], stopped=False)
    with pytest.raises(NotAllowed, match="running"):
        s.decode_result(1)
    assert res_queries(fake) == []


@pytest.mark.parametrize("proto", list(KEYS))
def test_decode_off_bus_off_and_bus_2_are_refused_for_every_protocol(proto):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="decode is switched off"):
        s.decode_result(1)
    fake.state["DECode"] = True
    with pytest.raises(NotAllowed, match="bus 1 is off"):
        s.decode_result(1)
    ready(fake, proto, KEYS[proto][1], bus=2)
    if DECODE_RESULT_FORMATS_BUS2.get(proto) == KEYS[proto][1] and proto != "UART":
        return  # IIC, SPI and CAN in HEX are read on bus 2 since 2026-12-10 (tests/test_bus2_results_1210.py)
    with pytest.raises(NotAllowed, match="other_bus"):  # UART in ASCii, LIN, I2S, Manchester and SENT were never read on bus 2
        s.decode_result(2)
    assert res_queries(fake) == []


@pytest.mark.parametrize("proto,field", [("IIC", "sdasource"), ("SPI", "misosource"), ("IIS", "dsource"), ("CAN", "source"), ("SENT", "source")])
def test_a_source_channel_that_is_off_is_refused(proto, field):
    fake, s = mk()
    ready(fake, proto, KEYS[proto][1])
    g = group(f"decode.{proto.lower()}")
    mn, _, _ = header_parts(g.header(g.field(field), 1))
    fake.generic[tuple(_norm(mn))] = "C3"
    fake.state["CHANnel3:SWITch"] = False
    with pytest.raises(NotAllowed, match="off"):
        s.decode_result(1)
    assert res_queries(fake) == []


# ---------------------------------------------------------------------------------------------------------- truncation
def test_iic_frame_cut_by_the_screen_edge_carries_a_warning():
    fake, s = mk()
    ready(fake, "IIC", "HEX")
    fake.iic_cut = True
    out = s.decode_result(1)
    assert out["frame_cut_suspected"] is True and "no closing `;`" in out["warnings"][0]
    assert out["iic"]["complete"] is False and out["result"] == "i2c,address,data;\n0xA0(W) A"
    assert any("whole frame must be inside" in n for n in out["notes"])


def test_iic_complete_frame_has_no_warning():
    fake, s = mk()
    ready(fake, "IIC", "HEX")
    out = s.decode_result(1)
    assert "warnings" not in out and "frame_cut_suspected" not in out and out["iic"]["complete"] is True


def test_can_trailing_text_is_returned_without_a_cut_warning():
    fake, s = mk()
    ready(fake, "CAN", "HEX")
    out = s.decode_result(1)
    assert out["can"]["trailing_text"] == "1,0x7F" and len(out["can"]["records"]) == 1
    assert "warnings" not in out and "frame_cut_suspected" not in out


@pytest.mark.parametrize("proto", ["UART", "SPI", "LIN", "IIS", "MANChester", "SENT", "CAN"])
def test_a_cut_result_is_not_detected_for_the_other_protocols_and_no_warning_is_invented(proto):
    # no cut reply of these was ever seen (and LIN, Manchester and SENT replies end without `;` when complete): nothing is said
    fake, s = mk()
    ready(fake, proto, KEYS[proto][1])
    out = s.decode_result(1)
    assert "warnings" not in out and "frame_cut_suspected" not in out
    assert cut_warnings(proto, OBSERVED_RESULTS[proto.upper()]) == []
    assert "CANNOT be detected" in s.decode_result.__doc__


# ---------------------------------------------------------------------------------------------------------- CAN signal type
def test_can_result_reads_the_signal_type_and_parses_with_the_matching_one():
    fake, s = mk()
    ready(fake, "CAN", "HEX")
    out = s.decode_result(1)
    assert out["can_signal"] == "CANH" and out["can"]["records"][0]["id"] == "0x123"
    assert ":DECode:BUS1:CAN:SIGNal?" in fake.commands()
    fake.can_dominant = "CANL"  # the wire is dominant LOW: the unit still reads CANH and answers the garbage shape
    wrong = s.decode_result(1)
    assert "can" not in wrong and any("signal type" in n and "NOT returned as a decoded record" in n for n in wrong["notes"])
    assert wrong["result"] == OBSERVED_RESULT_VARIANTS["can_wrong_signal"]
    s.decode_config(1, settings={"signal": "CANL"})
    right = s.decode_result(1)
    assert right["can_signal"] == "CANL" and right["can"]["records"][0]["id"] == "0x123"


def test_can_signal_setter_is_verified_for_canh_and_canl_on_bus_1_and_2():
    assert setter_status("decode.can", "signal", 1) == "verified"
    assert setter_status("decode.can", "signal", 2) == "verified"  # 2026-12-10: bus 2 CANL set and CANH written back
    fake, s = mk()
    s.decode_config(1, decode_enabled=True, enabled=True)
    s.decode_config(1, protocol="CAN")
    for value in ("CANL", "CANH", "canl"):
        out = s.decode_config(1, settings={"signal": value})
        assert out["applied"] is True and out["buses"][0]["settings"]["signal"] == value.upper()
    assert any(c == ":DECode:BUS1:CAN:SIGNal CANL" for c in fake.writes()) and fake.errors == []


@pytest.mark.parametrize("value", ["RX", "TX", "DIFFerential", "DIFF", "TXRX", "CAN_L"])
def test_can_signal_values_the_unit_rejected_are_refused_with_nothing_sent(value):
    fake, s = mk()
    s.decode_config(1, decode_enabled=True, enabled=True)
    s.decode_config(1, protocol="CAN")
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError), match="unverified|CANH"):  # the enum holds the two observed values only
        s.decode_config(1, settings={"signal": value})
    assert len(fake.writes()) == n


def test_can_signal_setter_state_gate_decode_off_or_bus_off_or_bus_2():
    fake, s = mk()
    with pytest.raises((NotAllowed, ScopeError)):  # decode off and the bus off
        s.decode_config(1, protocol="CAN", settings={"signal": "CANL"})
    assert fake.writes() == []
    with pytest.raises(NotAllowed, match="other_state"):  # bus on, decode off
        s.decode_config(1, enabled=True, protocol="CAN", settings={"signal": "CANL"})
    assert fake.writes() == [":DECode:BUS1 ON"] or all("SIGN" not in c.upper() for c in fake.writes())
    s.decode_config(1, decode_enabled=True, enabled=True)
    s.decode_config(1, protocol="CAN")
    out = s.decode_config(2, enabled=True, protocol="CAN", settings={"signal": "CANL"})  # bus 2 (2026-12-10): decode ON, bus 2 ON, CAN selected
    assert out["applied"] is True and out["buses"][1]["settings"]["signal"] == "CANL"


def test_the_can_trigger_has_no_signal_setting():
    assert "signal" not in group("trigger.can").keys()


# ---------------------------------------------------------------------------------------------------------- SPI data trigger
GOOD = [[1, 0, 1, 0, 0, 1, 0, 1], "1,0,1,0,0,1,0,1", "10100101", ["1", "0", "1", "0", "0", "1", "0", "1"], "1,1,1,1,1,1,1,1", "X,X,X,X,X,X,X,X",
        "x,x,x,x,x,x,x,x"]


def spi_ready(s):
    s.trigger_config(type="SPI")  # the type is selected in its own call (the stored DLENgth is read once SPI is the type)


@pytest.mark.parametrize("value", GOOD)
def test_spi_data_is_sent_as_the_per_bit_comma_list(value):
    fake, s = mk()
    spi_ready(s)
    out = s.trigger_config(settings={"data": value})
    sent = [c for c in fake.writes() if "DATA" in c.upper()]
    assert len(sent) == 1 and sent[0].startswith(":TRIGger:SPI:DATA ")
    arg = sent[0].split(" ", 1)[1]
    assert arg in ("1,0,1,0,0,1,0,1", "1,1,1,1,1,1,1,1", "X,X,X,X,X,X,X,X")  # upper-case X even for "x,x,..."
    assert fake.spi_data == arg.split(",") and fake.errors == []
    assert out["applied_detail"]["data"] is None and any("no read-back" in n for n in out["notes"])


def test_spi_data_exact_wire_text_of_the_observed_value():
    fake, s = mk()
    spi_ready(s)
    s.trigger_config(settings={"data": [1, 0, 1, 0, 0, 1, 0, 1]})
    assert ":TRIGger:SPI:DATA 1,0,1,0,0,1,0,1" in fake.writes() and fake.spi_data_sent == ["1,0,1,0,0,1,0,1"]


def test_spi_data_goes_after_dlength_and_the_type_select():
    fake, s = mk()
    s.trigger_config(type="SPI", settings={"data": "10100101", "dlength": 8, "ttype": "MOSI"})
    w = [c.upper() for c in fake.writes()]
    i_data = next(i for i, c in enumerate(w) if "SPI:DATA" in c)
    assert next(i for i, c in enumerate(w) if "TYPE SPI" in c) < min(i for i, c in enumerate(w) if "DLEN" in c) < i_data
    assert i_data == len(w) - 1 or all("SPI:DATA" not in c for c in w[:i_data])


@pytest.mark.parametrize("value", ["1", "X", "0,1", "1,0,1,0,0,1,0", "1,0,1,0,0,1,0,1,1", [1] * 16, "", []])
def test_spi_data_of_another_length_is_refused_with_nothing_sent(value):
    fake, s = mk()
    spi_ready(s)
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError)):
        s.trigger_config(settings={"data": value})
    assert len(fake.writes()) == n
    assert fake.spi_data_sent == []


@pytest.mark.parametrize("value", ["2,0,1,0,0,1,0,1", "A5", "0xA5", "165", [True] * 8, "1,0,1,0,0,1,0,H"])
def test_spi_data_of_other_values_is_refused_with_nothing_sent(value):
    fake, s = mk()
    spi_ready(s)
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError)):
        s.trigger_config(settings={"data": value})
    assert len(fake.writes()) == n
    assert fake.spi_data_sent == []


def test_spi_data_with_a_dlength_other_than_8_in_the_same_call_is_refused_before_anything_is_sent():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="other_state"):
        s.trigger_config(type="SPI", settings={"data": "10100101", "dlength": 16})
    assert fake.writes() == []


def test_spi_data_is_refused_before_any_write_when_the_unit_reads_another_dlength():
    fake, s = mk()
    spi_ready(s)
    fake.generic[(("TRIGGER", ""), ("SPI", ""), ("DLENGTH", ""))] = "16"
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="other_state") as ei:
        s.trigger_config(settings={"data": "10100101", "ttype": "MISO", "latchedge": "FALLing"})
    assert "before any write" in str(ei.value) and "DLENgth 16" in str(ei.value)
    assert len(fake.writes()) == n and fake.spi_data_sent == [] and fake.errors == []


def test_spi_data_row_is_verified_and_has_no_other_data_setter():
    assert setter_status("trigger.spi", "data") == "verified"
    assert "unverified" in cmd_refusal("trigger.spi.data.other_state")
    for gname in ("trigger.iic", "trigger.uart", "trigger.lin", "trigger.can"):
        assert group(gname).field("data").kind != "bits"

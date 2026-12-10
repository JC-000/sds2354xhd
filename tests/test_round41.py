"""Round 41 findings on the decode results, the CAN signal type and the SPI data trigger: one test per finding."""

import pytest

from fake_scope import OBSERVED_RESULT_VARIANTS, OBSERVED_RESULTS, FakeScope
from siglent_sds2354xhd.decode_results import (can_wrong_signal_shape, cut_warnings, parse_can_result, parse_lin_result, parse_manchester_result,
                                               parse_sent_result, parse_spi_result, parse_uart_result)
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ready(fake, proto, fmt):
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("FORMAT", ""))] = fmt
    fake.trigger_status = "Stop"


DLEN = (("TRIGGER", ""), ("SPI", ""), ("DLENGTH", ""))


# R41-1 (superseded 2026-12-10 by the SPI sweep: any list of eight 0/1/X values is sent; any other length is refused, see test_sweep_1210_spi.py)
@pytest.mark.parametrize("value", ["0,1,0,1,1", "1,0,1,0,0,1,0,1,0", "X"])
def test_r41_1_a_list_of_another_length_is_refused_and_the_message_says_eight(value):
    fake, s = mk()
    s.trigger_config(type="SPI")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="exactly 8 values"):
        s.trigger_config(settings={"data": value})
    assert len(fake.writes()) == n and fake.spi_data_sent == []


# R41-2: only the spellings that were sent
def test_r41_2_the_new_queries_use_the_long_forms_and_the_fake_rejects_the_short_ones():
    fake, s = mk()
    ready(fake, "CAN", "HEX")
    s.decode_result(1)
    assert ":DECode:BUS1:CAN:SIGNal?" in fake.commands() and not any(c.upper().endswith("CAN:SIGN?") for c in fake.commands())
    s.trigger_config(type="SPI")
    s.trigger_config(settings={"data": "1,0,1,0,0,1,0,1"})
    assert ":TRIGger:SPI:DLENgth?" in fake.commands() and not any(c.upper().endswith("SPI:DLEN?") for c in fake.commands())
    f2, _s2 = mk()
    for short in (":DEC:BUS1:CAN:SIGN?", ":TRIG:SPI:DLEN?"):
        f2.write(short)
        assert f2.errors and f2.errors.pop().startswith("-113") and not f2.replies
    f2.write(":DECode:BUS1:CAN:SIGNal?")
    assert f2.replies.pop() == b"CANH\n"


# R41-3: a complete CAN reply is not flagged as cut
def test_r41_3_complete_can_reply_has_no_cut_flag_and_the_tail_is_an_unnamed_trailing_field():
    fake, s = mk()
    ready(fake, "CAN", "HEX")
    out = s.decode_result(1)
    assert "frame_cut_suspected" not in out and "warnings" not in out and out["can"]["trailing_text"] == "1,0x7F"
    assert cut_warnings("CAN", OBSERVED_RESULTS["CAN"]) == []
    assert "partial_record" not in out["can"]
    assert "CANNOT be detected" in s.decode_result.__doc__ and "CAN" in s.decode_result.__doc__.split("CANNOT be detected")[0][-400:]


# R41-4: the known garbage shape is not a decoded record
def test_r41_4_wrong_signal_garbage_and_inconsistent_lengths_come_back_raw():
    garbage = OBSERVED_RESULT_VARIANTS["can_wrong_signal"]
    assert can_wrong_signal_shape(garbage) and not can_wrong_signal_shape(OBSERVED_RESULTS["CAN"])
    assert parse_can_result(garbage) is None
    assert parse_can_result("can,id,length,data,crc,ack;\n0x123,0,,0,0x08,0xA5,0x495C,1,yes;") is None  # length 8, one data byte
    assert parse_can_result("can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,no;") is None  # `no` was seen only with the garbage
    fake, s = mk()
    ready(fake, "CAN", "HEX")
    fake.can_dominant = "CANL"
    out = s.decode_result(1)
    assert "can" not in out and out["result"] == garbage and any("NOT returned as a decoded record" in n for n in out["notes"])
    ok = parse_can_result(OBSERVED_RESULTS["CAN"])
    assert ok["records"][0]["ack"] == "yes"  # the text seen, not a boolean


# R41-5: shapes that were never seen come back raw
@pytest.mark.parametrize("fn,text", [
    (parse_uart_result, "uart,rx,rx_err;\nuart,tx,tx_err;"),
    (parse_uart_result, "uart,rx,rx_err;\nA,;\nb,;\nuart,tx,tx_err;\nA,;"),  # rx and tx counts differ
    (parse_uart_result, "uart,rx,rx_err;\nA,;\nuart,tx,tx_err;"),
    (parse_spi_result, "spi,miso;\nspi,mosi;"),
    (parse_spi_result, "spi,miso;\n0x5A;\nspi,mosi;"),
    (parse_lin_result, "lin,sync,id,parity,data,checksum;\n0x55,0x10,Err,0x11 0x22,0xCC"),
    (parse_lin_result, "lin,sync,id,parity,data,checksum;\n0x55,0x10,1,0x11,0xCC"),  # one data byte
    (parse_sent_result, "sent,sync,state,id,data,crc,pause;\n0000,0010,,,7"),
    (parse_manchester_result, "manchester,header,data,trailer,error;\nB4,"),
])
def test_r41_5_unobserved_shapes_are_not_parsed(fn, text):
    assert fn(text) is None


def test_r41_5_the_tool_returns_an_unobserved_shape_raw_with_a_note():
    fake, s = mk()
    ready(fake, "SPI", "HEX")
    fake.decode_results["SPI"] = "spi,miso;\nspi,mosi;"
    out = s.decode_result(1)
    assert "spi" not in out and out["result"] == "spi,miso;\nspi,mosi;" and "raw text" in out["notes"][0]


# R41-6: everything is read and checked before any write
def test_r41_6_a_call_that_will_be_refused_sends_nothing_when_the_type_is_spi():
    fake, s = mk()
    s.trigger_config(type="SPI")
    fake.generic[DLEN] = "16"
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="before any write"):
        s.trigger_config(settings={"data": "1,0,1,0,0,1,0,1", "ttype": "MISO", "latchedge": "FALLing"})
    assert len(fake.writes()) == n


def test_r41_6_selecting_the_type_in_the_same_call_needs_dlength_8_and_otherwise_sends_nothing():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="select the type first"):
        s.trigger_config(type="SPI", settings={"data": "1,0,1,0,0,1,0,1"})
    assert fake.writes() == []
    s.trigger_config(type="SPI", settings={"data": "1,0,1,0,0,1,0,1", "dlength": 8})
    assert fake.spi_data == list("1,0,1,0,0,1,0,1".split(","))


def test_r41_6_the_state_is_read_again_just_before_the_data_and_an_ignored_dlength_write_stops_it():
    fake, s = mk()
    s.trigger_config(type="SPI")
    orig = fake.respond

    def respond(cmd):
        if cmd.upper().startswith(":TRIGGER:SPI:DLENGTH?") and any("DLENGTH 8" in w.upper() for w in fake.writes()):
            return b"16\n"  # the unit ignored the dlength write
        return orig(cmd)

    fake.respond = respond
    with pytest.raises(NotAllowed, match="NOT sent"):
        s.trigger_config(settings={"data": "1,0,1,0,0,1,0,1", "dlength": 8})
    assert fake.spi_data_sent == []


# lows
def test_r41_7_the_iic_cut_warning_needs_the_header_and_a_record():
    for text in ("", "garbage", "i2c,address,data;", "i2c,address,data;\n"):
        assert cut_warnings("IIC", text) == []
    assert cut_warnings("IIC", OBSERVED_RESULT_VARIANTS["iic_cut"])


def test_r41_10_decode_state_does_not_read_the_can_signal_on_bus_2_or_with_decode_off():
    fake, s = mk()
    fake.generic[(("DECODE", ""), ("BUS", "2"))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", "2"), ("PROTOCOL", ""))] = "CAN"
    s.decode_state()
    assert not any("SIGNal?" in c for c in fake.commands())
    fake2, s2 = mk()
    fake2.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    fake2.generic[(("DECODE", ""), ("BUS", "1"), ("PROTOCOL", ""))] = "CAN"
    s2.decode_state()  # decode master OFF
    assert not any("SIGNal?" in c for c in fake2.commands())
    fake2.state["DECode"] = True
    s2.decode_state()
    assert any("BUS1:CAN:SIGNal?" in c for c in fake2.commands())


def test_r41_12_lin_parity_keeps_its_header_name():
    assert parse_lin_result(OBSERVED_RESULTS["LIN"])["frames"][0]["parity"] == "1"

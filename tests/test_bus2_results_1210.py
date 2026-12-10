"""Decode results on bus 2, as read on 2026-12-10 13:00-13:03 (one unit, live-probe-results-1210b): UART in HEX with parity NONE, IIC, SPI and CAN in HEX, decode ON, bus 2 ON, that
protocol selected, the acquisition stopped. Bus 1 is not widened. Every refusal proves with the command trace that no write and no result query went out.
The fake answers the UART HEX text of OBSERVED_UART_HEX_BUS2 on bus 2 (observed); everything else comes from the bus 1 observations of 2026-12-09, which the bus 2 replies equalled."""

import pytest

from fake_scope import OBSERVED_RESULTS, OBSERVED_UART_HEX_BUS2, FakeScope
from siglent_sds2354xhd.decode_results import parse_uart_hex_result, parse_uart_result
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import DECODE_RESULT_FORMATS, DECODE_RESULT_FORMATS_BUS2, cmd_refusal


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ready(fake, proto, fmt, bus=2, stopped=True, parity=None):
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", str(bus)))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("FORMAT", ""))] = fmt
    if parity is not None:
        fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("UART", ""), ("PARITY", ""))] = parity
    if stopped:
        fake.trigger_status = "Stop"


def res_queries(fake):
    return [c for c in fake.commands() if "RES?" in c.upper()]


# ------------------------------------------------------------------------------------------------------------ the observed reply and its parse
HEX_TEXT = "uart,rx,rx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;\nuart,tx,tx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;"  # live-probe-results-1210b, UART table, verbatim


def test_the_fake_text_is_the_observed_text():
    assert OBSERVED_UART_HEX_BUS2 == HEX_TEXT


def test_uart_hex_parse_gives_the_tokens_as_the_unit_wrote_them():
    assert parse_uart_hex_result(HEX_TEXT) == {"rx": ["0x41", "0x62", "0x23", "0x37"], "tx": ["0x41", "0x62", "0x23", "0x37"]}


@pytest.mark.parametrize("text", [
    HEX_TEXT.replace("0x62,;", "0x62,Parity Err;", 1),  # an error text in HEX was never seen
    HEX_TEXT.replace("0x41", "65", 1),  # another token form
    HEX_TEXT.replace("0x41", "0x041", 1),
    HEX_TEXT[:-1],  # last record without its `;`
    HEX_TEXT.split("uart,tx")[0],  # no tx block
    "uart,rx,rx_err;\nuart,tx,tx_err;",  # empty blocks
    "uart,rx,rx_err;\n0x41,;\nuart,tx,tx_err;\n0x41,;\n0x62,;",  # rx and tx counts differ
    OBSERVED_RESULTS["UART"],  # the ASCii text is not a HEX shape
])
def test_uart_hex_other_shapes_stay_raw(text):
    assert parse_uart_hex_result(text) is None


def test_the_ascii_parser_still_refuses_hex_tokens():
    assert parse_uart_result(HEX_TEXT) is None


# ------------------------------------------------------------------------------------------------------------ the tool on bus 2
def test_uart_hex_parity_none_on_bus_2_is_read_parsed_and_the_raw_text_kept_with_the_exact_wire_order():
    fake, s = mk()
    ready(fake, "UART", "HEX", parity="NONE")
    n0 = len(fake.commands())
    out = s.decode_result(2)
    assert out["bus"] == 2 and out["protocol"] == "UART" and out["format"] == "HEX"
    assert out["result"] == HEX_TEXT and out["truncated"] is False and out["length"] == len(HEX_TEXT)
    assert out["uart"] == {"rx": ["0x41", "0x62", "0x23", "0x37"], "tx": ["0x41", "0x62", "0x23", "0x37"]}
    assert any("UART in HEX" in n for n in out["notes"])
    assert fake.commands()[n0:] == [":DEC?", ":DEC:BUS2?", ":DEC:BUS2:PROT?", ":DEC:BUS2:FORM?", ":DECode:BUS2:UART:PARity?", ":DECode:BUS2:UART:RXSource?", ":CHAN1:SWIT?",
                                    ":DECode:BUS2:UART:TXSource?", ":CHAN1:SWIT?", ":TRIG:STAT?", ":DEC:BUS2:RES?"]
    assert fake.writes() == [] and fake.errors == [] and not fake.wedged  # nothing is ever written by a result read


@pytest.mark.parametrize("proto,key", [("IIC", "iic"), ("SPI", "spi"), ("CAN", "can")])
def test_iic_spi_can_in_hex_on_bus_2_read_the_same_text_as_bus_1(proto, key):
    fake, s = mk()
    ready(fake, proto, "HEX", bus=1)
    ready(fake, proto, "HEX", bus=2)
    one, two = s.decode_result(1), s.decode_result(2)
    assert two["result"] == one["result"] == OBSERVED_RESULTS[proto]
    assert two[key] == one[key] and two["bus"] == 2
    assert [c for c in fake.commands() if "RES?" in c.upper()] == [":DEC:BUS1:RES?", ":DEC:BUS2:RES?"]
    assert fake.writes() == []


def test_can_on_bus_2_reads_the_signal_type_too():
    fake, s = mk()
    ready(fake, "CAN", "HEX")
    n0 = len(fake.commands())
    out = s.decode_result(2)
    assert out["can_signal"] == "CANH"
    assert fake.commands()[n0:] == [":DEC?", ":DEC:BUS2?", ":DEC:BUS2:PROT?", ":DEC:BUS2:FORM?", ":DECode:BUS2:CAN:SOURce?", ":CHAN1:SWIT?", ":DECode:BUS2:CAN:SIGNal?",
                                    ":TRIG:STAT?", ":DEC:BUS2:RES?"]


def test_the_pairs_allowed_on_bus_2_are_exactly_the_observed_ones_and_bus_1_is_not_widened():
    assert DECODE_RESULT_FORMATS_BUS2 == {"UART": "HEX", "IIC": "HEX", "SPI": "HEX", "CAN": "HEX"}
    assert DECODE_RESULT_FORMATS["UART"] == "ASCii"  # bus 1 UART HEX stays refused


def test_uart_hex_on_bus_1_is_still_refused_with_the_result_not_queried():
    fake, s = mk()
    ready(fake, "UART", "HEX", bus=1, parity="NONE")
    with pytest.raises(NotAllowed, match="other_format"):
        s.decode_result(1)
    assert res_queries(fake) == [] and fake.writes() == []


# ------------------------------------------------------------------------------------------------------------ refusals, each with a trace
def refused(fake, s, match, bus=2):
    with pytest.raises(NotAllowed, match=match):
        s.decode_result(bus)
    assert res_queries(fake) == [] and fake.writes() == [] and not fake.wedged


@pytest.mark.parametrize("parity", ["ODD", "EVEN", "MARK", "SPACe"])
def test_bus_2_uart_hex_with_a_parity_other_than_none_is_refused(parity):
    fake, s = mk()
    ready(fake, "UART", "HEX", parity=parity)
    refused(fake, s, "other_bus")


def test_bus_2_uart_in_ascii_is_refused():
    fake, s = mk()
    ready(fake, "UART", "ASCii", parity="NONE")
    refused(fake, s, "other_bus")


@pytest.mark.parametrize("proto", ["LIN", "IIS", "MANChester", "SENT"])
def test_bus_2_protocols_read_on_bus_1_only_are_refused(proto):
    fake, s = mk()
    ready(fake, proto, "HEX")
    refused(fake, s, "other_bus")


@pytest.mark.parametrize("proto,fmt", [("IIC", "BINary"), ("IIC", "DECimal"), ("SPI", "ASCii"), ("CAN", "BINary"), ("UART", "BINary"), ("UART", "DECimal")])
def test_bus_2_other_number_formats_are_refused(proto, fmt):
    fake, s = mk()
    ready(fake, proto, fmt, parity="NONE")
    refused(fake, s, "other_bus")


@pytest.mark.parametrize("proto", ["M1553"])
def test_bus_2_protocols_never_read_anywhere_are_refused(proto):
    fake, s = mk()
    ready(fake, proto, "HEX")
    refused(fake, s, "other_protocol")


@pytest.mark.parametrize("proto", ["FLEXray", "CANFd"])
def test_bus_2_flexray_and_can_fd_were_read_on_bus_1_only_and_are_refused_on_bus_2(proto):
    fake, s = mk()
    ready(fake, proto, "HEX")
    refused(fake, s, "other_bus")


@pytest.mark.parametrize("proto,parity", [("UART", "NONE"), ("IIC", None), ("SPI", None), ("CAN", None)])
def test_a_running_acquisition_is_still_refused_on_bus_2(proto, parity):
    # the 2026-12-10 UART read with the acquisition running gave the same text as the read after the stop; no cause is known and the gate stays
    fake, s = mk()
    ready(fake, proto, "HEX", stopped=False, parity=parity)
    refused(fake, s, "running")


def test_bus_2_off_is_refused_although_the_unit_answered_a_full_table_with_it_off():
    # 2026-12-10 13:01:14: with bus 2 OFF the unit returned the same UART table again (a stale result, not an empty one): the tool does not ask
    fake, s = mk()
    ready(fake, "UART", "HEX", parity="NONE")
    fake.generic[(("DECODE", ""), ("BUS", "2"))] = "OFF"
    refused(fake, s, "decode bus 2 is off")


def test_decode_off_is_refused_on_bus_2():
    fake, s = mk()
    ready(fake, "UART", "HEX", parity="NONE")
    fake.state["DECode"] = False
    refused(fake, s, "decode is switched off")


def test_a_source_channel_that_is_off_is_refused_on_bus_2():
    fake, s = mk()
    ready(fake, "IIC", "HEX")
    fake.state["CHANnel2:SWITch"] = False  # the IIC sda source of bus 2 reads C2 by default or another: switch every channel but C1 off
    fake.state["CHANnel3:SWITch"] = False
    fake.state["CHANnel4:SWITch"] = False
    fake.generic[(("DECODE", ""), ("BUS", "2"), ("IIC", ""), ("SDASOURCE", ""))] = "C3"
    refused(fake, s, "off")


def test_a_uart_hex_reply_with_a_shape_not_seen_stays_raw_with_a_note():
    fake, s = mk()
    ready(fake, "UART", "HEX", parity="NONE")
    fake.decode_results["UART"] = "uart,rx,rx_err;\n0x41,Framing;\nuart,tx,tx_err;\n0x41,Framing;"
    out = s.decode_result(2)
    assert "uart" not in out and out["result"].startswith("uart,rx,rx_err;") and any("`uart` is absent" in n for n in out["notes"])


def test_the_status_rows_say_what_was_read():
    assert "UART with parity NONE" in cmd_refusal("query.decode_result.other_bus")
    assert cmd_refusal("query.decode_result") is None

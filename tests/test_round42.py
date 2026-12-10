"""Round 42 findings (R42-1 to R42-8): one test each."""

import pathlib

import pytest

from fake_scope import OBSERVED_RESULTS, FakeScope
from siglent_sds2354xhd import decode_results
from siglent_sds2354xhd.decode_results import parse_can_result, parse_iis_result, parse_lin_result, parse_spi_result
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope

ROOT = pathlib.Path(__file__).parent.parent
CAN_ONE = "can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;"


def mk():
    fake = FakeScope()
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def test_r42_1_the_tool_table_no_longer_promises_a_can_cut_warning():
    line = next(x for x in (ROOT / "docs/mcp-tools.md").read_text().splitlines() if x.startswith("| `sds_decode_result`"))
    assert "IIC or CAN" not in line and "IIC result looks cut" in line and "cannot be detected" in line


@pytest.mark.parametrize("fn,text", [
    (parse_spi_result, "spi,miso;\n0x5A;\nspi,mosi;\n0xA5;\n0x3C;"),  # word counts differ
    (parse_iis_result, "i2s,type,data;\nRight CH,0x3C5A;"),  # one word
    (parse_iis_result, "i2s,type,data;\nRight CH,0x3C5A;\nRight CH,0x3C5A;"),  # no alternation
    (parse_can_result, CAN_ONE),  # no trailing text was never seen
    (parse_can_result, CAN_ONE + "\n0x124,0,,0,0x01,0x11,0x1111,1,yes;\n1,0x7F"),  # two records
    (parse_lin_result, "lin,sync,id,parity,data,checksum;\n0x55,0x10,1,0x11 0x22,0xC"),  # checksum cut mid-field
    (parse_lin_result, "lin,sync,id,parity,data,checksum;\n0x5,0x10,1,0x11 0x22,0xCC"),
])
def test_r42_2_unobserved_neighbours_return_none(fn, text):
    assert fn(text) is None


def test_r42_2_the_observed_replies_still_parse_and_the_docs_name_the_neighbours():
    assert parse_can_result(OBSERVED_RESULTS["CAN"]) is not None and parse_lin_result(OBSERVED_RESULTS["LIN"]) is not None
    assert parse_spi_result(OBSERVED_RESULTS["SPI"]) is not None and parse_iis_result(OBSERVED_RESULTS["IIS"]) is not None
    assert "these neighbours" in decode_results.__doc__ and "exactly the observed shape" not in decode_results.__doc__
    assert "these neighbours" in (ROOT / "docs/mcp-tools.md").read_text()


def test_r42_3_the_third_garbage_can_reply_is_stated_as_logged_and_returned_raw():
    third = "can,id,length,data,crc,ack;\n0x15555555,,1,0,0x0A,0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA,0x5555,0,no;\n0"
    assert parse_can_result(third) is None and not decode_results.can_wrong_signal_shape(third)
    notes = (ROOT / "docs/protocol-notes.md").read_text()
    assert "0x15555555" in notes and "16:32:18" in notes and "cause not established" in notes
    assert "only with the reply the unit gave for the wrong signal type" not in decode_results.parse_can_result.__doc__


def test_r42_4_the_spi_data_gate_wording_is_the_same_everywhere_and_says_what_the_code_does():
    key = "refuses before any write when the call gives a dlength other than 8"
    for rel in ("src/siglent_sds2354xhd/mcp_server.py", "src/siglent_sds2354xhd/status.py", "docs/mcp-tools.md"):
        assert key in (ROOT / rel).read_text(), rel
    for rel in ("src/siglent_sds2354xhd/mcp_server.py", "docs/mcp-tools.md"):
        assert "reads DLENgth before any write and again" not in (ROOT / rel).read_text()


def test_r42_5_protocol_notes_says_any_list_of_eight_values_since_the_1210_sweep():
    text = (ROOT / "docs/protocol-notes.md").read_text()
    assert "eight values only" not in text and "only the three lists" not in text
    assert "any list of eight 0/1/X values" in text and "List index 0 is the first bit on the wire" in text


def test_r42_6_the_short_form_rule_in_the_fake_is_labelled_a_fixture_not_an_observation():
    src = (ROOT / "tests/fake_scope.py").read_text()
    assert "TEST FIXTURE, NOT OBSERVED" in src and "the unit rejected the standard short form" not in src
    assert "first four of the twelve lines observed" in src


def test_r42_7_the_module_docstring_names_all_three_ways_unknown_fields_are_returned():
    d = decode_results.__doc__
    assert "unexplained_fields" in d and "trailing_text" in d and "`parity`" in d and "`sync`" in d


def test_r42_8_an_unreadable_or_non_spi_dlength_at_the_recheck_is_a_refusal_that_lists_what_was_sent():
    fake, s = mk()
    s.trigger_config(type="SPI")
    orig = fake.respond

    def respond(cmd):
        if cmd.upper().startswith(":TRIGGER:SPI:DLENGTH?") and any("DLENGTH 8" in w.upper() for w in fake.writes()):
            return b"not a number\n"
        return orig(cmd)

    fake.respond = respond
    with pytest.raises(NotAllowed, match="NOT sent") as ei:
        s.trigger_config(settings={"data": "1,0,1,0,0,1,0,1", "dlength": 8, "ttype": "MOSI"})
    assert "the other settings" in str(ei.value) and fake.spi_data_sent == []

    fake2, s2 = mk()
    s2.trigger_config(type="SPI")
    orig2 = fake2.respond

    def respond2(cmd):
        if cmd.upper().startswith(":TRIG:TYPE?") and any("DLENGTH 8" in w.upper() for w in fake2.writes()):
            return b"EDGE\n"  # the type no longer reads SPI just before the data
        return orig2(cmd)

    fake2.respond = respond2
    with pytest.raises(NotAllowed, match="NOT sent") as ei2:
        s2.trigger_config(settings={"data": "1,0,1,0,0,1,0,1", "dlength": 8})
    assert "trigger type EDGE, DLENgth None" in str(ei2.value) and fake2.spi_data_sent == []

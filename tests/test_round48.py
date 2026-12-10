"""Round 48 fixes: the timebase text states observations (no instruction the evidence contradicts), a blank cell 2 stays raw, no date or ESI naming in the generic notes,
the cut warning says what it checks, the stale doc row and docstring keys, and the two logged full rows."""

from pathlib import Path

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.decode_results import (CANFD_GARBAGE_NOTE, PARTIAL_ROW_NOTES, TIMEBASE_OBSERVED, canfd_brs_garbage_shape, cut_warnings,
                                               parse_canfd_result)
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import CMDS

FDH = "canfd,id,brs,esi,length,data,crc,ack;\n"
FXH = "flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;\n"
D8 = "0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0"
ROOT = Path(__file__).parent.parent


def mk(proto, text):
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("FORMAT", ""))] = "HEX"
    fake.trigger_status = "Stop"
    fake.decode_results[proto.upper()] = text
    return Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


CUT_FD = FDH + "0x2A5,0,1,0,0,0x0C,0x11 0x22 0x33 0x44 0x55 0x66 0x77 0x88 0x99"
CUT_FX = FXH + ",TSS,00100,0x0AA,0x78,0x329,0x09," + " ".join(f"0x{(i % 16) * 17:02X}" for i in range(103))
PARTIAL_FD = FDH + "0x123,,1,,0x34 0x78 0xDE,0x002283,,0x7F"
PARTIAL_FX = FXH + ",TSS,00100,0x3B4,0x12 0x78 0xBC,0x6E2112;"


@pytest.mark.parametrize("proto,text", [("CANFd", CUT_FD), ("FLEXray", CUT_FX), ("CANFd", PARTIAL_FD), ("FLEXray", PARTIAL_FX)])
def test_the_timebase_text_is_an_observation_not_an_instruction_the_evidence_contradicts(proto, text):
    out = mk(proto, text).decode_result(1)
    said = " ".join(out.get("warnings", []) + out["notes"])
    assert "put the frame at 10" not in said and "Put the whole frame on the screen at 10 to 50" not in said and "it was 24 to 35 us long) and read again" not in said
    assert TIMEBASE_OBSERVED in said and "same capture" not in said
    assert "at 500 us/div for CAN FD at nominal 100 kbit/s without bit-rate switching" in said


def test_the_notes_say_a_new_capture_at_each_timebase():
    for text in PARTIAL_ROW_NOTES.values():
        assert "a new capture" in text
    from siglent_sds2354xhd.decode_results import PROTOCOL_NOTES
    assert "A new capture" in PROTOCOL_NOTES["CANFd"] and "A new capture" in PROTOCOL_NOTES["FLEXray"] and "same capture" not in PROTOCOL_NOTES["CANFd"]


def test_a_blank_cell_2_is_not_a_full_row():
    ok = FDH + f"0x123,0,1,0,0,0x08,{D8},0x004BCF,0x01,yes;\n1,0x7F"
    assert parse_canfd_result(ok) is not None
    for bad in (ok.replace("0x123,0,1,0,0,", "0x123,,1,0,0,"), FDH + f"0x123,,,1,,0x08,{D8},0x004BCF,0x01,yes;\n1,0x7F", FDH + f"0x123,,1,0,0,0x08,{D8},0x004BCF,0x01,yes;\n1,0x7F"):
        assert parse_canfd_result(bad) is None


def test_the_generic_note_has_no_2026_12_09_date_for_these_protocols_and_nothing_names_esi():
    out = mk("CANFd", PARTIAL_FD).decode_result(1)
    assert "`canfd` is absent" in out["notes"][0] and "2026-12-09" not in out["notes"][0]
    out = mk("FLEXray", PARTIAL_FX).decode_result(1)
    assert "2026-12-09" not in out["notes"][0]
    assert "ESI position" not in CANFD_GARBAGE_NOTE and "cell 5" in CANFD_GARBAGE_NOTE
    assert canfd_brs_garbage_shape(FDH + "0x123,0,1,1,1,0x40,0xFF")


def test_the_cut_warning_says_the_reply_has_no_semicolon():
    w = cut_warnings("CANFd", CUT_FD)[0]
    assert "reply has no `;`" in w and "row with no" not in w


def test_the_tool_table_row_and_the_docstring_name_can_fd_and_flexray():
    table = [ln for ln in (ROOT / "docs" / "mcp-tools.md").read_text().splitlines() if ln.startswith("| `sds_decode_result`")][0]
    assert "CAN FD and FlexRay in HEX" in table and "CAN FD or FlexRay reply has no closing `;`" in table
    assert "`canfd`, `flexray`" in Scope.decode_result.__doc__


def test_the_dead_500kbps_row_is_gone_and_the_note_carries_the_refusal():
    assert "decode.canfd.baudnominal.500kbps" not in CMDS

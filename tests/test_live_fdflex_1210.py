"""Findings of the live run of 2026-12-10 15:39-15:46 through the tool (live-verify-check-1210-fdflex.md): a header-only reply gets a note, the refusal text of a value the unit
refused says it was sent, the CAN FD note ends with a full stop, and the garbage-record note says what the record holds without asserting what was sent."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.decode_results import (CANFD_GARBAGE_NOTE, HEADER_ONLY_NOTES, PROTOCOL_NOTES, header_only_shape, parse_canfd_result,
                                               parse_flexray_result)
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope

FXH = "flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;"  # log-c5: the whole reply for the 112-byte frame at 10 us/div
FDH = "canfd,id,brs,esi,length,data,crc,ack;"
GARBAGE_FD = FDH + "\n0x123,0,1,1,1,0x40,0xFF"  # log B4 (1 byte A5, BRS, 100 kbit/s / 5 Mbit/s, 100 us/div)


def mk(proto, text=None):
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("FORMAT", ""))] = "HEX"
    fake.trigger_status = "Stop"
    if text is not None:
        fake.decode_results[proto.upper()] = text
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


@pytest.mark.parametrize("proto,header", [("FLEXray", FXH), ("CANFd", FDH)])
@pytest.mark.parametrize("tail", ["", "\n"])
def test_a_header_only_reply_stays_raw_gets_its_note_and_no_cut_claim(proto, header, tail):
    fake, s = mk(proto, header + tail)
    out = s.decode_result(1)
    assert out["result"].startswith(header) and ("flexray" not in out and "canfd" not in out)
    assert HEADER_ONLY_NOTES[proto] in out["notes"]
    assert "frame_cut_suspected" not in out and "warnings" not in out
    assert not any("not the full row" in n for n in out["notes"])  # it is not a partial row
    assert fake.writes() == []


def test_the_flexray_header_only_note_states_the_two_states_seen_and_no_cause():
    note = HEADER_ONLY_NOTES["FLEXray"]
    assert "no rows" in note and "idling low" in note and "112-byte" in note and "10 us/div" in note and "no cut warning is set" in note


def test_only_the_header_line_alone_is_header_only():
    assert header_only_shape("FLEXray", FXH) and header_only_shape("FLEXray", FXH + "\n") and header_only_shape("CANFd", FDH)
    assert not header_only_shape("FLEXray", FDH) and not header_only_shape("CAN", FDH) and not header_only_shape("FLEXray", FXH + "\n,TSS")
    assert parse_flexray_result(FXH) is None and parse_canfd_result(FDH) is None


def test_a_refused_value_that_was_sent_says_so_and_other_values_keep_the_generic_text():
    fake, s = mk("CANFd")
    s.decode_config(1, decode_enabled=True, enabled=True)
    s.decode_config(1, protocol="CANFd")
    n = len(fake.writes())
    with pytest.raises(NotAllowed) as e:
        s.decode_config(1, settings={"baudnominal": "500kbps"})
    msg = str(e.value)
    assert "never sent to the instrument" not in msg and "sent on 2026-12-10" in msg and "refused it with -224" in msg and "only 100kbps" in msg
    with pytest.raises(NotAllowed) as e:
        s.decode_config(1, settings={"baudnominal": "500KBPS"})
    assert "refused it with -224" in str(e.value)
    for settings in ({"baudnominal": "5kbps"}, {"bauddata": "3Mbps"}):
        with pytest.raises(NotAllowed) as e:
            s.decode_config(1, settings=settings)
        assert "never sent to the instrument" in str(e.value) and "-224" not in str(e.value)
    assert len(fake.writes()) == n  # nothing was sent by any refusal


def test_the_can_fd_note_ends_with_a_full_stop_and_the_others_still_do_not_change():
    assert PROTOCOL_NOTES["CANFd"].endswith("whole at 50 us/div.")
    assert PROTOCOL_NOTES["FLEXray"].endswith("whole at 10 us/div")


def test_the_garbage_note_states_the_record_and_that_it_did_not_vary_without_saying_what_was_sent():
    assert "length cell 0x40" in CANFD_GARBAGE_NOTE and "data 0xFF" in CANFD_GARBAGE_NOTE and "the same for every payload tried" in CANFD_GARBAGE_NOTE.replace("read the same", "the same")
    for bad in ("were sent", "was sent", "did not match what"):
        assert bad not in CANFD_GARBAGE_NOTE
    fake, s = mk("CANFd", GARBAGE_FD)
    out = s.decode_result(1)
    assert CANFD_GARBAGE_NOTE in out["notes"] and "canfd" not in out and "frame_cut_suspected" not in out

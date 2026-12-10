"""CAN FD and FlexRay decode results on bus 1 and the CAN FD baud values, as read on 2026-12-10 (one unit, frames from a bit-banged ESP32 generator checked offline, no
external reference vector; evidence: live-fd-flexray-1210.md and -part2.md, probe log 14:39-15:08). Each parser on the exact logged reply texts, garbage and truncated input, each
gate's refusal with the command trace proving that no write and no result query went out, the notes (a CRC shown is not a CRC check, partial rows, the garbage record, a cut
frame) and the baud values with their exact wire text."""

import random

import pytest

from fake_scope import OBSERVED_RESULTS, FakeScope
from siglent_sds2354xhd.decode_results import (canfd_brs_garbage_shape, cut_warnings, parse_canfd_result, parse_flexray_result, partial_row_shape)
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import DECODE_RESULT_FORMATS, DECODE_RESULT_FORMATS_BUS2, OBSERVED_VALUES, OBSERVED_VALUES_INDEX, cmd_refusal, setter_status

FDH = "canfd,id,brs,esi,length,data,crc,ack;\n"
FXH = "flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;\n"
D8 = "0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0"
D12 = "0x11 0x22 0x33 0x44 0x55 0x66 0x77 0x88 0x99 0xAA 0xBB 0xCC"
D20 = "0x30 0x31 0x32 0x33 0x34 0x35 0x36 0x37 0x38 0x39 0x3A 0x3B 0x3C 0x3D 0x3E 0x3F 0x40 0x41 0x42 0x43"


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ready(fake, proto, fmt="HEX", bus=1, stopped=True):
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", str(bus)))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("FORMAT", ""))] = fmt
    if stopped:
        fake.trigger_status = "Stop"


def res_queries(fake):
    return [c for c in fake.commands() if "RES?" in c.upper()]


# ------------------------------------------------------------------------------------------------------------ CAN FD: the replies as logged
# (text, id, data, crc, flags 2..5, cell 9); every row is followed by the line `1,0x7F`
FD_FULL = [
    ("0x123,0,1,0,0,0x01,0xA5,0x01521E,0x03,yes;", "0x123", ["0xA5"], "0x01521E", ("0", "1", "0", "0"), "0x03"),            # 14:39:12
    (f"0x123,0,1,0,0,0x08,{D8},0x004BCF,0x01,yes;", "0x123", D8.split(" "), "0x004BCF", ("0", "1", "0", "0"), "0x01"),       # 14:39:37, 14:49:21
    (f"0x2A5,0,1,0,0,0x0C,{D12},0x01CB0E,0x03,yes;", "0x2A5", D12.split(" "), "0x01CB0E", ("0", "1", "0", "0"), "0x03"),    # 14:48:36
    (f"0x055,0,1,0,0,0x14,{D20},0x064106,0x03,yes;", "0x055", D20.split(" "), "0x064106", ("0", "1", "0", "0"), "0x03"),    # 14:48:48 (CRC21)
    (f"0x123,0,1,0,0,0x08,{D8},0x004BCA,0x03,yes;", "0x123", D8.split(" "), "0x004BCA", ("0", "1", "0", "0"), "0x03"),      # 14:49:09 wrong CRC
    (f"0x123,0,,1,,0x08,{D8},0x002283,0x01,yes;", "0x123", D8.split(" "), "0x002283", ("0", "", "1", ""), "0x01"),          # 15:02:51 1M/2M, 50 us/div
    (f"0x2A5,0,1,1,,0x0C,{D12},0x015602,0x01,yes;", "0x2A5", D12.split(" "), "0x015602", ("0", "1", "1", ""), "0x01"),      # 15:03:13
    ("0x123,0,1,1,,0x01,0xA5,0x017E4A,0x01,yes;", "0x123", ["0xA5"], "0x017E4A", ("0", "1", "1", ""), "0x01"),               # 15:03:25
    (f"0x123,0,1,1,,0x08,{D8},0x002286,0x01,yes;", "0x123", D8.split(" "), "0x002286", ("0", "1", "1", ""), "0x01"),        # 15:03:36 wrong CRC
    (f"0x123,0,1,1,,0x08,{D8},0x002283,,yes;", "0x123", D8.split(" "), "0x002283", ("0", "1", "1", ""), ""),                # 15:06:18 cell 9 blank
    (f"0x123,0,1,1,,0x08,{D8},0x002283,0x01,yes;", "0x123", D8.split(" "), "0x002283", ("0", "1", "1", ""), "0x01"),        # 15:04:35, 15:06:07 (1M/5M)
]


@pytest.mark.parametrize("row,id_,data,crc,flags,cell9", FD_FULL, ids=[r[0][:28] + str(i) for i, r in enumerate(FD_FULL)])
def test_canfd_every_logged_full_row_is_parsed_with_the_raw_cells_by_position(row, id_, data, crc, flags, cell9):
    out = parse_canfd_result(FDH + row + "\n1,0x7F")
    assert out == {"records": [{"id": id_, "length": len(data), "length_field": f"0x{len(data):02X}", "data": data, "crc": crc, "ack": "yes",
                                "unexplained_fields": {"2": flags[0], "3": flags[1], "4": flags[2], "5": flags[3], "9": cell9}}],
                   "trailing_text": "1,0x7F"}


def test_canfd_a_wrong_crc_is_returned_as_received_and_nothing_marks_it():
    good = parse_canfd_result(FDH + FD_FULL[1][0] + "\n1,0x7F")["records"][0]
    bad = parse_canfd_result(FDH + FD_FULL[4][0] + "\n1,0x7F")["records"][0]
    assert good["crc"] == "0x004BCF" and bad["crc"] == "0x004BCA"
    assert set(bad) == set(good) and bad["ack"] == "yes"  # no error key, no flag: only the CRC text and cell 9 differ


# the replies of the same run that are NOT the full row: each returns None (raw text plus a note in the tool)
FD_NOT_FULL = [
    "0x123,0,1,1,1,0x40,0xFF",                                                          # the constant record (14:40:04, 15:04:04, ...)
    "0x2A5,0,1,1,1,0x40,0xFF",                                                          # 14:49:58 (id differs)
    "0x123,0,1,1,1,0x40",                                                               # 14:44:18, 15:07:03
    "0x123,0,1,1,,0x40,0xFF",                                                           # 14:45:33
    "0x123,0,1,1,,0x30,0x00 0x00",                                                      # 14:47:49, 15:06:51
    "0x123,0,1,1,,0x30,0x8A 0xA7 0xFF 0xFF",                                            # 14:48:01
    "0x123,0,1,1,,0x40,0xE2 0xA9 0xFF 0xFF",                                            # 14:48:12
    "0x123,0,1,1,,0x00,,0x03,yes;\n1,0x7F",                                             # 14:43:16: nine cells
    "0x123,0,1,1,1,0x40,0xFF,,0x0D2,0,0,,0x01,,0x00378A,0x01,yes;\n1",                  # 14:51:34 control
    "0x123,,1,,0x017E4A,,0x7F",                                                         # 14:55:06 (500 us/div, 1M/2M)
    "0x123,,1,,0x34 0x78 0xDE,0x002283,,0x7F",                                          # 14:56:27
    "0x2A5,,1,,0x22 0x44 0x77 0x99 0xCC,0x015602,,0x7F",                                # 14:57:19
    "0x123,,1,,0x34 0x78 0xDE,0x002286,,0x7F",                                          # 14:57:31
    "0x123,,1,,0x12 0x56 0x9A 0xBC 0xF0,0x002283,,yes;",                                # 14:56:51 (1M/1M)
    f"0x123,0,1,1,,0x04,0x09 0x1A 0x2B 0x3C,0x00BEDD,,yes;\n0",                         # 15:04:23 (1M/5M, sp 0.6)
    f"0x123,0,1,1,,0x09 0x1A 0x2B 0x3C,0x00BEDD,,yes;\n0",                              # 15:05:14
    "0x123,0,1,1,,0x04 0x8D 0x15 0x9E 0x26 0xAF 0x37 0xBC 0x26 0x10 0x92 0x2B 0x07 0xFF 0xFF",  # 15:04:58
    "0x123,0,1,0,0,0x05,0xC2 0xFF 0xFF",                                                # 15:05:44
    f"0x123,0,1,1,,{D8},0x002283,0x01,yes;\n1,0x7F",                                    # 15:05:55: no length cell (nine cells)
    "0x123,0,1,1,,0x00,,0x0142DC,0x03,yes;\n1,0x7F",                                    # 15:06:40: length 0x00 with no data: not the form seen with data
    f"0x2A5,0,1,0,0,0x0C,{D12.rsplit(' ', 3)[0]}",                                      # 14:50:49: cut by the screen edge (data 0x11..0x99, no `;`)
]


@pytest.mark.parametrize("row", FD_NOT_FULL, ids=[f"{i}" for i in range(len(FD_NOT_FULL))])
def test_canfd_the_other_logged_replies_are_not_parsed_as_frames(row):
    assert parse_canfd_result(FDH + row) is None


def test_canfd_the_cut_reply_is_the_one_logged_at_1450():
    cut = "0x2A5,0,1,0,0,0x0C,0x11 0x22 0x33 0x44 0x55 0x66 0x77 0x88 0x99"
    assert f"0x2A5,0,1,0,0,0x0C,{D12.rsplit(' ', 3)[0]}" == cut
    assert parse_canfd_result(FDH + cut) is None


@pytest.mark.parametrize("variant", [
    lambda r: r.replace("0x08,", "0x07,", 1),                      # length differs from the data
    lambda r: r.replace(",yes;", ",no;"),                          # ack text never seen with a real frame
    lambda r: r.replace("0x004BCF", "0x04BCF"),                    # CRC of another width
    lambda r: r.replace("0x123", "0x1234", 1),                     # id of another width
    lambda r: r.replace(",0x01,yes", ",0x02,yes"),                 # cell 9 form never seen
    lambda r: r.replace("0,1,0,0,0x08", "2,1,0,0,0x08"),           # flag cell form never seen
    lambda r: r.replace("0,1,0,0,0x08", "0,0,0,0,0x08"),           # position 3 read 1 or blank only
    lambda r: r + "\n1,0x7F",                                      # a second trailing line
    lambda r: r.replace("\n1,0x7F", "\n0"),                        # another trailing line
    lambda r: r.replace("\n1,0x7F", ""),                           # no trailing line
    lambda r: r.replace("0x12 0x34", "0x12  0x34"),                # double space
    lambda r: r.replace("0xBC", "0xbc"),                           # lower case
    lambda r: r.replace(";\n", ";\n\n"),
    lambda r: r.replace(FDH, "canfd,id,brs,esi;\n"),
    lambda r: r.replace(FDH, ""),
])
def test_canfd_shapes_next_to_the_observed_one_stay_raw(variant):
    text = FDH + FD_FULL[1][0] + "\n1,0x7F"
    assert parse_canfd_result(text) is not None
    assert parse_canfd_result(variant(text)) is None


# ------------------------------------------------------------------------------------------------------------ FlexRay: the replies as logged
FX_FULL = [
    (f",TSS,00100,0x123,0x04,0x3B4,0x05,{D8},0x6E2112;", "00100", "0x123", "0x04", 4, "0x3B4", "0x05", D8.split(" "), "0x6E2112"),            # 15:02:19, 10 us/div
    (",TSS,00100,0x2A5,0x03,0x254,0x21,0x11 0x22 0x33 0x44 0x55 0x66,0xC007C5;", "00100", "0x2A5", "0x03", 3, "0x254", "0x21",
     "0x11 0x22 0x33 0x44 0x55 0x66".split(" "), "0xC007C5"),                                                                                  # 15:07:34
    (",TSS,00000,0x055,0x02,0x167,0x0A,0x00 0x00 0x00 0x00,0x6C850D;", "00000", "0x055", "0x02", 2, "0x167", "0x0A", ["0x00"] * 4, "0x6C850D"),  # null frame
    (",TSS,00111,0x010,0x01,0x013,0x00,0xAA 0xBB,0x55310C;", "00111", "0x010", "0x01", 1, "0x013", "0x00", ["0xAA", "0xBB"], "0x55310C"),       # sync, startup
    (f",TSS,00100,0x123,0x04,0x3B4,0x05,{D8},0x6E2117;", "00100", "0x123", "0x04", 4, "0x3B4", "0x05", D8.split(" "), "0x6E2117"),            # wrong frame CRC
    (f",TSS,00100,0x123,0x04,0x3B1,0x05,{D8},0x7FD525;", "00100", "0x123", "0x04", 4, "0x3B1", "0x05", D8.split(" "), "0x7FD525"),            # wrong header CRC
    (f",TSS,00100,0x123,0x04,0x3B4,0x05,{D8},0x003427;", "00100", "0x123", "0x04", 4, "0x3B4", "0x05", D8.split(" "), "0x003427"),            # 15:08:53 channel-B init
]


@pytest.mark.parametrize("row,ind,id_,pl,words,hcrc,cyc,data,fcrc", FX_FULL, ids=[f"{i}" for i in range(len(FX_FULL))])
def test_flexray_every_logged_full_row_is_parsed(row, ind, id_, pl, words, hcrc, cyc, data, fcrc):
    assert parse_flexray_result(FXH + row) == {"frames": [{"indicator": ind, "id": id_, "pl": pl, "payload_words": words, "hcrc": hcrc, "cyc": cyc,
                                                           "data": data, "fcrc": fcrc}]}


def test_flexray_wrong_crcs_are_returned_as_received_and_nothing_marks_them():
    good = parse_flexray_result(FXH + FX_FULL[0][0])["frames"][0]
    for row, field, value in ((FX_FULL[4][0], "fcrc", "0x6E2117"), (FX_FULL[5][0], "hcrc", "0x3B1")):
        bad = parse_flexray_result(FXH + row)["frames"][0]
        assert bad[field] == value and set(bad) == set(good) and bad["id"] == good["id"] and bad["data"] == good["data"]


FX_NOT_FULL = [
    FXH.rstrip("\n"),                                                                    # 14:59:18: the header only (no row)
    ",TSS,00100,0x3B4,0x12 0x78 0xBC,0x6E2112;",                                         # 15:00:34 (500 us/div): six cells
    ",TSS,0x254,0x11 0x44 0x66",                                                         # 15:00:56
    ",TSS,00000,0x167,0x00 0x00",                                                        # 15:01:07
    ",TSS,00100,0x3B4,0x12 0x78 0xBC,0x6E2117;",                                         # 15:01:18
    ",TSS,00100,0x3B1,0x12 0x78 0xBC,0x7FD525;",                                         # 15:01:28
    ",TSS,00111,0x013,0xAA,0x55310C;",                                                   # 15:01:39
    ",TSS,00100,0x254,0x11 0x44 0x66",                                                   # 15:01:56
    ",TSS,00100,0x0AA,0x78,0x329,0x09," + " ".join(f"0x{i % 16 * 17:02X}" for i in range(103)),  # 15:08:38: cut by the screen edge (6 x 00..FF, then 00..66; no frame CRC, no `;`)
]


@pytest.mark.parametrize("row", FX_NOT_FULL, ids=[f"{i}" for i in range(len(FX_NOT_FULL))])
def test_flexray_the_other_logged_replies_are_not_parsed_as_frames(row):
    text = row if row.startswith("flx,") else FXH + row
    assert parse_flexray_result(text) is None


@pytest.mark.parametrize("variant", [
    lambda r: r.replace("0x04,0x3B4", "0x03,0x3B4", 1),            # payload length differs from the data
    lambda r: r.replace("0x04,0x3B4", "0x00,0x3B4", 1),            # zero words
    lambda r: r.replace(",TSS,", ",TS,", 1),
    lambda r: r.replace(",TSS,", "x,TSS,", 1),                     # symbol cell not blank
    lambda r: r.replace("00100", "0010", 1),                       # indicator of another width
    lambda r: r.replace("00100", "00102", 1),
    lambda r: r.replace("0x3B4", "0x3B", 1),                       # header CRC of another width
    lambda r: r.replace("0x6E2112", "0x6E21", 1),                  # frame CRC of another width
    lambda r: r[:-1],                                              # no closing `;`
    lambda r: r + "\n",                                            # anything after the `;`
    lambda r: r + ";",
    lambda r: r.replace(",0x05,", ",,", 1),                        # a blank cell
    lambda r: r.replace("0xF0", "0xf0"),
    lambda r: r.replace(FXH, "flx,symbol;\n"),
])
def test_flexray_shapes_next_to_the_observed_one_stay_raw(variant):
    text = FXH + FX_FULL[0][0]
    assert parse_flexray_result(text) is not None
    assert parse_flexray_result(variant(text)) is None


# ------------------------------------------------------------------------------------------------------------ never raise
ALL_TEXTS = [FDH + r[0] + "\n1,0x7F" for r in FD_FULL] + [FDH + r for r in FD_NOT_FULL] + [FXH + r[0] for r in FX_FULL] + [FXH + r for r in FX_NOT_FULL[1:]]


@pytest.mark.parametrize("parser", [parse_canfd_result, parse_flexray_result])
def test_parsers_never_raise_and_only_the_whole_text_is_a_frame(parser):
    for text in ALL_TEXTS:
        whole = parser(text)
        for cut in range(len(text)):
            part = parser(text[:cut])
            assert part is None  # no proper prefix of a reply is a frame
        assert whole is None or parser(text) == whole


@pytest.mark.parametrize("parser", [parse_canfd_result, parse_flexray_result])
def test_parsers_never_raise_on_garbage(parser):
    rng = random.Random(1210)
    alphabet = "0123456789ABCDEFx,;\n yes0xTSSflxcanfd"
    for _ in range(3000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 80)))
        assert parser(text) is None
        assert parser(FDH + text) is None or parser is parse_canfd_result
        assert parser(FXH + text) is None or parser is parse_flexray_result
    for text in ("", "\n", ";", "\x00", "é", FDH * 2, FXH * 2, FDH + FXH, FXH + FDH):
        assert parser(text) is None
    assert parse_canfd_result(FXH + FX_FULL[0][0]) is None and parse_flexray_result(FDH + FD_FULL[0][0] + "\n1,0x7F") is None


def test_the_garbage_record_and_the_partial_rows_are_told_apart():
    for row in FD_NOT_FULL[:3]:
        assert canfd_brs_garbage_shape(FDH + row) and not partial_row_shape("CANFd", FDH + row)
    assert canfd_brs_garbage_shape(FDH + FD_NOT_FULL[8])  # the control reply starts with the record (14:51:34)
    for row in FD_NOT_FULL[3:8] + FD_NOT_FULL[9:]:
        assert not canfd_brs_garbage_shape(FDH + row) and partial_row_shape("CANFd", FDH + row)
    assert not partial_row_shape("CANFd", FDH + FD_FULL[0][0] + "\n1,0x7F") and not partial_row_shape("CANFd", FDH)
    assert partial_row_shape("FLEXray", FXH + FX_NOT_FULL[1]) and not partial_row_shape("FLEXray", FXH + FX_FULL[0][0])
    assert not partial_row_shape("FLEXray", FXH) and not partial_row_shape("CAN", FDH + FD_NOT_FULL[3])


# ------------------------------------------------------------------------------------------------------------ the tool
SRC1 = [":DEC?", ":DEC:BUS1?", ":DEC:BUS1:PROT?", ":DEC:BUS1:FORM?"]


@pytest.mark.parametrize("proto,key,source", [("CANFd", "canfd", "CANFd"), ("FLEXray", "flexray", "FLEXray")])
def test_the_result_is_read_in_the_observed_state_with_the_exact_wire_order(proto, key, source):
    fake, s = mk()
    ready(fake, proto)
    n0 = len(fake.commands())
    out = s.decode_result(1)
    assert out["bus"] == 1 and out["protocol"] == proto and out["format"] == "HEX" and key in out
    assert out["result"] == OBSERVED_RESULTS[proto.upper()] and out["truncated"] is False
    assert fake.commands()[n0:] == SRC1 + [f":DECode:BUS1:{source}:SOURce?", ":CHAN1:SWIT?", ":TRIG:STAT?", ":DEC:BUS1:RES?"]
    assert fake.writes() == [] and fake.errors == [] and not fake.wedged
    assert any("NOT a CRC check" in n or "NOT CRC checks" in n for n in out["notes"]) and "warnings" not in out and "frame_cut_suspected" not in out


def test_canfd_result_carries_the_cells_by_position_and_the_trailing_line():
    fake, s = mk()
    ready(fake, "CANFd")
    rec = s.decode_result(1)["canfd"]
    assert rec["trailing_text"] == "1,0x7F" and rec["records"][0]["unexplained_fields"] == {"2": "0", "3": "1", "4": "0", "5": "0", "9": "0x01"}
    assert rec["records"][0]["crc"] == "0x004BCF" and len(rec["records"][0]["data"]) == 8


def test_flexray_result_keeps_the_crcs_as_received():
    fake, s = mk()
    ready(fake, "FLEXray")
    frame = s.decode_result(1)["flexray"]["frames"][0]
    assert frame["hcrc"] == "0x3B4" and frame["fcrc"] == "0x6E2112" and frame["payload_words"] == 4 and frame["cyc"] == "0x05"


def test_a_wrong_crc_through_the_tool_is_not_marked_and_the_note_says_a_crc_is_not_a_check():
    fake, s = mk()
    ready(fake, "CANFd")
    fake.decode_results["CANFD"] = FDH + FD_FULL[4][0] + "\n1,0x7F"
    out = s.decode_result(1)
    assert out["canfd"]["records"][0]["crc"] == "0x004BCA" and "warnings" not in out
    assert any("NOT a CRC check" in n and "nothing marking it" in n for n in out["notes"])
    ready(fake, "FLEXray")
    fake.decode_results["FLEXRAY"] = FXH + FX_FULL[5][0]
    out = s.decode_result(1)
    assert out["flexray"]["frames"][0]["hcrc"] == "0x3B1" and "warnings" not in out
    assert any("NOT CRC checks" in n for n in out["notes"])


def test_the_garbage_record_comes_back_raw_with_its_note_and_no_cut_flag():
    fake, s = mk()
    ready(fake, "CANFd")
    fake.decode_results["CANFD"] = FDH + "0x123,0,1,1,1,0x40,0xFF"
    out = s.decode_result(1)
    assert "canfd" not in out and out["result"].endswith("0x40,0xFF")
    assert any("constant record" in n and "NOT a decoded frame" in n for n in out["notes"]) and "frame_cut_suspected" not in out
    assert not any("full row" in n for n in out["notes"])


def test_a_partial_row_comes_back_raw_with_the_timebase_note():
    fake, s = mk()
    ready(fake, "CANFd")
    fake.decode_results["CANFD"] = FDH + "0x123,,1,,0x34 0x78 0xDE,0x002283,,0x7F"
    out = s.decode_result(1)
    assert "canfd" not in out and any("500 us/div" in n and "50 us/div" in n and "not the full row" in n for n in out["notes"])
    assert out["frame_cut_suspected"] is True  # no `;`: the reply is incomplete
    ready(fake, "FLEXray")
    fake.decode_results["FLEXRAY"] = FXH + FX_NOT_FULL[1]
    out = s.decode_result(1)
    assert "flexray" not in out and any("500 us/div" in n and "10 us/div" in n for n in out["notes"]) and "warnings" not in out  # this partial row ends with `;`


def test_a_frame_cut_by_the_screen_edge_carries_the_warning_for_both_protocols():
    fake, s = mk()
    ready(fake, "CANFd")
    fake.decode_results["CANFD"] = FDH + "0x2A5,0,1,0,0,0x0C,0x11 0x22 0x33 0x44 0x55 0x66 0x77 0x88 0x99"
    out = s.decode_result(1)
    assert out["frame_cut_suspected"] is True and "no `;`" in out["warnings"][0] and "CAN FD" in out["warnings"][0] and "canfd" not in out
    ready(fake, "FLEXray")
    fake.decode_results["FLEXRAY"] = FXH + FX_NOT_FULL[-1]
    out = s.decode_result(1)
    assert out["frame_cut_suspected"] is True and "FlexRay" in out["warnings"][0] and "flexray" not in out and out["result"].startswith("flx,")


def test_a_complete_reply_has_no_cut_warning_and_the_other_protocols_are_unchanged():
    for proto, text in (("CANFd", OBSERVED_RESULTS["CANFD"]), ("FLEXray", OBSERVED_RESULTS["FLEXRAY"])):
        assert cut_warnings(proto, text) == []
    assert cut_warnings("CANFd", FDH) == [] and cut_warnings("FLEXray", FXH) == [] and cut_warnings("CAN", FDH + "0x1") == []
    assert cut_warnings("IIC", "i2c,address,data;\n0xA0(W) A") != []


def test_a_reply_longer_than_max_chars_is_not_parsed_and_gets_no_partial_note():
    fake, s = mk()
    ready(fake, "CANFd")
    out = s.decode_result(1, max_chars=100)
    assert out["truncated"] is True and "canfd" not in out and not any("not the full row" in n for n in out["notes"])


# ------------------------------------------------------------------------------------------------------------ gates: each refusal sends nothing
def refused(fake, s, match, bus=1):
    n = len(fake.commands())
    with pytest.raises(NotAllowed, match=match):
        s.decode_result(bus)
    assert res_queries(fake) == [] and fake.writes() == [] and not fake.wedged
    return fake.commands()[n:]


@pytest.mark.parametrize("proto", ["CANFd", "FLEXray"])
def test_decode_off_bus_off_a_running_acquisition_and_a_source_off_are_refused(proto):
    fake, s = mk()
    assert refused(fake, s, "decode is switched off") == [":DEC?"]
    fake.state["DECode"] = True
    assert refused(fake, s, "bus 1 is off") == [":DEC?", ":DEC:BUS1?"]
    ready(fake, proto, stopped=False)
    trace = refused(fake, s, "running")
    assert trace[-1] == ":TRIG:STAT?"
    ready(fake, proto)
    fake.state["CHANnel1:SWITch"] = False
    trace = refused(fake, s, "off")
    assert trace[-1] == ":CHAN1:SWIT?"


@pytest.mark.parametrize("proto", ["CANFd", "FLEXray"])
@pytest.mark.parametrize("fmt", ["BINary", "DECimal", "ASCii"])
def test_a_number_format_other_than_hex_is_refused(proto, fmt):
    fake, s = mk()
    ready(fake, proto, fmt)
    trace = refused(fake, s, "other_format")
    assert trace == SRC1  # the format is read, then nothing more


@pytest.mark.parametrize("proto", ["CANFd", "FLEXray"])
def test_bus_2_is_refused_for_both_with_nothing_sent(proto):
    fake, s = mk()
    ready(fake, proto, bus=2)
    trace = refused(fake, s, "other_bus", bus=2)
    assert trace == [":DEC?", ":DEC:BUS2?", ":DEC:BUS2:PROT?", ":DEC:BUS2:FORM?"]


def test_bus_2_off_is_refused_before_anything_is_read_for_the_protocol():
    fake, s = mk()
    fake.state["DECode"] = True
    assert refused(fake, s, "bus 2 is off", bus=2) == [":DEC?", ":DEC:BUS2?"]


def test_a_protocol_not_selected_on_the_bus_reads_that_protocol_and_m1553_stays_refused():
    fake, s = mk()
    ready(fake, "M1553")
    assert refused(fake, s, "other_protocol") == [":DEC?", ":DEC:BUS1?", ":DEC:BUS1:PROT?"]


def test_the_status_rows_say_what_was_read_and_what_was_not():
    assert DECODE_RESULT_FORMATS["CANFd"] == "HEX" and DECODE_RESULT_FORMATS["FLEXray"] == "HEX"
    assert "CANFd" not in DECODE_RESULT_FORMATS_BUS2 and "FLEXray" not in DECODE_RESULT_FORMATS_BUS2
    assert cmd_refusal("query.decode_result") is None
    assert "MIL-STD-1553" in cmd_refusal("query.decode_result.other_protocol") and "FlexRay, CAN FD or" not in cmd_refusal("query.decode_result.other_protocol")
    assert "FlexRay and CAN FD were read on bus 1 only" in cmd_refusal("query.decode_result.other_bus")
    assert "NOT a CRC check" in Scope.decode_result.__doc__


# ------------------------------------------------------------------------------------------------------------ the CAN FD baud values
P1 = ":DECode:BUS1:CANFd:"


def decode_fd(s):
    s.decode_config(1, decode_enabled=True, enabled=True)
    s.decode_config(1, protocol="CANFd")


NOMINAL = ["1Mbps", "250kbps", "50kbps", "25kbps", "10kbps", "100kbps"]
DATA = ["2Mbps", "500kbps", "1Mbps", "8Mbps", "5Mbps", "10Mbps"]


@pytest.mark.parametrize("value", NOMINAL)
def test_each_nominal_value_the_run_applied_is_sent_in_the_logged_spelling_and_read_back(value):
    fake, s = mk()
    decode_fd(s)
    out = s.decode_config(1, settings={"baudnominal": value})
    assert fake.writes()[-1] == f"{P1}BAUDNominal {value}"
    assert out["applied_detail"]["baudnominal"] is True and fake.errors == []


@pytest.mark.parametrize("value", DATA)
def test_each_data_value_the_run_applied_is_sent_in_the_logged_spelling_and_read_back(value):
    fake, s = mk()
    decode_fd(s)
    out = s.decode_config(1, settings={"bauddata": value})
    assert fake.writes()[-1] == f"{P1}BAUDData {value}"
    assert out["applied_detail"]["bauddata"] is True and fake.errors == []


@pytest.mark.parametrize("value", ["1mbps", "1MBPS", "1 Mbps", "1000000", "1M", "1Mbit"])
def test_other_spellings_of_a_nominal_value_are_refused_or_sent_in_the_observed_spelling_only(value):
    fake, s = mk()
    decode_fd(s)
    n = len(fake.writes())
    try:
        s.decode_config(1, settings={"baudnominal": value})
    except NotAllowed:
        assert len(fake.writes()) == n  # refused: nothing was sent
        return
    assert fake.writes()[n:] == [f"{P1}BAUDNominal 1Mbps"]  # a case variant is sent as the observed text, never as typed


@pytest.mark.parametrize("settings", [{"baudnominal": "500kbps"}, {"baudnominal": "100000"}, {"baudnominal": "2Mbps"}, {"baudnominal": "5kbps"},
                                      {"bauddata": "3Mbps"}, {"bauddata": "250kbps"}, {"bauddata": "5000000"}, {"bauddata": "CUSTom"}])
def test_the_refused_and_untried_values_are_not_sent(settings):
    fake, s = mk()
    decode_fd(s)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(1, settings=settings)
    assert len(fake.writes()) == n


def test_the_value_the_unit_refused_is_recorded_and_the_old_only_100kbps_note_is_corrected():
    assert OBSERVED_VALUES[("decode.canfd", "baudnominal")] == ("100kbps", "1Mbps", "250kbps", "50kbps", "25kbps", "10kbps")
    assert OBSERVED_VALUES[("decode.canfd", "bauddata")] == ("5Mbps", "10Mbps", "2Mbps", "500kbps", "1Mbps", "8Mbps")
    assert "500kbps" not in OBSERVED_VALUES[("decode.canfd", "baudnominal")]
    from siglent_sds2354xhd.status import NOTES
    note = NOTES[("decode.canfd", "baudnominal")]
    assert "-224" in note and "stayed `50kbps`" in note and "never sends it" in note
    assert "REFUSED BY THE UNIT" in note and "500kbps" in note and "earlier note that only `100kbps` works was wrong" in note
    assert "Only the found value" not in note


def test_bus_2_keeps_its_own_narrower_lists():
    assert OBSERVED_VALUES_INDEX[("decode.canfd", "bauddata", 2)] == ("5Mbps", "10Mbps")
    assert setter_status("decode.canfd", "baudnominal", 1) == "verified" and setter_status("decode.canfd", "baudnominal", 2) == "unverified"
    fake, s = mk()
    s.decode_config(2, decode_enabled=True, enabled=True, protocol="CANFd")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="index 2"):
        s.decode_config(2, settings={"bauddata": "2Mbps"})  # applied on bus 1 only
    with pytest.raises(NotAllowed):
        s.decode_config(2, settings={"baudnominal": "1Mbps"})  # never tried on bus 2
    assert len(fake.writes()) == n
    s.decode_config(2, settings={"bauddata": "5Mbps"})
    assert fake.writes()[-1] == ":DECode:BUS2:CANFd:BAUDData 5Mbps"


def test_the_trigger_canfd_nominal_baud_is_unchanged():
    assert OBSERVED_VALUES[("trigger.canfd", "baudnominal")] == ("100kbps",)
    assert OBSERVED_VALUES[("trigger.canfd", "bauddata")] == ("5Mbps", "10Mbps")

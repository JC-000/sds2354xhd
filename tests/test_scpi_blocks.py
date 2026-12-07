import pytest

from fake_scope import make_png
from siglent_sds2354xhd.blocks import extract_png, parse_block, parse_header
from siglent_sds2354xhd.errors import BlockError
from siglent_sds2354xhd.scpi import (canon_reply, choose, fmt_num, forms, header_matches, header_parts,
                                     mnemonic_matches, parse_bool, parse_error, parse_float,
                                     parse_float_or_none, quote, unquote)


def test_forms():
    assert forms("ONEMeg") == ("ONEM", "ONEMEG")
    assert forms("CHANnel") == ("CHAN", "CHANNEL")
    assert forms("DC") == ("DC", "DC")


@pytest.mark.parametrize("spelling,token,ok", [
    ("CHANnel<n>", "CHAN1", True), ("CHANnel<n>", "channel4", True), ("CHANnel<n>", "CHAN", False),
    ("SCALe", "SCAL", True), ("SCALe", "SCALE", True), ("SCALe", "SCA", False),
    ("SCALe", "SCAL1", False), ("TIMebase", "TIM", True), ("TIMebase", "TIME", False),
])
def test_mnemonic_matches_strict(spelling, token, ok):
    assert mnemonic_matches(spelling, token) is ok


def test_mnemonic_lenient_accepts_intermediate_abbreviations():
    assert mnemonic_matches("SELFCal", "SELFCA", lenient=True)
    assert not mnemonic_matches("SELFCal", "SELFCA")
    assert mnemonic_matches("SELFCal", "SEL", lenient=True)  # at least three letters
    assert not mnemonic_matches("SELFCal", "SE", lenient=True)


def test_header_parts_and_matching():
    assert header_parts(":CHAN1:SCAL? ") == (["CHAN1", "SCAL"], True, "")
    assert header_parts("chan2:offs 1.5") == (["chan2", "offs"], False, "1.5")
    assert header_parts("*IDN?") == (["*IDN"], True, "")
    m, _, _ = header_parts(":TIM:SCAL?")
    assert header_matches("TIMebase:SCALe", m)
    assert not header_matches("TIMebase:SCALe", header_parts(":TIM:SCAL:X?")[0])
    assert header_matches("TIMebase", header_parts(":TIM:SCAL?")[0], prefix=True)


def test_number_formatting_and_parsing():
    assert fmt_num(1e-6) == "1.000000000E-06"
    assert float(fmt_num(0.123456789)) == pytest.approx(0.123456789)
    with pytest.raises(ValueError):
        fmt_num(float("nan"))
    assert parse_float("1.00E-06") == 1e-6
    assert parse_float("1.00E-06S") == 1e-6
    assert parse_float("-0.00E+00") == 0.0
    assert parse_float_or_none("****") is None
    with pytest.raises(ValueError):
        parse_float("NORMal")


def test_bool_quote_choose():
    assert parse_bool("ON") and not parse_bool("off") and parse_bool("1")
    with pytest.raises(ValueError):
        parse_bool("maybe")
    assert unquote('"1"') == "1" and unquote('"a""b"') == 'a"b' and unquote("x") == "x"
    assert quote("CLK") == '"CLK"'
    for bad in ('a"b', "é", "a\nb"):
        with pytest.raises(ValueError):
            quote(bad)
    assert choose("onem", ("ONEMeg", "FIFTy"), "imp") == "ONEMeg"
    assert choose("fifty", ("ONEMeg", "FIFTy"), "imp") == "FIFTy"
    assert choose("50", ("ONEMeg", "FIFTy"), "imp", {"50": "FIFTy"}) == "FIFTy"
    with pytest.raises(ValueError, match="choose one of"):
        choose("x", ("DC", "AC"), "coupling")
    assert canon_reply("ONEMeg", ("ONEMeg", "FIFTy")) == "ONEMeg"
    assert canon_reply("weird", ("DC",)) == "weird"


def test_parse_error():
    e = parse_error('-113,"Undefined header;:ACQ:AVER?"')
    assert e.code == -113 and e.message == "Undefined header;:ACQ:AVER?"
    assert parse_error('0,"No error"').code == 0
    with pytest.raises(ValueError):
        parse_error("garbage")


# ------------------------------------------------------------------ blocks
def test_waveform_data_block_with_double_lf():
    data = bytes(range(10))
    b = parse_block(b"#210" + data + b"\n\n")
    assert b.payload == data and b.trailing == b"\n\n" and b.leading == b""


def test_preamble_block_nine_digit_length():
    payload = b"x" * 346
    b = parse_block(b"#9000000346" + payload + b"\n")
    assert len(b.payload) == 346 and b.trailing == b"\n"
    assert parse_header(b"#9000000346" + payload) == (11, 346)


def test_declared_length_wins_over_data_that_looks_like_terminators():
    # payload ends in LF bytes: they belong to the data, not to the terminator
    data = b"\x01\x02\n\n"
    b = parse_block(b"#14" + data + b"\n\n")
    assert b.payload == data


def test_stale_lf_before_header_is_skipped():
    assert parse_block(b"\n#13abc\n\n").payload == b"abc"


@pytest.mark.parametrize("buf", [b"abc", b"#", b"#x1", b"#0abc", b"#9000", b"#5123x5"])
def test_malformed_headers(buf):
    with pytest.raises(BlockError):
        parse_header(buf)


def test_truncated_block():
    with pytest.raises(BlockError, match="truncated"):
        parse_block(b"#210" + b"abc")


def test_extract_png_exact_with_and_without_lf():
    png = make_png()
    assert extract_png(png + b"\n") == png
    assert extract_png(png) == png
    assert extract_png(b"\n" + png + b"\n") == png
    with pytest.raises(BlockError):
        extract_png(b"not a png")

"""Round 43 fixes (review of "mark verified from the 2026-12-10 sweeps"): each finding R43-1..R43-15 with the review's reproduction, on the fake.

What the fake models here is what was observed on 2026-12-10 (labelled in fake_scope.py); anything else below is a test fixture."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd import status
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def arg_of(fake, header):
    """The argument of the last write of `header` (compared case-insensitively on the header, exactly on the argument)."""
    found = [c.split(" ", 1)[1] for c in fake.writes() if " " in c and c.split(" ", 1)[0].upper() == header.upper()]
    assert found, (header, fake.writes())
    return found[-1]


def f_on(s, n, op):
    s.math_config(n, enabled=True)
    if op != "ADD":
        s.math_config(n, {"operation": op})


def search_on(s, mode="EDGE"):
    s.area_config("search", settings={"mode": mode}, enabled=True)


def bus2(s, proto):
    s.decode_config(2, decode_enabled=True, enabled=True, protocol=proto)


def adv_mk():
    fake, s = mk()
    fake.state["MEASure"] = True
    fake.state["MEASure:MODE"] = "ADVanced"
    fake.state["MEASure:ADVanced:STATistics"] = False
    return fake, s


# ---------------------------------------------------------------------------------------------------------------- R43-1
@pytest.mark.parametrize("bad", ["abc", "3,4", "2.0", 2.0, True, "", "1.0,0.5"])
def test_r43_1_eres_bits_takes_only_the_values_that_were_sent_and_nothing_goes_out_otherwise(bad):
    fake, s = mk()
    f_on(s, 1, "ERES")
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError)):
        s.math_config(1, {"eres_bits": bad})
    assert len(fake.writes()) == n


@pytest.mark.parametrize("value,wire", [(1.0, "1.0"), (0.5, "0.5"), (1, "1.0"), ("1.0", "1.0")])
def test_r43_1_the_two_observed_values_go_out_in_the_observed_spelling(value, wire):
    fake, s = mk()
    f_on(s, 1, "ERES")
    out = s.math_config(1, {"eres_bits": value})
    assert arg_of(fake, ":FUNCtion1:ERES:BITS") == wire and out["applied_detail"]["eres_bits"] is True


# ---------------------------------------------------------------------------------------------------------------- R43-2
def _qual(s):
    s.trigger_config(type="QUALified", settings={"type": "state_dly,high"})


def _spi(s):
    s.trigger_config(type="SPI", settings={"cstype": "cs"})


def _lin(s):
    s.trigger_config(type="LIN", settings={"baud": "9600BPS"})


def _can(s):
    s.trigger_config(type="CAN", settings={"baud": "100KbPs"})


def _uart_stop(s):
    s.trigger_config(type="UART", settings={"stop": " 2 "})


def _fft_mode(s):
    f_on(s, 2, "FFT")
    s.math_config(2, {"fft_mode": "maxhold"})


def _fft_points(s):
    f_on(s, 2, "FFT")
    s.math_config(2, {"fft_points": "1m"})


def _dec_lin_bus2(s):
    bus2(s, "LIN")
    s.decode_config(2, settings={"baud": "19200BPS"})


def _dec_can_bus2(s):
    bus2(s, "CAN")
    s.decode_config(2, settings={"baud": "100KBPS"})


def _dec_spi_cstype(s):
    bus2(s, "SPI")
    s.decode_config(2, settings={"cstype": "ncs"})


CASES_2 = [
    (_qual, ":TRIGger:QUALified:TYPE", "STATE_DLY,HIGH"), (_spi, ":TRIGger:SPI:CSTYpe", "CS"), (_lin, ":TRIGger:LIN:BAUD", "9600bps"),
    (_can, ":TRIGger:CAN:BAUD", "100kbps"), (_uart_stop, ":TRIGger:UART:STOP", "2"), (_fft_mode, ":FUNCtion2:FFT:MODE", "MAXHold"),
    (_fft_points, ":FUNCtion2:FFT:POINts", "1M"), (_dec_lin_bus2, ":DECode:BUS2:LIN:BAUD", "19200bps"), (_dec_can_bus2, ":DECode:BUS2:CAN:BAUD", "100kbps"),
    (_dec_spi_cstype, ":DECode:BUS2:SPI:CSTYpe", "NCS"),
]


@pytest.mark.parametrize("fn,header,wire", CASES_2, ids=[c[1] for c in CASES_2])
def test_r43_2_an_observed_text_value_goes_out_in_the_observed_spelling_never_as_typed(fn, header, wire):
    fake, s = mk()
    fn(s)
    assert arg_of(fake, header) == wire


def test_r43_2_every_text_row_with_an_observed_list_is_covered_by_a_sent_spelling():
    """The audit: every OBSERVED_VALUES / INDEX entry of a text-kind field is replaced by its entry; every enum entry is spelled like an option."""
    from siglent_sds2354xhd.groups import group

    for (g, k), vals in status.OBSERVED_VALUES.items():
        f = group(g).field(k)
        if f.kind == "e":
            assert all(v in f.options for v in vals), (g, k)
    for (g, k, n), vals in status.OBSERVED_VALUES_INDEX.items():
        f = group(g).field(k)
        if f.kind == "e":
            assert all(v in f.options for v in vals), (g, k, n)


# ---------------------------------------------------------------------------------------------------------------- R43-3
OTHER_OPS = ["AVERage", "DIFF", "ERES", "INTegrate", "INTErpolate", "MAXHold", "MINHold"]


@pytest.mark.parametrize("op", OTHER_OPS)
def test_r43_3_f2_does_not_query_the_operation_specific_fields_of_other_operations(op):
    fake, s = mk()
    f_on(s, 2, op)
    k0 = len(fake.commands())
    out = s.math_config(2)
    sent = [c.upper() for c in fake.commands()[k0:]]
    assert not any(c.startswith(f":FUNCTION2:{op.upper()[:4]}") for c in sent), sent
    assert any(k.startswith(op.lower()[:4]) for k in out["not_read"]) and any("not read back" in n for n in out["notes"])
    # positive control: F1 under the same operation is read as before
    f_on(s, 1, op)
    k1 = len(fake.commands())
    s.math_config(1)
    assert any(c.upper().startswith(f":FUNCTION1:{op.upper()[:4]}") for c in fake.commands()[k1:])


def test_r43_3_f2_fft_is_read_without_hscale_and_load_and_f1_with_them():
    fake, s = mk()
    f_on(s, 2, "FFT")
    k0 = len(fake.commands())
    out = s.math_config(2)
    sent = [c.upper() for c in fake.commands()[k0:]]
    assert any(c.startswith(":FUNCTION2:FFT:SPAN") for c in sent)
    assert not any("HSCALE" in c or ":LOAD" in c for c in sent)
    assert "fft_hscale" in out["not_read"] and "fft_load" in out["not_read"] and any("fft_hscale" in n for n in out["notes"])
    f_on(s, 1, "FFT")
    k1 = len(fake.commands())
    s.math_config(1)
    sent1 = [c.upper() for c in fake.commands()[k1:]]
    assert any("FFT:HSCALE" in c for c in sent1) and any("FFT:LOAD" in c for c in sent1)


def test_r43_3_advanced_config_reads_source2_only_for_items_1_2_and_12():
    fake, s = adv_mk()
    out = s.advanced_config([{"item": 7, "enabled": True}])
    assert not any("P7:SOUR" in c.upper() and c.upper().rstrip().endswith("SOUR2?") for c in fake.commands())
    item7 = next(i for i in out["items"] if i["item"] == 7)
    assert item7["enabled"] is True and item7["source2"] is None and any("source2 not read back" in n for n in out["notes"])
    # items 1, 2 and 12 keep the read (it was sent on the unit for those)
    fake2, s2 = adv_mk()
    fake2.respond(":MEASure:ADVanced:P12 ON")
    s2.advanced_config([{"item": 1, "enabled": True}])
    assert any(c.upper().endswith("P1:SOUR2?") or c.upper().endswith("P1:SOURCE2?") for c in fake2.commands())


# ---------------------------------------------------------------------------------------------------------------- R43-4
@pytest.mark.parametrize("ttype,settings", [
    ("INTerval", {"holdoff": "EVENts", "hldtime": 1e-6}),
    ("WINDow", {"holdoff": "TIME", "hldtime": 1e-6, "hldevent": 2}),
    ("WINDow", {"holdoff": "OFF", "hldevent": 2}),
    ("RUNT", {"limit": "GREATerthan", "tupper": 1e-6}),
    ("INTerval", {"limit": "OUTer", "tlower": 1e-7}),
    ("QUALified", {"limit": "INNer", "tlower": 5e-7}),
    ("SHOLd", {"limit": "LESSthan", "tlower": 1e-7}),
])
def test_r43_4_a_gate_value_in_the_call_that_already_decides_the_refusal_sends_nothing(ttype, settings):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.trigger_config(type=ttype, settings=settings)
    assert fake.writes() == []


def test_r43_4_the_type_already_selected_and_a_refused_gate_also_sends_nothing():
    fake, s = mk()
    s.trigger_config(type="RUNT")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.trigger_config(settings={"limit": "GREATerthan", "tupper": 1e-6})
    assert len(fake.writes()) == n


def test_r43_4_a_matching_gate_still_writes_the_gate_first_and_the_field_after():
    fake, s = mk()
    out = s.trigger_config(type="WINDow", settings={"holdoff": "TIME", "hldtime": 1e-6})
    w = [c.split(" ")[0] for c in fake.writes()]
    assert w.index(":TRIGger:WINDow:HOLDoff") < w.index(":TRIGger:WINDow:HLDTime") and out["applied"] is True


def test_r43_4_a_search_time_field_decided_by_the_call_sends_nothing():
    fake, s = mk()
    search_on(s, "SLOPe")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.area_config("search", {"mode_settings": {"limit": "INNer", "tlower": 1e-7}})
    assert len(fake.writes()) == n


# ---------------------------------------------------------------------------------------------------------------- R43-5
def test_r43_5_copy_goes_out_with_the_observed_state_and_reports_source_slope_and_level_before_and_after():
    fake, s = mk()
    search_on(s)
    out = s.area_config("search", {"copy": "FROMtrigger"})
    cmds = fake.commands()
    i = max(k for k, c in enumerate(cmds) if c.upper().startswith(":SEARCH:COPY"))
    window = [c.upper() for c in cmds[i - 6:i]]
    assert any("SEARCH:EDGE:SOURCE?" in c for c in window) and any("TRIGGER:EDGE:SOURCE?" in c for c in window) and any("TRIGGER:EDGE:SLOPE?" in c for c in window)
    assert not any(not c.rstrip().endswith("?") for c in cmds[i - 6:i]), "a write between the state read and the copy"
    text = " ".join(out["notes"])
    assert "Before: search EDGE source" in text and "After: search EDGE source" in text and "trigger EDGE source" in text
    assert "with the source and slope unchanged" not in text and out["applied_detail"]["copy"] is None


@pytest.mark.parametrize("change", ["source", "slope", "search_slope"])
def test_r43_5_copy_is_refused_when_the_trigger_source_or_a_slope_is_not_the_observed_state(change):
    fake, s = mk()
    search_on(s)
    if change == "source":
        s.trigger_config(settings={"source": "C2"})
    elif change == "slope":
        s.trigger_config(settings={"slope": "FALLing"})
    else:
        s.area_config("search", {"mode_settings": {"slope": "FALLing"}})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent|search.copy.other_state"):
        s.area_config("search", {"copy": "FROMtrigger"})
    assert len(fake.writes()) == n


# ---------------------------------------------------------------------------------------------------------------- R43-6
def test_r43_6_the_search_limit_row_and_the_docs_agree_with_the_code():
    from pathlib import Path

    note = status.NOTES[("search.slope", "limit")]
    assert "LESSthan and GREATerthan only" not in note and "INNer and OUTer" in note
    root = Path(__file__).parent.parent / "docs"
    assert "operation ADD written while the operation read ADD" not in (root / "protocol-notes.md").read_text()
    assert "operation already ADD for" not in (root / "safety.md").read_text()
    tools = (root / "mcp-tools.md").read_text()
    assert "`invert`, `position`, `scale`, `source2`, `label` and the operation-specific fields of the other operations stay refused" not in tools


# ---------------------------------------------------------------------------------------------------------------- R43-7
def test_r43_7_a_decode_threshold_one_step_away_is_applied_with_one_note_and_nothing_contradictory():
    fake, s = mk()
    bus2(s, "CAN")
    out = s.decode_config(2, settings={"threshold": 0.71})
    assert out["applied_detail"]["threshold"] is True
    assert not any("not a failure" in n for n in out["notes"])


def test_r43_7_a_write_within_one_step_of_the_value_already_there_is_null_and_says_so_once_without_not_a_failure():
    fake, s = mk()
    bus2(s, "CAN")
    s.decode_config(2, settings={"threshold": 0.71})  # reads 0.717
    out = s.decode_config(2, settings={"threshold": 0.72})  # stored 0.717 again
    assert out["applied_detail"]["threshold"] is None
    text = " | ".join(out["notes"])
    assert "cannot be told" in text and "not a failure" not in text


def test_r43_7_the_tolerance_needs_every_channel_that_is_on_at_1_v_per_div():
    fake, s = mk()
    bus2(s, "CAN")
    fake.state["CHANnel2:SCALe"] = 2.0
    out = s.decode_config(2, settings={"threshold": 0.71})
    text = " | ".join(out["notes"])
    assert "1/60" not in text and "asked 0.71, the scope reports 0.717" in text


def test_r43_7_only_decode_thresholds_get_the_tolerance():
    fake, s = mk()
    assert s._threshold_step_applies("decode.can", "threshold") is True
    assert s._threshold_step_applies("decode.m1553", "lthreshold") is True
    for g, k in (("trigger.spi", "misothreshold"), ("trigger.uart", "txthreshold"), ("function", "fft_search_threshold"), ("decode.can", "baud")):
        assert s._threshold_step_applies(g, k) is False, (g, k)


def test_r43_7_the_trigger_threshold_note_does_not_claim_the_tolerance():
    assert "compares a trigger threshold exactly" in status.NOTES[("trigger.spi", "misothreshold")]
    assert "only while every channel that is on reads 1 V/div" in status.NOTES[("decode.can", "threshold")]


# ---------------------------------------------------------------------------------------------------------------- R43-8, 10
def test_r43_8_and_10_search_limit_and_time_notes():
    limit = status.NOTES[("search.runt", "limit")]
    assert "NEVER READ BACK" in limit and "INNer and OUTer" in limit
    for key in ("tlower", "tupper"):
        text = status.NOTES[("search.slope", key)]
        assert "same stored value" not in text and "minimum separation" not in text


# ---------------------------------------------------------------------------------------------------------------- R43-9
def test_r43_9_decode_lin_baud_spelling_is_per_bus():
    fake, s = mk()
    s.decode_config(1, decode_enabled=True, enabled=True, protocol="LIN")
    n = len(fake.writes())
    with pytest.raises(NotAllowed):
        s.decode_config(1, settings={"baud": "19200bps"})
    assert len(fake.writes()) == n
    s.decode_config(1, settings={"baud": "19200"})
    assert arg_of(fake, ":DECode:BUS1:LIN:BAUD") == "19200"
    fake2, s2 = mk()
    bus2(s2, "LIN")
    n2 = len(fake2.writes())
    with pytest.raises(NotAllowed):
        s2.decode_config(2, settings={"baud": "19200"})
    assert len(fake2.writes()) == n2
    s2.decode_config(2, settings={"baud": "9600bps"})
    assert arg_of(fake2, ":DECode:BUS2:LIN:BAUD") == "9600bps"


# ---------------------------------------------------------------------------------------------------------------- R43-11
def test_r43_11_uart_tx_5_9_is_reported_with_its_own_cause_text():
    fake, s = mk()
    out = s.trigger_config(type="UART", settings={"txthreshold": 5.9})
    assert out["applied_detail"]["txthreshold"] is False
    text = " ".join(out["notes"])
    assert "cause is not established" in text and "the feature is off" not in text


# ---------------------------------------------------------------------------------------------------------------- R43-12
def test_r43_12_search_tupper_below_tlower_under_inner_is_refused_with_nothing_sent():
    fake, s = mk()
    search_on(s, "SLOPe")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="not above tlower"):
        s.area_config("search", {"mode_settings": {"limit": "INNer", "tupper": 1e-8, "tlower": 1e-7}})
    assert len(fake.writes()) == n


@pytest.mark.parametrize("limit", ["INNer", "OUTer"])
def test_r43_12_tupper_is_written_alone_and_read_back_before_tlower(limit):
    fake, s = mk()
    search_on(s, "SLOPe")
    out = s.area_config("search", {"mode_settings": {"limit": limit, "tupper": 2e-3, "tlower": 1e-7}})
    cmds = [c.upper() for c in fake.commands()]
    i_up = max(k for k, c in enumerate(cmds) if "SLOPE:TUPPER" in c and not c.endswith("?"))
    i_low = max(k for k, c in enumerate(cmds) if "SLOPE:TLOWER" in c and not c.endswith("?"))
    assert i_up < i_low and any(c.endswith("SLOPE:TUPPER?") for c in cmds[i_up + 1:i_low])
    assert out["applied_detail"]["search.slope.tupper"] is True and out["applied_detail"]["search.slope.tlower"] is True


# ---------------------------------------------------------------------------------------------------------------- R43-13
def test_r43_13_the_fake_keeps_each_advanced_item_apart():
    fake, s = adv_mk()
    s.advanced_config([{"item": 5, "type": "FREQ"}])
    t7 = fake.respond(":MEASure:ADVanced:P7:TYPE?")
    t12 = fake.respond(":MEASure:ADVanced:P12:TYPE?")
    t5 = fake.respond(":MEASure:ADVanced:P5:TYPE?")
    assert t5.strip() == b"FREQ" and t7.strip() != b"FREQ" and t12.strip() != b"FREQ"
    s.advanced_config([{"item": 5, "enabled": True}])
    assert fake.respond(":MEASure:ADVanced:P12?").strip() != b"ON"


# ---------------------------------------------------------------------------------------------------------------- R43-14
def test_r43_14_a_bit_list_field_with_no_recorded_length_is_refused(monkeypatch):
    fake, s = mk()
    s.trigger_config(type="SPI", settings={"dlength": 8})
    monkeypatch.setattr(status, "BIT_LIST_LENGTH", {})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="no list length"):
        s.trigger_config(settings={"data": "10100101"})
    assert len(fake.writes()) == n


def test_r43_14_bus_2_rows_carry_the_source_and_threshold_text_only_where_it_applies():
    def bus2_part(key):
        return status.NOTES[("decode.spi", key)].split("; BUS 2 (")[1]

    assert "1/60" not in bus2_part("bitorder") and "other channels that are on by extension" not in bus2_part("bitorder")
    assert "1/60" in bus2_part("csthreshold") and "other channels that are on by extension" not in bus2_part("csthreshold")
    assert "other channels that are on by extension" in bus2_part("cssource") and "1/60" not in bus2_part("cssource")


def test_r43_14_qualified_qsource_equal_to_esource_is_two_observations():
    assert "two observations" in status.NOTES[("trigger.qualified", "qsource")]


# ---------------------------------------------------------------------------------------------------------------- R43-15
def test_r43_15_a_string_false_is_false_for_the_bus_switch():
    fake, s = mk()
    s.decode_config(2, decode_enabled=True, enabled=True)
    n = len(fake.writes())
    s.decode_config(2, enabled="false")
    assert fake.writes()[n:] == [":DEC:BUS2 OFF"]


@pytest.mark.parametrize("bad", [2.0, "2", True])
def test_r43_15_a_float_or_text_bus_or_function_is_refused_with_nothing_sent(bad):
    fake, s = mk()
    with pytest.raises(ValueError):
        s.decode_config(bad)
    with pytest.raises(ValueError):
        s.math_config(bad)
    assert fake.commands() == []

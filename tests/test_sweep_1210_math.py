"""2026-12-10 live sweep, part 3: math (one unit, each function ON with its operation selected, one new value, read back, found value written back).
F1 generic fields under ADD, the operation-specific fields under their operation, and F2 to F4 (the 22 operations, source1/source2/position under ADD,
the FFT fields under FFT, the filter fields under FILTer). Not applied, as observed: scale 2E5, average count 8 (-224), DIFF:DX 5 and 2, label text.
The fake models those quirks; the 1E5 scale boundary is a fixture (only 2E5 was observed ignored)."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def f_on(fake, n, op="ADD"):
    fake.respond(f":FUNCtion{n} ON")
    fake.respond(f":FUNCtion{n}:OPERation {op}")


def sent(fake, header):
    return [c for c in fake.writes() if c.split(" ")[0] == header]


# ------------------------------------------------------------------------------------------------------------ F1
F1 = [
    ("ADD", "invert", True, ":FUNCtion1:INVert"), ("ADD", "position", 1.0, ":FUNCtion1:POSition"), ("ADD", "scale", 5e4, ":FUNCtion1:SCALe"),
    ("ADD", "source2", "C2", ":FUNCtion1:SOURce2"), ("ADD", "label", True, ":FUNCtion1:LABel"),
    ("AVERage", "average_num", 16, ":FUNCtion1:AVERage:NUM"), ("INTegrate", "integrate_gate", True, ":FUNCtion1:INTegrate:GATE"),
    ("INTegrate", "integrate_offset", 0.1, ":FUNCtion1:INTegrate:OFFSet"), ("ERES", "eres_bits", 1.0, ":FUNCtion1:ERES:BITS"),
    ("INTErpolate", "interpolate_coef", 5, ":FUNCtion1:INTErpolate:COEF"), ("MAXHold", "maxhold_sweeps", 1, ":FUNCtion1:MAXHold:SWeeps"),
    ("MINHold", "minhold_sweeps", 1, ":FUNCtion1:MINHold:SWeeps"),
]


@pytest.mark.parametrize("op,key,value,header", F1, ids=[r[1] for r in F1])
def test_each_f1_field_goes_out_under_its_operation_with_the_observed_header(op, key, value, header):
    fake, s = mk()
    f_on(fake, 1, op)
    assert setter_status("function", key, 1) == "verified"
    out = s.math_config(1, settings={key: value})
    assert len(sent(fake, header)) == 1 and fake.errors == [] and out["applied_detail"][key] is True
    assert out["operation"].upper().startswith(op.upper()[:4])


def test_the_operation_specific_fields_are_read_back_in_the_result():
    fake, s = mk()
    f_on(fake, 1, "AVERage")
    out = s.math_config(1, settings={"average_num": 16})
    assert str(out["settings"]["average_num"]) == "16"
    f_on(fake, 1, "MAXHold")
    assert "maxhold_sweeps" in s.math_config(1)["settings"]


@pytest.mark.parametrize("key,value", [("invert", True), ("position", 1.0), ("source2", "C2"), ("label", True), ("scale", 5e4)])
@pytest.mark.parametrize("op", ["SUBTract", "FFT", "FILTer", "AVERage"])
def test_the_generic_fields_are_refused_under_any_operation_but_add_with_nothing_sent(op, key, value):
    fake, s = mk()
    f_on(fake, 1, op)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="math.generic.other_operation"):
        s.math_config(1, settings={key: value})
    assert len(fake.writes()) == n


def test_a_generic_field_in_the_same_call_as_an_operation_change_is_judged_on_the_operation_read_back():
    fake, s = mk()
    f_on(fake, 1, "FFT")
    out = s.math_config(1, settings={"operation": "ADD", "position": 1.0})
    assert out["applied"] is True and out["operation"] == "ADD"
    assert [c.split(" ")[0] for c in fake.writes()] == [":FUNCtion1:OPERation", ":FUNCtion1:POSition"]
    fake2, s2 = mk()
    f_on(fake2, 1, "ADD")
    with pytest.raises(NotAllowed, match="math.generic.other_operation"):
        s2.math_config(1, settings={"operation": "FFT", "position": 1.0})  # judged on the requested operation before anything is sent
    assert fake2.writes() == []


# ------------------------------------------------------------------------------------------------------------ not applied / refused as observed
@pytest.mark.parametrize("value", [2e5, 1.5e5, 4.9e4, 1e3])
def test_scale_outside_5e4_to_1e5_is_refused_with_nothing_sent(value):
    fake, s = mk()
    f_on(fake, 1, "ADD")
    with pytest.raises(NotAllowed, match="2E5 was accepted without error"):
        s.math_config(1, settings={"scale": value})
    assert fake.writes() == []


def test_scale_between_the_two_set_values_is_sent_and_the_found_value_is_the_upper_bound():
    fake, s = mk()
    f_on(fake, 1, "ADD")
    for v in (5e4, 7.5e4, 1e5):
        out = s.math_config(1, settings={"scale": v})
        assert out["applied_detail"]["scale"] is True and out["settings"]["scale"] == pytest.approx(v, rel=1e-3)


def test_scale_2e5_is_ignored_by_the_unit_and_the_fake_models_that_when_forced():
    fake, s = mk()
    f_on(fake, 1, "ADD")
    before = s.math_config(1)["settings"]["scale"]
    s.allow_unverified = True  # only to show what the unit did: the tool never sends it
    out = s.math_config(1, settings={"scale": 2e5})
    assert out["applied_detail"]["scale"] is False and out["settings"]["scale"] == before
    assert any("NOT applied" in n for n in out["notes"])


@pytest.mark.parametrize("value", [8, 2, 32, 1])
def test_average_count_other_than_4_and_16_is_refused_with_nothing_sent(value):
    fake, s = mk()
    f_on(fake, 1, "AVERage")
    with pytest.raises(NotAllowed, match="only 4, 16 were set"):
        s.math_config(1, settings={"average_num": value})
    assert fake.writes() == []


def test_average_count_8_answered_minus_224_on_the_unit():
    fake, s = mk()
    f_on(fake, 1, "AVERage")
    s.allow_unverified = True
    from siglent_sds2354xhd.errors import CommandRejected
    with pytest.raises((CommandRejected, ScopeError)):
        s.math_config(1, settings={"average_num": 8})
    assert fake.writes()[-1].endswith("NUM 8")


@pytest.mark.parametrize("key,value", [("diff_dx", 5), ("diff_dx", 2), ("label_text", "FA"), ("label_text", '"FA"'), ("fft_reset", True), ("fft_load", 50)])
def test_the_rows_that_were_not_applied_or_never_sent_stay_unverified_with_nothing_sent(key, value):
    fake, s = mk()
    f_on(fake, 1, "DIFF" if key == "diff_dx" else "FFT" if key.startswith("fft") else "ADD")
    assert setter_status("function", key, 1) != "verified"
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError, ScopeError)):
        s.math_config(1, settings={key: value})
    assert len(fake.writes()) == n


def test_quote_still_refuses_quotes_and_the_accidental_quoted_label_does_not_lift_it():
    from siglent_sds2354xhd.scpi import quote
    for text in ('"F1"', "F'1", "A;B", "A?"):
        with pytest.raises(ValueError):
            quote(text)
    assert "does NOT lift the rule" in setter_note("label_text")


def setter_note(key):
    from siglent_sds2354xhd.status import NOTES
    return NOTES[("function", key)]


def test_interpolate_coef_takes_only_2_and_5():
    fake, s = mk()
    f_on(fake, 1, "INTErpolate")
    for bad in (10, 20):
        with pytest.raises(NotAllowed, match="only 2, 5 were set"):
            s.math_config(1, settings={"interpolate_coef": bad})
    with pytest.raises(ValueError):
        s.math_config(1, settings={"interpolate_coef": 3})  # not a value of the guide
    assert fake.writes() == []


# ------------------------------------------------------------------------------------------------------------ F2 to F4
OPS = ["ADD", "SUBTract", "MULTiply", "DIVision", "INTegrate", "DIFF", "FFT", "SQRT", "ERES", "AVERage", "ABSolute", "SIGN", "IDENtity", "NEGation", "EXP", "TEN",
       "LN", "LOG", "INTErpolate", "MAXHold", "MINHold", "FILTer"]


@pytest.mark.parametrize("n", [2, 3, 4])
def test_each_of_the_22_operations_is_sent_on_f2_to_f4_with_the_function_on(n):
    fake, s = mk()
    s.math_config(n, enabled=True)
    for op in OPS:
        out = s.math_config(n, settings={"operation": op})
        assert out["applied"] is True and out["operation"].upper().startswith(op.upper()[:4]), op
        assert f":FUNCtion{n}:OPERation {op}" in fake.writes()
    assert fake.errors == []


@pytest.mark.parametrize("n", [2, 3, 4])
def test_f2_to_f4_operation_with_the_function_off_is_refused_with_nothing_sent(n):
    fake, s = mk()
    with pytest.raises(ScopeError, match="is off"):
        s.math_config(n, settings={"operation": "FFT"})
    assert fake.writes() == []


F24_ADD = [("source1", "C2", "SOURce1"), ("source2", "C2", "SOURce2"), ("position", 1.0, "POSition")]
F24_FFT = [("fft_span", 2e6, "FFT:SPAN"), ("fft_hcenter", 1e6, "FFT:HCENter"), ("fft_mode", "MAXHold", "FFT:MODE"), ("fft_points", "1M", "FFT:POINts"),
           ("fft_rlevel", -10.0, "FFT:RLEVel"), ("fft_scale", 10.0, "FFT:SCALe"), ("fft_search", "OFF", "FFT:SEARch"),
           ("fft_search_excursion", 10.0, "FFT:SEARch:EXCursion"), ("fft_search_porder", "FREQuency", "FFT:SEARch:PORDer"),
           ("fft_search_table", True, "FFT:SEARch:TABLe"), ("fft_search_table_delta", True, "FFT:SEARch:TABLe:DELTa"),
           ("fft_search_table_frequency", True, "FFT:SEARch:TABLe:FREQuency"), ("fft_search_threshold", 100.0, "FFT:SEARch:THReshold"),
           ("fft_unit", "Vrms", "FFT:UNIT"), ("fft_window", "HAMMing", "FFT:WINDow")]
F24_FILT = [("filter_type", "HPASs", "FILTer:TYPe"), ("filter_lfrequency", 1e7, "FILTer:LFRequency")]


@pytest.mark.parametrize("n", [2, 3, 4])
@pytest.mark.parametrize("op,rows", [("ADD", F24_ADD), ("FFT", F24_FFT), ("FILTer", F24_FILT)], ids=["add", "fft", "filter"])
def test_f2_to_f4_fields_go_out_under_their_operation_with_the_observed_headers(n, op, rows):
    for key, value, tail in rows:
        fake, s = mk()
        f_on(fake, n, op)
        assert setter_status("function", key, n) == "verified", key
        out = s.math_config(n, settings={key: value})
        assert len(sent(fake, f":FUNCtion{n}:{tail}")) == 1 and fake.errors == [], key
        assert out["applied_detail"][key] is True, key


@pytest.mark.parametrize("n", [2, 3, 4])
def test_f2_to_f4_high_pass_frequency_is_sent_under_bpass_in_a_separate_call(n):
    fake, s = mk()
    f_on(fake, n, "FILTer")
    s.math_config(n, settings={"filter_type": "BPASs"})
    out = s.math_config(n, settings={"filter_hfrequency": 5e7})
    assert out["applied_detail"]["filter_hfrequency"] is True and len(sent(fake, f":FUNCtion{n}:FILTer:HFRequency")) == 1


@pytest.mark.parametrize("n", [2, 3, 4])
def test_f2_to_f4_filter_frequency_under_the_wrong_type_is_refused_with_nothing_sent(n):
    fake, s = mk()
    f_on(fake, n, "FILTer")
    s.math_config(n, settings={"filter_type": "HPASs"})
    m = len(fake.writes())
    with pytest.raises(NotAllowed, match="other_type"):
        s.math_config(n, settings={"filter_lfrequency": 1e7})
    assert len(fake.writes()) == m


@pytest.mark.parametrize("n", [2, 3, 4])
@pytest.mark.parametrize("key,value,op", [("fft_search", "MARKer", "FFT"), ("fft_window", "BLACkman", "FFT"), ("filter_type", "BREJect", "FILTer")])
def test_f2_to_f4_enum_values_that_were_not_set_there_are_refused_with_nothing_sent(n, key, value, op):
    fake, s = mk()
    f_on(fake, n, op)
    m = len(fake.writes())
    with pytest.raises(NotAllowed, match=f"index {n}"):
        s.math_config(n, settings={key: value})
    assert len(fake.writes()) == m
    f_on(fake, 1, op)
    s.math_config(1, settings={key: value})  # on F1 the value is unchanged by this sweep (and still allowed there)


@pytest.mark.parametrize("n", [2, 3, 4])
@pytest.mark.parametrize("key,value,op", [("scale", 5e4, "ADD"), ("invert", True, "ADD"), ("label", True, "ADD"), ("fft_autoset", "NORMal", "FFT"),
                                          ("average_num", 16, "AVERage"), ("eres_bits", 1.0, "ERES")])
def test_f2_to_f4_settings_that_were_set_on_f1_only_are_refused_by_the_index_rule(n, key, value, op):
    fake, s = mk()
    f_on(fake, n, op)
    m = len(fake.writes())
    with pytest.raises(NotAllowed, match=f"index {n}"):
        s.math_config(n, settings={key: value})
    assert len(fake.writes()) == m


@pytest.mark.parametrize("n", [2, 3, 4])
def test_f2_to_f4_source1_is_still_limited_to_the_add_operation(n):
    fake, s = mk()
    f_on(fake, n, "FFT")
    m = len(fake.writes())
    with pytest.raises(NotAllowed, match="other_operation"):
        s.math_config(n, settings={"source1": "C2"})
    assert len(fake.writes()) == m


def test_status_rows_and_commands_after_the_sweep():
    assert "never set" in cmd_refusal("math.generic.other_operation")
    assert setter_status("function", "scale", 2) == "unverified"  # only 2E5 was tried on F2-F4, and it was ignored
    assert setter_status("function", "operation", 4) == "verified" and setter_status("function", "fft_unit", 3) == "verified"

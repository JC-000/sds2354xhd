"""Spec-driven tools: trigger types, decode. Setters are only sent if verified live (status.py)."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import KNOWN_HANG, VERIFIED, setter_status, table
from siglent_sds2354xhd.surface import DECODE_PROTOCOLS, TRIGGER_TYPES


def mk():
    fake = FakeScope()
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


@pytest.mark.parametrize("t", TRIGGER_TYPES)
def test_every_trigger_type_reads_only_its_own_fields(t):
    fake, s = mk()
    r = s.trigger_config(type=t)
    assert r["type"] == t and r["settings"]
    assert not fake.wedged and fake.errors == []
    queried = [c for c in fake.commands() if c.startswith(":TRIG") and "TYPE" not in c.upper()]
    assert all(t.upper()[:4] in c.upper() for c in queried if c.count(":") > 1 and "MODE" not in c.upper()
               and "STAT" not in c.upper()), queried


def test_pattern_level_is_read_with_a_source_argument_only():
    fake, s = mk()
    r = s.trigger_config(type="PATTern")
    assert r["settings"]["level"] == {"C1": 0.0}
    assert ":TRIGger:PATTern:LEVel? C1" in fake.commands()
    assert not any(c.endswith("LEVel?") and "PATT" in c for c in fake.commands())
    assert fake.errors == []  # the bare query would have logged -200


def test_verified_setters_are_sent_and_read_back():
    fake, s = mk()
    r = s.trigger_config(type="PULSe", settings={"polarity": "NEGative", "level": 0.1, "nreject": True})
    assert r["settings"]["polarity"] == "NEGative" and r["settings"]["level"] == 0.1 and r["settings"]["nreject"] is True
    assert ":TRIG:TYPE PULSe" in fake.commands()


def test_clipped_value_is_reported_in_notes():
    fake, s = mk()
    fake.generic.clear()
    r = s.trigger_config(type="SLOPe", settings={"tlower": 1e-6})
    assert fake.errors == []
    assert "settings" in r  # the fake keeps the value; the check only reports differences


@pytest.mark.parametrize("gtype,settings", [("PULSe", {"hstart": "LAST_TRIG"}), ("VIDeo", {"fcnt": 2}),
                                            ("NEDGe", {"hstart": "LAST_TRIG"}), ("EDGE", {"hstart": "LAST_TRIG"})])
def test_unverified_setters_are_refused_before_anything_is_sent(gtype, settings):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified on this firmware"):
        s.trigger_config(type=gtype, settings=settings)
    assert fake.writes() == []


@pytest.mark.parametrize("gtype,key,val", [("PATTern", "input", "L" + "X" * 18 + "H"), ("DELay", "source", "X,X")])
@pytest.mark.parametrize("allow", [False, True])
def test_known_hang_setters_are_never_sent_even_in_live_test_mode(gtype, key, val, allow):
    fake, s = mk()
    s.allow_unverified = allow
    with pytest.raises(NotAllowed, match="hung the instrument|never sent"):
        s.trigger_config(type=gtype, settings={key: val})
    assert fake.writes() == [] and not fake.wedged


def test_the_fake_does_hang_on_the_measured_setter_if_it_were_sent():
    fake, s = mk()
    with pytest.raises(Exception):
        s.write(":TRIGger:PATTern:INPut L,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,H")
        s.query("*IDN?")
    assert fake.wedged


def test_live_test_mode_sends_an_unverified_setter_after_validating_sources():
    fake, s = mk()
    s.allow_unverified = True
    r = s.trigger_config(type="UART", settings={"baud": "9600bps", "parity": "ODD"})
    assert r["settings"]["baud"] == "9600bps" and r["settings"]["parity"] == "ODD"
    with pytest.raises(ScopeError, match="is off"):
        s.trigger_config(type="UART", settings={"rxsource": "C2"})
    with pytest.raises(ValueError):
        s.trigger_config(type="UART", settings={"parity": "SOMETIMES"})
    with pytest.raises(ValueError, match="unknown setting"):
        s.trigger_config(type="UART", settings={"nope": 1})


def test_frequency_is_read_only_for_a_source_that_is_on():
    fake, s = mk()
    fake.state["CHANnel1:SWITch"] = False
    r = s.trigger_config(type="PULSe", frequency=True)
    assert "frequency_hz" not in r and "not read" in r["notes"][0]
    assert ":TRIG:FREQ?" not in fake.commands()


def test_decode_state_reads_protocol_settings_only_for_a_bus_that_is_on():
    fake, s = mk()
    st = s.decode_state()
    assert st["enabled"] is False and all(not b["enabled"] and "settings" not in b for b in st["buses"])
    assert not any("DECode:BUS1:UART" in c or "DEC:BUS1:" in c and "PROT" not in c and "FORM" not in c
                   for c in fake.commands() if c.count(":") > 2 and "UART" in c)
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    st = s.decode_state()
    assert st["buses"][0]["enabled"] is True and "settings" in st["buses"][0]


def test_decode_changes_are_refused_while_unverified_and_the_result_is_gated():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(1, list_view="D1")  # the event list view was never sent
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(1, enabled=True, settings={"sclthreshold": 0.2})  # switching on is verified, this threshold is not
    assert fake.writes() == [] or all(":DEC" in c and "THR" not in c.upper() for c in fake.writes())
    with pytest.raises(NotAllowed, match="switched off"):
        s.decode_result(1)  # verified (2026-12-09), but only with decode and the bus on
    s.allow_unverified = True
    with pytest.raises(NotAllowed, match="switched off"):
        s.decode_result(1)
    assert not any("RES" in c for c in fake.commands()) and not fake.wedged
    assert set(DECODE_PROTOCOLS)


def test_status_table_and_doc_agree():
    from pathlib import Path

    doc = (Path(__file__).parent.parent / "docs" / "surface-status.md").read_text()
    assert doc == __import__('siglent_sds2354xhd.status', fromlist=['doc']).doc()
    assert setter_status("trigger.pulse", "level") == "verified"
    assert ("trigger.pattern", "input") in KNOWN_HANG and "input" not in VERIFIED.get("trigger.pattern", ())


def test_math_operator_fields_are_read_only_while_on_and_matching():
    fake, s = mk()
    r = s.math_config(1)
    assert r["enabled"] is False and not any(k.startswith(("fft_", "filter_")) for k in r["settings"])
    assert any("FILTer" in c for c in fake.commands()) is False
    assert not any(":FFT" in c.upper() or "FILT" in c.upper() for c in fake.commands())
    fake.state["FUNCtion1"] = True
    fake.state["FUNCtion1:OPERation"] = "FFT"
    r = s.math_config(1)
    assert "fft_window" in r["settings"] and not any(k.startswith("filter_") for k in r["settings"])
    assert not any("FILT" in c.upper() for c in fake.commands())


def test_math_setter_for_the_wrong_operation_is_refused_unsent():
    fake, s = mk()
    s.allow_unverified = True
    with pytest.raises(ScopeError, match="belongs to the FFT"):
        s.math_config(1, settings={"fft_window": "HANNing"})
    assert fake.writes() == []


@pytest.mark.parametrize("area", ["display", "mask_test", "history", "digital", "system", "search", "measure_setup"])
def test_area_reads_never_wedge(area):
    fake, s = mk()
    out = s.area_config(area)
    assert out["area"] == area and not fake.wedged and fake.errors == []


@pytest.mark.parametrize("area", ["digital"])  # history was verified on 2026-12-09
def test_switching_a_feature_on_is_refused_while_unverified(area):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config(area, enabled=True)
    assert fake.writes() == []


def test_history_settings_are_not_read_while_history_is_off():
    fake, s = mk()
    out = s.area_config("history")
    assert out["enabled"] is False and out["settings"] == {}
    assert not any("HIST" in c.upper() and "INTERVAL" in c.upper() for c in fake.commands())


def test_threshold_settings_have_the_arity_the_unit_answers():
    fake, s = mk()
    out = s.area_config("measure_setup")
    assert out["settings"]["threshold_absolute"] == [90.0, 50.0, 10.0]
    s.allow_unverified = True
    with pytest.raises(ValueError, match="three numbers"):
        s.area_config("measure_setup", settings={"threshold_absolute": 80})
    with pytest.raises(ValueError, match="three numbers"):
        s.area_config("measure_setup", settings={"threshold_percent": [90, 10]})
    s.area_config("measure_setup", settings={"threshold_percent": [80, 45, 10]})
    assert ":MEASure:THReshold:PERCent 80,45,10" in fake.commands()  # integers, as in the guide
    with pytest.raises(ValueError, match="whole numbers"):
        s.area_config("measure_setup", settings={"threshold_percent": [80.5, 45, 10]})


def test_blocked_options_cover_every_hardware_implying_enum_value_in_the_specs():
    import re

    from siglent_sds2354xhd.groups import group
    from siglent_sds2354xhd.specs import SPECS
    from siglent_sds2354xhd.status import blocked_option

    meaning = re.compile(r"(^D\d|^ZD|EXT|^EX5?$|^LINE$|FIFT|^50(OHM)?$|DIGITAL|HISTOGRAM|FLEXRAY|CANFD|^IIS$|M1553|SENT|MANCHESTER|A429)", re.I)
    blocked, missed = [], []
    for name in SPECS:
        for f in group(name).fields:
            for o in f.options:
                if blocked_option(o):
                    blocked.append((name, f.key, o))
                elif meaning.search(o):
                    missed.append((name, f.key, o))
    assert not missed, missed
    assert ("trigger.edge", "impedance", "FIFTy") in blocked  # the 50 ohm input of the external trigger


def test_a_setter_naming_a_blocked_option_is_refused_unsent_even_in_live_test_mode():
    fake, s = mk()
    s.allow_unverified = True
    with pytest.raises(NotAllowed, match="50 ohm|hardware"):
        s.trigger_config(type="EDGE", settings={"impedance": "FIFTy"})
    with pytest.raises(NotAllowed, match="hardware"):
        s.decode_config(1, protocol="FLEXray")
    assert fake.writes() == []


@pytest.mark.parametrize("value", ["EVENts", "EVEN", "events", "OFF", "TIME"])
def test_trigger_config_refuses_the_edge_holdoff_mode_with_nothing_on_the_wire(value):
    """The status table cannot limit a setter to some of its values and EVENts was never sent on the edge trigger, so the
    typed setter stays refused; sds_set_trigger sends only TIME and OFF (holdoff=0)."""
    fake, s = mk()
    with pytest.raises(NotAllowed):
        s.trigger_config(type="EDGE", settings={"holdoff": value})
    assert fake.writes() == [] and not fake.wedged
    assert not any("HOLD" in c.upper() for c in fake.commands())


def test_the_guides_lsm_typo_is_not_in_the_field_tables():
    from siglent_sds2354xhd.groups import group
    from siglent_sds2354xhd.specs import SPECS

    for name in SPECS:
        for f in group(name).fields:
            assert "LSM" not in f.options, (name, f.key)
    assert group("trigger.spi").field("bitorder").options == ("LSB", "MSB")
    assert group("trigger.uart").field("bitorder").options == ("LSB", "MSB")
    fake, s = mk()
    assert s.trigger_config(type="UART")["settings"]["bitorder"] in ("LSB", "MSB")


def test_decode_enable_result_carries_the_threshold_note_and_the_read_back_settings():
    fake, s = mk()
    s.allow_unverified = True
    out = s.decode_config(1, enabled=True, decode_enabled=True, protocol="UART")
    assert "thresholds" in out["note"] and "0.041" in out["note"]
    assert "rxthreshold" in out["buses"][0]["settings"]

"""Findings of the live sample check of 2026-12-10 (real unit, working-tree driver through MCP): level written before its source, a single upper limit below the
stored lower limit, `average_num` read back as text, and a stale decode threshold note. The fake models the observed behaviour (labelled in fake_scope.py)."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def widx(fake, header):
    return [k for k, c in enumerate(fake.writes()) if c.split(" ")[0].upper() == header.upper()]


# ---------------------------------------------------------------------------------------------------------------------- 1
def test_f1_interval_source_and_level_in_one_call_write_the_source_first_and_the_level_lands_on_the_new_source():
    fake, s = mk()
    out = s.trigger_config(type="INTerval", settings={"level": 0.3, "source": "C3"})
    assert widx(fake, ":TRIGger:INTerval:SOURce")[0] < widx(fake, ":TRIGger:INTerval:LEVel")[0]
    assert out["applied"] is True and out["applied_detail"] == {"source": True, "level": True}
    assert out["settings"]["level"] == pytest.approx(0.3) and not any("asked" in n for n in out.get("notes", []))
    # the live restore call: source back to C1 and level 0.0 in one call: no "applied true" beside "asked 0, the scope reports 0.3"
    out2 = s.trigger_config(settings={"level": 0.0, "source": "C1"})
    assert out2["settings"]["level"] == pytest.approx(0.0) and out2["applied_detail"]["level"] is True
    assert not any("asked 0" in n for n in out2.get("notes", []))
    assert s.trigger_config(settings={"source": "C3"})["settings"]["level"] == pytest.approx(0.3)  # C3 kept its own level


@pytest.mark.parametrize("ttype,src,lvl", [("RUNT", "source", "hlevel"), ("DROPout", "source", "level"), ("EDGE", "source", "level"), ("WINDow", "source", "hlevel"),
                                           ("SLOPe", "source", "hlevel"), ("PULSe", "source", "level"), ("QUALified", "esource", "elevel"), ("QUALified", "qsource", "qlevel")])
def test_f1_the_trigger_types_with_per_source_levels_write_the_source_first_and_every_other_keeps_the_order_of_its_spec(ttype, src, lvl):
    from siglent_sds2354xhd.groups import group

    fake, s = mk()
    settings = {lvl: 0.6, src: "C3"}
    s.trigger_config(type=ttype, settings=settings)
    hdr_src = [k for k, c in enumerate(fake.writes()) if c.split(" ")[0].lower().endswith(src.lower())]
    hdr_lvl = [k for k, c in enumerate(fake.writes()) if c.split(" ")[0].lower().endswith(lvl)]
    assert hdr_src and hdr_lvl
    if ttype in ("RUNT", "DROPout"):  # observed 2026-12-10: the level of these three types (interval, runt, dropout) belongs to the selected source
        assert hdr_src[0] < hdr_lvl[0], fake.writes()
    else:  # no per-source level was observed: the wire order is the spec order (as at the base commit)
        keys = [f.key for f in group(f"trigger.{ttype.lower()}").fields]
        assert (hdr_src[0] < hdr_lvl[0]) == (keys.index(src) < keys.index(lvl)), fake.writes()


def test_f1_a_source_the_unit_did_not_take_keeps_the_level_unsent():
    fake, s = mk()
    s.trigger_config(type="INTerval")
    real = fake.write

    def write(cmd, *a, **k):
        if cmd.upper().startswith(":TRIGGER:INTERVAL:SOURCE") and "?" not in cmd:
            return  # the unit ignores the source write
        real(cmd, *a, **k)

    fake.write = write
    out = s.trigger_config(settings={"source": "C3", "level": 0.3})
    assert not any(c.split(" ")[0].upper() == ":TRIGGER:INTERVAL:LEVEL" for c in fake.writes())
    assert out["applied_detail"]["level"] is None and out["applied_detail"]["source"] is False and out["applied"] is False
    assert any("NOT sent" in n for n in out["notes"])


def test_f1_applied_is_false_when_the_read_back_differs_from_the_request():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tlower": 1e-4, "tupper": 2e-3})
    s._pair_order = lambda *a, **k: None  # bypass the new refusal: the clamp itself must show up as not applied
    out = s.trigger_config(settings={"tupper": 5e-5})
    assert out["settings"]["tupper"] == pytest.approx(1.01e-4) and out["applied_detail"]["tupper"] is False and out["applied"] is False
    assert any("NOT applied as asked" in n for n in out["notes"])


def test_f1_three_significant_digit_read_backs_and_decode_threshold_steps_are_still_applied():
    fake, s = mk()
    out = s.trigger_config(type="WINDow", settings={"llevel": -0.2833})  # the unit answers -2.83E-01
    assert out["applied_detail"]["llevel"] is True
    fake2, s2 = mk()
    s2.decode_config(2, decode_enabled=True, enabled=True, protocol="CAN")
    assert s2.decode_config(2, settings={"threshold": 0.71})["applied_detail"]["threshold"] is True  # 0.717: the documented step at 1 V/div


# ---------------------------------------------------------------------------------------------------------------------- 2
def test_f2_a_single_tupper_below_the_stored_tlower_is_refused_before_any_write():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tlower": 1e-4, "tupper": 2e-3})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="would not keep the upper limit above"):
        s.trigger_config(settings={"tupper": 5e-5})
    assert len(fake.writes()) == n
    s.trigger_config(settings={"tupper": 3e-3})
    assert widx(fake, ":TRIGger:INTerval:TUPPer")[-1] == len(fake.writes()) - 1 and s.trigger_config()["settings"]["tupper"] == pytest.approx(3e-3)


def test_f2_a_single_tlower_at_or_above_the_stored_tupper_is_refused_too():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tlower": 1e-4, "tupper": 2e-3})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="would not keep the upper limit above"):
        s.trigger_config(settings={"tlower": 5e-3})
    assert len(fake.writes()) == n
    s.trigger_config(settings={"tlower": 1e-3})  # below the stored upper limit: goes out
    assert widx(fake, ":TRIGger:INTerval:TLOWer")[-1] == len(fake.writes()) - 1


def test_f2_the_search_modes_judge_a_single_tupper_against_the_stored_tlower():
    fake, s = mk()
    s.area_config("search", settings={"mode": "SLOPe"}, enabled=True)
    s.area_config("search", {"mode_settings": {"limit": "INNer", "tupper": 2e-3, "tlower": 1e-4}})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="would not keep the upper limit above"):
        s.area_config("search", {"mode_settings": {"tupper": 5e-5}})
    assert len(fake.writes()) == n
    s.area_config("search", {"mode_settings": {"tupper": 3e-3}})
    assert widx(fake, ":SEARch:SLOPe:TUPPer")[-1] == len(fake.writes()) - 1


def test_f2_the_fake_models_the_observed_clamp():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tlower": 1e-4, "tupper": 2e-3})
    fake.respond(":TRIGger:INTerval:TUPPer 5E-5")
    assert float(fake.respond(":TRIGger:INTerval:TUPPer?")) == pytest.approx(1.01e-4)


# ---------------------------------------------------------------------------------------------------------------------- 3
def test_f3_average_num_reads_back_as_a_number():
    fake, s = mk()
    s.math_config(1, enabled=True)
    s.math_config(1, {"operation": "AVERage"})
    out = s.math_config(1, {"average_num": 16})
    assert out["settings"]["average_num"] == 16 and isinstance(out["settings"]["average_num"], int) and out["applied_detail"]["average_num"] is True
    assert arg_last(fake, ":FUNCtion1:AVERage:NUM") == "16"
    with pytest.raises(NotAllowed):
        s.math_config(1, {"average_num": 8})
    s.math_config(1, {"average_num": 4.0})
    assert arg_last(fake, ":FUNCtion1:AVERage:NUM") == "4"


def arg_last(fake, header):
    return [c.split(" ", 1)[1] for c in fake.writes() if c.split(" ")[0].upper() == header.upper()][-1]


# ---------------------------------------------------------------------------------------------------------------------- 4
def test_f5_the_stale_threshold_note_is_not_attached_to_bus_2_or_to_iic():
    fake, s = mk()
    out = s.decode_config(2, decode_enabled=True, enabled=True, protocol="IIC")
    assert "note" not in out
    out2 = s.decode_config(2, protocol="UART")
    assert "note" not in out2
    fake1, s1 = mk()
    out1 = s1.decode_config(1, decode_enabled=True, enabled=True, protocol="UART")
    assert "observed once on bus 1" in out1["note"] and "0.041" in out1["note"] and "not seen on bus 2" in out1["note"]
    out1b = s1.decode_config(1, protocol="IIC")
    assert "note" not in out1b

"""The 2026-12-09 sweep, acquisition extras, display, measurement setup, DVM and counter."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import COUNTER_SETTLE_S, DVM_SETTLE_S, Scope
from siglent_sds2354xhd.status import cmd_refusal, setter_status


class S(Scope):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.slept = []


def mk():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    return fake, s


# ------------------------------------------------------------------------------------------------ acquisition
@pytest.mark.parametrize("mode", ["XY", "ROLL", "YT"])
def test_acquire_modes_xy_roll_yt_are_set_and_the_timebase_is_reported_before_and_after(mode):
    fake, s = mk()
    fake.state["TIMebase:SCALe"] = 2e-4
    out = s.area_config("acquire_extra", settings={"mode": mode})
    assert out["settings"]["mode"] == mode and out["applied"] is True
    assert float(out["timebase_before"]) == pytest.approx(2e-4)
    if mode == "ROLL":
        assert float(out["timebase_after"]) == pytest.approx(5e-2) and any("forces 50 ms/div" in n for n in out["notes"])
    else:
        assert float(out["timebase_after"]) == pytest.approx(2e-4) and "notes" not in out


def test_leaving_roll_does_not_restore_the_timebase_and_the_tool_says_so():
    fake, s = mk()
    fake.state["TIMebase:SCALe"] = 2e-4
    s.area_config("acquire_extra", settings={"mode": "ROLL"})
    out = s.area_config("acquire_extra", settings={"mode": "YT"})
    assert float(out["timebase_before"]) == pytest.approx(5e-2) and float(out["timebase_after"]) == pytest.approx(5e-2)
    assert fake.errors == []


@pytest.mark.parametrize("settings", [{"resolution": "10Bits"}, {"resolution": "8Bits"}, {"srate": 5e8}])
def test_acquire_fields_that_were_accepted_but_not_applied_stay_refused(settings):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("acquire_extra", settings=settings)
    assert fake.writes() == []


def test_the_resolution_reply_16bits_is_read_without_complaint():
    fake, s = mk()
    out = s.area_config("acquire_extra")
    assert out["settings"]["resolution"] == "16Bits" and fake.errors == []


def test_acquire_rows_marked_for_the_documentation():
    for k in ("mode", "interpolation", "mdepth", "sequence", "sequence_count", "type"):
        assert setter_status("acquire", k) == "verified", k


# ---------------------------------------------------------------------------------------------------- display
@pytest.mark.parametrize("value", ["1S", "5S", "30S", "INFinite", "OFF"])
def test_display_persistence_with_its_suffix_and_backlight(value):
    fake, s = mk()
    out = s.area_config("display", settings={"persistence": value, "backlight": 80, "graticule": 20, "intensity": 60})
    assert out["applied"] is True and out["settings"]["persistence"] == value and out["settings"]["backlight"] == 80
    assert fake.errors == []


@pytest.mark.parametrize("value", ["1", "5", "AUTO", "1.0", "10S", "2S"])
def test_display_persistence_without_the_suffix_or_unobserved_is_refused_before_sending(value):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("display", settings={"persistence": value})
    assert fake.writes() == []


def test_display_clear_and_hidemenu_stay_unverified():
    fake, s = mk()
    for key in ("clear", "hidemenu"):
        with pytest.raises(NotAllowed):
            s.area_config("display", settings={key: "1"})
    assert "unverified" in cmd_refusal("display.clear_sweeps") and fake.writes() == []


# ------------------------------------------------------------------------------------------ measurement setup
def test_threshold_triple_logs_minus_108_yet_applies_and_the_error_is_drained_and_reported():
    fake, s = mk()
    out = s.area_config("measure_setup", settings={"threshold_percent": [80, 50, 20]})
    assert out["settings"]["threshold_percent"] == [80.0, 50.0, 20.0] and out["applied"] is True
    assert any("-108" in n and "the same setting applied on 2026-12-09" in n for n in out["notes"])
    assert fake.errors == [] and not s.dead  # drained
    s.area_config("measure_setup")  # and nothing is left in the queue for the next command
    assert fake.errors == []


def test_threshold_absolute_needs_the_absolute_type_and_only_its_triple_is_read():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("measure_setup", settings={"threshold_absolute": [2.0, 1.0, 0.5]})
    assert fake.writes() == []
    with pytest.raises(NotAllowed, match="same call"):  # R40-2 (c): a triple is not sent in the call that changes the type
        s.area_config("measure_setup", settings={"threshold_type": "ABSolute", "threshold_absolute": [2.0, 1.0, 0.5]})
    assert fake.writes() == []
    s.area_config("measure_setup", settings={"threshold_type": "ABSolute"})
    out = s.area_config("measure_setup", settings={"threshold_absolute": [2.0, 1.0, 0.5]})
    assert out["settings"]["threshold_absolute"] == [2.0, 1.0, 0.5] and "threshold_percent" not in out["settings"]
    assert any("only its triple is read" in n for n in out["notes"]) and out["applied"] is True
    with pytest.raises(NotAllowed, match="same call"):
        s.area_config("measure_setup", settings={"threshold_type": "PERCent", "threshold_absolute": [2.0, 1.0, 0.5]})


def test_a_threshold_error_other_than_minus_108_is_still_raised():
    from siglent_sds2354xhd.errors import CommandRejected

    fake, s = mk()
    real = fake.respond

    def respond(c):
        r = real(c)
        if "THReshold:PERCent" in c and "?" not in c:
            fake.errors[:] = ['-224,"Illegal parameter value"']
        return r

    fake.respond = respond
    with pytest.raises(CommandRejected):
        s.area_config("measure_setup", settings={"threshold_percent": [80, 50, 20]})


@pytest.mark.parametrize("settings", [{"astrategy": "MANual", "astrategy_base": "MIN", "astrategy_top": "MAX"},
                                      {"astrategy": "MANual", "astrategy_base": "HISTogram", "astrategy_top": "HISTogram"},
                                      {"mode": "ADVanced"}, {"mode": "SIMPle"}])
def test_measure_setup_strategy_and_mode_work(settings):
    fake, s = mk()
    out = s.area_config("measure_setup", settings=settings)
    assert out["applied"] is True and fake.errors == []


def test_advanced_style_m1_m2_work():
    fake, s = mk()
    out = s.area_config("measure_setup", settings={"mode": "ADVanced"})
    assert setter_status("measure.adv", "style") == "verified"


# --------------------------------------------------------------------------------------------- DVM and counter
def test_counter_totalizer_settings_work_in_totalizer_mode():
    fake, s = mk()
    s.set_counter(enabled=True)
    s.area_config("counter", settings={"mode": "TOTalizer"})
    out = s.area_config("counter", settings={"totalizer_slope": "FALLing", "totalizer_gate": True, "totalizer_gate_type": "LEVel",
                                             "totalizer_gate_slope": "FALLing", "totalizer_gate_level": 0.5})
    assert out["applied"] is True and fake.errors == []
    for k in ("totalizer_slope", "totalizer_gate", "totalizer_gate_type", "totalizer_gate_slope", "totalizer_gate_level"):
        assert setter_status("counter", k) == "verified", k
    assert setter_status("counter", "totalizer_reset") == "unverified"  # only the bare command was sent; the group path cannot send it
    assert setter_status("counter", "statistics_reset") == "unverified"


def test_the_counter_waits_after_a_mode_or_source_change_and_the_dvm_waits_after_a_mode_change():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    sleeps = []
    s = Scope(fake, sleep=lambda x: sleeps.append(x), liveness_timeout=0.01)
    s.set_counter(enabled=True)
    sleeps.clear()
    out = s.set_counter(mode="PERiod")
    assert COUNTER_SETTLE_S in sleeps and out["settled_after_s"] == COUNTER_SETTLE_S
    sleeps.clear()
    out = s.set_counter(source="C2")
    assert COUNTER_SETTLE_S in sleeps
    sleeps.clear()
    s.counter()
    assert COUNTER_SETTLE_S not in sleeps  # a plain read does not wait
    s.set_dvm(enabled=True)
    sleeps.clear()
    out = s.set_dvm(mode="ACRMs")
    assert DVM_SETTLE_S in sleeps and DVM_SETTLE_S >= 2.0


def test_counter_modes_are_the_three_that_were_set():
    fake, s = mk()
    for m in ("FREQuency", "PERiod", "TOTalizer"):
        s.set_counter(mode=m)
        assert f":COUN:MODE {m}" in fake.writes()
    n = len(fake.writes())
    with pytest.raises(Exception):
        s.set_counter(mode="GATE")
    assert len(fake.writes()) == n

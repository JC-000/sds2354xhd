"""The 2026-12-09 sweep, mask test and history."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


# ------------------------------------------------------------------------------------------------ mask test
def test_mask_test_on_off_type_source_and_display_options_work_with_the_mask_test_on():
    fake, s = mk()
    s.area_config("mask_test", enabled=True)
    out = s.area_config("mask_test", settings={"type": "ANY_IN", "source": "C2", "idisplay": True, "function_buzzer": True, "function_sof": True})
    assert out["applied"] is True and out["settings"]["type"] == "ANY_IN" and out["settings"]["source"] == "C2"
    out = s.area_config("mask_test", settings={"type": "ALL_IN", "source": "C1", "idisplay": False, "function_buzzer": False, "function_sof": False})
    assert out["applied"] is True
    s.area_config("mask_test", settings={"operate": True})
    s.area_config("mask_test", settings={"operate": False})
    s.area_config("mask_test", enabled=False)
    assert fake.errors == [] and not fake.wedged


@pytest.mark.parametrize("settings", [{"type": "ALL_OUT"}, {"type": "ANY_OUT"}, {"function_cof": True}, {"function_fth": True}, {"reset": "1"}])
def test_mask_test_neighbours_stay_refused_with_nothing_sent(settings):
    fake, s = mk()
    s.area_config("mask_test", enabled=True)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("mask_test", settings=settings)
    assert len(fake.writes()) == n


@pytest.mark.parametrize("key", ["idisplay", "function_buzzer", "function_sof"])
def test_mask_test_display_options_with_the_mask_test_off_are_refused(key):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="other_state"):
        s.area_config("mask_test", settings={key: True})
    assert fake.writes() == []
    s.area_config("mask_test", settings={key: True}, enabled=True)  # switched on in the same call: allowed
    assert fake.state["MTESt"] is True


def test_mask_create_exactly_the_observed_margins_is_sent_and_reported_as_not_verified_by_read_back():
    fake, s = mk()
    s.area_config("mask_test", enabled=True)
    out = s.mask_create(0.5, 0.5)
    assert any(c.upper().startswith(":MTES:MASK:CRE 0.50,0.50") for c in fake.writes())
    assert any("NOT verified by read-back" in n for n in out["notes"])
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.mask_create(1.0, 0.5)
    assert len(fake.writes()) == n
    assert "unverified" in cmd_refusal("mask_test.create.other_margins")


def test_mask_create_with_the_mask_test_off_is_refused():
    from siglent_sds2354xhd.errors import ScopeError

    fake, s = mk()
    with pytest.raises(ScopeError, match="mask test is off"):
        s.mask_create(0.5, 0.5)
    assert fake.writes() == []


# ---------------------------------------------------------------------------------------------------- history
def test_history_play_interval_and_frame_work_with_history_on():
    fake, s = mk()
    s.area_config("history", enabled=True)
    for v in ("FORWards", "BACKWards", "PAUSe"):
        out = s.area_config("history", settings={"play": v})
        assert any("0.3 s" in n for n in out["notes"]), out["notes"]
    out = s.area_config("history", settings={"interval": 2e-6})
    assert out["applied"] is True
    assert setter_status("history", "play") == "verified"
    assert fake.errors == [] and not fake.wedged


def test_history_play_with_history_off_is_refused_with_nothing_sent_and_a_read_back_of_pause_is_not_called_not_applied():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("history", settings={"play": "FORWards"})
    assert fake.writes() == []
    s.area_config("history", enabled=True)
    fake.generic[(("HISTORY", ""), ("PLAY", ""))] = "PAUSe"
    real = fake.write

    def write(cmd, *a, **k):
        real(cmd, *a, **k)
        if "PLAY FORW" in cmd.upper():
            fake.generic[(("HISTORY", ""), ("PLAY", ""))] = "PAUSe"  # the playback already ran to the last frame (15:37:23.657)

    fake.write = write
    out = s.area_config("history", settings={"play": "FORWards"})
    assert out["applied_detail"]["play"] is None and out["applied"] is None  # R46-1: a finished playback and an ignored write read the same

"""2026-12-10 live sweep, part 4: the search modes SLOPe, PULSe, INTerval and RUNT (search ON, mode selected; each field to a new value, read back, found value written
back), time limits under GREATerthan, INNer and OUTer (the lower limit after the upper one), the read-back inversion of slope and polarity in all four modes, the
upper level dragged by a raised lower level, and `SEARch:COPY FROMtrigger`. The fake models the observed drag and copy; the RUNT drag is a fixture."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    for n in (1, 2):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def search_on(s, mode):
    s.area_config("search", settings={"mode": mode}, enabled=True)


MODES = ["SLOPe", "PULSe", "INTerval", "RUNT"]
HEAD = {"SLOPe": ":SEARch:SLOPe:", "PULSe": ":SEARch:PULSe:", "INTerval": ":SEARch:INTerval:", "RUNT": ":SEARch:RUNT:"}
LEVELS = {"SLOPe": {"hlevel": 0.3, "llevel": 0.3}, "PULSe": {"level": 0.3}, "INTerval": {"level": 0.3}, "RUNT": {"hlevel": 0.3, "llevel": -0.3}}


@pytest.mark.parametrize("mode", MODES)
def test_source_levels_and_limit_of_each_mode_go_out_with_the_observed_headers(mode):
    fake, s = mk()
    search_on(s, mode)
    out = s.area_config("search", settings={"mode_settings": {"source": "C2", "limit": "GREATerthan", **LEVELS[mode]}})
    w = [c.split(" ")[0] for c in fake.writes()]
    for key in ("SOURce", "LIMit", *[{"hlevel": "HLEVel", "llevel": "LLEVel", "level": "LEVel"}[k] for k in LEVELS[mode]]):
        assert HEAD[mode] + key in w, key
    assert out["applied"] is True and out["mode_settings"]["source"] == "C2" and out["mode_settings"]["limit"] == "GREATerthan" and fake.errors == []


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("limit", ["GREATerthan", "INNer", "OUTer"])
def test_time_limits_under_greaterthan_inner_and_outer_upper_limit_first(mode, limit):
    fake, s = mk()
    search_on(s, mode)
    out = s.area_config("search", settings={"mode_settings": {"limit": limit, "tlower": 1e-7, "tupper": 3e-3}})
    w = [c.split(" ")[0] for c in fake.writes()]
    assert w.index(HEAD[mode] + "LIMit") < w.index(HEAD[mode] + "TUPPer") < w.index(HEAD[mode] + "TLOWer")
    assert out["applied"] is True and out["mode_settings"]["tupper"] == pytest.approx(3e-3) and out["mode_settings"]["tlower"] == pytest.approx(1e-7)


@pytest.mark.parametrize("mode", MODES)
def test_the_upper_limit_alone_goes_out_under_inner_and_outer_and_the_lower_limit_alone_is_refused_there(mode):
    fake, s = mk()
    search_on(s, mode)
    for limit in ("INNer", "OUTer"):
        s.area_config("search", settings={"mode_settings": {"limit": limit}})
        out = s.area_config("search", settings={"mode_settings": {"tupper": 3e-3}})
        assert out["applied"] is True
        n = len(fake.writes())
        with pytest.raises(NotAllowed, match="search.*unverified under limit"):
            s.area_config("search", settings={"mode_settings": {"tlower": 1e-7}})
        assert len(fake.writes()) == n  # judged before any write: only reads went out


@pytest.mark.parametrize("mode", MODES)
def test_the_lower_limit_alone_goes_out_under_lessthan_and_greaterthan(mode):
    fake, s = mk()
    search_on(s, mode)
    for limit in ("LESSthan", "GREATerthan"):
        s.area_config("search", settings={"mode_settings": {"limit": limit}})
        out = s.area_config("search", settings={"mode_settings": {"tlower": 1e-7}})
        assert out["applied"] is True and out["mode_settings"]["tlower"] == pytest.approx(1e-7)


@pytest.mark.parametrize("mode,key,a,b", [("SLOPe", "slope", "RISing", "FALLing"), ("INTerval", "slope", "FALLing", "RISing"),
                                           ("PULSe", "polarity", "POSitive", "NEGative"), ("RUNT", "polarity", "NEGative", "POSitive")])
def test_slope_and_polarity_read_back_inverted_in_all_four_modes_and_the_result_says_so(mode, key, a, b):
    fake, s = mk()
    s.area_config("search", settings={"mode": mode, "mode_settings": {key: a}}, enabled=True)
    for want in (b, a):
        out = s.area_config("search", settings={"mode_settings": {key: want}})
        assert out["mode_settings"][key] == want and out["raw_readback"][key] != want and out["applied"] is True
        assert any("OPPOSITE" in n for n in out["notes"])


def test_raising_the_lower_level_above_the_upper_drags_the_upper_level_and_the_result_says_so():
    fake, s = mk()
    search_on(s, "SLOPe")
    out = s.area_config("search", settings={"mode_settings": {"llevel": 0.3}})  # both levels 0 before: HLEVel follows
    assert out["mode_settings"]["hlevel"] == pytest.approx(0.3)
    text = " ".join(out["notes"])
    assert "hlevel moved from" in text and "drags the upper level" in text and "although it was not written" in text
    out2 = s.area_config("search", settings={"mode_settings": {"llevel": 0.0}})  # writing the lower level back does not undo it
    assert out2["mode_settings"]["hlevel"] == pytest.approx(0.3) and not any("hlevel moved" in n for n in out2.get("notes", []))


def test_a_lower_level_below_the_upper_moves_nothing_and_says_nothing():
    fake, s = mk()
    search_on(s, "RUNT")
    out = s.area_config("search", settings={"mode_settings": {"llevel": -0.3}})
    assert out["mode_settings"]["hlevel"] == pytest.approx(0.0) and not any("hlevel moved" in n for n in out.get("notes", []))


def test_writing_both_levels_in_one_call_gives_no_drag_note():
    fake, s = mk()
    search_on(s, "SLOPe")
    out = s.area_config("search", settings={"mode_settings": {"hlevel": 0.3, "llevel": 0.3}})
    assert not any("hlevel moved" in n for n in out.get("notes", []))


# ------------------------------------------------------------------------------------------------------------------ COPY
def test_copy_from_trigger_is_sent_alone_in_the_observed_state_and_reports_the_level_change():
    fake, s = mk()
    s.trigger_config(settings={"level": 1.65})
    search_on(s, "EDGE")
    before = s.area_config("search")["mode_settings"]["level"]
    out = s.area_config("search", settings={"copy": "FROMtrigger"})
    assert ":SEARch:COPY FROMtrigger" in fake.writes() and fake.errors == []
    assert out["applied_detail"]["copy"] is None
    text = " ".join(out["notes"])
    assert "changes the search level" in text and "was sent" in text
    after = s.area_config("search")["mode_settings"]["level"]
    assert after == pytest.approx(1.65) and before != after


@pytest.mark.parametrize("value", ["TOTRigger", "CANCel"])
def test_the_other_copy_values_were_never_sent_and_are_refused(value):
    fake, s = mk()
    search_on(s, "EDGE")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified on this firmware"):
        s.area_config("search", settings={"copy": value})
    assert len(fake.writes()) == n


@pytest.mark.parametrize("prep", ["search off", "mode pulse", "trigger type pulse"])
def test_copy_in_another_state_is_refused_with_nothing_sent(prep):
    fake, s = mk()
    if prep == "search off":
        pass
    elif prep == "mode pulse":
        search_on(s, "PULSe")
    else:
        search_on(s, "EDGE")
        s.trigger_config(type="PULSe")
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ScopeError), match="copy|search"):
        s.area_config("search", settings={"copy": "FROMtrigger"})
    assert len(fake.writes()) == n and not any("COPY" in c.upper() for c in fake.writes())


def test_copy_with_another_setting_or_a_switch_in_the_same_call_is_refused_with_nothing_sent():
    fake, s = mk()
    search_on(s, "EDGE")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="search.copy.other_state"):
        s.area_config("search", settings={"copy": "FROMtrigger", "mode": "EDGE"})
    with pytest.raises(NotAllowed, match="search.copy.other_state"):
        s.area_config("search", settings={"copy": "FROMtrigger"}, enabled=True)
    assert len(fake.writes()) == n


def test_search_status_rows_after_the_sweep():
    assert setter_status("search", "copy") == "verified"
    assert "never sent" in cmd_refusal("search.copy.other_state")
    for g in ("search.slope", "search.pulse", "search.interval", "search.runt"):
        assert setter_status(g, "tlower") == "verified" and setter_status(g, "tupper") == "verified"

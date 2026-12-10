"""The 2026-12-09 sweep, search: the mode fields now settable through `area_config("search")`, the four fields the unit reads back inverted, the
time-limit gate, and what stays refused."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope


def mk():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def search_on(s, mode="EDGE"):
    s.area_config("search", settings={"mode": mode}, enabled=True)


@pytest.mark.parametrize("mode,vals", [
    ("EDGE", {"source": "C2", "slope": "FALLing", "level": 1.0}),
    ("SLOPe", {"source": "C2", "hlevel": 1.0, "llevel": -1.0, "limit": "GREATerthan"}),
    ("PULSe", {"source": "C2", "level": 1.0, "limit": "GREATerthan"}),
    ("INTerval", {"source": "C2", "level": 1.0, "limit": "GREATerthan"}),
    ("RUNT", {"source": "C2", "hlevel": 1.0, "llevel": -1.0, "limit": "GREATerthan"}),
    ("SLOPe", {"tupper": 1e-6, "tlower": 5e-7}), ("PULSe", {"tupper": 1e-6, "tlower": 5e-7}),
    ("INTerval", {"tupper": 1e-6, "tlower": 5e-7}), ("RUNT", {"tupper": 1e-6, "tlower": 5e-7}),
])
def test_search_mode_settings_are_set_and_read_back(mode, vals):
    fake, s = mk()
    if "tupper" in vals:  # R46-2: time fields need the stored partner limit, so the mode is changed in one call and the time limits go in the next
        s.area_config("search", settings={"mode": mode}, enabled=True)
        out = s.area_config("search", settings={"mode_settings": vals})
    else:
        out = s.area_config("search", settings={"mode": mode, "mode_settings": vals}, enabled=True)
    ms = out["mode_settings"]
    for k, v in vals.items():
        if isinstance(v, float):
            assert ms[k] == pytest.approx(v), k
        else:
            assert ms[k] == v, k
    assert out["applied"] is True and fake.errors == [] and not fake.wedged


@pytest.mark.parametrize("mode,key,a,b", [("SLOPe", "slope", "RISing", "FALLing"), ("INTerval", "slope", "FALLing", "RISing"),
                                           ("PULSe", "polarity", "POSitive", "NEGative"), ("RUNT", "polarity", "NEGative", "POSitive")])
def test_the_four_inverted_fields_are_mapped_and_not_reported_as_not_applied(mode, key, a, b):
    fake, s = mk()
    s.area_config("search", settings={"mode": mode, "mode_settings": {key: a}}, enabled=True)  # a baseline: each write below CHANGES the read-back
    for want in (b, a):
        out = s.area_config("search", settings={"mode_settings": {key: want}})
        assert out["mode_settings"][key] == want  # the value as written
        assert out["raw_readback"][key] != want  # what the unit answered: the opposite
        assert out["applied"] is True and out["applied_detail"][f"search.{mode.lower()}.{key}"] is True
        assert any("OPPOSITE" in n for n in out["notes"]), out["notes"]
    # a plain read of the same mode keeps the mapping and says so
    out = s.area_config("search")
    assert out["mode_settings"][key] == a and out["raw_readback"][key] == b


@pytest.mark.parametrize("mode,key,a,b", [("SLOPe", "slope", "RISing", "FALLing"), ("PULSe", "polarity", "POSitive", "NEGative")])
def test_an_ignored_write_of_an_inverted_field_is_reported_not_applied_and_a_same_value_write_too(mode, key, a, b):
    fake, s = mk()
    s.area_config("search", settings={"mode": mode, "mode_settings": {key: a}}, enabled=True)  # raw now the opposite of `a`
    raw_now = s.area_config("search")["raw_readback"][key]
    assert raw_now == b
    # the unit ignores the next write: the raw value already equals the request `b` (the case the old rule called applied)
    orig = fake.respond
    fake.respond = lambda c: None if (f":{key.upper()[:4]}" in c.upper() and "?" not in c and f"{mode.upper()[:4]}" in c.upper()) else orig(c)
    out = s.area_config("search", settings={"mode_settings": {key: b}})
    assert out["applied"] is False and out["applied_detail"][f"search.{mode.lower()}.{key}"] is False
    assert any("NOT applied" in n for n in out["notes"])
    # a write of a changed value is applied; a same-value write is applied too (R40-1: the mapped read-back equals the request), with a note
    fake.respond = orig
    out = s.area_config("search", settings={"mode_settings": {key: b}})
    assert out["applied_detail"][f"search.{mode.lower()}.{key}"] is True  # the raw read-back changed from `b` to `a`
    out = s.area_config("search", settings={"mode_settings": {key: b}})
    assert out["applied_detail"][f"search.{mode.lower()}.{key}"] is True and out["applied"] is True
    assert any("already in force" in n for n in out["notes"]), out["notes"]
    assert out["raw_readback"][key] == a  # the raw read-back stays in the result


def test_the_first_ordinary_call_with_an_inverted_field_is_applied():
    fake, s = mk()
    out = s.area_config("search", settings={"mode": "SLOPe", "mode_settings": {"slope": "FALLing"}}, enabled=True)
    assert out["applied"] is True and out["applied_detail"]["search.slope.slope"] is True
    assert out["mode_settings"]["slope"] == "FALLing"


def test_the_edge_slope_is_not_inverted():
    fake, s = mk()
    out = s.area_config("search", settings={"mode": "EDGE", "mode_settings": {"slope": "FALLing"}}, enabled=True)
    assert out["mode_settings"]["slope"] == "FALLing" and "raw_readback" not in out and out["applied"] is True


@pytest.mark.parametrize("limit", ["INNer", "OUTer", "GREATerthan", "LESSthan"])
def test_search_limits_are_all_four_since_the_1210_sweep(limit):
    fake, s = mk()
    search_on(s, "PULSe")
    out = s.area_config("search", settings={"mode_settings": {"limit": limit}})
    assert f":SEARch:PULSe:LIMit {limit}" in fake.writes() and out["applied"] is True


def test_search_edge_slope_alternate_and_polarity_values_outside_the_observed_are_refused():
    fake, s = mk()
    search_on(s, "EDGE")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("search", settings={"mode_settings": {"slope": "ALTernate"}})
    assert len(fake.writes()) == n


def test_search_time_fields_under_inner_and_outer_need_the_upper_limit_in_the_same_call_for_the_lower_one():
    # 2026-12-10: tupper under GREATerthan, INNer and OUTer applied; tlower under INNer and OUTer only after tupper 2E-3 had been set (refused alone, before any write)
    fake, s = mk()
    search_on(s, "PULSe")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified under limit INNer"):  # judged BEFORE any write of the call (R39-10)
        s.area_config("search", settings={"mode_settings": {"limit": "INNer", "tlower": 1e-7}})
    assert len(fake.writes()) == n
    s.area_config("search", settings={"mode_settings": {"limit": "OUTer"}})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified under limit OUTer"):  # the limit read now
        s.area_config("search", settings={"mode_settings": {"tlower": 1e-7}})
    assert len(fake.writes()) == n
    out = s.area_config("search", settings={"mode_settings": {"tlower": 1e-7, "tupper": 2e-3}})
    w = [c.split(" ")[0] for c in fake.writes()]
    assert w.index(":SEARch:PULSe:TUPPer") < w.index(":SEARch:PULSe:TLOWer") and out["applied"] is True
    s.area_config("search", settings={"mode_settings": {"limit": "LESSthan", "tupper": 1e-6, "tlower": 5e-7}})
    assert any(c.startswith(":SEARch:PULSe:TUPPer") for c in fake.writes())


def test_a_search_time_field_with_a_mode_change_and_no_limit_is_refused_with_nothing_sent():
    fake, s = mk()
    search_on(s, "INTerval")
    s.area_config("search", settings={"mode_settings": {"limit": "INNer"}})  # INTerval keeps INNer
    s.area_config("search", settings={"mode": "PULSe"})
    n = len(fake.writes())
    # the mode change and no limit in the call: the limit that will be in force cannot be read before the mode is written (R46-2): refused up front
    with pytest.raises(NotAllowed, match="Nothing was sent") as e:
        s.area_config("search", settings={"mode": "INTerval", "mode_settings": {"tlower": 1e-7}})
    assert "one call, then the time limits in the next" in str(e.value)
    assert fake.writes()[n:] == []


def test_search_mode_and_settings_are_refused_with_search_switched_off_in_the_same_call_with_nothing_sent():
    fake, s = mk()
    search_on(s, "EDGE")
    n = len(fake.writes())
    for settings in ({"mode": "PULSe", "mode_settings": {"level": 0.5}}, {"mode": "PULSe"}):
        with pytest.raises(ScopeError, match="OFF"):
            s.area_config("search", settings=settings, enabled=False)
    with pytest.raises(ScopeError, match="OFF"):
        s.area_config("search", settings={"mode_settings": {"level": 0.5}}, enabled=False)
    assert len(fake.writes()) == n
    s.area_config("search", enabled=False)  # the switch alone still works
    assert fake.writes()[n:] == [":SEAR OFF"]
    with pytest.raises(ScopeError, match="search is off"):
        s.area_config("search", settings={"mode": "PULSe"})
    assert fake.writes()[n:] == [":SEAR OFF"]


def test_search_mode_settings_are_not_sent_when_the_mode_write_is_not_read_back_as_the_wanted_mode():
    fake, s = mk()
    search_on(s, "EDGE")
    n = len(fake.writes())
    orig = fake.respond
    fake.respond = lambda c: None if c.startswith(":SEARch:MODE ") else orig(c)  # the unit ignores the mode write
    with pytest.raises(NotAllowed, match="Already written by this call: mode"):
        s.area_config("search", settings={"mode": "PULSe", "mode_settings": {"level": 0.5}})
    assert not any(c.startswith(":SEARch:PULSe") for c in fake.writes()[n:])


def test_search_mode_settings_need_search_on_and_a_mode():
    fake, s = mk()
    with pytest.raises(ScopeError, match="search is off"):
        s.area_config("search", settings={"mode_settings": {"level": 1.0}})
    with pytest.raises(ValueError, match="give `mode`"):
        s.area_config("search", settings={"mode_settings": {"level": 1.0}}, enabled=True)
    assert fake.writes() == []


def test_search_count_in_other_modes_stays_unverified():
    from siglent_sds2354xhd.status import cmd_refusal

    assert "unverified" in cmd_refusal("query.search_count.other_modes")

"""Search INTerval time limits, as observed on 2026-12-10 13:03-13:04 (one unit, live-probe-results-1210b): a separate (tlower, tupper) pair per limit mode, swapped in by writing
`LIMit`; under INNer and OUTer the lower limit written first (below the stored upper) applies, an upper written at or below the stored lower is clamped to lower + 1e-6, a lower
written above the stored upper is accepted and not applied; under LESSthan and GREATerthan the limits are independent. The one-call forms with BOTH limits (a limit-mode change,
a search-mode change) work; with ONE limit they stay refused before any write. Every refusal proves with the trace that nothing was written. The fake models the observed pairs
(see fake_scope.py: the INNer first pair, the equal-value rule and the clamp bound are labelled fixtures). Other search modes and the interval TRIGGER are unchanged."""

import re

import pytest

from fake_scope import _GENERIC, FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope

H = ":SEARch:INTerval:"


class Fake(FakeScope):
    """`writes()` shows the numbers with the two-decimal mantissa the observation logs use (`1.00E-05`); the driver sends nine decimals (`1.000000000E-05`, its one number
    format for every setter, unchanged): `raw_writes()` is the text as sent, and test_the_numbers_go_out_in_the_drivers_own_format pins it."""

    def writes(self):
        return [re.sub(r"(\d\.\d\d)0+E", r"\1E", c) for c in super().writes()]

    def raw_writes(self):
        return super().writes()


def mk():
    fake = Fake()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def interval(limit="INNer", lower=None, upper=None):
    """Search ON, mode INTerval, the limit mode and (optionally) a stored pair, all through raw writes the way the 2026-12-10 run wrote them."""
    fake, s = mk()
    s.area_config("search", settings={"mode": "INTerval"}, enabled=True)
    s.write(H + f"LIMit {limit}")
    if upper is not None:
        s.write(H + f"TUPPer {upper:.2E}")
    if lower is not None:
        s.write(H + f"TLOWer {lower:.2E}")
    return fake, s


def pair(fake):
    return fake._gen_value("SEARCH", "INTERVAL", "TLOWER"), fake._gen_value("SEARCH", "INTERVAL", "TUPPER")


def record_states(fake):
    """After every search INTerval write: (the text, limit, tlower, tupper) as the fake holds them."""
    states = []
    orig = fake.respond

    def respond(text):
        r = orig(text)
        if text.upper().startswith(":SEARCH:INTERVAL:") and "?" not in text:
            states.append((text, fake._gen_value("SEARCH", "INTERVAL", "LIMIT"), *pair(fake)))
        return r

    fake.respond = respond
    return states


def ignore(fake, *prefixes):
    orig = fake.respond

    def respond(text):
        if any(text.upper().startswith(p.upper()) for p in prefixes) and "?" not in text.split(" ")[0]:
            return None
        return orig(text)

    fake.respond = respond


def in_order(states):
    """No state of a call under INNer or OUTer has the upper limit at or below the lower one."""
    return all(float(u) > float(lo) for _t, lim, lo, u in states if lim.upper() in ("INNER", "OUTER"))


# ------------------------------------------------------------------------------------------------------ the fake models what was observed
def test_the_fake_keeps_one_pair_per_limit_mode_the_way_the_run_showed_it():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    assert pair(fake) == ("9.00E-04", "1.10E-03")
    s.write(H + "LIMit OUTer")
    assert pair(fake) == ("2.00E-09", "3.00E-09")  # step 9
    s.write(H + "LIMit INNer")
    assert pair(fake) == ("9.00E-04", "1.10E-03")  # step 13
    s.write(H + "LIMit LESSthan")
    assert pair(fake) == ("2.00E-09", "2.00E-09")  # step 23
    s.write(H + "TLOWer 1.00E-05")
    s.write(H + "TUPPer 5.00E-06")  # step 26: no clamp under LESSthan
    assert pair(fake) == ("1.00E-05", "5.00E-06")
    s.write(H + "LIMit GREATerthan")
    assert pair(fake) == ("2.00E-09", "2.00E-09")  # step 27
    s.write(H + "LIMit LESSthan")
    assert pair(fake) == ("1.00E-05", "5.00E-06")  # step 39: kept


def test_the_fake_clamps_an_upper_written_below_the_lower_and_ignores_a_lower_above_the_upper():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    s.write(H + "TUPPer 2.00E-05")
    assert pair(fake) == ("9.00E-04", "9.01E-04")  # step 5: clamped to lower + 1e-6, no error
    s.write(H + "TLOWer 1.00E-05")
    assert pair(fake) == ("1.00E-05", "9.01E-04")  # step 6: the upper stays at the clamped value
    s.write(H + "LIMit OUTer")
    s.write(H + "TLOWer 1.00E-05")
    assert pair(fake) == ("2.00E-09", "3.00E-09") and fake.errors == []  # step 10: accepted, not applied, no error


def test_the_numbers_go_out_in_the_drivers_own_format():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    w0 = len(fake.raw_writes())
    s.area_config("search", {"mode_settings": {"tupper": 2e-5, "tlower": 1e-5}})
    assert fake.raw_writes()[w0:] == [H + "TLOWer 1.000000000E-05", H + "TUPPer 2.000000000E-05"]


# ------------------------------------------------------------------------------------------------------ both limits, limit mode unchanged
def test_down_move_under_inner_writes_tlower_then_tupper_and_both_apply_with_no_state_out_of_order():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    states = record_states(fake)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [H + "TLOWer 1.00E-05", H + "TUPPer 2.00E-05"]
    assert out["applied"] is True and pair(fake) == ("1.00E-05", "2.00E-05") and in_order(states) and fake.errors == []


def test_up_move_under_outer_writes_tupper_then_tlower():
    fake, s = interval("OUTer", 1e-5, 2e-5)
    states = record_states(fake)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"tupper": 1.1e-3, "tlower": 9e-4}})
    assert fake.writes()[w0:] == [H + "TUPPer 1.10E-03", H + "TLOWer 9.00E-04"]
    assert out["applied"] is True and pair(fake) == ("9.00E-04", "1.10E-03") and in_order(states)


def test_down_move_under_outer_with_the_limit_in_the_call_and_unchanged_reads_before_and_writes_lower_first():
    fake, s = interval("OUTer", 9e-4, 1.1e-3)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"limit": "OUTer", "tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [H + "LIMit OUTer", H + "TLOWer 1.00E-05", H + "TUPPer 2.00E-05"]
    assert out["applied"] is True and pair(fake) == ("1.00E-05", "2.00E-05")


# ------------------------------------------------------------------------------------------------------ both limits with a limit-mode change: the NEW mode's pair decides
def test_limit_change_reads_the_new_modes_pair_after_the_limit_write_lower_first_when_that_pair_needs_it():
    # OUTer holds 2e-9/3e-9 (an upper of 2e-5 is above its lower: upper first would do), INNer holds 9e-4/1.1e-3 (2e-5 is below its lower: lower first): the pair that matters is INNer's
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    s.write(H + "LIMit OUTer")
    states = record_states(fake)
    w0, n0 = len(fake.writes()), len(fake.commands())
    out = s.area_config("search", {"mode_settings": {"limit": "INNer", "tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [H + "LIMit INNer", H + "TLOWer 1.00E-05", H + "TUPPer 2.00E-05"]
    cmds = fake.commands()[n0:]
    assert cmds.index(H + "LIMit INNer") < max(i for i, c in enumerate(cmds) if c.upper().startswith(H.upper() + "TLOWER?") or c.upper().startswith(H.upper() + "TLOW?"))
    assert out["applied"] is True and pair(fake) == ("1.00E-05", "2.00E-05") and in_order(states) and fake.errors == []


def test_limit_change_writes_tupper_first_when_the_new_modes_pair_allows_it_although_the_old_pair_would_say_lower_first():
    # INNer holds 9e-4/1.1e-3 (an upper of 2e-5 is below its lower), OUTer holds 2e-9/3e-9 (2e-5 is above its lower): the read after the limit write decides
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    states = record_states(fake)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"limit": "OUTer", "tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [H + "LIMit OUTer", H + "TUPPer 2.00E-05", H + "TLOWer 1.00E-05"]
    assert out["applied"] is True and pair(fake) == ("1.00E-05", "2.00E-05") and in_order(states)


def test_the_judgement_of_a_limit_change_does_not_use_the_old_modes_pair_even_when_that_pair_would_refuse():
    # LESSthan holds an ordered-looking but irrelevant pair; INNer's pair is the one read after the limit write
    fake, s = interval("LESSthan", 5e-4, 1e-4)  # lower above upper: legal under LESSthan (step 26)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"limit": "INNer", "tupper": 1.1e-3, "tlower": 9e-4}})
    assert fake.writes()[w0:] == [H + "LIMit INNer", H + "TUPPer 1.10E-03", H + "TLOWer 9.00E-04"]
    assert out["applied"] is True and pair(fake) == ("9.00E-04", "1.10E-03")


# ------------------------------------------------------------------------------------------------------ the one-call form with a search-mode change
@pytest.mark.parametrize("limit", ["INNer", "OUTer"])
def test_mode_interval_limit_and_both_limits_in_one_call_works(limit):
    fake, s = mk()
    s.area_config("search", enabled=True)  # search ON in mode EDGE
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode": "INTerval", "mode_settings": {"limit": limit, "tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [":SEARch:MODE INTerval", H + f"LIMit {limit}", H + "TUPPer 2.00E-05", H + "TLOWer 1.00E-05"]
    assert out["applied"] is True and pair(fake) == ("1.00E-05", "2.00E-05") and fake.errors == []


def test_mode_interval_in_one_call_switches_search_on_too_when_the_call_gives_the_mode_with_enabled():
    fake, s = mk()
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode": "INTerval", "mode_settings": {"limit": "INNer", "tupper": 2e-5, "tlower": 1e-5}}, enabled=True)
    assert fake.writes()[w0:] == [":SEAR ON", ":SEARch:MODE INTerval", H + "LIMit INNer", H + "TUPPer 2.00E-05", H + "TLOWer 1.00E-05"]
    assert out["applied"] is True


def test_mode_change_with_a_down_pair_writes_lower_first_after_reading_the_new_pair():
    fake, s = mk()
    s.area_config("search", enabled=True)
    s.area_config("search", {"mode": "INTerval"})
    s.write(H + "LIMit INNer")
    s.write(H + "TUPPer 1.10E-03")
    s.write(H + "TLOWer 9.00E-04")
    s.area_config("search", {"mode": "EDGE"})
    states = record_states(fake)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode": "INTerval", "mode_settings": {"limit": "INNer", "tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [":SEARch:MODE INTerval", H + "LIMit INNer", H + "TLOWer 1.00E-05", H + "TUPPer 2.00E-05"]
    assert out["applied"] is True and in_order(states)


# ------------------------------------------------------------------------------------------------------ LESSthan and GREATerthan: independent limits, no ordering check
@pytest.mark.parametrize("limit", ["LESSthan", "GREATerthan"])
def test_under_lessthan_and_greaterthan_the_limits_are_independent_even_with_the_upper_below_the_lower(limit):
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"limit": limit, "tupper": 5e-6, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [H + f"LIMit {limit}", H + "TUPPer 5.00E-06", H + "TLOWer 1.00E-05"]
    assert out["applied"] is True and pair(fake) == ("1.00E-05", "5.00E-06")


def test_a_search_mode_change_with_a_single_limit_under_lessthan_still_goes_through():
    fake, s = mk()
    s.area_config("search", enabled=True)
    out = s.area_config("search", {"mode": "INTerval", "mode_settings": {"limit": "GREATerthan", "tlower": 1e-7}})
    assert out["applied"] is True


# ------------------------------------------------------------------------------------------------------ refusals, each with a trace: nothing was written
def refused_clean(fake, s, settings, match, enabled=None):
    w0, n0 = len(fake.writes()), len(fake.commands())
    with pytest.raises(NotAllowed, match=match) as ei:
        s.area_config("search", settings, enabled=enabled)
    assert fake.writes()[w0:] == [], fake.writes()[w0:]
    return str(ei.value), fake.commands()[n0:]


def test_a_single_tupper_with_a_limit_mode_change_is_refused_before_any_write_and_says_two_calls_work():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    msg, cmds = refused_clean(fake, s, {"mode_settings": {"limit": "OUTer", "tupper": 2e-5}}, "Two calls work")
    assert "Nothing was sent" in msg and "set limit OUTer first" in msg
    assert not any(c.upper().startswith(H.upper() + "TLOW") or c.upper().startswith(H.upper() + "TUPP") for c in cmds)  # no stored partner read: it could not be the right one yet


def test_a_single_tupper_with_a_search_mode_change_is_refused_before_any_write_and_says_two_calls_work():
    fake, s = mk()
    s.area_config("search", enabled=True)
    msg, _ = refused_clean(fake, s, {"mode": "INTerval", "mode_settings": {"limit": "INNer", "tupper": 2e-5}}, "Two calls work")
    assert "Nothing was sent" in msg
    s.area_config("search", enabled=False)
    refused_clean(fake, s, {"mode": "INTerval", "mode_settings": {"limit": "INNer", "tupper": 2e-5}}, "Two calls work", enabled=True)


def test_a_search_mode_change_without_a_limit_in_the_call_is_refused_with_both_limits_too():
    fake, s = mk()
    s.area_config("search", enabled=True)
    msg, _ = refused_clean(fake, s, {"mode": "INTerval", "mode_settings": {"tupper": 2e-5, "tlower": 1e-5}}, "Nothing was sent")
    assert "two calls work" in msg


def test_a_lone_tlower_under_inner_or_outer_is_still_refused_with_or_without_a_limit_change():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    refused_clean(fake, s, {"mode_settings": {"tlower": 1e-5}}, "Nothing was sent")
    refused_clean(fake, s, {"mode_settings": {"limit": "OUTer", "tlower": 1e-5}}, "Nothing was sent")


def test_a_pair_with_the_upper_not_above_the_lower_is_refused_before_any_write():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    refused_clean(fake, s, {"mode_settings": {"limit": "OUTer", "tupper": 1e-5, "tlower": 2e-5}}, "Nothing was sent")
    refused_clean(fake, s, {"mode_settings": {"tupper": 1e-5, "tlower": 1e-5}}, "Nothing was sent")


def test_a_stored_pair_out_of_order_under_inner_is_refused_before_any_write_when_the_limit_is_unchanged():
    fake, s = interval("INNer")
    for field, value in (("TLOWER", "2.00E-03"), ("TUPPER", "4.00E-04")):  # a pair no tool can make (the 2026-12-09 15:23:27 state of the interval trigger), set in the fake directly
        fake.generic[next(k for k in _GENERIC if tuple(x for x, _ in k) == ("SEARCH", "INTERVAL", field))] = value
    msg, _ =refused_clean(fake, s, {"mode_settings": {"tupper": 1e-3, "tlower": 5e-4}}, "Nothing of the time fields was sent")
    assert "not an ordered pair" in msg


def test_a_lower_that_did_not_apply_stops_the_upper_from_being_sent():
    fake, s = interval("INNer", 9e-4, 1.1e-3)
    ignore(fake, H + "TLOWer ")
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"tupper": 2e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == [H + "TLOWer 1.00E-05"]
    assert out["applied_detail"]["search.interval.tlower"] is False
    assert out["applied_detail"]["search.interval.tupper"] is None and out["applied"] is False
    assert any("tupper was NOT sent" in n for n in out["notes"])
    assert pair(fake) == ("9.00E-04", "1.10E-03")  # the unit was left as it was: no clamp happened


def test_a_limit_write_the_unit_ignored_is_judged_on_the_limit_it_reports():
    fake, s = interval("LESSthan")
    ignore(fake, H + "LIMit ")
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"limit": "INNer", "tupper": 2e-5, "tlower": 1e-5}})
    # the unit still reports LESSthan: the time fields are written under it (independent limits, observed applied) and the limit shows not applied
    assert fake.writes()[w0:][0] == H + "LIMit INNer" and out["applied_detail"]["search.interval.limit"] is False


# ------------------------------------------------------------------------------------------------------ other search modes and the interval trigger are unchanged
def test_other_search_modes_keep_their_refusal_of_a_down_pair_with_nothing_written():
    fake, s = mk()
    s.area_config("search", settings={"mode": "SLOPe"}, enabled=True)
    for c in (":SEARch:SLOPe:LIMit INNer", ":SEARch:SLOPe:TUPPer 1.10E-03", ":SEARch:SLOPe:TLOWer 9.00E-04"):
        s.write(c)
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="GREATerthan"):
        s.area_config("search", {"mode_settings": {"tupper": 5e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == []


def test_the_interval_trigger_is_not_touched_by_the_search_pair_logic():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer"})
    s.trigger_config(settings={"tupper": 1.1e-3})
    s.trigger_config(settings={"tlower": 9e-4})
    w0 = len(fake.writes())
    out = s.trigger_config(settings={"tupper": 5e-5, "tlower": 1e-5})
    assert [c.split()[0] for c in fake.writes()[w0:]] == [":TRIGger:INTerval:TLOWer", ":TRIGger:INTerval:TUPPer"]  # as at the base commit (test_round45)
    assert out["applied"] is True

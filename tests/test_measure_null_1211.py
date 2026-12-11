"""The first value query after `:MEAS ON` answers "The number of measurements is zero" (observed 2026-12-11, LAN and USB alike, docs/protocol-notes.md):
`Scope.measure` asks again, every 0.1 s and at most 15 times, but only when THIS call switched measurement on and only for that text. The fake models the
window in virtual time (`FakeScope.meas_null_window_s`); `sleep=fake.advance` lets the window run out."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd import scope as scope_mod
from siglent_sds2354xhd.scope import Scope


def mk(window: float, sleeps: list | None = None):
    fake = FakeScope()
    fake.meas_null_window_s = window

    def sleep(s):
        if sleeps is not None:
            sleeps.append(s)
        fake.advance(s)

    return fake, Scope(fake, sleep=sleep, liveness_timeout=0.01)


def value_queries(fake) -> int:
    return sum(1 for c in fake.commands() if c.startswith(":MEAS:SIMP:VAL?"))


def test_constants_are_the_stated_bound():
    assert scope_mod.MEASURE_NULL_POLL_S == 0.1 and scope_mod.MEASURE_NULL_MAX_POLLS == 15  # 1.5 s: 2.0 times the longest wait seen (0.746 s)


def test_a_null_right_after_our_meas_on_is_asked_again_until_a_number_comes_and_the_result_says_how_many():
    fake, s = mk(0.25)
    out = s.measure("C1", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert out["values"] == {"PKPK": 2.0, "FREQ": 1000.0} and out["invalid"] == {}
    assert out["null_requeries"] == 6 and out["null_waited_s"] == pytest.approx(0.3)  # three rounds of the two items
    assert any("6 re-queries" in n and "every item has a number now" in n and "PKPK, FREQ" in n for n in out["notes"])
    assert fake.errors == [] and fake.state["MEASure"] is False and out["measurement_switched_on"] is True  # restored as before


def test_an_item_that_is_not_null_is_not_asked_again():
    fake, s = mk(0.25)
    fake.measure_values["FREQ"] = 1000.0
    s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert value_queries(fake) == 1 + 3  # the first round and three re-queries of the one item


def test_still_null_at_the_bound_is_returned_as_null_with_a_note_saying_how_long_was_waited():
    fake, s = mk(1000.0)
    out = s.measure("C1", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert out["values"] == {"PKPK": None, "FREQ": None}
    assert set(out["invalid"]) == {"PKPK", "FREQ"} and out["settled"] is False
    assert out["null_requeries"] == 30 and out["null_waited_s"] == pytest.approx(1.5)
    assert any("30 re-queries" in n and "NO NUMBER for" in n and "PKPK" in n and "15 rounds = 1.5 s" in n for n in out["notes"])
    assert value_queries(fake) == 2 + 30


def test_no_retry_when_the_driver_did_not_switch_measurement_on():
    fake, s = mk(1000.0)
    fake.state["MEASure"] = True  # already on: the driver does not switch it on
    fake._meas_on_vt = fake._vt
    out = s.measure("C1", ["PKPK", "FREQ"], check_acquisition=False)
    assert out["measurement_switched_on"] is False and out["values"] == {"PKPK": None, "FREQ": None}
    assert "null_requeries" not in out and value_queries(fake) == 2


def test_nothing_is_slept_on_the_path_without_a_null():
    sleeps: list = []
    fake, s = mk(0.0, sleeps)
    out = s.measure("C1", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert out["values"] == {"PKPK": 2.0, "FREQ": 1000.0} and "null_requeries" not in out
    assert scope_mod.MEASURE_NULL_POLL_S not in sleeps and value_queries(fake) == 2


def test_only_the_null_text_is_asked_again_not_the_stars():
    fake, s = mk(0.0)
    fake.measure_values["FREQ"] = None  # the fake answers `****`
    out = s.measure("C1", ["FREQ"], enable=True, check_acquisition=False)
    assert out["values"] == {"FREQ": None} and value_queries(fake) == 1 and "null_requeries" not in out


def test_the_note_never_claims_a_number_for_an_item_that_ended_on_stars():
    fake, s = mk(0.05)
    fake.measure_values["PKPK"] = None  # after the null window the fake answers `****` for PKPK
    out = s.measure("C1", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert out["values"] == {"PKPK": None, "FREQ": 1000.0}
    note = " ".join(n for n in out["notes"] if "re-quer" in n)
    assert "NO NUMBER for: PKPK ('****')" in note and "every item has a number" not in note


def test_one_budget_per_call_the_settle_path_does_not_double_it():
    fake, s = mk(1000.0)
    s._mark_changed()  # a recent change: two reads, each of which would loop
    out = s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert out["null_requeries"] == 15 and out["null_waited_s"] == pytest.approx(1.5)  # not 30 and 3.0
    assert any("15 re-queries" in n and "NO NUMBER" in n for n in out["notes"])


def test_the_settle_path_retries_too():
    fake, s = mk(1.65)  # the settle wait (1.5 s) ends inside the window: the first read of the two-read path is null
    s._mark_changed()  # a recent setting change: the two-read path with its settle wait
    out = s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert out["values"] == {"PKPK": 2.0} and out["null_requeries"] == 2 and out["null_waited_s"] == pytest.approx(0.2)

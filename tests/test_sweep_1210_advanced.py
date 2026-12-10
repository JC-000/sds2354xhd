"""2026-12-10 live sweep, part 4: advanced measurement items 1, 2 and 5 to 12 (measurement ON, mode ADVanced; type FREQ, source1 C2, enable, each read back,
found value written back), sent in the long form of the run. Items 3 and 4 were the earlier rows. The found source `***` of items 5-12 cannot be written back."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import CMDS, cmd_refusal

ITEMS = [1, 2, 5, 6, 7, 8, 9, 10, 11, 12]


def mk(measure=True, mode="ADVanced"):
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    fake.state["MEASure"] = measure
    fake.state["MEASure:MODE"] = mode
    fake.state["MEASure:ADVanced:STATistics"] = False
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


@pytest.mark.parametrize("n", ITEMS)
def test_type_source1_and_enable_of_each_item_go_out_in_the_long_form_of_the_run(n):
    fake, s = mk()
    out = s.advanced_config([{"item": n, "type": "FREQ", "source1": "C2", "enabled": True}])
    assert fake.writes() == [f":MEASure:ADVanced:P{n}:TYPE FREQ", f":MEASure:ADVanced:P{n}:SOURce1 C2", f":MEASure:ADVanced:P{n} ON"]
    item = next(i for i in out["items"] if i["item"] == n)  # the items the call touched are read back
    assert item["enabled"] is True and item["type"] == "FREQ" and item["source1"] == "C2" and fake.errors == []
    s.advanced_config([{"item": n, "enabled": False}])
    assert fake.writes()[-1] == f":MEASure:ADVanced:P{n} OFF"


@pytest.mark.parametrize("n", [1, 2])
def test_items_1_and_2_can_be_switched_off_and_back_on_and_source1_c1_written_back(n):
    fake, s = mk()
    s.advanced_config([{"item": n, "enabled": False}])
    s.advanced_config([{"item": n, "type": "PKPK", "source1": "C1", "enabled": True}])
    assert fake.writes() == [f":MEASure:ADVanced:P{n} OFF", f":MEASure:ADVanced:P{n}:TYPE PKPK", f":MEASure:ADVanced:P{n}:SOURce1 C1", f":MEASure:ADVanced:P{n} ON"]


@pytest.mark.parametrize("n", [0, 13, 3.5, "x", True])
def test_item_numbers_outside_1_to_12_are_refused_with_nothing_sent(n):
    fake, s = mk()
    with pytest.raises((ValueError, NotAllowed, ScopeError, TypeError)):
        s.advanced_config([{"item": n, "enabled": True}])
    assert fake.writes() == []


@pytest.mark.parametrize("state", ["measurement off", "mode simple"])
def test_the_item_setters_are_refused_in_any_other_state_with_nothing_sent(state):
    fake, s = mk(measure=(state != "measurement off"), mode="SIMPle" if state == "mode simple" else "ADVanced")
    with pytest.raises(NotAllowed, match="advanced.other_state"):
        s.advanced_config([{"item": 5, "type": "FREQ", "source1": "C2", "enabled": True}])
    assert fake.writes() == []


def test_the_found_source_of_unused_items_cannot_be_written_back_and_the_tool_does_not_try():
    # 2026-12-10: `SOURce1 ***` answered -101 (Invalid character) twice; items 5-12 read C2 afterwards. The tool accepts channel sources only.
    fake, s = mk()
    for bad in ("***", "*", "NONE", ""):
        with pytest.raises((ValueError, NotAllowed, ScopeError)):
            s.advanced_config([{"item": 5, "source1": bad}])
    assert fake.writes() == []


def test_types_other_than_the_fifteen_and_a_second_source_stay_refused_on_the_new_items():
    fake, s = mk()
    for it in ({"item": 5, "type": "ALL"}, {"item": 1, "type": "CRMS"}, {"item": 9, "source2": "C2"}):
        with pytest.raises((NotAllowed, ValueError)):
            s.advanced_config([it])
    assert fake.writes() == []  # OVSP and ALL were written back as restores in the run: not added


def test_the_status_row_records_the_items_the_run_set_and_the_unrestorable_source():
    note = CMDS["advanced.config"][1]
    assert cmd_refusal("advanced.config") is None
    for needle in ("items 1 and 2 type FREQ", "items 5 to 12 type FREQ", "-101", "CANNOT be written back", "By extension, never sent: source1 C3 and C4"):
        assert needle in note, needle
    assert "items 1, 2 and 5-12 as setters" not in note

"""2026-12-10 live SPI data trigger sweep (22 pattern sets, one unit): any list of eight 0/1/X values is sent, upper-case X always.
The fake takes any list of DLENgth 0/1/X values (a test fixture beyond the observations; the unit's firing was observed, not modelled)."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope

# the 22 `:TRIGger:SPI:DATA` arguments of the sweep (fixed twelve, then the ten random ones of seed 1210), exactly as sent
SWEPT = ["0,0,0,0,0,0,0,0", "0,1,0,1,1,0,1,0", "1,1,1,1,0,0,0,0", "0,0,0,0,1,1,1,1", "1,0,0,0,0,0,0,1", "0,0,1,1,1,1,0,0",
         "1,X,X,X,X,X,X,X", "X,X,X,X,X,X,X,1", "1,X,0,X,0,X,0,X", "X,1,X,0,X,1,X,0", "1,0,1,0,X,X,X,X", "X,X,X,X,0,1,0,1",
         "0,1,0,0,1,0,0,0", "1,1,1,1,0,1,0,0", "0,0,0,0,0,1,1,0", "0,1,0,1,1,0,1,0", "1,1,0,1,0,1,0,1", "X,1,X,1,X,1,0,0",
         "1,0,0,X,X,X,0,1", "X,0,X,1,X,X,X,X", "X,0,X,X,X,X,0,X", "1,1,0,X,X,0,1,1"]


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    s.trigger_config(type="SPI")
    return fake, s


@pytest.mark.parametrize("arg", SWEPT)
def test_each_swept_pattern_goes_out_as_the_exact_wire_text(arg):
    fake, s = mk()
    s.trigger_config(settings={"data": arg})
    assert f":TRIGger:SPI:DATA {arg}" in fake.writes() and fake.spi_data_sent == [arg] and fake.spi_data == arg.split(",") and fake.errors == []


def test_the_swept_set_has_22_entries_and_mixed_x_and_fully_specified_patterns():
    assert len(SWEPT) == 22 and any("X" in a for a in SWEPT) and any("X" not in a for a in SWEPT)


def test_input_forms_become_the_same_upper_case_comma_list():
    for value in (["1", "x", "0", "x", "0", "x", "0", "x"], "1,x,0,x,0,x,0,x", "1x0x0x0x", "1,X,0,X,0,X,0,X", [1, "X", 0, "x", 0, "X", 0, "X"]):
        fake, s = mk()
        s.trigger_config(settings={"data": value})
        assert fake.spi_data_sent == ["1,X,0,X,0,X,0,X"], value
        assert not any("x" in c for c in fake.writes() if "SPI:DATA" in c)


def test_list_index_0_is_documented_as_the_first_bit_on_the_wire():
    fake, s = mk()
    out = s.trigger_config(settings={"data": "1,1,1,1,0,0,0,0"})
    assert any("list index 0 is the first bit on the wire" in n for n in out["notes"])
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for rel in ("docs/mcp-tools.md", "docs/protocol-notes.md", "src/siglent_sds2354xhd/mcp_server.py"):
        text = (root / rel).read_text().lower()
        assert "index 0" in text and "first bit on the wire" in text, rel


@pytest.mark.parametrize("value", ["", "1", "X", "0,1", "1,0,1,0,0,1,0", "1,0,1,0,0,1,0,1,0", "X,X,X,X,X,X,X,X,X", [0] * 16, []])
def test_a_list_of_any_other_length_is_refused_with_nothing_sent(value):
    fake, s = mk()
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError)):
        s.trigger_config(settings={"data": value})
    assert len(fake.writes()) == n and fake.spi_data_sent == []


@pytest.mark.parametrize("value", ["1,0,1,0,0,1,0,2", "1,0,1,0,0,1,0,H", "L,L,L,L,L,L,L,L", [True] * 8, "0xA5", "A5"])
def test_a_value_that_is_not_0_1_or_x_is_refused_with_nothing_sent(value):
    fake, s = mk()
    n = len(fake.writes())
    with pytest.raises((NotAllowed, ValueError)):
        s.trigger_config(settings={"data": value})
    assert len(fake.writes()) == n and fake.spi_data_sent == []


def test_the_state_gates_are_unchanged_for_a_new_pattern():
    # a dlength of the same call other than 8: refused before anything is sent
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    with pytest.raises(NotAllowed, match="other_state"):
        s.trigger_config(type="SPI", settings={"data": "0,1,0,0,1,0,0,0", "dlength": 16})
    assert fake.writes() == []
    # the unit reads DLENgth 16: refused before any write, nothing sent
    fake2, s2 = mk()
    fake2.generic[(("TRIGGER", ""), ("SPI", ""), ("DLENGTH", ""))] = "16"
    n = len(fake2.writes())
    with pytest.raises(NotAllowed, match="other_state"):
        s2.trigger_config(settings={"data": "X,0,X,1,X,X,X,X"})
    assert len(fake2.writes()) == n and fake2.spi_data_sent == []

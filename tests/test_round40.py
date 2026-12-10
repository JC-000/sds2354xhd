"""Round 40 fixes (R40-2): five gates that took the state from the call's own switch or mode write now read it back after that write; when the
unit accepts and ignores that one write, nothing dependent reaches the wire."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope


def mk():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ignoring(fake, prefix):
    """The unit accepts the command without error and does nothing."""
    orig = fake.respond
    fake.respond = lambda c: None if (c.startswith(prefix) and "?" not in c) else orig(c)


def decode_state(fake, decode=True, bus1=True, bus2=False):
    fake.state["DECode"] = decode
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON" if bus1 else "OFF"
    fake.generic[(("DECODE", ""), ("BUS", "2"))] = "ON" if bus2 else "OFF"


# (a) decode protocol and protocol settings in one call
def test_a_decode_protocol_write_that_is_ignored_stops_the_protocol_settings():
    fake, s = mk()
    decode_state(fake)
    ignoring(fake, ":DECode:BUS1:PROTocol")  # the bus keeps its protocol (IIC)
    with pytest.raises(ScopeError, match="does not read SPI") as e:
        s.decode_config(1, protocol="SPI", settings={"clkthreshold": 0.5})
    assert "Already written by this call" in str(e.value)
    assert not any(":SPI:" in c for c in fake.writes())


def test_a_decode_protocol_write_that_is_obeyed_still_sends_the_protocol_settings():
    fake, s = mk()
    decode_state(fake)
    out = s.decode_config(1, protocol="SPI", settings={"clkthreshold": 0.5})
    assert any(c.startswith(":DECode:BUS1:SPI:CLKThreshold") for c in fake.writes()) and out["applied"] is True


# (b) bus 2 switch and list view after this call's own decode switch
def test_a_decode_switch_that_is_ignored_stops_the_bus_2_switch():
    fake, s = mk()
    decode_state(fake, decode=False, bus1=True)
    ignoring(fake, ":DEC ON")
    with pytest.raises(NotAllowed, match="Already written by this call: :DEC ON"):
        s.decode_config(2, enabled=True, decode_enabled=True)
    assert fake.writes() == [":DEC ON"]


def test_a_decode_switch_that_is_ignored_stops_the_list_view():
    fake, s = mk()
    decode_state(fake, decode=False, bus1=True)
    ignoring(fake, ":DEC ON")
    with pytest.raises(NotAllowed, match="Already written by this call: :DEC ON"):
        s.decode_config(1, decode_enabled=True, list_view="D1")
    assert fake.writes() == [":DEC ON"]
    fake2, s2 = mk()
    decode_state(fake2, decode=False, bus1=True)
    s2.decode_config(1, decode_enabled=True, list_view="D1")
    assert ":DEC:LIST D1" in fake2.writes()


# (c) threshold triple with a threshold type change
@pytest.mark.parametrize("ignore", [False, True])
def test_a_threshold_triple_is_refused_with_a_threshold_type_change_in_the_same_call(ignore):
    fake, s = mk()
    if ignore:
        ignoring(fake, ":MEAS:THR:TYPE")
    with pytest.raises(NotAllowed, match="same call"):
        s.area_config("measure_setup", settings={"threshold_type": "ABSolute", "threshold_absolute": [2, 1, 0.5]})
    assert fake.writes() == []


# (d) mask options and history play with the switch in the same call
@pytest.mark.parametrize("area,settings,prefix,dependent", [
    ("mask_test", {"idisplay": True}, ":MTES ON", ":MTESt:IDISplay"),
    ("history", {"play": "FORWards"}, ":HISTory ON", ":HISTory:PLAY"),
])
def test_a_switch_that_is_ignored_stops_mask_options_and_history_play(area, settings, prefix, dependent):
    fake, s = mk()
    ignoring(fake, prefix)
    with pytest.raises(NotAllowed, match=f"Already written by this call: {prefix}"):
        s.area_config(area, settings=settings, enabled=True)
    assert fake.writes() == [prefix]
    assert not any(c.upper().startswith(dependent.upper()) for c in fake.writes())


@pytest.mark.parametrize("area,settings,dependent", [
    ("mask_test", {"idisplay": True}, ":MTESt:IDISplay"), ("history", {"play": "FORWards"}, ":HISTory:PLAY")])
def test_the_obeyed_switch_still_lets_mask_options_and_history_play_go_out(area, settings, dependent):
    fake, s = mk()
    s.area_config(area, settings=settings, enabled=True)
    assert any(c.upper().startswith(dependent.upper()) for c in fake.writes())


# (e) math settings with the function switch in the same call
def test_a_math_switch_that_is_ignored_stops_the_settings_of_f2():
    fake, s = mk()
    fake.respond(":FUNCtion2:OPERation ADD")
    ignoring(fake, ":FUNC2 ON")
    with pytest.raises(ScopeError, match="Already written by this call: :FUNC2 ON"):
        s.math_config(2, settings={"source1": "C2"}, enabled=True)
    assert fake.writes() == [":FUNC2 ON"]


def test_the_obeyed_math_switch_still_lets_the_settings_go_out():
    fake, s = mk()
    fake.respond(":FUNCtion2:OPERation ADD")
    s.math_config(2, settings={"source1": "C2"}, enabled=True)
    assert any(c.startswith(":FUNCtion2:SOURce1") for c in fake.writes())

"""Round 39 fixes: every setter is sent only in the state it was observed in, the state read by the driver itself (after the call's own
switches where the call makes them); each refusal puts nothing on the wire (or says exactly what was written), each observed state works."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import OBSERVED_VALUES, cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ignoring(fake, prefix):
    """The unit accepts the command without error and does nothing (as it does for several settings in the wrong state)."""
    orig = fake.respond
    fake.respond = lambda c: None if c.startswith(prefix) else orig(c)


def decode_state(fake, decode=True, bus1=True, bus2=False):
    fake.state["DECode"] = decode
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON" if bus1 else "OFF"
    fake.generic[(("DECODE", ""), ("BUS", "2"))] = "ON" if bus2 else "OFF"


# ------------------------------------------------------------------------------------------------------------- R39-1 decode
@pytest.mark.parametrize("name,state,bus,kw", [
    ("A bus 2 off", dict(decode=True, bus1=True, bus2=False), 2, dict(protocol="SPI")),
    ("B bus 2 switched on while decode is switched off", dict(decode=True, bus1=True, bus2=False), 2,
     dict(enabled=True, protocol="SPI", decode_enabled=False)),
    ("C decode off, settings", dict(decode=False, bus1=True), 1, dict(settings={"sclthreshold": 0.2})),
    ("C2 decode off and switched off again, settings", dict(decode=False, bus1=True), 1, dict(settings={"sclthreshold": 0.2}, decode_enabled=False)),
    ("C3 decode on, settings with decode switched off in the call", dict(decode=True, bus1=True), 1,
     dict(settings={"sclthreshold": 0.2}, decode_enabled=False)),
    ("D decode off, bus switched on in the call, settings", dict(decode=False, bus1=False), 1, dict(enabled=True, settings={"sclthreshold": 0.2})),
    ("V5 decode and bus 1 off, protocol", dict(decode=False, bus1=False), 1, dict(protocol="SPI")),
    ("E bus 1 off, protocol", dict(decode=True, bus1=False), 1, dict(protocol="SPI")),
    ("F bus 1 off, format", dict(decode=True, bus1=False), 1, dict(format="HEX")),
    ("G bus 2 protocol with decode off", dict(decode=False, bus1=False, bus2=True), 2, dict(protocol="SPI")),  # (2026-12-10: bus 1 is not gated)
    ("H bus switched off in the call, with settings", dict(decode=True, bus1=True), 1, dict(enabled=False, settings={"sclthreshold": 0.2})),
])
def test_decode_protocol_format_and_settings_are_refused_unless_decode_and_that_bus_are_on_with_nothing_sent(name, state, bus, kw):
    fake, s = mk()
    decode_state(fake, **state)
    with pytest.raises(ScopeError, match="other_state|unverified|is off"):  # NotAllowed, or the older "bus is off" refusal
        s.decode_config(bus, **kw)
    assert fake.writes() == [], name


def test_decode_with_decode_and_the_bus_on_still_sends_protocol_and_settings_and_bus_2_with_bus_1_on():
    fake, s = mk()
    decode_state(fake)
    out = s.decode_config(1, protocol="SPI", settings={"clkthreshold": 0.5})
    assert ":DECode:BUS1:PROTocol SPI" in fake.writes() and any(c.startswith(":DECode:BUS1:SPI:CLKThreshold") for c in fake.writes())
    assert out["applied"] is True
    decode_state(fake, bus2=True)
    s.decode_config(2, protocol="SPI")
    assert ":DECode:BUS2:PROTocol SPI" in fake.writes()


def test_decode_state_is_read_again_after_the_calls_own_switches_and_the_refusal_lists_what_was_written():
    fake, s = mk()
    decode_state(fake, decode=False, bus1=False)
    ignoring(fake, ":DEC ON")  # accepted and ignored: decode still reads OFF after the call's own write
    with pytest.raises(NotAllowed, match="Already written by this call: :DEC ON, :DEC:BUS1 ON") as e:
        s.decode_config(1, enabled=True, decode_enabled=True, protocol="SPI")
    assert "not sent" in str(e.value)
    assert fake.writes() == [":DEC ON", ":DEC:BUS1 ON"]  # the switches only: no protocol write


# --------------------------------------------------------------------------------------------------- R39-2 totalizer reset
def counter_totalizer(s, fake, mode="TOTalizer", on=True):
    s.set_counter(enabled=on)
    fake.respond(f":COUN:MODE {mode}")


def test_the_totalizer_reset_sends_the_bare_command_that_was_observed_and_nothing_else():
    fake, s = mk()
    counter_totalizer(s, fake)
    n = len(fake.writes())
    out = s.area_config("counter", settings={"totalizer_reset": True})
    assert fake.writes()[n:] == [":COUNter:TOTalizer:RESet"] and fake.errors == [] and fake.totalizer_resets == 1
    assert out["totalizer_reset_sent"] is True


def test_the_totalizer_reset_through_the_group_engine_is_refused_it_would_carry_an_argument_never_sent():
    fake, s = mk()
    counter_totalizer(s, fake)
    for arg in ("1", "ON", "RESet"):
        with pytest.raises(NotAllowed, match="unverified"):
            s._plan("counter", {"totalizer_reset": arg})
    assert setter_status("counter", "totalizer_reset") == "unverified"
    with pytest.raises(ValueError):
        s.area_config("counter", settings={"totalizer_reset": False})
    assert fake.writes()[-1:] != [":COUNter:TOTalizer:RESet"]


# --------------------------------------------------------------------------------------------- R39-6 totalizer and strategy
@pytest.mark.parametrize("mode,on", [("FREQuency", True), ("PERiod", True), ("TOTalizer", False)])
@pytest.mark.parametrize("settings", [{"totalizer_slope": "FALLing"}, {"totalizer_gate": True}, {"totalizer_gate_level": 0.5}, {"totalizer_reset": True}])
def test_totalizer_fields_and_the_reset_need_the_counter_on_and_mode_totalizer(settings, mode, on):
    fake, s = mk()
    s.set_counter(enabled=True)
    fake.respond(f":COUN:MODE {mode}")
    if not on:
        fake.respond(":COUN OFF")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("counter", settings=settings)
    assert len(fake.writes()) == n


def test_totalizer_fields_are_refused_together_with_a_mode_change_or_a_switch_in_the_same_call():
    fake, s = mk()
    counter_totalizer(s, fake)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="same call"):
        s.area_config("counter", settings={"mode": "TOTalizer", "totalizer_slope": "FALLing"})
    assert len(fake.writes()) == n


def test_strategy_base_and_top_need_the_strategy_manual_read_just_before():
    fake, s = mk()
    for settings in ({"astrategy_base": "MIN"}, {"astrategy_top": "MAX"}):
        with pytest.raises(NotAllowed, match="unverified"):
            s.area_config("measure_setup", settings=settings)  # strategy AUTO
    assert fake.writes() == []
    s.area_config("measure_setup", settings={"astrategy": "MANual"})
    out = s.area_config("measure_setup", settings={"astrategy_base": "MIN", "astrategy_top": "MAX"})
    assert out["applied"] is True


def test_strategy_base_with_a_strategy_write_in_the_same_call_is_sent_only_after_the_strategy_reads_manual():
    fake, s = mk()
    ignoring(fake, ":MEASure:ASTRategy ")  # the strategy write is ignored: it still reads AUTO
    with pytest.raises(NotAllowed, match="strategy write WAS sent") as e:
        s.area_config("measure_setup", settings={"astrategy": "MANual", "astrategy_base": "MIN"})
    assert "not sent" in str(e.value)
    assert not any("BASE" in c.upper() for c in fake.writes())


# --------------------------------------------------------------------------------------------- R39-12 measurement setup rows
@pytest.mark.parametrize("settings", [{"mode": "ADVanced"}, {"astrategy": "MANual"}, {"threshold_percent": [80, 50, 20]}])
def test_measurement_setup_rows_need_measurement_off_read_just_before(settings):
    fake, s = mk()
    fake.state["MEASure"] = True
    with pytest.raises(NotAllowed, match="measure.setup.other_state"):
        s.area_config("measure_setup", settings=settings)
    assert fake.writes() == []
    fake.state["MEASure"] = False
    assert s.area_config("measure_setup", settings=settings)["applied"] is True


def test_advanced_style_needs_measurement_off():
    fake, s = mk()
    fake.state["MEASure"] = True
    with pytest.raises(NotAllowed, match="measure.setup.other_state"):
        s.advanced_config(settings={"style": "M2"})
    assert fake.writes() == []
    fake.state["MEASure"] = False
    s.advanced_config(settings={"style": "M2"})
    assert any("STYLe M2" in c for c in fake.writes())


# ------------------------------------------------------------------------------------------------ R39-3 pattern/delay levels
@pytest.mark.parametrize("gtype", ["PATTern", "DELay"])
def test_pattern_and_delay_levels_are_sent_for_c1_only(gtype):
    fake, s = mk()
    s.trigger_config(type=gtype, settings={"level": "C1,1.5"})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.trigger_config(type=gtype, settings={"level": "C2,1.0"})
    assert len(fake.writes()) == n
    assert "C1" in cmd_refusal("trigger.level.other_channel") and "unverified" in cmd_refusal("trigger.level.other_channel")


# ------------------------------------------------------------------------------------------------------ R39-5 filter frequencies
@pytest.mark.parametrize("ftype", ["LPASs", "HPASs", "BPASs", "BREJect"])
@pytest.mark.parametrize("key,under", [("filter_lfrequency", "LPASs"), ("filter_hfrequency", "BPASs")])
def test_filter_frequencies_are_sent_only_under_the_filter_type_they_were_set_under(ftype, key, under):
    fake, s = mk()
    fake.respond(":FUNCtion1 ON")
    fake.respond(":FUNCtion1:OPERation FILTer")
    fake.respond(f":FUNCtion1:FILTer:TYPe {ftype}")
    if ftype == under:
        out = s.math_config(1, settings={key: 5e7})
        assert any(c.startswith(f":FUNCtion1:FILTer:{'LFRequency' if key == 'filter_lfrequency' else 'HFRequency'} ") for c in fake.writes())
        assert out["applied"] is True
    else:
        with pytest.raises(NotAllowed, match="unverified"):
            s.math_config(1, settings={key: 5e7})
        assert fake.writes() == []


def test_a_filter_frequency_is_refused_together_with_a_filter_type_operation_or_switch_change():
    fake, s = mk()
    fake.state["FUNCtion1"] = True
    fake.state["FUNCtion1:OPERation"] = "FILTer"
    for kw in ({"settings": {"filter_type": "BPASs", "filter_hfrequency": 5e7}}, {"settings": {"operation": "FILTer", "filter_lfrequency": 1e7}},
               {"settings": {"filter_lfrequency": 1e7}, "enabled": True}):
        with pytest.raises(NotAllowed, match="same call"):
            s.math_config(1, **kw)
    assert fake.writes() == []


# ------------------------------------------------------------------------------------------- R39-8 cursors and math, R39-9
def test_cursor_dependent_settings_are_judged_on_the_mode_read_back_after_the_mode_write():
    fake, s = mk()
    fake.state["CURSor"] = True
    ignoring(fake, ":CURS:MODE ")  # TRACk ignored: the mode still reads MANual,X
    with pytest.raises(NotAllowed, match="WERE sent") as e:
        s.cursor_config(mode="TRACk", source2="C2")
    assert ":CURS:MODE TRACk" in str(e.value)
    assert fake.writes() == [":CURS:MODE TRACk"]  # the mode write only: no source write


def test_cursor_dependent_settings_still_go_out_when_the_mode_reads_back_as_written():
    fake, s = mk()
    fake.state["CURSor"] = True
    s.cursor_config(mode="TRACk", source1="C1", source2="C2")
    assert ":CURS:SOUR2 C2" in fake.writes()


def f_on(fake, n, op="ADD"):
    fake.respond(f":FUNCtion{n} ON")
    fake.respond(f":FUNCtion{n}:OPERation {op}")
    fake.state["CHANnel2:SWITch"] = True


@pytest.mark.parametrize("n", [2, 3, 4])
@pytest.mark.parametrize("cur", ["FFT", "SUBTract", "FILTer"])
def test_f2_to_f4_operation_add_over_another_operation_is_sent_since_the_1210_sweep(n, cur):
    # 2026-12-10: all 22 operations were set on F2, F3 and F4 with the function ON and read back equal, so ADD over any operation is no longer refused
    fake, s = mk()
    f_on(fake, n, cur)
    out = s.math_config(n, settings={"operation": "ADD"})
    assert fake.writes() == [f":FUNCtion{n}:OPERation ADD"] and out["applied"] is True and out["operation"] == "ADD"


@pytest.mark.parametrize("n", [2, 3, 4])
def test_f2_to_f4_operation_add_over_add_is_the_observed_same_value_write(n):
    fake, s = mk()
    f_on(fake, n, "ADD")
    out = s.math_config(n, settings={"operation": "ADD"})
    assert fake.writes() == [f":FUNCtion{n}:OPERation ADD"] and out["applied"] is True


def test_f2_split_path_does_not_send_source1_when_the_operation_read_back_is_not_add():
    fake, s = mk()
    f_on(fake, 2, "ADD")
    real = fake.write

    def write(cmd, *a, **k):
        real(cmd, *a, **k)
        if "OPERation ADD" in cmd:
            fake.respond(":FUNCtion2:OPERation FFT")  # the unit ends in another operation

    fake.write = write
    with pytest.raises(NotAllowed, match="operation write WAS sent"):
        s.math_config(2, settings={"operation": "ADD", "source1": "C2"})
    assert fake.writes() == [":FUNCtion2:OPERation ADD"]


# ------------------------------------------------------------------------------------------------------------------ R39-11
@pytest.mark.parametrize("gname,key,seen,other", [("decode.uart", "baud", ("19200", "9600"), "4800"), ("decode.uart", "stop", ("2", "1"), "1.5"),
                                                  ("function", "fft_mode", ("MAXHold", "NORMal"), "AVERage"),
                                                  ("function", "fft_points", ("1M", "2M"), "4M")])
def test_free_text_rows_have_observed_value_lists(gname, key, seen, other):
    assert set(OBSERVED_VALUES[(gname, key)]) == set(seen)
    fake, s = mk()
    decode_state(fake)
    fake.state["FUNCtion1"] = True
    fake.state["FUNCtion1:OPERation"] = "FFT"
    call = (lambda v: s.decode_config(1, protocol="UART", settings={key: v})) if gname == "decode.uart" else (lambda v: s.math_config(1, settings={key: v}))
    with pytest.raises(NotAllowed, match="only .* were set and read back"):
        call(other)
    assert not any(other in c for c in fake.writes())

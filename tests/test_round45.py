"""Round 45 findings (review-round45): `reach` dead ends, the search and interval limit order, reads before the first write, `applied` for text kinds and the decode
threshold tolerance, refusals that name every write, the source-first order restricted to the types that were seen to need it, and the fake's report-only clamp.
Every state the fake takes from an observation is labelled in fake_scope.py."""

import asyncio
from contextlib import contextmanager

import pytest

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd import groups
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.groups import group
from siglent_sds2354xhd.scope import Scope

NOISE = (":SYST:ERR?", "*IDN?", "*ESR?")


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ignore(fake, *prefixes):
    """The unit accepts these writes without error and ignores them."""
    orig = fake.respond

    def respond(text):
        if any(text.upper().startswith(p.upper()) for p in prefixes) and "?" not in text.split(" ")[0]:
            return None
        return orig(text)

    fake.respond = respond


def mkm(measure, mode):
    fake, s = mk()
    fake.state["MEASure"] = measure
    fake.state["MEASure:MODE"] = mode
    return fake, s


def gen(fake, *names, value):
    fake.generic[tuple((n, "") for n in names)] = value


# ======================================================================================================== R45-1 reach
def test_r45_1_enter_from_on_simple_sends_only_the_mode_step():
    fake, s = mkm(True, "SIMPle")
    out = s.advanced_reach("enter")
    assert fake.writes() == [":MEASure:MODE ADVanced"] and out["sent"] == [":MEASure:MODE ADVanced"]
    assert fake.state["MEASure"] is True and fake.state["MEASure:MODE"] == "ADVanced"


def test_r45_1_leave_from_on_simple_sends_only_the_off_step():
    fake, s = mkm(True, "SIMPle")
    out = s.advanced_reach("leave")
    assert fake.writes() == [":MEASure OFF"] and out["sent"] == [":MEASure OFF"] and out["measure_enabled"] is False
    assert fake.state["MEASure"] is False and fake.state["MEASure:MODE"] == "SIMPle"


def test_r45_1_leave_from_off_advanced_sends_only_the_mode_step():
    fake, s = mkm(False, "ADVanced")
    out = s.advanced_reach("leave")
    assert fake.writes() == [":MEASure:MODE SIMPle"] and out["sent"] == [":MEASure:MODE SIMPle"]


@pytest.mark.parametrize("direction,measure,mode", [("enter", True, "ADVanced"), ("leave", False, "SIMPle")])
def test_r45_1_already_there_sends_nothing(direction, measure, mode):
    fake, s = mkm(measure, mode)
    out = s.advanced_reach(direction)
    assert fake.writes() == [] and out["sent"] == [] and "already" in out["note"]


def test_r45_1_enter_from_off_advanced_is_still_refused_with_nothing_sent():
    fake, s = mkm(False, "ADVanced")  # `:MEASure ON` was only ever sent with mode SIMPle
    with pytest.raises(NotAllowed, match="nothing was sent"):
        s.advanced_reach("enter")
    assert fake.writes() == []


@pytest.mark.parametrize("measure,mode", [(False, "SIMPle"), (False, "ADVanced"), (True, "SIMPle"), (True, "ADVanced")])
def test_r45_1_no_state_is_a_dead_end(measure, mode):
    """From every state of the two switches the tools reach OFF/SIMPle, and from there ON/ADVanced."""
    fake, s = mkm(measure, mode)
    s.advanced_reach("leave")
    assert fake.state["MEASure"] is False and fake.state["MEASure:MODE"] == "SIMPle"
    s.advanced_reach("enter")
    assert fake.state["MEASure"] is True and fake.state["MEASure:MODE"] == "ADVanced"


def test_r45_1_a_mode_write_the_unit_ignores_leaves_a_state_the_tools_can_leave_and_the_error_says_what_is_written_and_read():
    fake, s = mkm(False, "SIMPle")
    ignore(fake, ":MEASure:MODE")
    with pytest.raises(ScopeError) as ei:
        s.advanced_reach("enter")
    msg = str(ei.value)
    assert "Written by this call, in order: :MEASure ON, :MEASure:MODE ADVanced" in msg and "now reads measurement ON and mode 'SIMPle'" in msg
    assert fake.state["MEASure"] is True and fake.state["MEASure:MODE"] == "SIMPle"
    fake.respond = FakeScope.respond.__get__(fake)  # the unit takes the writes again
    s.advanced_reach("leave")  # from ON/SIMPle: only the OFF step
    assert fake.state["MEASure"] is False
    s.advanced_reach("enter")
    assert fake.state["MEASure"] is True and fake.state["MEASure:MODE"] == "ADVanced"


def test_r45_1_an_off_write_the_unit_ignores_names_the_state():
    fake, s = mkm(True, "ADVanced")
    ignore(fake, ":MEASure OFF")
    with pytest.raises(ScopeError) as ei:
        s.advanced_reach("leave")
    assert "Written by this call, in order: :MEASure:MODE SIMPle, :MEASure OFF" in str(ei.value) and "measurement ON and mode 'SIMPle'" in str(ei.value)


@pytest.fixture
def tool_fake(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        fake.advance(10)
        yield Scope(fake, sleep=lambda s: None, wallclock=fake.now, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake


def test_r45_1_through_the_tool_from_on_simple(tool_fake):
    tool_fake.state["MEASure"] = True
    asyncio.run(srv.mcp.call_tool("sds_measure_advanced", {"reach": "enter"}))
    assert tool_fake.writes() == [":MEASure:MODE ADVanced"]


# ================================================================================================ R45-2 search limits
def search_on(fake_s, mode="SLOPe"):
    fake, s = fake_s
    s.area_config("search", settings={"mode": mode}, enabled=True)
    return fake, s


def test_r45_2_search_down_move_under_inner_is_refused_with_nothing_written_and_says_the_way():
    fake, s = search_on(mk())
    for c in (":SEARch:SLOPe:LIMit INNer", ":SEARch:SLOPe:TUPPer 1.10E-03", ":SEARch:SLOPe:TLOWer 9.00E-04"):
        s.write(c)
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="GREATerthan") as ei:
        s.area_config("search", {"mode_settings": {"tupper": 5e-5, "tlower": 1e-5}})
    assert "Nothing of the time fields was sent" in str(ei.value) and fake.writes()[w0:] == []


def test_r45_2_search_down_move_with_a_limit_in_the_call_is_refused_before_the_limit_write():
    fake, s = search_on(mk())
    for c in (":SEARch:SLOPe:LIMit INNer", ":SEARch:SLOPe:TUPPer 1.10E-03", ":SEARch:SLOPe:TLOWer 9.00E-04"):
        s.write(c)
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed):
        s.area_config("search", {"mode_settings": {"limit": "OUTer", "tupper": 5e-5, "tlower": 1e-5}})
    assert fake.writes()[w0:] == []


def test_r45_2_search_up_move_writes_tupper_first_and_both_apply():
    fake, s = search_on(mk())
    for c in (":SEARch:SLOPe:LIMit INNer", ":SEARch:SLOPe:TUPPer 1.10E-03", ":SEARch:SLOPe:TLOWer 9.00E-04"):
        s.write(c)
    w0 = len(fake.writes())
    out = s.area_config("search", {"mode_settings": {"tupper": 4e-3, "tlower": 2e-3}})
    sent = [c.split()[0] for c in fake.writes()[w0:]]
    assert sent == [":SEARch:SLOPe:TUPPer", ":SEARch:SLOPe:TLOWer"]
    assert out["applied"] is True


def test_r45_2_the_search_tlower_judgement_is_after_the_writes_when_the_call_switches_search_on_or_changes_the_mode_r45_12():
    fake, s = search_on(mk(), "RUNT")
    s.area_config("search", settings={"mode": "SLOPe"})
    for c in (":SEARch:SLOPe:LIMit INNer", ":SEARch:SLOPe:TUPPer 1.10E-03", ":SEARch:SLOPe:TLOWer 9.00E-04"):
        s.write(c)
    s.area_config("search", settings={"mode": "RUNT"})
    n0 = len(fake.commands())
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):  # R46-2: refused up front instead of writing MODE and LIMit first
        s.area_config("search", {"mode": "SLOPe", "mode_settings": {"limit": "INNer", "tupper": 5e-5}})
    cmds = fake.commands()[n0:]
    assert fake.writes()[w0:] == []
    assert not any("TLOWer?" in c or "TLOW?" in c.upper() for c in cmds), cmds  # the stored partner is not read under the old mode (R45-12)


# ============================================================================== R45-3 reads before the type write
def test_r45_3_interval_limit_read_before_the_type_write_decides_the_refusal_with_nothing_sent():
    fake, s = mk()
    gen(fake, "TRIGGER", "INTERVAL", "LIMIT", value="LESSthan")
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent") as ei:
        s.trigger_config(type="INTerval", settings={"tupper": 2e-3})
    assert "LESSthan" in str(ei.value) and fake.writes()[w0:] == []
    assert fake.state["TRIGger:TYPE"].upper().startswith("EDGE")


def test_r45_3_holdoff_mode_is_read_before_the_type_write_too():
    fake, s = mk()
    gen(fake, "TRIGGER", "WINDOW", "HOLDOFF", value="OFF")
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.trigger_config(type="WINDow", settings={"hldevent": 2})
    assert fake.writes()[w0:] == []


def test_r45_3_a_partner_source_refusal_is_before_the_type_write():
    fake, s = mk()
    s.trigger_config(type="QUALified", settings={"qsource": "C3"})
    s.trigger_config(type="EDGE")
    w0 = len(fake.writes())
    with pytest.raises(ScopeError, match="Nothing was sent"):
        s.trigger_config(type="QUALified", settings={"esource": "C3"})
    assert fake.writes()[w0:] == []


# ============================================================================================= R45-4 applied, text kinds
@pytest.mark.parametrize("call,prefix", [
    (lambda s: s.trigger_config(type="UART", settings={"stop": "2"}), ":TRIGger:UART:STOP"),
    (lambda s: s.trigger_config(type="SPI", settings={"cstype": "CS"}), ":TRIGger:SPI:CSTYpe"),
    (lambda s: s.area_config("display", {"persistence": "5S"}), ":DISPlay:PERSistence"),
    (lambda s: s.trigger_config(type="CAN", settings={"baud": "50kbps"}), ":TRIGger:CAN:BAUD"),
])
def test_r45_4_a_text_write_the_unit_ignored_is_not_applied(call, prefix):
    fake, s = mk()
    ignore(fake, prefix)
    out = call(s)
    assert out["applied"] is False and any("NOT applied" in n for n in out["notes"]), out


def test_r45_4_a_text_write_that_took_effect_is_applied():
    fake, s = mk()
    out = s.trigger_config(type="UART", settings={"stop": "2", "baud": "19200"})
    assert out["applied"] is True


@pytest.mark.parametrize("want,got,same", [
    ("9600", "9600bps", True), ("9600bps", "9600", True), ("EQUAL", "EQUal", True), ("10K", "10k", True), ("1", "1.0", True), ('"F1"', "F1", True),
    ("100kbps", "50kbps", False), ("2", "1", False), ("100000", "50kbps", False), ("1S", "OFF", False),
])
def test_r45_4_text_comparison_in_the_units_spelling(want, got, same):
    fake, s = mk()
    verdict, _note = s._gcompare("trigger.uart", "baud", want, got)
    assert (verdict == "same") is same


def test_r45_4_a_read_back_that_does_not_parse_is_null_not_true():
    fake, s = mk()
    s.trigger_config(type="EDGE")
    orig = fake.respond

    def respond(text):
        if text.upper().startswith(":TRIGGER:EDGE:LEVEL?"):
            return b"****\n"
        return orig(text)

    fake.respond = respond
    out = s.trigger_config(settings={"level": 0.5})
    assert out["applied_detail"]["level"] is None and out["applied"] is None
    assert any("cannot be told" in n for n in out["notes"])


def test_r45_4_triples_are_compared_element_wise():
    fake, s = mk()
    assert s._gcompare("measure", "threshold_absolute", "0.5,0.3,0.1", [0.5, 0.3, 0.1])[0] == "same"
    assert s._gcompare("measure", "threshold_absolute", "0.5,0.3,0.1", [0.5, 0.3, 0.2])[0] == "differs"
    assert s._gcompare("measure", "threshold_percent", "80,45,10", [80.0, 45.0, 10.0])[0] == "same"
    assert s._gcompare("measure", "threshold_percent", "80,45,10", ["x"])[0] == "unknown"


# ============================================================================================ R45-5 threshold tolerance
def decode_threshold(start, want, ignored=False, neighbour=False):
    fake, s = mk()
    s.decode_config(2, decode_enabled=True, enabled=True, protocol="CAN", settings={"threshold": start})
    if ignored:
        ignore(fake, ":DECode:BUS2:CAN:THReshold")
    if neighbour:
        orig = fake.respond

        def respond(text):
            if text.upper().startswith(":DECODE:BUS2:CAN:THRESHOLD ") and "?" not in text.split(" ")[0]:
                return orig(":DECode:BUS2:CAN:THReshold 4.1667E-01")
            return orig(text)

        fake.respond = respond
    return s.decode_config(2, settings={"threshold": want})


def test_r45_5_an_ignored_threshold_write_one_step_away_is_not_applied():
    out = decode_threshold(25 / 60, 26 / 60, ignored=True)  # a value the unit stores exactly, ignored
    assert out["applied_detail"]["threshold"] is False and out["applied"] is False


def test_r45_5_the_neighbour_step_is_not_the_request():
    out = decode_threshold(0.30, 26 / 60, neighbour=True)
    assert out["applied_detail"]["threshold"] is False and out["applied"] is False


def test_r45_5_a_write_within_half_a_step_of_what_was_there_cannot_be_told_and_the_call_is_not_applied_true():
    out = decode_threshold(0.41, 0.41, ignored=True)  # reads 0.417 before and after
    assert out["applied_detail"]["threshold"] is None and out["applied"] is None
    assert any("cannot be told" in n for n in out["notes"])


def test_r45_5_the_observed_offsets_are_still_applied():
    out = decode_threshold(0.30, 0.41)  # the unit stores 0.417 for 0.41 (2026-12-10)
    assert out["applied_detail"]["threshold"] is True and out["applied"] is True


def test_r45_5_the_tolerance_is_half_a_step_plus_the_digit_of_the_read_back():
    assert groups.THRESHOLD_TOLERANCE_V == pytest.approx(0.5 / 60 + 0.0005)
    assert 0.0067 < groups.THRESHOLD_TOLERANCE_V < 1 / 60


# ======================================================================================== R45-6 refusal names every write
def test_r45_6_after_two_gate_writes_the_refusal_names_both_in_order():
    fake, s = mk()
    s.trigger_config(type="RUNT")
    ignore(fake, ":TRIGger:RUNT:HOLDoff ")
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed) as ei:
        s.trigger_config(settings={"limit": "GREATerthan", "tlower": 1e-6, "holdoff": "EVENts", "hldevent": 2})
    msg = str(ei.value)
    assert "Written by this call, in order: the limit write, the hold-off mode write" in msg, msg
    assert [c.split()[0] for c in fake.writes()[w0:]] == [":TRIGger:RUNT:LIMit", ":TRIGger:RUNT:HOLDoff"]


def test_r45_6_the_type_write_is_named_too():
    fake, s = mk()
    ignore(fake, ":TRIGger:RUNT:LIMit ")
    with pytest.raises(NotAllowed) as ei:
        s.trigger_config(type="RUNT", settings={"limit": "GREATerthan", "tlower": 1e-6})
    assert "the `:TRIG:TYPE` write, the limit write" in str(ei.value)


# =========================================================== R45-8 interval limits in one call, order from the stored values
def interval_inner(stored_l, stored_u, raw=False):
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer"})
    if raw:  # a stored pair the tools cannot make (the 2026-12-09 15:23:27 state, reached there with the limit switched in between)
        s.write(f":TRIGger:INTerval:TLOWer {stored_l:.3E}")
        s.write(f":TRIGger:INTerval:TUPPer {stored_u:.3E}")
        return fake, s
    s.trigger_config(settings={"tupper": stored_u})
    s.trigger_config(settings={"tlower": stored_l})
    return fake, s


def test_r45_8_down_move_writes_the_lower_limit_first_and_both_apply():
    fake, s = interval_inner(9e-4, 1.1e-3)
    w0 = len(fake.writes())
    out = s.trigger_config(settings={"tupper": 5e-5, "tlower": 1e-5})
    assert [c.split()[0] for c in fake.writes()[w0:]] == [":TRIGger:INTerval:TLOWer", ":TRIGger:INTerval:TUPPer"]
    assert out["applied_detail"] == {"tlower": True, "tupper": True} and out["applied"] is True


def test_r45_8_up_move_writes_the_upper_limit_first():
    fake, s = interval_inner(1e-4, 2e-4)
    w0 = len(fake.writes())
    out = s.trigger_config(settings={"tupper": 4e-3, "tlower": 3e-3})
    assert [c.split()[0] for c in fake.writes()[w0:]] == [":TRIGger:INTerval:TUPPer", ":TRIGger:INTerval:TLOWer"]
    assert out["applied"] is True


def test_r45_8_the_fake_clamp_is_report_only_as_the_2026_12_09_log_shows():
    fake, s = interval_inner(2e-3, 4e-4, raw=True)  # the 15:23:27 state: tlower 2E-3 over tupper 4E-4 (stored out of order)
    s.write(":TRIGger:INTerval:TUPPer 1.1E-3")
    assert float(s.query(":TRIGger:INTerval:TUPPer?")) == pytest.approx(2.02e-3)  # reported clamped
    s.write(":TRIGger:INTerval:TLOWer 9E-4")
    assert float(s.query(":TRIGger:INTerval:TUPPer?")) == pytest.approx(1.1e-3)  # the raw value was stored: 15:23:28 read 1.10E-03


def test_r45_8_the_order_follows_the_stored_values_as_the_unit_reports_them():
    # under INNer the unit REPORTS a raw tupper below the stored tlower clamped (2.02E-03 here), so the reported pair is in order and a down move goes tlower first
    fake, s = interval_inner(2e-3, 4e-4, raw=True)
    w0 = len(fake.writes())
    out = s.trigger_config(settings={"tupper": 1.1e-3, "tlower": 9e-4})
    assert [c.split()[0] for c in fake.writes()[w0:]] == [":TRIGger:INTerval:TLOWer", ":TRIGger:INTerval:TUPPer"]
    assert out["applied"] is True
    # a reported pair that is itself out of order (no tool can make it) goes tupper first, the order on record at 15:23:27
    fake2, s2 = interval_inner(1e-3, 2e-3)
    s2.write(":TRIGger:INTerval:LIMit LESSthan")
    assert s2._pair_write_order("trigger.interval", {"tupper": 5e-4, "tlower": 1e-4}) == "tlower"
    orig = s2._gread
    s2._gread = lambda *a, **k: {"tlower": 2e-3, "tupper": 4e-4}
    assert s2._pair_write_order("trigger.interval", {"tupper": 1.1e-3, "tlower": 9e-4}) == "tupper"
    s2._gread = orig


# ====================================================================================== R45-9 source-first only where seen
@pytest.mark.parametrize("gname,values", [
    ("counter", {"level": 0.5, "mode": "FREQuency", "source": "C1"}),
    ("trigger.shold", {"csource": "C2", "dsource": "C3", "type": "SETup", "slope": "RISing", "level": "LOW"}),
    ("trigger.edge", {"level": 0.5, "source": "C2"}),
    ("trigger.window", {"hlevel": 0.5, "source": "C2"}),
])
def test_r45_9_other_groups_keep_the_order_of_their_spec(gname, values):
    fake, s = mk()
    s.allow_unverified = True
    plan = s._plan(gname, values)
    keys = [f.key for f in group(gname).fields]
    assert [p[0].key for p in plan] == sorted(values, key=keys.index)


def test_r45_9_function_group_keeps_its_spec_order():
    fake, s = mk()
    s.allow_unverified = True
    vals = {"fft_rlevel": 5.0, "source1": "C1", "source2": "C2"}
    plan = s._plan("function", vals, 1)
    keys = [f.key for f in group("function").fields]
    assert [p[0].key for p in plan] == sorted(vals, key=keys.index)


@pytest.mark.parametrize("gname", ["trigger.interval", "trigger.runt", "trigger.dropout"])
def test_r45_9_per_source_level_types_put_the_source_first(gname):
    fake, s = mk()
    lvl = "hlevel" if gname == "trigger.runt" else "level"
    plan = s._plan(gname, {lvl: 0.5, "source": "C2"})
    assert [p[0].key for p in plan][0] == "source"


# ============================================================================================ R45-10 same_reading
@pytest.mark.parametrize("got,want,same", [
    (2.68, 2.675, True), (2.67, 2.675, True), (0.284, 0.2835, True), (0.283, 0.2835, True), (1.23, 1.2345, True), (1.24, 1.2345, False),
    (1.65, 1.65, True), (-0.283, -0.2833, True), (1.01e-4, 5e-5, False),
])
def test_r45_10_three_digit_rule_accepts_either_rounding_of_a_tie_and_nothing_beyond(got, want, same):
    assert groups.same_reading(got, want) is same


# ================================================================================================= R45-11 source before gates
def test_r45_11_the_source_goes_and_is_read_back_before_the_limit_and_holdoff_writes():
    fake, s = mk()
    s.trigger_config(type="INTerval")
    w0 = len(fake.writes())
    s.trigger_config(settings={"source": "C3", "limit": "INNer", "tupper": 3e-3, "holdoff": "TIME", "hldtime": 1e-6, "level": 0.3})
    sent = [c.split()[0] for c in fake.writes()[w0:]]
    assert sent[0] == ":TRIGger:INTerval:SOURce" and sent.index(":TRIGger:INTerval:LIMit") < sent.index(":TRIGger:INTerval:HOLDoff") < sent.index(":TRIGger:INTerval:HLDTime")
    assert sent.index(":TRIGger:INTerval:SOURce") < sent.index(":TRIGger:INTerval:LEVel")
    cmds = fake.commands()
    src_w = next(i for i, c in enumerate(cmds) if c.startswith(":TRIGger:INTerval:SOURce ") or c.upper().startswith(":TRIGGER:INTERVAL:SOURCE "))
    lim_w = next(i for i, c in enumerate(cmds) if c.upper().startswith(":TRIGGER:INTERVAL:LIMIT "))
    assert any(c.upper().startswith(":TRIGGER:INTERVAL:SOURCE?") for c in cmds[src_w:lim_w])


def test_r45_11_a_source_the_unit_ignored_keeps_the_level_unsent_and_the_gates_still_go():
    fake, s = mk()
    s.trigger_config(type="INTerval")
    ignore(fake, ":TRIGger:INTerval:SOURce ")
    w0 = len(fake.writes())
    out = s.trigger_config(settings={"source": "C3", "limit": "INNer", "tupper": 3e-3, "level": 0.3})
    assert not any(c.upper().startswith(":TRIGGER:INTERVAL:LEVEL") for c in fake.writes()[w0:])
    assert out["applied_detail"]["level"] is None and out["applied_detail"]["source"] is False and out["applied"] is False


# ======================================================================================================== R45-12 polish
def test_p2_a_tupper_that_was_not_read_is_said_to_be_not_read():
    fake, s = search_on(mk())
    for c in (":SEARch:SLOPe:LIMit INNer", ":SEARch:SLOPe:TUPPer 1.10E-03", ":SEARch:SLOPe:TLOWer 9.00E-04"):
        s.write(c)
    ignore(fake, ":SEARch:SLOPe:TUPPer ")
    out = s.area_config("search", {"mode_settings": {"tupper": 4e-3, "tlower": 2e-3}})
    assert any("the upper limit was not read" in n for n in out["notes"]), out["notes"]


def test_p1_the_single_limit_refusal_says_nothing_of_the_time_fields_was_sent():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tupper": 2e-3})
    s.trigger_config(settings={"tlower": 1e-3})
    with pytest.raises(NotAllowed, match="Nothing of the time fields was sent") as ei:
        s.trigger_config(settings={"tupper": 5e-4})
    assert "nothing was sent (already" not in str(ei.value).lower()

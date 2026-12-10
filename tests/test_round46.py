"""Round 46 findings (review-round46): history `play` never a top-level true, search calls that change the mode refused before any write, the search refusal
advice, `reach` with a read-back that does not parse, the doc wording, the stored pair and partner sources read again after a type write, and the polish items."""

import pytest

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def ignore(fake, *prefixes):
    orig = fake.respond

    def respond(text):
        if any(text.upper().startswith(p.upper()) for p in prefixes) and "?" not in text.split(" ")[0]:
            return None
        return orig(text)

    fake.respond = respond


def search_inner(mode="SLOPe"):
    fake, s = mk()
    s.area_config("search", settings={"mode": mode}, enabled=True)
    for c in (f":SEARch:{mode}:LIMit INNer", f":SEARch:{mode}:TUPPer 1.10E-03", f":SEARch:{mode}:TLOWer 9.00E-04"):
        s.write(c)
    return fake, s


# ------------------------------------------------------------------------------------------------------------------------- R46-1
def test_r46_1_an_ignored_history_play_is_not_a_top_level_true_and_the_note_does_not_say_not_applied():
    fake, s = mk()
    s.area_config("history", enabled=True)
    ignore(fake, ":HISTory:PLAY")
    out = s.area_config("history", settings={"play": "FORWards"})
    assert out["applied_detail"]["play"] is None and out["applied"] is None
    assert not any(n.startswith("play: NOT applied") for n in out["notes"])
    assert any("cannot tell a finished playback from an ignored write" in n for n in out["notes"])


def test_r46_1_play_with_another_setting_is_null_at_the_top_too():
    fake, s = mk()
    s.area_config("history", enabled=True)
    ignore(fake, ":HISTory:PLAY")
    out = s.area_config("history", settings={"play": "FORWards", "interval": 2e-6})
    assert out["applied"] is None


# ------------------------------------------------------------------------------------------------------------------------- R46-2
@pytest.mark.parametrize("settings", [
    {"mode": "SLOPe", "mode_settings": {"limit": "INNer", "tupper": 5e-5}},   # the mode already in force
    {"mode": "SLOPe", "mode_settings": {"limit": "INNer", "tupper": 5e-5, "tlower": 1e-5}},
])
def test_r46_2_a_mode_equal_to_the_one_in_force_is_read_and_the_pre_write_judgement_applies(settings):
    fake, s = search_inner()
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing of the time fields was sent"):
        s.area_config("search", settings=settings)
    assert fake.writes()[w0:] == []


def test_r46_2_a_real_mode_change_with_a_time_field_that_needs_the_partner_is_refused_before_any_write():
    fake, s = search_inner("SLOPe")
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.area_config("search", settings={"mode": "PULSe", "mode_settings": {"limit": "INNer", "tupper": 5e-5}})
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.area_config("search", settings={"mode": "PULSe", "mode_settings": {"tupper": 5e-5}})  # no limit in the call
    assert fake.writes()[w0:] == []
    s.area_config("search", enabled=False)
    w1 = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.area_config("search", settings={"mode": "SLOPe", "mode_settings": {"limit": "INNer", "tupper": 5e-5}}, enabled=True)  # a switch-on in the call
    assert fake.writes()[w1:] == []


def test_r46_2_a_mode_change_with_a_limit_that_needs_no_partner_still_goes_through():
    fake, s = search_inner("SLOPe")
    out = s.area_config("search", settings={"mode": "PULSe", "mode_settings": {"limit": "GREATerthan", "tlower": 1e-7}})
    assert out["applied"] is True


# ------------------------------------------------------------------------------------------------------------------------- R46-3
def test_r46_3_the_search_single_limit_refusal_gives_the_route_that_is_not_refused_in_turn():
    fake, s = search_inner()
    with pytest.raises(NotAllowed) as ei:
        s.area_config("search", settings={"mode_settings": {"tupper": 5e-5}})
    assert "GREATerthan" in str(ei.value) and "Set tlower first" not in str(ei.value)


def test_r46_3_the_trigger_refusal_keeps_its_own_advice():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tupper": 2e-3})
    s.trigger_config(settings={"tlower": 1e-3})
    with pytest.raises(NotAllowed, match="Set tlower first"):
        s.trigger_config(settings={"tupper": 5e-4})


# ------------------------------------------------------------------------------------------------------------------------- R46-4
def test_r46_4_a_step_read_back_that_does_not_parse_still_says_what_was_written():
    fake, s = mk()
    fake.state["MEASure"] = False
    fake.state["MEASure:MODE"] = "SIMPle"
    orig = fake.respond
    sent = []

    def respond(text):
        if text.startswith(":MEASure ON"):
            sent.append(text)
        if text == ":MEAS?" and sent:
            return b"???\n"
        return orig(text)

    fake.respond = respond
    with pytest.raises(ScopeError) as ei:
        s.advanced_reach("enter")
    msg = str(ei.value)
    assert "Written by this call, in order: :MEASure ON" in msg and "unparsable reply" in msg


def test_r46_p1_the_reach_message_says_on_and_off_not_python_booleans():
    fake, s = mk()
    fake.state["MEASure"] = False
    fake.state["MEASure:MODE"] = "SIMPle"
    ignore(fake, ":MEASure ON")
    with pytest.raises(ScopeError) as ei:
        s.advanced_reach("enter")
    assert "reads OFF" in str(ei.value) and "reads False" not in str(ei.value)


# ------------------------------------------------------------------------------------------------------------------------- R46-5 and docs
def test_r46_5_the_docs_state_when_the_source_goes_before_the_gate_writes():
    assert "hold-off count or time or a time limit" in srv.sds_trigger_config.__doc__
    assert "Whenever the call also writes a limit or hold-off mode" not in srv.sds_trigger_config.__doc__


def test_r46_p2_the_library_docstring_says_item_5_was_read():
    assert "items 1-5" in Scope.advanced_values.__doc__ and "items 1-4 only" not in Scope.advanced_values.__doc__


# ------------------------------------------------------------------------------------------------------------------------- R46-6
def test_r46_6_a_stored_limit_that_reads_differently_after_the_type_write_stops_the_call_and_names_the_write():
    fake, s = mk()
    orig = fake.respond
    state = {"typed": False}

    def respond(text):
        if text.upper().startswith(":TRIG:TYPE ") and "?" not in text:
            state["typed"] = True
        if state["typed"] and text.upper().startswith(":TRIGGER:INTERVAL:TLOWER?"):
            return b"1.00E-03\n"
        return orig(text)

    fake.respond = respond
    w0 = len(fake.writes())
    with pytest.raises(ScopeError) as ei:
        s.trigger_config(type="INTerval", settings={"limit": "INNer", "tupper": 2e-3})
    assert "Written by this call: the `:TRIG:TYPE` write" in str(ei.value) and "tlower read" in str(ei.value)
    assert [c.split()[0] for c in fake.writes()[w0:]] == [":TRIG:TYPE"]


def test_r46_6_partner_sources_that_read_differently_after_the_type_write_stop_the_call():
    fake, s = mk()
    orig = fake.respond
    state = {"typed": False}

    def respond(text):
        if text.upper().startswith(":TRIG:TYPE ") and "?" not in text:
            state["typed"] = True
        if state["typed"] and text.upper().startswith(":TRIGGER:QUALIFIED:QSOURCE?"):
            return b"C4\n"
        return orig(text)

    fake.respond = respond
    with pytest.raises(ScopeError, match="Written by this call: the `:TRIG:TYPE` write"):
        s.trigger_config(type="QUALified", settings={"esource": "C3"})


def test_r46_6_an_unchanged_read_after_the_type_write_goes_through():
    fake, s = mk()
    out = s.trigger_config(type="INTerval", settings={"limit": "INNer", "tupper": 2e-3})
    assert out["applied"] is True


# ------------------------------------------------------------------------------------------------------------------------- polish
def test_r46_p3_a_triple_with_the_wrong_number_of_values_is_unknown_not_differs():
    fake, s = mk()
    assert s._gcompare("measure", "threshold_absolute", "0.5,0.3,0.1", [0.5, 0.3])[0] == "unknown"
    assert s._gcompare("measure", "threshold_percent", "80,45,10", [80.0, 45.0, 10.0, 1.0])[0] == "unknown"


def test_r46_p4_a_level_that_was_not_sent_gets_no_asked_x_the_scope_reports_y_note():
    fake, s = mk()
    s.trigger_config(type="DROPout")
    ignore(fake, ":TRIGger:DROPout:SOURce ")
    out = s.trigger_config(settings={"source": "C3", "level": 0.3})
    assert out["applied_detail"]["level"] is None
    assert any("NOT sent" in n for n in out["notes"])
    assert not any(n.startswith("level: asked") for n in out["notes"])

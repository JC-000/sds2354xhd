import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import CommandRejected, NoReply, NotAllowed, NotConfirmed, ScopeError
from siglent_sds2354xhd.scope import Scope, connect


def test_identify_and_options(scope):
    ident = scope.identify()
    assert ident.manufacturer == "Siglent Technologies" and ident.model == "SDS2354X HD"
    assert ident.firmware == "2.5.0.1.2.3.4" and ident.model_ok
    assert scope.options() == {"raw": ["0"] * 11, "installed": []}


def test_verify_identity_refuses_other_dialects(fake):
    fake.idn = "TEKTRONIX,MSO64,C0,CF:91.1CT"
    with pytest.raises(ScopeError, match="not a Siglent"):
        Scope(fake).verify_identity()


def test_bad_idn_reply(fake):
    fake.idn = "only,three,parts"
    with pytest.raises(ScopeError, match="unexpected"):
        Scope(fake).identify()


def test_snapshot_matches_probe_defaults(scope):
    snap = scope.snapshot()
    assert snap["acquisition"] == {"type": "NORMal", "mode": "YT", "sample_rate": 2e9,
                                   "memory_depth": "20M", "points": 20000, "resolution": "16Bits",
                                   "interpolation": True, "sequence": False}
    assert snap["timebase"]["scale"] == 1e-6 and snap["timebase"]["reference_position"] == 50.0
    assert [c["enabled"] for c in snap["channels"]] == [True, False, False, False]
    ch1 = snap["channels"][0]
    assert ch1["impedance"] == "ONEMeg" and ch1["coupling"] == "DC" and ch1["bandwidth_limit"] == "FULL"
    assert ch1["label_text"] == "1" and ch1["probe"] == 1.0
    assert snap["trigger"]["status"] == "Auto" and snap["trigger"]["slope"] == "RISing"
    assert snap["trigger"]["holdoff"] == 8e-9 and snap["measure_mode"] == "SIMPle"
    assert snap["dvm_enabled"] is False and snap["counter_enabled"] is False


def test_snapshot_sends_no_unknown_queries(scope, fake):
    scope.snapshot()
    assert fake.errors == [] and fake.esr == 0


def test_unknown_query_is_no_reply_with_queue_text(scope, fake):
    with pytest.raises(NoReply) as ei:
        scope.query(":ACQ:AVER?")
    assert "-113" in str(ei.value) and ei.value.errors[0].code == -113
    assert scope.query("*IDN?")  # the next command works
    assert fake.errors == []


def test_esr_bit5_after_undefined_header_and_cls(scope, fake):
    with pytest.raises(NoReply):
        scope.query(":ZOOM?")
    assert fake.esr == 32
    fake.push_error(-113, "x")
    scope.clear_status()
    assert fake.esr == 0 and scope.errors() == []
    assert scope.status_byte() == 0


def test_error_queue_drained_and_returned(scope, fake):
    fake.push_error(-113, "Undefined header;:A")
    fake.push_error(-224, "Illegal parameter value")
    errs = scope.errors()
    assert [e.code for e in errs] == [-113, -224]
    assert scope.errors() == []


def test_setter_surfaces_scope_errors(scope, fake):
    with pytest.raises(CommandRejected) as ei:
        scope.write(":NOPE 1")
    assert ei.value.errors[0].code == -113 and ":NOPE 1" in str(ei.value)


def test_set_channel_validates_then_sends_in_order_and_reads_back(scope, fake):
    st = scope.set_channel(2, enabled=True, scale=0.5, offset=-1.0, coupling="ac", bandwidth_limit="20m",
                           probe=10, invert=True, unit="v", skew=1e-9, label="CLK", label_visible=True)
    assert st.enabled and st.scale == 0.5 and st.offset == -1.0 and st.coupling == "AC"
    assert st.bandwidth_limit == "20M" and st.probe == 10 and st.invert and st.label_text == "CLK"
    assert st.label_visible and st.skew == pytest.approx(1e-9)
    order = [w.split(" ")[0] for w in fake.writes()]
    assert order.index(":CHAN2:PROB") < order.index(":CHAN2:SCAL") < order.index(":CHAN2:SWIT")


def test_set_channel_bad_value_sends_nothing(scope, fake):
    with pytest.raises(ValueError):
        scope.set_channel(1, scale=1.0, coupling="bogus")
    assert fake.writes() == []
    for kw in ({"scale": 0}, {"scale": -1}, {"probe": 0}):
        with pytest.raises(ValueError):
            scope.set_channel(1, **kw)
    with pytest.raises(ValueError):
        scope.channel(5)


def test_fifty_ohm_requires_explicit_confirmation(scope, fake):
    for value in ("FIFTy", "50", "50ohm", "fifty"):
        with pytest.raises(NotAllowed, match="5 Vrms"):
            scope.set_channel(1, impedance=value)
    assert fake.writes() == []
    assert scope.set_channel(1, impedance="50", allow_50_ohm=True).impedance == "FIFTy"
    assert scope.set_channel(1, impedance="1M").impedance == "ONEMeg"  # leaving 50 ohm needs no flag


def test_set_timebase(scope):
    tb = scope.set_timebase(scale=2e-6, delay=1e-5, reference_position=20, zoom_scale=1e-6, zoom_enabled=True)
    assert tb.scale == 2e-6 and tb.delay == 1e-5 and tb.reference_position == 20 and tb.zoom_enabled
    with pytest.raises(ValueError):
        scope.set_timebase(scale=0)
    with pytest.raises(ValueError):
        scope.set_timebase(reference_position=150)


def test_set_acquisition(scope, fake):
    a = scope.set_acquisition(type="average", memory_depth="2m", interpolation=False, sequence=True)
    assert a.type == "AVERage,16" and a.memory_depth == "2M" and not a.interpolation and a.sequence
    with pytest.raises(ValueError):
        scope.set_acquisition(memory_depth="lots")
    assert scope.set_acquisition(sequence_count=5).sequence is True and fake.state["ACQuire:SEQuence:COUNt"] == 5


def test_set_trigger_selects_edge_type_when_needed(scope, fake):
    fake.state["TRIGger:TYPE"] = "PULSe"
    fake.state["CHANnel2:SWITch"] = True
    t = scope.set_trigger(source="c2", level=0.5, slope="fall", coupling="ac", holdoff=1e-6, mode="norm")
    assert (t.type, t.source, t.level, t.slope, t.coupling, t.holdoff, t.mode) == (
        "EDGE", "C2", 0.5, "FALLing", "AC", 1e-6, "NORMal")
    assert fake.writes()[0] == ":TRIG:TYPE EDGE"
    fake.log.clear()
    scope.set_trigger(level=0.1)
    assert ":TRIG:TYPE EDGE" not in fake.commands()
    with pytest.raises(ValueError):
        scope.set_trigger(source="C5")
    with pytest.raises(ValueError):
        scope.set_trigger(holdoff=-1)


def test_run_stop_single_force(scope, fake):
    scope.stop()
    assert scope.trigger_status() == "Stop"
    scope.run()
    assert scope.trigger_status() == "Auto"
    # force from AUTO: the mode is put back
    r = scope.force_trigger()
    assert r == {"mode_before": "AUTO", "mode_after": "AUTO", "restored": True}
    assert fake.writes()[-2:] == [":TRIG:MODE FTRIG", ":TRIG:MODE AUTO"]
    # force from SINGle: not re-armed, and the result says so
    scope.single()
    assert fake.writes()[-2:] == [":TRIG:STOP", ":TRIG:MODE SING"]
    r = scope.force_trigger()
    assert r == {"mode_before": "SINGle", "mode_after": "FTRIG", "restored": False}


def test_wait_for_trigger_after_single(scope, fake):
    scope.single()
    reached, status = scope.wait_for_trigger(timeout=5, poll=0)
    assert reached and status == "Stop"


def test_wait_for_trigger_times_out(scope, fake):
    fake.stop_after_polls = 10**9
    scope.single()
    reached, status = scope.wait_for_trigger(timeout=0.0, poll=0)
    assert not reached and status == "Ready"


def test_autoset_and_reset_need_confirmation(scope, fake):
    for call in (scope.autoset, scope.reset, scope.recall_factory_default):
        with pytest.raises(NotConfirmed):
            call()
    assert fake.commands() == []
    scope.autoset(confirm=True)
    scope.reset(confirm=True)
    scope.recall_factory_default(confirm=True)
    assert ":AUToset" in fake.commands() and "*RST" in fake.commands() and ":RECall:FDEFault" in fake.commands()


def test_measure_uses_and_restores_source(scope, fake):
    fake.state["CHANnel2:SWITch"] = True
    fake.state["MEASure"] = True
    out = scope.measure("c2", ["pkpk", "freq", "rms"])
    assert out["source"] == "C2" and out["items_left_on"] == []
    assert out["values"] == {"PKPK": 2.0, "FREQ": 1000.0, "RMS": None}
    assert fake.state["MEASure:SIMPle:SOURce"] == "C1"  # restored
    assert ":MEAS:SIMP:SOUR C2" in fake.commands() and ":MEAS:SIMP:ITEM PKPK,ON" in fake.commands()
    assert fake.measure_items == set()  # the items it switched on are switched off again
    assert not fake.wedged


def test_measure_leave_on_keeps_the_items(scope, fake):
    fake.state["MEASure"] = True
    out = scope.measure("C1", ["PKPK", "MEAN"], leave_on=True)
    assert out["items_left_on"] == ["PKPK", "MEAN"] and fake.measure_items == {"PKPK", "MEAN"}


def test_measure_same_source_does_not_write(scope, fake):
    fake.state["MEASure"] = True
    scope.measure("C1", ["PKPK"])
    assert fake.writes() == [":MEAS:SIMP:ITEM PKPK,ON", ":MEAS:SIMP:ITEM PKPK,OFF"]  # no source change


def test_measure_refuses_advanced_mode_and_bad_items(scope, fake):
    with pytest.raises(ValueError):
        scope.measure("C1", ["BOGUS"])
    with pytest.raises(ValueError):
        scope.measure("C1", [])
    fake.state["MEASure:MODE"] = "ADVanced"
    with pytest.raises(ScopeError, match="not SIMPle"):
        scope.measure("C1", ["PKPK"])


def test_measure_restores_source_when_a_query_goes_unanswered(scope, fake):
    fake.state["CHANnel3:SWITch"] = True
    fake.state["MEASure"] = True
    fake.measure_values.pop("FREQ")
    with pytest.raises(NoReply):
        scope.measure("C3", ["PKPK", "FREQ"])
    assert fake.state["MEASure:SIMPle:SOURce"] == "C1"


def test_dvm_and_counter(scope, fake):
    d = scope.dvm()
    assert d == {"enabled": False, "source": "C1", "mode": "DCavg", "value": None}
    with pytest.raises(ScopeError, match="channel C3 is off"):
        scope.set_dvm(source="c3")
    with pytest.raises(ScopeError, match="channel C2 is off"):
        scope.set_counter(source="C2")
    fake.state["CHANnel3:SWITch"] = fake.state["CHANnel2:SWITch"] = True
    d = scope.set_dvm(enabled=True, source="c3", mode="acrms")
    assert d["enabled"] and d["source"] == "C3" and d["mode"] == "ACRMs" and d["value"] == 1.23
    c = scope.set_counter(enabled=True, source="C2")
    assert c["enabled"] and c["value"] == 1000.0 and c["mode"] == "FREQuency"
    with pytest.raises(ValueError):
        scope.set_counter(mode="bad mode!")
    with pytest.raises(ValueError):
        scope.set_dvm(mode="nope")


def test_screenshot_returns_exact_png(scope, fake):
    png = scope.screenshot()
    assert png == fake.png and png.startswith(b"\x89PNG")
    assert fake.log[-1][1] == 20.0  # long per-command timeout


def test_raw_query_and_write_go_through_deny_list(scope, fake):
    assert scope.raw_query(":TIM:SCAL?") == "1.00E-06"
    with pytest.raises(ScopeError):
        scope.raw_query(":TIM:SCAL 1e-6")
    with pytest.raises(ScopeError):
        scope.raw_write(":TIM:SCAL?")
    scope.raw_write(":TIM:SCAL 2e-6")
    assert fake.state["TIMebase:SCALe"] == 2e-6
    for cmd in ("*RST", ":SYST:REB", "SYSTEM:SHUTDOWN", ":RECALL:FDEF"):
        with pytest.raises(NotAllowed):
            scope.raw_write(cmd)
    assert "*RST" not in fake.commands()


def test_per_command_timeouts(scope, fake):
    scope.query("*IDN?")
    scope.query("*OPC?", timeout=30)
    assert fake.log[0][1] == 5.0 and fake.log[1][1] == 30


def test_connect_checks_identity_and_closes(monkeypatch, fake):
    monkeypatch.setattr("siglent_sds2354xhd.scope.open_transport", lambda *a, **k: fake)
    with connect() as s:
        assert s.identify().model == "SDS2354X HD"
    assert fake.closed
    fake.closed = False
    fake.idn = "ACME,Other,1,1"
    with pytest.raises(ScopeError):
        with connect():
            pass
    assert fake.closed


def test_fake_is_a_transport_subclass():
    from siglent_sds2354xhd.transport import Transport

    assert isinstance(FakeScope(), Transport)


def test_measure_refuses_when_measurement_is_off_unless_enabled(scope, fake):
    with pytest.raises(ScopeError, match="switched off"):
        scope.measure("C1", ["PKPK"])
    assert not any("VAL?" in c for c in fake.commands()) and not fake.wedged
    out = scope.measure("C1", ["PKPK"], enable=True)
    assert out["values"]["PKPK"] == 2.0
    assert fake.state["MEASure"] is False  # switched on for the read, off again
    assert not fake.wedged


def test_measure_refuses_a_channel_that_is_off(scope, fake):
    fake.state["MEASure"] = True
    with pytest.raises(ScopeError, match="channel C3 is off"):
        scope.measure("C3", ["PKPK"])
    assert not any("VAL?" in c for c in fake.commands())


def test_measure_restore_failure_does_not_mask_the_real_error(scope, fake):
    fake.state["CHANnel3:SWITch"] = True
    fake.state["MEASure"] = True
    fake.measure_values.pop("FREQ")
    orig = fake.respond

    def respond(cmd):
        if cmd.startswith(":MEAS:SIMP:SOUR C1"):
            fake.push_error(-224, "Illegal parameter value")
            return None
        return orig(cmd)

    fake.respond = respond
    with pytest.raises(NoReply):  # not CommandRejected from the restore
        scope.measure("C3", ["FREQ"])


def test_average_and_eres_always_send_their_argument(scope, fake):
    """Measured: bare AVERage / ERES are rejected with -200; they read back with their argument."""
    assert scope.set_acquisition(type="AVERage").type == "AVERage,16"
    assert scope.set_acquisition(type="AVERage", average_count=64).type == "AVERage,64"
    assert scope.set_acquisition(type="ERES").type == "ERES,1.0"
    assert scope.set_acquisition(type="ERES", eres_bits=2.5).type == "ERES,2.5"
    assert scope.set_acquisition(type="PEAK").type == "PEAK"
    assert scope.set_acquisition(type="NORMal").type == "NORMal"
    assert ":ACQ:TYPE AVERage,64" in fake.commands() and ":ACQ:TYPE ERES,2.5" in fake.commands()
    for bad in ({"type": "AVERage", "average_count": 3}, {"type": "ERES", "eres_bits": 5.0},
                {"type": "PEAK", "average_count": 4}, {"average_count": 4}, {"eres_bits": 1.0}):
        with pytest.raises(ValueError):
            scope.set_acquisition(**bad)
    # the fake rejects the bare forms like the instrument, with an error and no hang
    fake.write(":ACQ:TYPE AVERage")
    assert fake.errors and fake.errors[-1].startswith("-200") and not fake.wedged


def test_holdoff_time_switches_the_holdoff_on(scope, fake):
    t = scope.set_trigger(holdoff=1e-6)
    assert t.holdoff == 1e-6 and t.holdoff_mode == "TIME"
    assert fake.writes()[-2:] == [":TRIG:EDGE:HLDT 1.000000000E-06", ":TRIG:EDGE:HOLD TIME"]
    t = scope.set_trigger(holdoff=0)
    assert t.holdoff_mode == "OFF"


def test_holdoff_result_reports_the_mode_before_and_after_and_says_the_mode_changed(scope, fake):
    """2026-12-09 12:33:57, one unit: holdoff=1e-6 then 8e-9 left the mode reading TIME where it had read OFF, because the tool sends
    `:TRIG:EDGE:HOLD TIME` with the time; 12:54:06: `:TRIG:EDGE:HOLD OFF` switched it back (observed twice: also 13:06:15 through the tool)."""
    assert scope.trigger().holdoff_mode == "OFF"
    t = scope.set_trigger(holdoff=1e-6)
    assert t.holdoff_mode_before == "OFF" and t.holdoff_mode == "TIME"
    assert any("sends :TRIG:EDGE:HOLD TIME" in n and "holdoff=0 switches the mode back to OFF (observed twice" in n for n in t.notes)
    d = t.to_dict()
    assert d["holdoff_mode_before"] == "OFF" and d["holdoff_mode"] == "TIME" and d["notes"]
    t2 = scope.set_trigger(holdoff=8e-9)  # the second call: before is now TIME
    assert t2.holdoff_mode_before == "TIME" and t2.holdoff_mode == "TIME"
    t3 = scope.set_trigger(level=0.1)  # no holdoff argument: no holdoff report, no note
    assert t3.holdoff_mode_before is None and t3.notes == []
    t4 = scope.set_trigger(holdoff=0)  # verified live once: the mode goes back to OFF, no note
    assert t4.holdoff_mode_before == "TIME" and t4.holdoff_mode == "OFF" and t4.notes == []
    assert ":TRIG:EDGE:HOLD OFF" in fake.writes()


def test_holdoff_under_another_trigger_type_does_not_read_the_mode_first(scope, fake):
    fake.state["TRIGger:TYPE"] = "PULSe"
    t = scope.set_trigger(holdoff=1e-6)
    assert ":TRIG:TYPE EDGE" in fake.writes() and t.holdoff_mode_before is None
    assert any("not read" in n for n in t.notes)


def test_a_channel_that_is_the_edge_trigger_source_is_not_switched_off(scope, fake):
    """A consistency rule (set_trigger requires a source that is on); the unit accepted it once without harm (2026-12-09 12:40:49)."""
    scope.set_channel(3, enabled=True)
    scope.set_trigger(source="C3")
    n = len(fake.writes())
    with pytest.raises(ScopeError, match="trigger source: change the trigger source first"):
        scope.set_channel(3, enabled=False)
    assert len(fake.writes()) == n and scope.channel(3).enabled
    scope.set_trigger(source="C1")
    assert scope.set_channel(3, enabled=False).enabled is False
    scope.set_channel(3, enabled=True)
    assert scope.set_channel(3, enabled=True, scale=1.0).enabled  # switching ON is never refused
    scope.set_channel(2, enabled=True)
    assert scope.set_channel(2, enabled=False).enabled is False  # a channel that is not the source is switched off as before


def test_switching_a_channel_off_is_not_checked_against_the_source_of_a_non_edge_trigger(scope, fake):
    """Documented limit: only trigger type EDGE is checked (the edge source field is read only under EDGE)."""
    fake.state["TRIGger:TYPE"] = "PULSe"
    scope.set_channel(3, enabled=True)
    assert scope.set_channel(3, enabled=False).enabled is False
    assert not any(c.upper().startswith(":TRIG:EDGE:SOUR?") for c in fake.commands())


def test_an_off_channel_is_refused_as_trigger_source_without_sending(scope, fake):
    with pytest.raises(ScopeError, match="channel C3 is off"):
        scope.set_trigger(source="C3")
    assert not any(c.startswith(":TRIG:EDGE:SOUR") for c in fake.commands())
    # and the fake answers a raw attempt with -200 like the scope (no hang)
    fake.write(":TRIG:EDGE:SOUR C3")
    assert fake.errors[-1].startswith("-200") and fake.state["TRIGger:EDGE:SOURce"] == "C1" and not fake.wedged


def test_timebase_scale_writes_ignored_while_settling_are_retried(scope, fake):
    fake.ignore_timebase_writes = 2  # measured: right after autoset the first writes had no effect
    assert scope.set_timebase(scale=2e-6).scale == 2e-6
    assert fake.commands().count(":TIM:SCAL 2.000000000E-06") == 3


def test_timebase_scale_that_never_applies_is_an_error(scope, fake):
    fake.ignore_timebase_writes = 99
    with pytest.raises(ScopeError, match="still reports :TIM:SCAL"):
        scope.set_timebase(scale=2e-6)


def test_reading_an_armed_acquisition_is_refused_before_anything_is_sent(scope, fake):
    fake.stop_after_polls = 100  # (the fetch reads the status itself first)
    scope.single()  # armed, waiting for a trigger that never comes
    assert fake.trigger_status == "Ready"
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="running.*SINGle.*unable to acquire until a power cycle.*Stop it first.*wait for the single"):
        scope.fetch_waveform("C1", check_acquisition=False)
    sent = fake.commands()[n:]
    assert not any(c.startswith(":WAV:") or c.startswith(":TRIG:STOP") or c.startswith(":TRIG:RUN") for c in sent)
    assert fake.trigger_status == "Ready" and fake.running_data_reads == 0


@pytest.mark.parametrize("op,buzzer", [("reset", True), ("recall_factory_default", False)])
def test_reset_and_recall_default_change_what_they_changed_on_the_unit(scope, fake, op, buzzer):
    """Measured: both restore channels, timebase, acquisition, trigger, DVM and counter; neither
    touches *ESE or the :WAV: pointers; recall default also switches the buzzer off."""
    scope.set_channel(2, enabled=True, scale=0.5, coupling="AC")
    scope.set_timebase(scale=5e-6)
    scope.set_trigger(level=0.2, mode="NORMal")
    scope.set_dvm(enabled=True)
    fake.write(":WAV:WIDT WORD"); fake.write(":WAV:STAR 10"); fake.write("*ESE 5")
    getattr(scope, op)(confirm=True)
    assert scope.channel(2).enabled is False and scope.channel(2).scale == 1.0
    assert scope.timebase().scale == 1e-6 and scope.trigger().mode == "AUTO" and scope.dvm()["enabled"] is False
    assert fake.state["WAVeform:WIDTh"] == "WORD" and fake.state["WAVeform:STARt"] == 10 and fake.ese == 5
    assert fake.state["SYSTem:BUZZer"] is buzzer
    assert any(t == 30.0 for c, t in fake.log if c == "*OPC?")  # the long wait that covers the 8-9 s it takes


# ---- R5-2: a coerced timebase value is an answer, an ignored write is retried
def test_timebase_value_snapped_by_the_scope_is_reported_not_retried():
    from fake_scope import FakeScope
    from siglent_sds2354xhd.scope import Scope

    fake = FakeScope()
    orig = fake.respond

    def respond(cmd):
        if cmd.startswith(":TIM:SCAL 3"):
            fake.state["TIMebase:SCALe"] = 2e-6  # snapped to the 1-2-5 grid
            return None
        return orig(cmd)

    fake.respond = respond
    s = Scope(fake, sleep=lambda x: None)
    st = s.set_timebase(scale=3e-6)
    assert st.scale == 2e-6 and st.coerced and "asked 3e-06" in st.notes[0]
    assert sum(c.startswith(":TIM:SCAL 3") for c in fake.commands()) == 1  # no retry
    assert st.to_dict()["coerced"] is True


def test_timebase_write_that_is_ignored_is_still_retried():
    from fake_scope import FakeScope
    from siglent_sds2354xhd.scope import Scope

    fake = FakeScope()
    fake.ignore_timebase_writes = 1
    s = Scope(fake, sleep=lambda x: None)
    st = s.set_timebase(scale=2e-6)
    assert st.scale == 2e-6 and not st.coerced
    assert sum(c.startswith(":TIM:SCAL 2") for c in fake.commands()) == 2

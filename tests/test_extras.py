"""Advanced measurements, cursors, references, mask test, search/history results, storage, clock, wavegen."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NotAllowed, NotApplicableNow, NotConfirmed, ScopeError
from siglent_sds2354xhd.extras import parse_sdg
from siglent_sds2354xhd.scope import Scope


def mk(allow=False):
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    s.allow_unverified = allow
    return fake, s


# ---------------------------------------------------------------- advanced measurements
def test_advanced_state_reads_item_details_only_for_items_that_are_on():
    fake, s = mk()
    st = s.advanced_state()
    assert st["lines"] == 12 and [i["item"] for i in st["items"]] == [1, 2, 12]
    assert [i["item"] for i in s.advanced_state([3])["items"]] == [3]
    for it in st["items"]:
        assert ("type" in it) == it["enabled"]
    assert not fake.wedged and fake.errors == []


def test_advanced_values_with_measurement_off_report_off_and_send_no_value_query():
    """Measurement off: `:MEAS:ADV:P1:VAL?` answered 0.000000E+00 on the real unit (no hang), so nothing is refused; the item is
    reported as skipped because the zero is not a measurement."""
    fake, s = mk()
    fake.state["MEASure"] = False
    fake.state["MEASure:MODE"] = "ADVanced"
    out = s.advanced_values([1])
    assert out["values"] == {} and "switched off" in out["skipped"]["P1"]
    assert not any(c.endswith("VAL?") for c in fake.commands()) and not fake.wedged


@pytest.mark.parametrize("prep", ["simple mode", "item off", "source off"])
def test_advanced_values_are_refused_unless_every_gate_holds_and_nothing_is_sent(prep):
    fake, s = mk()
    fake.state["MEASure"] = True
    fake.state["MEASure:MODE"] = "SIMPle" if prep == "simple mode" else "ADVanced"
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"))] = "OFF" if prep == "item off" else "ON"
    if prep == "source off":
        fake.state["CHANnel1:SWITch"] = False
    with pytest.raises(NotAllowed):
        s.advanced_values([1])
    assert not any(c.endswith("VAL?") for c in fake.commands()) and not fake.wedged


def test_advanced_values_with_everything_on_and_statistics_gate():
    fake, s = mk(allow=True)
    fake.state["MEASure"] = True
    fake.state["MEASure:MODE"] = "ADVanced"
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"))] = "ON"
    out = s.advanced_values([1])
    assert out["values"]["P1"] == {"source": "C1", "value": 1.5}
    # statistics off: P1 MEAN was observed answering the text OFF (2026-12-09), so it is sent and reported as statistics-off
    out = s.advanced_values([1], ["MEAN"])
    assert out["statistics"]["P1"] == {"MEAN": None} and out["statistics_off"] is True and not fake.wedged
    assert any("switched off" in n for n in out["notes"])
    fake.state["MEASure:ADVanced:STATistics"] = True
    out = s.advanced_values([1], ["MEAN", "COUNt"])
    assert set(out["statistics"]["P1"]) == {"MEAN", "COUNt"} and not fake.wedged


def test_advanced_config_is_unverified_and_validates_sources_when_allowed():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.advanced_config([{"item": 1, "type": "PKPK"}])
    s.allow_unverified = True
    with pytest.raises(ScopeError, match="is off"):
        s.advanced_config([{"item": 1, "source1": "C2"}])
    with pytest.raises(ValueError):
        s.advanced_config([{"item": 13, "type": "PKPK"}])
    with pytest.raises(ValueError):
        s.advanced_config([{"item": 1, "type": "NOPE"}])
    assert fake.writes() == []


# -------------------------------------------------------------------------- cursors
def test_cursor_state_reads_mode_only_while_on_and_values_are_gated():
    fake, s = mk(allow=True)
    st = s.cursor_state()
    assert st["enabled"] is False and "mode" not in st
    assert not fake.wedged
    with pytest.raises(NotAllowed, match="cursors are off"):
        s.cursor_values()
    assert not any(c.startswith((":CURS:X1", ":CURS:X2")) or "XDEL" in c for c in fake.commands()) and not fake.wedged


@pytest.mark.parametrize("mode", ["MANual,X", "MANual,Y", "MANual,XY", "TRACk", "MEASure"])
def test_cursor_values_are_read_in_each_of_the_five_observed_modes_and_never_send_mitem(mode):
    fake, s = mk()  # verified status, not allow_unverified
    fake.state["CURSor"] = True
    fake.state["CURSor:MODE"] = mode
    out = s.cursor_values()
    assert out["mode"] == mode and out["source1"] == "C1"
    assert out["x1"] == -2e-6 and out["x2"] == 2e-6 and out["xdel"] == 4e-6
    assert out["ixdel"] == pytest.approx(2.5e5, rel=1e-2)  # 1 / XDELta
    if mode == "MANual,X":
        assert out["y1"] is None and out["y2"] is None and out["ydel"] is None and "not applicable" in " ".join(out["notes"])
        assert out["source2"] is None
    else:
        assert out["y1"] is not None and out["ydel"] is not None
    if mode in ("TRACk", "MEASure"):
        assert out["source2"] == "C1"
    elif mode != "MANual,X":
        assert out["source2"] is None and "silent" in " ".join(out["notes"])
    sent = " ".join(fake.commands()).upper()
    assert "MIT" not in sent and not fake.wedged and fake.errors == []
    if mode.startswith("MANual"):
        assert "SOUR2" not in sent  # silent with -200 in every MANual axis: not sent there


def test_cursor_values_refuse_a_mode_none_of_the_five_and_a_source_that_is_off():
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["CURSor:MODE"] = "XY"
    with pytest.raises(NotAllowed, match="unverified"):
        s.cursor_values()
    fake.state["CURSor:MODE"] = "MANual,X"
    fake.state["CURSor:SOURce1"] = "C2"  # C2 is off in the fake
    with pytest.raises(NotAllowed, match="not a channel that is on"):
        s.cursor_values()
    assert not any(c.upper().startswith(":CURS:X") for c in fake.commands()) and fake.errors == []


def test_cursor_state_in_manual_mode_does_not_send_source2():
    fake, s = mk()
    fake.state["CURSor"] = True
    st = s.cursor_state()
    assert st["mode"] == "MANual,X" and st["source1"] == "C1" and st["source2"] is None and "SOURce2" in st["notes"][0]
    assert not any("SOUR2" in c.upper() for c in fake.commands()) and fake.errors == [] and not fake.wedged


@pytest.mark.parametrize("mode", ["TRACk", "MEASure", "MANual,Y", "MANual,XY"])
def test_cursor_state_reads_source1_in_every_observed_mode_and_source2_only_in_track_and_measure(mode):
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["CURSor:MODE"] = mode
    st = s.cursor_state()
    assert st["mode"] == mode and st["source1"] == "C1"
    sent = [c.upper() for c in fake.commands() if c.upper().startswith(":CURS:")]
    if mode in ("TRACk", "MEASure"):
        assert st["source2"] == "C1" and any("SOUR2" in c for c in sent)
    else:
        assert st["source2"] is None and not any("SOUR2" in c for c in sent) and "MANual" in st["notes"][0]
    assert not fake.wedged and fake.errors == []


def test_cursor_state_in_a_mode_none_of_the_five_reads_the_mode_and_nothing_more():
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["CURSor:MODE"] = "XY"
    st = s.cursor_state()
    assert st["mode"] == "XY" and st["source1"] is None and st["source2"] is None
    assert not any("SOUR" in c.upper() for c in fake.commands() if c.upper().startswith(":CURS:"))


def test_a_silent_cursor_query_with_minus_200_is_not_applicable_and_not_a_hang():
    """`:CURSor:SOURce2?` in MANual,X got no reply and -200 with the unit alive (12:13:36 and 12:15:58): the follow-up was answered
    in full, so it is `NotApplicableNow`, nothing is latched and the Scope goes on. The tools still never send the query (it only
    costs a timeout)."""
    fake, s = mk()
    fake.state["CURSor"] = True
    with pytest.raises(NotApplicableNow, match="wait and try again"):
        s.query(":CURS:SOUR2?")  # library-level call only: no typed method sends it
    assert not s.dead and not fake.wedged and fake.errors == []
    assert s.query(":CURS?").strip().upper() == "ON"


def test_cursor_values_discards_the_values_when_the_mode_changes_during_the_read():
    fake, s = mk()
    fake.state["CURSor"] = True
    orig = fake.respond
    seen = []

    def respond(c):
        if c.strip().upper() == ":CURS:XDEL?" and not seen:
            seen.append(1)
            fake.state["CURSor:MODE"] = "TRACk"  # a panel change in the middle of the reads
        return orig(c)

    fake.respond = respond
    with pytest.raises(ScopeError, match="mode changed"):
        s.cursor_values()


def test_a_silent_non_cursor_query_with_minus_200_is_not_applicable_too():
    """The rule is the same for every query: silence plus -200 with a complete, answered follow-up is not a hang."""
    fake, s = mk()
    orig = fake.respond

    def respond(c):
        if c.strip().upper() == ":TIM:SCAL?":
            fake.push_error(-200, "Execution error")
            return None
        return orig(c)

    fake.respond = respond
    with pytest.raises(NotApplicableNow):
        s.query(":TIM:SCAL?")
    assert not s.dead


def test_cursor_config_mode_axis_sources_and_y_positions_in_the_modes_where_they_were_observed():
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["CHANnel2:SWITch"] = True
    out = s.cursor_config(mode="MANual", axis="XY", source1="C2", y1=1.0, y2=0.5, x1=-1e-4, x2=2e-4)
    w = fake.writes()
    assert w[0] == ":CURS:MODE MANual,XY" and ":CURS:SOUR1 C2" in w and any(c.startswith(":CURS:Y1 1") for c in w)
    assert out["mode"] == "MANual,XY" and out["source1"] == "C2" and fake.errors == []
    out = s.cursor_config(mode="TRACk", source1="C1", source2="C2", x1=-1e-4)
    assert out["mode"] == "TRACk" and out["source2"] == "C2" and fake.errors == []
    for m, ax in (("MANual", "X"), ("MANual", "Y"), ("MEASure", None)):
        s.cursor_config(mode=m, axis=ax)
        assert fake.state["CURSor:MODE"].startswith(m)


@pytest.mark.parametrize("state_mode,kw", [
    ("MANual,X", {"source2": "C1"}), ("MANual,Y", {"source2": "C1"}), ("MANual,XY", {"source2": "C1"}), ("MEASure", {"source2": "C1"}),
    ("MANual,X", {"source1": "C1"}), ("MANual,Y", {"source1": "C1"}), ("MEASure", {"source1": "C1"}),
    ("MANual,X", {"y1": 0.1}), ("TRACk", {"y1": 0.1}), ("MANual,Y", {"y2": 0.1}), ("MEASure", {"y1": 0.1}),
])
def test_cursor_setters_outside_the_observed_modes_are_refused_with_nothing_sent(state_mode, kw):
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["CURSor:MODE"] = state_mode
    with pytest.raises(NotAllowed):
        s.cursor_config(**kw)
    assert fake.writes() == [] and fake.errors == [] and not fake.wedged


def test_cursor_source2_in_a_manual_mode_says_what_was_observed_when_the_mode_is_in_the_same_call():
    fake, s = mk()
    fake.state["CURSor"] = True
    with pytest.raises(NotAllowed, match="-200"):
        s.cursor_config(mode="MANual", axis="XY", source2="C1")
    assert fake.writes() == []


def test_cursor_mode_measure_with_measurement_on_is_refused_and_x_positions_in_measure_mode_too():
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["MEASure"] = True
    with pytest.raises(NotAllowed, match="unverified"):
        s.cursor_config(mode="MEASure")
    fake.state["MEASure"] = False
    with pytest.raises(NotAllowed, match="unverified"):
        s.cursor_config(mode="MEASure", x1=1e-4)
    assert fake.writes() == []


def test_cursor_config_while_off_and_bad_axis():
    fake, s = mk()
    with pytest.raises(ScopeError, match="cursors are off"):
        s.cursor_config(x1=-1e-6)
    with pytest.raises(ScopeError, match="cursors are off"):
        s.cursor_config(mode="MANual")
    assert fake.writes() == [] and fake.state["CURSor"] is False
    fake.state["CURSor"] = True
    with pytest.raises(ValueError):
        s.cursor_config(mode="TRACk", axis="X")
    with pytest.raises(ValueError):
        s.cursor_config(axis="X")
    assert fake.writes() == []


# ---------------------------------------------------------------- references, mask, search, history
def test_reference_state_and_save_gating():
    fake, s = mk()
    st = s.reference_state()
    assert set(st) == {"A", "B", "C", "D"} and st["A"]["source"]
    with pytest.raises(NotAllowed, match="unverified"):
        s.reference_config("A", scale=1.0)
    s.allow_unverified = True
    with pytest.raises(ScopeError, match="is off"):
        s.reference_config("A", save_from="C2")
    with pytest.raises(ValueError):
        s.reference_config("E")
    assert fake.writes() == []


def test_mask_search_history_results_are_gated_on_their_feature():
    fake, s = mk(allow=True)
    for call in (s.mask_counts, s.search_results, s.history_frames):
        with pytest.raises(NotAllowed, match="switched off"):
            call()
    assert not fake.wedged and not any(k in " ".join(fake.commands()) for k in ("COUN?", "EVEN?", "FRAM?", "TIME?"))
    fake.state["MTESt"] = fake.state["SEARch"] = True
    assert s.mask_counts()["counts"] and s.search_results()["count"] == 3
    fake.generic[(("HISTORY", ""),)] = "ON"
    assert s.history_frames()["frame"] == 1
    fake.state["CHANnel1:SWITch"] = False
    with pytest.raises(NotAllowed, match="not a channel"):
        s.mask_counts()


def test_mask_create_validates_margins_and_needs_mask_test_on():
    fake, s = mk(allow=True)
    with pytest.raises(ValueError):
        s.mask_create(0.01, 1)
    with pytest.raises(ScopeError, match="off"):
        s.mask_create(0.8, 0.08)
    fake.state["MTESt"] = True
    s.mask_create(0.8, 0.08)
    assert ":MTES:MASK:CRE 0.80,0.08" in fake.commands()


# ------------------------------------------------------------------------------ storage
def test_storage_needs_confirm_then_is_unverified_then_stays_internal():
    fake, s = mk()
    for call in (lambda: s.save_setup(3), lambda: s.recall_setup(3), lambda: s.save_waveform("C1", "x")):
        with pytest.raises(NotConfirmed):
            call()
    with pytest.raises(NotAllowed, match="unverified"):
        s.save_setup(3, confirm=True)
    s.allow_unverified = True
    s.save_setup(3, confirm=True)
    s.recall_setup(4, confirm=True)
    r = s.save_waveform("C1", "trace_1", "csv", confirm=True)
    assert r["saved"] == "local/trace_1.csv"
    assert fake.stored == [":SAVE:SET INT,3", ":RECall:SET INT,4", ':SAVE:CSV "local/trace_1.csv",C1']
    for bad in ("../x", "a b", "U-disk0/x", "x" * 40, ""):
        with pytest.raises(ValueError):
            s.save_waveform("C1", bad, confirm=True)
    with pytest.raises(ValueError):
        s.save_setup(11, confirm=True)
    assert all("U-disk" not in c and "net_storage" not in c for c in fake.stored)


# --------------------------------------------------------------------- clock, self-cal
def test_set_clock_writes_host_time_and_reports_before_after():
    from datetime import datetime

    fake, s = mk()  # verified on the unit: no live-test switch needed
    now = datetime(2030, 5, 6, 7, 8, 9)
    out = s.set_clock(now)
    assert out["before"] == {"date": "20000101", "time": "000000"}
    assert out["after"] == {"date": "20300506", "time": "070809"} and out["difference_s"] == 0
    assert ":SYST:DATE 20300506" in fake.commands() and ":SYST:TIME 070809" in fake.commands()


def test_the_self_calibration_status_query_is_withheld_whatever_the_flags_and_sends_nothing():
    fake, s = mk(allow=True)  # even in live-test mode
    with pytest.raises(NotAllowed, match="withheld"):
        s._require_verified("system.self_calibrate_status")
    for line in (":SYSTem:SELFCal?", ":SYST:SELFC?", ":SYSTem:SELFCal", "*CAL?"):
        with pytest.raises(NotAllowed):
            s.raw_query(line) if line.endswith("?") else s.raw_write(line)
    assert fake.writes() == [] and not fake.selfcal_started
    assert not any("SELFC" in c.upper() for c in fake.commands())


def test_value_queries_that_were_not_observed_are_refused_as_unverified_with_nothing_sent():
    fake, s = mk()
    fake.state["MTESt"] = fake.state["SEARch"] = fake.state["CURSor"] = True
    fake.state["DECode"] = True
    for call in (lambda: s.decode_result(2),):  # bus 2 is read since 2026-12-10, but only with the bus on: here it is off, so the result is not queried
        with pytest.raises(NotAllowed, match="decode bus 2 is off"):
            call()
    assert fake.writes() == [] and not any("RES?" in c.upper() for c in fake.commands())


# ------------------------------------------------------------------------------ wavegen
def test_wavegen_status_parses_the_sdg_replies():
    fake, s = mk()
    st = s.wavegen_status()
    assert st["basic_wave"]["values"]["WVTP"] == "SINE" and st["output_on"] is False
    assert parse_sdg("C1:OUTP OFF,LOAD,HZ,PLRT,NOR")["flags"][:1] == ["OFF"]


def test_wavegen_limits_confirmation_and_unverified_refusal():
    fake, s = mk()
    for kw in ({"waveform": "SINE"}, {"output": False}, {"output": True, "confirm_output_load": True}):
        with pytest.raises(NotAllowed, match="unverified"):
            s.wavegen_config(**kw)
    assert fake.writes() == []  # not even `output=False`
    s.allow_unverified = True
    with pytest.raises(ValueError, match="2.5 Vpp|at most 2.5"):
        s.wavegen_config(amplitude_vpp=3.0, load="50")
    for kw in ({"amplitude_vpp": 6.0}, {"amplitude_vpp": 0}, {"frequency_hz": 5e6}, {"offset_v": 3}, {"waveform": "TRIANGLE"},
               {"load": "75"}):
        with pytest.raises(ValueError):
            s.wavegen_config(**kw)
    with pytest.raises(NotConfirmed):
        s.wavegen_config(output=True)
    assert fake.writes() == []
    st = s.wavegen_config(waveform="SINE", frequency_hz=1000, amplitude_vpp=1, offset_v=0)
    assert fake.wave["AMP"] == "1" and st["output_on"] is False
    st = s.wavegen_config(output=True, confirm_output_load=True)
    assert st["output_on"] is True
    assert s.wavegen_config(output=False)["output_on"] is False


def test_history_time_spaces_are_stripped_and_search_event_is_separate():
    fake, s = mk(allow=True)
    fake.generic[(("HISTORY", ""),)] = "ON"
    assert s.history_frames()["time"] == "07:48:09.253827"  # the unit answers with spaces after the colons
    fake.state["SEARch"] = True
    assert "event" not in s.search_results() and s.search_results(include_event=True)["event"] == 1
    s2 = Scope(fake, sleep=lambda x: None)
    assert s2.search_results()["count"] == 3  # the count is verified on the unit: no live-test switch
    with pytest.raises(NotAllowed, match="query.search_event"):
        s2.search_results(include_event=True)


# ------------------------------------------------------------------------------ history: the stop / run bracket
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("where", [":TRIG:STOP", ":HISTory:FRAMe?", ":HISTory:TIME?"])
def test_nothing_is_sent_after_an_interrupt_in_the_history_read(exc, where):
    """A Ctrl-C is not an Exception: a command may be in flight and its reply unread, so no `:TRIG:RUN` follows it."""
    fake, s = mk(allow=True)
    fake.generic[(("HISTORY", ""),)] = "ON"
    real = fake.write
    fired = []

    def write(cmd, timeout=None):
        real(cmd, timeout)
        if cmd == where and not fired:
            fired.append(len(fake.log))
            raise exc()

    fake.write = write
    with pytest.raises(exc) as info:
        s.history_frames()
    assert fired and ":TRIG:STOP" in fake.commands()[:fired[0]] and fake.commands()[fired[0]:] == []
    assert ":TRIG:RUN" not in fake.commands()
    notes = " ".join(getattr(info.value, "__notes__", []))
    assert "left STOPPED" in notes and "nothing more was sent" in notes


def test_no_run_after_the_history_frame_write_whose_error_queue_read_gets_no_answer(monkeypatch):
    """`_confirm` reports a missed error-queue reply as a ScopeError raised from the NoReply: silence, as in the waveform fetch."""
    from siglent_sds2354xhd.errors import NoReply

    fake, s = mk(allow=True)
    fake.generic[(("HISTORY", ""),)] = "ON"
    real = Scope._confirm

    def confirm(self, command):
        if command.startswith(":HISTory:FRAMe"):
            fake.errors.clear()  # the fake does not know this setter: its -113 is not what this test is about
            try:
                raise NoReply("no reply from the scope (timed out)")
            except NoReply as e:
                raise ScopeError(f"sent {command!r} but the scope did not answer the error-queue check") from e
        return real(self, command)

    monkeypatch.setattr(Scope, "_confirm", confirm)
    with pytest.raises(ScopeError, match="did not answer the error-queue check"):
        s.history_frames(frame=1)
    assert ":TRIG:STOP" in fake.commands() and ":TRIG:RUN" not in fake.commands()


def test_the_history_read_still_sets_a_running_acquisition_running_again():
    fake, s = mk(allow=True)
    fake.generic[(("HISTORY", ""),)] = "ON"
    out = s.history_frames()
    assert fake.commands().count(":TRIG:STOP") == 1 and fake.commands().count(":TRIG:RUN") == 1 and "running again" in out["acquisition"]

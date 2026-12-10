"""What the 2026-12-09 live session proved (history, advanced measurement, search event, mask test, UART decode, cursor
enable and X positions), and for every row marked: what stays refused, with nothing written."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.scpi import fmt_num
from siglent_sds2354xhd.status import cmd_refusal, setter_status
from siglent_sds2354xhd.surface import parse_uart_result

P = lambda n, *tail: (("MEASURE", ""), ("ADVANCED", ""), ("P", str(n)), *tail)  # noqa: E731


def mk(allow=False):
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    s.allow_unverified = allow
    return fake, s


def adv_on(fake, stats=True):
    fake.state["MEASure"] = True
    fake.state["MEASure:MODE"] = "ADVanced"
    fake.state["MEASure:ADVanced:STATistics"] = stats
    fake.generic[P(1)] = "ON"
    fake.generic[P(2)] = "ON"


# ------------------------------------------------------------------ the status rows
@pytest.mark.parametrize("cid", ["history.enable", "history.frame", "advanced.config", "advanced.statistics", "query.mask_counts",
                                 "query.search_event", "query.decode_result", "cursor.enable", "cursor.positions",
                                 "decode.list_view", "decode.list_view.d2", "decode.enable.other_bus"])
def test_rows_marked_verified(cid):
    assert cmd_refusal(cid) is None


@pytest.mark.parametrize("cid", ["advanced.config.other_types",
                                 "advanced.config.source2", "advanced.other_state", "advanced.statistics.reset_when_off",
                                 "cursor.source1.other_mode", "mask_test.create.other_margins", "mask_test.operate.other_state", "query.search_event.running",
                                 "query.decode_result.other_bus", "query.decode_result.other_protocol",
                                 "query.decode_result.other_format", "query.decode_result.running",
                                 "query.advanced_value.other_type", "query.advanced_statistics.when_off",
                                 "decode.list_view.other_state", "math.source1.other_operation",
                                 "decode.protocol.bus2.other_values", "decode.bus2.other_state", "decode.protocol.other_values", "display.clear_sweeps", "math.operation.other_values",
                                 "trigger.pulse.tlower.other_limit"])
def test_rows_left_unverified(cid):
    assert "unverified" in cmd_refusal(cid)


def test_setter_rows_marked_and_their_neighbours_left():
    assert setter_status("mtest", "operate") == "verified"
    assert setter_status("mtest", "reset") == "unverified"
    assert setter_status("measure.adv", "statistics") == "verified"
    assert setter_status("measure.adv", "style") == "verified"  # M2 then M1 (15:15:15)
    assert setter_status("acquire", "resolution") == "unverified" and setter_status("acquire", "srate") == "unverified"  # accepted, not applied
    assert setter_status("history", "play") == "verified"  # 15:37:23-15:37:35, history ON
    assert setter_status("decode.uart", "rxthreshold", 1) == "verified"
    assert setter_status("decode.uart", "txthreshold", 1) == "verified"
    assert setter_status("decode.uart", "rxthreshold", 2) == "verified"  # bus 2: 2026-12-10
    assert setter_status("decode.uart", "txthreshold", 2) == "verified"  # bus 2: 2026-12-10
    assert setter_status("decode.spi", "clkthreshold", 1) == "verified" and setter_status("decode.spi", "clkthreshold", 2) == "verified"
    assert setter_status("trigger.edge", "holdoff") == "verified"  # all three values seen on 2026-12-09 15:10:41
    assert setter_status("trigger.edge", "impedance") == "unverified"  # 50 ohm: never


# ---------------------------------------------------------------------------------- history
def test_history_enable_both_values_are_sent():
    fake, s = mk()
    s.area_config("history", enabled=True)
    s.area_config("history", enabled=False)
    assert [c for c in fake.writes() if "HIST" in c.upper()] == [":HISTory ON", ":HISTory OFF"]


def test_history_switch_result_says_it_stops_and_resumes_the_acquisition():
    fake, s = mk()
    for flag in (True, False):
        out = s.area_config("history", enabled=flag)
        assert any("stops the acquisition" in n and "resumes" in n for n in out["notes"])
    assert "notes" not in s.area_config("history")


def test_history_play_with_history_off_stays_refused():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("history", settings={"play": "PAUSe"})
    assert fake.writes() == []


def test_history_frames_set_read_back_and_time_parsed():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    fake.trigger_status = "Stop"
    for n in (1, 24, 48):
        out = s.history_frames(frame=n)
        assert out["frame"] == n and "notes" not in out
    assert out["time"] == "07:48:09.253827" and out["time_raw"] == "07: 48: 09. 253827"
    assert ":HISTory:FRAMe 24" in fake.writes()


def test_history_frame_must_be_positive_and_a_clipped_frame_is_reported():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    fake.trigger_status = "Stop"
    with pytest.raises(ValueError):
        s.history_frames(frame=0)
    out = s.history_frames(frame=99)
    assert out["frame"] == 48 and "reports frame 48" in out["notes"][0]


def test_history_frames_still_refused_with_history_off():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="switched off"):
        s.history_frames(frame=1)
    assert fake.writes() == [] and not any("FRAM" in c.upper() or "TIME" in c.upper() for c in fake.commands())


# ----------------------------------------------------------------------- advanced measurement
def test_advanced_config_p3_freq_c2_and_enable_are_sent_in_the_observed_state():
    fake, s = mk()
    adv_on(fake)
    fake.state["CHANnel2:SWITch"] = True
    s.advanced_config([{"item": 3, "type": "FREQ", "source1": "C2", "enabled": True}])
    s.advanced_config([{"item": 3, "enabled": False}])
    assert fake.writes() == [":MEASure:ADVanced:P3:TYPE FREQ", ":MEASure:ADVanced:P3:SOURce1 C2", ":MEASure:ADVanced:P3 ON", ":MEASure:ADVanced:P3 OFF"]


FIFTEEN = ["PKPK", "MAX", "MIN", "AMPL", "TOP", "BASE", "MEAN", "RMS", "FREQ", "PER", "RISE", "FALL", "PWID", "NWID", "DUTY"]


@pytest.mark.parametrize("ty", FIFTEEN)
def test_advanced_config_sets_each_of_the_fifteen_observed_types(ty):
    fake, s = mk()
    adv_on(fake)
    s.advanced_config([{"item": 3, "type": ty}])
    assert fake.writes() == [f":MEASure:ADVanced:P3:TYPE {ty}"]


def test_advanced_config_item_number_is_numeric_and_sources_c1_to_c4_that_are_on():
    fake, s = mk()
    adv_on(fake)
    for ch in (1, 2, 3, 4):
        fake.state[f"CHANnel{ch}:SWITch"] = True
    s.advanced_config([{"item": 4, "type": "FREQ", "source1": "C2", "enabled": True}])
    s.advanced_config([{"item": 12, "source1": "C4"}, {"item": 1, "source1": "C1"}, {"item": 3, "source1": "C3"}])
    assert fake.writes() == [":MEASure:ADVanced:P4:TYPE FREQ", ":MEASure:ADVanced:P4:SOURce1 C2", ":MEASure:ADVanced:P4 ON", ":MEASure:ADVanced:P12:SOURce1 C4",
                             ":MEASure:ADVanced:P1:SOURce1 C1", ":MEASure:ADVanced:P3:SOURce1 C3"]
    for bad in (0, 13, True, "3"):
        with pytest.raises(ValueError):
            s.advanced_config([{"item": bad, "enabled": True}])


@pytest.mark.parametrize("items,why", [
    ([{"item": 3, "type": "OVSP"}], "other_types"),  # only read at the panel, never set
    ([{"item": 4, "type": "OVSP"}], "other_types"),
    ([{"item": 3, "type": "CMEAN"}], "other_types"),
    ([{"item": 3, "type": "RISE20T80"}], "other_types"),
    ([{"item": 3, "source2": "C2"}], "source2"),
    ([{"item": 4, "source2": "C1"}], "source2"),
])
def test_advanced_config_unobserved_values_are_refused_and_nothing_is_written(items, why):
    fake, s = mk()
    adv_on(fake)
    for ch in (1, 2, 3):
        fake.state[f"CHANnel{ch}:SWITch"] = True
    with pytest.raises(NotAllowed, match=why):
        s.advanced_config(items)
    assert fake.writes() == []


def test_advanced_config_type_all_is_not_a_settable_type():
    fake, s = mk()
    adv_on(fake)
    with pytest.raises(ValueError, match="unknown measurement type"):
        s.advanced_config([{"item": 4, "type": "ALL"}])  # `ALL` was only read (an item that was off), never set
    assert fake.writes() == []


def test_advanced_config_source_that_is_off_is_still_refused_with_nothing_written():
    fake, s = mk()
    adv_on(fake)
    fake.state["CHANnel3:SWITch"] = False
    with pytest.raises(ScopeError, match="is off"):
        s.advanced_config([{"item": 4, "type": "FREQ", "source1": "C3"}])
    assert fake.writes() == []


@pytest.mark.parametrize("state", ["measurement off", "simple mode"])
def test_advanced_setters_are_refused_outside_measurement_on_and_advanced_mode(state):
    fake, s = mk()
    adv_on(fake)
    if state == "measurement off":
        fake.state["MEASure"] = False
    else:
        fake.state["MEASure:MODE"] = "SIMPle"
    for call in (lambda: s.advanced_config([{"item": 3, "enabled": True}]), lambda: s.advanced_config(statistics=True),
                 lambda: s.advanced_config(reset_statistics=True)):
        with pytest.raises(NotAllowed, match="other_state"):
            call()
    assert fake.writes() == []


def test_advanced_statistics_on_off_and_reset():
    fake, s = mk()
    adv_on(fake, stats=False)
    s.advanced_config(statistics=True)
    s.advanced_config(reset_statistics=True)
    s.advanced_config(statistics=False)
    assert fake.writes() == [":MEAS:ADV:STATistics ON", ":MEAS:ADV:STATistics:RESet", ":MEAS:ADV:STATistics OFF"]


def test_advanced_statistics_through_settings_is_the_same_path_with_the_same_checks():
    fake, s = mk()
    adv_on(fake, stats=False)
    s.advanced_config(settings={"statistics": True})
    assert fake.writes() == [":MEASure:ADVanced:STATistics ON"] or fake.writes() == [":MEAS:ADV:STATistics ON"]
    with pytest.raises(ValueError, match="twice"):
        s.advanced_config(statistics=True, settings={"statistics": True})
    fake.state["MEASure"] = False
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="other_state"):
        s.advanced_config(settings={"statistics": False})
    assert len(fake.writes()) == n


def test_advanced_reset_needs_statistics_on_and_style_stays_refused():
    fake, s = mk()
    adv_on(fake, stats=False)
    with pytest.raises(NotAllowed, match="reset_when_off"):
        s.advanced_config(reset_statistics=True)
    with pytest.raises(NotAllowed, match="reset_when_off"):
        s.advanced_config(statistics=False, reset_statistics=True)
    assert fake.writes() == []


def test_advanced_values_p2_ovsp_and_p1_all_six_statistics():
    fake, s = mk()
    adv_on(fake)
    out = s.advanced_values([1, 2], ["MEAN"])
    assert out["values"]["P2"]["value"] == 1.5 and out["statistics"]["P2"] == {"MEAN": 1.5}
    out = s.advanced_values([1], ["CURRent", "MEAN", "MAXimum", "MINimum", "STDev", "COUNt"])
    assert len(out["statistics"]["P1"]) == 6 and not fake.wedged


@pytest.mark.parametrize("ty", FIFTEEN + ["OVSP"])
def test_advanced_values_and_all_six_statistics_for_every_observed_type(ty):
    fake, s = mk()
    adv_on(fake)
    fake.generic[P(2, ("TYPE", ""))] = ty
    out = s.advanced_values([2], ["CURRent", "MEAN", "MAXimum", "MINimum", "STDev", "COUNt"])
    assert out["values"]["P2"]["value"] == 1.5 and len(out["statistics"]["P2"]) == 6 and not fake.wedged


@pytest.mark.parametrize("ty", ["CMEAN", "ALL", "RISE20T80", "DELAY", "AREA"])
def test_advanced_values_of_a_type_never_observed_is_refused_with_no_value_query(ty):
    fake, s = mk()
    adv_on(fake)
    fake.generic[P(2, ("TYPE", ""))] = ty
    for stats in (None, ["MEAN"], ["COUNt"]):
        with pytest.raises(NotAllowed, match="other_type"):
            s.advanced_values([2], stats)
    assert not any(c.endswith("VAL?") or "STAT?" in c for c in fake.commands()) and not fake.wedged


def test_advanced_values_with_measurement_off_or_wrong_mode_or_item_off_still_send_no_query():
    fake, s = mk()
    adv_on(fake)
    fake.state["MEASure"] = False
    out = s.advanced_values([1, 2], ["MEAN", "COUNt"])
    assert out["values"] == {} and "switched off" in out["skipped"]["P1"]
    fake.state["MEASure"] = True
    fake.state["MEASure:MODE"] = "SIMPle"
    with pytest.raises(NotAllowed):
        s.advanced_values([1], ["MEAN"])
    assert not any(c.endswith("VAL?") or "STAT?" in c for c in fake.commands()) and not fake.wedged


def test_a_value_or_statistic_answered_with_stars_is_null_with_a_note_never_a_number():
    fake, s = mk()
    adv_on(fake)
    fake.adv_unmeasurable = {2}
    out = s.advanced_values([1, 2], ["MEAN", "COUNt"])
    assert out["values"]["P1"]["value"] == 1.5 and out["values"]["P2"]["value"] is None
    assert out["statistics"]["P2"] == {"MEAN": None, "COUNt": None} and out["statistics"]["P1"]["MEAN"] == 1.5
    notes = " ".join(out["notes"])
    assert "not measurable" in notes and "'****'" in notes and "statistics_off" not in out and not fake.wedged


def test_statistics_off_answers_text_and_is_reported_as_off_not_as_a_number():
    fake, s = mk()
    adv_on(fake, stats=False)
    out = s.advanced_values([1], ["MEAN"])
    assert out["statistics"]["P1"]["MEAN"] is None and out["statistics_off"] is True
    assert "OFF" in out["notes"][-1] and out["values"]["P1"]["value"] == 1.5 and not fake.wedged
    assert [c for c in fake.commands() if "STAT?" in c] == [":MEAS:ADV:P1:STAT? MEAN"]


@pytest.mark.parametrize("items,stats", [([1], ["COUNt"]), ([1], ["MEAN", "MAXimum"]), ([1, 2], ["MEAN"]), ([2], ["MEAN"])])
def test_statistics_off_only_p1_mean_may_be_asked(items, stats):
    fake, s = mk()
    adv_on(fake, stats=False)
    with pytest.raises(NotAllowed, match="when_off"):
        s.advanced_values(items, stats)
    assert not any("STAT?" in c for c in fake.commands()) and not fake.wedged


# --------------------------------------------------------------------------------- search event
def test_search_event_is_sent_stopped_and_refused_running():
    fake, s = mk()
    fake.state["SEARch"] = True
    with pytest.raises(NotAllowed, match="running"):
        s.search_results(include_event=True)  # fake default: Auto
    assert not any("EVEN" in c.upper() for c in fake.commands())
    fake.trigger_status = "Stop"
    assert s.search_results(include_event=True)["event"] == 1


def test_search_event_other_mode_and_search_off_stay_refused():
    fake, s = mk()
    fake.trigger_status = "Stop"
    with pytest.raises(NotAllowed, match="switched off"):
        s.search_results(include_event=True)
    fake.state["SEARch"] = True
    fake.generic[(("SEARCH", ""), ("MODE", ""))] = "PULSe"
    with pytest.raises(NotAllowed, match="other_modes"):
        s.search_results(include_event=True)
    assert not any("EVEN" in c.upper() for c in fake.commands())


# ----------------------------------------------------------------------------------- mask test
def test_mask_counts_are_three_integers_plus_the_raw_text():
    fake, s = mk()
    fake.state["MTESt"] = True
    out = s.mask_counts()
    assert out["counts"] == {"fail": 0, "pass": 0, "total": 0} and out["raw"] == "FAIL,0,PASS,0,TOTAL,0" and out["operating"] is False
    s.area_config("mask_test", settings={"operate": True})
    assert ":MTESt:OPERate ON" in fake.writes()
    out = s.mask_counts()
    assert out["counts"] == {"fail": 0, "pass": 38, "total": 38} and out["raw"] == "FAIL,0,PASS,38,TOTAL,38" and out["operating"] is True
    s.area_config("mask_test", settings={"operate": False})
    assert s.mask_counts()["counts"]["total"] == 38  # kept after operate OFF, as observed


def test_mask_counts_of_another_shape_are_returned_raw_with_a_note():
    fake, s = mk()
    fake.state["MTESt"] = True
    orig = fake.respond

    def respond(c):
        return b"1,2,3\n" if c.strip().upper().startswith(":MTES:COUN?") else orig(c)

    fake.respond = respond
    out = s.mask_counts()
    assert out["counts"] is None and out["raw"] == "1,2,3" and "not the" in out["notes"][0]


def test_mask_counts_still_refused_with_the_mask_test_off():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="switched off"):
        s.mask_counts()
    assert not any("COUN" in c.upper() for c in fake.commands()) and not fake.wedged


def test_mask_operate_needs_the_mask_test_on_before_the_call():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="operate.other_state"):
        s.area_config("mask_test", settings={"operate": True})  # mask test off
    fake.state["MTESt"] = True
    for kw in ({"enabled": True}, {"enabled": False}):  # switched in the same call: not observed
        with pytest.raises(NotAllowed, match="operate.other_state"):
            s.area_config("mask_test", settings={"operate": True}, **kw)
    with pytest.raises(NotAllowed, match="unverified"):
        s.area_config("mask_test", settings={"reset": "ON"})  # the neighbour setter
    assert fake.writes() == []


# ------------------------------------------------------------------------------------- decode
UART_TEXT = "uart,rx,rx_err;\nS,;\nD,;\nS,;\n2,;\nuart,tx,tx_err;\nS,;\nD,;\nS,;\n2,;"


def decode_ready(fake, stopped=True, proto="UART", fmt="ASCii", bus=1):
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", str(bus)))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("FORMAT", ""))] = fmt
    if stopped:
        fake.trigger_status = "Stop"


def test_decode_result_uart_is_parsed_and_the_raw_text_kept():
    fake, s = mk()
    decode_ready(fake)
    out = s.decode_result(1)
    assert out["result"] == UART_TEXT and out["length"] == len(UART_TEXT)
    assert out["uart"] == {"rx": ["S", "D", "S", "2"], "tx": ["S", "D", "S", "2"], "rx_text": "SDS2", "tx_text": "SDS2"}
    assert any(c.upper().startswith(":DEC:BUS1:RES?") for c in fake.commands()) and not fake.wedged


@pytest.mark.parametrize("kw,why", [({"proto": "FLEXray"}, "other_protocol"), ({"fmt": "HEX"}, "other_format"),
                                    ({"stopped": False}, "running")])
def test_decode_result_unobserved_state_is_refused_before_the_result_query(kw, why):
    fake, s = mk()
    decode_ready(fake, **kw)
    with pytest.raises(NotAllowed, match=why):
        s.decode_result(1)
    assert not any("RES?" in c.upper() for c in fake.commands()) and not fake.wedged


def test_decode_result_bus2_pair_not_read_is_refused_with_no_write_or_result_query_and_off_states_still_refuse():
    fake, s = mk()
    decode_ready(fake, bus=2)  # UART in ASCii on bus 2: never read there (since 2026-12-10 bus 2 is read for UART HEX, IIC, SPI and CAN HEX only)
    with pytest.raises(NotAllowed, match="other_bus"):
        s.decode_result(2)
    assert fake.writes() == [] and not any("RES?" in c.upper() for c in fake.commands())
    fake2, s2 = mk()
    with pytest.raises(NotAllowed, match="decode is switched off"):
        s2.decode_result(1)
    fake2.state["DECode"] = True
    with pytest.raises(NotAllowed, match="bus 1 is off"):
        s2.decode_result(1)
    assert not any("RES?" in c.upper() for c in fake2.commands())


def test_decode_result_text_longer_than_max_chars_is_not_parsed():
    fake, s = mk()
    decode_ready(fake)
    out = s.decode_result(1, max_chars=20)
    assert out["truncated"] is True and "uart" not in out and "raw text" in out["notes"][0]


@pytest.mark.parametrize("text", [
    "",
    "S,;\nD,;",  # no header
    "uart,rx,rx_err;\nS,;\nD,;",  # no tx block
    "uart,tx,tx_err;\nS,;\nuart,rx,rx_err;\nS,;",  # wrong order
    "uart,rx,tx_err;\nS,;\nuart,tx,tx_err;\nS,;",  # header mismatch
    "uart,rx,rx_err;\nLF,;\nuart,tx,tx_err;\nS,;",  # a token longer than one character
    "uart,rx,rx_err;\nS,PE;\nuart,tx,tx_err;\nS,;",  # a non-empty error field
    "uart,rx,rx_err;\nS,;\nuart,tx,tx_err;\nS,;\nextra",  # trailing text
    "uart,rx,rx_err;\nS,;\nuart,rx,rx_err;\nS,;\nuart,tx,tx_err;\nS,;",  # repeated block
    "iic,addr,data;\nA,;",  # another protocol
])
def test_parse_uart_result_returns_none_for_any_other_shape(text):
    assert parse_uart_result(text) is None


def test_parse_uart_result_accepts_empty_channels_and_the_observed_text():
    assert parse_uart_result(UART_TEXT)["rx_text"] == "SDS2"
    assert parse_uart_result(UART_TEXT + "\n")["tx"] == ["S", "D", "S", "2"]
    assert parse_uart_result("uart,rx,rx_err;\nuart,tx,tx_err;") is None  # empty blocks were never seen (round 41)


def test_uart_thresholds_verified_for_bus_1_only_with_the_coupling_note():
    fake, s = mk()
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("PROTOCOL", ""))] = "UART"
    out = s.decode_config(1, settings={"rxthreshold": 1.65})
    assert ":DEC:BUS1:UART:RXTH 1.65" in [c.upper().replace("RXTHRESHOLD", "RXTH") for c in fake.writes()] or any(
        "RXTH" in c.upper() and "1.65" in c for c in fake.writes())
    assert any("also changed the tx threshold" in n for n in out["notes"])
    s.decode_config(1, settings={"txthreshold": 1.65})
    fake2, s2 = mk()
    fake2.state["DECode"] = True
    fake2.generic[(("DECODE", ""), ("BUS", "2"))] = "ON"
    fake2.generic[(("DECODE", ""), ("BUS", "2"), ("PROTOCOL", ""))] = "UART"
    for key, val in (("rxthreshold", 0.5), ("txthreshold", 0.5)):
        s2.decode_config(2, settings={key: val})  # bus 2 (2026-12-10): UART selected on bus 2, bus 2 ON
    assert setter_status("decode.spi", "clkthreshold", 1) == "verified" and setter_status("decode.spi", "clkthreshold", 2) == "verified"
    assert [c.split(" ")[0] for c in fake2.writes() if "THR" in c.upper()] == [":DECode:BUS2:UART:RXTHreshold", ":DECode:BUS2:UART:TXTHreshold"]


# ------------------------------------------------------------------------------------- cursors
def test_cursor_enable_and_x_positions_in_manual_x():
    fake, s = mk()
    out = s.cursor_config(enabled=True, x1=-2e-4, x2=3e-4)
    cmds = [c for c in fake.writes()]
    assert cmds[0] == ":CURS ON" and cmds[1].startswith(":CURS:X1 -2") and cmds[2].startswith(":CURS:X2 3")
    assert out["enabled"] is True and "positions_set" not in out
    s.cursor_config(enabled=False)
    assert fake.writes()[-1] == ":CURS OFF"
    assert not any("MIT" in c.upper() or "SOUR2" in c.upper() for c in fake.commands())


def test_cursor_positions_only_when_the_mode_reads_an_observed_one_after_switching_on():
    for mode in ("MEASure", "MANual,Y"):  # x positions were never set in these two
        fake, s = mk()
        fake.state["CURSor:MODE"] = mode
        out = s.cursor_config(enabled=True, x1=1e-4)
        assert fake.writes() == [":CURS ON"] and out["positions_set"] is False
        assert any("positions NOT set" in n for n in out["notes"]) and not fake.wedged
    for mode in ("MANual,X", "MANual,XY", "TRACk"):
        fake, s = mk()
        fake.state["CURSor:MODE"] = mode
        s.cursor_config(enabled=True, x1=1e-4)
        assert fake.writes()[-1].startswith(":CURS:X1")


def test_cursor_positions_with_cursors_already_on_read_the_mode_first():
    fake, s = mk()
    fake.state["CURSor"] = True
    fake.state["CURSor:MODE"] = "MANual,Y"
    out = s.cursor_config(x2=1e-4)
    assert fake.writes() == [] and out["positions_set"] is False
    fake.state["CURSor:MODE"] = "MANual,X"
    s.cursor_config(x2=1e-4)
    assert fake.writes()[0].startswith(":CURS:X2")
    fake.state["CURSor:MODE"] = "TRACk"  # x2 was never set in TRACk, x1 was
    out = s.cursor_config(x1=1e-4, x2=2e-4)
    assert fake.writes()[-1].startswith(":CURS:X1") and out["positions_set"] is False


def test_cursor_positions_with_cursors_off_are_refused():
    fake, s = mk()
    with pytest.raises(ScopeError, match="cursors are off"):
        s.cursor_config(x1=1e-4)
    with pytest.raises(ScopeError, match="cursors are off"):
        s.cursor_config(enabled=False, x1=1e-4)
    assert fake.writes() == []


# ------------------------------------------------------- 13:38 evidence: trigger, math, decode list view
def test_setter_rows_of_the_13_38_run():
    for g, k in (("trigger.pulse", "source"), ("trigger.pulse", "tlower"), ("trigger.slope", "source"), ("trigger.uart", "ttype")):
        assert setter_status(g, k) == "verified", (g, k)
    assert setter_status("function", "source1", 1) == "verified"
    assert setter_status("function", "source1", 2) == "verified" and setter_status("function", "source1", 4) == "verified"  # 15:31:44-49
    assert setter_status("function", "fft_span", 2) == "verified"  # 2026-12-10: the FFT fields were set on F2-F4
    assert setter_status("function", "fft_autoset", 2) == "unverified" and setter_status("function", "label", 2) == "unverified"  # index rule: F1 only
    for g, k, n in (("function", "label_text", 1), ("function", "diff_dx", 1), ("function", "fft_reset", 1), ("trigger.video", "fcnt", None)):
        assert setter_status(g, k, n) != "verified", (g, k, n)
    for g, k, n in (("function", "source2", 1), ("function", "invert", 1), ("function", "position", 1), ("function", "scale", 1)):
        assert setter_status(g, k, n) == "verified", (g, k, n)  # 2026-12-10, under ADD


@pytest.mark.parametrize("ttype", ["RX", "TX"])
def test_uart_trigger_ttype_both_values(ttype):
    fake, s = mk()
    s.trigger_config(type="UART", settings={"ttype": ttype})
    assert any(c.upper().startswith(":TRIGGER:UART:TTYPE") and c.endswith(ttype) for c in fake.writes())


@pytest.mark.parametrize("ttype", ["START", "RX,TX", "ALL", ""])
def test_uart_trigger_ttype_other_values_are_refused_with_nothing_sent(ttype):
    fake, s = mk()
    s.trigger_config(type="UART")  # selects the type; any write so far is the type switch
    n = len(fake.writes())
    with pytest.raises((ValueError, NotAllowed)):
        s.trigger_config(settings={"ttype": ttype})
    assert len(fake.writes()) == n


@pytest.mark.parametrize("typ", ["PULSe", "SLOPe"])
def test_pulse_and_slope_source_c1_to_c4_that_is_on_and_not_an_off_channel(typ):
    fake, s = mk()
    for ch in (2, 3, 4):
        fake.state[f"CHANnel{ch}:SWITch"] = True
    for src in ("C2", "C1", "C3", "C4"):
        s.trigger_config(type=typ, settings={"source": src})
        assert fake.writes()[-1].upper().endswith(f"SOURCE {src}")
    fake.state["CHANnel4:SWITch"] = False
    n = len(fake.writes())
    with pytest.raises(ScopeError, match="is off"):
        s.trigger_config(settings={"source": "C4"})
    assert len(fake.writes()) == n


def tlow_writes(fake):
    return [c for c in fake.writes() if "TLOW" in c.upper()]


def test_pulse_tlower_is_numeric_and_a_neighbour_stays_refused():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "INNer", "tupper": 2.4e-4})
    out = s.trigger_config(settings={"tlower": 1.8e-4})
    assert [c.upper().endswith("TLOWER " + fmt_num(1.8e-4).upper()) for c in tlow_writes(fake)] == [True]
    assert out["applied"] is True and out["settings"]["tlower"] == pytest.approx(1.8e-4)
    with pytest.raises(NotAllowed, match="unverified"):
        s.trigger_config(type="EDGE", settings={"impedance": "ONEMeg"})  # not observed: refused with nothing sent


@pytest.mark.parametrize("limit", ["INNer", "GREATerthan"])
def test_pulse_tlower_is_sent_under_the_limits_where_it_was_applied(limit):
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": limit})
    out = s.trigger_config(settings={"tlower": 1.5e-4})  # the limit is read by the driver, not given
    assert len(tlow_writes(fake)) == 1 and out["applied"] is True and out["settings"]["tlower"] == pytest.approx(1.5e-4)
    assert ":TRIG:PULS:LIM?" in fake.commands()


def test_pulse_tlower_under_outer_is_sent_and_read_back_and_a_failure_to_apply_is_reported():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "OUTer"})
    # as at 13:57:04: the upper limit was not set first, the unit accepts tlower without error and does not apply it
    before = s.trigger_config()["settings"]["tlower"]
    out = s.trigger_config(settings={"tlower": 1.0e-4})
    assert len(tlow_writes(fake)) == 1 and out["settings"]["tlower"] == before and out["applied"] is False and fake.errors == []
    assert any("OUTer" in n and "did not apply" in n and "13:57:04" in n for n in out["notes"])


def test_pulse_tupper_and_tlower_in_one_call_write_tupper_first_and_tlower_applies_under_outer():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "OUTer"})
    start = len(fake.writes())
    out = s.trigger_config(settings={"tlower": 1.0e-4, "tupper": 2.0e-4})  # given in the other order on purpose
    w = [c.upper() for c in fake.writes()[start:]]
    i_up = next(i for i, c in enumerate(w) if "TUPPER " in c)
    i_low = next(i for i, c in enumerate(w) if "TLOWER " in c)
    assert i_up < i_low
    assert out["applied"] is True and out["settings"]["tlower"] == pytest.approx(1.0e-4)


def test_pulse_tlower_under_lessthan_and_with_an_unreadable_limit_is_refused_before_sending():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "LESSthan"})
    with pytest.raises(NotAllowed, match="other_limit|never sent"):
        s.trigger_config(settings={"tlower": 1e-4})
    # the type is switched in the same call without `limit`: the limit cannot be read first, so nothing is sent at all
    fake2, s2 = mk()
    with pytest.raises(NotAllowed, match="other_limit|never sent"):
        s2.trigger_config(type="PULSe", settings={"tlower": 1e-4})
    assert fake.writes()[-1].upper().endswith("LIMIT LESSTHAN") and tlow_writes(fake) == [] and fake2.writes() == []
    out = s2.trigger_config(type="PULSe", settings={"limit": "GREATerthan", "tlower": 1e-4})  # limit given: judged on it
    assert out["applied"] is True


def test_pulse_limit_and_tlower_in_one_call_apply_the_limit_first_read_it_back_and_then_send_tlower():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "LESSthan"})
    start = len(fake.commands())
    out = s.trigger_config(settings={"limit": "INNer", "tlower": 1.5e-4})
    cmds = [c for c in fake.commands()[start:] if "PULS" in c.upper()]
    i_lim = next(i for i, c in enumerate(cmds) if c.upper().endswith("LIMIT INNER"))
    i_back = next(i for i, c in enumerate(cmds) if i > i_lim and c.upper().endswith("LIM?"))
    i_low = next(i for i, c in enumerate(cmds) if "TLOWER " in c.upper())
    assert i_lim < i_back < i_low  # limit written, read back, only then tlower
    assert out["applied"] is True and out["settings"]["limit"] == "INNer"


def test_pulse_tlower_is_not_sent_when_the_limit_write_was_ignored_and_the_read_back_is_a_refused_limit():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "LESSthan"})
    real = fake.write

    def write(cmd, *a, **k):
        if cmd.upper().endswith("LIMIT INNER"):
            return  # the unit ignores this limit write: the limit stays LESSthan
        real(cmd, *a, **k)
    fake.write = write
    with pytest.raises(NotAllowed, match="other_limit"):
        s.trigger_config(settings={"limit": "INNer", "tlower": 1.0e-4})
    assert tlow_writes(fake) == []
    assert ":TRIG:PULS:LIM?" in fake.commands()


def math_on(fake, op="ADD"):
    fake.state["FUNCtion1"] = True
    fake.state["FUNCtion1:OPERation"] = op
    fake.state["CHANnel2:SWITch"] = True


def test_math_source1_on_function_1_operation_add_function_on():
    fake, s = mk()
    math_on(fake)
    for src in ("C2", "C1"):
        out = s.math_config(1, settings={"source1": src})
        assert out["settings"]["source1"] == src and out["applied"] is True
    assert [c for c in fake.writes() if "SOUR" in c.upper()] == [":FUNCtion1:SOURce1 C2", ":FUNCtion1:SOURce1 C1"]


def test_math_source1_refused_for_other_functions_operations_and_off_channels_with_nothing_sent():
    fake, s = mk()
    math_on(fake)
    with pytest.raises(NotAllowed, match="index"):
        s.math_config(2, settings={"source1": "C1", "label": True})  # label was set on F1 only
    for op in ("SUBTract", "FILTer", "INTegrate"):
        fake.state["FUNCtion1:OPERation"] = op
        with pytest.raises(NotAllowed, match="other_operation"):
            s.math_config(1, settings={"source1": "C1"})
    fake.state["FUNCtion1:OPERation"] = "ADD"
    with pytest.raises(NotAllowed, match="other_operation"):  # SUBTract is set now, but source1 under it never was
        s.math_config(1, settings={"operation": "SUBTract", "source1": "C1"})
    with pytest.raises(NotAllowed, match="other_operation"):  # FILTer is a value that was set, but source1 under it never was
        s.math_config(1, settings={"operation": "FILTer", "source1": "C1"})
    fake.state["CHANnel3:SWITch"] = False
    with pytest.raises(ScopeError, match="is off"):
        s.math_config(1, settings={"source1": "C3"})
    assert fake.writes() == []


def fcmds(fake):
    return [c for c in fake.commands() if c.upper().startswith(":FUNC")]


def test_math_source1_under_fft_function_on_is_sent_and_the_fake_answers_it_like_the_unit():
    fake, s = mk()
    math_on(fake, "FFT")
    for src in ("C2", "C1"):  # 13:57:06-13:57:07
        out = s.math_config(1, settings={"source1": src})
        assert out["settings"]["source1"] == src and out["applied"] is True
    assert [c for c in fake.writes() if "SOUR" in c.upper()] == [":FUNCtion1:SOURce1 C2", ":FUNCtion1:SOURce1 C1"]
    assert not s.dead and fake.errors == []


def test_math_operation_and_source1_in_one_call_apply_the_operation_first_then_gate_on_the_operation_in_force():
    fake, s = mk()
    math_on(fake, "FFT")
    out = s.math_config(1, settings={"operation": "ADD", "source1": "C2"})
    assert out["applied"] is True and out["operation"] == "ADD" and out["settings"]["source1"] == "C2"
    cmds = fcmds(fake)
    first_src_query = next(i for i, c in enumerate(cmds) if "SOUR" in c.upper() and c.endswith("?"))
    assert any(c.startswith(":FUNCtion1:OPERation ADD") for c in cmds[:first_src_query])  # the operation went out before any source1 query
    assert not s.dead and fake.errors == []
    # a requested operation that was never set with source1, or whose read-back is not ADD/FFT: nothing sent / source1 not sent
    fake2, s2 = mk()
    math_on(fake2, "ADD")
    with pytest.raises(NotAllowed, match="other_operation"):
        s2.math_config(1, settings={"operation": "FILTer", "source1": "C2"})
    assert fake2.writes() == []
    real = fake2.write

    def write(cmd, *a, **k):
        real(cmd, *a, **k)
        if "OPERation FFT" in cmd:
            fake2.state["FUNCtion1:OPERation"] = "SUBTract"  # the unit ends in another operation than asked
    fake2.write = write
    with pytest.raises(NotAllowed, match="other_operation") as ei:
        s2.math_config(1, settings={"operation": "FFT", "source1": "C2"})
    assert not any("SOURce1 " in c for c in fake2.writes())
    # R36-7: the refusal says the operation was already written, and to what
    assert "The operation write WAS sent" in str(ei.value)
    assert "FFT was written" in str(ei.value) and "now reports SUBTract" in str(ei.value)
    assert any("OPERation FFT" in c for c in fake2.writes())


@pytest.mark.parametrize("op,field,value,prefix", [("FILTer", "filter_type", "HPASs", ":FUNCtion1:FILTer:TYPe"),
                                                   ("FFT", "fft_window", "RECTangle", ":FUNCtion1:FFT:WINDow")])
def test_math_operation_specific_field_with_an_operation_change_is_written_after_the_operation(op, field, value, prefix):
    fake, s = mk()
    math_on(fake, "ADD")
    out = s.math_config(1, settings={"operation": op, field: value})
    writes = fake.writes()
    i_op = next(i for i, c in enumerate(writes) if c.startswith(":FUNCtion1:OPERation"))
    i_field = next(i for i, c in enumerate(writes) if c.startswith(prefix + " "))
    assert i_op < i_field  # never written under the old operation
    cmds = fcmds(fake)
    # the operation is re-read before the field's own before-read goes out
    i_reread = next(i for i, c in enumerate(cmds) if i > cmds.index(next(c for c in cmds if c.startswith(":FUNCtion1:OPERation "))) and c.endswith("OPER?"))
    assert i_reread < next(i for i, c in enumerate(cmds) if c.startswith(prefix + "?"))
    assert out["operation"] == op and not s.dead and fake.errors == []


def test_math_field_not_valid_for_the_new_operation_is_refused_with_nothing_written_after_the_operation():
    fake, s = mk()
    math_on(fake, "ADD")
    with pytest.raises(ScopeError, match="belongs to the"):
        s.math_config(1, settings={"operation": "FFT", "filter_type": "HPASs"})
    assert not any("FILT" in c.upper() and "TYPE" in c.upper() for c in fake.writes())
    # the unit ends in another operation than asked: the field is checked against the one read back, after the operation only
    fake2, s2 = mk()
    math_on(fake2, "ADD")
    real = fake2.write

    def write(cmd, *a, **k):
        real(cmd, *a, **k)
        if "OPERation FILTer" in cmd:
            fake2.state["FUNCtion1:OPERation"] = "FFT"
    fake2.write = write
    with pytest.raises(ScopeError, match="belongs to the FILTer"):
        s2.math_config(1, settings={"operation": "FILTer", "filter_type": "HPASs"})
    assert [c for c in fake2.writes()] == [":FUNCtion1:OPERation FILTer"]


ALL_OPERATIONS = ("ADD", "SUBTract", "MULTiply", "DIVision", "INTegrate", "DIFF", "FFT", "SQRT", "ERES", "AVERage", "ABSolute", "SIGN", "IDENtity",
                  "NEGation", "EXP", "TEN", "LN", "LOG", "INTErpolate", "MAXHold", "MINHold", "FILTer")


@pytest.mark.parametrize("op", ALL_OPERATIONS)
def test_math_every_operation_of_the_guide_was_set_and_is_sent_with_the_function_on(op):
    fake, s = mk()
    math_on(fake)
    out = s.math_config(1, settings={"operation": op})
    assert out["operation"] == op and out["applied"] is True and not s.dead and fake.errors == []
    assert f":FUNCtion1:OPERation {op}" in fake.writes()


def test_math_operation_not_in_the_guide_is_refused_before_sending():
    fake, s = mk()
    math_on(fake)
    with pytest.raises(ValueError):
        s.math_config(1, settings={"operation": "SQUARE"})
    assert fake.writes() == []


def f_on(fake, n, op="ADD"):
    fake.respond(f":FUNCtion{n} ON")
    fake.respond(f":FUNCtion{n}:OPERation {op}")
    fake.state["CHANnel2:SWITch"] = True


@pytest.mark.parametrize("n", [2, 3, 4])
def test_math_f2_to_f4_on_off_operation_add_and_source1_work(n):
    fake, s = mk()
    s.math_config(n, enabled=True)
    out = s.math_config(n, settings={"operation": "ADD"})
    assert out["operation"] == "ADD" and out["applied"] is True
    for src in ("C2", "C1"):
        fake.state["CHANnel2:SWITch"] = True
        out = s.math_config(n, settings={"source1": src})
        assert out["settings"]["source1"] == src and out["applied"] is True
    s.math_config(n, enabled=False)
    assert [c for c in fake.writes() if c.startswith(f":FUNC{n} ")] == [f":FUNC{n} ON", f":FUNC{n} OFF"]


@pytest.mark.parametrize("n", [2, 3, 4])
@pytest.mark.parametrize("kw", [{"settings": {"label": True}}, {"settings": {"invert": True}}, {"settings": {"scale": 5e4}},
                                {"settings": {"label_text": "FA"}}, {"settings": {"operation": "FFT", "fft_autoset": "NORMal"}}])
def test_math_f2_to_f4_fields_set_on_f1_only_stay_refused_with_nothing_sent(n, kw):
    # 2026-12-10: F2-F4 were set for the operations, source1, source2, position, FFT and filter fields; the rest was F1 only or never applied
    fake, s = mk()
    f_on(fake, n)
    with pytest.raises(NotAllowed, match="index|unverified"):
        s.math_config(n, **kw)
    assert fake.writes() == []


def test_math_f2_source1_under_another_operation_is_refused():
    fake, s = mk()
    f_on(fake, 2, "FFT")
    with pytest.raises(NotAllowed, match="unverified"):
        s.math_config(2, settings={"source1": "C1"})
    assert fake.writes() == []


@pytest.mark.parametrize("fn", ["invert", "position", "scale", "source2", "label"])
def test_math_generic_setters_are_unverified_so_nothing_reads_them_under_fft(fn):
    # since 2026-12-10 these were set under ADD only: under FFT they are refused (math.generic.other_operation), nothing sent
    fake, s = mk()
    math_on(fake, "FFT")
    val = {"invert": True, "position": 0.5, "scale": 5e4, "source2": "C2", "label": True}[fn]
    with pytest.raises(NotAllowed, match="unverified"):
        s.math_config(1, settings={fn: val})
    assert fake.writes() == [] and not any(c.upper().startswith(":FUNCTION1:INV") for c in fcmds(fake))


def test_math_settings_while_the_function_is_off_are_refused_before_sending():
    fake, s = mk()
    with pytest.raises(ScopeError, match="function 1 is off.*nothing was sent"):
        s.math_config(1, settings={"operation": "FFT"})
    with pytest.raises(ScopeError, match="is off"):
        s.math_config(1, settings={"operation": "FFT"}, enabled=False)
    assert fake.writes() == []
    out = s.math_config(1, settings={"operation": "FFT"}, enabled=True)  # switched on in the same call: applied
    assert out["operation"].upper().startswith("FFT") and out["applied"] is True


def test_math_read_back_under_fft_does_not_send_invert_and_does_not_latch():
    fake, s = mk()
    math_on(fake)
    out = s.math_config(1, settings={"operation": "FFT"})
    assert out["operation"].upper().startswith("FFT") and not s.dead and fake.errors == []
    assert not any("INV" in c.upper() for c in fake.commands()[-40:] if c.upper().startswith(":FUNC"))
    assert {"invert"} <= set(out["not_read"]) and "invert" not in out["settings"]
    assert {"position", "scale", "source2"} <= set(out["settings"])  # these answered under FFT (15:30:16)
    assert any("invert is not read under FFT" in n for n in out["notes"])
    out = s.math_config(1)  # a plain read under FFT: still no INVert
    assert not s.dead and not any("INV?" in c.upper() for c in fake.commands())
    back = s.math_config(1, settings={"operation": "ADD"})  # and back to ADD: the full set is read again
    assert back["settings"]["invert"] is False and "invert" not in back.get("not_read", [])


def read_headers(fake, start):
    """The function-1 queries since command number `start`, as `SOURce1`-style leaf names (everything after `:FUNC...1:`)."""
    import re

    out = []
    for c in fake.commands()[start:]:
        m = re.match(r"(?i):FUNC(?:tion)?1:(.*)\?$", c)
        if m:
            out.append(re.sub(r"([A-Za-z]{4})[A-Za-z]*", r"\1", m.group(1)).upper())  # SOURce1 -> SOUR1, LABel:TEXT -> LABE:TEXT
    return out


OBSERVED_UNDER_FFT = {"OPER", "SOUR1", "SOUR2", "SCAL", "POSI", "LABE", "LABE:TEXT"}


def test_math_read_under_fft_function_on_sends_only_what_was_observed_under_fft():
    fake, s = mk()
    math_on(fake, "FFT")
    start = len(fake.commands())
    out = s.math_config(1)
    heads = set(read_headers(fake, start))
    assert {"SOUR1", "SOUR2", "SCAL", "POSI", "LABE", "LABE:TEXT", "OPER"} <= heads  # 13:57 and 15:30:16
    extra = {h for h in heads if h not in OBSERVED_UNDER_FFT and not h.startswith("FFT:")}
    assert extra == set(), extra  # no INV (silent under FFT), filter or other operation's fields
    assert not s.dead and fake.errors == []
    assert "invert" in out["not_read"]
    assert {"source1", "source2", "position", "scale", "label", "label_text", "operation"} <= set(out["settings"])


@pytest.mark.parametrize("how", ["plain read", "enabled=False", "settings with function off"])
def test_math_read_under_fft_with_the_function_off_keys_on_the_operation_alone(how):
    fake, s = mk()
    fake.state["FUNCtion1"] = False
    fake.state["FUNCtion1:OPERation"] = "FFT"
    start = len(fake.commands())
    if how == "plain read":
        out = s.math_config(1)
    elif how == "enabled=False":
        math_on(fake, "FFT")  # on, then switched off by the call
        start = len(fake.commands())
        out = s.math_config(1, enabled=False)
        assert ":FUNC1 OFF" in fake.writes()
    else:
        with pytest.raises(ScopeError):
            s.math_config(1, settings={"fft_span": 1e6})
        out = s.math_config(1)
    heads = set(read_headers(fake, start))
    assert not s.dead and fake.errors == [] and not any(h.startswith(("INVE", "POSI", "SCAL", "SOUR", "LABE")) for h in heads), heads
    assert set(out["settings"]) == {"operation"} and "invert" in out["not_read"]


def test_math_read_invert_only_under_add_subtract_multiply_and_division_and_the_rest_is_read_under_every_operation():
    fake, s = mk()
    for op in ALL_OPERATIONS:
        math_on(fake, op)
        start = len(fake.commands())
        out = s.math_config(1)
        heads = set(read_headers(fake, start))
        generic = {"OPER", "SOUR1", "SOUR2", "SCAL", "POSI", "LABE", "LABE:TEXT"}
        assert generic <= heads, (op, heads)
        assert ("INVE" in heads) == (op in ("ADD", "SUBTract", "MULTiply", "DIVision")), (op, heads)
        assert ("invert" in out["settings"]) == ("INVE" in heads)
        assert not s.dead and fake.errors == [], op
        extra = {h for h in heads if h not in generic | {"INVE"}}
        assert all(h.startswith(("FFT:", "FILT:", "INTE:", "DIFF:", "ERES:", "AVER:", "MAXH:", "MINH:")) for h in extra), (op, extra)  # op-specific reads (2026-12-10)
        has_fields = op in ("FFT", "FILTer", "INTegrate", "DIFF", "ERES", "AVERage", "INTErpolate", "MAXHold", "MINHold")
        if not has_fields:
            assert not extra, (op, extra)
        else:
            assert extra, (op, extra)  # 2026-12-10: the fields of the operation in force are read (each was read under its operation)
        if op not in ("ADD", "SUBTract", "MULTiply", "DIVision") and not has_fields:
            assert any("TODO-VERIFY" in n for n in out["notes"])


def test_math_filter_frequencies_hfrequency_only_under_bpass_and_breject():
    fake, s = mk()
    math_on(fake, "FILTer")
    for typ, hfr in (("LPASs", False), ("HPASs", False), ("BPASs", True), ("BREJect", True)):
        fake.generic[(("FUNCTION", "1"), ("FILTER", ""), ("TYPE", ""))] = typ
        start = len(fake.commands())
        out = s.math_config(1)
        heads = set(read_headers(fake, start))
        assert "FILT:LFRE" in heads and ("FILT:HFRE" in heads) == hfr, (typ, heads)
        assert ("filter_hfrequency" in out["settings"]) == hfr and fake.errors == [] and not s.dead


def test_math_fft_autoset_is_sent_and_the_result_says_what_it_changes():
    fake, s = mk()
    math_on(fake, "FFT")
    out = s.math_config(1, settings={"fft_autoset": "NORMal"})
    assert ":FUNCtion1:FFT:AUToset NORMal" in fake.writes()
    assert any("span, the centre frequency and the reference level" in n for n in out["notes"])
    with pytest.raises(NotAllowed, match="unverified"):
        s.math_config(1, settings={"fft_autoset": "SPAN"})
    with pytest.raises(NotAllowed, match="unverified"):
        s.math_config(1, settings={"fft_unit": "DBm"})
    s.math_config(1, settings={"fft_unit": "Vrms"})
    assert ":FUNCtion1:FFT:UNIT Vrms" in fake.writes()


def test_the_fake_answers_invert_under_fft_with_silence_and_minus_200_and_it_is_not_a_hang():
    from siglent_sds2354xhd.errors import NotApplicableNow

    fake, s = mk()
    math_on(fake, "FFT")
    with pytest.raises(NotApplicableNow, match="wait and try again"):
        s.query(":FUNCtion1:INVert?")  # library-level call (13:27:37): the unit answered the follow-up in full, so nothing is latched
    assert not s.dead and not fake.wedged and fake.errors == []
    assert s.query(":FUNCtion1:OPERation?").strip().upper() == "FFT"


def decode_live(fake, bus_on=True, decode_on=True):
    fake.state["DECode"] = decode_on
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON" if bus_on else "OFF"


@pytest.mark.parametrize("lv", ["D1", "OFF"])
def test_decode_list_view_d1_and_off_with_decode_and_bus_1_on(lv):
    fake, s = mk()
    decode_live(fake)
    s.decode_config(1, list_view=lv)
    assert f":DEC:LIST {lv}" in fake.writes()


def test_decode_list_view_d2_and_other_states_are_refused_with_nothing_sent():
    fake, s = mk()
    decode_live(fake)
    s.decode_config(1, list_view="D2")  # observed with decode and bus 1 on (15:40:40)
    assert fake.writes()[-1] == ":DEC:LIST D2"
    for kw in ({"bus_on": False}, {"decode_on": False}):
        fake2, s2 = mk()
        decode_live(fake2, **kw)
        with pytest.raises(NotAllowed, match="other_state"):
            s2.decode_config(1, list_view="D1")
        assert fake2.writes() == []
    fake3, s3 = mk()
    decode_live(fake3)
    fake3.generic[(("DECODE", ""), ("BUS", "2"))] = "ON"
    with pytest.raises(NotAllowed, match="other_state"):
        s3.decode_config(2, list_view="D1")
    with pytest.raises(NotAllowed, match="other_state"):
        s3.decode_config(1, list_view="D1", decode_enabled=False)
    assert fake3.writes() == []


# ------------------------------------------------------------------------- round 35 fixes
def test_new_rows_left_unverified_and_the_note_travels_with_the_refusal():
    for cid in ("math.operation.other_values", "trigger.pulse.tlower.other_limit"):
        assert "unverified" in cmd_refusal(cid)
    assert "OUTer (15:22:06" in cmd_refusal("trigger.pulse.tlower.other_limit")


def test_advanced_item_setters_with_statistics_off_were_observed_at_13_57_and_stay_allowed():
    fake, s = mk()
    adv_on(fake, stats=False)
    fake.state["CHANnel2:SWITch"] = True
    s.advanced_config([{"item": 3, "type": "PKPK", "source1": "C2", "enabled": True}])
    s.advanced_config([{"item": 3, "enabled": False}])
    assert fake.writes() == [":MEASure:ADVanced:P3:TYPE PKPK", ":MEASure:ADVanced:P3:SOURce1 C2", ":MEASure:ADVanced:P3 ON", ":MEASure:ADVanced:P3 OFF"]
    from siglent_sds2354xhd.status import CMDS

    assert "with statistics OFF (13:57:01-13:57:03)" in CMDS["advanced.config"][1] and "By extension" in CMDS["advanced.config"][1]


def test_advanced_reset_is_refused_in_the_same_call_as_a_statistics_switch_and_allowed_with_statistics_already_on():
    fake, s = mk()
    adv_on(fake, stats=False)
    for stats in (True, False):
        with pytest.raises(NotAllowed, match="reset_when_off"):
            s.advanced_config(statistics=stats, reset_statistics=True)
    assert fake.writes() == []
    fake.state["MEASure:ADVanced:STATistics"] = True
    with pytest.raises(NotAllowed, match="reset_when_off"):
        s.advanced_config(statistics=True, reset_statistics=True)  # even when already on: a switch in the same call is not the observed order
    assert fake.writes() == []
    s.advanced_config(reset_statistics=True)
    assert fake.writes() == [":MEAS:ADV:STATistics:RESet"]


@pytest.mark.parametrize("what", ["p1 type MEAN", "p1 off", "measurement off"])
def test_statistics_off_p1_mean_needs_p1_on_and_of_type_pkpk_read_not_assumed(what):
    fake, s = mk()
    adv_on(fake, stats=False)
    if what == "p1 type MEAN":
        fake.generic[P(1, ("TYPE", ""))] = "MEAN"
    elif what == "p1 off":
        fake.generic[P(1)] = "OFF"
    else:
        fake.state["MEASure"] = False
    with pytest.raises(NotAllowed, match="when_off"):
        s.advanced_values([1], ["MEAN"])
    assert not any("STAT?" in c for c in fake.commands()) and not fake.wedged
    if what != "p1 type MEAN":
        assert not any("P1:TYPE?" in c.upper() for c in fake.commands())  # the type is only read for an item that is on, measurement on


def test_statistics_off_p1_mean_with_p1_pkpk_is_the_observed_query():
    fake, s = mk()
    adv_on(fake, stats=False)
    fake.generic[P(1, ("TYPE", ""))] = "PKPK"
    out = s.advanced_values([1], ["MEAN"])
    assert out["statistics_off"] is True and [c for c in fake.commands() if "STAT?" in c] == [":MEAS:ADV:P1:STAT? MEAN"]


def test_advanced_value_answered_with_a_non_number_is_null_with_a_note():
    fake, s = mk()
    adv_on(fake)
    orig = fake.respond
    fake.respond = lambda c: b"OFF\n" if c.strip().upper().startswith(":MEAS:ADV:P1:VAL?") else orig(c)
    out = s.advanced_values([1])
    assert out["values"]["P1"]["value"] is None and "not a number" in " ".join(out["notes"])


def test_mask_operate_together_with_other_mask_settings_is_refused_with_nothing_sent():
    fake, s = mk()
    fake.state["MTESt"] = True
    with pytest.raises(NotAllowed, match="operate.other_state"):
        s.area_config("mask_test", settings={"operate": True, "source": "C1"})
    assert fake.writes() == []
    s.area_config("mask_test", settings={"operate": True})  # alone: the observed call
    assert fake.writes() == [":MTESt:OPERate ON"]


def test_search_event_status_is_read_after_the_count_right_before_the_event_query():
    fake, s = mk()
    fake.state["SEARch"] = True
    fake.trigger_status = "Stop"
    s.search_results(include_event=True)
    cmds = [c.upper() for c in fake.commands()]
    count_at = max(i for i, c in enumerate(cmds) if "SEAR:COUN?" in c)
    event_at = max(i for i, c in enumerate(cmds) if "SEAR:EVEN?" in c)
    assert count_at < max(i for i, c in enumerate(cmds) if "TRIG:STAT?" in c and i < event_at) < event_at


@pytest.mark.parametrize("text", [
    "uart,rx,rx_err;\nS,;\nuart,tx,tx_err;\nS,",  # last record has no closing `;`
    "uart,rx,rx_err;\nS,;\nuart,tx,tx_err",  # cut off inside the header
    "uart,rx,rx_err;\nS,",  # cut off in the rx block
])
def test_parse_uart_result_needs_the_closing_semicolon_of_the_last_record(text):
    assert parse_uart_result(text) is None

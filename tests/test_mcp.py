import asyncio
import json
import threading
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd.scope import Scope


@pytest.fixture
def fake(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        # virtual time, 10 s further on at every call: a driver run or stop that ended the previous call is not a "recent change" for the
        # next one (the fake's point count is fixed, so it could never satisfy the settle check that follows a recent change)
        fake.advance(10)
        yield Scope(fake, sleep=lambda s: None, wallclock=fake.now, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    return fake


def call(name, **args):
    return asyncio.run(srv.mcp.call_tool(name, args))


def data(result) -> dict:
    """The tool's dict result, from structured content or the JSON text block."""
    sc = getattr(result, "structured_content", None)
    if sc:
        return sc
    for block in result.content:
        if getattr(block, "type", "") == "text":
            return json.loads(block.text)
    raise AssertionError("no data in result")


# ro: read-only; action/file: changes something or writes files, not destructive, not idempotent;
# safe: idempotent state change; destructive
EXPECTED = {
    "sds_identify": "ro", "sds_health_check": "ro", "sds_status": "ro", "sds_errors": "action",
    "sds_control": "action", "sds_trigger_status": "ro", "sds_autoset": "destructive",
    "sds_set_channel": "safe", "sds_set_timebase": "safe", "sds_set_acquisition": "safe",
    "sds_set_trigger": "safe", "sds_measure": "safe", "sds_dvm": "safe", "sds_counter": "safe",
    "sds_screenshot": "action", "sds_waveform": "action", "sds_raw_query": "action",
    "sds_raw_write": "destructive", "sds_reset": "destructive", "sds_recall_default": "destructive",
    "sds_trigger_config": "safe", "sds_decode_state": "ro", "sds_decode": "safe", "sds_decode_result": "action",
    "sds_display": "safe", "sds_mask_test": "safe", "sds_history": "safe", "sds_digital": "safe", "sds_system": "safe",
    "sds_search": "safe", "sds_measure_setup": "safe", "sds_math": "safe",
    "sds_counter_settings": "safe", "sds_dvm_settings": "safe", "sds_acquisition_extras": "safe",
    "sds_measure_advanced": "safe", "sds_measure_advanced_values": "action", "sds_cursors": "safe", "sds_cursor_values": "action",
    "sds_reference": "safe", "sds_mask_counts": "action", "sds_mask_create": "safe", "sds_search_results": "action",
    "sds_history_frames": "action", "sds_save_setup": "destructive", "sds_recall_setup": "destructive",
    "sds_save_waveform": "destructive", "sds_clock": "ro", "sds_set_clock": "safe", "sds_release_panel": "safe", "sds_self_cal_start": "destructive", "sds_self_cal_finish": "action",
    "sds_clear_sweeps": "action", "sds_wavegen": "destructive",
}


def test_tool_list_and_annotations():
    tools = {t.name: t for t in asyncio.run(srv.mcp.list_tools())}
    assert set(tools) == set(EXPECTED)
    for name, kind in EXPECTED.items():
        a = tools[name].annotations
        assert a is not None and a.open_world_hint is False
        assert a.read_only_hint is (kind == "ro"), name
        assert a.destructive_hint is (kind == "destructive"), name
        assert a.idempotent_hint is (kind in ("ro", "safe")), name
        assert tools[name].description
    assert all(n.startswith("sds_") for n in tools)


def test_file_writing_and_raw_tools_are_not_read_only():
    tools = {t.name: t for t in asyncio.run(srv.mcp.list_tools())}
    for name in ("sds_screenshot", "sds_waveform", "sds_raw_query"):
        assert tools[name].annotations.read_only_hint is False
    for name in ("sds_screenshot", "sds_waveform"):
        # never replaced over MCP: there is no overwrite argument (the error text says to choose another path or omit it)
        assert "overwrite" not in tools[name].input_schema["properties"]
        assert tools[name].annotations.destructive_hint is False


def test_instructions_cover_safe_use_without_hard_coding_a_unit():
    text = srv.mcp.instructions
    for needle in ("5 Vrms", "50 ohm", "sds_status", "leave the instrument as you found", "confirm=true",
                   "forced power-off", "sds_health_check", "sds_identify"):
        assert needle in text
    assert "no options" not in text and "no waveform generator" not in text


def test_identify_status(fake):
    ident = data(call("sds_identify"))
    assert ident["model"] == "SDS2354X HD" and ident["options"]["installed"] == [] and ident["model_ok"]
    status = data(call("sds_status", channels=[1, 3]))
    assert [c["channel"] for c in status["channels"]] == [1, 3]
    assert status["acquisition"]["sample_rate"] == 2e9


def test_errors_tool_reads_queue(fake):
    fake.push_error(-113, "Undefined header;:X?")
    assert data(call("sds_errors"))["errors"] == [{"code": -113, "message": "Undefined header;:X?"}]
    assert data(call("sds_errors"))["errors"] == []


def test_control_and_trigger_status(fake):
    assert data(call("sds_control", action="stop"))["status"] == "Stop"
    assert data(call("sds_control", action="run"))["status"] == "Auto"
    assert data(call("sds_control", action="single"))["mode"] == "SINGle"
    r = data(call("sds_trigger_status", wait_seconds=1, until="stopped"))
    assert r == {"status": "Stop", "reached": True, "waited_for": "stopped"}
    assert data(call("sds_trigger_status"))["status"] == "Stop"
    forced = data(call("sds_control", action="force"))
    assert forced["mode"] == "FTRIG" and forced["forced"]["mode_before"] == "SINGle"
    with pytest.raises(ToolError):
        call("sds_control", action="explode")


def test_force_from_auto_restores_the_mode(fake):
    r = data(call("sds_control", action="force"))
    assert r["mode"] == "AUTO" and r["forced"]["restored"] is True


def test_set_channel_returns_readback(fake):
    ch = data(call("sds_set_channel", channel=2, enabled=True, scale=0.5, coupling="AC", probe=10, label="CLK"))
    assert ch["enabled"] and ch["scale"] == 0.5 and ch["coupling"] == "AC" and ch["label_text"] == "CLK"
    assert ch["probe"] == 10
    with pytest.raises(ToolError):
        call("sds_set_channel", channel=9)
    with pytest.raises(ToolError):
        call("sds_set_channel", channel=1, scale=-1)


def test_fifty_ohm_guard_through_the_tool(fake):
    with pytest.raises(ToolError, match="5 Vrms"):
        call("sds_set_channel", channel=1, impedance="50")
    assert fake.state["CHANnel1:IMPedance"] == "ONEMeg"
    ch = data(call("sds_set_channel", channel=1, impedance="50", confirm_50_ohm_source=True))
    assert ch["impedance"] == "FIFTy"


def test_timebase_acquisition_trigger_tools(fake):
    fake.state["CHANnel2:SWITch"] = True
    assert data(call("sds_set_timebase", scale=1e-3, delay=1e-3))["scale"] == 1e-3
    assert data(call("sds_set_acquisition", type="PEAK", memory_depth="1M"))["memory_depth"] == "1M"
    t = data(call("sds_set_trigger", source="C2", level=0.25, slope="FALLing", mode="NORMal"))
    assert (t["source"], t["level"], t["slope"], t["mode"]) == ("C2", 0.25, "FALLing", "NORMal")


def test_measure_dvm_counter(fake):
    fake.state["CHANnel2:SWITch"] = True
    m = data(call("sds_measure", source="C2", items=["PKPK", "FREQ"]))  # measurement is off: the tool switches it on itself
    assert m["values"] == {"PKPK": 2.0, "FREQ": 1000.0}
    with pytest.raises(ToolError, match="unknown measurement"):
        call("sds_measure", items=["NOPE"])
    with pytest.raises(ToolError, match="channel C3 is off"):
        call("sds_measure", source="C3")
    assert data(call("sds_measure"))["values"].keys() == {"PKPK", "MEAN", "FREQ"}
    assert data(call("sds_dvm"))["enabled"] is False
    d = data(call("sds_dvm", enable=True, source="C2", mode="PKPK"))
    assert d["enabled"] and d["source"] == "C2" and d["value"] == 1.23
    assert data(call("sds_counter"))["enabled"] is False
    assert data(call("sds_counter", enable=True))["value"] == 1000.0
    assert not fake.wedged


def test_measure_needs_no_enable_flag_and_reports_what_it_switched_on(fake):
    """The owner's decision (2026-12-09): no manual approval step. Measurement off: the tool switches it on for the read, switches it
    off again, and says so in the result."""
    assert fake.state["MEASure"] is False
    m = data(call("sds_measure", items=["PKPK", "FREQ"]))
    assert m["measurement_switched_on"] is True and m["items_switched_on"] == ["PKPK", "FREQ"]
    assert any("measurement was switched off: it was switched on for this read and switched off again" in n for n in m["notes"])
    assert m["partial_restore"] is False and fake.state["MEASure"] is False  # as found
    assert ":MEAS ON" in fake.commands() and ":MEAS OFF" in fake.commands()


def test_measure_with_measurement_already_on_switches_nothing_on_and_says_so(fake):
    fake.state["MEASure"] = True
    m = data(call("sds_measure", items=["PKPK"]))
    assert m["measurement_switched_on"] is False and m["items_switched_on"] == ["PKPK"]
    assert not any("measurement was switched off" in n for n in m["notes"])
    assert ":MEAS ON" not in fake.commands() and fake.state["MEASure"] is True


def _reject_on_write(fake, rejected: str) -> None:
    """The fake rejects exactly this written command with -222 (after the usual handling of it)."""
    real = fake.write

    def write(command, timeout=None):
        real(command, timeout)
        if (command.decode() if isinstance(command, bytes) else command).strip() == rejected:
            fake.push_error(-222, "Data out of range")

    fake.write = write


def test_measure_note_says_an_item_switch_off_failed_not_that_measurement_switch_off_did(fake):
    _reject_on_write(fake, ":MEAS:SIMP:ITEM PKPK,OFF")
    m = data(call("sds_measure", items=["PKPK", "FREQ"]))
    assert fake.state["MEASure"] is False and m["measurement_left_on"] is False  # :MEAS OFF went out and was accepted
    assert m["items_left_on"] == ["PKPK"] and m["partial_restore"] is True
    note = next(n for n in m["notes"] if "measurement was switched off" in n)
    assert "switched on for this read and switched off again" in note
    assert "some items could not be switched off" in note and "did not complete" not in note and "FAILED" not in note


def test_measure_note_says_measurement_switch_off_failed_when_that_was_rejected(fake):
    _reject_on_write(fake, ":MEAS OFF")
    m = data(call("sds_measure", items=["PKPK"]))
    assert m["measurement_left_on"] is True and m["items_left_on"] == []  # reported from the rejection (the fake executes it anyway)
    note = next(n for n in m["notes"] if "measurement was switched off" in n)
    assert "switching it off again FAILED" in note and "measurement may still be on" in note and "some items" not in note


def test_measure_leave_on_leaves_measurement_on_when_the_tool_switched_it_on_and_says_so(fake):
    m = data(call("sds_measure", items=["PKPK"], leave_on=True))
    assert fake.state["MEASure"] is True and ":MEAS OFF" not in fake.commands() and ":MEAS:SIMP:ITEM PKPK,OFF" not in fake.commands()
    assert m["measurement_switched_on"] is True and m["measurement_left_on"] is True and m["items_left_on"] == ["PKPK"]
    assert m["partial_restore"] is False
    note = next(n for n in m["notes"] if "measurement was switched off" in n)
    assert "LEFT ON as asked" in note and "measurement is left on" in note and "items stay on" in note


def test_measure_leave_on_with_measurement_already_on_changes_nothing_about_it(fake):
    fake.state["MEASure"] = True
    m = data(call("sds_measure", items=["PKPK"], leave_on=True))
    assert m["measurement_switched_on"] is False and m["measurement_left_on"] is False and fake.state["MEASure"] is True
    assert ":MEAS OFF" not in fake.commands()


def test_measure_without_leave_on_switches_everything_off_again(fake):
    m = data(call("sds_measure", items=["PKPK"]))
    assert fake.state["MEASure"] is False and m["measurement_left_on"] is False and m["items_left_on"] == []


def test_measure_enable_is_no_longer_a_parameter_and_an_old_caller_passing_it_is_not_refused(fake):
    props = next(t for t in asyncio.run(srv.mcp.list_tools()) if t.name == "sds_measure").input_schema["properties"]
    assert "enable" not in props and "leave_on" in props
    m = data(call("sds_measure", enable=False))  # an old caller: neither refused nor believed, the tool needs no flag
    assert m["measurement_switched_on"] is True


def test_screenshot_returns_image_and_saves_inside_the_data_dir(fake, tmp_path):
    data_dir = tmp_path / "data"
    r = call("sds_screenshot", path="s.png")
    assert [b.type for b in r.content] == ["image", "text"]
    assert r.content[0].mime_type == "image/png"
    info = json.loads(r.content[1].text)
    assert (data_dir / "s.png").read_bytes() == fake.png and info["saved_to"] == str((data_dir / "s.png").resolve())
    assert [b.type for b in call("sds_screenshot", return_image=False).content] == ["text"]
    with pytest.raises(ToolError, match="already exists"):
        call("sds_screenshot", path="s.png")
    assert (data_dir / "s.png").read_bytes() == fake.png
    for bad in ("../escape.png", str(tmp_path / "outside.png")):
        n = len(fake.commands())
        with pytest.raises(ToolError, match="outside the data directory"):
            call("sds_screenshot", path=bad)
        assert len(fake.commands()) == n  # nothing was captured
    assert not (tmp_path / "escape.png").exists()


def test_waveform_saves_file_and_never_dumps_samples(fake, tmp_path):
    data_dir = tmp_path / "data"
    fake.points = 50_000
    r = call("sds_waveform", source="C1", path="w.csv", preview_points=20)
    text = "".join(b.text for b in r.content if b.type == "text")
    assert len(text) < 6000  # a summary, not 50000 samples
    out = data(r)
    assert out["points"] == 50_000 and out["sample_rate_hz"] == pytest.approx(2e9)
    assert set(out["stats_volts"]) >= {"min", "max", "mean", "rms", "pk_pk", "count"}
    assert out["stats_volts"]["max"] == pytest.approx(99 / 30)  # 3.3 V at 1 V/div, not 13 mV
    assert len(out["preview"]["rows"]) <= 20
    assert len((data_dir / "w.csv").read_text().splitlines()) == 50_001
    assert (data_dir / "w.csv.json").exists() and out["files"]["format"] == "csv"
    r = data(call("sds_waveform", points=100, format="npy", width="WORD", path="w2.npy"))
    assert r["width"] == "WORD" and (data_dir / "w2.npy").exists() and "preview" not in r
    with pytest.raises(ToolError, match="already exists"):
        call("sds_waveform", path="w.csv", points=10)


def test_waveform_refuses_bad_paths_and_long_csv_before_reading(fake, tmp_path):
    fake.points = 6_000_000
    n = len(fake.commands())
    with pytest.raises(ToolError, match="outside the data directory"):
        call("sds_waveform", path="../x.csv")
    assert ":WAV:DATA?" not in fake.commands()[n:]
    with pytest.raises(ToolError, match="more than the limit"):
        call("sds_waveform", format="csv")
    assert ":WAV:DATA?" not in fake.commands() and ":WAV:PRE?" not in fake.commands()
    with pytest.raises(ToolError, match=r"\.json"):
        call("sds_waveform", path="x.json", points=10)


def test_waveform_default_path_in_data_dir(fake, tmp_path):
    out = data(call("sds_waveform", points=100))
    assert out["files"]["data_file"].startswith(str((tmp_path / "data").resolve()))


def test_waveform_of_a_channel_that_is_off_is_refused_not_sent(fake):
    with pytest.raises(ToolError, match="channel C2 is off"):
        call("sds_waveform", source="C2")
    assert not fake.wedged and ":WAV:PRE?" not in fake.commands()


def test_raw_tools_and_allow_list(fake):
    assert data(call("sds_raw_query", command=":TIM:SCAL?"))["reply"] == "1.00E-06"
    with pytest.raises(ToolError):
        call("sds_raw_query", command=":TIM:SCAL 1")
    assert data(call("sds_raw_write", command=":TIM:SCAL 2e-6"))["ok"]
    for cmd in ("*RST", ":SYST:REB", ":RECall:FDEFault", ":SAVE:SET x", ":AUToset", ":CHAN1:IMP FIFT",
                ":SYST:COMM:LAN:IPAD \"1.2.3.4\"", "C1:CPL D50"):
        with pytest.raises(ToolError, match="raw|denied|50 ohm"):
            call("sds_raw_write", command=cmd)
    assert "*RST" not in fake.commands() and not any("IMP FIFT" in c for c in fake.commands())
    for cmd in (":CURS:IXD?", ":CURSor:MITem?", ":MEAS:SIMP:VAL? PKPK", ":WAV:DATA?", ":NOPE?"):
        with pytest.raises(ToolError, match="allow-list|denied"):
            call("sds_raw_query", command=cmd)
    assert not fake.wedged


def test_raw_queries_of_off_features_answer_what_the_unit_answered_and_the_untried_ones_stay_gated(fake):
    # observed on the real unit (2026-12-08): both answered 0.00E+00 with the feature off / under another trigger type
    assert data(call("sds_raw_query", command=":DVM:CURR?"))["reply"] == "0.00E+00"
    fake.state["TRIGger:TYPE"] = "PULSe"
    assert data(call("sds_raw_query", command=":TRIG:EDGE:LEV?"))["reply"] == "0.00E+00"
    with pytest.raises(ToolError, match="type is EDGE"):  # never tried under another type: an automatic precaution
        call("sds_raw_query", command=":TRIG:EDGE:SOUR?")
    assert not fake.wedged
    fake.state["TRIGger:TYPE"] = "EDGE"
    data(call("sds_dvm", enable=True))
    assert data(call("sds_raw_query", command=":DVM:CURR?"))["reply"] == "1.23E+00"


def test_destructive_tools_require_confirmation(fake):
    for name in ("sds_autoset", "sds_reset", "sds_recall_default"):
        with pytest.raises(ToolError, match="confirm=True"):
            call(name)
    assert fake.commands() == []
    assert "acquisition" in data(call("sds_autoset", confirm=True))
    assert "channels" in data(call("sds_reset", confirm=True))
    assert "channels" in data(call("sds_recall_default", confirm=True))


def test_transport_errors_become_tool_errors(monkeypatch):
    from siglent_sds2354xhd.errors import TransportError

    @contextmanager
    def connect(**kw):
        raise TransportError("no Siglent SDS2000X HD scope found on USB")
        yield

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    with pytest.raises(ToolError, match="no Siglent"):
        call("sds_identify")
    assert srv._unresponsive is None  # a missing scope is not an unresponsive one
    assert srv._lock.acquire(blocking=False)  # lock released after the failure
    srv._lock.release()


def test_busy_server_refuses_instead_of_hanging(fake, monkeypatch):
    srv._lock.acquire()
    try:
        orig = srv.session
        monkeypatch.setattr(srv, "session", lambda wait_s=0.05: orig(wait_s))
        with pytest.raises(ToolError, match="busy"):
            call("sds_identify")
    finally:
        srv._lock.release()


def test_calls_are_serialised(fake):
    seen = []
    orig_identify = Scope.identify

    def slow(self):
        seen.append("in")
        assert len(seen) == 1 or seen[-2] == "out"
        r = orig_identify(self)
        seen.append("out")
        return r

    Scope.identify = slow
    try:
        async def both():
            await asyncio.gather(srv.mcp.call_tool("sds_identify", {}), srv.mcp.call_tool("sds_identify", {}))

        asyncio.run(both())
    finally:
        Scope.identify = orig_identify
    assert seen == ["in", "out", "in", "out", "in", "out", "in", "out"][:len(seen)]
    assert threading.active_count() >= 1


def test_main_runs_stdio(monkeypatch):
    seen = {}
    monkeypatch.setattr(srv.mcp, "run", lambda transport: seen.setdefault("t", transport))
    srv.main()
    assert seen["t"] == "stdio"

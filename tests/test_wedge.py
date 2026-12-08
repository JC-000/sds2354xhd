"""The firmware hang. On the real scope, cursor value queries sent while cursors
were off logged -200 and then stopped all SCPI until a forced power-off. The fake
reproduces that (and, as assumptions, the same for other value queries of a
disabled feature). These tests check that no driver, raw or tool path reaches
that state through normal use, as far as the fake's wedge conditions go, and that a scope that does stop answering is
reported once, clearly, and then left alone."""

import asyncio
import itertools
import re
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NoReply, NotAllowed, ScopeError
from siglent_sds2354xhd.safety import READ_ALLOW, WRITE_ALLOW, check_raw
from siglent_sds2354xhd.scope import Scope, MEASURE_ITEMS


def mk(**kw):
    fake = FakeScope(**kw)
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


# -------------------------------------------------- the fake models the wedge
def test_fake_wedges_on_cursor_value_queries_and_stays_wedged():
    fake, s = mk()
    with pytest.raises(InstrumentUnresponsive):
        s.query(":CURS:IXD?")
    assert fake.wedged and "cursor" in fake.wedge_cause
    assert fake.errors[0].startswith("-200")
    for cmd in ("*IDN?", ":SYST:ERR?", "*OPC?", ":TIM:SCAL?"):
        with pytest.raises(NoReply):
            fake.write(cmd)
            fake.read_message()
    fake.reset_wedge()
    fake.write("*IDN?")
    assert fake.read_message().startswith(b"Siglent")


def test_unresponsive_message_and_latch_in_the_driver():
    fake, s = mk()
    with pytest.raises(InstrumentUnresponsive) as ei:
        s.query(":CURS:MIT?")
    msg = str(ei.value)
    assert "not answering" in msg and "forced power-off" in msg and "do not retry" in msg
    assert s.dead
    sent = len(fake.log)
    for call in (lambda: s.query("*IDN?"), lambda: s.write(":TIM:SCAL 1e-6"), s.snapshot, s.drain_errors,
                 lambda: s.fetch_waveform("C1"), s.screenshot):
        with pytest.raises(InstrumentUnresponsive):
            call()
    assert len(fake.log) == sent  # fail fast: nothing more reaches the wire


def test_a_misspelt_query_is_not_reported_as_unresponsive():
    fake, s = mk()
    with pytest.raises(NoReply) as ei:
        s.query(":ACQ:AVER?")
    assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
    assert s.query("*IDN?")


def test_setter_whose_confirmation_read_fails_says_it_may_have_been_applied():
    fake, s = mk()
    orig = fake.respond

    def respond(cmd):
        if cmd.startswith(":SYST:ERR?") or cmd.startswith(":TIM:SCAL 2"):
            return None if cmd.startswith(":SYST:ERR?") else orig(cmd)
        return orig(cmd)

    fake.respond = respond  # the scope answers *IDN? but not the error queue
    with pytest.raises(ScopeError, match="may or may not have been applied") as ei:
        s.write(":TIM:SCAL 2e-6")
    assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
    assert fake.state["TIMebase:SCALe"] == 2e-6


def test_setter_on_a_dead_scope_is_unresponsive_not_a_bare_timeout():
    fake, s = mk()
    fake._wedge("simulated")
    with pytest.raises(InstrumentUnresponsive, match="forced power-off"):
        s.write(":TIM:SCAL 2e-6")


# ---------------------------------- no normal path reaches the wedge (driver)
def test_default_state_driver_sweep_never_wedges():
    fake, s = mk()
    s.snapshot()
    s.dvm()
    s.counter()
    s.acquisition(), s.timebase(), s.trigger(), s.options(), s.identify()
    for n in (1, 2, 3, 4):
        s.channel(n)
    s.screenshot()
    s.fetch_waveform("C1", points=100)
    s.fetch_waveform("C1", points=100, width="WORD")
    s.measure("C1", ["PKPK"], enable=True)
    s.raw_query(":CHAN2:SCAL?")
    assert not fake.wedged and fake.errors == []


def test_everything_off_everything_refused_nothing_wedges():
    """All features off, other trigger type, channels off: every value-reading
    driver method either refuses up front or does not ask for a value."""
    fake, s = mk()
    fake.state["TRIGger:TYPE"] = "PULSe"
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = False
    snap = s.snapshot()
    assert snap["trigger"]["source"] is None and snap["trigger"]["level"] is None  # edge fields skipped
    assert s.dvm()["value"] is None and s.counter()["value"] is None
    for ch in ("C1", "C2", "C3", "C4"):
        with pytest.raises(ScopeError, match="is off"):
            s.fetch_waveform(ch)
        with pytest.raises(ScopeError, match="is off"):
            s.measure(ch, ["PKPK"], enable=True)
    for gated in (":TRIG:EDGE:LEV?", ":TRIG:EDGE:SOUR?", ":DVM:CURR?", ":COUN:CURR?"):
        with pytest.raises(NotAllowed):
            s.raw_query(gated)
    assert not fake.wedged and fake.errors == []


def test_measure_on_a_live_channel_with_measurement_off_is_refused_before_any_value_query():
    fake, s = mk()
    with pytest.raises(ScopeError):
        s.measure("C1", ["PKPK", "FREQ"])
    assert not any("VAL?" in c for c in fake.commands()) and not fake.wedged


@pytest.mark.parametrize("item", MEASURE_ITEMS)
def test_every_measure_item_is_switched_on_before_it_is_read(item):
    fake, s = mk()
    fake.measure_values[item] = 1.0
    out = s.measure("C1", [item], enable=True)
    assert out["values"][item] == 1.0 and not fake.wedged
    cmds = fake.commands()
    assert cmds.index(f":MEAS:SIMP:ITEM {item},ON") < cmds.index(f":MEAS:SIMP:VAL? {item}")


def test_trigger_fields_follow_the_type():
    fake, s = mk()
    fake.state["TRIGger:TYPE"] = "PULSe"
    t = s.trigger()
    assert (t.type, t.source, t.level, t.holdoff) == ("PULSe", None, None, None)
    assert not any(c.startswith(":TRIG:EDGE") for c in fake.commands())
    fake.state["TRIGger:TYPE"] = "EDGE"
    assert s.trigger().source == "C1"


# ------------------------------------------ no normal path reaches it (raw)
def _example(pattern: str, query: bool) -> str:
    import re as _re
    base = ":" + _re.sub(r"<(\d)(?:-\d)?>", r"\1", pattern) if not pattern.startswith("*") else pattern
    return base + "?" if query else base + " 1"


def test_raw_allow_list_never_wedges_in_the_worst_state():
    fake, s = mk()
    fake.state["TRIGger:TYPE"] = "A429"  # a type with no settings group: every trigger-type gate fails
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = False
    for pattern, gate in READ_ALLOW:
        cmd = _example(pattern, True)
        if gate:
            with pytest.raises(NotAllowed):
                s.raw_query(cmd)
        else:
            try:
                s.raw_query(cmd)
            except NoReply:
                fake.errors.clear()  # fake lacks this query: silent, harmless, not a wedge
            assert not fake.wedged, f"{cmd} wedged the fake: {fake.wedge_cause}"


def test_raw_writes_in_allowed_subsystems_never_wedge():
    fake, s = mk()
    for pattern in WRITE_ALLOW:
        if pattern == "*CLS":
            continue
        cmd = _example(pattern, False)
        try:
            s.raw_write(cmd)
        except Exception:  # rejected by the fake (-113 and so on) is fine; wedging is not
            fake.errors.clear()
        assert not fake.wedged, cmd


@pytest.mark.parametrize("cmd", [
    ":CURS:IXD?", ":CURSor:IXDelta?", ":CURS:MIT?", ":CURSor:MITem?", ":CURS:XDEL?", ":CURS:YDEL?",
    ":MEAS:SIMP:VAL? PKPK", ":MEAS:ADV:P1:VAL?", ":COUN:CURR?", ":DVM:CURR?", ":MTES:COUN?", ":SEAR:COUN?",
    ":DEC:LIST?", ":HIST:LIST?", ":WAV:DATA?", ":WAV:PRE?",
])
def test_the_wedging_queries_cannot_be_sent_raw_in_a_fresh_state(cmd):
    fake, s = mk()
    with pytest.raises((NotAllowed, ScopeError)):
        s.raw_query(cmd)
    assert not fake.wedged
    assert not any(c.startswith(cmd.split("?")[0]) for c in fake.commands())


def test_random_abbreviation_sweep_of_cursor_queries_is_refused():
    longs = ["CURSor", "CURS", "CURSO", "CURSOR"]
    tails = ["IXDelta", "IXD", "IXDEL", "MITem", "MIT", "MITEM", "XDELta", "XDEL", "YDELta", "YDEL", "AXValue", "AYV"]
    for head, tail, colon in itertools.product(longs, tails, ("", ":")):
        with pytest.raises(NotAllowed):
            check_raw(f"{colon}{head}:{tail}?")


# ------------------------------------------- no normal path reaches it (tools)
TOOL_CALLS = [
    ("sds_identify", {}), ("sds_health_check", {}), ("sds_status", {}), ("sds_errors", {}),
    ("sds_trigger_status", {}), ("sds_control", {"action": "run"}), ("sds_control", {"action": "force"}),
    ("sds_set_channel", {"channel": 1, "scale": 0.5}), ("sds_set_timebase", {"scale": 1e-6}),
    ("sds_set_acquisition", {"type": "NORMal"}), ("sds_set_trigger", {"level": 0.1}),
    ("sds_measure", {"enable": True}), ("sds_dvm", {}), ("sds_counter", {}),
    ("sds_dvm", {"enable": True}), ("sds_counter", {"enable": True}),
    ("sds_screenshot", {}), ("sds_waveform", {"points": 100}), ("sds_waveform", {"points": 50, "width": "WORD"}),
    ("sds_trigger_config", {}), ("sds_trigger_config", {"type": "UART"}), ("sds_trigger_config", {"type": "PATTern"}),
    ("sds_trigger_config", {"type": "PULSe", "settings": {"polarity": "NEGative"}, "frequency": True}),
    ("sds_trigger_config", {"type": "DELay", "settings": {"source": "XX"}}),
    ("sds_decode_state", {}), ("sds_decode", {"bus": 1, "enabled": True}), ("sds_decode", {"bus": 2, "protocol": "SPI"}),
    ("sds_decode_result", {"bus": 1}), ("sds_decode_result", {"bus": 2, "max_chars": 200}),
    ("sds_display", {}), ("sds_display", {"settings": {"intensity": 40}}), ("sds_mask_test", {}), ("sds_history", {}),
    ("sds_history", {"enabled": True}), ("sds_digital", {}), ("sds_system", {}), ("sds_search", {}),
    ("sds_search", {"enabled": True}), ("sds_measure_setup", {}), ("sds_measure_setup", {"settings": {"mode": "ADVanced"}}),
    ("sds_math", {"function": 1}), ("sds_math", {"function": 3, "settings": {"fft_window": "HANNing"}}),
    ("sds_math", {"function": 2, "settings": {"operation": "FFT"}, "enabled": True}),
    ("sds_math", {"function": 4, "settings": {"filter_type": "LPASs"}}),
    ("sds_counter_settings", {}), ("sds_dvm_settings", {}), ("sds_dvm_settings", {"enabled": True}),
    ("sds_acquisition_extras", {}), ("sds_acquisition_extras", {"settings": {"amode": "FAST"}}),
    ("sds_measure_advanced", {}), ("sds_measure_advanced", {"items": [{"item": 2, "type": "PKPK", "source1": "C1"}]}),
    ("sds_measure_advanced", {"statistics": True, "reset_statistics": True}),
    ("sds_measure_advanced_values", {}), ("sds_measure_advanced_values", {"items": [1, 12], "stats": ["MEAN"]}),
    ("sds_cursors", {}), ("sds_cursors", {"enabled": True, "mode": "MANual", "x1": 1e-6}),
    ("sds_cursors", {"mode": "TRACk"}), ("sds_cursor_values", {}),
    ("sds_reference", {}), ("sds_reference", {"ref": "B", "scale": 2.0}), ("sds_reference", {"ref": "A", "save_from": "C2"}),
    ("sds_mask_counts", {}), ("sds_mask_create", {"x_margin": 0.8, "y_margin": 0.2}),
    ("sds_search_results", {}), ("sds_history_frames", {}), ("sds_history_frames", {"frame": 3}),
    ("sds_save_setup", {"slot": 2}), ("sds_save_setup", {"slot": 2, "confirm": True}), ("sds_recall_setup", {"slot": 1}),
    ("sds_save_waveform", {"source": "C1", "name": "t1"}), ("sds_save_waveform", {"source": "C2", "name": "t1", "confirm": True}),
    ("sds_clock", {}), ("sds_set_clock", {}), ("sds_release_panel", {}), ("sds_self_cal_start", {}), ("sds_self_cal_start", {"confirm": True}), ("sds_self_cal_finish", {}), ("sds_clear_sweeps", {}),
    ("sds_wavegen", {}), ("sds_wavegen", {"waveform": "SINE", "frequency_hz": 1000, "amplitude_vpp": 1}),
    ("sds_wavegen", {"output": True}), ("sds_wavegen", {"output": True, "confirm_output_load": True}),
    ("sds_raw_query", {"command": ":ACQ:SRAT?"}), ("sds_raw_write", {"command": ":TIM:DEL 0"}),
]


@pytest.fixture
def tools(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=lambda s: None, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    return fake


def run_tool(name, args):
    return asyncio.run(srv.mcp.call_tool(name, args))


# A tool may refuse (unverified setter, feature off, confirmation missing, hang-class setter); it may
# never reach the wedge and never fail any other way.
REFUSAL = re.compile(r"unverified on this firmware|switched off|is off|confirm|belongs to|not a channel|never sent|"
                     r"hung the instrument|off: switch|only manual-cursor|cursors are off|mask test is off|not ADVanced|is not")


@pytest.mark.parametrize("name,args", TOOL_CALLS)
def test_no_tool_wedges_the_fake_from_the_default_state(tools, name, args):
    try:
        run_tool(name, args)
    except ToolError as e:
        assert REFUSAL.search(str(e)), f"{name} {args} failed unexpectedly: {e}"
    assert not tools.wedged, tools.wedge_cause
    assert srv._unresponsive is None


@pytest.mark.parametrize("name,args", TOOL_CALLS)
def test_no_tool_wedges_the_fake_with_everything_off(tools, name, args):
    """Every channel off, other trigger type, DVM and counter off, measurement off:
    a tool may refuse (ToolError) but must not reach the wedge."""
    tools.state["TRIGger:TYPE"] = "PULSe"
    for n in (1, 2, 3, 4):
        tools.state[f"CHANnel{n}:SWITch"] = False
    try:
        run_tool(name, args)
    except ToolError:
        pass
    assert not tools.wedged, tools.wedge_cause


# --------------------------------------------- the server latch and the check
def test_server_latches_after_an_unresponsive_scope_and_fails_fast(tools):
    tools._wedge("simulated (as if sent by something outside this server)")
    with pytest.raises(ToolError, match="forced power-off"):
        run_tool("sds_identify", {})
    assert srv._unresponsive and "forced power-off" in srv._unresponsive
    n = len(tools.log)
    for name, args in (("sds_status", {}), ("sds_waveform", {}), ("sds_set_channel", {"channel": 1, "scale": 1}),
                       ("sds_raw_query", {"command": "*IDN?"}), ("sds_screenshot", {})):
        with pytest.raises(ToolError, match="latched"):
            run_tool(name, args)
    assert len(tools.log) == n  # no command was sent and no timeout was spent


def test_health_check_stays_failing_until_the_scope_answers_again(tools):
    tools._wedge("simulated")
    with pytest.raises(ToolError):
        run_tool("sds_identify", {})
    with pytest.raises(ToolError, match="not answering"):
        run_tool("sds_health_check", {})
    assert srv._unresponsive  # still latched
    with pytest.raises(ToolError, match="latched"):
        run_tool("sds_status", {})
    tools.reset_wedge()  # the owner forcibly powered it off and on
    out = run_tool("sds_health_check", {})
    assert srv._unresponsive is None
    assert "alive" in str(out.content[0].text)
    assert run_tool("sds_status", {})


def test_wedge_during_a_tool_call_latches_with_the_clear_message(tools):
    orig = tools._data
    state = {"n": 0}

    def data():
        state["n"] += 1
        if state["n"] == 2:
            tools._wedge("simulated mid-read")
            return None
        return orig()

    tools._data = data
    tools.points = 3000
    tools.state["WAVeform:MAXPoint"] = 1000
    with pytest.raises(ToolError, match="forced power-off"):
        # two pages of 1000 points: the second read finds the scope gone
        asyncio.run(srv.mcp.call_tool("sds_waveform", {"points": 3000}))
    assert srv._unresponsive
    assert re.search(r"pointers may have been left changed", srv._unresponsive)


@pytest.mark.parametrize("name,args", [c for c in TOOL_CALLS if c[0] in (
    "sds_measure_advanced_values", "sds_cursor_values", "sds_mask_counts", "sds_search_results", "sds_history_frames",
    "sds_decode_result", "sds_math", "sds_search", "sds_history", "sds_counter_settings", "sds_dvm_settings")])
def test_no_value_tool_wedges_with_features_on_in_a_wrong_mode(tools, name, args):
    """Features on, but in another mode / with an off source channel: refusal, never a wedge."""
    tools.state["MEASure"] = True  # measurement on, simple mode
    tools.state["CURSor"] = True
    tools.state["CURSor:MODE"] = "TRACk"
    tools.state["MTESt"] = tools.state["SEARch"] = True
    tools.state["CHANnel1:SWITch"] = False
    try:
        run_tool(name, args)
    except ToolError as e:
        assert REFUSAL.search(str(e)), str(e)
    assert not tools.wedged, tools.wedge_cause


# --------------------------------------------- hang class 2: USB writes time out (measured)
def _hang2(fake):
    fake.write(":TRIG:TYPE PATTern")
    fake.write(":TRIGger:PATTern:INPut L,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,H")  # the setter itself is accepted
    assert fake.wedged


def test_write_timeouts_latch_the_driver_as_a_hang():
    fake, s = mk()
    _hang2(fake)
    with pytest.raises(InstrumentUnresponsive, match="not accepting commands.*forced|power"):
        s.query("*IDN?")
    assert s.dead
    n = len(fake.log)
    with pytest.raises(InstrumentUnresponsive):
        s.write(":TIM:SCAL 1e-6")
    assert len(fake.log) == n


def test_write_timeouts_latch_the_server_even_when_they_happen_inside_connect(tools):
    _hang2(tools)
    for _ in range(2):  # the session sync itself fails to write
        with pytest.raises(ToolError):
            run_tool("sds_identify", {})
    assert srv._unresponsive and "not accepting commands" in srv._unresponsive
    n = len(tools.log)
    for name, args in (("sds_status", {}), ("sds_errors", {}), ("sds_screenshot", {})):
        with pytest.raises(ToolError, match="latched"):
            run_tool(name, args)
    assert len(tools.log) == n
    with pytest.raises(ToolError):  # the health check keeps failing until the owner has power-cycled it
        run_tool("sds_health_check", {})
    assert srv._unresponsive
    tools.reset_wedge()
    run_tool("sds_health_check", {})
    assert srv._unresponsive is None


def test_write_timeouts_in_the_session_sync_count_towards_the_latch(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        scope = Scope(fake, sleep=lambda s: None, liveness_timeout=0.01)
        scope.sync()  # as the real connect(): fails before any tool code runs
        yield scope

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    monkeypatch.setattr(srv, "_transport_failures", 0)
    _hang2(fake)
    with pytest.raises(ToolError):
        run_tool("sds_identify", {})
    assert srv._unresponsive is None  # one timeout may be a hiccup
    with pytest.raises(ToolError):
        run_tool("sds_identify", {})
    assert srv._unresponsive and "not accepting commands" in srv._unresponsive
    with pytest.raises(ToolError, match="latched"):
        run_tool("sds_status", {})


def test_first_write_timeout_inside_the_session_sync_already_carries_the_guidance(monkeypatch):
    """Through the real connect(): the very first failure is not a raw 'USB write timed out'."""
    import siglent_sds2354xhd.scope as scope_mod
    from siglent_sds2354xhd.errors import WriteTimeout

    fake = FakeScope()
    _hang2(fake)
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    with pytest.raises(WriteTimeout) as ei:
        with scope_mod.connect():
            pass
    msg = str(ei.value)
    assert "not accepting commands" in msg and "do not retry" in msg
    assert "front panel is dead" in msg and "front panel still works" in msg and "forced power-off" in msg
    assert "cable unplug and replug" in msg  # the one place to update (errors.USB_STUCK_RECOVERY)

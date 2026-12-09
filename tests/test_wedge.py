"""The firmware hang. On the real scope ONE command, `:CURSor:MITem?` (five of five sends, cursors off and on), stopped all SCPI until
a forced power-off. The fake reproduces the hang for that command only; every other query that was tried answers a stale or empty
value, or gets no reply plus -200 with the unit alive (docs/protocol-notes.md). These tests check that no driver, raw or tool path
reaches the wedge through normal use, and that a scope that does stop answering is reported once, clearly, and then left alone."""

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


SAFE_CURSOR_WIRE = {":CURSor?", ":CURS?", ":CURS:TAGS?", ":CURS:XREF?", ":CURS:YREF?"}


def _under_cursor(segment):
    m = re.match(r"\s*:*\s*([A-Za-z]+)\d*", segment)
    return bool(m) and len(m.group(1)) >= 2 and "CURSOR".startswith(m.group(1).upper())


def cursor_wire(fake):
    """Every command on the fake's wire log with a segment under the cursor subsystem, in order. Independent of the driver's matcher:
    every `;`, line-break and NUL separated segment is looked at, with any spelling of two letters or more of CURSOR (`CU`, `CUR`,
    `CURS1`, ...) and any whitespace before the colon. (`:DVM:CURRent?` is not under it.)"""
    return [c for c in fake.commands() if any(_under_cursor(seg) for seg in re.split(r"[;\r\n\x00]", c))]


# -------------------------------------------------- the fake models the wedge
@pytest.mark.parametrize("cursors_on", [False, True])
def test_fake_wedges_on_one_mitem_query_and_stays_wedged(cursors_on):
    """The fake itself, written to directly (the driver would refuse this): ONE `:CURSor:MITem?` is enough (observed five of five
    times, cursors off and on), nothing is answered afterwards, and no abort or clear brings it back; only the owner's power cycle
    does. (The -200 in the error queue is the fake's ASSUMPTION: the unit never answered the error queue afterwards.)"""
    fake = FakeScope()
    fake.state["CURSor"] = cursors_on
    fake.write(":CURSor:MITem?")
    assert fake.wedged and "cursor" in fake.wedge_cause
    assert fake.errors[0].startswith("-200")  # assumed, not observed
    with pytest.raises(NoReply):
        fake.read_message()
    for q in ("*IDN?", ":SYST:ERR?", "*OPC?", ":TIM:SCAL?"):
        with pytest.raises(NoReply):
            fake.write(q)
            fake.read_message()
    assert fake.read_patient(1.0) is None  # a patient read (the driver's abort-and-wait) hears nothing either
    fake.reset_wedge()
    fake.write("*IDN?")
    assert fake.read_message().startswith(b"Siglent")


@pytest.mark.parametrize("cmd", [":CURS:IXD?", ":CURS:X1?", ":CURS:X2?", ":CURS:XDEL?", ":CURS:Y1?", ":CURS:Y2?", ":CURS:YDEL?",
                                 ":CURS:SOUR2?"])
def test_fake_gets_no_reply_and_minus_200_for_a_cursor_value_query_with_cursors_off_and_stays_alive(cmd):
    """Observed 2026-12-09 15:08:20 to 15:08:34 (X1?, X2?, XDELta?, IXDelta?, Y1?): no reply, -200 in the queue, the unit answered
    the next query. Y2?, YDELta? and SOURce2? are modelled alike (never sent with cursors off)."""
    fake = FakeScope()
    fake.write(cmd)
    with pytest.raises(NoReply):
        fake.read_message()
    assert not fake.wedged and fake.errors[0].startswith("-200")
    fake.write("*IDN?")
    assert fake.read_message().startswith(b"Siglent")


@pytest.mark.parametrize("cmd", [":CURS:MODE?", ":CURS:SOUR1?"])
def test_fake_answers_cursor_mode_and_source1_with_cursors_off(cmd):
    """Observed 2026-12-09 15:08:17: `:CURSor:MODE?` MANual,X and `:CURSor:SOURce1?` C1 with cursors off."""
    fake = FakeScope()
    fake.write(cmd)
    assert fake.read_message() and not fake.wedged and fake.errors == []


@pytest.mark.parametrize("cmd", [":CURSor?", ":CURSor:TAGStyle?", ":CURSor:XREFerence?", ":CURSor:YREFerence?"])
def test_fake_answers_the_four_cursor_queries_that_answered_with_cursors_off(cmd):
    fake = FakeScope()
    fake.write(cmd)
    assert fake.read_message() and not fake.wedged and fake.errors == []


def test_unresponsive_message_and_latch_in_the_driver():
    fake, s = mk()
    orig = fake.respond

    def respond(c):
        if c.strip().upper() == ":TIM:SCAL?":
            fake._wedge("simulated")  # the SCPI processor stops (as after the one real hang, `:CURSor:MITem?`)
            return None
        return orig(c)

    fake.respond = respond
    with pytest.raises(InstrumentUnresponsive) as ei:
        s.query(":TIM:SCAL?")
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
    with pytest.raises(NotAllowed):  # under another trigger type the unit answers the stored edge values: not the trigger in force
        s.raw_query(":TRIG:EDGE:SOUR?")
    assert s.raw_query(":TRIG:EDGE:LEV?") == "0.00E+00"  # answered under PULSe (2026-12-08, once)
    for untested in (":DVM:CURR?", ":COUN:CURR?"):  # feature off AND source channel off: never tried (the runs did not read the source)
        with pytest.raises(NotAllowed, match="never tried"):
            s.raw_query(untested)
    assert ":DVM:CURR?" not in fake.commands() and ":COUN:CURR?" not in fake.commands()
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
    fake.trigger_status = "Stop"  # the raw :WAV: queries are only sent to a unit that reads stopped (tests/test_running_fetch.py)
    for pattern, gate in READ_ALLOW:
        cmd = _example(pattern, True)
        if gate:  # every gate fails here (type A429, channels off: a source channel that is off is untested)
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
    ":MEAS:SIMP:VAL? PKPK", ":MEAS:ADV:P1:VAL?", ":MTES:COUN?", ":SEAR:COUN?",
    ":DEC:LIST?", ":HIST:LIST?", ":WAV:DATA?", ":WAV:PRE?",
])
def test_the_wedging_queries_cannot_be_sent_raw_in_a_fresh_state(cmd):
    fake, s = mk()
    with pytest.raises((NotAllowed, ScopeError)):
        s.raw_query(cmd)
    assert not fake.wedged
    assert not any(c.startswith(cmd.split("?")[0]) for c in fake.commands())


def test_random_abbreviation_sweep_of_cursor_queries_is_refused_before_it_is_sent():
    """Every spelling of every cursor query, raw, fresh scope, cursors off: refused, and the only cursor text on the wire is the
    guard's own `:CURSor?` read (the wire log is the evidence; the fake would wedge on anything else)."""
    longs = ["CURSor", "CURS", "CURSO", "CURSOR", "cursor", "Curs"]
    tails = ["IXDelta", "IXD", "IXDEL", "MITem", "MIT", "MITEM", "XDELta", "XDEL", "YDELta", "YDEL", "AXValue", "AYV",
             "MODE", "SOUR1", "X1", "Y2", "XDELTA", "x1"]
    for head, tail, colon in itertools.product(longs, tails, ("", ":")):
        cmd = f"{colon}{head}:{tail}?"
        fake, s = mk()
        with pytest.raises(NotAllowed):
            s.raw_query(cmd)
        assert not fake.wedged, cmd
        assert cursor_wire(fake) in ([], [":CURSor?"]), (cmd, cursor_wire(fake))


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
                     r"hung the instrument|off: switch|only .MANual,X. values|cursors are off|mask test is off|not ADVanced|is not")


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


# ============================================================================================
# The cursor guard. Finding (one unit, one firmware, 2026-12-08 and 2026-12-09): a single
# `:CURSor:MITem?` with cursors off hangs the whole instrument, 3 of 3 times, and the driver's
# abort does not rescue it. So `Scope.query` reads `:CURSor?` itself before ANY cursor value query
# and refuses unless it answers ON: automatic, no flag, no switch. Each test below asserts on the
# fake's wire log that the query was refused BEFORE it went out.
# ============================================================================================
from siglent_sds2354xhd.safety import CURSOR_SAFE_QUERIES, is_cursor_value_query  # noqa: E402

CURSOR_VALUE_QUERIES = [":CURS:IXD?", ":CURSor:IXDelta?", ":CURS:X1?", ":CURS:X2?",
                        ":CURSor:XDELta?", ":CURS:Y1?", ":CURS:Y2?", ":CURS:YDEL?", ":CURS:MODE?", ":CURS:SOUR1?",
                        ":CURS:SOUR?", "::curs:x1?", "CURS:X1?", ":CURS:NEVERHEARDOF?"]


@pytest.mark.parametrize("cmd", CURSOR_VALUE_QUERIES)
def test_the_driver_refuses_a_cursor_value_query_with_cursors_off_before_it_is_sent(cmd):
    fake, s = mk()
    s.allow_unverified = True  # the one switch the driver has must not matter here
    with pytest.raises(NotAllowed, match="cursor value query"):
        s.query(cmd)
    with pytest.raises(NotAllowed, match="cursor value query"):
        s._query_bytes(cmd, 1.0)
    with pytest.raises(NotAllowed, match="query mark"):
        s.write(cmd)  # a query has no business going out as a write either: nothing is written
    assert cursor_wire(fake) == [":CURSor?", ":CURSor?"]  # only the guard's own reads (query and _query_bytes), never the query
    assert not fake.wedged and fake.errors == [] and not s.dead


def test_the_refusal_says_what_cursors_answered_and_that_the_query_was_not_sent():
    fake, s = mk()
    with pytest.raises(NotAllowed) as ei:
        s.query(":CURSor:X1?")
    msg = str(ei.value)
    assert "the query was not sent" in msg and "'OFF'" in msg and "-200" in msg and "hangs" not in msg


# `:CURSor:MITem?` hung the unit every time it was sent (four single sends: cursors off 2026-12-08 22:12, 2026-12-09 03:33 and 03:41,
# cursors ON in MANual,X 2026-12-09 12:16; plus the 2026-12-07 sequence): it is never sent, in any cursor state, by any path; not
# even the guard's `:CURSor?` read goes out for it. Every abbreviation the parser could accept (two letters or more, any case) and the
# older-style `CURSOR_MITEM` spelling count.
MITEM_FORMS = [":CURSor:MITem?", ":CURS:MIT?", ":CURS:MITEM?", ":cursor:mitem?", ":CURS:MITE?", "CURS:MIT?", ":CURS:MIT ?",
               ":TIM:SCAL?;:CURS:MIT?", ":CURS:MODE?;MIT?", ":CURSor:MITem 1", ":CURS:MIT 1", ":CURS:MIT",
               ":CURS:MI?", ":CURS:mi?", ":cu:mi?", ":CUR:MITe?", "CURSOR_MITEM?", "cursor_mitem?", "CURSOR_MI?", "C1:CURSOR_MITEM?",
               ":CURS1:MIT?", "::CURS::MIT?", ":CURS : MIT ?", ":CURS:MITEM_?"]

# Headers that are not the cursor MITem: never caught, so the matcher does not over-reach.
NOT_MITEM = [":MEAS:MIT?", ":SYST:MITem?", ":CURS:MODE MIT", ":CURS:X1?", ":CURSor:SOURce2?", ":TIM:SCAL?", ":MEAS:MI?"]


@pytest.mark.parametrize("cmd", NOT_MITEM)
def test_the_mitem_matcher_does_not_catch_unrelated_headers(cmd):
    from siglent_sds2354xhd.safety import is_cursor_mitem
    assert not is_cursor_mitem(cmd)


@pytest.mark.parametrize("cmd", MITEM_FORMS)
def test_the_mitem_matcher_catches_every_listed_spelling(cmd):
    from siglent_sds2354xhd.safety import is_cursor_mitem
    assert is_cursor_mitem(cmd)


@pytest.mark.parametrize("cmd", [c for c in MITEM_FORMS if "?" in c])  # query forms only: the set forms are not queries
def test_the_fake_wedges_on_every_listed_mitem_spelling_in_both_cursor_states_when_asked_as_a_query(cmd):
    for state in (False, True):
        fake = FakeScope()
        fake.state["CURSor"] = state
        fake.respond(cmd)
        assert fake.wedged, (cmd, state)


@pytest.mark.parametrize("cursors_on", [False, True])
@pytest.mark.parametrize("cmd", MITEM_FORMS)
def test_mitem_is_never_sent_by_query_query_bytes_or_write_in_either_cursor_state(cmd, cursors_on):
    fake, s = mk()
    s.allow_unverified = True
    fake.state["CURSor"] = cursors_on
    with pytest.raises(NotAllowed):
        s.query(cmd)
    with pytest.raises(NotAllowed):
        s._query_bytes(cmd, 1.0)
    with pytest.raises(NotAllowed):
        s.write(cmd)
    assert fake.commands() == [] and not fake.wedged and not s.dead  # nothing on the wire at all, not even the guard read


@pytest.mark.parametrize("cursors_on", [False, True])
def test_the_fake_hangs_on_mitem_in_both_cursor_states(cursors_on):
    """The fake models every send hanging the unit: the query wedges it with cursors off AND on (the driver would never send it; this is the fake)."""
    fake = FakeScope()
    fake.state["CURSor"] = cursors_on
    assert fake.respond(":CURSor:MITem?") is None
    assert fake.wedged and fake.wedge_cause
    assert fake.respond("*IDN?") is None  # and it stays hung


@pytest.mark.parametrize("cursors_on", [False, True])
def test_no_public_path_puts_mitem_on_the_wire(tools, cursors_on):
    """Typed methods, snapshot/status, every MCP tool that touches cursors, and the raw path: the wire log never holds MITem."""
    tools.state["CURSor"] = cursors_on
    for name, args in (("sds_cursors", {}), ("sds_cursor_values", {}), ("sds_status", {}),
                       ("sds_raw_query", {"command": ":CURSor:MITem?"}), ("sds_raw_query", {"command": ":CURS:MIT?"}),
                       ("sds_raw_write", {"command": ":CURSor:MITem 1"})):
        try:
            run_tool(name, args)
        except ToolError:
            pass
    assert not any(re.search(r"MIT", c, re.I) for c in tools.commands()), tools.commands()
    assert not tools.wedged


def test_no_cli_command_puts_mitem_on_the_wire(monkeypatch, capsys):
    import siglent_sds2354xhd.cli as cli
    fake = FakeScope()
    fake.state["CURSor"] = True

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=lambda s: None, liveness_timeout=0.01)

    monkeypatch.setattr(cli, "connect", connect)
    for argv in (["raw", ":CURSor:MITem?"], ["raw", ":CURS:MIT 1"], ["status"]):
        cli.main(argv)
    assert not any(re.search(r"MIT", c, re.I) for c in fake.commands()) and not fake.wedged


def test_with_cursors_on_the_guard_reads_cursor_state_immediately_before_every_value_query():
    fake, s = mk()
    fake.state["CURSor"] = True
    assert s.query(":CURS:X1?") and s.query(":CURS:XDEL?")
    assert fake.commands() == [":CURSor?", ":CURS:X1?", ":CURSor?", ":CURS:XDEL?"]
    fake.state["CURSor"] = False  # switched off at the panel between two queries: the next one is refused
    with pytest.raises(NotAllowed):
        s.query(":CURS:X2?")
    assert ":CURS:X2?" not in fake.commands() and not fake.wedged


@pytest.mark.parametrize("reply", [b"MAYBE\n", b"1\n", b"TRUE\n", b"OFF\n", b"0\n", b"\n", b"ON,OFF\n", b"+ON\n", b'"ON"\n'])
def test_a_cursor_state_reply_that_is_not_a_clean_on_counts_as_not_on(reply):
    fake, s = mk()
    orig = fake.respond
    fake.respond = lambda c: reply if c == ":CURSor?" else orig(c)
    with pytest.raises(NotAllowed, match="not a clean ON"):
        s.query(":CURS:X1?")
    assert ":CURS:X1?" not in fake.commands() and fake.commands() == [":CURSor?"]  # and nothing more was sent


def test_a_silent_cursor_state_read_refuses_and_sends_nothing_further_but_the_liveness_check():
    fake, s = mk()
    orig = fake.respond
    fake.respond = lambda c: None if c == ":CURSor?" else orig(c)
    with pytest.raises(NoReply):
        s.query(":CURS:X1?")
    assert cursor_wire(fake) == [":CURSor?"]  # asked once, no retry, the value query never went out
    assert fake.commands() == [":CURSor?", "*IDN?", ":SYST:ERR?"]  # only the driver's usual liveness check followed
    assert not fake.wedged


def test_a_cursor_state_read_that_answers_with_a_late_unrelated_reply_refuses():
    """A reply that is not the answer to `:CURSor?` (here: what a channel switch query would have left) does not open the gate."""
    fake, s = mk()
    orig = fake.respond
    fake.respond = lambda c: b"1.00E+00\n" if c == ":CURSor?" else orig(c)
    with pytest.raises(NotAllowed):
        s.query(":CURS:X1?")
    assert ":CURS:X1?" not in fake.commands()


@pytest.mark.parametrize("query", [":CHAN1:SWIT?", ":CURSor?", "*IDN?", ":CURS:X1?", ":TIM:SCAL?;:CURS:MIT?", "*OPC?"])
def test_a_query_cannot_be_sent_as_a_write_so_no_stale_reply_can_open_the_cursor_gate(query):
    """The review's sequence: a query written with check=False leaves its reply (`ON`) queued; the guard's `:CURSor?` read then used to
    take it for its own and let `:CURS:X1?` out with cursors off. Now the write itself is refused, before anything is sent."""
    fake, s = mk()
    fake.state["CHANnel1:SWITch"] = True
    with pytest.raises(NotAllowed, match="query mark"):
        s.write(query, check=False)
    with pytest.raises(NotAllowed, match="query mark"):
        s.slow_write(query)
    assert fake.commands() == [] and fake.replies == []
    with pytest.raises(NotAllowed, match="cursor value query"):
        s.query(":CURS:X1?")
    assert fake.commands() == [":CURSor?"] and not fake.wedged


def test_the_one_query_the_write_path_allows_is_the_selfcal_close_out_idn_and_nothing_else():
    fake, s = mk()
    with pytest.raises(NotAllowed):
        s._send("*IDN?", 1.0)  # not without the named exemption
    with pytest.raises(NotAllowed):
        s._send(":CURSor?", 1.0, selfcal_close_out_idn=True)  # the exemption is for exactly `*IDN?`
    with pytest.raises(NotAllowed):
        s._send("*IDN?;:CURS:MIT?", 1.0, selfcal_close_out_idn=True)
    assert fake.commands() == []
    s._send("*IDN?", 1.0, selfcal_close_out_idn=True)
    assert fake.commands() == ["*IDN?"]


def test_a_write_with_a_query_mark_anywhere_is_refused_even_inside_quotes():
    """R28-1: whether the firmware reads a `?` inside a quoted string as a query is unknown, so quotes hide nothing."""
    fake, s = mk()
    with pytest.raises(NotAllowed, match="query mark"):
        s.write(':CHAN1:LAB:TEXT "OK?"')
    n = len(fake.commands())
    for bad in ('":CURS:MIT?', '"a";:CURS:MIT?', ':CHAN1:LAB:TEXT "a" ?'):
        with pytest.raises(NotAllowed):
            s.write(bad, check=False)
    assert len(fake.commands()) == n == 0 and not fake.wedged


# R28-1 cases A1 (separator in a label), B1 (stale reply through a label), C1 (single quotes): raw writes with check=False, nothing
# on the wire, the fake not wedged
QUOTED_SMUGGLES = [
    ':CHAN1:LAB:TEXT "a;:CURS:MIT?;b"', ':CHAN1:LAB:TEXT "x;:CHAN1:SWIT?;y"',
    ":CHAN1:LAB:TEXT '\"';:CURS:MIT?;:CHAN1:LAB:TEXT '\"'", ":CHAN1:LAB:TEXT 'a?b'", ':CHAN1:LAB:TEXT "a?b"',
]


@pytest.mark.parametrize("cmd", QUOTED_SMUGGLES)
def test_a_query_or_separator_hidden_in_quotes_never_reaches_the_wire(cmd):
    fake, s = mk()
    fake.state["CHANnel1:SWITch"] = True
    with pytest.raises(NotAllowed):
        s.write(cmd, check=False)
    assert fake.commands() == [] and not fake.wedged
    with pytest.raises(NotAllowed, match="cursor value query"):  # the stale-reply sequence of B1: the gate still reads its own reply
        s.query(":CURS:X1?")
    assert fake.commands() == [":CURSor?"] and not fake.wedged


@pytest.mark.parametrize("text", ["a;:CURS:MIT?;b", "x;y", "a?b", "it's", "a'b", 'say "hi"', "a\nb", "café", "\x00"])
def test_quote_refuses_what_it_cannot_prove_harmless_and_names_the_character(text):
    from siglent_sds2354xhd.scpi import quote
    with pytest.raises(ValueError) as e:
        quote(text)
    msg = str(e.value)
    assert any(ch in msg for ch in (";", "?", "'", '"')) or "printable ASCII" in msg
    assert quote("CH 1 - ok_2") == '"CH 1 - ok_2"'


@pytest.mark.parametrize("label", ["a;:CURS:MIT?;b", "x;:CHAN1:SWIT?;y", "a;:CHAN2:IMP FIFTy;:CHAN1:LAB:TEXT b", "OK?", "it's"])
def test_a_label_cannot_carry_a_second_command_or_a_query_to_the_wire(label):
    fake, s = mk()
    with pytest.raises(ValueError):
        s.set_channel(1, label=label)
    assert fake.commands() == [] and not fake.wedged
    assert fake.state.get("CHANnel2:IMPedance") != "FIFTy"


def test_the_mcp_label_tool_refuses_a_smuggling_label_and_sends_nothing(tools):
    fake = tools  # the fixture is the fake scope
    n = len(fake.commands())
    with pytest.raises(ToolError, match="label or file name"):
        run_tool("sds_set_channel", {"channel": 1, "label": "a;:CURS:MIT?;b"})
    assert not fake.wedged and not any("LAB" in c or "CURS" in c for c in fake.commands()[n:])
    assert srv._unresponsive is None


@pytest.mark.parametrize("cmd", [":CHAN1:SWIT?;:CHAN2:SWIT?", "*IDN?;*IDN?", ":TIM:SCAL?;", ";:TIM:SCAL?"])
def test_a_compound_query_is_refused_by_query_and_query_bytes_and_nothing_is_sent(cmd):
    """R28-6a: the extra reply of a compound could sit unread for the next read (the cursor gate's) to take as its own."""
    fake, s = mk()
    for call in (lambda: s.query(cmd), lambda: s._query_bytes(cmd, 1.0)):
        with pytest.raises(NotAllowed, match="compound queries are not supported"):
            call()
    assert fake.commands() == [] and not fake.wedged and s.out_of_step is None


def test_no_driver_call_site_sends_a_semicolon_through_query():
    import pathlib
    src = pathlib.Path(__import__("siglent_sds2354xhd").__file__).parent
    for f in src.glob("*.py"):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            assert not re.search(r"(?:\.query|_query_bytes)\(f?[\"'][^\"']*;", line), f"{f.name}:{n}: {line.strip()}"


@pytest.mark.parametrize("how", ["query", "_query_bytes"])
def test_a_transfer_cut_off_mid_reply_marks_the_scope_out_of_step_until_sync(how):
    """R28-6b: a TransportError (not silence) part way through a reply may leave the rest of it for the next read."""
    from siglent_sds2354xhd.errors import TransportError
    fake, s = mk()
    real = fake.read_message

    def cut(timeout=None):
        raise TransportError("USB transfer stalled mid-reply: test")
    fake.read_message = cut
    with pytest.raises(TransportError):
        s.query(":TIM:SCAL?") if how == "query" else s._query_bytes(":TIM:SCAL?", 1.0)
    fake.read_message = real
    assert s.out_of_step and "mid-transfer" in s.out_of_step
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="sync"):
        s.query(":CURS:X1?")
    assert len(fake.commands()) == n  # not even the gate read went out
    s.sync()
    assert s.out_of_step is None and s.query("*IDN?")


def test_silence_is_still_not_an_out_of_step_marker():
    fake, s = mk()
    with pytest.raises(NoReply):
        s.query(":NOPE:NOTHING?")
    assert s.out_of_step is None


def test_check_raw_refuses_a_tab_with_the_same_message_the_driver_uses():
    from siglent_sds2354xhd.safety import require_one_line
    with pytest.raises(NotAllowed) as raw:
        check_raw(":TIM:SCAL?\t")
    with pytest.raises(NotAllowed) as drv:
        require_one_line(":TIM:SCAL?\t")
    assert str(raw.value) == str(drv.value)
    with pytest.raises(NotAllowed, match="one line of printable ASCII"):
        check_raw(":CHAN1:SCAL\t1")


def test_an_out_of_step_scope_sends_no_gate_read_and_no_value_query():
    fake, s = mk()
    fake.state["CURSor"] = True
    s.out_of_step = "interrupted"  # as after Ctrl-C mid-command: a reply may be unread
    with pytest.raises(ScopeError):
        s.query(":CURS:X1?")
    assert fake.commands() == []


# every spelling of the review's R27-1: a cursor value query hidden behind a line break, a compound, a detached `?`, a NUL, ...
HIDDEN_CURSOR_QUERIES = [
    "*IDN?\n:CURS:MIT?", "*IDN?\r\n:CURS:MIT?", ":TIM:SCAL?\n:CURS:X1?", "*IDN?;:CUR:MIT?", "*IDN?;:CURS:MIT?",
    ":CURS:MIT ?", ":CURS\t:MIT?", ":CURS:MIT?X", "\x00:CURS:MIT?", ":CURS:MIT?\x00*IDN?", ":CURS:MODE?;MIT?",
    ":CU:MIT?", ":CURS1:MIT?", "*IDN?;:CURSOR:MITEM?", ":CURS:XREF?;:CURS:MIT?", ":CURS? ;:CURS:MIT?", ":CURSor ?",
    ":CURS?X", ":CURS:XREF ?", ":CURS:TAGS? 1", "*IDN?\t;:CURS:MIT?", ":CURS:MIT?\n", "\n:CURS:MIT?", ":CURS:MIT?\r",
    ":TIM:SCAL?;;:CURS:MIT?", ":CURS:MIT?;*IDN?", " :CURS:MIT?", ":CURS :MIT?", ":CURS: MIT?", ":CURS:MIT? ;",
    # R28-3: the older Siglent/LeCroy-style cursor queries, with or without a `Cn:` prefix
    "CRVA?", "C1:CRVA? HREL", "C1:CRVA?", ":C1:CRVA? HREL", "CRMS?", "C1:CRMS?", "CRST?", "C2:CRST?", "CRAU?", "C1:CRAU?",
    "crva?", "C1:CURSOR_VALUE? HREL", "CURSOR_VALUE?", "CURSOR_MEASURE?", "C1:CURSOR_SET?", "C1 : CRVA?", "C1:CRVA ?",
]


@pytest.mark.parametrize("cmd", HIDDEN_CURSOR_QUERIES)
def test_no_spelling_puts_a_cursor_value_query_on_the_wire_with_cursors_off(cmd):
    fake, s = mk()
    for call in (lambda: s.query(cmd), lambda: s._query_bytes(cmd, 1.0), lambda: s.write(cmd, check=False),
                 lambda: s.slow_write(cmd), lambda: s.raw_query(cmd)):
        with pytest.raises((NotAllowed, ScopeError)):
            call()
    assert set(fake.commands()) <= {":CURSor?"}, fake.commands()  # at most the guard's own read; never the text, never a part of it
    assert not fake.wedged and fake.errors == [] and not s.dead


@pytest.mark.parametrize("cmd", [c for c in HIDDEN_CURSOR_QUERIES if re.search(r"[^\x20-\x7e]", c)])
def test_text_that_is_not_one_line_of_printable_ascii_is_refused_before_anything_is_written(cmd):
    fake, s = mk()
    fake.state["CURSor"] = True  # even with cursors on: the text itself is refused, so the guard read is not even sent
    for call in (lambda: s.query(cmd), lambda: s._query_bytes(cmd, 1.0), lambda: s.write(cmd, check=False)):
        with pytest.raises(NotAllowed, match="one line of printable ASCII"):
            call()
    assert fake.commands() == []


def test_the_fake_really_splits_lines_and_compounds(  # the fake must not be able to hide R27-1 again
):
    for text in ("*IDN?\n:CURS:MIT?", "*IDN?;:CURS:MIT?", ":CURS:MODE?;MIT?", "\x00:CURS:MIT?", ":CURS:MIT ?", ":CURS:MIT?X"):
        fake = FakeScope()
        fake.write(text)
        assert fake.wedged, text
    fake = FakeScope()
    fake.write("*IDN?;:TIM:SCAL?")
    assert b";" in fake.read_message() and not fake.wedged


def test_the_cursor_guard_has_no_flag_or_switch():
    import inspect
    assert list(inspect.signature(Scope.query).parameters) == ["self", "command", "timeout"]
    assert list(inspect.signature(Scope.raw_query).parameters) == ["self", "command", "timeout"]


@pytest.mark.parametrize("cmd,expected", [
    (":CURSor?", False), (":CURS?", False), ("cursor?", False), (":CURSor:TAGStyle?", False), (":CURS:TAGS?", False),
    (":CURS:XREF?", False), (":CURSor:YREFerence?", False),
    (":CURS:TAG?", True), (":CURS:TA?", True), (":CURS:X1?", True), (":CURSor:MITem?", True), (":CURS:XREF1?", True),
    (":CURS:TAGS? 1", True), ("::CURS:X1?", True), (":CUR:MIT?", True), (":TIM:SCAL?;:CURS:MIT?", True),
    (":CURS:MODE MANual,X", False), (":CURS ON", False), (":TIM:SCAL?", False), ("*IDN?", False), ("", False),
    # every segment, a detached `?`, text after `?`, control characters, short prefixes (the review's R27-1)
    ("*IDN?;:CURS:MIT?", True), ("*IDN?;:CUR:MIT?", True), (":CURS:MIT ?", True), (":CURS:MIT?X", True), (":CURSor ?", True),
    (":CURS?X", True), (":CURS:XREF ?", True), (":CURS\t:MIT?", True), ("\x00:CURS:MIT?", True), ("*IDN?\n:CURS:MIT?", True),
    ("*IDN?\r\n:CURS:MIT?", True), (":CU:MIT?", True), (":CURS1:MIT?", True), (":CURS:MODE?;MIT?", True),
    (":CURS?;:CURS:MIT?", True), (":CURS? ", False), (":CURS ON;:CURS:MODE MAN", False), (":DVM:CURR?", False),
    (":COUN:CURR?", False), (":CHAN1:SWIT?;:TIM:SCAL?", False), ("C1:CPL?", False),
    # R28-3: older-dialect cursor queries count, in any prefix form; unrelated modern headers and the measurement item CRMS do not
    ("CRVA?", True), ("C1:CRVA? HREL", True), ("CRMS?", True), ("C1:CRMS?", True), ("CRST?", True), ("CRAU?", True),
    ("C1:CURSOR_VALUE? HREL", True), ("CURSOR_VALUE?", True), ("c1:crva?", True), ("CRVA ?", True), ("CRVA", False),
    (":MEAS:SIMP:VAL? CRMS", False), (":MEAS:ADV:P1:TYPE CRMS", False), (":MTES:MASK:CRE", False), (":MTESt:MASK:CREate?", False),
    ("C1:VDIV?", False), ("C1:CPL?", False), ("TDIV?", False), ("SARA?", False), (":CRATE?", False),
])
def test_which_queries_count_as_cursor_value_queries(cmd, expected):
    assert is_cursor_value_query(cmd) is expected


def test_the_four_safe_cursor_queries_are_exactly_those_observed_answering_with_cursors_off():
    assert CURSOR_SAFE_QUERIES == ("CURSor", "CURSor:TAGStyle", "CURSor:XREFerence", "CURSor:YREFerence")


def test_typed_cursor_methods_and_status_never_put_a_cursor_value_query_on_the_wire_with_cursors_off():
    fake, s = mk()
    s.allow_unverified = True
    s.snapshot()
    st = s.cursor_state()
    assert st["enabled"] is False and "mode" not in st
    assert s.cursor_config()["enabled"] is False  # read-only call
    with pytest.raises(NotAllowed, match="cursors are off"):
        s.cursor_values()
    assert set(cursor_wire(fake)) <= SAFE_CURSOR_WIRE
    assert not fake.wedged and fake.errors == []


@pytest.mark.parametrize("cmd", [":CURS:MODE?", ":CURS:SOUR1?", ":CURS:SOUR2?", ":CURS:X1?", ":CURS:X2?", ":CURS:XDEL?",
                                 ":CURS:Y1?", ":CURS:Y2?", ":CURS:YDEL?"])
def test_raw_cursor_value_queries_are_refused_in_every_cursor_state_and_nothing_is_sent(cmd):
    """Never seen answered, with cursors on or off, so refused by every raw path (like any unverified value query): not even the
    guard's `:CURSor?` read goes out."""
    fake, s = mk()
    with pytest.raises(NotAllowed, match="not in the raw query allow-list"):
        s.raw_query(cmd)
    fake.state["CURSor"] = True
    with pytest.raises(NotAllowed, match="not in the raw query allow-list"):
        s.raw_query(cmd)
    assert fake.commands() == [] and not fake.wedged


@pytest.mark.parametrize("cmd", [":CURSor:IXDelta?", ":CURSor:MITem?", ":CURS:IXD?", ":CURS:MIT?"])
def test_the_two_hanging_headers_stay_denied_by_name_on_the_raw_path_even_with_cursors_on(cmd):
    fake, s = mk()
    fake.state["CURSor"] = True
    with pytest.raises(NotAllowed, match="denied in raw mode"):
        s.raw_query(cmd)
    assert fake.commands() == []  # nothing at all was sent


def test_raw_state_queries_of_cursors_stay_free():
    fake, s = mk()
    for q in (":CURSor?", ":CURSor:TAGStyle?", ":CURSor:XREFerence?", ":CURSor:YREFerence?"):
        assert s.raw_query(q)
    assert not fake.wedged and fake.errors == [] and fake.commands() == [":CURSor?", ":CURSor:TAGStyle?",
                                                                         ":CURSor:XREFerence?", ":CURSor:YREFerence?"]


def test_tools_never_put_a_cursor_value_query_on_the_wire_with_cursors_off(tools):
    for name, args in (("sds_cursor_values", {}), ("sds_cursors", {}), ("sds_status", {}),
                       ("sds_raw_query", {"command": ":CURS:X1?"}), ("sds_raw_query", {"command": ":CURS:MODE?"}),
                       ("sds_raw_query", {"command": ":CURSor:MITem?"}), ("sds_raw_query", {"command": ":CURS:IXD?"})):
        try:
            run_tool(name, args)
        except ToolError as e:
            assert name != "sds_cursors" and name != "sds_status", str(e)
    assert set(cursor_wire(tools)) <= SAFE_CURSOR_WIRE
    assert not tools.wedged and srv._unresponsive is None


def test_cli_raw_cursor_value_queries_are_refused_before_they_are_sent(monkeypatch, capsys):
    import siglent_sds2354xhd.cli as cli
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=lambda s: None, liveness_timeout=0.01)

    monkeypatch.setattr(cli, "connect", connect)
    assert cli.main(["raw", ":CURS:X1?"]) == 1
    assert "allow-list" in capsys.readouterr().err
    assert cli.main(["raw", ":CURSor:MITem?"]) == 1
    assert fake.commands() == [] and not fake.wedged  # neither sent anything at all


# --------------------------------------- five off-feature queries that ANSWERED on the unit (2026-12-08, one run each)
def test_the_fake_answers_the_five_off_feature_queries_as_the_real_unit_did():
    fake = FakeScope()  # DVM, counter and measurement off, trigger type EDGE
    expected = {":DVM:CURR?": "0.00E+00", ":COUN:CURR?": "0.00E+00",
                ":MEAS:SIMP:VAL? PKPK": "The number of measurements is zero", ":MEAS:ADV:P1:VAL?": "0.000000E+00"}
    for q, want in expected.items():
        fake.write(q)
        assert fake.read_message().decode().strip() == want, q
    fake.state["TRIGger:TYPE"] = "PULSe"
    fake.write(":TRIG:EDGE:LEV?")
    assert fake.read_message().decode().strip() == "0.00E+00"
    assert not fake.wedged and fake.errors == []


def test_raw_dvm_and_counter_readings_are_refused_as_untested_when_their_source_channel_is_off():
    """Observed only with the feature off and the source channel NOT read (presumably the default, on): so a source channel that is
    off is refused automatically, whatever the feature state, worded as untested (not as a hang)."""
    for query, feature, source in ((":DVM:CURR?", "DVM", ":DVM:SOUR?"), (":COUN:CURR?", "COUNter", ":COUN:SOUR?")):
        fake, s = mk()
        assert s.raw_query(query) == "0.00E+00"  # default source on, feature off: the observed case, no manual step
        fake.state["CHANnel1:SWITch"] = False
        n = len(fake.commands())
        for on in (False, True):
            fake.state[feature] = on
            with pytest.raises(NotAllowed, match="never tried") as ei:
                s.raw_query(query)
            assert "hang" not in str(ei.value).replace("not a known hang", "")
        assert query not in fake.commands()[n:] and not fake.wedged


def test_raw_edge_level_is_free_under_edge_and_pulse_and_refused_as_untested_under_other_types():
    fake, s = mk()
    for ttype in ("EDGE", "PULSe"):
        fake.state["TRIGger:TYPE"] = ttype
        assert s.raw_query(":TRIG:EDGE:LEV?")
    for ttype in ("PATTern", "VIDeo", "WINDow", "RUNT", "SLOPe", "DELay"):
        fake.state["TRIGger:TYPE"] = ttype
        n = len(fake.commands())
        with pytest.raises(NotAllowed, match="stored edge level"):
            s.raw_query(":TRIG:EDGE:LEV?")
        assert ":TRIG:EDGE:LEV?" not in fake.commands()[n:]
    assert not fake.wedged
    fake2 = FakeScope()
    fake2.state["TRIGger:TYPE"] = "SLOPe"
    fake2.write(":TRIG:EDGE:LEV?")  # observed 2026-12-09 15:08:16 under SLOPe, UART and INTerval: answered, no hang
    assert fake2.read_message().decode().strip() and not fake2.wedged and fake2.errors == []


def test_the_five_need_no_manual_step_in_the_driver():
    """No flag, no confirmation: raw reads answer, typed reads report the feature as off instead of passing a zero on."""
    fake, s = mk()
    s.allow_unverified = True  # (only so that the typed advanced read below is allowed to look at every item)
    fake.state["TRIGger:TYPE"] = "PULSe"
    assert s.raw_query(":DVM:CURR?") == "0.00E+00" and s.raw_query(":COUN:CURR?") == "0.00E+00"
    assert s.raw_query(":TRIG:EDGE:LEV?") == "0.00E+00"
    assert s.dvm()["value"] is None and s.counter()["value"] is None
    out = s.advanced_values()
    assert out["values"] == {} and len(out["skipped"]) == 12
    assert not fake.wedged and fake.errors == []

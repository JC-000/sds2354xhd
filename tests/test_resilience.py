"""Stream resync, busy-versus-dead, padding and short-packet handling, the server latch,
and wider sweeps for the hang. Everything here runs against the fakes only."""

import asyncio
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NoReply, NotApplicableNow, ScopeError, TransportError
from siglent_sds2354xhd.files import resolve_output
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.transport import UsbtmcTransport


def mk(**kw):
    fake = FakeScope(**kw)
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01, health_timeout=0.01)


def usb_scope(**dev_kw):
    fake = FakeScope()
    dev = FakeUsbDevice(fake.respond, **dev_kw)
    t = UsbtmcTransport(device=dev, timeout=0.05)
    return fake, dev, t, Scope(t, liveness_timeout=0.05, health_timeout=0.05, sleep=lambda x: None)


# ------------------------------------------------ N1: padding, short packets
@pytest.mark.parametrize("pad", [True, False])
@pytest.mark.parametrize("zlp", [True, False])
def test_every_reply_length_1_to_600_with_and_without_padding(pad, zlp):
    for n in range(1, 601):
        payload = bytes((i * 11 + n) % 251 for i in range(n))
        dev = FakeUsbDevice(lambda c, p=payload: p, pad=pad, zlp=zlp)
        t = UsbtmcTransport(device=dev, timeout=0.05)
        assert t.query_bytes("X?") == payload, (n, pad, zlp)
        assert t.query_bytes("X?") == payload, (n, pad, zlp, "second")  # nothing left over in the pipe
        t.close()


@pytest.mark.parametrize("pad", [True, False])
def test_long_replies_around_packet_boundaries(pad):
    for n in (1000, 1012, 1024 - 12, 1024 - 13, 1024 - 14, 2048 - 12, 4096 - 12, 4096 - 11, 65536 + 5, 200_001):
        payload = bytes(i % 253 for i in range(n))
        dev = FakeUsbDevice(lambda c, p=payload: p, pad=pad)
        t = UsbtmcTransport(device=dev, timeout=0.05, max_transfer=65536)
        assert t.query_bytes("X?") == payload, (n, pad)
        t.close()


def test_idn_of_every_awkward_length_works_without_padding():
    for extra in range(0, 8):
        idn = "Siglent Technologies,SDS2354X HD," + "S" * (14 + extra) + ",2.5.0.1.2.3.4\n"
        fake = FakeScope(idn=idn.strip())
        dev = FakeUsbDevice(fake.respond, pad=False)
        t = UsbtmcTransport(device=dev, timeout=0.05)
        assert Scope(t).identify().model == "SDS2354X HD"
        t.close()


def test_declared_size_is_authoritative_a_short_read_does_not_end_the_transfer():
    """Measured on the instrument: a 74-byte *IDN? reply came back as a 64-byte read and then a
    12-byte one; the first read of 512 was not the whole transfer."""
    for packet in (64, 512):
        payload = b"S" * 62
        dev = FakeUsbDevice(lambda c: payload, packet=packet, one_packet_reads=True)
        t = UsbtmcTransport(device=dev, timeout=0.05)
        t._mps = packet  # what the endpoint descriptor would say
        assert t.query_bytes("*IDN?") == payload
        assert t.last_transfer == (76, 74)  # the device pads to 4 bytes (measured)
        t.close()


def test_a_transfer_that_never_delivers_what_it_declared_is_a_stall():
    dev = FakeUsbDevice(lambda c: b"x" * 50)
    t = UsbtmcTransport(device=dev, timeout=0.05)
    real = dev.write

    def write(ep, data, timeout=None):
        n = real(ep, data, timeout)
        if dev.queue and dev.queue[-1]["data"][:1] == b"\x02":
            dev.queue[-1]["data"][4:8] = (500).to_bytes(4, "little")  # claim 500 bytes, send 50
        return n

    dev.write = write
    with pytest.raises(TransportError, match="stalled"):
        t.query_bytes("X?")
    t.close()


def test_leftover_bytes_of_an_abandoned_transfer_are_skipped_not_parsed_as_a_header():
    """A killed process leaves the tail of a reply in the pipe (measured: the next session
    read 'implausible transfer size 775106098' from it)."""
    for junk in (b"7,2.5.0.1.2.3.4\n\0\0", b"\n\n", b"x" * 40, b"\x02" * 13, bytes(range(1, 30))):
        dev = FakeUsbDevice(lambda c: b"42\n", packet=64, one_packet_reads=True)
        dev.queue.append({"data": bytearray(junk), "zlp_pending": False})
        t = UsbtmcTransport(device=dev, timeout=0.05)
        assert t.query("X?") == "42", junk
        assert t.query("X?") == "42"
        t.close()


@pytest.mark.parametrize("packet", [64, 512])
@pytest.mark.parametrize("one", [False, True])
def test_reply_lengths_with_hardware_like_packets(packet, one):
    for n in range(1, 400):
        payload = bytes((i * 3 + n) % 251 for i in range(n))
        dev = FakeUsbDevice(lambda c, p=payload: p, packet=packet, one_packet_reads=one)
        t = UsbtmcTransport(device=dev, timeout=0.05)
        t._mps = packet
        assert t.query_bytes("X?") == payload, (n, packet, one)
        assert t.query_bytes("X?") == payload
        t.close()


# ----------------------------------------------- N2: late replies, any shape
LATE = [
    ("*OPC?", "1"), ("*ESR?", "0"), ("*STB?", "0"), (":WAV:MAXP?", "5000000"), (":DISP:INT?", "50"),
    (":TIM:SCAL?", "1.00E-06"), (":CHAN1:SWIT?", "ON"), (":ACQ:POIN?", "2.00E+04"),
]


@pytest.mark.parametrize("query,text", LATE)
def test_a_late_reply_of_any_shape_does_not_desync_the_stream(query, text):
    fake, dev, t, s = usb_scope()
    dev.late_next = True
    with pytest.raises(NoReply) as ei:
        s.query(query, timeout=0.05)
    assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
    # every following reply answers its own query
    assert s.query(":TIM:SCAL?") == "1.00E-06"
    assert s.query("*OPC?") == "1"
    assert s.query(":CHAN1:SWIT?") == "ON"
    assert s.query("*IDN?").startswith("Siglent")
    assert s.drain_errors() == []
    t.close()


def test_a_late_error_queue_reply_does_not_desync_the_stream():
    fake, dev, t, s = usb_scope()
    fake.push_error(-113, "Undefined header;:FOO?")
    dev.late_next = True
    with pytest.raises(NoReply):
        s.query(":SYST:ERR?", timeout=0.05)  # its reply, an error-looking one, arrives late
    assert s.query("*OPC?") == "1" and s.query(":TIM:SCAL?") == "1.00E-06"
    t.close()


def test_a_late_idn_reply_does_not_desync_the_stream():
    fake, dev, t, s = usb_scope()
    dev.late_next = True
    with pytest.raises(NoReply):
        s.query("*IDN?", timeout=0.05)
    assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"
    t.close()


def test_strictly_shaped_error_entries_only():
    from siglent_sds2354xhd.scpi import parse_error

    for bad in ("0", "1", "-113", "1.00E-06", "ON", 'x,"y"', "0,No error", '0,"No error', "", "Siglent,a,b,c"):
        with pytest.raises(ValueError):
            parse_error(bad)
    assert parse_error('0,"No error"').code == 0
    assert parse_error('-113,"Undefined header;:A,B?"').message == "Undefined header;:A,B?"


# -------------------------------------------------- N3: busy is not dead
def test_slow_operations_wait_on_opc_before_the_error_queue():
    fake, s = mk()
    s.autoset(confirm=True)
    cmds = fake.commands()
    assert cmds.index(":AUToset") < cmds.index("*OPC?") < cmds.index(":SYST:ERR?")
    fake.log.clear()
    s.set_acquisition(memory_depth="2M")
    cmds = fake.commands()
    assert cmds.index(":ACQ:MDEP 2M") < cmds.index("*OPC?") < cmds.index(":SYST:ERR?")
    fake.log.clear()
    s.recall_factory_default(confirm=True)
    s.reset(confirm=True)
    cmds = fake.commands()
    assert cmds.index(":RECall:FDEFault") < cmds.index("*OPC?") < cmds.index(":SYST:ERR?")
    assert cmds.index("*RST") < cmds.index("*OPC?", cmds.index("*RST"))
    # long timeouts for these, the ordinary one for ordinary setters
    assert any(t == 30.0 for c, t in fake.log if c == "*OPC?")


@pytest.mark.parametrize("op", [
    lambda s: s.autoset(confirm=True),
    lambda s: s.recall_factory_default(confirm=True),
    lambda s: s.reset(confirm=True),
])
@pytest.mark.parametrize("busy", [1, 2])  # reads that time out: the patient wait is one more
def test_a_busy_scope_is_not_called_hung_and_the_stream_stays_in_step(op, busy):
    fake, s = mk()
    fake.busy_for(busy)
    try:
        op(s)
    except ScopeError as e:  # may or may not have been applied: not a hang, not a latch
        assert not isinstance(e, InstrumentUnresponsive) and "still answering" in str(e)
    assert not s.dead
    assert s.query(":TIM:SCAL?") == "1.00E-06"
    assert s.query("*OPC?") == "1"
    assert s.identify().model == "SDS2354X HD"
    assert s.drain_errors() == []


@pytest.mark.parametrize("busy", [1, 2])
def test_a_memory_depth_change_on_a_busy_scope_is_not_a_hang(busy):
    fake, s = mk()
    orig = fake.respond

    def respond(cmd):  # the scope gets busy with the depth change itself (the validation reads came first)
        if cmd.startswith(":ACQ:MDEP "):
            fake.busy_for(busy)
        return orig(cmd)

    fake.respond = respond
    try:
        s.set_acquisition(memory_depth="20M")
    except ScopeError as e:
        assert not isinstance(e, InstrumentUnresponsive)
    assert not s.dead and s.identify().model == "SDS2354X HD"


def test_a_setter_on_a_busy_scope_says_it_may_have_been_applied():
    fake, s = mk()
    fake.busy_for(1)  # the error-queue read after a setter finds the scope busy
    with pytest.raises(ScopeError, match="may or may not have been applied") as ei:
        s.write(":TIM:SCAL 2e-6")
    assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
    assert s.query(":TIM:SCAL?") == "2.00E-06" and s.query("*OPC?") == "1"  # applied, and in step


def test_silence_for_longer_than_the_patience_is_a_hang():
    fake, s = mk()
    fake.busy_for(10_000)
    with pytest.raises(InstrumentUnresponsive, match="forced power-off") as ei:
        s.query(":TIM:SCAL?")
    assert s.dead and "not answering" in str(ei.value)


def test_the_patient_check_resends_the_sentinel_a_bounded_number_of_times():
    """A reply whose request timed out is lost (measured), so waiting longer on the same request
    cannot work: the sentinel is re-sent for each try (1 + ceil(health_timeout / 5 s) tries)."""
    fake, s = mk()
    fake.busy_for(10_000)
    with pytest.raises(InstrumentUnresponsive):
        s.query(":TIM:SCAL?")
    assert fake.commands().count("*ESE?") == 2 or fake.commands().count("*IDN?") == 2
    s2 = Scope(FakeScope(), sleep=lambda x: None, liveness_timeout=0.01, health_timeout=12.0)
    s2.transport.busy_for(10_000)
    with pytest.raises(InstrumentUnresponsive):
        s2.query(":TIM:SCAL?")
    assert s2.transport.commands().count("*IDN?") == 1 + 3  # 12 s of patience in tries of 4 s


@pytest.mark.parametrize("query", ["*OPC?", ":TIM:SCAL?", ":CHAN1:SWIT?", "*ESR?"])
def test_a_reply_lost_after_a_timeout_does_not_desync_anything(query):
    fake, dev, t, s = usb_scope()
    dev.lose_next = True
    with pytest.raises(NoReply) as ei:
        s.query(query, timeout=0.05)
    assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
    assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"
    t.close()


def test_health_leaves_the_session_in_sync_after_a_busy_spell():
    fake, s = mk()
    fake.busy_for(1)
    out = s.health()
    assert out["alive"] and out["model"] == "SDS2354X HD" and out["errors"] == []
    assert s.query("*OPC?") == "1" and s.query(":TIM:SCAL?") == "1.00E-06"


def test_the_waveform_wait_is_generous_not_five_seconds():
    fake, s = mk(points=100)
    s.fetch_waveform("C1")
    assert all(t == 30.0 for c, t in fake.log if c == ":WAV:DATA?")
    assert all(t == 10.0 for c, t in fake.log if c == ":WAV:PRE?")


# ----------------------------------------- N4: -200 then silence, first call
def _silent_then_dies_after(fake, delay):
    """`:TIM:SCAL?` gets no reply and a -200, and the unit then answers `delay` more commands before it stops (the follow-up is
    `*IDN?`, the error queue twice (the -200, then `0,"No error"`), `*IDN?`: four commands)."""
    orig = fake.respond

    def respond(c):
        if c.strip().upper() == ":TIM:SCAL?":
            fake.push_error(-200, "Execution error")
            fake.countdown = delay
            return None
        return orig(c)

    fake.respond = respond


@pytest.mark.parametrize("delay", [0, 1, 2, 3])
def test_a_unit_that_dies_at_any_step_of_the_follow_up_is_latched_as_hung(delay):
    """Silence on ANY step of the follow-up (the liveness query, the first or the last error-queue read, the final liveness
    query) is the hang signature: latched on the first call, and nothing more is sent afterwards."""
    fake, s = mk()
    _silent_then_dies_after(fake, delay)
    with pytest.raises(InstrumentUnresponsive) as ei:
        s.query(":TIM:SCAL?")
    assert "forced power-off" in str(ei.value) and "does not apply" not in str(ei.value)
    assert s.dead
    n = len(fake.log)
    with pytest.raises(InstrumentUnresponsive):
        s.query("*IDN?")
    assert len(fake.log) == n


def test_a_unit_that_answers_the_whole_follow_up_is_not_hung():
    fake, s = mk()
    _silent_then_dies_after(fake, 4)  # dies only after the four follow-up commands: they were all answered
    with pytest.raises(NotApplicableNow):
        s.query(":TIM:SCAL?")
    assert not s.dead


def test_an_unknown_query_with_minus_113_is_still_just_a_missed_reply():
    fake, s = mk()
    with pytest.raises(NoReply) as ei:
        s.query(":ACQ:AVER?")
    assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
    assert [e.code for e in ei.value.errors] == [-113]


# ------------------------------------------------------ N8: the server latch
@pytest.fixture
def tools(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=lambda s: None, liveness_timeout=0.01, health_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    monkeypatch.setattr(srv, "_transport_failures", 0)
    return fake


def run_tool(name, args=None):
    return asyncio.run(srv.mcp.call_tool(name, args or {}))


@pytest.mark.parametrize("name", ["sds_autoset", "sds_recall_default", "sds_reset"])
def test_a_busy_scope_does_not_latch_the_server(tools, name):
    tools.busy_for(2)
    try:
        run_tool(name, {"confirm": True})
    except ToolError as e:
        assert "still answering" in str(e)
    assert srv._unresponsive is None
    assert run_tool("sds_status")  # still in step


def test_memory_depth_change_on_a_busy_scope_does_not_latch(tools):
    orig = tools.respond
    tools.respond = lambda cmd: (tools.busy_for(2) if cmd.startswith(":ACQ:MDEP ") else None, orig(cmd))[1]
    try:
        run_tool("sds_set_acquisition", {"memory_depth": "20M"})
    except ToolError as e:
        assert "still answering" in str(e)
    assert srv._unresponsive is None
    assert run_tool("sds_identify") and run_tool("sds_status")


def test_persistent_transport_failures_latch_the_server(tools, monkeypatch):
    def boom(self):
        raise TransportError("USB write failed: pipe error")

    monkeypatch.setattr(Scope, "identify", boom)
    for _ in range(srv.TRANSPORT_FAILURES_TO_LATCH):
        assert srv._unresponsive is None
        with pytest.raises(ToolError, match="USB write failed"):
            run_tool("sds_identify")
    assert srv._unresponsive and "keep failing" in srv._unresponsive
    n = len(tools.log)
    with pytest.raises(ToolError, match="latched"):
        run_tool("sds_status")
    assert len(tools.log) == n


def test_one_transport_failure_does_not_latch_and_success_resets_the_count(tools, monkeypatch):
    orig = Scope.identify
    state = {"fail": True}

    def flaky(self):
        if state["fail"]:
            raise TransportError("USB read failed")
        return orig(self)

    monkeypatch.setattr(Scope, "identify", flaky)
    with pytest.raises(ToolError):
        run_tool("sds_identify")
    state["fail"] = False
    run_tool("sds_identify")
    assert srv._transport_failures == 0 and srv._unresponsive is None
    state["fail"] = True
    with pytest.raises(ToolError):
        run_tool("sds_identify")
    assert srv._unresponsive is None


def test_the_latch_is_cleared_while_the_lock_is_held(tools, monkeypatch):
    srv._unresponsive = "latched for the test"
    seen = {}
    orig = Scope.health

    def health(self):
        out = orig(self)
        seen["locked_when_health_ran"] = srv._lock.locked()
        return out

    monkeypatch.setattr(Scope, "health", health)
    run_tool("sds_health_check")
    assert seen["locked_when_health_ran"] and srv._unresponsive is None


def test_raw_query_refuses_timeouts_under_a_second(tools):
    for bad in (0.01, 0.5, 0.99):
        with pytest.raises(ToolError):
            run_tool("sds_raw_query", {"command": ":TIM:SCAL?", "timeout_s": bad})
    assert run_tool("sds_raw_query", {"command": ":TIM:SCAL?", "timeout_s": 1})


# --------------------------------------------- N9: paths and what they create
def test_a_too_long_path_is_a_scope_error_and_creates_nothing(tmp_path):
    data = tmp_path / "data"
    for bad in ("x" * 300 + ".csv", "d/" + "y" * 300 + "/z.csv"):
        with pytest.raises(ScopeError):
            resolve_output(bad, "s", "csv")
    resolve_output("a/b/c.csv", "s", "csv")
    assert not data.exists()  # resolving made no directory, not even the data directory


def test_a_refused_waveform_call_leaves_no_directories(tools, tmp_path):
    with pytest.raises(ToolError):
        run_tool("sds_waveform", {"path": "sub/dir/x.json", "points": 10})
    with pytest.raises(ToolError):
        run_tool("sds_waveform", {"path": "sub/dir/" + "z" * 300, "points": 10})
    assert not (tmp_path / "data" / "sub").exists()


# -------------------------------- N10: sweeps beyond the default arguments
WIDER = [
    ("sds_autoset", {"confirm": True}), ("sds_reset", {"confirm": True}), ("sds_recall_default", {"confirm": True}),
    ("sds_measure", {}), ("sds_measure", {"enable": True, "source": "C1", "items": ["RMS", "PER", "DUTY"]}),
    ("sds_measure", {"enable": True, "source": "C2", "items": ["FREQ"]}),
    ("sds_measure", {"enable": True, "leave_on": True}),
    ("sds_dvm", {"enable": True, "source": "C3", "mode": "ACRMs"}), ("sds_dvm", {"enable": False}),
    ("sds_dvm", {"source": "C4"}), ("sds_counter", {"enable": True, "source": "C2"}), ("sds_counter", {"mode": "FREQuency"}),
    ("sds_control", {"action": "stop"}), ("sds_control", {"action": "single"}), ("sds_control", {"action": "force"}),
    ("sds_trigger_status", {"wait_seconds": 0.2}), ("sds_trigger_status", {"wait_seconds": 0.2, "until": "triggered"}),
    ("sds_waveform", {"start": 100, "points": 200}), ("sds_waveform", {"stop_first": True, "points": 50, "format": "npy"}),
    ("sds_waveform", {"source": "C2", "points": 10}), ("sds_waveform", {"source": "C4", "width": "WORD", "points": 10}),
    ("sds_set_trigger", {"mode": "SINGle", "source": "C2", "slope": "FALLing", "holdoff": 1e-6}),
    ("sds_set_channel", {"channel": 3, "enabled": True, "coupling": "AC", "label": "X"}),
    ("sds_set_channel", {"channel": 4, "impedance": "1M"}), ("sds_set_acquisition", {"memory_depth": "200M"}),
    ("sds_set_acquisition", {"type": "AVERage", "sequence": True}), ("sds_set_timebase", {"zoom_enabled": True}),
    ("sds_raw_query", {"command": ":TIM:SCAL?", "timeout_s": 1}), ("sds_raw_write", {"command": ":TRIG:STOP"}),
]


@pytest.mark.parametrize("name,args", WIDER)
@pytest.mark.parametrize("state", ["default", "all_off", "other_trigger_type"])
def test_no_tool_with_any_arguments_wedges_the_fake(tools, name, args, state):
    if state == "all_off":
        for n in (1, 2, 3, 4):
            tools.state[f"CHANnel{n}:SWITch"] = False
    if state == "other_trigger_type":
        tools.state["TRIGger:TYPE"] = "PULSe"
    try:
        run_tool(name, args)
    except ToolError:
        pass  # a refusal is fine
    assert not tools.wedged, tools.wedge_cause
    assert tools.off_channel_reads == 0, "a channel that is off was read"
    assert srv._unresponsive is None


@pytest.mark.parametrize("suffix", ["1", "2", "3", "4"])
def test_raw_sweep_with_every_channel_suffix_never_wedges(tools, suffix):
    from siglent_sds2354xhd.safety import READ_ALLOW

    s = Scope(tools, sleep=lambda x: None, liveness_timeout=0.01, health_timeout=0.01)
    tools.state["TRIGger:TYPE"] = "PULSe"
    for n in (1, 2, 3, 4):
        tools.state[f"CHANnel{n}:SWITch"] = False
    import re
    for pattern, gate in READ_ALLOW:
        cmd = ":" + re.sub(r"<(\d)(?:-\d)?>", lambda m: suffix if "-" in m.group(0) else m.group(1), pattern) + "?" \
            if not pattern.startswith("*") else pattern + "?"
        try:
            s.raw_query(cmd)
        except (ScopeError, NoReply):
            pass
        assert not tools.wedged, f"{cmd}: {tools.wedge_cause}"
        if tools.errors:
            tools.errors.clear()


@pytest.mark.parametrize("zlp", [True, False])
def test_large_replies_over_64_byte_packets_with_and_without_zero_length_packets(zlp):
    """Measured: 64-byte reads, padding to 4 bytes, a zero-length packet after every full 64 KiB
    transfer (an exact multiple of 64), each such transfer starting with a 12-byte header read."""
    for n in (65536 - 12, 65536 - 12 - 3, 65536, 3 * 65524, 200_000, 1_000_000):
        payload = bytes(i % 251 for i in range(n))
        dev = FakeUsbDevice(lambda c, p=payload: p, packet=64, one_packet_reads=True, zlp=zlp)
        t = UsbtmcTransport(device=dev, timeout=0.05, max_transfer=65536)
        t._mps = 64
        assert t.query_bytes("X?") == payload, (n, zlp)
        assert t.query_bytes("X?") == payload, (n, zlp, "second")  # a stray ZLP is skipped
        t.close()


# ------------------------- R5-1: the tail of an abandoned transfer is skipped, whatever its length
@pytest.mark.parametrize("tail_len", [1, 11, 12, 63, 64, 65, 576, 5000, 65536, 65548, 70000, 140000])
def test_a_leftover_tail_of_any_length_costs_no_failed_session(tail_len):
    """A killed waveform read leaves up to the rest of a 64 KiB transfer in the bulk-IN pipe. The
    measured device model (64-byte one-packet reads, ZLP) must get through it in ONE session."""
    fake = FakeScope()
    dev = FakeUsbDevice(fake.respond)
    tail = bytes((i * 31 + 7) % 251 + 3 for i in range(tail_len))  # waveform-like, never 0x02 0x00
    dev.queue.append({"data": bytearray(tail), "zlp_pending": False})
    t = UsbtmcTransport(device=dev, lock_timeout=0.5, timeout=0.05)
    s = Scope(t, liveness_timeout=0.05, health_timeout=0.05, sleep=lambda x: None)
    s.quiet_timeout = 0.01
    try:
        s.sync()
        assert s.verify_identity().model == "SDS2354X HD"
        assert s.query("*IDN?")
    finally:
        t.close()


def test_a_tail_longer_than_any_transfer_still_fails_cleanly_and_the_next_session_recovers():
    fake = FakeScope()
    dev = FakeUsbDevice(fake.respond)
    dev.queue.append({"data": bytearray(bytes(range(3, 250)) * 3000), "zlp_pending": False})  # ~740 kB
    fails = 0
    for _ in range(6):
        t = UsbtmcTransport(device=dev, lock_timeout=0.5, timeout=0.05)
        s = Scope(t, liveness_timeout=0.05, health_timeout=0.05, sleep=lambda x: None)
        s.quiet_timeout = 0.01
        try:
            s.sync()
            break
        except Exception:
            fails += 1
        finally:
            t.close()
    assert fails <= 3

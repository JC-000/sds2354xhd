"""Round 49 (review of the LAN socket transport): a reply that comes late is KEPT by TCP, the self-calibration gate runs before the
first `*IDN?`, silence on the first LAN exchange latches in the MCP server, a trickling reply is bounded, the second LF of a block is
armed only for `:WAV:DATA?`, and the USB path is byte-for-byte what it was at the base commit."""

import asyncio
import json
import socket
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
import usb_scenarios
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import InstrumentUnresponsive, LanSilent, NoReply, NotApplicableNow, ScopeError, TransportError
from siglent_sds2354xhd.scope import Scope, connect
from siglent_sds2354xhd.transport import SocketTransport, UsbtmcTransport
from test_lan_transport import FakeLanServer, assert_lock_free, big_png, make_scope, sock_transport


@pytest.fixture
def lan():
    server = FakeLanServer(FakeScope(points=2000))
    yield server
    server.close()


@pytest.fixture
def opened():
    items = []
    yield items
    for t in items:
        t.close()


def session(lan, opened, **scope_kw):
    s = make_scope(sock_transport(lan, opened), lan.fake)
    for k, v in scope_kw.items():
        setattr(s, k, v)
    s.sync()
    s.verify_identity()
    return s


def count(lan, text, since=0):
    return lan.received[since:].count(text)


# ------------------------------------------------------------------------------------------------------------ R49-1
def test_a_slow_unit_health_check_sends_the_sentinel_once_and_the_next_query_has_its_own_reply(lan, opened):
    """The reviewer's first reproduction: the first `*ESE?` of the health sentinel is answered 0.45 s late, the liveness timeout is 0.3 s."""
    s = session(lan, opened)
    n = len(lan.received)
    lan.delay["*ESE?"] = 0.45
    out = s.health()
    assert out["alive"] is True and out["model"] == "SDS2354X HD"
    assert count(lan, "*ESE?", n) == 1  # sent ONCE, waited for in full: no second reply queued behind the first
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6  # its own reply, not an `*IDN?` or an `*ESE?` one
    assert s.query("*OPC?") == "1"
    assert not s.transport.stream_suspect


def test_a_late_reply_after_an_unknown_style_silence_does_not_answer_the_next_query(lan, opened):
    """The reviewer's second reproduction, with a KNOWN query answered too late."""
    s = session(lan, opened)
    lan.delay[":TIMebase:SCALe?"] = 0.45
    with pytest.raises(NoReply):
        s.query(":TIMebase:SCALe?", timeout=0.2)
    assert s.dead is None and not s.transport.stream_suspect  # the follow-up's token read the late reply and discarded it
    lan.fake.write(":TIMebase:SCALe 3.0E-06")
    lan.fake.replies.clear()
    assert float(s.query(":TIMebase:SCALe?")) == 3e-6
    assert s.query("*OPC?") == "1"


def test_a_missed_reply_sets_the_flag_and_the_follow_up_clears_it(lan, opened):
    s = session(lan, opened)
    t = s.transport
    assert not t.stream_suspect
    t.write(":TIMebase:SCALe?")
    lan.delay[":TIMebase:SCALe?"] = 0.4
    with pytest.raises(NoReply):
        t.read_message(0.1)
    assert t.stream_suspect  # directly on the transport: a reply was owed and did not come in time
    time.sleep(0.5)
    assert t.stream_suspect  # still: the late reply is now in the stream
    n = len(lan.received)
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6  # Scope re-aligns first, THEN asks
    assert lan.received[n][:5] == "*ESE " and lan.received[n + 1] == "*ESE?"
    # two different tokens, each with its own `*ESE?` (R50-1), the original put back, then the query itself
    assert lan.received[n + 2][:5] == "*ESE " and lan.received[n + 3] == "*ESE?" and lan.received[n + 2] != lan.received[n]
    assert lan.received[n + 4] == f"*ESE {lan.fake.ese}"  # the original is put back before the query goes out
    assert lan.received[n + 5] == ":TIMebase:SCALe?"
    assert not t.stream_suspect


def test_a_plain_query_is_never_answered_from_a_suspect_stream(lan, opened):
    s = session(lan, opened)
    t = s.transport
    lan.inject(b"STRAY-REPLY\n")  # bytes that no query asked for
    time.sleep(0.2)
    assert t.stream_suspect
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6
    lan.inject(b"STRAY-REPLY\n")
    time.sleep(0.2)
    n = len(lan.received)
    s.write(":TIMebase:SCALe 4.0E-06")  # a write re-aligns too: its error-queue confirmation must not read the stray
    assert lan.received[n][:5] == "*ESE "
    assert not s.errors()


@pytest.mark.parametrize("point", ["before_the_token", "between_liveness_and_queue", "after_the_queue_before_the_final_check"])
def test_a_late_reply_at_each_point_of_the_follow_up(lan, opened, point):
    """`:HISTory:TIME?` with history off is silent with -200 (the unit alive): the follow-up is the liveness token, the error queue to
    its end, then one `*IDN?`. A stray reply is dropped at each of those points; the result is `NotApplicableNow` and the next query is in step."""
    s = session(lan, opened)
    stray = b"9.99E+01\n"
    if point == "before_the_token":
        lan.stray_after[":HISTory:TIME?"] = [stray]
        lan.delay[":HISTory:TIME?"] = 0.35  # the miss (0.2 s) is declared first, the stray comes while the follow-up waits
    elif point == "between_liveness_and_queue":
        lan.stray_after["*ESE?"] = [stray]
    else:
        lan.stray_after[":SYST:ERR?"] = [None, stray]  # after the second read: the queue's `0,"No error"`
    with pytest.raises(NotApplicableNow):
        s.query(":HISTory:TIME?", timeout=0.2)
    assert s.dead is None
    assert s.query("*OPC?") == "1"
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6


def test_a_stray_after_the_follow_up_has_ended_is_dropped_before_the_next_query(lan, opened):
    s = session(lan, opened)
    lan.stray_after[":SYST:ERR?"] = [None, None, b"9.99E+01\n"]  # unknown query: ERR? reads -113, then 0; the stray follows the last
    with pytest.raises(NoReply):
        s.query(":NOSUCH:THING?")
    time.sleep(0.2)
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6


def test_a_late_binary_reply_followed_by_a_text_query(lan, opened):
    """A screenshot that arrives after its timeout (0.6 s against 0.3 s) is walked chunk by chunk and discarded by the follow-up."""
    lan.fake.png = big_png()
    s = session(lan, opened)
    lan.delay[":PRIN? PNG"] = 0.6
    with pytest.raises(NoReply):
        s.screenshot(timeout=0.3)
    assert not s.transport.stream_suspect and s.dead is None
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6
    assert s.query("*OPC?") == "1"
    assert s.screenshot(timeout=2) == lan.fake.png  # and a screenshot after it is whole


def test_a_late_reply_after_a_set_then_query_pair(lan, opened):
    """A set, whose error-queue confirmation comes late, then a query: the query is answered with its own reply."""
    s = session(lan, opened)
    lan.delay[":SYST:ERR?"] = 0.7  # longer than the queue read's own timeout (0.5 s): a late reply, not a race with it
    with pytest.raises(ScopeError, match="did not answer the error-queue check"):
        s.write(":TIMebase:SCALe 2.0E-06", timeout=0.3)
    assert float(s.query(":TIMebase:SCALe?")) == 2e-6
    assert s.query("*OPC?") == "1"


def test_without_an_ese_route_a_suspect_stream_ends_the_session_with_a_clear_error(lan, opened):
    s = make_scope(sock_transport(lan, opened), lan.fake)
    s.sync_mode = "idn"
    s.sync()
    s.verify_identity()
    lan.delay[":TIMebase:SCALe?"] = 0.4
    with pytest.raises(NoReply):
        s.query(":TIMebase:SCALe?", timeout=0.2)
    with pytest.raises(TransportError, match="cannot show that its reply stream is in step"):
        s.query("*OPC?")
    assert s.transport._sock is None  # closed: nothing more can be asked of it
    with pytest.raises(TransportError, match="closed"):
        s.query("*OPC?")


def test_an_interrupted_read_leaves_the_stream_suspect(lan, opened, monkeypatch):
    s = session(lan, opened)
    t = s.transport

    def interrupted(timeout):
        raise KeyboardInterrupt()

    t.write(":TIMebase:SCALe?")
    monkeypatch.setattr(t, "_more", interrupted)
    with pytest.raises(KeyboardInterrupt):
        t.read_message(0.2)
    monkeypatch.undo()
    assert t.stream_suspect


def test_a_flush_that_finds_nothing_is_not_a_missed_reply(lan, opened):
    s = session(lan, opened)
    assert s._flush_quiet() == 0  # a read nobody asked a query for: expected silence, not suspect
    assert not s.transport.stream_suspect


def test_the_second_sync_of_a_suspect_session_does_not_take_a_stray_for_the_ese_original(lan, opened):
    s = session(lan, opened)
    original = s._ese_original
    lan.inject(b"1\n")  # a late `*OPC?`-looking reply: read as the `*ESE?` original it would be written back
    time.sleep(0.2)
    s.sync()
    assert s.query("*ESE?") == str(original)
    assert lan.fake.ese == original


def test_a_health_check_after_a_stray_is_answered_by_its_own_identity(lan, opened):
    s = session(lan, opened)
    lan.inject(b"Siglent Technologies,SDS2354X HD,FAKE0000000001,2.5.0.1.2.3.4\n")  # a late `*IDN?` reply
    time.sleep(0.2)
    assert s.health()["alive"] is True
    assert float(s.query(":TIMebase:SCALe?")) == 1e-6


# ------------------------------------------------------------------------------------------------------------ R49-2
def test_the_self_calibration_gate_runs_under_the_lock_before_anything_is_sent_over_lan(lan, monkeypatch):
    calls = []

    def gate():
        calls.append(1)
        if len(calls) == 2:  # another process started a calibration while this one waited for the lock
            raise ScopeError("a self-calibration is recorded")

    monkeypatch.setattr(scope_mod._selfcal, "gate", gate)
    with pytest.raises(ScopeError, match="a self-calibration is recorded"):
        with connect(host="127.0.0.1", port=lan.port, timeout=0.5):
            pass
    time.sleep(0.2)
    assert lan.sessions == []  # no socket was opened, nothing (not even an `*IDN?`) was sent
    assert_lock_free()


def test_the_hook_is_not_used_for_the_close_out_and_not_for_usb(monkeypatch):
    seen = []

    def spy(serial=None, lock_timeout=10.0, timeout=5.0, **kw):
        seen.append(kw)
        return FakeScope()

    monkeypatch.setattr(scope_mod, "open_transport", spy)
    with connect(timeout=0.05, mode="usb"):
        pass
    assert seen == [{"mode": "usb"}]  # USB only: no LAN keyword and no hook


# ------------------------------------------------------------------------------------------------------------ R49-3
def test_silence_on_the_first_lan_exchange_latches_in_the_mcp_server_until_a_health_check_passes(lan, monkeypatch):
    holder = socket.create_connection(("127.0.0.1", lan.port))  # another client holds the scope's port
    monkeypatch.setenv("SDS2354XHD_HOST", "127.0.0.1")
    monkeypatch.setenv("SDS2354XHD_PORT", str(lan.port))
    monkeypatch.setattr(srv, "_unresponsive", None)
    monkeypatch.setattr(srv, "connect", lambda **kw: scope_mod.connect(timeout=0.3, **kw))
    try:
        time.sleep(0.2)
        with pytest.raises(ToolError, match="another network client may hold"):
            asyncio.run(srv.mcp.call_tool("sds_identify", {}))
        assert srv._unresponsive and "sds_health_check" in srv._unresponsive
        for _ in range(2):
            with pytest.raises(ToolError, match="latched"):
                asyncio.run(srv.mcp.call_tool("sds_identify", {}))  # nothing is sent: no second `*IDN?` to the port
    finally:
        holder.close()
    time.sleep(0.3)
    assert lan.sessions.count(["*IDN?"]) == 1  # the one queued by the first attempt, served when the holder went away
    out = asyncio.run(srv.mcp.call_tool("sds_health_check", {}))  # the deliberate way to look again
    assert srv._unresponsive is None
    assert out is not None
    asyncio.run(srv.mcp.call_tool("sds_identify", {}))


def test_the_dedicated_error_is_not_a_noreply(lan):
    holder = socket.create_connection(("127.0.0.1", lan.port))
    try:
        time.sleep(0.2)
        with pytest.raises(LanSilent) as e:
            SocketTransport("127.0.0.1", lan.port, timeout=0.3, lock_timeout=0.3)
        assert not isinstance(e.value, NoReply) and isinstance(e.value, TransportError)
    finally:
        holder.close()


# ------------------------------------------------------------------------------------------------------------ R49-4
def test_a_trickling_text_reply_is_bounded_by_a_total_deadline(lan, opened):
    lan.override["X?"] = b"a" * 60  # no line feed, ever
    t = sock_transport(lan, opened)
    lan.segment, lan.gap = 1, 0.08
    t0 = time.monotonic()
    with pytest.raises(TransportError, match="did not end within|stopped half way"):
        t.query("X?", 0.3)
    assert time.monotonic() - t0 < 1.5  # one byte every 0.08 s would have kept a per-gap timeout alive for 4.8 s
    assert t._sock is None


def test_an_endless_text_reply_is_cut_at_the_line_limit(lan, opened):
    lan.override["X?"] = b"a" * (SocketTransport.MAX_LINE + 10)
    lan.segment = 70000
    t = sock_transport(lan, opened)
    with pytest.raises(TransportError, match="longer than"):
        t.query("X?", 2)
    assert t._sock is None


# ------------------------------------------------------------------------------------------------------------ R49-5
def test_an_empty_reply_after_a_one_lf_block_is_a_reply_not_a_second_lf(lan, opened):
    lan.override["B?"] = b"#15hello\n"  # `:WAV:PRE?` shape: one LF
    lan.override["E?"] = b"\n"  # an empty reply
    lan.override["C?"] = b"1.5\n"
    t = sock_transport(lan, opened)
    assert t.query_block("B?") == b"hello"
    assert t.query_bytes("E?", 0.5) == b"\n"
    assert t.query("C?") == "1.5"


def test_the_second_lf_is_still_skipped_after_wav_data_in_every_spelling(lan, opened):
    t = sock_transport(lan, opened)
    for query in (":WAV:DATA?", ":WAVeform:DATA?", ":waveform:data?"):
        lan.override[query] = b"#13abc\n\n"
        lan.override["C?"] = b"1.5\n"
        lan.segment, lan.gap = 1, 0.002  # the second LF arrives apart from the block
        assert t.query_block(query) == b"abc"
        assert t.query("C?") == "1.5"


# ------------------------------------------------------------------------------------------------------------ USB unchanged
def test_the_usb_wire_traces_are_those_of_the_base_commit():
    expected = json.loads((Path(__file__).parent / "fixtures" / "usb_traces_1a0b5f4.json").read_text())
    assert usb_scenarios.run_all() == expected


def test_a_usb_transport_never_looks_suspect_and_never_keeps_late_replies():
    from fake_usb import FakeUsbDevice

    t = UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.2)
    try:
        assert t.keeps_late_replies is False and t.stream_suspect is False
        with pytest.raises(NoReply):
            t.query("X?", 0.01)
        assert t.stream_suspect is False
    finally:
        t.close()

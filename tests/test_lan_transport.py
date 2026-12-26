"""The LAN socket transport (`SocketTransport`) against a fake TCP server on 127.0.0.1 (an ephemeral port) that wraps the fake scope
and models what the 2026-12-10 probe observed (docs/protocol-notes.md, "LAN socket"): LF framing, no banner, silent unknown queries
(-113 in the queue), sets without a reply, a raw PNG plus one LF delivered in segments, `#<n>` blocks, and ONE client served at a
time (a second connection is accepted by the kernel but gets nothing until the first closes). Nothing here needs a real network."""

import asyncio
import json
import re
import signal
import socket
import threading
import time
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
import siglent_sds2354xhd.transport as transport_mod
from fake_scope import FAKE_IDN, FakeScope, make_png
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd import cli, signals
from siglent_sds2354xhd.blocks import PNG_MAGIC
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NoReply, NotAllowed, ScopeError, TransportError
from siglent_sds2354xhd.scope import Scope, connect
from siglent_sds2354xhd.transport import SocketTransport, UsbtmcTransport, open_transport


class FakeLanServer:
    """One thread, one client at a time. `override[text]` answers a command with exactly those bytes (or nothing for None);
    `mute` answers nothing at all; `segment` is the size of the pieces a reply is sent in; `wire(data)` may rewrite a reply on the
    way out (a truncated or damaged PNG); `stall_after=n` sends the first n bytes of the next reply and then nothing more."""

    def __init__(self, fake: FakeScope | None = None, segment: int = 1448):
        self.fake = fake or FakeScope()
        self.segment = segment
        self.override: dict[str, bytes | None] = {}
        self.mute = False
        self.wire = None
        self.stall_after: int | None = None
        self.merge = False  # the replies to the commands of one receive go out as ONE write (the result and its sentinel in one segment)
        # `delay[text]`: the next answer to that command is held back this many seconds (the unit is busy; it answers in order, so
        # everything behind it waits too). `stray_after[text]`: a list consumed one item per matching command, each sent right after
        # that command was handled (None: nothing): a reply nobody asked for, at an exact point of a conversation. `inject(data)`: at once.
        self.delay: dict[str, float] = {}
        self.stray_after: dict[str, list[bytes | None]] = {}
        self.byt_same_rejected = True  # observed 2026-12-10, see `BYT_WRITE`
        self.byt_change = "taken"  # test fixture, never observed: "taken", "ignored" or "rejected"
        self.gap = 0.0005  # seconds between the pieces of a reply
        self._inject: list[bytes] = []
        self.sessions: list[list[str]] = []
        self.transcript: list[tuple[str, bytes | None]] = []
        self._stop = threading.Event()
        self._listen = socket.socket()
        self._listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listen.bind(("127.0.0.1", 0))
        self._listen.listen(8)
        self.port = self._listen.getsockname()[1]
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @property
    def received(self) -> list[str]:
        return [c for s in self.sessions for c in s]

    def _run(self) -> None:
        self._listen.settimeout(0.05)
        while not self._stop.is_set():
            try:
                conn, _ = self._listen.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self._serve(conn)  # serial on purpose: the next connection waits in the kernel, accepted and silent

    def _serve(self, conn: socket.socket) -> None:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(0.05)
        mine: list[str] = []
        self.sessions.append(mine)
        buf = bytearray()
        stalled = False
        try:
            while not self._stop.is_set():
                while self._inject:
                    try:
                        conn.sendall(self._inject.pop(0))
                    except OSError:
                        return
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                merged = bytearray()  # `merge`: the replies of every command in this one receive, sent as ONE write
                while b"\n" in buf:
                    i = buf.index(b"\n")
                    text = bytes(buf[:i]).decode("ascii").rstrip("\r")
                    del buf[:i + 1]
                    mine.append(text)
                    reply = self._answer(text)
                    self.transcript.append((text, reply))  # (command, reply): what each `:TRIG:STAT?` actually answered
                    wait =self.delay.pop(text, 0.0)
                    if wait:
                        time.sleep(wait)
                    if reply and self.merge:
                        merged += reply
                    elif reply and not stalled:
                        stalled = self._send(conn, reply)
                    later = self.stray_after.get(text)
                    if later:
                        stray = later.pop(0)
                        if stray:
                            self._send(conn, stray)
                if merged and not stalled:
                    stalled = self._send(conn, bytes(merged))
        finally:
            try:
                conn.close()
            except OSError:
                pass

    # OBSERVED 2026-12-10 and 2026-12-11 (live LAN runs, one unit): `:WAV:BYT LSB` drew -200 over the socket while `:WAV:BYT?` read LSB, at
    # 68 of 70 trials at pauses of 0 to 500 ms (70 of 70 before a burst) and 5 of 5 as the first command of a connection on 12-11 (the 5 restores accepted after a pause on 12-10 did not
    # reproduce; docs/protocol-notes.md); accepted over USB (4 of 4 on 12-10, 20 of 20 on 12-11). The value stayed LSB.
    # `byt_same_rejected` models that (True by default), with no pause involved. `:WAV:BYT MSB` drew -200 over LAN too (5 of 5 on 12-11, read-back LSB), so
    # an ACCEPTED write of a DIFFERENT value over LAN was NEVER OBSERVED: `byt_change` is a labelled TEST FIXTURE, "taken" (the value changes,
    # no error), "ignored" (unchanged, no error) or "rejected" (unchanged, -200; the variant the 12-11 MSB sends match).
    BYT_WRITE = re.compile(r"^:WAV(?:eform)?:BYT(?:eorder)?\s+(LSB|MSB)$", re.IGNORECASE)

    def _byte_order_write(self, text: str) -> bool:
        """True if `text` was a byte order write and has been handled here."""
        m = self.BYT_WRITE.match(text)
        if not m:
            return False
        want, now = m.group(1).upper(), self.fake.state["WAVeform:BYTeorder"]
        if want == now:
            if self.byt_same_rejected:
                self.fake.push_error(-200, "Execution error")
                return True
            return False
        if self.byt_change == "taken":
            return False
        if self.byt_change == "rejected":
            self.fake.push_error(-200, "Execution error")
        return True

    def _answer(self, text: str) -> bytes | None:
        if self.mute:
            return None
        if text in self.override:
            return self.override[text]
        if self._byte_order_write(text):
            return None
        self.fake.write(text)
        out = b"".join(self.fake.replies)
        self.fake.replies.clear()
        return out or None

    def _send(self, conn: socket.socket, data: bytes) -> bool:
        if self.wire is not None and data.startswith(PNG_MAGIC):
            data = self.wire(data)
        if self.stall_after is not None:
            data, self.stall_after, stall = data[:self.stall_after], None, True
        else:
            stall = False
        try:
            for i in range(0, len(data), self.segment):
                conn.sendall(data[i:i + self.segment])
                time.sleep(self.gap)  # separate TCP segments
        except OSError:
            return True  # the client has gone (it closed its socket on an error): nothing more to say
        return stall

    def inject(self, data: bytes) -> None:
        self._inject.append(data)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._listen.close()


@pytest.fixture
def lan():
    server = FakeLanServer(FakeScope(points=2000))
    yield server
    server.close()


@pytest.fixture
def opened():
    """Transports to close at the end of the test (the lock is a file in the test's temp directory)."""
    items = []
    yield items
    for t in items:
        t.close()


def sock_transport(lan, opened, **kw) -> SocketTransport:
    kw.setdefault("timeout", 0.5)
    kw.setdefault("lock_timeout", 0.3)
    t = SocketTransport("127.0.0.1", lan.port, **kw)
    opened.append(t)
    return t


def assert_lock_free() -> None:
    lock = transport_mod._FileLock(0.2)
    lock.acquire()  # raises TransportError if somebody still holds it
    lock.release()


def make_scope(t, fake) -> Scope:
    return Scope(t, sleep=lambda x: None, wallclock=fake.now, liveness_timeout=0.3, health_timeout=0.3, timeout=0.5,
                 quiet_timeout=0.02)


@pytest.fixture
def scope(lan, opened):
    s = make_scope(sock_transport(lan, opened), lan.fake)
    s.sync()
    s.verify_identity()
    return s


# -------------------------------------------------------------------------------------------------- the session
def test_connect_over_lan_identifies_first_then_syncs_like_usb(lan):
    with connect(host="127.0.0.1", port=lan.port, timeout=0.5) as s:
        assert s.transport.name == "lan" and s.transport.lan is True and s.transport.holds_lock
        assert s.sync_method == "ese"
        ident = s.identify()
        assert ident.model == "SDS2354X HD"
        t = s.transport
    assert not t.holds_lock
    first = lan.sessions[0]
    assert first[0] == "*IDN?"  # nothing is sent before the identity check
    assert first[1] == "*ESE?"  # then the session sync, the same one USB runs
    assert all(not c.endswith(("\r", "\n")) for c in first)


def test_a_query_a_set_an_unknown_query_and_the_error_queue(scope, lan):
    assert float(scope.query(":TIMebase:SCALe?")) == 1e-6
    n = len(lan.received)
    scope.write(":TIMebase:SCALe 2.0E-06")
    assert float(scope.query(":TIMebase:SCALe?")) == 2e-6
    assert lan.received[n:n + 2] == [":TIMebase:SCALe 2.0E-06", ":SYST:ERR?"]  # a set: no reply of its own, then the queue read
    with pytest.raises(NoReply) as e:
        scope.query(":NOSUCH:THING?")
    assert not isinstance(e.value, InstrumentUnresponsive) and scope.dead is None
    assert [x.code for x in e.value.errors] == [-113]
    assert scope.query("*OPC?") == "1"  # still in step after the missed reply
    lan.fake.push_error(-222, "Data out of range")
    assert [x.code for x in scope.errors()] == [-222]
    assert scope.errors() == []


def test_a_gated_refusal_sends_nothing(scope, lan):
    n = len(lan.received)
    with pytest.raises(NotAllowed):
        scope.query(":CURSor:MITem?")
    with pytest.raises(NotAllowed):
        scope.raw_write(":SYSTem:COMMunicate:LAN:TYPE DHCP")  # network setters are refused on every path
    with pytest.raises(NotAllowed):
        scope.raw_write(":SYSTem:COMMunicate:LAN:IPADdress 192.0.2.7")
    assert lan.received[n:] == []


@pytest.mark.parametrize("text", [":DEC:BUS1:RES?", ":DECode:BUS2:RESult?", "decode:bus1:res?", ":DECO:BUS1:RESU?", " :DEC : BUS1 : RES ?"])
def test_the_decode_result_query_is_refused_over_lan_because_its_end_cannot_be_found(scope, lan, text):
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.transport.write(text)  # the transport refuses it: a reply with LF inside and no length header
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.query(":DEC:BUS1:RES?")
    assert lan.received[n:] == [] and not scope.out_of_step
    assert scope.query("*OPC?") == "1"  # a refusal leaves the session usable


def test_length_prefixed_blocks_and_a_waveform_fetch_stay_in_step(scope, lan):
    wf = scope.fetch_waveform("C1", points=500)
    assert wf.count == 500
    assert scope.query("*OPC?") == "1"  # the second LF of `:WAV:DATA?` did not turn into a reply of its own
    lan.fake.advance(10)  # virtual time: the settle check after the run/stop of the first fetch is over
    wf = scope.fetch_waveform("C1", width="WORD", points=300, stop_first=True)
    assert wf.count == 300 and scope.trigger_status() == "Stop"
    assert scope.query("*OPC?") == "1"


@pytest.mark.parametrize("segment", [1, 3, 7, 1448])
def test_block_framing_is_by_the_declared_length_whatever_the_segments(lan, opened, segment):
    lan.segment = segment
    body = b"ab\n\nc#9\n"  # sample bytes may equal LF and '#'
    A = ":WAV:DATA?"
    lan.override[A] = b"#1" + str(len(body)).encode() + body + b"\n\n"  # `:WAV:DATA?` shape: two LF
    lan.override["B?"] = b"#9000000008" + body + b"\n"  # `:WAV:PRE?` shape: one LF
    lan.override["C?"] = b"1.5\n"
    t = sock_transport(lan, opened)
    assert t.query_block(A) == body
    assert t.query("C?") == "1.5"
    assert t.query_block("B?") == body
    assert t.query("C?") == "1.5"
    assert t.query_block(A) == body
    assert t.query_block("B?") == body
    assert t.query("C?") == "1.5"


def test_a_block_with_no_lf_after_its_length_is_an_error_and_closes_the_socket(lan, opened):
    lan.override["A?"] = b"#13Xabc!!"
    t = sock_transport(lan, opened)
    with pytest.raises(TransportError, match="unexpected LAN reply"):
        t.query_bytes("A?")
    with pytest.raises(TransportError, match="closed"):
        t.write("*IDN?")


# ----------------------------------------------------------------------------------------------------- screenshot
def big_png(size: int = 26000) -> bytes:
    """A valid PNG of about `size` bytes (incompressible pixels), like the real screenshot's 26093."""
    import os
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + os.urandom(size // 100) for _ in range(100))
    return (PNG_MAGIC + chunk(b"IHDR", struct.pack(">IIBBBBB", size // 100, 100, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 0)) + chunk(b"IEND", b""))


def test_screenshot_in_many_segments(lan, opened):
    lan.fake.png = big_png()
    assert len(lan.fake.png) > 20000
    lan.segment = 1448
    s = make_scope(sock_transport(lan, opened), lan.fake)
    s.sync()
    assert s.screenshot(timeout=2) == lan.fake.png
    assert s.query("*OPC?") == "1"  # the LF after IEND was consumed, nothing is left over
    lan.segment = 5
    assert s.screenshot(timeout=5) == lan.fake.png


def test_screenshot_with_a_truncated_png_is_an_error_not_a_short_image(lan, opened):
    lan.wire = lambda data: data[:len(data) // 2]
    s = make_scope(sock_transport(lan, opened), lan.fake)
    s.sync()
    t0 = time.monotonic()
    with pytest.raises(TransportError, match="half way"):
        s.screenshot(timeout=0.3)
    assert time.monotonic() - t0 < 3
    assert s.transport._sock is None  # a mid-reply timeout closes the socket
    with pytest.raises(ScopeError):  # and the Scope is out of step: nothing more is sent
        s.query("*IDN?")


@pytest.mark.parametrize("damage", ["crc", "chunk_length", "missing_lf", "signature"])
def test_screenshot_with_a_malformed_png_is_an_error(lan, opened, damage):
    def wire(data: bytes) -> bytes:
        b = bytearray(data)
        if damage == "crc":
            b[len(b) // 2] ^= 0xFF  # a byte inside the IDAT chunk
        elif damage == "chunk_length":
            b[8:12] = b"\xff\xff\xff\xff"  # the IHDR chunk claims 4 GB
        elif damage == "missing_lf":
            b[-1] = ord("X")
        else:
            b[1] = ord("X")
        return bytes(b)

    lan.wire = wire
    s = make_scope(sock_transport(lan, opened), lan.fake)
    s.sync()
    with pytest.raises(TransportError, match="unexpected LAN reply"):
        s.screenshot(timeout=0.5)
    assert s.transport._sock is None


def test_a_png_is_found_by_its_chunks_even_in_tiny_segments(lan, opened):
    """The end is the IEND chunk plus its LF, in whatever pieces the bytes arrive."""
    png = lan.fake.png
    lan.override[":PRIN? PNG"] = png + b"\n"
    lan.segment = 7
    t = sock_transport(lan, opened)
    assert t.query_bytes(":PRIN? PNG", 2) == png + b"\n"
    assert t.query("*OPC?") == "1"


# ---------------------------------------------------------------------------------------------------------- identity
def test_a_wrong_model_is_refused_and_the_lock_is_released(opened):
    server = FakeLanServer(FakeScope(idn="Siglent Technologies,SDS1104X-E,FAKE0000000001,1.0"))
    try:
        with pytest.raises(TransportError, match="does not identify as a Siglent SDS2354X HD"):
            SocketTransport("127.0.0.1", server.port, timeout=0.5, lock_timeout=0.3)
        assert_lock_free()
        assert server.sessions[0] == ["*IDN?"]  # nothing else was sent
    finally:
        server.close()


def test_a_foreign_identity_is_refused(opened):
    server = FakeLanServer(FakeScope(idn="Tektronix,TDS2024,0,1"))
    try:
        with pytest.raises(TransportError, match="does not identify"):
            SocketTransport("127.0.0.1", server.port, timeout=0.5, lock_timeout=0.3)
    finally:
        server.close()


def test_a_wrong_serial_is_refused_without_printing_either_serial(lan):
    with pytest.raises(TransportError, match="does not match the configured serial") as e:
        SocketTransport("127.0.0.1", lan.port, serial="OTHER000000002", timeout=0.5, lock_timeout=0.3)
    assert "OTHER000000002" not in str(e.value) and "FAKE0000000001" not in str(e.value)
    assert lan.sessions[0] == ["*IDN?"]


def test_the_configured_serial_is_taken_from_the_environment_and_the_right_one_passes(lan, monkeypatch, opened):
    monkeypatch.setenv("SDS2354XHD_SERIAL", "OTHER000000002")
    with pytest.raises(TransportError, match="does not match"):
        open_transport(host="127.0.0.1", port=lan.port, timeout=0.5, lock_timeout=0.3)
    monkeypatch.setenv("SDS2354XHD_SERIAL", "FAKE0000000001")
    opened.append(open_transport(host="127.0.0.1", port=lan.port, timeout=0.5, lock_timeout=0.3))
    assert opened[0].lan


def test_bad_host_and_port_are_refused_before_the_lock_or_a_socket(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a socket was opened")

    monkeypatch.setattr(transport_mod.socket, "create_connection", boom)
    for host in ("", "  ", "a b", "a\nb"):
        with pytest.raises(TransportError, match="host"):
            SocketTransport(host)
    for port in (0, 70000, "5025", True):
        with pytest.raises(TransportError, match="port"):
            SocketTransport("127.0.0.1", port)


def test_connection_refused_is_a_transport_error_and_frees_the_lock():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # nothing listens here now
    with pytest.raises(TransportError, match="cannot connect"):
        SocketTransport("127.0.0.1", port, timeout=0.5, lock_timeout=0.3)
    assert_lock_free()


# ----------------------------------------------------------------------------------------------- silence and timeouts
def test_silence_on_the_first_exchange_says_another_client_may_hold_the_port(lan):
    holder = socket.create_connection(("127.0.0.1", lan.port))  # another client: served, so the next one is accepted but silent
    try:
        time.sleep(0.2)
        t0 = time.monotonic()
        with pytest.raises(TransportError, match="another network client may hold the scope's SCPI port") as e:
            SocketTransport("127.0.0.1", lan.port, timeout=0.3, lock_timeout=0.3)
        assert not isinstance(e.value, NoReply)  # not the hang latch's business: nothing was retried, nothing was latched
        assert "nothing was retried" in str(e.value)
        assert 4.9 < time.monotonic() - t0 < 8  # the first exchange waits at least FIRST_EXCHANGE_S, not the 0.3 s query timeout
        assert_lock_free()  # the socket is closed and the lock released
    finally:
        holder.close()


def test_silence_after_a_session_has_answered_is_the_hang_rule_unchanged(scope, lan):
    lan.mute = True
    n = len(lan.received)
    with pytest.raises(InstrumentUnresponsive):
        scope.query(":TIMebase:SCALe?")
    assert scope.dead
    sent = lan.received[n:]
    assert sent[0] == ":TIMebase:SCALe?"
    after = len(lan.received)
    with pytest.raises(InstrumentUnresponsive):
        scope.query(":TIMebase:SCALe?")  # latched: nothing more is sent
    assert len(lan.received) == after


def test_a_timeout_in_the_middle_of_a_text_reply_closes_the_socket(lan, opened):
    lan.override["X?"] = b"1.5E"
    t = sock_transport(lan, opened)
    with pytest.raises(TransportError, match="half way"):
        t.query("X?", 0.3)
    assert t._sock is None
    with pytest.raises(TransportError, match="closed"):
        t.query("*IDN?")
    with pytest.raises(TransportError, match="closed"):
        t.write("*IDN?")


def test_a_reply_that_stalls_after_its_first_bytes_closes_the_socket(lan, opened):
    s = make_scope(sock_transport(lan, opened), lan.fake)
    s.sync()
    lan.stall_after = 20  # the next reply (the screenshot) stops after 20 bytes
    with pytest.raises(TransportError, match="half way"):
        s.screenshot(timeout=0.3)
    assert s.transport._sock is None


def test_the_scope_closing_the_connection_is_reported(lan, opened):
    t = sock_transport(lan, opened)
    lan._stop.set()  # the server ends its serve loop and closes the connection
    time.sleep(0.2)
    with pytest.raises(TransportError):
        t.query("*IDN?", 0.3)
    assert t._sock is None


def test_an_unknown_query_leaves_the_socket_open_and_nothing_is_closed_or_aborted(scope, lan):
    sock = scope.transport._sock
    with pytest.raises(NoReply):
        scope.query(":NOSUCH:THING?")
    assert scope.transport._sock is sock


# -------------------------------------------------------------------------------------------------------- the lock
def test_a_held_usb_lock_blocks_a_lan_connect_before_any_socket(lan, monkeypatch):
    usb = UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.1)
    try:
        before = len(lan.sessions)
        with pytest.raises(TransportError, match="in use by another process"):
            SocketTransport("127.0.0.1", lan.port, timeout=0.5, lock_timeout=0.2)
        time.sleep(0.15)
        assert len(lan.sessions) == before  # the server never saw a connection
    finally:
        usb.close()


def test_a_held_lan_session_blocks_usb_and_a_second_lan_session(lan, opened):
    t = sock_transport(lan, opened)
    with pytest.raises(TransportError, match="in use by another process"):
        UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.2)
    with pytest.raises(TransportError, match="in use by another process"):
        SocketTransport("127.0.0.1", lan.port, timeout=0.5, lock_timeout=0.2)
    t.close()
    UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.2).close()  # free after the close


def test_the_lock_is_held_for_the_whole_session_and_released_by_connect(lan):
    with connect(host="127.0.0.1", port=lan.port, timeout=0.5):
        with pytest.raises(TransportError, match="in use by another process"):
            UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.2)
    UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.2).close()


# ------------------------------------------------------------------------------- selection: explicit, USB by default
def test_the_usb_transport_mode_creates_no_socket(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a socket was created")

    monkeypatch.setattr(transport_mod.socket, "create_connection", boom)
    monkeypatch.setattr(transport_mod.socket, "socket", boom)
    made = []

    class FakeUsb:
        def __init__(self, serial, **kw):
            made.append((serial, kw))

    monkeypatch.setattr(transport_mod, "UsbtmcTransport", FakeUsb)
    monkeypatch.setenv("SDS2354XHD_SERIAL", "ENVSERIAL")
    t = open_transport(timeout=1.5, lock_timeout=2.5, mode="usb")
    assert isinstance(t, FakeUsb) and made == [("ENVSERIAL", {"timeout": 1.5, "lock_timeout": 2.5})]
    monkeypatch.setenv("SDS2354XHD_HOST", "127.0.0.1")  # the library never reads it: only the MCP server does
    assert isinstance(open_transport(mode="usb"), FakeUsb)


def test_connect_in_usb_mode_passes_no_lan_argument_to_open_transport(monkeypatch):
    seen = []

    def old_open_transport(serial=None, lock_timeout=10.0, timeout=5.0, mode=None):  # no host, port or hook: one would break it
        seen.append((serial, lock_timeout, timeout))
        return FakeScope()

    monkeypatch.setattr(scope_mod, "open_transport", old_open_transport)
    with connect(timeout=0.05, serial="FAKE0000000001", mode="usb"):
        pass
    assert seen == [("FAKE0000000001", 10.0, 0.05)]


def test_connect_with_host_passes_host_and_port_and_nothing_else_changes(monkeypatch):
    seen = []

    def spy(serial=None, lock_timeout=10.0, timeout=5.0, host=None, port=5025, after_lock=None):
        seen.append((serial, host, port))
        return FakeScope()

    monkeypatch.setattr(scope_mod, "open_transport", spy)
    with connect(timeout=0.05, host="192.0.2.10"):
        pass
    with connect(timeout=0.05, host="192.0.2.10", port=6000):
        pass
    assert seen == [(None, "192.0.2.10", 5025), (None, "192.0.2.10", 6000)]


def test_the_self_calibration_close_out_is_not_opened_over_lan(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("opened")

    monkeypatch.setattr(scope_mod, "open_transport", boom)
    with pytest.raises(ScopeError, match="USB only"):
        with connect(host="192.0.2.10", selfcal="finish"):
            pass


def test_the_self_calibration_start_is_refused_over_lan_and_sends_nothing(scope, lan):
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.self_cal_start(confirm=True, inputs_disconnected=True)
    assert lan.received[n:] == []


def test_cli_passes_host_and_port_only_when_given(monkeypatch):
    seen = []

    @contextmanager
    def spy(**kw):
        seen.append(kw)
        yield Scope(FakeScope(), sleep=lambda s: None)

    monkeypatch.setattr(cli, "connect", spy)
    assert cli.main(["idn"]) == 0
    assert cli.main(["--host", "192.0.2.10", "idn"]) == 0
    assert cli.main(["--host", "192.0.2.10", "--port", "6000", "idn"]) == 0
    assert "host" not in seen[0] and "port" not in seen[0]
    assert (seen[1]["host"], seen[1]["port"]) == ("192.0.2.10", 5025)
    assert (seen[2]["host"], seen[2]["port"]) == ("192.0.2.10", 6000)


def test_mcp_server_reads_the_host_from_the_environment_only(monkeypatch):
    assert srv._lan_options() == {}
    monkeypatch.setenv("SDS2354XHD_HOST", "  ")
    assert srv._lan_options() == {}
    monkeypatch.setenv("SDS2354XHD_HOST", "192.0.2.10")
    assert srv._lan_options() == {"host": "192.0.2.10", "port": 5025}
    monkeypatch.setenv("SDS2354XHD_PORT", "6000")
    assert srv._lan_options() == {"host": "192.0.2.10", "port": 6000}
    monkeypatch.setenv("SDS2354XHD_PORT", "x")
    with pytest.raises(ToolError, match="SDS2354XHD_PORT"):
        srv._lan_options()


def test_mcp_tool_call_over_lan_end_to_end(lan, monkeypatch):
    monkeypatch.setenv("SDS2354XHD_HOST", "127.0.0.1")
    monkeypatch.setenv("SDS2354XHD_PORT", str(lan.port))
    monkeypatch.setattr(srv, "_unresponsive", None)
    ident = _data(_call("sds_identify"))
    assert ident["model"] == "SDS2354X HD" and ident["transport"] == "lan"
    assert "127.0.0.1" not in json.dumps(ident)  # the address is not echoed in results


# -------------------------------------------------------------------------------------------------------- signals
def test_a_stop_asked_for_before_an_exchange_sends_nothing_over_lan(scope, lan):
    with signals.installed("flag", on_request=lambda n: None):
        signals._handler(signal.SIGINT, None)
        before = len(lan.received)
        with pytest.raises(signals.StopRequested):
            scope.query("*IDN?")
        with pytest.raises(signals.StopRequested):
            scope.write(":TRIG:RUN")
        assert len(lan.received) == before
    assert scope.out_of_step
    assert scope.transport._sock is not None  # the handler never touched the socket; closing is the session's end


def test_a_signal_between_a_write_and_its_error_queue_check_does_not_split_them_over_lan(scope, lan):
    with signals.installed("flag", on_request=lambda n: None):
        real = scope._send

        def send(*a, **k):
            real(*a, **k)
            signals._handler(signal.SIGINT, None)

        scope._send = send
        scope.write(":TRIG:RUN")
        time.sleep(0.05)
        assert lan.received[-2:] == [":TRIG:RUN", ":SYST:ERR?"]
        with pytest.raises(signals.StopRequested):
            scope.query("*IDN?")


def test_an_interrupt_in_the_middle_of_a_read_marks_the_scope_out_of_step_and_a_new_sync_recovers(scope, lan, monkeypatch):
    t = scope.transport
    real = t._more

    def interrupted(timeout):
        raise signals.StopRequested(signal.SIGINT)

    monkeypatch.setattr(t, "_more", interrupted)
    with pytest.raises(signals.StopRequested):
        scope.query(":TIMebase:SCALe?")
    assert scope.out_of_step
    n = len(lan.received)
    with pytest.raises(ScopeError):
        scope.query("*IDN?")
    assert len(lan.received) == n  # nothing is sent while out of step
    monkeypatch.setattr(t, "_more", real)
    scope.sync()  # the unread reply is a stray: it is flushed
    assert not scope.out_of_step and scope.query("*OPC?") == "1"


# ---------------------------------------------------- wire-level comparison: the same commands over USB and over the socket
def _call(name, **args):
    return asyncio.run(srv.mcp.call_tool(name, args))


def _data(result) -> dict:
    sc = getattr(result, "structured_content", None)
    if sc:
        return sc
    for block in result.content:
        if getattr(block, "type", "") == "text":
            return json.loads(block.text)
    raise AssertionError("no data in result")


SAMPLE = [
    ("sds_identify", {}), ("sds_health_check", {}), ("sds_status", {"channels": [1, 3]}), ("sds_errors", {}),
    ("sds_control", {"action": "stop"}), ("sds_control", {"action": "run"}), ("sds_control", {"action": "single"}),
    ("sds_trigger_status", {}), ("sds_control", {"action": "force"}),
    ("sds_set_channel", {"channel": 2, "enabled": True, "scale": 0.5, "coupling": "AC", "probe": 10, "label": "CLK"}),
    ("sds_set_channel", {"channel": 1, "impedance": "50"}),  # refused: sends nothing
    ("sds_set_channel", {"channel": 9}),  # refused
    ("sds_set_timebase", {"scale": 1e-3, "delay": 1e-3}),
    ("sds_set_acquisition", {"type": "PEAK", "memory_depth": "1M"}),
    ("sds_set_trigger", {"source": "C2", "level": 0.25, "slope": "FALLing", "mode": "NORMal"}),
    ("sds_measure", {"source": "C2", "items": ["PKPK", "FREQ"]}),
    ("sds_dvm", {"enable": True, "source": "C2", "mode": "PKPK"}), ("sds_counter", {"enable": True}),
    ("sds_screenshot", {"path": "@-shot.png"}),
    ("sds_waveform", {"points": 100, "path": "@-wave.csv"}),
    ("sds_waveform", {"source": "C2", "points": 50, "width": "WORD", "path": "@-wave2.npy", "format": "npy"}),
    ("sds_raw_query", {"command": ":TIM:SCAL?"}),
    ("sds_raw_query", {"command": ":CURSor:MITem?"}),  # refused
    ("sds_raw_query", {"command": ":NOT:ALLOWED?"}),  # refused
    ("sds_raw_write", {"command": ":SYSTem:COMMunicate:LAN:TYPE DHCP"}),  # refused
    ("sds_raw_write", {"command": ":TIM:SCAL 2e-6"}),
    ("sds_decode_state", {}), ("sds_cursors", {}), ("sds_display", {}), ("sds_math", {}), ("sds_history", {}),
    ("sds_clock", {}), ("sds_mask_test", {}), ("sds_search", {}), ("sds_system", {}), ("sds_trigger_config", {}),
    ("sds_measure_setup", {}), ("sds_reference", {}), ("sds_acquisition_extras", {}), ("sds_counter_settings", {}),
    ("sds_dvm_settings", {}), ("sds_measure_advanced", {}), ("sds_release_panel", {}), ("sds_self_cal_start", {}),
]


def _normalise(commands: list[str]) -> list[str]:
    out = []
    for c in commands:
        out.append("*ESE <token>" if c.startswith("*ESE ") and c[5:].strip().isdigit() else c)
    return out


def _usb_as_lan(commands: list[str]) -> list[str]:
    """The USB trace as the LAN trace must read it. The ONE intended difference (2026-12-10: the unit refused `:WAV:BYT LSB` over the
    socket while it read LSB): over LAN no `:WAV:BYT LSB` is sent when the order just read is LSB (the checked write of a WORD fetch,
    and the last write of the restore burst), and the restore reads `:WAV:BYT?` before its burst. Everything else is the same text."""
    out: list[str] = []
    in_burst = False
    i = 0
    while i < len(commands):
        c = commands[i]
        if re.fullmatch(r":WAV:SOUR C[1-4]", c) and i + 1 < len(commands) and commands[i + 1].startswith(":WAV:WIDT"):
            out.append(":WAV:BYT?")  # (the restore burst: its writes are not followed by a queue read each)
            in_burst = True
        if c == ":WAV:BYT LSB":
            i += 1 if in_burst else 2  # the start write is followed by its own queue read, the burst's is not
            in_burst = False
            continue
        out.append(c)
        i += 1
    return out


def _fresh_state(monkeypatch, tmp_path, name: str) -> None:
    import siglent_sds2354xhd.state as state_mod

    monkeypatch.setenv("SDS2354XHD_LOCK", str(tmp_path / f"{name}.lock"))
    monkeypatch.setattr(state_mod, "_RESOLVED", {})
    monkeypatch.setitem(state_mod.PROCESS, "changed_at", None)
    monkeypatch.setattr(scope_mod.Scope, "_ese_disabled", None)


def _run_sample(monkeypatch, connect_fn, prefix: str) -> list[str]:
    monkeypatch.setattr(srv, "connect", connect_fn)
    monkeypatch.setattr(srv, "_unresponsive", None)
    outcomes = []
    for name, args in SAMPLE:
        args = {k: (v.replace("@", prefix) if isinstance(v, str) else v) for k, v in args.items()}
        try:
            _call(name, **args)
            outcomes.append(f"{name}: ok")
        except Exception as e:  # a refusal is part of the sample: it must be the same on both
            outcomes.append(f"{name}: {type(e).__name__}")
    return outcomes


def test_every_command_is_the_same_text_over_the_socket_as_over_usb(monkeypatch, tmp_path):
    # USB: the real UsbtmcTransport against the fake USB device, backed by the fake scope's own responder
    usb_fake = FakeScope(points=2000)
    usb_sent: list[str] = []

    @contextmanager
    def usb_connect(**kw):
        usb_fake.advance(10)
        dev = FakeUsbDevice(usb_fake.respond)
        t = UsbtmcTransport(device=dev, timeout=0.5, lock_timeout=0.5)
        try:
            s = make_scope(t, usb_fake)
            s.sync()
            s.verify_identity()
            yield s
        finally:
            usb_sent.extend(dev.commands)
            t.close()

    _fresh_state(monkeypatch, tmp_path, "usb")
    usb_outcomes = _run_sample(monkeypatch, usb_connect, "u")

    # LAN: the SocketTransport against the fake TCP server wrapping an identical fake scope
    server = FakeLanServer(FakeScope(points=2000))

    @contextmanager
    def lan_connect(**kw):
        server.fake.advance(10)
        t = SocketTransport("127.0.0.1", server.port, timeout=0.5, lock_timeout=0.5)
        try:
            s = make_scope(t, server.fake)
            s.sync()
            s.verify_identity()
            yield s
        finally:
            t.close()

    _fresh_state(monkeypatch, tmp_path, "lan")
    try:
        lan_outcomes = _run_sample(monkeypatch, lan_connect, "l")
    finally:
        server.close()  # joins the thread: every byte sent has been read by now
    lan_sent: list[str] = []
    for session in server.sessions:
        assert session[0] == "*IDN?"  # the identity check is the one extra command of a LAN session
        lan_sent.extend(session[1:])

    assert lan_outcomes == usb_outcomes
    assert sum(o.endswith(": ok") for o in usb_outcomes) >= 30  # a broad sample really ran
    assert len(usb_sent) > 200
    assert _normalise(lan_sent) == _usb_as_lan(_normalise(usb_sent))
    assert any(c.startswith(":WAV:DATA?") or c.startswith(":WAV") for c in lan_sent)
    assert not any("COMM" in c.upper() and "LAN" in c.upper() and not c.endswith("?") for c in lan_sent)

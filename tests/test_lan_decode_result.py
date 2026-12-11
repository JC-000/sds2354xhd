"""The serial-decode result over the LAN socket (`SocketTransport.query_lf_result`), after the live run of 2026-12-11.

OBSERVED (docs/protocol-notes.md, "LAN socket"; one unit, bus 1, UART / I2C / SPI / CAN): the LAN reply was byte-identical to the USB reply (10 of 10 per
case), and a sentinel `*IDN?` sent right behind the result query, as a separate write or in the same write, was answered after the complete result, as the
next bytes in the stream, in 200 of 200 trials. The populated CAN reply ends with ONE LF, so no byte pattern marks the end of a result. The reply shapes
below are those of the run, with fake data. Nothing here needs a network: the server is the fake LAN server on 127.0.0.1."""

import time

import pytest

import siglent_sds2354xhd.surface as surface_mod
import siglent_sds2354xhd.transport as transport_mod
from fake_scope import FAKE_IDN, FakeScope
from siglent_sds2354xhd.errors import DecodeResultIncomplete, NoReply, NotAllowed, ScopeError, TransportError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import DECODE_RESULT_LAN
from test_lan_transport import lan, make_scope, opened, scope, sock_transport  # noqa: F401  (fixtures)

QUERY = ":DEC:BUS1:RES?"
IDN = FAKE_IDN.encode()

# reply bytes as observed on the wire (2026-12-11 A3), data replaced
UART = b"uart,rx,rx_err;\nA,;\nb,;\n#,;\n7,;\nuart,tx,tx_err;\nA,;\nb,;\n#,;\n7,;\n\n"
IIC = b"i2c,address,data;\n0xA0(W) A,0x12 A 0x34 A ;\n\n"
SPI = b"spi,miso;\n0x5A;\n0xC3;\nspi,mosi;\n0xA5;\n0x3C;\n\n"
CAN = b"can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;\n1,0x7F\n"  # ONE LF at the end, no `;`
CASES = [("UART", "ASCii", UART, "uart"), ("IIC", "HEX", IIC, "iic"), ("SPI", "HEX", SPI, "spi"), ("CAN", "HEX", CAN, "can")]


def ready(fake: FakeScope, proto: str, fmt: str, bus: int = 1) -> None:
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", str(bus)))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("PROTOCOL", ""))] = proto
    fake.generic[(("DECODE", ""), ("BUS", str(bus)), ("FORMAT", ""))] = fmt
    fake.trigger_status = "Stop"


def usb_scope(proto: str, fmt: str, wire: bytes) -> tuple[FakeScope, Scope]:
    """A USB-path scope whose fake answers exactly the bytes `wire` (the fake appends one LF to the text it is given)."""
    fake = FakeScope()
    ready(fake, proto, fmt)
    fake.decode_results[proto.upper()] = wire.decode()[:-1]
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def result_sends(lan) -> list[str]:
    return [c for c in lan.received if c.upper().endswith(":RES?") or c.upper().endswith(":RESULT?")]


# ------------------------------------------------------------------------------ the four observed protocols
@pytest.mark.parametrize("proto,fmt,raw,key", CASES)
def test_the_result_with_line_feeds_inside_is_returned_whole_and_equals_the_usb_result(scope, lan, proto, fmt, raw, key):
    ready(lan.fake, proto, fmt)
    lan.override[QUERY] = raw
    n = len(lan.received)
    out = scope.decode_result(1)
    assert out["result"] == raw.decode().strip() and out["protocol"] == proto and key in out
    sent = lan.received[n:]
    assert sent[sent.index(QUERY) + 1] == "*IDN?"  # the sentinel goes right behind the result query
    _fake, usb = usb_scope(proto, fmt, raw)  # the same WIRE bytes (the real replies end `;` LF LF, or one LF for CAN)
    assert usb.decode_result(1) == out  # the same bytes give the same thing on both transports
    assert scope.query("*OPC?") == "1" and not scope.out_of_step


def test_the_query_and_its_sentinel_go_out_in_one_write(scope, lan):
    ready(lan.fake, "CAN", "HEX")
    lan.override[QUERY] = CAN
    t = scope.transport
    sent = []
    real = t._transmit
    t._transmit = lambda data, timeout: (sent.append(data), real(data, timeout))[1]
    scope.decode_result(1)
    assert [d for d in sent if b"RES?" in d] == [b":DEC:BUS1:RES?\n*IDN?\n"]


def test_the_single_lf_ending_of_the_can_reply_is_not_taken_for_the_end(scope, lan):
    ready(lan.fake, "CAN", "HEX")
    lan.override[QUERY] = CAN
    lan.gap = 0.02
    lan.segment = 40  # the reply and the sentinel arrive in several pieces; the first LF-ending piece must not end it
    out = scope.decode_result(1)
    assert out["result"].endswith("1,0x7F") and out["result"].count("\n") == 2 and out["result"] == CAN.decode().strip()


def test_an_empty_table_is_returned_as_it_is(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = b"uart,rx,rx_err;\nuart,tx,tx_err;\n\n"
    out = scope.decode_result(1)
    assert out["result"] == "uart,rx,rx_err;\nuart,tx,tx_err;" and out["length"] == len(out["result"])


@pytest.mark.parametrize("merge", [True, False])
def test_the_sentinel_in_the_same_segment_and_in_a_later_one(scope, lan, merge):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    lan.merge = merge  # True: the result and the identity line leave the server as one write
    if not merge:
        lan.delay["*IDN?"] = 0.1  # a later segment, 0.1 s behind the result
    out = scope.decode_result(1)
    assert out["result"] == UART.decode().strip()
    assert scope.query("*OPC?") == "1"


@pytest.mark.parametrize("segment", [1, 3, 7])
def test_a_reply_split_into_many_small_segments(scope, lan, segment):
    ready(lan.fake, "SPI", "HEX")
    lan.override[QUERY] = SPI
    lan.segment = segment
    out = scope.decode_result(1)
    assert out["result"] == SPI.decode().strip() and scope.query("*OPC?") == "1"


def test_a_long_result_is_read_whole_and_the_tool_cut_is_only_in_max_chars(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    rows = "".join(f"{chr(48 + i % 40)},;\n" for i in range(1500))
    big = ("uart,rx,rx_err;\n" + rows + "uart,tx,tx_err;\n" + rows + "\n").encode()  # about 12 KB, well over the 1833 bytes seen
    lan.override[QUERY] = big
    out = scope.decode_result(1, max_chars=20000)
    assert out["length"] == len(big.decode().strip()) and out["truncated"] is False and scope.query("*OPC?") == "1"


# ------------------------------------------------------------------------------ not complete: never returned
def closed_and_not_hung(scope, lan, n):
    """The state every failed result read must leave: the socket closed, nothing more sent, not a hang, not 'out of step'; the next call on
    this object says the connection is closed, and a NEW session over the same server works (the MCP server opens one per call)."""
    assert scope.transport._sock is None and scope.dead is None and scope.out_of_step is None
    time.sleep(0.2)  # the fake server logs a command when it gets to it (it may be asleep on a delayed reply)
    sent = lan.received[n:]
    assert sent[sent.index(QUERY):] in ([QUERY], [QUERY, "*IDN?"])  # the query (and its sentinel, in the same write) went out; nothing after them
    with pytest.raises(TransportError, match="LAN connection is closed"):
        scope.query("*OPC?")
    assert lan.received[n:] == sent
    scope.transport.close()  # what connect() does at the end of a session: the lock goes
    fresh = make_scope(sock_transport(lan, scope_opened_list), lan.fake)
    fresh.sync()
    assert fresh.query("*OPC?") == "1"


scope_opened_list: list = []


@pytest.fixture(autouse=True)
def _close_fresh_sessions():
    scope_opened_list.clear()
    yield
    for t in scope_opened_list:
        t.close()


def test_no_sentinel_before_the_deadline_closes_the_socket_and_says_what_was_sent(lan, opened):
    t = sock_transport(lan, opened)
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    lan.override["*IDN?"] = None  # the unit never answers the sentinel
    with pytest.raises(DecodeResultIncomplete) as e:
        t.query_lf_result(QUERY, 0.3)
    text = str(e.value)
    assert f"{len(UART)} bytes of reply had arrived" in text and QUERY in text and "*IDN?" in text and "CLOSED" in text
    assert not isinstance(e.value, TransportError) and not isinstance(e.value, NoReply)  # not counted as a link failure or a missed reply
    assert t._sock is None and t._buf == bytearray()  # what had come is thrown away, not returned


def test_the_scope_raises_for_a_missing_sentinel_and_the_connection_is_closed(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    lan.delay["*IDN?"] = 0.6  # the identity line comes after the 0.3 s deadline
    n = len(lan.received)
    with pytest.raises(DecodeResultIncomplete, match="bytes of reply had arrived"):
        scope.query_lf_result(QUERY, timeout=0.3)
    closed_and_not_hung(scope, lan, n)


@pytest.mark.parametrize("proto,fmt,raw", [("UART", "ASCii", UART), ("IIC", "HEX", IIC), ("CAN", "HEX", CAN)])
def test_the_whole_result_arriving_late_is_not_re_aligned_and_the_connection_is_closed(scope, lan, proto, fmt, raw):
    """R54-1: the UART rows include `#,;`, which a re-alignment would read as a block header; there is none now: the socket is closed."""
    ready(lan.fake, proto, fmt)
    lan.override[QUERY] = raw
    lan.delay[QUERY] = 0.6  # the result and the sentinel behind it come after the 0.3 s deadline
    n = len(lan.received)
    with pytest.raises(DecodeResultIncomplete, match="0 bytes of reply had arrived"):
        scope.query_lf_result(QUERY, timeout=0.3)
    closed_and_not_hung(scope, lan, n)


def test_a_long_late_result_of_many_rows_closes_the_socket_too(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = ("uart,rx,rx_err;\n" + "x,;\n" * 300 + "\n").encode()  # far more lines than a re-alignment reads as strays
    lan.delay[QUERY] = 0.6
    n = len(lan.received)
    with pytest.raises(DecodeResultIncomplete):
        scope.query_lf_result(QUERY, timeout=0.3)
    closed_and_not_hung(scope, lan, n)
    assert scope._ese_off is None  # the `*ESE` route is not reported as disabled, with a wrong reason or any


def test_an_interrupt_mid_read_closes_the_socket_and_the_next_session_starts_clean(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    lan.segment, lan.gap = 10, 0.02
    t = scope.transport
    real = t._more

    def more(left):
        r = real(left)
        if len(t._buf) >= 20:  # part of the result has arrived (the gate's own short replies are under 20 bytes)
            raise KeyboardInterrupt
        return r

    t._more = more
    with pytest.raises(KeyboardInterrupt):
        scope.query_lf_result(QUERY, timeout=2.0)
    assert t._sock is None and scope.out_of_step  # an interrupt: the object is out of step as for any interrupted exchange
    t.close()
    fresh = make_scope(sock_transport(lan, scope_opened_list), lan.fake)
    fresh.sync()
    assert fresh.query("*OPC?") == "1"


def test_the_peer_closing_mid_reply_is_the_same_incomplete_error(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    t = scope.transport
    real = t._more

    def more(left):
        r = real(left)
        if len(t._buf) >= 20:  # part of the result has arrived: the peer "closes"
            t._close_socket("the scope closed the connection")
            raise TransportError("the scope closed the LAN connection: the socket was closed")
        return r

    t._more = more
    lan.delay["*IDN?"] = 0.5
    with pytest.raises(DecodeResultIncomplete, match="the scope closed the LAN connection"):
        scope.query_lf_result(QUERY, timeout=2.0)
    assert t._sock is None and scope.dead is None


def test_the_cap_hit_while_bytes_are_still_arriving_closes_the_socket(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    scope.transport.MAX_RESULT = 200
    lan.override[QUERY] = b"uart,rx,rx_err;\n" + b"x,;\n" * 500 + b"\n"  # 2 KB in 100-byte segments: the rest is still on the wire at the cap
    lan.segment, lan.gap = 100, 0.002
    n = len(lan.received)
    with pytest.raises(DecodeResultIncomplete, match="larger than 200 bytes"):
        scope.query_lf_result(QUERY, timeout=2.0)
    assert scope.transport._sock is None and scope.dead is None and scope.out_of_step is None
    time.sleep(0.2)
    assert QUERY in lan.received[n:] and lan.received[n:][-1] in (QUERY, "*IDN?")


def test_the_mcp_server_does_not_latch_after_two_incomplete_results_and_reconnects(lan, monkeypatch):
    import siglent_sds2354xhd.mcp_server as srv
    from test_lan_transport import _call, _data

    monkeypatch.setenv("SDS2354XHD_HOST", "127.0.0.1")
    monkeypatch.setenv("SDS2354XHD_PORT", str(lan.port))
    monkeypatch.setattr(srv, "_unresponsive", None)
    monkeypatch.setattr(srv, "_transport_failures", 0)
    monkeypatch.setattr(transport_mod.SocketTransport, "MAX_RESULT", 200)
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = b"uart,rx,rx_err;\n" + b"x,;\n" * 200 + b"\n"
    for _ in range(3):  # two failures are what latches a link failure: three calls in a row all reach the unit
        with pytest.raises(Exception, match="larger than 200 bytes") as e:
            _call("sds_decode_result", bus=1)
        assert "treat it as hung" not in str(e.value).lower() and "forced power-off" not in str(e.value)
    assert srv._unresponsive is None and srv._transport_failures == 0
    assert _data(_call("sds_identify"))["transport"] == "lan"  # the next call opened a new connection


# ------------------------------------------------------------------------------ the gate is in the Scope, not only in decode_result
def test_the_scope_method_itself_refuses_over_lan_what_the_run_did_not_cover(scope, lan):
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="bus 3"):
        scope.query_lf_result(":DEC:BUS3:RES?")  # a bus with no pair in the table: nothing at all is sent
    assert lan.received[n:] == []
    ready(lan.fake, "LIN", "HEX", bus=2)  # bus 2 LIN: not run
    with pytest.raises(NotAllowed, match="protocol LIN on bus 2"):
        scope.query_lf_result(":DEC:BUS2:RES?")
    ready(lan.fake, "M1553", "HEX")
    with pytest.raises(NotAllowed, match="protocol M1553"):
        scope.query_lf_result(QUERY)
    ready(lan.fake, "UART", "HEX")  # bus 1 UART in HEX: never read over LAN
    with pytest.raises(NotAllowed, match="number format HEX for UART on bus 1"):
        scope.query_lf_result(QUERY)
    ready(lan.fake, "UART", "HEX", bus=2)
    lan.fake.write(":DECode:BUS2:UART:PARity ODD")  # bus 2 UART was read with parity NONE only
    with pytest.raises(NotAllowed, match="UART parity ODD on bus 2"):
        scope.query_lf_result(":DEC:BUS2:RES?")
    ready(lan.fake, "CAN", "HEX")
    lan.fake.write(":DECode:BUS1:CAN:SIGNal CANL")
    with pytest.raises(NotAllowed, match="CAN signal type CANL"):
        scope.query_lf_result(QUERY)
    ready(lan.fake, "UART", "ASCii")
    lan.fake.trigger_status = "Auto"  # a running acquisition
    with pytest.raises(NotAllowed, match="trigger status"):
        scope.query_lf_result(QUERY)
    assert result_sends(lan) == [] and "*IDN?" not in lan.received[n:]


def test_the_lan_gate_also_needs_decode_on_the_bus_on_the_sources_on_and_the_exact_spelling(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    n = len(lan.received)
    for text in (":DEC:BUS01:RES?", ":DEC : BUS1 : RES ?", ":DECode:BUS1:RESult?"):  # spellings the runs did not use: nothing is sent
        with pytest.raises(NotAllowed, match="spelling"):
            scope.query_lf_result(text)
    assert lan.received[n:] == []
    lan.fake.state["DECode"] = False
    with pytest.raises(NotAllowed, match="decode switched off"):
        scope.query_lf_result(QUERY)
    ready(lan.fake, "UART", "ASCii")
    lan.fake.generic[(("DECODE", ""), ("BUS", "1"))] = "OFF"
    with pytest.raises(NotAllowed, match="decode bus 1 switched off"):
        scope.query_lf_result(QUERY)
    ready(lan.fake, "UART", "ASCii")
    lan.fake.state["CHANnel1:SWITch"] = False  # the UART source channel
    with pytest.raises(NotAllowed, match="which is off"):
        scope.query_lf_result(QUERY)
    assert result_sends(lan) == [] and "*IDN?" not in lan.received[n:]


def test_allow_unverified_cannot_widen_the_lan_path(scope, lan):
    scope.allow_unverified = True
    ready(lan.fake, "UART", "ASCii")
    lan.fake.trigger_status = "Auto"
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="trigger status"):
        scope.decode_result(1)  # the verified gates are bypassed; the LAN gate is not
    assert result_sends(lan) == [] and "*IDN?" not in lan.received[n:]


def test_a_reply_that_is_only_the_identity_line_is_not_a_complete_result(lan, opened):
    t = sock_transport(lan, opened)
    lan.override[QUERY] = None  # never observed (the empty tables were a header and LF LF): not accepted as an empty result
    with pytest.raises(DecodeResultIncomplete, match=f"{len(IDN) + 1} bytes of reply had arrived"):
        t.query_lf_result(QUERY, 0.3)
    assert t._sock is None


def test_the_sentinel_must_be_the_final_bytes(lan, opened):
    t = sock_transport(lan, opened)
    lan.override[QUERY] = UART
    lan.override["*IDN?"] = IDN + b"\nextra,line\n"  # something follows the identity line
    with pytest.raises(DecodeResultIncomplete):
        t.query_lf_result(QUERY, 0.3)
    assert t._sock is None


def test_a_result_over_the_cap_is_an_error_whatever_the_segments_and_is_not_returned(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    assert scope.transport.MAX_RESULT == 32 * 1024
    scope.transport.MAX_RESULT = 200
    lan.override[QUERY] = b"uart,rx,rx_err;\n" + b"x,;\n" * 200 + b"\n"  # 800 bytes, the sentinel behind it, all in one receive
    n = len(lan.received)
    with pytest.raises(DecodeResultIncomplete, match="larger than 200 bytes"):
        scope.decode_result(1)
    closed_and_not_hung(scope, lan, n)


def test_a_result_exactly_at_the_cap_passes(lan, opened):
    t = sock_transport(lan, opened)
    t.MAX_RESULT = 100
    body = b"a," * 49 + b"a\n"  # exactly 100 bytes, ending in the LF the sentinel needs in front of it
    assert len(body) == 100
    lan.override[QUERY] = body
    assert t.query_lf_result(QUERY, 0.5) == body.decode().strip()
    lan.override[QUERY] = b"a" + body  # 101: over
    with pytest.raises(DecodeResultIncomplete, match="larger than 100 bytes"):
        t.query_lf_result(QUERY, 0.5)


# ------------------------------------------------------------------------------ what stays refused (nothing sent)
@pytest.mark.parametrize("proto", ["LIN", "IIS", "MANChester", "SENT", "CANFd", "FLEXray"])
def test_bus_2_for_the_six_newer_protocols_was_not_run_and_is_refused_with_the_result_query_not_sent(scope, lan, proto):
    ready(lan.fake, proto, "HEX", bus=2)
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.decode_result(2)
    assert result_sends(lan) == [] and "*IDN?" not in lan.received[n:]
    assert scope.query("*OPC?") == "1" and not scope.out_of_step


def test_mil_std_1553_was_never_read_and_is_refused_over_lan(scope, lan):
    ready(lan.fake, "M1553", "HEX")
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.decode_result(1)
    assert result_sends(lan) == [] and "*IDN?" not in lan.received[n:]


def test_one_table_decides_and_a_later_change_can_extend_it(scope, lan, monkeypatch):
    assert DECODE_RESULT_LAN == ({(p, 1) for p in ("UART", "IIC", "SPI", "CAN", "LIN", "MANChester", "IIS", "SENT", "CANFd", "FLEXray")}
                                 | {(p, 2) for p in ("UART", "IIC", "SPI", "CAN")})
    ready(lan.fake, "LIN", "HEX", bus=2)
    lan.override[":DEC:BUS2:RES?"] = b"lin,sync,id,parity,data,checksum;\n0x55,0x10,1,0x11 0x22,0xCC\n"
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.decode_result(2)
    # a later change adds the pair to the table (and the number format its USB read was seen in, which both gates use)
    monkeypatch.setattr(surface_mod, "DECODE_RESULT_LAN", DECODE_RESULT_LAN | {("LIN", 2)})
    monkeypatch.setattr(surface_mod, "DECODE_RESULT_FORMATS_BUS2", {**surface_mod.DECODE_RESULT_FORMATS_BUS2, "LIN": "HEX"})
    assert scope.decode_result(2)["result"].startswith("lin,sync")


def test_the_general_paths_still_refuse_the_decode_result_and_the_sentinel_is_not_a_loosened_rule(scope, lan):
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.query(QUERY)
    with pytest.raises(NotAllowed, match="refused over the LAN"):
        scope.transport.query_bytes(QUERY)
    with pytest.raises(NotAllowed, match="query mark"):
        scope.write("*IDN?")  # `_send` still refuses a `?` anywhere
    with pytest.raises(NotAllowed, match="';'"):
        scope.query(":TIMebase:SCALe?;*IDN?")
    with pytest.raises(NotAllowed, match="reads only the serial-decode result"):
        scope.query_lf_result("*IDN?")  # the named path takes the decode result query and nothing else
    with pytest.raises(NotAllowed, match="reads only the serial-decode result"):
        scope.transport.query_lf_result(":TIMebase:SCALe?")
    assert lan.received[n:] == []


# ------------------------------------------------------------------------------ USB is unchanged
@pytest.mark.parametrize("proto,fmt,raw,key", CASES)
def test_over_usb_the_result_is_one_plain_query_and_no_sentinel_is_sent(proto, fmt, raw, key):
    fake, usb = usb_scope(proto, fmt, raw)
    out = usb.decode_result(1)
    cmds = fake.commands()
    i = cmds.index(QUERY)
    assert cmds.count(QUERY) == 1 and "*IDN?" not in cmds[i:] and out["result"] == raw.decode().strip() and key in out


# ------------------------------------------------------------------------------ the transport's own checks, and the recording wrapper
@pytest.mark.parametrize("text", [":DEC:BUS1:\n:RES?", ":DEC:BUS1:RES?\n*IDN?", ":DEC:BUS1:RESé?", ":DEC:BUS1\t:RES?"])  # (a trailing CR or tab is stripped, as `write` does)
def test_the_transport_path_takes_one_printable_ascii_line_only(lan, opened, text):
    t = sock_transport(lan, opened)
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="reads only the serial-decode result"):
        t.query_lf_result(text, 0.3)
    assert lan.received[n:] == [] and t._sock is not None and not t._awaiting


def test_a_suspect_stream_is_refused_with_nothing_sent_and_the_scope_is_not_marked_out_of_step(scope, lan):
    ready(lan.fake, "UART", "ASCii")
    lan.override[QUERY] = UART
    t = scope.transport
    t.stream_suspect = True  # as if bytes had arrived between the Scope's check and the transport's
    n = len(lan.received)
    with pytest.raises(NotAllowed, match="nothing was sent"):
        t.query_lf_result(QUERY, 0.3)
    assert lan.received[n:] == [] and t._sock is not None
    t.stream_suspect = False


def test_the_recording_wrapper_forwards_the_named_path_and_records_both_headers(lan, opened):
    from siglent_sds2354xhd.panel import RecordingTransport

    ready(lan.fake, "SPI", "HEX")
    lan.override[QUERY] = SPI
    rec = RecordingTransport(sock_transport(lan, opened))
    assert rec.query_lf_result(QUERY, 0.5) == SPI.decode().strip()
    assert rec.sent == [QUERY, "*IDN?"]


def test_bytes_after_the_sentinel_in_a_later_segment_are_a_stray_the_next_exchange_realigns(scope, lan):
    ready(lan.fake, "CAN", "HEX")
    lan.override[QUERY] = CAN
    time.sleep(0.2)  # the fake server checks `stray_after` right after it answered the fixture's own `*IDN?`: arm it after that
    lan.stray_after["*IDN?"] = [b"stray,line\n"]  # a reply nobody asked for, right behind the sentinel reply
    out = scope.transport.query_lf_result(QUERY, 1.0)  # the transport itself: the Scope's gate reads are not in the way
    assert out == CAN.decode().strip()  # the result is complete: the stray came after the final bytes of the sentinel
    time.sleep(0.1)
    assert scope.transport.stream_suspect
    assert scope.query("*OPC?") == "1"

"""The decode result over LAN for the pairs added after the second live run of 2026-12-11 (live-lan-probe4 B1): bus 1 LIN, Manchester, SENT, I2S, CAN FD,
FlexRay and bus 2 UART, IIC, SPI, CAN, each populated, empty and long. The reply shapes are those of the report with fake data. 20 of the 34 case sets ended
`;` LF LF and 14 ended with ONE LF: the code depends on neither (only the sentinel ends a result)."""

import time

import pytest

import siglent_sds2354xhd.transport as transport_mod
from siglent_sds2354xhd.status import DECODE_RESULT_LAN_TIMEOUT_S
from fake_scope import FakeScope
from siglent_sds2354xhd.scope import Scope
from test_lan_decode_result import ready, usb_scope  # noqa: F401
from test_lan_transport import lan, make_scope, opened, scope, sock_transport  # noqa: F401  (fixtures)

LIN_H = b"lin,sync,id,parity,data,checksum;\n"
MAN_H = b"manchester,header,data,trailer,error;\n"
SENT_H = b"sent,sync,state,id,data,crc,pause;\n"
I2S_H = b"i2s,type,data;\n"
FD_H = b"canfd,id,brs,esi,length,data,crc,ack;\n"
FLX_H = b"flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;\n"
UART2 = b"uart,rx,rx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;\nuart,tx,tx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;\n\n"
CAN_H = b"can,id,length,data,crc,ack;\n"
IIC_H = b"i2c,address,data;\n"

# (bus, protocol, format, label, reply bytes)
SHAPES = [
    (1, "LIN", "HEX", "pop", LIN_H + b"0x55,0x10,1,0x11 0x22,0xCC\n"),  # ONE LF, no `;`
    (1, "LIN", "HEX", "long", LIN_H + b"0x55,0x10,1,0x11 0x22,0xCC;\n" * 8 + b"0x55,,1,0x22\n"),  # rows end `;`, the last does not
    (1, "LIN", "HEX", "empty", LIN_H + b"\n"),
    (1, "MANChester", "HEX", "pop", MAN_H + b"4B,79,\n"),
    (1, "MANChester", "HEX", "long", MAN_H + b"4B,4B,4B,79,\n"),
    (1, "MANChester", "HEX", "empty", MAN_H + b"\n"),
    (1, "SENT", "HEX", "pop", SENT_H + b"0000,0010,,1 2 3 4 5 A,7\n"),
    (1, "SENT", "HEX", "long", SENT_H + b"0000,0010,,1 2 3 4 5 A,7;\n" * 16 + b"0000,,1 3 A\n"),
    (1, "SENT", "HEX", "empty", SENT_H + b"\n"),
    (1, "IIS", "HEX", "pop", I2S_H + b"Left CH,0xA5C3;\nRight CH,0x3C5A;\n" * 6 + b"\n"),
    (1, "IIS", "HEX", "long", I2S_H + b"Left CH,0xA5C3;\nRight CH,0x3C5A;\n" * 280 + b"\n"),  # about 9 KB, 560 rows, several TCP segments
    (1, "IIS", "HEX", "empty", I2S_H + b"\n"),
    (1, "CANFd", "HEX", "pop", FD_H + b"0x123,0,1,0,0,0x08,0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0,0x004BCF,0x01,yes;\n1,0x7F\n"),
    (1, "CANFd", "HEX", "long", FD_H + b"0x123,,0x34 0x78 0xDE,0x004BCF,,0x123,,1,,0x56 0x9A 0xF0,,0x01\n"),  # blank and partial cells, no `;`
    (1, "CANFd", "HEX", "empty", FD_H + b"\n"),
    (1, "FLEXray", "HEX", "pop", FLX_H + b",TSS,00100,0x123,0x04,0x3B4,0x05,0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0,0x6E2112;\n\n"),
    (1, "FLEXray", "HEX", "long", FLX_H + b",TSS TSS TSS TSS TSS\n"),
    (1, "FLEXray", "HEX", "empty", FLX_H + b"\n"),
    (2, "UART", "HEX", "pop", UART2),
    (2, "UART", "HEX", "long", b"uart,rx,rx_err;\n" + b"0x35,;\n" * 190 + b"uart,tx,tx_err;\n" + b"0x35,;\n" * 190 + b"\n"),
    (2, "UART", "HEX", "empty", b"uart,rx,rx_err;\nuart,tx,tx_err;\n\n"),
    (2, "IIC", "HEX", "cut", IIC_H + b"0xA0(W) A\n"),  # the frame was cut by the screen edge: the address only, ONE LF
    (2, "IIC", "HEX", "long", IIC_H + b"0xA0(W) A,0x12 A 0x34 A ;\n" * 2 + b"\n"),
    (2, "IIC", "HEX", "empty", IIC_H + b"\n"),
    (2, "SPI", "HEX", "pop", b"spi,miso;\n0x5A;\n0xC3;\nspi,mosi;\n0xA5;\n0x3C;\n\n"),
    (2, "SPI", "HEX", "empty", b"spi,miso;\nspi,mosi;\n\n"),
    (2, "CAN", "HEX", "pop", CAN_H + b"0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;\n1,0x7F\n"),
    (2, "CAN", "HEX", "long", CAN_H + b"0x123,,0x495C,,0x7F,,0x123,,0x5A,,1\n"),
    (2, "CAN", "HEX", "empty", CAN_H + b"\n"),
]
IDS = [f"bus{b}-{p}-{lab}" for b, p, _f, lab, _r in SHAPES]


@pytest.mark.parametrize("bus,proto,fmt,label,raw", SHAPES, ids=IDS)
def test_the_added_pairs_are_returned_whole_whatever_the_ending(scope, lan, bus, proto, fmt, label, raw):
    ready(lan.fake, proto, fmt, bus=bus)
    if bus == 2 and proto == "UART":
        lan.fake.write(":DECode:BUS2:UART:PARity NONE")  # the bus 2 UART reply was read with parity NONE only (the fake's stored value is ODD)
    query = f":DEC:BUS{bus}:RES?"
    lan.override[query] = raw
    n = len(lan.received)
    out = scope.decode_result(bus)
    assert out["result"] == raw.decode().strip() or (out["truncated"] and raw.decode().strip().startswith(out["result"]))
    assert out["length"] == len(raw.decode().strip()) and out["protocol"] == proto and out["bus"] == bus
    sent = lan.received[n:]
    assert sent[sent.index(query) + 1] == "*IDN?" and scope.query("*OPC?") == "1" and not scope.out_of_step


@pytest.mark.parametrize("bus,proto,fmt,label,raw", [s for s in SHAPES if s[0] == 1], ids=[i for i, s in zip(IDS, SHAPES) if s[0] == 1])
def test_bus_1_added_pairs_give_the_same_result_as_the_same_wire_bytes_over_usb(scope, lan, bus, proto, fmt, label, raw):
    ready(lan.fake, proto, fmt)
    lan.override[":DEC:BUS1:RES?"] = raw
    over_lan = scope.decode_result(1)
    _fake, usb = usb_scope(proto, fmt, raw)
    assert usb.decode_result(1) == over_lan


@pytest.mark.parametrize("segment", [1448, 700])
def test_the_long_i2s_reply_in_several_segments(scope, lan, segment):
    raw = [s for s in SHAPES if s[1] == "IIS" and s[3] == "long"][0][4]
    assert len(raw) > 8000
    ready(lan.fake, "IIS", "HEX")
    lan.override[":DEC:BUS1:RES?"] = raw
    lan.segment = segment
    out = scope.decode_result(1, max_chars=20000)
    assert out["result"] == raw.decode().strip() and out["truncated"] is False


def test_a_slow_first_byte_is_waited_for_under_the_lan_deadline_and_the_usb_timeout_is_unchanged(scope, lan, monkeypatch):
    assert DECODE_RESULT_LAN_TIMEOUT_S == 30.0  # one bus 2 UART reply took 8104 ms to its first byte (complete and correct)
    ready(lan.fake, "UART", "ASCii")
    seen = []
    real = transport_mod.SocketTransport.query_lf_result
    monkeypatch.setattr(transport_mod.SocketTransport, "query_lf_result", lambda self, c, timeout=None: (seen.append(timeout), real(self, c, timeout))[1])
    lan.delay[":DEC:BUS1:RES?"] = 1.0  # a late result, well inside the deadline
    out = scope.decode_result(1)
    assert seen == [30.0] and out["result"].startswith("uart,rx,rx_err;")
    fake = FakeScope()  # USB: the same call keeps its 10 s read timeout
    ready(fake, "UART", "ASCii")
    Scope(fake, sleep=lambda x: None, liveness_timeout=0.01).decode_result(1)
    assert [t for c, t in fake.log if c == ":DEC:BUS1:RES?"] == [10.0]


def test_a_callers_shorter_timeout_fails_closed_and_never_truncates(scope, lan):
    from siglent_sds2354xhd.errors import DecodeResultIncomplete

    ready(lan.fake, "UART", "ASCii")
    lan.delay[":DEC:BUS1:RES?"] = 0.5
    with pytest.raises(DecodeResultIncomplete):
        scope.query_lf_result(":DEC:BUS1:RES?", timeout=0.2)
    assert scope.transport._sock is None

import struct

import pytest
import usb.core

from fake_scope import FakeScope
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd.errors import NoReply, TransportError
from siglent_sds2354xhd.transport import (UsbDevice, UsbtmcTransport, open_transport, select_device)


def make(responder, **kw):
    dev = FakeUsbDevice(responder, **{k: v for k, v in kw.items() if k in ("max_read", "packet")})
    opts = {k: v for k, v in kw.items() if k not in ("max_read", "packet")}
    return UsbtmcTransport(device=dev, **opts), dev


def test_query_roundtrip_and_framing():
    t, dev = make(lambda c: b"Siglent,X,1,2\n")
    assert t.query("*IDN?") == "Siglent,X,1,2"
    out = dev.writes[0]
    msg_id, tag, inv, size, attr = struct.unpack("<BBBxIBxxx", out[:12])
    assert (msg_id, attr) == (1, 1) and inv == 0xFF ^ tag and size == len(b"*IDN?\n")
    assert len(out) % 4 == 0 and out[12:12 + size] == b"*IDN?\n"
    req = dev.writes[1]
    assert req[0] == 2 and req[8] == 0 and struct.unpack("<I", req[4:8])[0] == t.max_transfer
    t.close()


def test_tags_increment_and_wrap():
    t, dev = make(lambda c: b"1\n")
    seen = []
    for _ in range(130):
        t.query("*OPC?")
    for w in dev.writes:
        seen.append(w[1])
    assert max(seen) <= 255 and min(seen) >= 1 and 1 in seen[1:]  # wrapped past 255 to 1
    t.close()


def test_multi_transfer_read_until_eom():
    payload = bytes(i % 251 for i in range(300_000))
    t, dev = make(lambda c: payload, max_transfer=64 * 1024)
    assert t.query_bytes(":WAV:DATA?") == payload
    assert len(dev.request_sizes) == 5  # 4 full 64 KiB transfers + the last
    t.close()


def test_transfer_spanning_several_bulk_reads():
    payload = bytes(range(256)) * 20
    t, dev = make(lambda c: payload, max_read=512)
    assert t.query_bytes("X?") == payload
    assert len(dev.reads) > 5
    t.close()


def test_multi_megabyte_reply():
    payload = b"\x05" * (4 * 1024 * 1024)
    t, dev = make(lambda c: payload, max_transfer=1024 * 1024)
    assert len(t.query_bytes("X?")) == len(payload)
    t.close()


def test_stale_reply_with_wrong_tag_is_skipped():
    t, dev = make(lambda c: b"42\n")
    dev.stale = [struct.pack("<BBBxIBxxx", 2, 200, 0xFF ^ 200, 3, 1) + b"old\0"]
    assert t.query("X?") == "42"
    t.close()


def test_stale_replies_beyond_limit_raise():
    t, dev = make(lambda c: b"42\n")
    dev.stale = [struct.pack("<BBBxIBxxx", 2, 200, 0xFF ^ 200, 3, 1) + b"old\0"] * 6
    with pytest.raises(TransportError, match="out of step"):
        t.query("X?")
    t.close()


def test_no_reply_then_next_command_works_with_recovery():
    scope = FakeScope()
    t, dev = make(scope.respond)
    with pytest.raises(NoReply):
        t.query(":ACQ:AVER?", timeout=0.01)
    # recovery: abort request for the tag of the pending IN request, status check, clear_halt
    reqs = [c[1] for c in dev.ctrl_calls]
    assert 3 in reqs and 4 in reqs
    assert dev.ctrl_calls[0][0] == 0xA2 and dev.ctrl_calls[0][3] == 0x81
    assert dev.ctrl_calls[0][2] == dev.writes[-1][1]  # wValue = tag of the pending request
    assert sorted(dev.halts) == [0x01, 0x81]
    assert t.query("*IDN?").startswith("Siglent")
    assert t.query("SYST:ERR?").startswith("-113")
    t.close()


def test_recovery_survives_failing_control_requests():
    t, dev = make(lambda c: None)
    dev.fail_ctrl = True
    with pytest.raises(NoReply):
        t.query("X?", timeout=0.01)
    assert sorted(dev.halts) == [0x01, 0x81]
    t.close()


def test_recovery_drains_when_device_has_pending_data():
    t, dev = make(lambda c: None)
    dev.check_status = bytes([0x01, 0x01, 0, 0, 0, 0, 0, 0])
    calls = {"n": 0}
    orig = dev.ctrl_transfer

    def ctrl(*a, **k):
        r = orig(*a, **k)
        if a[1] == 4:
            calls["n"] += 1
            if calls["n"] >= 2:
                dev.check_status = bytes([0x01, 0, 0, 0, 0, 0, 0, 0])
        return r

    dev.ctrl_transfer = ctrl
    with pytest.raises(NoReply):
        t.query("X?", timeout=0.01)
    assert calls["n"] == 3  # pending, drained, then clean
    t.close()


def test_timeouts_are_passed_per_call():
    t, dev = make(lambda c: b"1\n", timeout=5.0)
    seen = []
    orig = dev.write

    def w(ep, data, timeout=None):
        seen.append(timeout)
        return orig(ep, data, timeout=timeout)

    dev.write = w
    t.query("A?", timeout=2.5)
    t.query("B?")
    assert seen[:2] == [2500, 2500] and seen[2:4] == [5000, 5000]
    t.close()


def test_write_error_is_a_transport_error():
    t, dev = make(lambda c: b"1\n")

    def boom(*a, **k):
        raise usb.core.USBError("pipe error")

    dev.write = boom
    with pytest.raises(TransportError, match="write failed"):
        t.write("X")
    t.close()





def test_lock_excludes_second_transport_and_is_released_on_close():
    t1, _ = make(lambda c: b"1\n")
    with pytest.raises(TransportError, match="in use"):
        UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.1)
    t1.close()
    t2 = UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.1)
    t2.close()


def test_default_lock_path_and_env(monkeypatch, tmp_path):
    from siglent_sds2354xhd.transport import _FileLock

    monkeypatch.delenv("SDS2354XHD_LOCK")
    assert str(_FileLock(1).path) == "/tmp/sds2354xhd.lock"
    monkeypatch.setenv("SDS2354XHD_LOCK", str(tmp_path / "x.lock"))
    assert _FileLock(1).path == tmp_path / "x.lock"


def test_select_device():
    a, b = UsbDevice("A1", 1, 2, "p"), UsbDevice("B2", 1, 3, "p")
    assert select_device([a], None) is a
    assert select_device([a, b], "B2") is b
    with pytest.raises(TransportError, match="several"):
        select_device([a, b], None)
    with pytest.raises(TransportError, match="no Siglent"):
        select_device([], None)
    with pytest.raises(TransportError, match="no SDS2354X HD with USB serial"):
        select_device([a], "ZZ")


def test_open_transport_refuses_without_device(monkeypatch):
    monkeypatch.setattr("siglent_sds2354xhd.transport.list_usb", lambda: [])
    with pytest.raises(TransportError, match="no Siglent"):
        open_transport()
    # the lock must have been released by the failed open
    t = UsbtmcTransport(device=FakeUsbDevice(lambda c: None), lock_timeout=0.1)
    t.close()


def test_open_transport_reads_serial_from_env(monkeypatch):
    seen = {}
    monkeypatch.setattr("siglent_sds2354xhd.transport.list_usb",
                        lambda: [UsbDevice("A1", 1, 2, "p"), UsbDevice("B2", 1, 3, "p")])

    def fake_open(self, serial):
        seen["serial"] = serial
        raise TransportError("stop here")

    monkeypatch.setattr(UsbtmcTransport, "_open", fake_open)
    monkeypatch.setenv("SDS2354XHD_SERIAL", "B2")
    with pytest.raises(TransportError, match="stop here"):
        open_transport()
    assert seen["serial"] == "B2"


def test_zero_length_packets_before_a_reply_are_skipped():
    t, dev = make(lambda c: b"42\n")
    real = dev.read
    state = {"n": 0}

    def read(ep, length, timeout=None):
        state["n"] += 1
        if state["n"] <= 2:
            return b""  # zero-length packets
        return real(ep, length, timeout)

    dev.read = read
    assert t.query("X?") == "42"
    t.close()


def test_only_zero_length_packets_is_an_error():
    t, dev = make(lambda c: b"1\n")
    dev.read = lambda ep, length, timeout=None: b""
    with pytest.raises(TransportError, match="zero-length"):
        t.query("X?")
    t.close()


@pytest.mark.parametrize("zlp", [False, True])
def test_replies_ending_exactly_on_a_packet_boundary_need_no_zero_length_packet(zlp):
    # every reply length around the 512-byte packet boundary, with and without padding
    for n in list(range(480, 530)) + [1024 - 14, 1024 - 12, 1024 - 3, 2048 - 12, 4096 - 12, 4096 - 13]:
        payload = bytes((i * 7) % 251 for i in range(n))
        t, dev = make(lambda c, p=payload: p, max_transfer=65536)
        dev.zlp = zlp
        assert t.query_bytes("X?") == payload, n
        t.close()


def test_device_that_does_not_pad_is_read_when_not_on_a_boundary():
    payload = bytes(range(200))  # 12 + 200 = 212, a multiple of 4: no padding to omit
    t, dev = make(lambda c: payload)
    dev.pad = False
    assert t.query_bytes("X?") == payload
    t.close()


def test_multi_transfer_reply_with_boundary_sized_chunks():
    # 3 transfers of exactly 4084 data bytes (4096 with header): each ends on a packet boundary
    payload = bytes(i % 253 for i in range(4084 * 2 + 77))
    t, dev = make(lambda c: payload, max_transfer=4084)
    assert t.query_bytes("X?") == payload
    assert len(dev.request_sizes) == 3
    t.close()


def test_mid_transfer_timeout_is_a_stall_not_a_missing_reply():
    t, dev = make(lambda c: bytes(5000))
    real = dev.read
    state = {"n": 0}

    def read(ep, length, timeout=None):
        state["n"] += 1
        if state["n"] == 2:
            raise usb.core.USBTimeoutError("Operation timed out", -7, 110)
        return real(ep, length, timeout)

    dev.read = read
    with pytest.raises(TransportError, match="stalled") as ei:
        t.query_bytes("X?")
    assert not isinstance(ei.value, NoReply)
    assert sorted(dev.halts) == [0x01, 0x81]  # recovery still runs
    t.close()


def test_implausible_transfer_size_is_skipped_as_garbage():
    t, dev = make(lambda c: b"1\n")
    dev.stale = [struct.pack("<BBBxIBxxx", 2, 9, 0xFF ^ 9, 10_000_000, 1)]
    assert t.query("X?") == "1"  # the implausible header is skipped as garbage; the real reply follows
    t.close()


def test_late_reply_is_stamped_with_the_next_tag_and_the_scope_resyncs():
    """A reply that arrives after its query timed out answers the *next* request
    (the device stamps it with that request's tag). The tag check cannot see it;
    reading the error queue after a missed reply is what resynchronises."""
    from fake_scope import FakeScope
    from siglent_sds2354xhd.scope import Scope

    scope_fake = FakeScope()
    t, dev = make(scope_fake.respond)
    s = Scope(t, liveness_timeout=0.05, sleep=lambda x: None)
    dev.late_next = True
    with pytest.raises(NoReply):  # *IDN? is answered, but too late
        s.query("*IDN?", timeout=0.05)
    # the missed-reply handler read the error queue: the late *IDN? text was skipped, not
    # taken for an error entry, and the next queries are answered correctly
    assert s.query(":TIM:SCAL?") == "1.00E-06"
    assert s.query("*OPC?") == "1"
    assert s.identify().model == "SDS2354X HD"
    t.close()


def test_lock_refuses_a_planted_symlink(tmp_path, monkeypatch):
    from siglent_sds2354xhd.transport import _FileLock

    link, victim = tmp_path / "planted.lock", tmp_path / "victim.txt"
    link.symlink_to(victim)
    monkeypatch.setenv("SDS2354XHD_LOCK", str(link))
    with pytest.raises(TransportError, match="symlink"):
        _FileLock(0.1).acquire()
    assert not victim.exists()


def test_lock_fd_is_closed_when_flock_fails_unexpectedly(tmp_path, monkeypatch):
    import fcntl
    import os

    from siglent_sds2354xhd.transport import _FileLock

    def boom(fd, op):
        raise InterruptedError("EINTR")

    monkeypatch.setattr(fcntl, "flock", boom)
    before = len(os.listdir("/dev/fd"))
    with pytest.raises(InterruptedError):
        _FileLock(0.1).acquire()
    assert len(os.listdir("/dev/fd")) == before

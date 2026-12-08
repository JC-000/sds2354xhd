"""The REAL patient read (`UsbtmcTransport.read_patient`) and the patient write (`write` with a long timeout) against a MOCK pyusb device
with a virtual clock. No hardware. The scope may be busy (self-calibration): silence must never trigger an abort, a clear-halt or any
control transfer, and the deadline must not overshoot even though `_read_transfer` reuses one timeout for every packet."""

import struct

import pytest
import usb.core

from siglent_sds2354xhd.errors import TransportError, WriteTimeout
from siglent_sds2354xhd.transport import UsbtmcTransport

TIMEOUT = usb.core.USBTimeoutError
IDN = b"Siglent Technologies,SDS2354X HD,SDSXXXXXXXXXXXXX,1.0.0.0\n"


def frame(tag, body, eom=True):
    hdr = struct.pack("<BBBxIBxxx", 2, tag, 0xFF ^ tag, len(body), 1 if eom else 0)
    data = hdr + body
    return data + b"\0" * (-len(data) % 4)


def split64(b):
    return [b[i:i + 64] for i in range(0, len(b), 64)]


class Mock:
    """script items: bytes (one bulk-IN packet), ("after", seconds, bytes) (arrives that much later), "timeout"."""

    def __init__(self, clk, script=(), write_mode="ok", write_delay=0.0):
        self.clk, self.script = clk, list(script)
        self.write_mode, self.write_delay = write_mode, write_delay
        self.writes, self.ctrl, self.halts, self.read_timeouts = [], [], [], []

    def write(self, ep, data, timeout=None):
        self.writes.append((ep, bytes(data), timeout))
        if self.write_mode == "never":
            self.clk[0] += timeout / 1000.0
            raise TIMEOUT("write timeout")
        self.clk[0] += self.write_delay
        return len(data)

    def read(self, ep, n, timeout=None):
        self.read_timeouts.append(timeout)
        item = self.script.pop(0) if self.script else "timeout"
        if isinstance(item, tuple):
            _, delay, item = item
            if delay * 1000 > timeout:
                self.clk[0] += timeout / 1000.0
                raise TIMEOUT("timeout")
            self.clk[0] += delay
        if item == "timeout":
            self.clk[0] += timeout / 1000.0
            raise TIMEOUT("timeout")
        return item[:n]

    def ctrl_transfer(self, *a, **k):
        self.ctrl.append(a)
        return b"\x01\x00"

    def clear_halt(self, ep):
        self.halts.append(ep)


def setup(script_fn=lambda tag: [], **kw):
    clk = [0.0]
    t = UsbtmcTransport(device=Mock(clk, **kw))
    t._dev.script = script_fn(t._tag % 255 + 1)  # the tag the patient read will use
    return t, clk


def read(t, clk, deadline_s):
    return t.read_patient(deadline_s, lambda: clk[0])


def untouched(t):
    return t._dev.ctrl == [] and t._dev.halts == []  # no abort, no clear-halt, no control transfer of any kind


def test_silence_returns_none_at_the_deadline_and_recovers_nothing():
    t, clk = setup(lambda tag: ["timeout"])
    assert read(t, clk, 900.0) is None and untouched(t) and clk[0] == 900.0
    assert t._dev.writes[0][2] == 900_000 and t._dev.read_timeouts == [900_000]
    t.close()


@pytest.mark.parametrize("name,script", [
    ("padded 64-byte packets", lambda tag: split64(frame(tag, IDN))),
    ("a zero-length packet first", lambda tag: [b""] + split64(frame(tag, IDN))),
    ("a stale reply (old tag) first", lambda tag: split64(frame((tag - 2) % 255 + 1, b"OLD\n")) + split64(frame(tag, IDN))),
])
def test_a_reply_is_returned_whole(name, script):
    t, clk = setup(script)
    assert read(t, clk, 900.0) == IDN and untouched(t)
    t.close()


def test_a_reply_in_two_transfers_is_joined():
    t, clk = setup(lambda tag: split64(frame(tag, IDN[:30], eom=False)) + split64(frame(tag % 255 + 1, IDN[30:])))
    assert read(t, clk, 900.0) == IDN and untouched(t)
    t.close()


def test_a_stall_mid_reply_raises_and_still_recovers_nothing():
    t, clk = setup(lambda tag: [frame(tag, IDN)[:64], "timeout"])
    with pytest.raises(TransportError, match="stalled"):
        read(t, clk, 900.0)
    assert untouched(t)
    t.close()


def test_the_deadline_never_overshoots_and_every_usb_call_gets_the_time_left():
    # the request write blocks 400 s, then two packets arrive 300 s apart: the second would land at 1000 s, after the 900 s deadline
    t, clk = setup(lambda tag: [("after", 300.0, split64(frame(tag, IDN))[0]), ("after", 300.0, split64(frame(tag, IDN))[1])],
                   write_delay=400.0)
    with pytest.raises(TransportError):
        read(t, clk, 900.0)
    assert clk[0] <= 900.01 and untouched(t)
    assert t._dev.writes[0][2] == 900_000 and t._dev.read_timeouts == [500_000, 200_000]  # the time left, not the whole window
    t.close()


def test_a_request_write_that_alone_outlasts_the_deadline_is_just_silence():
    t, clk = setup(write_delay=400.0)
    assert read(t, clk, 300.0) is None and t._dev.read_timeouts == [] and untouched(t)
    t.close()


def test_the_wrapped_bulk_read_is_restored_afterwards():
    t, clk = setup(lambda tag: ["timeout"])
    read(t, clk, 10.0)
    assert "_bulk" not in t.__dict__
    t.close()


# ------------------------------------------------------------------------------ the patient write
def test_a_write_that_blocks_while_the_unit_is_busy_then_completes():
    t, clk = setup(write_delay=500.0)
    t.write("*IDN?", 1500.0)
    assert t._dev.writes[0][2] == 1_500_000 and clk[0] == 500.0 and untouched(t)
    t.close()


def test_a_write_that_never_completes_is_a_write_timeout_at_the_deadline_with_no_recovery():
    t, clk = setup(write_mode="never")
    with pytest.raises(WriteTimeout):
        t.write("*IDN?", 900.0)
    assert clk[0] == 900.0 and t._dev.writes[0][2] == 900_000 and untouched(t)
    t.close()

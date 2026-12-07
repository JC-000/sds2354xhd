"""A fake pyusb device that speaks USBTMC on the bulk endpoints, backed by any
`responder(command) -> bytes | None` (None means the instrument stays silent,
as this firmware does for unknown queries).

It models the pieces that matter to a host stack:

- an SCPI output queue: replies are queued in order and each REQUEST_DEV_DEP_MSG_IN
  is answered from the head of it, stamped with *that request's* tag. A reply that
  arrives late therefore answers the next request (`late_next=True` makes the next
  query's reply late: it is only queued once a later command has been sent). That is
  NOT what the real instrument does (measured: a reply whose request timed out is
  lost; `lose_next=True` models that), but another firmware might, so both are tested;
- bulk-IN packet semantics: a read returns at most `length` bytes; a transfer
  longer than `length` needs `length` to be a whole number of packets (else libusb
  reports overflow); a transfer that ends exactly on a packet boundary is only
  finished by a zero-length packet, which this device sends only if `zlp=True`
  (otherwise the host's read times out, as it would on a device that omits it).
"""

from __future__ import annotations

import struct

import usb.core


class FakeUsbDevice:
    def __init__(self, responder, *, max_read: int | None = None, packet: int = 512,
                 zlp: bool = False, pad: bool = True, one_packet_reads: bool = False, lose_next: bool = False):
        self.responder = responder
        self.max_read = max_read  # cap bytes returned per read (a slow link)
        self.packet = packet
        self.zlp = zlp
        self.pad = pad
        self.one_packet_reads = one_packet_reads  # measured: a read returns after each full packet
        self.outq: list[bytes] = []  # SCPI output queue
        self.current: bytes | None = None  # message being sent over several transfers
        self.queue: list[dict] = []  # bulk-IN transfers ready to be read
        self.stale: list[bytes] = []  # raw transfers to emit before the real answer
        self.late_next = False
        self.lose_next = lose_next  # the next query's reply is dropped (the host will have timed out)
        self._late: bytes | None = None
        self.writes: list[bytes] = []
        self.reads: list[int] = []
        self.ctrl_calls: list[tuple] = []
        self.halts: list[int] = []
        self.abort_status = bytes([0x01])
        self.check_status = bytes([0x01, 0, 0, 0, 0, 0, 0, 0])
        self.fail_ctrl = False
        self.commands: list[str] = []
        self.request_sizes: list[int] = []

    # -- pyusb-like API
    def write(self, ep, data, timeout=None):
        data = bytes(data)
        self.writes.append(data)
        msg_id, tag, inv, size, attr = struct.unpack("<BBBxIBxxx", data[:12])
        assert inv == 0xFF ^ tag
        if msg_id == 1:
            assert len(data) % 4 == 0, "DEV_DEP_MSG_OUT must be padded to 4 bytes"
            text = data[12:12 + size].decode("ascii")
            assert text.endswith("\n")
            self.commands.append(text.rstrip("\n"))
            if self._late is not None:  # the previous query's reply finally shows up
                self.outq.append(self._late)
                self._late = None
            reply = self.responder(text.rstrip("\n"))
            if reply is not None:
                if self.lose_next:
                    self.lose_next = False
                elif self.late_next:
                    self._late, self.late_next = reply, False
                else:
                    self.outq.append(reply)
        elif msg_id == 2:
            self.request_sizes.append(size)
            for s in self.stale:
                self.queue.append({"data": bytearray(s), "zlp_pending": False})
            self.stale = []
            if self.current is None and self.outq:
                self.current = self.outq.pop(0)
            if self.current is None:
                return len(data)  # nothing to say: the host's read will time out
            chunk, rest = self.current[:size], self.current[size:]
            self.current = rest or None
            eom = 0x01 if not rest else 0x00
            header = struct.pack("<BBBxIBxxx", 2, tag, 0xFF ^ tag, len(chunk), eom)
            padding = b"\0" * (-len(chunk) % 4) if self.pad else b""
            self.queue.append({"data": bytearray(header + chunk + padding), "zlp_pending": False})
        return len(data)

    def read(self, ep, length, timeout=None):
        """libusb semantics: returns once `length` bytes have arrived or a short
        packet (including a zero-length one) ends the transfer. A device packet
        that does not fit in what is left of `length` is an overflow error."""
        self.reads.append(length)
        if not self.queue:
            raise usb.core.USBTimeoutError("Operation timed out", -7, 110)
        length = min(length, self.max_read) if self.max_read else length
        xfer = self.queue[0]
        buf: bytearray = xfer["data"]
        out = bytearray()
        while True:
            if xfer["zlp_pending"] and not buf:
                xfer["zlp_pending"] = False
                self.queue.pop(0)
                return bytes(out)  # the zero-length packet ends it
            pkt = bytes(buf[:self.packet])
            if len(out) + len(pkt) > length:
                raise usb.core.USBError("Overflow: device sent more than the buffer", -8, 75)
            out += pkt
            del buf[:len(pkt)]
            if len(pkt) < self.packet:  # short packet: the transfer is over
                self.queue.pop(0)
                return bytes(out)
            if not buf:  # ended exactly on a packet boundary
                if self.zlp:
                    if len(out) == length:
                        xfer["zlp_pending"] = True  # the ZLP is still in the pipe
                        return bytes(out)
                    self.queue.pop(0)
                    return bytes(out)
                if len(out) == length:
                    self.queue.pop(0)
                    return bytes(out)
                raise usb.core.USBTimeoutError("Operation timed out", -7, 110)  # waiting for a short packet
            if len(out) == length or self.one_packet_reads:
                return bytes(out)

    def ctrl_transfer(self, bmRequestType, bRequest, wValue=0, wIndex=0, data_or_wLength=None, timeout=None):
        self.ctrl_calls.append((bmRequestType, bRequest, wValue, wIndex, data_or_wLength))
        if self.fail_ctrl:
            raise usb.core.USBError("control transfer failed")
        if bRequest == 3:
            return self.abort_status + bytes([wValue])
        if bRequest == 4:
            return self.check_status
        return b""

    def clear_halt(self, ep):
        self.halts.append(ep)

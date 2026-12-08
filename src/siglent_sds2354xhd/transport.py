"""Byte transports for the SDS2354X HD.

`Transport` is the abstract interface the driver uses; `UsbtmcTransport` is a
hand-rolled USBTMC/USB488 implementation over libusb (pyusb). The framing
follows a separate probe client that did work against the instrument (see
docs/protocol-notes.md); this transport itself has only run against the fake
USB device in the tests. A TCP transport can be added by implementing `write`,
`read_message` and `close`.

A cross-process flock is held for as long as a transport is open, so the CLI
and the MCP server never interleave commands on the one instrument.
"""

from __future__ import annotations

import fcntl
import os
import struct
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .blocks import parse_block
from .errors import WriteTimeout, NoReply, TransportError
from .state import lock_path

__all__ = ["Transport", "UsbtmcTransport", "UsbDevice", "NoReply", "TransportError",
           "list_usb", "open_transport", "select_device"]

SIGLENT_VID = 0xF4EC
SDS2000XHD_PID = 0x100C
DEFAULT_TIMEOUT_S = 5.0
DEFAULT_MAX_TRANSFER = 64 * 1024  # bytes asked for per REQUEST_DEV_DEP_MSG_IN
DEFAULT_MAX_MESSAGE = 256 * 1024 * 1024  # refuse to buffer more than this

# USBTMC message IDs (USBTMC 1.0, table 2)
_DEV_DEP_MSG_OUT = 1
_REQUEST_DEV_DEP_MSG_IN = 2
_HEADER = 12

# class-specific control requests (USBTMC 1.0, table 15)
_INITIATE_ABORT_BULK_IN = 3
_CHECK_ABORT_BULK_IN_STATUS = 4
_STATUS_SUCCESS = 0x01
_STATUS_PENDING = 0x02


class _Stalled(Exception):
    """A timeout after the reply had started."""


@dataclass
class UsbDevice:
    serial: str
    bus: int
    address: int
    product: str


def _backend():
    import libusb_package

    return libusb_package.get_libusb1_backend()


def _clean(s: str | None) -> str:
    return (s or "").replace("\x00", "").strip()


def list_usb() -> list[UsbDevice]:
    """SDS2000X HD scopes on USB, without opening or claiming any."""
    import usb.core

    found = []
    for dev in usb.core.find(find_all=True, idVendor=SIGLENT_VID, idProduct=SDS2000XHD_PID,
                             backend=_backend()):
        try:
            serial, product = _clean(dev.serial_number), _clean(dev.product)
        except (ValueError, usb.core.USBError):
            serial, product = "", ""
        found.append(UsbDevice(serial, dev.bus, dev.address, product))
    return found


def select_device(devs: list[UsbDevice], serial: str | None) -> UsbDevice:
    """Pick the scope to open: the one with `serial`, or the only one. Several
    matches without a serial are refused rather than guessed."""
    if serial:
        devs = [d for d in devs if d.serial == serial]
        if not devs:
            raise TransportError(f"no SDS2354X HD with USB serial {serial!r} on USB "
                                 "(run `sds2354xhd devices`)")
        return devs[0]
    if not devs:
        raise TransportError("no Siglent SDS2000X HD scope found on USB")
    if len(devs) > 1:
        raise TransportError("several scopes on USB: set SDS2354XHD_SERIAL to one of "
                             + ", ".join(d.serial or "?" for d in devs))
    return devs[0]


class _FileLock:
    """One lock for the scope at a fixed path ($SDS2354XHD_LOCK, default
    /tmp/sds2354xhd.lock) so processes with different temp directories still
    exclude each other."""

    def __init__(self, timeout: float):
        self.path = Path(lock_path())  # one normalisation, shared with the settle state (state.py)
        self.timeout = timeout
        self._fd: int | None = None

    def acquire(self) -> None:
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o666)
        except OSError as e:
            raise TransportError(f"cannot open the lock file {self.path} ({e.strerror}): another "
                                 "user may own it, or it is a symlink; set SDS2354XHD_LOCK to a "
                                 "path you can write") from e
        try:
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._fd = fd
                    return
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise TransportError(f"the scope is in use by another process (lock {self.path})") from None
                    time.sleep(0.05)
        except BaseException:
            os.close(fd)
            self._fd = None
            raise

    def release(self) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


class Transport(ABC):
    """Sends command lines and reads whole reply messages."""

    name = "transport"

    @abstractmethod
    def write(self, command: str | bytes, timeout: float | None = None) -> None:
        """Send one command (a newline is appended if missing)."""

    @abstractmethod
    def read_message(self, timeout: float | None = None) -> bytes:
        """Read one complete reply message, unmodified (terminators included).
        Raises NoReply if nothing arrives within `timeout` seconds."""

    @abstractmethod
    def close(self) -> None:
        """Release the instrument and the lock."""

    def read_patient(self, timeout: float, clock: Callable[[], float] = time.monotonic) -> bytes | None:
        """Wait up to `timeout` seconds in TOTAL for one reply from a scope that may be busy (self-calibration). Silence returns None
        and sends NOTHING else: no abort, no clear-halt, no device clear. The time left is recomputed before every USB call, so the
        deadline cannot overshoot. A USB write timeout or a stalled transfer still raises. Transports that cannot do this raise."""
        raise TransportError(f"{self.name}: a patient read is not supported")

    def query_bytes(self, command: str, timeout: float | None = None) -> bytes:
        self.write(command, timeout)
        return self.read_message(timeout)

    def query(self, command: str, timeout: float | None = None) -> str:
        """A text query: the reply decoded and stripped of surrounding whitespace."""
        return self.query_bytes(command, timeout).decode("ascii", errors="replace").strip()

    def query_block(self, command: str, timeout: float | None = None) -> bytes:
        """A binary-block query: the payload, by the declared length."""
        return parse_block(self.query_bytes(command, timeout)).payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class UsbtmcTransport(Transport):
    """USBTMC (class FE/03/01, USB488) over the bulk endpoints.

    Writes are DEV_DEP_MSG_OUT with EOM; reads loop REQUEST_DEV_DEP_MSG_IN until
    the EOM bit is set, checking the tag of every reply, and keep reading bulk
    packets until the transfer size in the header is satisfied. A query that
    times out (this firmware is silent on unknown queries) is followed by a
    USBTMC INITIATE_ABORT_BULK_IN and clear_halt on both bulk endpoints, so the
    next command starts clean.

    `device` may be given to inject an already-open pyusb-like device (tests)."""

    def __init__(self, serial: str | None = None, timeout: float = DEFAULT_TIMEOUT_S,
                 lock_timeout: float = 10.0, max_transfer: int = DEFAULT_MAX_TRANSFER,
                 max_message: int = DEFAULT_MAX_MESSAGE, device=None):
        import usb.core
        import usb.util

        self._usbcore, self._util = usb.core, usb.util
        self.timeout = timeout
        self.max_transfer = max_transfer
        self.max_message = max_message
        self._tag = 0
        self._last_in_tag: int | None = None
        self.last_transfer: tuple[int, int] | None = None
        self._ifnum = 0
        self._ep_out, self._ep_in = 0x01, 0x81
        self._mps = 64  # measured: 64-byte bulk-IN packets (a descriptor that says more is used when opening)
        self._lock = _FileLock(lock_timeout)
        self._lock.acquire()
        try:
            if device is not None:
                self._dev = device
                self.serial = ""
            else:
                self._open(serial)
        except Exception as e:
            self._lock.release()
            if isinstance(e, TransportError):
                raise
            raise TransportError(f"cannot open the scope on USB: {e}") from e
        self.name = f"usb:{self.serial}" if self.serial else "usb"

    # -- opening ---------------------------------------------------------
    def _open(self, serial: str | None) -> None:
        usb = self._usbcore
        chosen = select_device(list_usb(), serial)
        self.serial = chosen.serial
        dev = usb.find(idVendor=SIGLENT_VID, idProduct=SDS2000XHD_PID, backend=_backend(),
                       custom_match=lambda d: _clean(d.serial_number) == chosen.serial)
        if dev is None:
            raise TransportError("the scope disappeared from USB")
        try:
            dev.get_active_configuration()
        except usb.USBError:
            dev.set_configuration()  # only when unconfigured: on Linux it is a light device reset
        intf = None
        for i in dev.get_active_configuration():
            if i.bInterfaceClass == 0xFE and i.bInterfaceSubClass == 3:
                intf = i
                break
        if intf is None:
            raise TransportError("the scope has no USBTMC interface")
        self._ifnum = intf.bInterfaceNumber
        for e in intf:
            kind = e.bmAttributes & 3
            if kind == 2 and not e.bEndpointAddress & 0x80:
                self._ep_out = e.bEndpointAddress
            elif kind == 2:
                self._ep_in = e.bEndpointAddress
                # 64 on the instrument (measured: bulk reads come back one 64-byte packet
                # at a time), also on a high-speed link where 512 would be usual
                self._mps = max(e.wMaxPacketSize, 64)
        if sys.platform.startswith("linux"):
            try:
                if dev.is_kernel_driver_active(self._ifnum):
                    dev.detach_kernel_driver(self._ifnum)
            except (usb.USBError, NotImplementedError):
                pass  # claim_interface reports the real problem
        self._util.claim_interface(dev, self._ifnum)
        self._dev = dev

    # -- helpers ---------------------------------------------------------
    def _next_tag(self) -> int:
        self._tag = self._tag % 255 + 1
        return self._tag

    def _ms(self, timeout: float | None) -> int:
        return int((self.timeout if timeout is None else timeout) * 1000)

    # -- Transport -------------------------------------------------------
    def write(self, command: str | bytes, timeout: float | None = None) -> None:
        data = command.encode("ascii") if isinstance(command, str) else bytes(command)
        if not data.endswith(b"\n"):
            data += b"\n"
        tag = self._next_tag()
        header = struct.pack("<BBBxIBxxx", _DEV_DEP_MSG_OUT, tag, 0xFF ^ tag, len(data), 0x01)
        pad = b"\0" * (-len(data) % 4)
        try:
            self._dev.write(self._ep_out, header + data + pad, timeout=self._ms(timeout))
        except self._usbcore.USBTimeoutError as e:
            raise WriteTimeout(f"USB write timed out: {e}") from e
        except self._usbcore.USBError as e:
            raise TransportError(f"USB write failed: {e}") from e

    def read_message(self, timeout: float | None = None) -> bytes:
        t = self._ms(timeout)
        usberr = self._usbcore.USBError
        out = bytearray()
        while True:
            tag = self._next_tag()
            req = struct.pack("<BBBxIBBxx", _REQUEST_DEV_DEP_MSG_IN, tag, 0xFF ^ tag,
                              self.max_transfer, 0, 0)
            self._last_in_tag = tag
            try:
                self._dev.write(self._ep_out, req, timeout=t)
            except self._usbcore.USBTimeoutError as e:
                raise WriteTimeout(f"USB write timed out: {e}") from e
            except usberr as e:
                raise TransportError(f"USB write failed: {e}") from e
            try:
                body, eom = self._read_transfer(tag, t)
            except _Stalled as e:
                self._recover()
                raise TransportError(f"USB transfer stalled mid-reply: {e}") from e
            except self._usbcore.USBTimeoutError as e:
                self._recover()
                raise NoReply("no reply from the scope (timed out)") from e
            except usberr as e:
                raise TransportError(f"USB read failed: {e}") from e
            out += body
            if eom:
                return bytes(out)
            if len(out) > self.max_message:
                raise TransportError(f"reply larger than {self.max_message} bytes")

    def read_patient(self, timeout: float, clock: Callable[[], float] = time.monotonic) -> bytes | None:
        """See `Transport.read_patient`. ONE request, then wait; `_read_transfer` passes one timeout to every packet, so `_bulk` is
        wrapped for the duration to hand it the time that is really left. Deliberately never calls `_recover()`: aborting a pending
        request on a busy scope is the recovery ladder this path exists to avoid."""
        deadline = clock() + timeout
        usb = self._usbcore
        orig = self._bulk

        def left_ms() -> int:
            ms = int((deadline - clock()) * 1000)
            if ms < 1:
                raise usb.USBTimeoutError("deadline reached")
            return ms

        self._bulk = lambda n, t: orig(n, left_ms())
        out = bytearray()
        try:
            while True:
                if deadline - clock() <= 0:
                    return None
                tag = self._next_tag()
                req = struct.pack("<BBBxIBBxx", _REQUEST_DEV_DEP_MSG_IN, tag, 0xFF ^ tag, self.max_transfer, 0, 0)
                self._last_in_tag = tag
                try:
                    self._dev.write(self._ep_out, req, timeout=left_ms())
                except usb.USBTimeoutError as e:
                    if deadline - clock() <= 0:
                        return None
                    raise WriteTimeout(f"USB write timed out: {e}") from e
                except usb.USBError as e:
                    raise TransportError(f"USB write failed: {e}") from e
                try:
                    body, eom = self._read_transfer(tag, left_ms())
                except usb.USBTimeoutError:
                    if out:
                        raise TransportError("the reply stopped half way") from None
                    return None  # silent: nothing aborted, nothing cleared
                except _Stalled as e:
                    raise TransportError(f"USB transfer stalled mid-reply: {e}") from e
                except usb.USBError as e:
                    raise TransportError(f"USB read failed: {e}") from e
                out += body
                if eom:
                    return bytes(out)
                if len(out) > self.max_message:
                    raise TransportError(f"reply larger than {self.max_message} bytes")
        finally:
            self.__dict__.pop("_bulk", None)

    def _bulk(self, n: int, t: int) -> bytes:
        return bytes(self._dev.read(self._ep_in, n, timeout=t))

    def _read_transfer(self, tag: int, t: int) -> tuple[bytes, bool]:
        """One bulk-IN transfer: header, then the data it declares.

        The declared size is authoritative. A bulk read may return fewer bytes than
        the transfer holds (measured on the instrument: the first read of a 74-byte
        `*IDN?` reply returned 64 bytes and the rest came with the next read), so a
        short read is NOT the end of the transfer: reading goes on, in whole packets
        (an exact multiple of the packet size needs no zero-length packet), until
        `12 + size` bytes are in. Alignment padding after the data is tolerated if it
        arrives in the same read and never waited for. Zero-length packets are
        skipped. Replies to older requests are read to their end and dropped. A
        timeout before anything arrived is "no reply"; after the header it is a
        stalled transfer."""
        mps = self._mps
        stale = 0
        junk = 0
        while True:
            buf = bytearray()
            empties = 0
            while True:
                while len(buf) < _HEADER:
                    chunk = self._bulk(mps, t)  # a timeout here is "no reply"
                    if not chunk:
                        empties += 1  # a zero-length packet
                        if empties > 8:
                            raise TransportError("only zero-length packets where a reply was expected")
                        continue
                    buf += chunk
                off = self._find_header(buf)
                if off is not None:
                    del buf[:off]  # bytes before a valid header (alignment padding or the tail of a
                    break          # transfer that was abandoned earlier) are dropped
                # No header yet: this is the tail of a transfer abandoned earlier (a killed read).
                # Keep skipping it, bounded by bytes (not packets): a tail can be a whole 64 KiB transfer.
                junk += len(buf) - (_HEADER - 1 if len(buf) >= _HEADER else 0)
                if junk > 4 * self.max_transfer:
                    raise TransportError("no valid USBTMC header in the bulk-IN data (out of step)")
                buf = bytearray(buf[-(_HEADER - 1):]) if len(buf) >= _HEADER else buf
            while len(buf) < _HEADER:  # a header found near the end of the chunk
                buf += self._bulk(mps, t)
            msg_id, btag, inv, size, attr = struct.unpack("<BBBxIBxxx", bytes(buf[:_HEADER]))
            want = _HEADER + size
            while len(buf) < want:
                need = want - len(buf)
                try:
                    chunk = self._bulk(need + (-need % mps), t)
                except self._usbcore.USBTimeoutError as e:
                    raise _Stalled(str(e)) from e
                if not chunk:
                    empties += 1
                    if empties > 8:
                        raise _Stalled("only zero-length packets")
                    continue
                buf += chunk
            self.last_transfer = (len(buf), want)  # bytes received, declared (the difference is padding)
            if msg_id == _REQUEST_DEV_DEP_MSG_IN and btag == tag and inv == 0xFF ^ tag:
                return bytes(buf[_HEADER:want]), bool(attr & 0x01)
            stale += 1  # a late answer to an earlier request: dropped whole
            if stale > 4:
                raise TransportError(f"USBTMC replies out of step (tag {btag}, wanted {tag})")

    def _find_header(self, buf: bytearray) -> int | None:
        """Offset of a plausible DEV_DEP_MSG_IN header in `buf`, preferring one that carries the tag
        being waited for; None if there is none. Near the start (offsets below 16: alignment padding,
        a late answer to an older request) any plausible tag is accepted; deeper in the buffer (the
        tail of an abandoned transfer being skipped) only the tag being waited for, so that sample
        bytes cannot pass for a header."""
        best = None
        for off in range(0, max(0, len(buf) - _HEADER + 1)):
            msg_id, btag, inv, size = buf[off], buf[off + 1], buf[off + 2], struct.unpack_from("<I", buf, off + 4)[0]
            if msg_id == _REQUEST_DEV_DEP_MSG_IN and inv == 0xFF ^ btag and 1 <= btag and size <= self.max_transfer + 16 \
                    and buf[off + 3] == 0:
                if btag == self._last_in_tag:
                    return off
                if best is None and off < 16:
                    best = off
        return best

    def _ctrl(self, request: int, value: int, index: int, length: int) -> bytes:
        # 0xA2: device-to-host, class request, endpoint recipient (the form that worked for the probe client; this code has not run on the instrument)
        return bytes(self._dev.ctrl_transfer(0xA2, request, value, index, length, timeout=2000))

    def _recover(self) -> None:
        """After a timed-out read: abort the pending bulk-IN request and clear
        the endpoints. Best effort; failures are ignored because the next
        command reports a dead link on its own."""
        usberr = self._usbcore.USBError
        tag = self._last_in_tag
        if tag is not None:
            try:
                r = self._ctrl(_INITIATE_ABORT_BULK_IN, tag, self._ep_in, 2)
                if r and r[0] == _STATUS_SUCCESS:
                    for _ in range(20):
                        st = self._ctrl(_CHECK_ABORT_BULK_IN_STATUS, 0, self._ep_in, 8)
                        if st and st[0] == _STATUS_PENDING:
                            time.sleep(0.05)
                        elif st and st[0] == _STATUS_SUCCESS and len(st) > 1 and st[1] & 1:
                            # the device still has data for the aborted request: drain it
                            try:
                                self._dev.read(self._ep_in, self.max_transfer + 512, timeout=300)
                            except usberr:
                                pass
                        else:
                            break
            except usberr:
                pass
        for ep in (self._ep_in, self._ep_out):
            try:
                self._dev.clear_halt(ep)
            except usberr:
                pass

    @property
    def holds_lock(self) -> bool:
        """True while this transport holds the cross-process scope lock (the settle state is only written then)."""
        return self._lock._fd is not None

    def close(self) -> None:
        try:
            self._util.release_interface(self._dev, self._ifnum)
            self._util.dispose_resources(self._dev)
        except Exception:
            pass
        finally:
            self._lock.release()


def open_transport(serial: str | None = None, lock_timeout: float = 10.0,
                   timeout: float = DEFAULT_TIMEOUT_S) -> Transport:
    """Open the scope: the given USB serial, else $SDS2354XHD_SERIAL, else the
    only SDS2000X HD on USB."""
    serial = serial or os.environ.get("SDS2354XHD_SERIAL") or None
    return UsbtmcTransport(serial, timeout=timeout, lock_timeout=lock_timeout)

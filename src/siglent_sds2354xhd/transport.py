"""Byte transports for the SDS2354X HD.

`Transport` is the abstract interface the driver uses; `UsbtmcTransport` is a
hand-rolled USBTMC/USB488 implementation over libusb (pyusb). The framing
follows a separate probe client that did work against the instrument (see
docs/protocol-notes.md); this transport itself has only run against the fake
USB device in the tests. `SocketTransport` carries the same SCPI over a TCP socket
(the scope's LAN port 5025); it rests on the 2026-12-10 probe (docs/protocol-notes.md,
"LAN socket") and has only run against a fake server on 127.0.0.1.

A cross-process flock is held for as long as a transport is open, so the CLI
and the MCP server never interleave commands on the one instrument, whichever
transport each of them uses.
"""

from __future__ import annotations

import fcntl
import os
import re
import socket
import struct
import sys
import threading
import time
import warnings
import zlib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import discovery, signals
from .blocks import PNG_MAGIC, parse_block
from .errors import (DecodeResultIncomplete, IdentityMismatch, LanConnectError, LanSilent, WriteTimeout, NoReply, NotAllowed,
                     ScopeNotFound, TransportError)
from .state import lock_path

__all__ = ["Transport", "UsbtmcTransport", "SocketTransport", "UsbDevice", "NoReply", "TransportError",
           "DEFAULT_LAN_PORT", "TRANSPORT_MODES", "list_usb", "open_transport", "resolve_mode", "select_device",
           "take_selection", "usb_hint"]

TRANSPORT_MODES = ("auto", "usb", "lan")

SIGLENT_VID = 0xF4EC
SDS2000XHD_PID = 0x100C
DEFAULT_LAN_PORT = 5025  # the scope's raw SCPI socket (observed 2026-12-10)
DEFAULT_TIMEOUT_S = 5.0
# The first exchange of a LAN session waits at least this long (whatever the per-query timeout is): after a close with a slow reply
# pending (a screenshot render) the new connection is accepted at once but served only when the unit has finished the old work: the
# first reply came 1.4 s late in 4 trials and 2.4 s late in 1 (live probe 2026-12-10). The render is the one slow command tried.
FIRST_EXCHANGE_S = 5.0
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
    lan = False  # informational (tests, callers): True only for the TCP transport. The code that must tell it apart reads `.name == "lan"`
    # Does a reply that arrives AFTER its request timed out stay in the stream and answer the next read? USB: no (the driver aborts the
    # pending request and the late reply is dropped, measured). TCP: yes, nothing drops it. `Scope` sends a sentinel once, and waits the
    # whole budget, where this is True (`_wait_for`).
    keeps_late_replies = False
    # Set by a transport that keeps late replies when the stream may hold a reply nobody is waiting for (a missed reply, an interrupted
    # read, bytes that arrived unasked). While it is set `Scope` re-aligns with its two-token `*ESE` sentinel before it sends anything else
    # (`Scope._realign`), or ends the session. Always False on USB.
    stream_suspect = False

    def abandon(self, reason: str) -> None:
        """End the session's link without the caller's cooperation (the stream cannot be re-aligned). USB: nothing to do, it never gets here."""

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

    def query_lf_result(self, command: str, timeout: float | None = None) -> str:
        """The serial-decode result query (`:DECode:BUS<n>:RESult?`, the one reply with line feeds inside it and no length header): the
        reply decoded and stripped, exactly as `query` returns it. Over USB the reply is one message, so this IS `query`; only the socket
        transport needs its own way to find the end (`SocketTransport.query_lf_result`)."""
        return self.query(command, timeout)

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
                 max_message: int = DEFAULT_MAX_MESSAGE, device=None, lock: "_FileLock | None" = None):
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
        self._lock = lock or _FileLock(lock_timeout)  # `lock`: already held by the caller, who releases it if this fails
        if lock is None:
            self._lock.acquire()
        try:
            if device is not None:
                self._dev = device
                self.serial = ""
            else:
                self._open(serial)
        except Exception as e:
            if lock is None:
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


_LF = b"\n"
_MODEL = "SDS2354XHD"  # the *IDN? model field with the space removed
# The one query whose reply has LF inside it and no length header (the decode result, rows separated by LF, one message over USB):
# over a socket nothing in the reply tells its end from the end of a row (the populated CAN reply ends with ONE LF, like every row
# separator). `write()` / `query()` / `query_bytes()` therefore refuse it on a socket, in any spelling of the header from `DEC`; the
# one way to send it is `SocketTransport.query_lf_result` (a sentinel `*IDN?` behind it, see there).
_LF_INSIDE_REPLY = re.compile(r"\s*:?DEC(?:ODE|OD|O)?\s*:\s*BUS\d*\s*:\s*RES(?:ULT|UL|U)?\s*\?", re.IGNORECASE)
# The sentinel of that path: the exact text of the session's own identity query, written by `query_lf_result` itself and never through
# `Scope._send` / `Scope.query` (whose "no `?`" and "one line" rules stay as they are).
_SENTINEL_QUERY = b"*IDN?"


def is_decode_result_query(text: str) -> bool:
    """Is `text` the serial-decode result query (any spelling of its header)? The only query `query_lf_result` accepts. One printable ASCII
    line: a control character (an embedded LF) or a non-ASCII character is refused, whatever the header regex lets between its parts."""
    text = text.strip()
    return text.isascii() and text.isprintable() and bool(_LF_INSIDE_REPLY.fullmatch(text))


# `:WAV:DATA?` in any spelling the driver or the raw path could send: the one reply observed with two LF after its block
_DATA_QUERY = re.compile(r"\s*:?WAV(?:EFORM|EFOR|EFO|EF|E)?\s*:\s*DATA\s*\?", re.IGNORECASE)


class _Malformed(Exception):
    """Internal: the bytes on the socket do not have a shape this transport knows."""


class SocketTransport(Transport):
    """Raw SCPI over a TCP socket (the scope's port 5025), as observed on 2026-12-10 (docs/protocol-notes.md, "LAN socket"):
    a command is one LF-terminated line sent in one write, no banner, sets give no reply, a text reply ends with one LF, a
    `#<n><digits>` block is its declared length plus LF (and, for `:WAV:DATA?`, a second LF), the screenshot is a raw PNG plus
    one LF. TCP has no end-of-message, so the end of every reply is found from the reply itself and never by waiting for quiet:
    text up to its LF, a block by its declared length, a PNG by walking its chunks to IEND (each CRC checked) and then the LF.
    Anything else, or a reply that stops half way (nothing for `timeout` seconds after it started), is an error and CLOSES the
    socket: a half-read stream cannot be trusted and there is no abort over TCP. Nothing is retried and nothing reconnects.

    The scope serves one TCP client at a time and queues the others silently, so the same cross-process file lock as USB is
    taken BEFORE connecting, and `*IDN?` is the first exchange: it must identify an SDS2354X HD (and match the configured serial
    if there is one) or the connection is closed and refused. Silence on that first exchange is reported as such and closes
    the socket; silence later is the `Scope`'s business (liveness check, latch), exactly as on USB."""

    lan = True
    keeps_late_replies = True  # TCP keeps a reply that comes after its request timed out: it answers the next read (R49-1)
    MAX_LINE = 64 * 1024  # a text reply is bounded: the only long LF-free text, the decode result, has its own path (`query_lf_result`)
    # The most a decode result plus its sentinel may add up to before `query_lf_result` gives up. The largest reply seen was 9226 bytes
    # (I2S, 560 rows, 2026-12-11; the next 2721 bytes, bus 2 UART); 32 KiB is 3.5 times that, above the 20000 characters the tool can hand back
    # (`max_chars`), and half of MAX_LINE, so a runaway stream is cut early. A reply that would not fit is an error, never a cut result.
    MAX_RESULT = 32 * 1024

    def __init__(self, host: str, port: int = DEFAULT_LAN_PORT, serial: str | None = None, timeout: float = DEFAULT_TIMEOUT_S,
                 lock_timeout: float = 10.0, max_message: int = DEFAULT_MAX_MESSAGE,
                 after_lock: Callable[[], None] | None = None, lock: "_FileLock | None" = None):
        if not isinstance(host, str) or not host or any(c.isspace() or ord(c) < 32 for c in host):
            raise TransportError("the LAN host must be a host name or an address, without spaces")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise TransportError("the LAN port must be a number from 1 to 65535")
        self.timeout = timeout
        self.max_message = max_message
        self.name = "lan"  # no address in the name: it is shown in tool results
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._skip_lf = False  # a `:WAV:DATA?` block was followed by ONE LF so far: its second one may still arrive
        self._closed_why: str | None = None
        self._awaiting = False  # a query was written and its reply not yet read
        self._data_query = False  # the query written last is `:WAV:DATA?` (the one reply observed with two LF)
        self._suspect = False  # a reply may be on its way (or here) that nobody waits for any more
        self._idn_line: bytes | None = None  # the identity line this session received at connect, without its LF: the result sentinel
        self._lock = lock or _FileLock(lock_timeout)  # `lock`: already held by the caller, who releases it if this fails
        if lock is None:
            self._lock.acquire()  # BEFORE the connect: the scope serves one client, so nobody else may be connected from here
        try:
            if after_lock is not None:
                after_lock()  # whatever must be checked under the lock and BEFORE anything is sent (connect(): the self-cal gate)
            self._connect(host, port)
            self._identify(serial)
        except BaseException:
            self._close_socket("the connection failed")
            if lock is None:
                self._lock.release()
            raise

    # -- opening ---------------------------------------------------------
    def _connect(self, host: str, port: int) -> None:
        # The name lookup has its own bound (`discovery.lookup`: this session's timeout, at least `HOST_LOOKUP_S`); the connect
        # timeout bounds each attempt on each address after it.
        try:
            addresses = discovery.lookup(host, port, max(self.timeout, discovery.HOST_LOOKUP_S))
            for i, address in enumerate(addresses):
                try:
                    sock = socket.create_connection((address, port), timeout=self.timeout)
                    break
                except OSError:
                    if i == len(addresses) - 1:
                        raise
        except OSError as e:
            raise LanConnectError(f"cannot connect to the scope over LAN (port {port}): "
                                  f"{e.strerror or str(e) or type(e).__name__}") from e
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass  # harmless either way (observed)
        self._sock = sock

    def _identify(self, serial: str | None) -> None:
        """The first exchange of the session: `*IDN?`, before anything else is sent. Refuses a reply that is not an SDS2354X HD
        (or whose serial differs from the configured one); never shows a serial number."""
        self.write("*IDN?")
        try:
            raw = self.read_message(max(self.timeout, FIRST_EXCHANGE_S))
        except NoReply:
            self._close_socket("no reply to the first query")
            raise LanSilent("no reply: another network client may hold the scope's SCPI port (it serves one client at a time "
                            "and leaves the others waiting), or the unit may still be finishing a previous connection's work "
                            "(a screenshot render delayed the first reply of the next connection by 1.4 to 2.4 s), or the unit is "
                            "not answering. The socket was closed and nothing was retried.") from None
        text = raw.decode("ascii", errors="replace").strip()
        parts = [p.strip() for p in text.split(",")]
        if len(parts) < 4 or "siglent" not in parts[0].lower() or parts[1].replace(" ", "").upper() != _MODEL:
            model = parts[1][:40] if len(parts) >= 4 else "no model field"
            self._close_socket("the instrument is not an SDS2354X HD")
            raise IdentityMismatch(f"the instrument on the LAN port does not identify as a Siglent SDS2354X HD ({model!r}): the "
                                 "connection was closed and nothing else was sent")
        if serial and parts[2] != serial:
            self._close_socket("the serial does not match")
            raise IdentityMismatch("the serial number in the scope's *IDN? reply does not match the configured serial "
                                 "(SDS2354XHD_SERIAL or --serial): the connection was closed and nothing else was sent")
        self._idn_line = raw[:-1] if raw.endswith(_LF) else raw  # kept byte for byte: `query_lf_result` looks for exactly this line

    # -- helpers ---------------------------------------------------------
    @property
    def holds_lock(self) -> bool:
        """True while this transport holds the cross-process scope lock (the settle state is only written then)."""
        return self._lock._fd is not None

    @property
    def stream_suspect(self) -> bool:
        """True when a reply may be in the stream that nobody is waiting for: a query that got no reply in time (its reply is NOT lost
        over TCP, it can still arrive), a read that was interrupted, or bytes that arrived unasked (looked for here, without waiting).
        The `Scope` re-aligns with its two-token `*ESE` sentinel before it sends anything else while this is True."""
        return self._suspect or self._unasked()

    @stream_suspect.setter
    def stream_suspect(self, value: bool) -> None:
        self._suspect = bool(value)

    def _unasked(self) -> bool:
        """Any bytes waiting that no query asked for? (A lone LF owed by the block before is not one.)"""
        sock = self._sock
        if sock is None or self._awaiting:
            return False
        try:
            sock.settimeout(0.0)
            chunk = sock.recv(262144)
        except (BlockingIOError, socket.timeout, InterruptedError):
            chunk = b""
        except OSError:
            return False  # a dead socket is reported by the next write or read
        self._buf += chunk
        if self._skip_lf and self._buf[:1] == _LF:
            del self._buf[:1]
            self._skip_lf = False
        return bool(self._buf)

    def abandon(self, reason: str) -> None:
        """The stream cannot be shown to be in step: close the socket (the lock goes with `close()`, at the session's end)."""
        self._close_socket(reason)

    def _close_socket(self, why: str) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            self._closed_why = why
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self._buf.clear()

    def _require_open(self) -> socket.socket:
        if self._sock is None:
            raise TransportError(f"the LAN connection is closed ({self._closed_why or 'closed'}): nothing was sent. There is no "
                                 "abort over TCP and nothing reconnects by itself; open a new session")
        return self._sock

    def _t(self, timeout: float | None) -> float:
        return self.timeout if timeout is None else timeout

    def _more(self, t: float) -> bool:
        """Wait up to `t` seconds for more bytes. True: some were added. False: nothing came in time. Raises on a closed or
        failed socket (and closes it)."""
        sock = self._require_open()
        sock.settimeout(max(t, 0.001))
        try:
            chunk = sock.recv(262144)
        except socket.timeout:
            return False
        except OSError as e:
            self._close_socket(f"read failed: {e.strerror or type(e).__name__}")
            raise TransportError(f"LAN read failed ({e.strerror or type(e).__name__}): the socket was closed") from e
        if not chunk:
            self._close_socket("the scope closed the connection")
            raise TransportError("the scope closed the LAN connection: the socket was closed")
        self._buf += chunk
        return True

    def _fill(self, n: int, t: int | float) -> None:
        """Mid-reply: wait until `n` bytes are buffered. Nothing for `t` seconds is a half-read reply: the socket is closed."""
        while len(self._buf) < n:
            if n > self.max_message + 64:
                raise _Malformed(f"reply larger than {self.max_message} bytes")
            if not self._more(t):
                have = len(self._buf)
                self._close_socket("the reply stopped half way")
                raise TransportError(f"the LAN reply stopped half way (nothing for {t:g} s after {have} bytes): the "
                                     "socket was closed, because a half-read stream cannot be trusted and TCP has no abort. "
                                     "Open a new session")

    # -- Transport -------------------------------------------------------
    def write(self, command: str | bytes, timeout: float | None = None) -> None:
        data = command.encode("ascii") if isinstance(command, str) else bytes(command)
        if not data.endswith(_LF):
            data += _LF  # without the LF the scope waits and never runs the command (observed)
        if _LF_INSIDE_REPLY.match(data.decode("ascii", errors="replace")):
            raise NotAllowed("refused over the LAN, nothing was sent: the serial-decode result is one reply with line feeds inside it and "
                             "no length header, and a socket has no end-of-message. It is read only through its own path "
                             "(`query_lf_result`: a sentinel `*IDN?` behind it), which the driver opens for the bus and protocols "
                             "observed that way and for nothing else; the rest is read over USB (docs/protocol-notes.md, \"LAN socket\")")
        self._require_open()
        text = data.decode("ascii", errors="replace")
        self._awaiting = "?" in text  # a reply is owed: if it does not come in time it may still arrive (stream_suspect)
        self._data_query = bool(_DATA_QUERY.match(text))
        self._transmit(data, timeout)

    def _transmit(self, data: bytes, timeout: float | None) -> None:
        """The one place bytes are written to the socket (`write()` and `query_lf_result()`): all of `data` in one `sendall`."""
        sock = self._require_open()
        sock.settimeout(max(self._t(timeout), 0.001))
        try:
            sock.sendall(data)  # the whole command in one write
        except socket.timeout:
            self._close_socket("a write timed out")
            raise TransportError("the LAN write timed out: the socket was closed and nothing was retried") from None
        except OSError as e:
            self._close_socket(f"write failed: {e.strerror or type(e).__name__}")
            raise TransportError(f"LAN write failed ({e.strerror or type(e).__name__}): the socket was closed") from e

    def query_lf_result(self, command: str, timeout: float | None = None) -> str:
        """The serial-decode result over a socket, ended by a sentinel (observed 2026-12-11, one unit, bus 1, UART / I2C / SPI / CAN, 200 of 200
        trials: an `*IDN?` sent right behind the result query, as a separate write or in the same write, was answered after the complete
        result, as the next bytes in the stream; the LAN reply was byte-identical to the USB reply, 10 of 10 per case).

        THE ONE NAMED PATH for this: the sentinel is written HERE, in one write with the query (`<query> LF *IDN? LF`), and nowhere else; it does
        not go through `Scope._send` or `Scope.query`, so none of their rules (no `?` in a write, one line, no `;`) is loosened for it. Only the
        decode result query is accepted. The reply is complete when the buffer ENDS with LF + the exact identity line this session
        received at connect + LF; the result is everything before that identity line (its own closing LF kept: the same bytes the USB
        message carries), decoded and stripped as `query` does, so both transports return the same text for the same bytes.

        Not complete, and never returned as if it were: the total time (`timeout`, from the write) runs out without the sentinel, or more than
        `MAX_RESULT` bytes of result arrive (the same whatever the segments), or the peer closes or the read fails mid-reply, or the read is
        interrupted. In EVERY such case the socket is CLOSED right there and `DecodeResultIncomplete` is raised (an interrupt is re-raised as it
        is, after the close). There is no re-alignment after a failed result read: a late result is many lines (rows can look like block headers,
        and a re-alignment reads only a few strays), so the stream cannot be shown to be in step again. The error is a `ScopeError`, not a
        `TransportError` (the unit may be answering well: it is not a link failure and is not counted toward the MCP "not answering" latch). The
        next call opens a new connection (the MCP server does that for every tool call; a library user opens a new session).

        STATED LIMIT: nothing marks the end of the result itself (the populated CAN reply ends with one LF, like every row separator), so a result
        whose last row IS the identity line cannot be told from the sentinel, and an identity line inside a result followed by more rows would end
        it early. No guard is added for that beyond requiring the sentinel to be the final bytes. An EMPTY reply (no bytes before the sentinel) was
        never observed (the empty tables seen were a header line and LF LF) and is not accepted as complete."""
        if not is_decode_result_query(command):
            raise NotAllowed("refused, nothing was sent: query_lf_result reads only the serial-decode result (`:DECode:BUS<n>:RESult?`)")
        idn = self._idn_line
        if not idn or _LF in idn:
            raise NotAllowed("refused, nothing was sent: this LAN session has no identity line to end a decode result by")
        self._require_open()
        if self.stream_suspect:  # normally never: `Scope` re-aligns first. Not asked here: a stray reply cannot be told from the result
            raise NotAllowed("refused, nothing was sent: bytes that no query asked for are in the LAN stream (the next command re-aligns first); "
                             "the decode result was not queried")
        query = command.strip()
        marker = _LF + idn + _LF
        cap = self.MAX_RESULT + len(idn) + 1  # the result (its closing LF included) and the identity line with its LF
        total = self._t(timeout)
        self._awaiting = True
        self._data_query = False
        have = 0  # bytes of reply that had arrived (kept here: closing the socket clears the buffer)
        why = ""
        try:
            deadline = time.monotonic() + total
            self._transmit(query.encode("ascii") + _LF + _SENTINEL_QUERY + _LF, timeout)
            while True:
                if self._skip_lf and self._buf[:1] == _LF:
                    del self._buf[:1]  # the second LF of a block before: not part of this reply
                    self._skip_lf = False
                have = len(self._buf)
                if have > cap:  # checked first: the cap does not depend on how the bytes were cut into segments
                    why = f"the result is larger than {self.MAX_RESULT} bytes (and more may be on its way)"
                    break
                if self._buf.endswith(marker):
                    out = bytes(self._buf[:have - len(idn) - 1])
                    self._buf.clear()
                    self._skip_lf = False
                    self._awaiting = False
                    return out.decode("ascii", errors="replace").strip()
                left = deadline - time.monotonic()
                if left <= 0:
                    why = f"the identity line that ends it did not come within {total:g} s"
                    break
                try:
                    self._more(left)
                except TransportError as e:  # the peer closed or the read failed (the socket is already closed)
                    why = str(e)
                    break
        except BaseException:
            self._close_socket("the decode result read was interrupted")  # an interrupt (or a failed write): nothing about this stream is known
            raise
        self._close_socket("the decode result did not end")
        raise DecodeResultIncomplete(
            f"no complete decode result: the query {query} and the identity query *IDN? were sent, {have} bytes of reply had arrived, and {why}. "
            "Nothing partial is returned. The LAN connection was CLOSED: after a result that did not end the stream cannot be shown to be in step "
            "(a late result has many rows, which no re-alignment can read), so nothing is re-aligned. The unit is not reported as hung; the next "
            "tool call opens a new connection (a library user opens a new session)")

    def read_message(self, timeout: float | None = None) -> bytes:
        try:
            out = self._read_message(self._t(timeout))
        except NoReply:
            if self._awaiting:
                self._suspect = True  # over TCP the reply that did not come in time is NOT lost: it may arrive later
            self._awaiting = False
            raise
        except BaseException:
            if self._awaiting and self._sock is not None:
                self._suspect = True  # interrupted (or failed) in the middle of a read: the rest of the reply may still come
            raise
        self._awaiting = False
        return out

    def _read_message(self, t: float) -> bytes:
        self._require_open()
        if not self._buf:
            if not self._more(t):
                raise NoReply("no reply from the scope (timed out)")
        if self._skip_lf and self._buf[:1] == _LF:
            del self._buf[:1]  # the second LF of the block before (`:WAV:DATA?` ends with two)
            if not self._buf and not self._more(t):
                self._skip_lf = False
                raise NoReply("no reply from the scope (timed out)")
        self._skip_lf = False
        try:
            first = self._buf[0]
            if first == 0x23:  # '#': a definite-length block
                return self._read_block(t)
            if first == PNG_MAGIC[0]:  # 0x89: the raw PNG of `:PRIN? PNG`
                return self._read_png(t)
            return self._read_line(t)
        except _Malformed as e:
            self._close_socket("an unexpected reply shape")
            raise TransportError(f"unexpected LAN reply ({e}): the socket was closed, because the stream cannot be trusted "
                                 "after it. Open a new session") from None

    def _read_line(self, t: float) -> bytes:
        """A text reply, up to its LF. Bounded: at most `t` seconds in all from its first byte (a peer that trickles one byte at a time
        is not waited for beyond that) and at most `MAX_LINE` bytes."""
        deadline = time.monotonic() + t
        start = 0
        while True:
            i = self._buf.find(_LF, start)
            if i >= 0:
                out = bytes(self._buf[:i + 1])
                del self._buf[:i + 1]
                return out
            if len(self._buf) > self.MAX_LINE:
                raise _Malformed(f"text reply longer than {self.MAX_LINE} bytes without a line feed")
            start = len(self._buf)
            left = deadline - time.monotonic()
            if left <= 0:
                have = len(self._buf)
                self._close_socket("the reply stopped half way")
                raise TransportError(f"the LAN reply did not end within {t:g} s of its first byte ({have} bytes, no line feed): the "
                                     "socket was closed, because a half-read stream cannot be trusted and TCP has no abort. "
                                     "Open a new session")
            self._fill(len(self._buf) + 1, min(t, left))

    def _read_block(self, t: float) -> bytes:
        """`#<n><n digits><payload>` LF [LF]: the declared length is authoritative (sample bytes can equal 0x0A)."""
        self._fill(2, t)
        nd = self._buf[1:2]
        if not nd.isdigit() or nd == b"0":
            raise _Malformed(f"bad block header {bytes(self._buf[:12])!r}")
        n = int(nd)
        self._fill(2 + n, t)
        digits = bytes(self._buf[2:2 + n])
        if not digits.isdigit():
            raise _Malformed(f"bad block length field {bytes(self._buf[:14])!r}")
        end = 2 + n + int(digits)
        if end > self.max_message:
            raise _Malformed(f"block larger than {self.max_message} bytes")
        self._fill(end + 1, t)
        if self._buf[end:end + 1] != _LF:
            raise _Malformed("no LF after the declared block length")
        end += 1
        if len(self._buf) > end and self._buf[end:end + 1] == _LF:
            end += 1  # the second LF is already here
        else:
            # not here yet: it may follow. Armed only after `:WAV:DATA?` (the one reply observed with two LF), so that no other reply
            # can lose a leading LF of its own (an empty reply)
            self._skip_lf = self._data_query and len(self._buf) <= end
        out = bytes(self._buf[:end])
        del self._buf[:end]
        return out

    def _read_png(self, t: float) -> bytes:
        """A raw PNG plus one LF: walk the chunks to IEND (each length and CRC checked), then the LF must follow at once."""
        self._fill(8, t)
        if bytes(self._buf[:8]) != PNG_MAGIC:
            raise _Malformed(f"not a PNG signature {bytes(self._buf[:8])!r}")
        pos = 8
        while True:
            self._fill(pos + 8, t)
            length, kind = struct.unpack_from(">I4s", self._buf, pos)
            if length > 0x7FFFFFFF or pos + 12 + length > self.max_message or not kind.isalpha():
                raise _Malformed(f"bad PNG chunk ({kind!r}, length {length})")
            end = pos + 12 + length
            self._fill(end, t)
            if zlib.crc32(bytes(self._buf[pos + 4:end - 4])) != struct.unpack_from(">I", self._buf, end - 4)[0]:
                raise _Malformed(f"bad CRC in PNG chunk {kind!r}")
            pos = end
            if kind == b"IEND":
                if length:
                    raise _Malformed("IEND chunk with data")
                break
        self._fill(pos + 1, t)
        if self._buf[pos:pos + 1] != _LF:
            raise _Malformed("no LF after the PNG")
        out = bytes(self._buf[:pos + 1])
        del self._buf[:pos + 1]
        return out

    def close(self) -> None:
        try:
            self._close_socket("closed")
        finally:
            self._lock.release()


# How the last successful `open_transport` of this thread came to its transport: "explicit host", "explicit usb", "auto: usb",
# "auto: lan via mDNS", "auto: lan via default name", "explicit lan: via ...". Read once, by `connect()`.
_selection = threading.local()


def take_selection() -> str:
    """The note of the last successful `open_transport` in this thread, and forget it ("" if there is none)."""
    how, _selection.how = getattr(_selection, "how", ""), ""
    return how


def _chosen(opened: Transport, how: str) -> Transport:
    _selection.how = how
    return opened


def resolve_mode(mode: str | None, host: str | None) -> str:
    """The selection mode in force: `auto`, `usb` or `lan`. None means LAN when a host is given (as before there were modes), else
    auto. An explicit host is always LAN to that host, so it contradicts `usb`."""
    if mode is not None and mode not in TRANSPORT_MODES:
        raise TransportError(f"the transport must be one of {', '.join(TRANSPORT_MODES)} (--transport or "
                             f"SDS2354XHD_TRANSPORT), not {mode!r}")
    if host is not None:
        if mode == "usb":
            raise TransportError("contradictory settings: the transport is usb (--transport or SDS2354XHD_TRANSPORT) and a LAN "
                                 "host is also given (--host or SDS2354XHD_HOST). Drop one of them")
        return "lan"
    return mode or "auto"


def usb_hint(selected_by: str) -> str:
    """For a refusal that exists only over LAN: how to get the tool, when the LAN was chosen automatically."""
    if selected_by.startswith("auto"):
        return (" (The LAN was chosen automatically because no matching scope was on USB: connect USB and the next session uses "
                "it.)")
    return ""


def _on_usb(serial: str | None) -> bool:
    """Is there a matching scope on USB? A scope that is there but cannot be identified is an error, never "not there"."""
    try:
        devices = list_usb()
    except Exception as e:
        raise TransportError(f"cannot look for the scope on USB: {e}. Nothing was tried on the LAN; --transport lan "
                             "(SDS2354XHD_TRANSPORT=lan) skips USB") from e
    if not serial:
        return bool(devices)
    if any(d.serial == serial for d in devices):
        return True
    if any(not d.serial for d in devices):
        raise TransportError("a scope is on USB but its serial number cannot be read (permissions, or it is busy), so it cannot "
                             "be compared with the configured serial. Nothing was tried on the LAN")
    return False


def _discover(serial: str | None, port: int, usb_tried: str) -> discovery.Endpoint:
    """One LAN endpoint: the mDNS browse, then (only if no SDS2354X HD announced itself) the default announced name."""
    started = time.monotonic()
    announced, problem = discovery.browse(_MODEL, serial)
    browsed = time.monotonic() - started
    signals.checkpoint()
    family = [a for a in announced if discovery.is_family(a.model, _MODEL)]
    if family:
        wanted = [a for a in family if a.serial == serial] if serial else family
        if not wanted:
            raise IdentityMismatch(f"found on the LAN, but not the configured unit: {len(family)} SDS2354X HD announced by mDNS, "
                                   "none with the serial set in SDS2354XHD_SERIAL or --serial. Nothing was connected to")
        if len(wanted) > 1:
            listing = "; ".join(f"{a.model} '{a.instance}'" for a in sorted(wanted, key=lambda a: a.instance))
            raise TransportError("several SDS2354X HD on the LAN: set SDS2354XHD_SERIAL (or --serial) to the wanted unit, or "
                                 f"name it with --host / SDS2354XHD_HOST (MCP server). Found: {listing}. Nothing was connected to")
        return discovery.Endpoint(wanted[0].addresses[0], wanted[0].port, "mDNS")
    name = discovery.DEFAULT_NAME
    try:
        discovery.lookup(name, port, discovery.NAME_LOOKUP_S)
    except OSError as e:
        signals.checkpoint()
        browse_text = problem or f"no SDS2354X HD answered the mDNS browse for {discovery.SERVICE.rstrip('.')} in {browsed:.1f} s"
        raise ScopeNotFound(
            f"no SDS2354X HD found. USB: {usb_tried}. LAN: {browse_text}; {name}: {e} (limit {discovery.NAME_LOOKUP_S:g} s). "
            "mDNS does not cross network segments, and macOS can deny a program Local Network access (System Settings > Privacy "
            "& Security > Local Network). Connect USB, or name the scope with --host / SDS2354XHD_HOST (MCP server)") from None
    signals.checkpoint()
    return discovery.Endpoint(name, port, "default name")


def _open_found(endpoint: discovery.Endpoint, serial: str | None, timeout: float, lock: _FileLock) -> SocketTransport:
    """The socket to a discovered endpoint; every failure says that the scope was found, and how."""
    found = f"found on the LAN (via {endpoint.via})"
    try:
        return SocketTransport(endpoint.host, endpoint.port, serial=serial, timeout=timeout, lock=lock)
    except LanSilent as e:
        raise LanSilent(f"{found}, connected, but {e}") from None
    except LanConnectError as e:
        raise LanConnectError(f"{found}, but the socket connection failed (the unit may be off or restarting, or refusing "
                              f"the connection): {e}") from e
    except IdentityMismatch as e:
        raise IdentityMismatch(f"{found}, but {e}") from None


def _open_discovered(serial: str | None, port: int, timeout: float, lock: _FileLock, usb_tried: str) -> SocketTransport:
    """The endpoint that worked last in this process, else discovery. A remembered endpoint that cannot be connected to, or turns
    out to be something else, is dropped and discovery is run once. Any other transport failure (silence, the connection closed
    or reset, a reply that is not a line) drops it too but is NOT retried in this call (no second `*IDN?` to a port that may be
    held by another client): the next call discovers again."""
    last = discovery.remembered(serial)
    if last is not None:
        try:
            return _open_found(last, serial, timeout, lock)
        except (LanConnectError, IdentityMismatch):
            discovery.forget(serial)
            signals.checkpoint()
        except TransportError:
            discovery.forget(serial)
            raise
    endpoint = _discover(serial, port, usb_tried)
    opened = _open_found(endpoint, serial, timeout, lock)
    discovery.remember(serial, endpoint)
    return opened


def open_transport(serial: str | None = None, lock_timeout: float = 10.0,
                   timeout: float = DEFAULT_TIMEOUT_S, host: str | None = None,
                   port: int = DEFAULT_LAN_PORT, after_lock: Callable[[], None] | None = None,
                   mode: str | None = None) -> Transport:
    """Open the scope. The serial is the given one, else $SDS2354XHD_SERIAL.

    `host` given: LAN to that host and port, nothing else. Otherwise `mode` (`resolve_mode`): `usb` is USB only; `auto` (the
    default) takes a matching scope on USB if there is one and only otherwise discovers one on the LAN; `lan` discovers on the LAN
    only. A scope that is on USB and fails to open is an error, never a reason to try the LAN. In every case the cross-process
    file lock comes first, then (LAN) `after_lock()`, a check that must pass before anything is sent, then the link; a LAN link
    opens with an `*IDN?` that must identify an SDS2354X HD with the serial, if there is one."""
    serial = serial or os.environ.get("SDS2354XHD_SERIAL") or None
    mode = resolve_mode(mode, host)
    if host is not None:
        opened: Transport = SocketTransport(host, port, serial=serial, timeout=timeout, lock_timeout=lock_timeout,
                                            after_lock=after_lock)
        return _chosen(opened, "explicit host")
    if mode == "usb":
        if port != DEFAULT_LAN_PORT:
            warnings.warn(f"the port {port} was ignored: the transport is usb, which has no port", UserWarning, stacklevel=2)
        opened = UsbtmcTransport(serial, timeout=timeout, lock_timeout=lock_timeout)
        return _chosen(opened, "explicit usb")
    lock = _FileLock(lock_timeout)
    lock.acquire()  # held across the USB look, the discovery and the open, and handed to the transport
    try:
        if mode == "auto" and _on_usb(serial):
            opened = UsbtmcTransport(serial, timeout=timeout, lock_timeout=lock_timeout, lock=lock)
            return _chosen(opened, "auto: usb")
        if after_lock is not None:
            after_lock()
        usb_tried = ("no Siglent SDS2000X HD scope found on USB" + (" with the configured serial" if serial else "")
                     if mode == "auto" else "not looked at (the transport is lan)")
        opened = _open_discovered(serial, port, timeout, lock, usb_tried)
        how = discovery.remembered(serial).via
        return _chosen(opened, f"auto: lan via {how}" if mode == "auto" else f"explicit lan: via {how}")
    except BaseException:
        lock.release()
        raise

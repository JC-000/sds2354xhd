"""Finding the scope on the network: an mDNS browse for the SCPI service it announces, and name lookups with a timeout.

Nothing here opens the SCPI port or sends anything to the instrument's SCPI processor. Observed on one unit (docs/protocol-notes.md,
"mDNS announcement"): the service `_scpi-raw._tcp`, SRV port 5025, host name `SDS2354XHD.local`, a TXT record with `Manufacturer`,
`Model` (`SDS2354X HD`), `SerialNumber`, `FirmwareVersion` and `Address`.

The browse uses the `zeroconf` package (pure Python, the same code on macOS and Linux; no dependence on `dns-sd` or Avahi tools).
It runs in its own thread, so it works from a caller with or without an event loop, and every wait here is bounded.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from dataclasses import dataclass

SERVICE = "_scpi-raw._tcp.local."
DEFAULT_NAME = "SDS2354XHD.local"  # the host name the unit announces (observed); tried once when the browse finds nothing
BROWSE_S = 3.0  # the longest a browse lasts
SETTLE_S = 1.5  # a browse with no serial pinned lasts at least this long (and while a seen name is unresolved), for a second unit
NAME_LOOKUP_S = 2.0  # the lookup of DEFAULT_NAME
HOST_LOOKUP_S = 10.0  # the least time a host name given by the caller gets (a `.local` name that only IPv6 answers can need over 5 s)


@dataclass(frozen=True)
class Announced:
    """One announced instance of the SCPI service."""

    instance: str  # the service instance name, without the service type
    addresses: tuple[str, ...]  # numeric, IPv4 first
    port: int
    model: str  # TXT `Model`, "" if absent
    serial: str  # TXT `SerialNumber`, "" if absent


@dataclass(frozen=True)
class Endpoint:
    host: str  # a numeric address from the browse, or DEFAULT_NAME
    port: int
    via: str  # "mDNS" or "default name"


class LookupFailed(OSError):
    """A host name did not resolve (an error, or no answer in time)."""


def is_family(model: str, family: str) -> bool:
    return model.replace(" ", "").upper() == family


def _address_of(info: tuple) -> str:
    """The numeric address of one `getaddrinfo` entry. A link-local IPv6 address is of no use without its zone, which is the
    fourth member of the socket address, not part of the text."""
    family, sockaddr = info[0], info[4]
    if family == socket.AF_INET6 and len(sockaddr) == 4 and sockaddr[3] and "%" not in sockaddr[0]:
        return f"{sockaddr[0]}%{sockaddr[3]}"
    return sockaddr[0]


def lookup(host: str, port: int, timeout: float) -> list[str]:
    """The numeric addresses of `host`, within `timeout` seconds. `getaddrinfo` has no timeout of its own, so it runs in a daemon
    thread that is left behind if it does not answer in time. An address given as digits needs no lookup. A `.local` name is asked
    for IPv4 addresses first: asked for both families, macOS waited 5.0 s for an IPv6 answer that never came, and 0.0 s for IPv4
    alone (observed, the unit's announced name)."""
    try:
        ipaddress.ip_address(host.split("%")[0])
        return [host]
    except ValueError:
        pass
    result: list = []

    families = [socket.AF_UNSPEC]
    if host.rstrip(".").lower().endswith(".local"):
        families.insert(0, socket.AF_INET)

    def work() -> None:
        for family in families:
            try:
                result.append((True, socket.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)))
                return
            except (OSError, UnicodeError) as e:
                if family == families[-1]:
                    result.append((False, e))

    thread = threading.Thread(target=work, name="sds-lookup", daemon=True)
    thread.start()
    thread.join(timeout)
    if not result:
        raise LookupFailed(f"the name lookup got no answer within {timeout:g} s")
    ok, value = result[0]
    if not ok:
        raise LookupFailed(f"the name did not resolve ({getattr(value, 'strerror', None) or type(value).__name__})")
    addresses = list(dict.fromkeys(_address_of(info) for info in value))
    if not addresses:
        raise LookupFailed("the name did not resolve to any address")
    return addresses


def _zeroconf_browse(timeout: float, family: str, serial: str | None, found: dict, stop: threading.Event) -> None:
    from zeroconf import IPVersion, ServiceBrowser, ServiceStateChange, Zeroconf

    zc = Zeroconf()
    try:
        names: list[str] = []

        def changed(zeroconf, service_type, name, state_change) -> None:  # called on zeroconf's thread: only note the name
            if state_change is not ServiceStateChange.Removed:
                names.append(name)

        start = time.monotonic()
        browser = ServiceBrowser(zc, SERVICE, handlers=[changed])
        try:
            while not stop.is_set():
                elapsed = time.monotonic() - start
                if elapsed >= timeout:
                    break
                for name in list(names):
                    if name in found:
                        continue
                    elapsed = time.monotonic() - start
                    if stop.is_set() or elapsed >= timeout:  # each name that does not resolve costs up to 0.5 s
                        break
                    info = zc.get_service_info(SERVICE, name, timeout=int(max(0.1, min(0.5, timeout - elapsed)) * 1000))
                    if info is None or info.port is None:
                        continue
                    txt = {k.decode("utf-8", "replace").lower(): (v or b"").decode("utf-8", "replace").strip()
                           for k, v in info.properties.items()}
                    addresses = (info.parsed_scoped_addresses(IPVersion.V4Only)
                                 + info.parsed_scoped_addresses(IPVersion.V6Only))
                    if addresses:
                        found[name] = Announced(name.removesuffix("." + SERVICE), tuple(addresses), info.port,
                                                txt.get("model", ""), txt.get("serialnumber", ""))
                matches = [a for a in list(found.values()) if is_family(a.model, family)]
                if serial and any(a.serial == serial for a in matches):
                    break
                # no early end while a name that was seen is not resolved yet: it may be a second unit
                if not serial and matches and time.monotonic() - start >= SETTLE_S and all(n in found for n in names):
                    break
                stop.wait(0.05)
        finally:
            browser.cancel()
    finally:
        zc.close()


def browse(family: str, serial: str | None = None, timeout: float = BROWSE_S) -> tuple[list[Announced], str]:
    """Every instance of the SCPI service seen within `timeout` seconds (of any model: the caller filters), and a note saying why
    the browse could not be made ("" if it was). A refused or unavailable multicast socket is a note, never an exception."""
    found: dict[str, Announced] = {}
    problem: list[str] = []
    stop = threading.Event()

    def work() -> None:
        try:
            _zeroconf_browse(timeout, family, serial, found, stop)
        except Exception as e:  # noqa: BLE001  (no network, multicast refused, package missing: discovery found nothing)
            problem.append(f"the mDNS browse could not be made ({type(e).__name__}: {e})")

    thread = threading.Thread(target=work, name="sds-mdns", daemon=True)
    thread.start()
    try:
        thread.join(timeout + 2.0)  # the margin covers opening and closing the sockets
    finally:
        stop.set()
    if thread.is_alive() and not found:
        problem.append("the mDNS browse did not finish in time")
    return list(found.values()), "".join(problem[:1])


# The last LAN endpoint that answered with the right identity, per pinned serial (None: no serial pinned). Per process: the MCP
# server reconnects for every tool call and uses it again without a browse; the command line starts empty every time.
_LAST: dict[str | None, Endpoint] = {}


def remembered(serial: str | None) -> Endpoint | None:
    return _LAST.get(serial)


def remember(serial: str | None, endpoint: Endpoint) -> None:
    _LAST[serial] = endpoint


def forget(serial: str | None) -> None:
    _LAST.pop(serial, None)

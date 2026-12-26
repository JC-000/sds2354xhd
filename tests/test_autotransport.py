"""Choosing the transport: USB first, else the LAN scope found by discovery. The browser and the resolver are fakes and the LAN
"instrument" is the fake TCP server on 127.0.0.1: nothing here touches a real network or USB."""

import asyncio
import json
import socket
import sys
import threading
import time
import types

import pytest

import siglent_sds2354xhd.discovery as discovery
import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
import siglent_sds2354xhd.transport as transport_mod
from fake_scope import FAKE_IDN, FakeScope
from siglent_sds2354xhd import cli
from siglent_sds2354xhd.errors import (IdentityMismatch, LanConnectError, LanSilent, NotAllowed, ScopeError, ScopeNotFound,
                                       TransportError)
from siglent_sds2354xhd.scope import connect
from siglent_sds2354xhd.transport import UsbDevice, open_transport
from test_lan_transport import FakeLanServer, assert_lock_free

SERIAL = FAKE_IDN.split(",")[2]
REAL_BROWSE = discovery.browse  # taken at import: the conftest replaces `discovery.browse` in every test


@pytest.fixture
def lan():
    server = FakeLanServer(FakeScope(points=2000))
    yield server
    server.close()


class Net:
    """The fake network: what a browse answers, what names resolve to, what USB lists."""

    def __init__(self, monkeypatch):
        self.announced: list[discovery.Announced] = []
        self.problem = ""
        self.names: dict[str, str] = {}
        self.usb: list[UsbDevice] = []
        self.browses = 0
        self.lookups: list[tuple[str, float]] = []
        real_lookup = discovery.lookup

        def browse(family, serial=None, timeout=discovery.BROWSE_S):
            self.browses += 1
            return list(self.announced), self.problem

        def lookup(host, port, timeout):
            self.lookups.append((host, timeout))
            if host in self.names:
                return [self.names[host]]
            if host == discovery.DEFAULT_NAME:
                raise discovery.LookupFailed("the name did not resolve")
            return real_lookup(host, port, timeout)

        monkeypatch.setattr(discovery, "browse", browse)
        monkeypatch.setattr(discovery, "lookup", lookup)
        monkeypatch.setattr(transport_mod, "list_usb", lambda: list(self.usb))

    def announce(self, port, serial=SERIAL, model="SDS2354X HD", instance="bench"):
        self.announced.append(discovery.Announced(instance, ("127.0.0.1",), port, model, serial))


@pytest.fixture
def net(monkeypatch):
    return Net(monkeypatch)


class FakeUsb(FakeScope):
    opened = 0

    def __init__(self, serial=None, timeout=5.0, lock_timeout=10.0, lock=None):
        super().__init__()
        type(self).opened += 1
        self._held = lock

    def close(self):
        if self._held is not None:
            self._held.release()


@pytest.fixture
def usb(monkeypatch):
    FakeUsb.opened = 0
    monkeypatch.setattr(transport_mod, "UsbtmcTransport", FakeUsb)
    return FakeUsb


def closed_port() -> int:
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def link(**kw):
    kw.setdefault("timeout", 0.5)
    with connect(**kw) as s:
        return s.transport.name, s.selected_by


# ------------------------------------------------------------------------------------------------------------ the order
def test_usb_present_is_used_and_nothing_is_browsed(net, usb):
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    assert link()[1] == "auto: usb"
    assert usb.opened == 1 and net.browses == 0 and net.lookups == []
    assert_lock_free()


def test_usb_absent_finds_the_scope_by_mdns(net, lan):
    net.announce(lan.port)
    assert link() == ("lan", "auto: lan via mDNS")
    assert lan.received[0] == "*IDN?"
    assert_lock_free()


def test_the_default_name_is_tried_when_the_browse_finds_nothing(net, lan):
    net.names[discovery.DEFAULT_NAME] = "127.0.0.1"
    assert link(port=lan.port) == ("lan", "auto: lan via default name")
    assert (discovery.DEFAULT_NAME, discovery.NAME_LOOKUP_S) in net.lookups


def test_neither_usb_nor_lan_says_what_was_tried(net):
    net.problem = ""
    with pytest.raises(ScopeNotFound) as e:
        link()
    text = str(e.value)
    assert "no Siglent SDS2000X HD scope found on USB" in text and "mDNS browse" in text and discovery.DEFAULT_NAME in text
    assert "limit 2 s" in text and "Local Network" in text
    assert_lock_free()


def test_a_browse_that_could_not_be_made_is_reported_not_raised_as_itself(net):
    net.problem = "the mDNS browse could not be made (PermissionError: denied)"
    with pytest.raises(ScopeNotFound, match="could not be made .PermissionError"):
        link()


def test_a_usb_scope_that_fails_to_open_does_not_fall_through(net, lan, monkeypatch):
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    net.announce(lan.port)

    def boom(*a, **k):
        raise TransportError("cannot open the scope on USB: busy")

    monkeypatch.setattr(transport_mod, "UsbtmcTransport", boom)
    with pytest.raises(TransportError, match="on USB: busy"):
        link()
    assert net.browses == 0 and lan.sessions == []
    assert_lock_free()


def test_a_usb_listing_failure_and_an_unreadable_serial_do_not_fall_through(net, lan, monkeypatch):
    net.announce(lan.port)
    net.usb = [UsbDevice("", 1, 2, "")]
    with pytest.raises(TransportError, match="cannot be read"):
        link(serial=SERIAL)

    def boom():
        raise RuntimeError("no backend")

    monkeypatch.setattr(transport_mod, "list_usb", boom)
    with pytest.raises(TransportError, match="cannot look for the scope on USB"):
        link()
    assert net.browses == 0


def test_another_unit_on_usb_than_the_pinned_one_goes_to_the_lan(net, lan):
    net.usb = [UsbDevice("OTHER", 1, 2, "p")]
    net.announce(lan.port)
    assert link(serial=SERIAL)[1] == "auto: lan via mDNS"


# ------------------------------------------------------------------------------------------------- several, and identity
def test_several_units_without_a_serial_are_listed_and_none_is_picked(net, lan):
    net.announce(lan.port, serial="A", instance="left")
    net.announce(lan.port, serial="B", instance="right")
    with pytest.raises(TransportError, match="several.*'left'.*'right'"):
        link()
    assert lan.sessions == []


def test_a_pinned_serial_picks_its_own_unit(net, lan):
    net.announce(closed_port(), serial="A", instance="left")
    net.announce(lan.port, instance="right")
    assert link(serial=SERIAL)[0] == "lan"


def test_no_unit_with_the_pinned_serial_connects_to_nothing(net, lan):
    net.announce(lan.port, serial="A")
    with pytest.raises(IdentityMismatch, match="found on the LAN, but not the configured unit") as e:
        link(serial=SERIAL)
    assert SERIAL not in str(e.value) and lan.sessions == []


def test_other_instruments_announcing_the_service_are_ignored(net, lan):
    net.announce(closed_port(), model="SPD3303X", instance="supply")
    net.announce(lan.port)
    assert link()[1] == "auto: lan via mDNS"


def test_the_identity_reply_must_match_even_if_the_announcement_did(net, lan):
    net.announce(lan.port, serial="ANNOUNCED")
    with pytest.raises(IdentityMismatch, match="found on the LAN .via mDNS., but the serial number"):
        link(serial="ANNOUNCED")
    assert lan.received == ["*IDN?"]
    assert_lock_free()


def test_a_wrong_model_behind_a_discovered_address_is_refused(net, lan):
    lan.override["*IDN?"] = b"Siglent Technologies,SDS1104X-E,X,1\n"
    net.announce(lan.port)
    with pytest.raises(IdentityMismatch, match="found on the LAN"):
        link()


def test_the_usb_identity_is_checked_too(net, monkeypatch):
    class Other(FakeUsb):
        def write(self, command, timeout=None):
            super().write(command, timeout)
            if command.strip() == "*IDN?":
                self.replies[-1] = b"Siglent Technologies,SDS1104X-E,X,1\n"

    monkeypatch.setattr(transport_mod, "UsbtmcTransport", Other)
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    with pytest.raises(IdentityMismatch, match="does not identify"):
        link()


# ------------------------------------------------------------------------------------------- refused, busy, cached
def test_a_refused_socket_says_the_scope_was_found(net):
    net.announce(closed_port())
    with pytest.raises(LanConnectError, match="found on the LAN .via mDNS., but the socket connection failed"):
        link()
    assert net.browses == 1  # nothing was remembered: no second browse
    assert_lock_free()


def test_a_port_held_by_another_client_is_silence_after_being_found(net, lan, monkeypatch):
    lan.mute = True
    monkeypatch.setattr(transport_mod, "FIRST_EXCHANGE_S", 0.3)
    net.announce(lan.port)
    with pytest.raises(LanSilent, match="found on the LAN .via mDNS., connected, but no reply"):
        link(timeout=0.3)
    assert lan.received == ["*IDN?"]


def test_the_endpoint_is_remembered_and_reused_without_a_browse(net, lan):
    net.announce(lan.port)
    link()
    assert link() == ("lan", "auto: lan via mDNS")
    assert net.browses == 1


def test_a_stale_endpoint_is_rediscovered_once(net, lan):
    stale = discovery.Endpoint("127.0.0.1", closed_port(), "mDNS")
    discovery.remember(None, stale)
    net.announce(lan.port)
    assert link()[0] == "lan"
    assert net.browses == 1 and discovery.remembered(None).port == lan.port


def test_a_stale_endpoint_with_nothing_to_find_fails_and_is_forgotten(net):
    discovery.remember(None, discovery.Endpoint("127.0.0.1", closed_port(), "mDNS"))
    with pytest.raises(ScopeNotFound):
        link()
    assert net.browses == 1 and discovery.remembered(None) is None


def test_a_silent_remembered_endpoint_is_not_asked_twice(net, lan, monkeypatch):
    net.announce(lan.port)
    link()
    lan.mute = True
    monkeypatch.setattr(transport_mod, "FIRST_EXCHANGE_S", 0.3)
    before = len(lan.received)
    with pytest.raises(LanSilent):
        link(timeout=0.3)
    assert len(lan.received) == before + 1 and net.browses == 1


def test_plugging_usb_in_moves_the_next_session_to_usb_and_back(net, lan, usb):
    net.announce(lan.port)
    assert link()[1] == "auto: lan via mDNS"
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    assert link()[1] == "auto: usb"
    net.usb = []
    assert link()[1] == "auto: lan via mDNS"
    assert net.browses == 1


# ------------------------------------------------------------------------------------------------------ the settings
def test_mode_lan_does_not_look_at_usb(net, lan, usb):
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    net.announce(lan.port)
    assert link(mode="lan") == ("lan", "explicit lan: via mDNS")
    assert usb.opened == 0


def test_mode_usb_never_browses(net, usb):
    assert link(mode="usb")[1] == "explicit usb"
    assert net.browses == 0


@pytest.mark.parametrize("mode", [None, "auto", "lan"])
def test_an_explicit_host_is_that_host_and_no_discovery(net, lan, usb, mode):
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    assert link(host="127.0.0.1", port=lan.port, mode=mode) == ("lan", "explicit host")
    assert net.browses == 0 and usb.opened == 0


def test_contradictory_and_unknown_settings_are_refused_before_anything(net, lan):
    with pytest.raises(TransportError, match="contradictory"):
        link(host="127.0.0.1", port=lan.port, mode="usb")
    with pytest.raises(TransportError, match="must be one of"):
        link(mode="serial")
    assert lan.sessions == [] and net.browses == 0


def test_the_self_calibration_close_out_stays_on_usb(net):
    with pytest.raises(ScopeError, match="USB only"):
        with connect(mode="lan", selfcal="finish"):
            pass


def test_self_calibration_on_an_automatic_lan_session_says_usb_would_do(net, lan):
    net.announce(lan.port)
    with connect(timeout=0.5) as s:
        with pytest.raises(NotAllowed, match="refused over the LAN.*connect USB"):
            s.self_cal_start(confirm=True, inputs_disconnected=True)


# ------------------------------------------------------------------------------------------------------- the lookup
def test_a_name_lookup_that_never_answers_ends_at_its_timeout(monkeypatch):
    monkeypatch.undo()  # the conftest stub: here the real lookup is what is tested
    release = threading.Event()
    monkeypatch.setattr(discovery.socket, "getaddrinfo", lambda *a, **k: release.wait(10))
    try:
        with pytest.raises(discovery.LookupFailed, match="no answer within 0.1 s"):
            discovery.lookup("some.host.local", 5025, 0.1)
    finally:
        release.set()


def test_a_lookup_timeout_on_an_explicit_host_is_a_connect_error(net, monkeypatch):
    def lookup(host, port, timeout):
        raise discovery.LookupFailed(f"the name lookup got no answer within {timeout:g} s")

    monkeypatch.setattr(discovery, "lookup", lookup)
    with pytest.raises(LanConnectError, match="no answer within 10 s"):
        open_transport(host="some.host.local", timeout=0.5)
    assert_lock_free()


def test_a_local_name_is_asked_for_ipv4_first_and_for_both_families_only_if_that_fails(monkeypatch):
    monkeypatch.undo()
    asked = []

    def getaddrinfo(host, port, family=0, type=0):
        asked.append(family)
        if host == "v6only.local" and family == discovery.socket.AF_INET:
            raise discovery.socket.gaierror(8, "no address")
        return [(family, type, 0, "", ("192.0.2.1", port))]

    monkeypatch.setattr(discovery.socket, "getaddrinfo", getaddrinfo)
    assert discovery.lookup("unit.local.", 5025, 1) == ["192.0.2.1"] and asked == [discovery.socket.AF_INET]
    asked.clear()
    discovery.lookup("v6only.local", 5025, 1)
    assert asked == [discovery.socket.AF_INET, discovery.socket.AF_UNSPEC]
    asked.clear()
    discovery.lookup("unit.example", 5025, 1)
    assert asked == [discovery.socket.AF_UNSPEC]


# -------------------------------------------------------------------------------------------------- the front ends
def test_the_mcp_server_reads_the_transport_setting(monkeypatch):
    monkeypatch.setenv("SDS2354XHD_TRANSPORT", " USB ")
    assert srv._lan_options() == {"mode": "usb"}
    monkeypatch.setenv("SDS2354XHD_HOST", "192.0.2.10")
    assert srv._lan_options() == {"mode": "usb", "host": "192.0.2.10", "port": 5025}


def test_an_mcp_call_with_no_settings_discovers_and_reports_how(net, lan, monkeypatch):
    monkeypatch.setattr(srv, "_unresponsive", None)
    net.announce(lan.port)
    out = json.loads(asyncio.run(srv.mcp.call_tool("sds_identify", {})).content[0].text)
    assert (out["transport"], out["selected_by"]) == ("lan", "auto: lan via mDNS")


def test_the_cli_reports_the_choice_and_takes_the_flag_over_the_environment(net, lan, monkeypatch, capsys):
    net.announce(lan.port)
    assert cli.main(["idn"]) == 0
    assert json.loads(capsys.readouterr().out)["selected_by"] == "auto: lan via mDNS"
    monkeypatch.setenv("SDS2354XHD_TRANSPORT", "usb")
    assert cli.main(["--transport", "lan", "idn"]) == 0
    assert json.loads(capsys.readouterr().out)["selected_by"] == "explicit lan: via mDNS"


# ------------------------------------------------------------------------------------------------------- the browse
def test_a_browse_that_raises_becomes_a_note(monkeypatch):
    monkeypatch.undo()

    def boom(*a):
        raise OSError("multicast denied")

    monkeypatch.setattr(discovery, "_zeroconf_browse", boom)
    found, note = discovery.browse("SDS2354XHD", timeout=0.1)
    assert found == [] and "could not be made (OSError: multicast denied)" in note


class FakeInfo:
    """What `get_service_info` returns: TXT keys and values are bytes, a flag without a value is None."""

    def __init__(self, serial, v4=("192.0.2.1",), v6=(), model=b"SDS2354X HD", port=5025):
        self.port = port
        self.properties = {b"Model": model, b"SerialNumber": serial.encode(), b"flag": None}
        self.v4, self.v6 = list(v4), list(v6)

    def parsed_scoped_addresses(self, version):
        return self.v4 if version == 4 else self.v6


class FakeZeroconf:
    """A `zeroconf` module without a socket, for the real `_zeroconf_browse`. `units[instance]` is (seconds until the name is
    seen, seconds until it can be resolved, info)."""

    def __init__(self, monkeypatch):
        self.units: dict = {}
        self.closed = self.cancelled = 0
        outer = self

        class Zeroconf:
            def __init__(self):
                self.start = time.monotonic()

            def get_service_info(self, service, name, timeout):
                _, ready, info = outer.units[name.removesuffix("." + service)]
                end = time.monotonic() + timeout / 1000
                while time.monotonic() < end:
                    if time.monotonic() - self.start >= ready:
                        return info
                    time.sleep(0.01)
                return None

            def close(self):
                outer.closed += 1

        class ServiceBrowser:
            def __init__(self, zc, service, handlers):
                self.timers = []
                for instance, (seen, _, _) in outer.units.items():
                    kwargs = dict(zeroconf=zc, service_type=service, name=f"{instance}.{service}", state_change="Added")
                    timer = threading.Timer(seen, handlers[0], kwargs=kwargs)
                    timer.daemon = True
                    timer.start()
                    self.timers.append(timer)

            def cancel(self):
                outer.cancelled += 1
                for timer in self.timers:
                    timer.cancel()

        module = types.ModuleType("zeroconf")
        module.Zeroconf, module.ServiceBrowser = Zeroconf, ServiceBrowser
        module.IPVersion = types.SimpleNamespace(V4Only=4, V6Only=6)
        module.ServiceStateChange = types.SimpleNamespace(Added="Added", Removed="Removed", Updated="Updated")
        monkeypatch.setitem(sys.modules, "zeroconf", module)

    def browse(self, serial=None, timeout=1.5):
        start = time.monotonic()
        found, note = REAL_BROWSE("SDS2354XHD", serial, timeout=timeout)
        assert note == ""
        return {a.instance: a for a in found}, time.monotonic() - start


@pytest.fixture
def zc(monkeypatch):
    monkeypatch.setattr(discovery, "SETTLE_S", 0.3)
    return FakeZeroconf(monkeypatch)


def test_the_browse_reads_the_txt_record_and_puts_ipv4_first_and_closes(zc):
    zc.units["bench"] = (0.0, 0.0, FakeInfo("A", v4=("192.0.2.1",), v6=("2001:db8::1",), port=5555))
    found, took = zc.browse()
    assert found == {"bench": discovery.Announced("bench", ("192.0.2.1", "2001:db8::1"), 5555, "SDS2354X HD", "A")}
    assert took >= 0.3  # one unit: not before the settle time
    assert (zc.cancelled, zc.closed) == (1, 1)


def test_the_browse_waits_the_settle_time_for_a_second_unit(zc):
    zc.units["left"] = (0.0, 0.0, FakeInfo("A"))
    zc.units["right"] = (0.15, 0.15, FakeInfo("B"))
    assert set(zc.browse()[0]) == {"left", "right"}


def test_the_browse_does_not_end_while_a_seen_name_is_unresolved(zc):
    zc.units["left"] = (0.0, 0.0, FakeInfo("A"))
    zc.units["right"] = (0.05, 0.9, FakeInfo("B"))  # seen before the settle time is over, resolved only after it
    found, took = zc.browse(timeout=3.0)
    assert set(found) == {"left", "right"}
    assert took < 2.5  # and it ends once that name is resolved, not at the overall bound


def test_a_name_that_never_resolves_holds_the_browse_to_its_overall_bound_only(zc):
    zc.units["left"] = (0.0, 0.0, FakeInfo("A"))
    zc.units["ghost"] = (0.05, 60.0, None)
    found, took = zc.browse(timeout=1.0)
    assert set(found) == {"left"} and 1.0 <= took < 2.5
    assert zc.closed == 1


def test_a_pinned_serial_ends_the_browse_at_that_unit_and_at_no_other(zc, monkeypatch):
    monkeypatch.setattr(discovery, "SETTLE_S", 2.0)
    zc.units["left"] = (0.0, 0.0, FakeInfo("A"))
    found, took = zc.browse(serial="A", timeout=3.0)
    assert set(found) == {"left"} and took < 1.5  # at once, without the settle time
    monkeypatch.setattr(discovery, "SETTLE_S", 0.0)
    zc.units["right"] = (0.4, 0.4, FakeInfo("B"))
    found, _ = zc.browse(serial="B", timeout=3.0)
    assert set(found) == {"left", "right"}
    assert zc.closed == 2


# --------------------------------------------------------------------------------------- what must not be kept or sent
class ClosingDevice:
    """Something else at the scope's old address: it accepts and closes, or answers without ever ending the line."""

    def __init__(self, banner: bytes):
        self.banner = banner
        self.listen = socket.socket()
        self.listen.bind(("127.0.0.1", 0))
        self.listen.listen(8)
        self.listen.settimeout(0.05)
        self.port = self.listen.getsockname()[1]
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.listen.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(2)
                try:
                    if self.banner:
                        conn.recv(100)
                        conn.sendall(self.banner)
                        conn.recv(100)  # until the client gives up and closes
                except OSError:
                    pass

    def close(self):
        self.stop.set()
        self.thread.join(5)
        self.listen.close()


@pytest.mark.parametrize("banner", [b"", b"login: "], ids=["closes", "no line feed"])
def test_a_remembered_address_that_misbehaves_is_forgotten_and_the_next_call_rediscovers(net, lan, monkeypatch, banner):
    monkeypatch.setattr(transport_mod, "FIRST_EXCHANGE_S", 0.3)
    other = ClosingDevice(banner)
    try:
        net.announce(lan.port)  # the real scope is announced the whole time
        discovery.remember(None, discovery.Endpoint("127.0.0.1", other.port, "mDNS"))
        with pytest.raises(TransportError):
            link(timeout=0.3)
        assert discovery.remembered(None) is None and net.browses == 0
        assert_lock_free()
        assert link() == ("lan", "auto: lan via mDNS")
        assert net.browses == 1 and discovery.remembered(None).port == lan.port
    finally:
        other.close()


@pytest.mark.parametrize("mode", ["auto", "lan"])
def test_the_self_calibration_gate_stops_a_discovered_session_before_anything(net, lan, monkeypatch, mode):
    calls = []

    def gate():
        calls.append(1)
        if len(calls) == 2:  # another process started a calibration while this one waited for the lock
            raise ScopeError("a self-calibration is recorded")

    monkeypatch.setattr(scope_mod._selfcal, "gate", gate)
    net.announce(lan.port)
    with pytest.raises(ScopeError, match="a self-calibration is recorded"):
        link(mode=mode)
    time.sleep(0.2)
    assert lan.sessions == [] and net.browses == 0 and net.lookups == []
    assert_lock_free()


def test_a_usb_scope_whose_identity_has_another_serial_is_refused(net, monkeypatch):
    class Other(FakeUsb):
        def write(self, command, timeout=None):
            super().write(command, timeout)
            if command.strip() == "*IDN?":
                self.replies[-1] = FAKE_IDN.replace(SERIAL, "OTHER").encode() + b"\n"

    monkeypatch.setattr(transport_mod, "UsbtmcTransport", Other)
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    with pytest.raises(IdentityMismatch, match="serial number"):
        link(serial=SERIAL)
    assert net.browses == 0

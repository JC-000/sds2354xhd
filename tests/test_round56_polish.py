"""Polish findings of review round 56 and the status-page items of round 58. Nothing here touches a real network or USB: the fixtures
are those of `test_autotransport.py` (fake browser, resolver and USB listing, the fake TCP server on 127.0.0.1)."""

import asyncio
import socket
import threading
import time
import warnings

import pytest

import siglent_sds2354xhd.discovery as discovery
import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.surface as surface
from siglent_sds2354xhd import cli
from siglent_sds2354xhd.errors import NotAllowed, ScopeNotFound, TransportError
from siglent_sds2354xhd.scope import connect
from siglent_sds2354xhd.status import CMDS, NOTES, cmd_refusal, doc
from siglent_sds2354xhd.transport import UsbDevice, open_transport
from test_autotransport import SERIAL, FakeInfo, lan, link, net, usb, zc  # noqa: F401  (fixtures)


# ------------------------------------------------------------------------------------------- R56-5: the browse is bounded
def test_names_that_never_resolve_do_not_stretch_the_browse_past_its_bound(zc):
    for i in range(12):
        zc.units[f"ghost{i}"] = (0.0, 60.0, None)
    found, took = zc.browse(timeout=1.0)
    assert found == {} and took < 1.8


def test_a_stopped_browse_asks_no_further_name(zc):
    for i in range(12):
        zc.units[f"ghost{i}"] = (0.0, 60.0, None)
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    start = time.monotonic()
    discovery._zeroconf_browse(30.0, "SDS2354XHD", None, {}, stop)
    assert time.monotonic() - start < 1.5 and zc.closed == 1


# ------------------------------------------------------------------------------------- R56-6: the USB hint on every LAN refusal
def _decode_replies(lan, protocol):
    lan.override[":DEC?"] = b"ON\n"
    lan.override[":DEC:BUS2?"] = b"ON\n"
    lan.override[":DEC:BUS2:PROT?"] = protocol + b"\n"


@pytest.mark.parametrize("table", [None, {("UART", 1)}], ids=["protocol not read over LAN", "bus not read over LAN"])
def test_the_early_lan_decode_refusals_say_usb_would_do_when_the_lan_was_chosen_automatically(net, lan, monkeypatch, table):
    if table is not None:
        monkeypatch.setattr(surface, "DECODE_RESULT_LAN", table)
    _decode_replies(lan, b"LIN")
    net.announce(lan.port)
    with connect(timeout=0.5) as s:
        with pytest.raises(NotAllowed, match="connect USB"):
            s.decode_result(2)
    with connect(timeout=0.5, host="127.0.0.1", port=lan.port) as s:  # a host that was named: no hint
        with pytest.raises(NotAllowed) as e:
            s.decode_result(2)
    assert "connect USB" not in str(e.value)
    assert not any("RES" in c.upper() for c in lan.received)


# --------------------------------------------------------------------------------- R56-7: whose environment variable it is
def test_the_discovery_errors_say_that_the_host_variable_is_the_mcp_servers(net, lan):
    with pytest.raises(ScopeNotFound, match=r"SDS2354XHD_HOST \(MCP server\)"):
        link()
    net.announce(lan.port, serial="A", instance="left")
    net.announce(lan.port, serial="B", instance="right")
    with pytest.raises(TransportError, match=r"several.*SDS2354XHD_HOST \(MCP server\)"):
        link()


# ----------------------------------------------------------------------------------- R56-10: the zone of a link-local address
def test_a_lookup_keeps_the_zone_of_a_link_local_ipv6_address(monkeypatch):
    monkeypatch.undo()  # the conftest stub: here the real lookup is what is tested
    real = socket.getaddrinfo

    def getaddrinfo(host, port, family=0, type=0):
        if family == socket.AF_INET:
            raise socket.gaierror(8, "no address")
        return [(socket.AF_INET6, type, 0, "", ("fe80::1", port, 0, 4)), (socket.AF_INET6, type, 0, "", ("2001:db8::1", port, 0, 0)),
                (socket.AF_INET6, type, 0, "", ("fe80::2%en0", port, 0, 7)), (socket.AF_INET, type, 0, "", ("192.0.2.1", port))]

    monkeypatch.setattr(discovery.socket, "getaddrinfo", getaddrinfo)
    got = discovery.lookup("v6only.local", 5025, 1)
    assert got == ["fe80::1%4", "2001:db8::1", "fe80::2%en0", "192.0.2.1"]
    # what the connect makes of that text: the zone is back in the socket address (a numeric address, no lookup on any network)
    assert real(got[0], 5025, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)[0][4][3] == 4


# ------------------------------------------------------------------------------------------ R56-11: a port that means nothing
@pytest.mark.parametrize("how", ["connect", "open_transport", "cli"])
def test_a_port_given_with_the_usb_transport_is_said_to_be_ignored(net, usb, how, capsys):
    with pytest.warns(UserWarning, match="port 5555 was ignored"):
        if how == "connect":
            link(mode="usb", port=5555)
        elif how == "open_transport":
            open_transport(mode="usb", port=5555).close()
        else:
            assert cli.main(["--transport", "usb", "--port", "5555", "idn"]) == 0
    assert usb.opened == 1


@pytest.mark.parametrize("kw", [{"mode": "usb"}, {"mode": "usb", "port": 5025}, {"port": 5555}],
                         ids=["usb no port", "usb default port", "auto that found usb"])
def test_no_port_warning_where_the_port_is_the_default_or_a_fallback_setting(net, usb, kw):
    net.usb = [UsbDevice(SERIAL, 1, 2, "p")]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        link(**kw)


# ------------------------------------------------------------------------------------- round 58, the status rows and A429
SEARCH_ROWS = ("query.search_count.other_modes", "query.search_event.running")


@pytest.mark.parametrize("cid", SEARCH_ROWS)
def test_the_search_rows_say_what_was_read_and_stay_refused(cid):
    status, note = CMDS[cid]
    assert status == "unverified"
    assert "never sent" not in cmd_refusal(cid) and note in cmd_refusal(cid)  # what the user is told, not the note alone
    assert "never sent" not in note and "SLOPe" in note and "RUNNING" in note.upper() and "2026-12-10" in note


@pytest.mark.parametrize("cid", ["counter.config", "dvm.config"])
def test_the_rows_that_nothing_reads_are_gone(cid):
    assert cid not in CMDS and f"| {cid} |" not in doc()


def test_the_status_page_and_sds_decode_agree_about_a429():
    assert "`sds_decode` does not offer A429" in NOTES[("decode.bus", "protocol")]
    with pytest.raises(Exception, match="A429"):
        asyncio.run(srv.mcp.call_tool("sds_decode", {"bus": 1, "protocol": "A429"}))

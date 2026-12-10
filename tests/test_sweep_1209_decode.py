"""The 2026-12-09 sweep, decode: protocol selection, the per-protocol fields of bus 1, list view D2 and bus 2 on/protocol/off; and what stays refused."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import cmd_refusal, setter_status


def mk():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def decode_on(s):
    s.decode_config(1, decode_enabled=True, enabled=True)


PROTOCOLS = ["SPI", "UART", "CAN", "LIN", "FLEXray", "CANFd", "IIS", "M1553", "SENT", "MANchester", "A429"]


@pytest.mark.parametrize("proto", PROTOCOLS)
def test_every_protocol_that_read_back_is_selected_on_bus_1(proto):
    fake, s = mk()
    decode_on(s)
    st = s.decode_config(1, protocol=proto)
    assert st["buses"][0]["protocol"].upper() == proto.upper(), st["buses"][0]
    assert st["applied"] is True and fake.errors == []


def test_usb20_was_accepted_but_not_applied_and_stays_refused_with_nothing_sent():
    fake, s = mk()
    decode_on(s)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(1, protocol="USB20")
    assert len(fake.writes()) == n


FIELDS = [
    ("IIC", {"rwbit": True, "sclsource": "C2", "sclthreshold": 0.5, "sdasource": "C2", "sdathreshold": 0.5}),
    ("SPI", {"bitorder": "LSB", "clksource": "C2", "clkthreshold": 0.5, "cssource": "C2", "csthreshold": 0.5, "cstype": "CS", "dlength": 16,
             "latchedge": "FALLing", "misosource": "C2", "misothreshold": 0.5, "mosisource": "C2", "mosithreshold": 0.5, "ncssource": "C2",
             "ncsthreshold": 0.5}),
    ("CAN", {"baud": "100kbps", "source": "C2", "threshold": 0.5}), ("LIN", {"baud": "19200", "source": "C2", "threshold": 0.5}),
    ("FLEXray", {"baud": "5Mbps", "source": "C2", "threshold": 0.5}),
    ("CANFd", {"bauddata": "5Mbps", "baudnominal": "100kbps", "source": "C2", "threshold": 0.5}),
    ("IIS", {"annotate": "LEFT", "avariant": "LJ", "bclksource": "C2", "bclkthreshold": 0.5, "bitorder": "MSB", "dlength": 16, "dsource": "C2",
             "dthreshold": 0.5, "latchedge": "FALLing", "lch": "HIGH", "sbit": 1, "wssource": "C2", "wsthreshold": 0.5}),
    ("M1553", {"lthreshold": 0.3, "source": "C2", "uthreshold": 0.5}),
    ("SENT", {"source": "C2", "threshold": 0.5, "format": "FSIGnal", "clock": 1e-6, "tolerance": 20, "idle": "HIGH", "length": 6, "crc": True, "ppulse": True}),
    ("MANchester", {"source": "C2", "threshold": 0.5, "baud": 250000, "polarity": "FALLing", "idle": "HIGH", "ibits": 5, "start": 2, "ssize": 1, "hsize": 1,
                    "tsize": 1, "wsize": 4, "dsize": 2, "display": "BIT", "bitorder": "MSB"}),
]


@pytest.mark.parametrize("proto,settings", FIELDS, ids=[p for p, _ in FIELDS])
def test_observed_protocol_fields_are_set_on_bus_1(proto, settings):
    fake, s = mk()
    decode_on(s)
    st = s.decode_config(1, protocol=proto, settings=settings)
    assert st["applied"] is True, st.get("applied_detail")
    assert fake.errors == [] and not fake.wedged
    assert len([c for c in fake.writes() if c.upper().startswith((":DEC:BUS1:", ":DECODE:BUS1:"))]) >= len(settings)


REFUSED = [
    ("SPI", {"cstype": "XYZ"}), ("CAN", {"baud": "100000"}), ("CAN", {"baud": "500kbps"}), ("LIN", {"baud": "115200"}),
    ("FLEXray", {"baud": "10000000"}), ("FLEXray", {"baud": "2.5Mbps"}), ("CANFd", {"baudnominal": "500kbps"}), ("CANFd", {"bauddata": "3Mbps"}),
    ("IIS", {"annotate": "RIGHt"}), ("IIS", {"avariant": "RJ"}), ("SENT", {"format": "SSERial"}), ("SENT", {"format": "ESERial"}),
]


@pytest.mark.parametrize("proto,settings", REFUSED, ids=[f"{p}-{'-'.join(f'{k}={v}' for k, v in s.items())}" for p, s in REFUSED])
def test_decode_values_that_were_not_observed_are_refused_with_nothing_sent(proto, settings):
    fake, s = mk()
    decode_on(s)
    s.decode_config(1, protocol=proto)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(1, settings=settings)
    assert len(fake.writes()) == n


def test_bus_2_fields_are_verified_since_the_1210_sweep_except_can_fd_nominal_baud():
    fake, s = mk()
    decode_on(s)
    for g, k in (("decode.spi", "clkthreshold"), ("decode.iis", "dsource"), ("decode.sent", "clock"), ("decode.manchester", "baud")):
        assert setter_status(g, k, 1) == "verified" and setter_status(g, k, 2) == "verified"
    assert setter_status("decode.canfd", "baudnominal", 1) == "verified" and setter_status("decode.canfd", "baudnominal", 2) == "unverified"
    assert setter_status("decode.bus", "format", 2) == "verified"


def test_list_view_d2_and_bus_2_on_protocol_off_work_with_decode_and_bus_1_on():
    fake, s = mk()
    decode_on(s)
    s.decode_config(1, list_view="D2")
    assert fake.writes()[-1] == ":DEC:LIST D2"
    s.decode_config(2, enabled=True)
    st = s.decode_config(2, protocol="SPI")
    assert st["buses"][1]["protocol"] == "SPI"
    st = s.decode_config(2, protocol="IIC")
    assert st["buses"][1]["protocol"] == "IIC"
    st = s.decode_config(2, enabled=False)
    assert st["buses"][1]["enabled"] is False and fake.errors == []


def test_bus_2_with_decode_off_is_refused_with_nothing_sent_and_bus_1_is_not_gated():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="other_state"):  # decode off
        s.decode_config(2, enabled=True)
    decode_on(s)
    s.decode_config(1, enabled=False)  # bus 1 off: bus 2 settings were also set with bus 1 OFF (2026-12-10)
    s.decode_config(2, enabled=True)
    out = s.decode_config(2, protocol="UART", settings={"baud": "19200"})
    assert out["buses"][1]["protocol"] == "UART" and out["applied"] is True
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(2, protocol="USB20")  # accepted and read back A429 on bus 1: never retried
    assert len(fake.writes()) == n


def test_decode_result_for_other_protocols_stays_unverified():
    for cid in ("query.decode_result.other_protocol", "query.decode_result.other_bus", "query.decode_result.other_format"):
        assert "unverified" in cmd_refusal(cid)

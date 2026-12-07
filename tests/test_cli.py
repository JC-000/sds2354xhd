import json
from contextlib import contextmanager

import pytest

import siglent_sds2354xhd.cli as cli
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import TransportError
from siglent_sds2354xhd.scope import Scope


@pytest.fixture
def fake(monkeypatch):
    fake = FakeScope(points=1000)

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=lambda s: None)

    monkeypatch.setattr(cli, "connect", connect)
    return fake


def test_idn(fake, capsys):
    assert cli.main(["idn"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["model"] == "SDS2354X HD" and out["options"]["installed"] == []


def test_status_and_errors(fake, capsys):
    assert cli.main(["status"]) == 0
    assert len(json.loads(capsys.readouterr().out)["channels"]) == 4
    assert cli.main(["errors"]) == 0
    assert json.loads(capsys.readouterr().out) == {"errors": []}


def test_screenshot(fake, capsys, tmp_path):
    assert cli.main(["screenshot", "-o", "a.png"]) == 0
    assert (tmp_path / "data" / "a.png").read_bytes() == fake.png
    capsys.readouterr()
    assert cli.main(["screenshot", "-o", "a.png"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert cli.main(["screenshot", "-o", "a.png", "--overwrite"]) == 0
    assert cli.main(["screenshot", "-o", "../a.png"]) == 1
    assert "outside the data directory" in capsys.readouterr().err


def test_waveform(fake, capsys, tmp_path):
    fake.state["CHANnel2:SWITch"] = True
    assert cli.main(["waveform", "2", "-o", "w.csv", "--points", "100"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["source"] == "C2" and out["points"] == 100
    assert (tmp_path / "data" / "w.csv").exists() and (tmp_path / "data" / "w.csv.json").exists()
    assert cli.main(["waveform", "3"]) == 1  # channel 3 is off
    assert "is off" in capsys.readouterr().err


def test_raw(fake, capsys):
    assert cli.main(["raw", ":TIM:SCAL?"]) == 0
    assert capsys.readouterr().out.strip() == "1.00E-06"
    assert cli.main(["raw", ":TIM:SCAL 2e-6"]) == 0
    assert fake.state["TIMebase:SCALe"] == 2e-6
    assert cli.main(["raw", "*RST"]) == 1
    assert "denied" in capsys.readouterr().err


def test_transport_failure_is_exit_1(monkeypatch, capsys):
    @contextmanager
    def connect(**kw):
        raise TransportError("no Siglent SDS2000X HD scope found on USB")
        yield

    monkeypatch.setattr(cli, "connect", connect)
    assert cli.main(["idn"]) == 1
    assert "no Siglent" in capsys.readouterr().err


def test_devices_lists_without_opening(monkeypatch, capsys):
    from siglent_sds2354xhd.transport import UsbDevice

    monkeypatch.setattr("siglent_sds2354xhd.transport.list_usb", lambda: [UsbDevice("S1", 1, 2, "p")])
    assert cli.main(["devices"]) == 0
    assert "serial=S1" in capsys.readouterr().out

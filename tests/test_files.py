import json
import os
import struct
from array import array

import pytest

from fake_scope import REAL_DESCRIPTOR
from siglent_sds2354xhd.errors import ScopeError
from siglent_sds2354xhd.files import resolve_output, save_png, save_waveform
from siglent_sds2354xhd.wavedesc import decode_preamble
from siglent_sds2354xhd.waveform import Waveform


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


def tiny(n=5, t0=0.0, dt=1e-9):
    return Waveform("C1", "BYTE", array("b", list(range(n))), 0.1, 0.0, t0, dt, 0,
                    decode_preamble(REAL_DESCRIPTOR))


def test_save_csv_with_sidecar(scope, data):
    wf = scope.fetch_waveform("C1", points=200)
    out = save_waveform(wf, "w.csv")
    lines = (data / "w.csv").read_text().splitlines()
    assert lines[0] == "time_s,volts" and len(lines) == 201
    t, v = lines[1].split(",")
    assert float(t) == wf.t0 and float(v) == pytest.approx(wf.codes[0] * wf.gain)
    meta = json.loads((data / "w.csv.json").read_text())
    assert meta["points"] == 200 and meta["source"] == "C1" and meta["data_file"] == "w.csv"
    assert meta["stats"]["count"] == 200 and meta["preamble"]["descriptor_name"] == "WAVEDESC"
    assert meta["volts_per_code"] == pytest.approx(1 / 30)
    assert out["data_file"].endswith("w.csv") and out["metadata_file"].endswith("w.csv.json")
    assert sorted(p.name for p in data.iterdir()) == ["w.csv", "w.csv.json"]  # no temp files left


def test_csv_times_do_not_collapse_with_large_delay(data):
    save_waveform(tiny(6, t0=-5.0, dt=5e-10), "p.csv")
    ts = [row.split(",")[0] for row in (data / "p.csv").read_text().splitlines()[1:]]
    assert len(set(ts)) == 6 and float(ts[1]) - float(ts[0]) == pytest.approx(5e-10, rel=1e-3)


def test_save_npy_is_loadable_format(scope, data):
    wf = scope.fetch_waveform("C1", points=300, width="WORD")
    save_waveform(wf, "w.npy", fmt="npy")
    raw = (data / "w.npy").read_bytes()
    assert raw[:6] == b"\x93NUMPY" and raw[6:8] == b"\x01\x00"
    hlen = struct.unpack("<H", raw[8:10])[0]
    header = raw[10:10 + hlen].decode("latin1")
    assert "'<i2'" in header and "(300,)" in header and (10 + hlen) % 64 == 0 and header.endswith("\n")
    d = array("h")
    d.frombytes(raw[10 + hlen:])
    assert list(d) == list(wf.codes)


def test_two_formats_of_one_name_do_not_share_a_sidecar(data):
    save_waveform(tiny(), "same.csv")
    save_waveform(tiny(), "same.npy", fmt="npy")
    assert {p.name for p in data.iterdir()} == {"same.csv", "same.csv.json", "same.npy", "same.npy.json"}


def test_overwrite_and_collisions(scope, data):
    wf = scope.fetch_waveform("C1", points=10)
    save_waveform(wf, "w.csv")
    with pytest.raises(ScopeError, match="already exists"):
        save_waveform(wf, "w.csv")
    save_waveform(wf, "w.csv", overwrite=True)
    with pytest.raises(ScopeError, match="format"):
        save_waveform(wf, None, fmt="xls")


def test_json_data_suffix_refused_and_nothing_written(data):
    with pytest.raises(ScopeError, match=r"\.json"):
        save_waveform(tiny(), "clobber.json")
    assert not list(data.glob("clobber*"))


def test_empty_waveform_leaves_nothing_behind(data):
    wf = tiny(0)
    for fmt in ("csv", "npy"):
        with pytest.raises(ScopeError, match="empty"):
            save_waveform(wf, f"e.{fmt}", fmt)
    assert not list(data.glob("e*"))


def test_paths_are_confined_to_the_data_directory(data, tmp_path):
    for bad in ("../../escaped/x.png", "../x.png", str(tmp_path / "outside.png"), "/etc/x.png", "~/x.png", "a/../../x.png"):
        with pytest.raises(ScopeError, match="outside the data directory"):
            resolve_output(bad, "s", "png")
    assert resolve_output("sub/x.png", "s", "png") == data.resolve() / "sub" / "x.png"
    assert resolve_output(str(data / "ok.png"), "s", "png") == data.resolve() / "ok.png"
    with pytest.raises(ScopeError):
        resolve_output(str(data), "s", "png")  # the directory itself


def test_symlinks_are_refused(data, tmp_path):
    data.mkdir()
    target = tmp_path / "victim.txt"
    (data / "link.png").symlink_to(target)
    for overwrite in (False, True):
        with pytest.raises(ScopeError, match="symlink"):
            save_png(b"PNG", "link.png", overwrite)
    assert not target.exists()
    (tmp_path / "elsewhere").mkdir()
    (data / "dirlink").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ScopeError, match="symlink"):
        save_png(b"PNG", "dirlink/x.png")
    assert not list((tmp_path / "elsewhere").iterdir())
    (data / "side.csv.json").symlink_to(target)  # a planted sidecar name
    with pytest.raises(ScopeError, match="already exists"):
        save_waveform(tiny(), "side.csv", overwrite=True)
    assert not target.exists() and not (data / "side.csv").exists()


def test_default_names_are_unique_within_a_second(data):
    names = {str(save_png(b"PNG", None)) for _ in range(3)}
    assert len(names) == 3
    first = resolve_output(None, "s", "png")
    assert first.parent == data.resolve() and first.name.startswith("s-")


def test_screenshot_write_is_atomic_and_exact(data):
    out = save_png(b"\x89PNG-data", "shot.png")
    assert out.read_bytes() == b"\x89PNG-data" and (out.stat().st_mode & 0o777) == 0o644
    assert [p.name for p in data.iterdir()] == ["shot.png"]


def test_a_failed_write_leaves_no_partial_file(data, monkeypatch):
    wf = tiny()
    monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left")))
    with pytest.raises(ScopeError, match="cannot write"):
        save_waveform(wf, "w.csv")
    assert not list(data.glob("*"))


def test_csv_limit_message(data, monkeypatch):
    monkeypatch.setattr("siglent_sds2354xhd.files.CSV_MAX_POINTS", 3)
    with pytest.raises(ScopeError, match="too many for CSV"):
        save_waveform(tiny(5), "big.csv")

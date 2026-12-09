"""Writing captured data to disk: confined paths, atomic writes, CSV, NPY and JSON metadata.

Everything is written inside the data directory (`$SDS2354XHD_DATA_DIR`, default
a `sds2354xhd` directory under the system temp directory). A path outside it, or
reaching it through a symlink, is refused; a file is never replaced unless
`overwrite` is given; files appear atomically (written to a temporary file in the
same directory, then linked or renamed into place), and a failure leaves no
partial file or orphan.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import time
from array import array
from pathlib import Path
from typing import Callable, IO

from .errors import ScopeError
from .waveform import Waveform

CSV_MAX_POINTS = 5_000_000


def data_dir() -> Path:
    return Path(os.environ.get("SDS2354XHD_DATA_DIR") or Path(tempfile.gettempdir()) / "sds2354xhd")


def _base() -> tuple[Path, Path]:
    """(real path of the data directory, its path as configured)."""
    configured = data_dir()
    return Path(os.path.realpath(configured)), Path(os.path.normpath(configured.absolute()))


# Over MCP a file is never replaced (there is no overwrite argument): the way out is a different name. The CLI has `--overwrite`.
_EXISTS_HOW = ("choose another path, or leave the path out to get a new timestamped file (nothing was replaced; the MCP tools never "
               "replace a file; the command line has --overwrite)")


def resolve_output(path: str | None, stem: str, ext: str, overwrite: bool = False) -> Path:
    """Where to write. No path: a new timestamped file in the data directory.
    A relative path is taken inside it. The result is inside the data directory,
    reached through no symlink, and does not exist unless `overwrite`. Nothing is
    created here (the directory is made when the file is written), so a refused
    request leaves no trace."""
    try:
        return _resolve_output(path, stem, ext, overwrite)
    except OSError as e:  # a name too long for the file system, and the like
        raise ScopeError(f"cannot use that output path: {e.strerror or e}") from e


def _resolve_output(path: str | None, stem: str, ext: str, overwrite: bool) -> Path:
    real, configured = _base()
    if path:
        p = Path(path).expanduser()
        lexical = Path(os.path.normpath(p if p.is_absolute() else configured / p))
        rel = None
        for root in (configured, real):
            try:
                rel = lexical.relative_to(root)
                break
            except ValueError:
                continue
        if rel is None or not rel.parts:
            raise ScopeError(f"{path!r} is outside the data directory {configured}: files are only "
                             "written inside it")
        out = real / rel
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        out = real / f"{stem}-{stamp}.{ext}"
        n = 1
        while os.path.lexists(out):
            out = real / f"{stem}-{stamp}-{n}.{ext}"
            n += 1
    cur = real
    for part in out.relative_to(real).parts:
        if len(part.encode("utf-8", errors="replace")) > 200:
            raise ScopeError(f"a path component is too long ({len(part)} characters; the limit is 200)")
        cur = cur / part
        if cur.is_symlink():
            raise ScopeError(f"{cur} is a symlink: refused")
    if out.is_dir():
        raise ScopeError(f"{out} is a directory")
    if out.exists() and not overwrite:
        raise ScopeError(f"{out} already exists: {_EXISTS_HOW}")
    return out


def _stage(final: Path, writer: Callable[[IO[bytes]], None]) -> Path:
    """Write to a temporary file next to `final` and return its path."""
    final.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=final.parent, prefix=".sds-", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            writer(f)
        os.chmod(tmp, 0o644)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _publish(tmp: Path, final: Path, overwrite: bool) -> None:
    try:
        if overwrite:
            os.replace(tmp, final)
        else:
            try:
                os.link(tmp, final)  # fails if `final` appeared meanwhile
            finally:
                tmp.unlink(missing_ok=True)
    except FileExistsError:
        raise ScopeError(f"{final} already exists: {_EXISTS_HOW}") from None
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise ScopeError(f"cannot write {final}: {e.strerror}") from e


def write_bytes(out: Path, data: bytes, overwrite: bool = False) -> None:
    """Atomically create `out` (already resolved by resolve_output)."""
    try:
        tmp = _stage(out, lambda f: f.write(data))
    except OSError as e:
        raise ScopeError(f"cannot write {out}: {e.strerror}") from e
    _publish(tmp, out, overwrite)


def save_png(png: bytes, path: str | None, overwrite: bool = False) -> Path:
    out = resolve_output(path, "screenshot", "png", overwrite)
    write_bytes(out, png, overwrite)
    return out


def npy_bytes_header(descr: str, count: int) -> bytes:
    """Header of a NumPy .npy v1.0 file for a 1-D little-endian array."""
    d = f"{{'descr': '{descr}', 'fortran_order': False, 'shape': ({count},), }}"
    total = 10 + len(d) + 1
    d += " " * (-total % 64) + "\n"
    return b"\x93NUMPY" + b"\x01\x00" + struct.pack("<H", len(d)) + d.encode("latin1")


def check_waveform_output(path: str | None, stem: str, fmt: str, overwrite: bool = False) -> tuple[Path, Path]:
    """(data file, sidecar) for a waveform, refusing a bad path, an existing data file AND an existing sidecar. Sends nothing and
    creates nothing: callers use it BEFORE anything is sent to the scope (the acquisition is not stopped for a save that cannot happen)."""
    out = resolve_output(path, stem, fmt, overwrite)
    if out.suffix.lower() == ".json":
        raise ScopeError("the data file may not end in .json: that is the metadata file's name")
    side = out.with_name(out.name + ".json")
    if os.path.lexists(side) and (side.is_symlink() or not overwrite):
        raise ScopeError(f"{side} already exists: {_EXISTS_HOW}")
    return out, side


def save_waveform(wf: Waveform, path: str | None, fmt: str = "csv", overwrite: bool = False) -> dict:
    """Write the waveform and a JSON sidecar (`<data file>.json`). `csv`: time,volts
    rows. `npy`: the raw sample codes (int8/int16) loadable with numpy.load; scale
    them with the sidecar's volts_per_code and volts_offset. Returns the file names."""
    if fmt not in ("csv", "npy"):
        raise ScopeError("format must be 'csv' or 'npy'")
    if fmt == "csv" and wf.count > CSV_MAX_POINTS:
        raise ScopeError(f"{wf.count} points is too many for CSV (limit {CSV_MAX_POINTS}); use format 'npy'")
    meta = wf.metadata()  # raises for an empty record, before anything is written
    out, side = check_waveform_output(path, f"waveform-{wf.source}", fmt, overwrite)
    meta["data_file"] = out.name
    meta["data_format"] = fmt

    def write_data(f: IO[bytes]) -> None:
        if fmt == "csv":
            g, o, t0, dt = wf.gain, wf.offset, wf.t0, wf.dt
            f.write(b"time_s,volts\n")
            # times in repr form (shortest exact round trip): a fixed number of
            # digits collapses neighbouring samples when t0 is large
            for lo in range(0, wf.count, 50_000):
                rows = (f"{t0 + i * dt!r},{wf.codes[i] * g + o:.7e}\n" for i in range(lo, min(lo + 50_000, wf.count)))
                f.write("".join(rows).encode("ascii"))
        else:
            codes = wf.codes
            if codes.itemsize > 1 and sys.byteorder == "big":  # pragma: no cover
                codes = array(codes.typecode, codes)
                codes.byteswap()
            f.write(npy_bytes_header("|i1" if codes.itemsize == 1 else "<i2", len(codes)))
            f.write(codes.tobytes())

    try:
        data_tmp = _stage(out, write_data)
        try:
            side_tmp = _stage(side, lambda f: f.write((json.dumps(meta, indent=2) + "\n").encode("ascii")))
        except BaseException:
            data_tmp.unlink(missing_ok=True)
            raise
    except OSError as e:
        raise ScopeError(f"cannot write {out}: {e.strerror}") from e
    try:
        _publish(data_tmp, out, overwrite)
    except ScopeError:
        side_tmp.unlink(missing_ok=True)
        raise
    try:
        _publish(side_tmp, side, overwrite)
    except ScopeError:
        out.unlink(missing_ok=True)
        raise
    return {"data_file": str(out), "metadata_file": str(side), "format": fmt}

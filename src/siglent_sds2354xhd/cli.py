"""Command-line control of the SDS2354X HD. Every command opens the scope, does
one thing and releases it, so it can run alongside the MCP server."""

from __future__ import annotations

import argparse
import json
import os
import sys

from .errors import SdsError, with_notes
from .files import check_waveform_output, resolve_output, save_png, save_waveform
from .safety import check_raw
from . import signals
from .scope import Scope, connect
from .transport import TRANSPORT_MODES


def _print(obj) -> None:
    print(json.dumps(obj, indent=2) if not isinstance(obj, str) else obj)


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="sds2354xhd", description=__doc__)
    ap.add_argument("--serial", help="the unit's serial number (default $SDS2354XHD_SERIAL, else the only scope found): the USB serial, "
                    "the serial announced on the network and the one in the *IDN? reply")
    ap.add_argument("--transport", dest="mode", choices=TRANSPORT_MODES, help="how to reach the scope (default $SDS2354XHD_TRANSPORT, else auto): "
                    "auto = USB if a scope is there, else discover it on the network; usb = USB only; lan = network only")
    ap.add_argument("--host", help="use the scope's LAN socket at this host name or address (no discovery, no fallback); the SCPI "
                    "port is plain text and unauthenticated: trusted networks only; the scope serves one network client at a time")
    ap.add_argument("--port", type=int, default=5025, help="TCP port for --host, or for the default announced name (default 5025)")
    ap.add_argument("--timeout", type=float, default=5.0, help="reply timeout in seconds (default 5)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices", help="list SDS2000X HD scopes on USB without opening them")
    sub.add_parser("idn", help="identify the scope and list its options")
    p = sub.add_parser("status", help="full state snapshot as JSON")
    p.add_argument("--no-acquisition-check", action="store_true", help="skip the acquisition-liveness check (it waits 0.3 to 3 s)")
    p.add_argument("--clear-leftover", action="store_true", help="first remove what the leftover record holds (what earlier sessions "
                   "left changed; an unreadable record too) and show what was removed; the removal itself sends nothing to the scope, the status "
                   "queries follow as usual")
    sub.add_parser("errors", help="pop the error queue until it is empty")
    p = sub.add_parser("screenshot", help="save the screen as a PNG")
    p.add_argument("-o", "--output", help="file to write, inside the data directory (default: a new timestamped file there)")
    p.add_argument("--overwrite", action="store_true")
    p = sub.add_parser("waveform", help="read a channel's waveform to a file and print its summary")
    p.add_argument("channel", choices=("C1", "C2", "C3", "C4", "1", "2", "3", "4"))
    p.add_argument("-o", "--output", help="data file inside the data directory (default: a new timestamped file there); metadata goes to <file>.json")
    p.add_argument("--format", choices=("csv", "npy"), default="csv")
    p.add_argument("--width", choices=("BYTE", "WORD"), default="BYTE")
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--points", type=int)
    p.add_argument("--stop", action="store_true", help="stop the acquisition first and leave it stopped (without it a RUNNING AUTO or NORMal acquisition is stopped for the read and run again; any other running state is refused)")
    p.add_argument("--no-acquisition-check", action="store_true", help="skip the acquisition-liveness check")
    p.add_argument("--overwrite", action="store_true")
    p = sub.add_parser("self-cal", help="self-calibration in ONE process: start, no traffic for the quiet period, then `*IDN?` and the error "
                                        "queue (blocks 15+ minutes; every input must be disconnected)")
    p.add_argument("--confirm", action="store_true", help="you understand the scope is unreachable for minutes")
    p.add_argument("--inputs-disconnected", action="store_true", help="every input and the probe compensation output are disconnected")
    p.add_argument("--quiet-s", type=float, default=900.0, help="seconds without any USB traffic (default 900, minimum 300)")
    p = sub.add_parser("self-cal-finish", help="close a recorded self-calibration out (after a killed `self-cal`); --clear only removes the record")
    p.add_argument("--clear", action="store_true", help="remove the record without any USB traffic: ONLY the person at the instrument, "
                   "after looking at the scope's screen; refused before the deadline")
    p.add_argument("--owner-checked-screen", action="store_true", help="the person at the instrument has looked at the screen and "
                   "confirms no calibration is in progress (required with --clear)")
    sub.add_parser("release-panel", help="give the front panel and touch screen back if the remote lock is ON (sends REMote OFF only)")
    p = sub.add_parser("raw", help="send one SCPI line (only what the raw allow-list permits); prints the reply to a query")
    p.add_argument("line")
    return ap


def _channel(text: str) -> str:
    """`1` or `c1` or `C1` -> `C1` (only to name the default file; the driver validates the source itself)."""
    return text.upper() if text.upper().startswith("C") else f"C{text}"


def _run(args, scope: Scope) -> int:
    if args.cmd == "idn":
        _print({**scope.identify().to_dict(), "options": scope.options(), "transport": scope.transport.name, "selected_by": scope.selected_by})
    elif args.cmd == "status":
        cleared = scope.clear_leftover() if args.clear_leftover else None
        snap = scope.snapshot(check_acquisition=not args.no_acquisition_check)
        snap["link"] = {"transport": scope.transport.name, "selected_by": scope.selected_by}
        if cleared is not None:
            snap["leftover"]["cleared"] = cleared
        _print(snap)
    elif args.cmd == "errors":
        _print({"errors": [e.to_dict() for e in scope.errors()]})
    elif args.cmd == "screenshot":
        png = scope.screenshot()
        print(save_png(png, args.output, args.overwrite))
    elif args.cmd == "waveform":
        wf = scope.fetch_waveform(args.channel, width=args.width, start=args.start, points=args.points,
                                  stop_first=args.stop, check_acquisition=not args.no_acquisition_check)
        files = save_waveform(wf, args.output, args.format, args.overwrite)
        meta = wf.metadata()
        _print({"source": wf.source, "points": wf.count, "sample_rate_hz": wf.sample_rate,
                "stats_volts": meta["stats"], "files": files, "acquiring": wf.acquiring, "live_data": wf.live_data,
                "warnings": wf.warnings, "notes": wf.notes})
    elif args.cmd == "release-panel":
        _print(scope.release_panel())
    elif args.cmd == "self-cal":
        _print(scope.self_calibrate(confirm=args.confirm, inputs_disconnected=args.inputs_disconnected, quiet_s=args.quiet_s,
                                    deadline_s=max(1800.0, args.quiet_s + 900.0)))
    elif args.cmd == "self-cal-finish":
        _print(scope.self_cal_finish())
    elif args.cmd == "raw":
        _, is_query, _ = check_raw(args.line)
        if is_query:
            print(scope.raw_query(args.line))
        else:
            scope.raw_write(args.line)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    # SIGINT and SIGTERM end the command in order: the first raises `StopRequested` (a KeyboardInterrupt) in this thread, so the
    # interrupt paths of the driver run (nothing more is sent, the session is closed as "interrupted"); a second signal while that
    # is going on is ignored with a line on stderr. Installed here, by the entry point, never by the library (signals.py).
    with signals.installed("raise"):
        try:
            code = _main(args)
        except signals.StopRequested as e:
            _report_stop(args, e)
            return 128 + e.signum
        sig = signals.requested()
        if sig is not None:  # the signal came but a handler in the driver absorbed the exception: the command still counts as stopped
            print(f"stopped by {signals.signal_name(sig)}", file=sys.stderr)
            return 128 + sig
        return code


def _report_stop(args, e: signals.StopRequested) -> None:
    print(f"{e}: the command was abandoned, the session was closed and nothing more was sent to the scope. "
          "A command that had stopped the acquisition leaves it stopped (`sds2354xhd status` shows `leftover`).", file=sys.stderr)
    for note in getattr(e, "__notes__", ()):
        print(f"  {note}", file=sys.stderr)
    if args.cmd == "self-cal":
        print("  If the self-calibration had been started, its record stays and every session is refused until `self-cal-finish` has "
              "closed it out (after the quiet period); leave the scope alone until then.", file=sys.stderr)


def _main(args) -> int:
    try:
        if args.cmd == "devices":
            from .selfcal import gate
            from .transport import list_usb

            gate()  # listing reads USB descriptors: not while a self-calibration is recorded

            for d in list_usb():
                print(f"serial={d.serial or '?'} bus={d.bus} address={d.address} product={d.product}")
            return 0
        if args.cmd == "self-cal-finish" and args.clear:
            from .selfcal import clear_record  # no scope, no USB: works whatever state the instrument is in

            _print(clear_record(args.owner_checked_screen))
            return 0
        # a bad or existing output file is refused BEFORE the scope is opened: nothing is sent, nothing is stopped for a save that cannot happen
        if args.cmd == "screenshot":
            resolve_output(args.output, "screenshot", "png", args.overwrite)
        elif args.cmd == "waveform":
            check_waveform_output(args.output, f"waveform-{_channel(args.channel)}", args.format, args.overwrite)
        lan = {"host": args.host, "port": args.port} if args.host is not None else {}
        if args.host is None and args.port != 5025:
            lan["port"] = args.port
        mode = args.mode or (os.environ.get("SDS2354XHD_TRANSPORT") or "").strip().lower() or None
        if mode:
            lan["mode"] = mode
        with connect(serial=args.serial, timeout=args.timeout,
                     selfcal="finish" if args.cmd == "self-cal-finish" else "refuse", **lan) as scope:
            return _run(args, scope)
    except (SdsError, ValueError) as e:
        print(f"error: {with_notes(e)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

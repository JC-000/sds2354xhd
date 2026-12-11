"""USB wire traces of a set of scenarios, for the check that the LAN work changed nothing on the USB path.

`run_all()` runs each scenario against the REAL `UsbtmcTransport` on the fake USB device (backed by the fake scope) and returns, per
scenario, the command texts the device received (the `*ESE` token normalised), the number of control transfers and the endpoints that
were cleared. `tests/fixtures/usb_traces_1a0b5f4.json` holds the result of running this file against commit 1a0b5f4, the base of the LAN
change, with that commit's own sources; `tests/test_round49.py` runs it against the working tree and compares.
"""

from __future__ import annotations

import re

from fake_scope import FakeScope
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd.errors import SdsError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.transport import UsbtmcTransport


def _norm(commands: list[str]) -> list[str]:
    return [re.sub(r"^\*ESE \d+$", "*ESE <token>", c) for c in commands]


def _session(body, *, prepare=None):
    fake = FakeScope(points=1000)
    dev = FakeUsbDevice(fake.respond)
    t = UsbtmcTransport(device=dev, timeout=0.2, lock_timeout=0.5)
    s = Scope(t, sleep=lambda x: None, wallclock=fake.now, liveness_timeout=0.05, health_timeout=0.05, timeout=0.2, quiet_timeout=0.01)
    outcome = []
    try:
        s.sync()
        s.verify_identity()
        if prepare:
            prepare(fake, dev)
        try:
            body(s, fake, dev, outcome)
        except SdsError as e:
            outcome.append(type(e).__name__)
    finally:
        t.close()
    return {"commands": _norm(dev.commands), "ctrl": len(dev.ctrl_calls), "halts": list(dev.halts), "outcome": outcome}


def _basic(s, fake, dev, out):
    out.append(s.query(":TIMebase:SCALe?"))
    s.write(":TIMebase:SCALe 2.0E-06")
    out.append(s.query(":TIMebase:SCALe?"))
    fake.push_error(-222, "Data out of range")
    out.append([e.code for e in s.errors()])


def _unknown(s, fake, dev, out):
    try:
        s.query(":NOSUCH:THING?")
    except SdsError as e:
        out.append(type(e).__name__)
    out.append(s.query("*OPC?"))


def _health(s, fake, dev, out):
    out.append(s.health()["alive"])


def _lost_reply(s, fake, dev, out):
    dev.lose_next = True
    try:
        s.query(":TIMebase:SCALe?")
    except SdsError as e:
        out.append(type(e).__name__)
    out.append(s.query(":TIMebase:SCALe?"))


def _set_then_query(s, fake, dev, out):
    s.write(":TIMebase:SCALe 5.0E-06")
    out.append(s.query(":TIMebase:SCALe?"))
    out.append(s.query("*OPC?"))


def _screenshot(s, fake, dev, out):
    out.append(len(s.screenshot(timeout=0.5)))
    out.append(s.query("*OPC?"))


def _fetch(s, fake, dev, out):
    fake.advance(10)
    out.append(s.fetch_waveform("C1", points=200, stop_first=True).count)
    out.append(s.query("*OPC?"))


def _not_applicable(s, fake, dev, out):
    try:
        s.query(":HISTory:TIME?")
    except SdsError as e:
        out.append(type(e).__name__)
    out.append(s.query("*OPC?"))


SCENARIOS = {"basic": _basic, "unknown_query": _unknown, "health": _health, "lost_reply": _lost_reply,
             "set_then_query": _set_then_query, "screenshot": _screenshot, "fetch": _fetch, "not_applicable": _not_applicable}


def run_all() -> dict:
    return {name: _session(body) for name, body in SCENARIOS.items()}

"""Every command header the code can emit must exist in the guide-derived matrix (docs/research/command-matrix.json).
A misspelt or mis-abbreviated header costs a timeout and a -113 on the real unit."""

import asyncio
import json
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.scpi import forms
from test_wedge import TOOL_CALLS

MATRIX = json.loads((Path(__file__).parent.parent / "docs" / "research" / "command-matrix.json").read_text())["commands"]
HEADERS = [c["long_header"].lstrip(":").split(":") for c in MATRIX if c.get("long_header")]
# undocumented but answered common commands and the SDG-style generator are checked by their own tests
SKIP = ("*", "C1:", "VOLTPRT", "STL")


def part_matches(spelling: str, token: str) -> bool:
    m = re.fullmatch(r"([A-Za-z_]+)(\d*)", token)
    if not m:
        return False
    name, digits = m.group(1).upper(), m.group(2)
    base = re.sub(r"<\w+>$", "", spelling)
    if base != spelling:  # numbered: CHANnel<n>, P<n>; a letter for REF<r>
        if base.upper() == "REF" and re.fullmatch(r"REF[A-D]", token.upper()):
            return True
        return name in forms(base) and digits != ""
    lit = re.fullmatch(r"([A-Za-z_]+)(\d)", spelling)
    if lit:  # a literal digit in the spelling: SOURce1 -> SOUR1 or SOURCE1
        return name in forms(lit.group(1)) and digits == lit.group(2)
    return name in forms(spelling) and digits == ""


def known(header: str) -> bool:
    parts = header.lstrip(":").split(":")
    return any(len(p) == len(parts) and all(part_matches(a, b) for a, b in zip(p, parts)) for p in HEADERS)


def test_the_matcher_itself():
    assert known(":TRIG:EDGE:LEV") and known(":CHAN2:SCAL") and known(":MEAS:ADV:P3:VAL") and known(":REFA:DATA:SCAL")
    assert known(":SEAR:INT:SOUR") and known(":SEAR:INTerval:SOUR") and not known(":SEAR:INTe:SOUR")  # INTe is neither form
    assert not known(":TRIGger:BOGUS") and not known(":CHAN:SCAL")


@pytest.fixture
def tools_all(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
        s.allow_unverified = True
        yield s

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    return fake


def test_every_header_the_tools_emit_is_in_the_matrix(tools_all):
    fake = tools_all
    fake.state["MEASure"] = fake.state["MTESt"] = fake.state["SEARch"] = True
    fake.state["MEASure:MODE"] = "ADVanced"
    fake.state["CURSor"] = True
    for state in ("default", "features on"):
        for name, args in TOOL_CALLS:
            try:
                asyncio.run(srv.mcp.call_tool(name, args))
            except Exception:  # refusals are fine here: only what was SENT matters
                pass
            if fake.wedged:
                fake.reset_wedge()
        fake.generic[(("HISTORY", ""),)] = "ON"
        fake.generic[(("DECODE", ""),)] = "ON"
        fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    bad = sorted({c.split(" ")[0].rstrip("?") for c in fake.commands()
                  if not c.startswith(SKIP) and not known(c.split(" ")[0].rstrip("?"))})
    assert not bad, f"headers not in the matrix: {bad}"

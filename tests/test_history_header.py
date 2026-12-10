"""The history subsystem answers only the full header `HISTory` on the real unit (2026-12-09: `:HIST?` and every `:HIST:...` were
undefined headers, -113, no reply; seen live through the MCP server at 17:38). The driver must never send the short form."""

import asyncio
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

import siglent_sds2354xhd.mcp_server as srv
from fake_scope import FakeScope
from siglent_sds2354xhd.scope import Scope

SRC = Path(srv.__file__).parent


@pytest.fixture
def fake(monkeypatch):
    f = FakeScope()

    @contextmanager
    def connect(**kw):
        yield Scope(f, sleep=lambda s: None, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    return f


def test_mcp_history_play_with_history_on_sends_only_the_full_header(fake):
    fake.generic[(("HISTORY", ""),)] = "ON"
    asyncio.run(srv.mcp.call_tool("sds_history", {"settings": {"play": "BACKWards"}}))
    cmds = fake.commands()
    assert ":HISTory?" in cmds
    assert any(c.startswith(":HISTory:PLAY BACKWards") for c in cmds)
    assert not [c for c in cmds if re.match(r"(?i):?HIST(?![a-z])", c)], cmds
    assert fake.errors == []


@pytest.mark.parametrize("command", [":HIST?", ":hist?", ":HIST:FRAM?", ":HIST:TIME?", ":HIST:PLAY BACKWards", ":HIST:INT 1E-6"])
def test_the_fake_rejects_the_short_history_header_like_the_unit(command):
    fake = FakeScope()
    assert fake.respond(command) is None
    assert fake.errors and fake.errors[0].startswith("-113")
    assert fake.respond(":HISTory?") is not None  # the full spelling is accepted, in any case
    assert fake.respond(":history?") is not None


def test_no_command_string_in_the_driver_uses_the_short_history_header():
    short = re.compile(r"""[:"'`]HIST(?![A-Za-z])""", re.I)
    offenders = [f"{p.name}:{n}: {line.strip()}" for p in sorted(SRC.glob("*.py"))
                 for n, line in enumerate(p.read_text().splitlines(), 1) if short.search(line)]
    assert offenders == []

"""A query that gets no reply while the unit logs -200 and then answers the whole follow-up is `NotApplicableNow`, not a hang
(live evidence 2026-12-09: more than a dozen such queries, the unit alive after every one; only `:CURSor:MITem?` hung it, five of
five). Silence on any step of the follow-up is still the hang signature (tests/test_resilience.py has the per-step cases)."""

import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd import leftover
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NoReply, NotApplicableNow, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.scpi import ScpiError


def mk(**kw):
    fake = FakeScope(**kw)
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01, health_timeout=0.01)


def silent_with(fake, command, *codes, once=False):
    """`command` gets no reply and the queue gets `codes` (-200 and so on); everything else is answered by the fake."""
    orig = fake.respond
    left = [1 if once else 10 ** 9]

    def respond(c):
        if c.strip().upper() == command.upper() and left[0] > 0:
            left[0] -= 1
            for code in codes:
                fake.push_error(code, "Execution error" if code == -200 else "Undefined header")
            return None
        return orig(c)

    fake.respond = respond


# ------------------------------------------------------------------------------ A: the decision
def test_a_missed_reply_with_minus_200_and_an_answered_follow_up_is_not_applicable_and_latches_nothing():
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?", -200)
    with pytest.raises(NotApplicableNow) as ei:
        s.query(":TIM:SCAL?")
    e = ei.value
    assert isinstance(e, NoReply) and not isinstance(e, InstrumentUnresponsive)  # callers that catch NoReply keep working
    assert [x.code for x in e.errors] == [-200] and "wait and try again" in str(e) and "hang" in str(e) and "still starting up" in str(e)
    assert not s.dead and s._missed_reply is None and not s.out_of_step
    assert fake.errors == []  # the queue was read to its end


def test_the_follow_up_is_the_liveness_query_the_queue_to_its_end_and_the_liveness_query_again():
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?", -200)
    s.sync_method = "idn"
    start = len(fake.commands())
    with pytest.raises(NotApplicableNow):
        s.query(":TIM:SCAL?")
    sent = fake.commands()[start:]
    assert sent == [":TIM:SCAL?", "*IDN?", ":SYST:ERR?", ":SYST:ERR?", "*IDN?"]  # nothing else, no retry


def test_the_reply_stream_is_in_step_afterwards_no_late_reply_for_a_rejected_query():
    """The unit rejected the query, so it produced no reply; and a reply whose request timed out is lost, not queued (measured).
    Even a late stray left on the wire is discarded by the liveness query, so the next queries get their own replies."""
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?", -200)
    orig = fake.respond

    late = [True]

    def respond(c):
        if c.strip().upper() == "*IDN?" and late[0]:
            late[0] = False
            fake.replies.append(b"7.7E-09\n")  # a late answer to the rejected query, should the unit ever send one: read first
        return orig(c)

    fake.respond = respond
    with pytest.raises(NotApplicableNow):
        s.query(":TIM:SCAL?")
    assert s.query("*OPC?") == "1" and s.query(":CHAN1:SWIT?").strip().upper() in ("ON", "OFF", "1", "0")
    assert s.query("*IDN?").startswith("Siglent")


def test_a_plain_minus_113_is_still_a_plain_missed_reply():
    fake, s = mk()
    with pytest.raises(NoReply) as ei:
        s.query(":ACQ:AVER?")
    assert type(ei.value) is NoReply and not s.dead and [x.code for x in ei.value.errors] == [-113]


def test_minus_200_together_with_other_entries_is_not_a_pattern_seen_alive_and_latches():
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?", -200, -113)
    with pytest.raises(InstrumentUnresponsive, match="treated as probably hung"):
        s.query(":TIM:SCAL?")
    assert s.dead


def test_minus_200_in_a_queue_that_cannot_be_read_to_its_end_latches():
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?")  # no -200 pushed by the fake: the patched drain supplies it

    def drain(timeout, limit=32, into=None):
        into.append(ScpiError(-200, "Execution error"))
        raise ScopeError("replies are out of step")

    s._drain = drain
    with pytest.raises(InstrumentUnresponsive):
        s.query(":TIM:SCAL?")
    assert s.dead


def test_every_missed_reply_path_that_used_to_latch_on_minus_200_now_asks_the_same_question():
    """The wait after a setter (`*OPC?`) and the typed reads go through the same rule: no special case anywhere."""
    fake, s = mk()
    silent_with(fake, "*OPC?", -200)
    with pytest.raises(NotApplicableNow):
        s.query("*OPC?")
    assert not s.dead


# ------------------------------------------------------------------------------ round 37 fixes
def _die_after_miss(sync, delay, codes=(-200,)):
    """The unit misses `:TIM:SCAL?`, queues `codes` and then answers `delay` more commands before it dies. Returns (verdict, dead, sent)."""
    Scope._ese_disabled = None
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01, health_timeout=0.01)
    if sync:
        s.sync()
    orig = fake.respond

    def respond(c):
        if c.strip().upper() == ":TIM:SCAL?":
            for code in codes:
                fake.push_error(code, "Execution error")
            if delay is not None:
                fake.countdown = delay
            return None
        return orig(c)

    fake.respond = respond
    start = len(fake.log)
    try:
        s.query(":TIM:SCAL?")
        verdict = "answered"
    except Exception as e:  # noqa: BLE001
        verdict = type(e).__name__
    return verdict, bool(s.dead), [c for c, _ in fake.log[start:]]


@pytest.mark.parametrize("sync", [False, True])
def test_r37_1_a_unit_that_dies_after_the_error_queue_costs_exactly_one_more_query(sync):
    seen_tail = False
    for delay in range(0, 14):
        verdict, dead, sent = _die_after_miss(sync, delay)
        if verdict == "NotApplicableNow":
            continue
        assert dead and verdict == "InstrumentUnresponsive"
        errs = [i for i, c in enumerate(sent) if c == ":SYST:ERR?"]
        if len(errs) == 2 and sent[-3:] == [":SYST:ERR?", ":SYST:ERR?", "*IDN?"]:
            seen_tail = True
            # after the queue was read: ONE `*IDN?`, no `*ESE` write or put-back, no second try
            assert sent[errs[-1] + 1:] == ["*IDN?"]
        if errs:
            assert [c for c in sent[errs[-1] + 1:]].count("*IDN?") <= 1
            assert not any(c.upper().startswith("*ESE") for c in sent[errs[-1] + 1:])
    assert seen_tail


def test_r37_1_the_final_check_latches_with_a_message_that_names_the_command():
    verdict, dead, sent = _die_after_miss(False, 3)
    assert verdict == "InstrumentUnresponsive" and dead and sent[-1] == "*IDN?"
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?", -200)
    s.sync_method = "idn"
    fake.countdown = 3  # the miss itself counts as a command: dies after the second queue read
    with pytest.raises(InstrumentUnresponsive, match=r":TIM:SCAL\?.*follow-up got no reply either"):
        s.query(":TIM:SCAL?")


def test_r37_2_a_queue_that_is_not_empty_after_the_read_cap_is_not_read_to_its_end_and_latches():
    fake, s = mk()
    silent_with(fake, ":TIM:SCAL?", *([-200] * 40))
    with pytest.raises(InstrumentUnresponsive, match="cap"):
        s.query(":TIM:SCAL?")
    assert s.dead


def test_r37_5_slow_write_opc_silence_with_minus_200_latches_and_names_the_minus_200():
    fake, s = mk()
    silent_with(fake, "*OPC?", -200)
    with pytest.raises(InstrumentUnresponsive, match="-200"):
        s.slow_write(":TIM:SCAL 1E-3")
    assert s.dead


def test_r37_7_a_waveform_fetch_that_misses_a_reply_with_minus_200_sends_nothing_afterwards():
    for target in (":WAV:DATA?", ":WAV:PRE?"):
        Scope._ese_disabled = None
        fake = FakeScope()
        s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01, health_timeout=0.01)
        orig = fake.respond
        miss = []

        def respond(c, fake=fake, orig=orig, miss=miss, target=target):
            if c.strip().upper() == target and not miss:
                miss.append(len(fake.log))
                fake.push_error(-200, "Execution error")
                return None
            return orig(c)

        fake.respond = respond
        with pytest.raises(NoReply):
            s.fetch_waveform(1, points=100)
        after = [c for c, _ in fake.log[miss[0]:]]  # the missed query is logged before `respond` runs: this is what came after it
        # only the follow-up of the missed reply: no status read, no `:WAV:` pointer write, no run
        assert not any(c.upper().startswith((":WAV:", ":TRIG:RUN", ":TRIG:STAT")) for c in after), after
        assert after == ["*IDN?", ":SYST:ERR?", ":SYST:ERR?", "*IDN?"], after


# ------------------------------------------------------------------------------ D: the session
@pytest.fixture
def opened(monkeypatch):
    fake = FakeScope()
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    monkeypatch.setattr(srv, "_unresponsive", None)
    monkeypatch.setattr(srv, "_transport_failures", 0)
    return fake


def run_tool(name, args=None):
    return asyncio.run(srv.mcp.call_tool(name, args or {}))


def text_of(out):
    return out.content[0].text if hasattr(out, "content") else json.dumps(out)


def test_a_tool_call_that_hits_not_applicable_returns_an_error_and_does_not_poison_the_session(opened):
    silent_with(opened, ":TIM:SCAL?", -200, once=True)
    with pytest.raises(ToolError, match="wait and try again") as ei:
        run_tool("sds_raw_query", {"command": ":TIM:SCAL?"})
    assert "latched" not in str(ei.value) and "forced power-off" not in str(ei.value)
    assert srv._unresponsive is None and srv._transport_failures == 0
    # the session ended in order: no leftover marker says "interrupted" or "reply outstanding"
    status, data = leftover.read(1e12)
    assert status == leftover.ABSENT or "session" not in data, data
    # the next calls go through, and the health check is clean
    out = run_tool("sds_health_check")
    body = text_of(out)
    assert '"alive": true' in body and '"errors": []' in body
    assert srv._unresponsive is None
    assert run_tool("sds_status")  # and a normal tool still works
    assert opened.errors == [] and not opened.wedged


def test_the_next_session_does_not_report_a_hung_or_interrupted_predecessor(opened):
    silent_with(opened, ":TIM:SCAL?", -200, once=True)
    with pytest.raises(ToolError):
        run_tool("sds_raw_query", {"command": ":TIM:SCAL?"})
    body = text_of(run_tool("sds_status"))
    assert "previous_session" not in body and "interrupted" not in body and "hung" not in body.lower()


def test_a_unit_that_dies_after_the_error_queue_still_latches_the_server(opened):
    """The other side of the same rule, through the MCP layer: silence on the final liveness query is the hang signature."""
    orig = opened.respond

    def respond(c):
        if c.strip().upper() == ":TIM:SCAL?":
            opened.push_error(-200, "Execution error")
            opened.countdown = 3  # *IDN?, the two error-queue reads: answered; the final *IDN? is not
            return None
        return orig(c)

    opened.respond = respond
    with pytest.raises(ToolError, match="forced power-off"):
        run_tool("sds_raw_query", {"command": ":TIM:SCAL?"})
    assert srv._unresponsive
    with pytest.raises(ToolError, match="latched"):
        run_tool("sds_status")

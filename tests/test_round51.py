"""Round 51 (review of the round-50 fixes): a suspect stream with no `*ESE` original fails closed instead of reading the original from
it; the sync's `*ESE?` reads over LAN wait the whole budget and a read-back is made only after a completed exchange; a unit that
trickles strays ends the call (twice the budget) and the session is closed; no `:TRIG:RUN` after a missed confirmation of the pointer
restore; the docs carry the probe's counts exactly."""

import threading
import time
from pathlib import Path

import pytest

import siglent_sds2354xhd.scope as scope_mod
from siglent_sds2354xhd.errors import TransportError
from test_lan_transport import make_scope, sock_transport
from test_round50 import HoldServer, check_in_step, force_tokens, interrupt_in_pending_read, run_fetch, session  # noqa: F401
from fake_scope import FakeScope

from test_round50 import opened, srv  # noqa: F401  (fixtures)

REPO = Path(__file__).resolve().parent.parent


class SlowServer(HoldServer):
    """HoldServer with `delays[text] = [seconds, ...]` (one entry per arrival of that command, in order) and a delay of the first
    `:SYST:ERR?` that follows a `:WAV:DATA?` (the pointer restore's confirmation)."""

    def __init__(self, *a, **k):
        self.delays: dict[str, list[float]] = {}
        self.slow_restore_confirmation = 0.0
        self._data_seen = False
        super().__init__(*a, **k)

    def _answer(self, text):
        lst = self.delays.get(text)
        if lst:
            wait = lst.pop(0)
            if wait:
                self.delay[text] = wait
        if text == ":WAV:DATA?":
            self._data_seen = True
        elif text == ":SYST:ERR?" and self._data_seen and self.slow_restore_confirmation:
            self.delay[text] = self.slow_restore_confirmation
            self.slow_restore_confirmation = 0.0
        return super()._answer(text)


@pytest.fixture
def slow():
    s = SlowServer(FakeScope(points=2000))
    yield s
    s.close()


# ------------------------------------------------------------------------------------------------------------ R51-1
def test_a_suspect_stream_with_no_ese_original_fails_closed(slow, opened):
    """A second `Scope` (no `*ESE` original of its own) on a transport whose stream is suspect, a late 48 in it: the original is not read."""
    a = session(slow, opened)
    orig = slow.fake.ese
    t = a.transport
    b = make_scope(t, slow.fake)
    t.stream_suspect = True
    slow.inject(b"48\n")
    n = len(slow.log)
    b.sync()
    sent = slow.log[n:]
    assert "*ESE?" not in sent and not any(c.startswith("*ESE ") for c in sent), sent  # nothing of the `*ESE` route was sent
    assert slow.fake.ese == orig and b.sync_method == "idn"
    notes = " ".join(b.sync_info["notes"])
    assert "no *ESE original to realign with" in notes and "restored as found" not in notes and "read back as" not in notes


# ------------------------------------------------------------------------------------------------------------ R51-2
def test_a_slow_single_token_in_a_suspect_sync_keeps_the_route_and_notes_nothing_false(slow, opened, monkeypatch):
    s = session(slow, opened)
    orig = slow.fake.ese
    slow.override["N?"] = b"48\n"
    interrupt_in_pending_read(s, slow, monkeypatch)
    force_tokens(s, [48, 52])
    slow.release_on["*ESE?"] = 1
    slow.delays["*ESE?"] = [0, 0, 0, 0.45]  # pair (2 queries), the original, then the session token: answered later than liveness (0.3 s)
    assert s.sync() == "ese"
    notes = " ".join(s.sync_info["notes"])
    assert "NOT restored" not in notes and f"*ESE read back as {orig}" in notes
    check_in_step(s)
    assert slow.fake.ese == orig


def test_a_slow_token_reply_at_the_first_lan_sync_keeps_the_route(slow, opened):
    s = make_scope(sock_transport(slow, opened), slow.fake)
    slow.delays["*ESE?"] = [0, 0.45]  # the original, then the token
    assert s.sync() == "ese"
    s.verify_identity()
    check_in_step(s)


def test_no_read_back_after_an_exchange_that_did_not_complete(slow, opened, monkeypatch):
    s = session(slow, opened)
    slow.override["N?"] = b"48\n"
    interrupt_in_pending_read(s, slow, monkeypatch)
    force_tokens(s, [48, 52])
    slow.release_on["*ESE?"] = 1
    slow.delays["*ESE?"] = [0, 0, 0, 0.8]  # the session token comes after the budget (0.6 s)
    assert s.sync() == "idn"
    notes = " ".join(s.sync_info["notes"])
    assert "not read back because the token exchange did not complete" in notes and "NOT restored" not in notes


# ------------------------------------------------------------------------------------------------------------ R51-5
def test_a_unit_that_trickles_strays_ends_the_call_within_twice_the_budget_and_the_session_closes(slow, opened):
    s = session(slow, opened)
    slow.holding = True  # the real replies are held: only strays arrive, one every 0.3 s
    s.transport.stream_suspect = True
    stop = threading.Event()

    def feed():
        while not stop.is_set():
            slow.inject(b"37\n")
            time.sleep(0.3)

    th = threading.Thread(target=feed, daemon=True)
    th.start()
    t0 = time.monotonic()
    try:
        with pytest.raises(TransportError, match="could not be put in step again|cannot show that its reply stream"):
            s.query("*OPC?")
        elapsed = time.monotonic() - t0
    finally:
        stop.set()
        th.join(timeout=2)
    assert elapsed < 4.0, elapsed  # two waits (the `*ESE` route, then the `*IDN?` fallback), each ended at 2 x 0.6 s
    assert s.transport._sock is None  # closed: no later call sends anything
    with pytest.raises(TransportError):
        s.query("*OPC?")


def test_the_cap_does_not_hurt_a_unit_that_answers_slowly_twice(slow, opened):
    """R50's reproduction: the missed reply at 0.35 s, the token reply about 0.95 s after the first send (budget 0.6 s): inside the cap."""
    s = session(slow, opened)
    slow.hold_on[":TIMebase:SCALe?"] = 1
    slow.release_after(0.35)
    slow.delay["*ESE?"] = 0.75
    with pytest.raises(Exception) as e:
        s.query(":TIMebase:SCALe?", timeout=0.2)
    assert type(e.value).__name__ == "NoReply"
    assert s.sync_method == "ese" and s._ese_off_why() is None
    time.sleep(0.5)
    check_in_step(s)


# ------------------------------------------------------------------------------------------------------------ R51-4
def test_no_run_after_a_missed_confirmation_of_the_pointer_restore(slow, opened, monkeypatch):
    s = session(slow, opened)
    slow.fake.advance(10)
    slow.slow_restore_confirmation = 0.5  # longer than the liveness timeout (0.3 s): the confirmation read is missed
    wf = s.fetch_waveform("C1", points=100)
    tail = slow.log[slow.log.index(":WAV:DATA?"):]
    assert ":TRIG:RUN" not in tail, tail
    assert any("NOT set running again" in w for w in wf.warnings)
    assert any("no run was sent" in n and "is not known" in n and "STOPPED" not in n for n in wf.notes)  # R53-1: not "left STOPPED"
    check_in_step(s)  # the stream was realigned all the same


def test_the_run_still_goes_out_after_a_clean_restore(slow, opened):
    s = session(slow, opened)
    slow.fake.advance(10)
    wf = s.fetch_waveform("C1", points=100)
    tail = slow.log[slow.log.index(":WAV:DATA?"):]
    assert ":TRIG:RUN" in tail and not any("NOT set running again" in w for w in wf.warnings)


# ------------------------------------------------------------------------------------------------------------ R51-3
def test_the_counts_and_the_extra_commands_are_stated_exactly():
    safety = (REPO / "docs" / "safety.md").read_text()
    notes = (REPO / "docs" / "protocol-notes.md").read_text()
    readme = (REPO / "README.md").read_text()
    src = (REPO / "src" / "siglent_sds2354xhd" / "scope.py").read_text()
    for text in (safety, notes):
        assert "15 of 15" in text and "10 of 10" in text and "25 of 25" not in text
    assert "15 of 15 trials behind a pending screenshot render and 10 of 10" in src
    assert "2.4 s twice" in notes and "once 2.4 s" not in notes
    assert "The one extra command of a clean LAN session" in safety and "second token and its `*ESE?`" in safety
    assert "two different `*ESE` tokens" in readme
    assert scope_mod.Scope._deadline is not None

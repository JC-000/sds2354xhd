"""Round 50 (review of the round-49 fixes on the LAN socket transport): a stray reply cannot pass for the `*ESE` alignment token (two
different tokens, accepted only when their replies come in a row), `*ESE` is read back after the put-back, a unit that is slow twice
in a row keeps its `*ESE` route, the route verdict is per session over LAN, the restores of an error path still run after a missed
reply (or the error says which did not), and the texts claim no more than was observed."""

import threading
import time
from pathlib import Path

import pytest

import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import LanSilent, NoReply, TransportError
from siglent_sds2354xhd.scope import Scope
from test_lan_transport import FakeLanServer, assert_lock_free, make_scope, sock_transport

REPO = Path(__file__).resolve().parent.parent
TOKEN_VALUES = sorted(Scope._token_values())  # every value the sentinel token can take


class HoldServer(FakeLanServer):
    """A fake LAN server that can HOLD a reply and everything behind it (the unit is busy and answers in order) and release it when a
    chosen command arrives (before that command's reply), after a time, or on demand."""

    def __init__(self, *a, **k):
        self._slock = threading.RLock()
        self.hold_on: dict[str, int] = {}  # text -> how many more arrivals start a hold
        self.holding = False
        self.held: list[bytes] = []
        self.release_on: dict[str, int] = {}  # text -> release at the nth arrival of text (before its reply)
        self._conn = None
        self.log: list[str] = []
        super().__init__(*a, **k)

    def _answer(self, text):
        self.log.append(text)
        if text in self.release_on:
            self.release_on[text] -= 1
            if self.release_on[text] <= 0:
                del self.release_on[text]
                self.release()
        if self.hold_on.get(text):
            self.hold_on[text] -= 1
            self.holding = True
        return super()._answer(text)

    def _serve(self, conn):
        self._conn = conn
        return super()._serve(conn)

    def _send(self, conn, data):
        with self._slock:
            self._conn = conn
            if self.holding:
                self.held.append(data)
                return False
            return super()._send(conn, data)

    def release(self) -> None:
        with self._slock:
            self.holding = False
            items, self.held = self.held, []
            for d in items:
                super()._send(self._conn, d)

    def release_after(self, seconds: float) -> None:
        threading.Timer(seconds, self.release).start()


@pytest.fixture
def srv():
    s = HoldServer(FakeScope(points=2000))
    yield s
    s.close()


@pytest.fixture
def opened():
    items = []
    yield items
    for t in items:
        try:
            t.close()
        except Exception:
            pass


def session(srv, opened, mode=None):
    s = make_scope(sock_transport(srv, opened), srv.fake)
    if mode:
        s.sync_mode = mode
    s.sync()
    s.verify_identity()
    return s


def force_tokens(s: Scope, values: list[int]) -> list[int]:
    """`_token()` returns these values in turn (then the real choice). Returns the list of the tokens used."""
    real = Scope._token.__get__(s)
    used: list[int] = []
    queue = list(values)

    def tok(exclude=()):
        if queue:
            t = queue.pop(0)
            s._last_token = t
        else:
            t = real(exclude)
        used.append(t)
        return t

    s._token = tok
    return used


def outcome(fn):
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001
        return (type(e).__name__, str(e)[:160])


def in_step(s):
    return s.query(":TIMebase:SCALe?"), s.query("*OPC?"), s.query("*IDN?")


EXPECTED = ("1.00E-06", "1")


def check_in_step(s):
    a, b, c = in_step(s)
    assert (a, b) == EXPECTED and c.startswith("Siglent")


def interrupt_in_pending_read(s, srv, monkeypatch, command="N?"):
    """Ctrl-C while a query is pending, whose answer the server holds."""
    t = s.transport
    srv.hold_on[command] = 1
    real = t._more
    calls = {"n": 0}

    def more(tt):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt
        return real(tt)

    monkeypatch.setattr(t, "_more", more)
    with pytest.raises(KeyboardInterrupt):
        s.query(command, timeout=0.5)
    monkeypatch.setattr(t, "_more", real)
    assert s.out_of_step and t.stream_suspect


# ------------------------------------------------------------------------------------------------------------ R50-1
def test_the_token_set_is_what_the_sweeps_assume():
    assert len(TOKEN_VALUES) == 16 and 48 in TOKEN_VALUES and min(TOKEN_VALUES) == 32


def test_ctrl_c_during_a_query_answering_48_then_sync_leaves_ese_as_found(srv, opened, monkeypatch):
    """Reproduction A: the pending query answers 48, a token value, and the sentinel token is 48 too."""
    s = session(srv, opened)
    orig = srv.fake.ese
    srv.override["N?"] = b"48\n"
    interrupt_in_pending_read(s, srv, monkeypatch)
    used = force_tokens(s, [48, 52])
    srv.release_on["*ESE?"] = 1
    assert s.sync() == "ese"
    assert used[:2] == [48, 52]
    assert srv.fake.ese == orig  # was left at 48 (found 0) by the single-token check
    notes = " ".join(s.sync_info["notes"])
    assert f"*ESE read back as {orig} after the put-back" in notes
    check_in_step(s)
    assert srv.fake.ese == orig and not s.transport.stream_suspect


@pytest.mark.parametrize("token_delay", [0.0, 0.02, 0.1])
def test_an_unasked_48_with_a_token_reply_that_is_late_is_not_taken_for_it(srv, opened, token_delay):
    """Reproduction B: an unasked 48 is in the stream, the session's token is 48, and the unit answers `*ESE?` `token_delay` s late."""
    s = session(srv, opened)
    force_tokens(s, [48, 52])
    srv.inject(b"48\n")
    time.sleep(0.2)
    if token_delay:
        srv.delay["*ESE?"] = token_delay
    assert s.query(":TIMebase:SCALe?") == "1.00E-06"  # its own reply, not the token's 48
    assert s.query("*OPC?") == "1"


def test_the_realignment_sends_two_different_tokens_each_with_its_own_query(srv, opened):
    s = session(srv, opened)
    force_tokens(s, [44, 53])
    srv.inject(b"STRAY\n")
    time.sleep(0.2)
    n = len(srv.log)
    assert s.query(":TIMebase:SCALe?") == "1.00E-06"
    assert srv.log[n:n + 6] == ["*ESE 44", "*ESE?", "*ESE 53", "*ESE?", f"*ESE {srv.fake.ese}", ":TIMebase:SCALe?"]


def test_a_clean_lan_health_check_sends_one_token_like_usb(srv, opened):
    s = session(srv, opened)
    n = len(srv.log)
    assert s.health()["alive"] is True
    sent = srv.log[n:]
    assert sum(c.startswith("*ESE ") for c in sent) == 2 and sent.count("*ESE?") == 1  # one token, the original put back


def test_the_readback_says_what_ese_reads_when_it_was_not_restored(srv, opened):
    s = session(srv, opened)
    notes: list[str] = []
    srv.fake.ese = 55
    s._note_ese_read_back(0, True, notes)
    assert len(notes) == 1 and "NOT restored" in notes[0] and "'55'" in notes[0] and "restored as found" not in notes[0]
    notes.clear()
    srv.fake.ese = 0
    s._note_ese_read_back(0, True, notes)
    assert "read back as 0 after the put-back: restored as found" in notes[0]


@pytest.mark.parametrize("v", TOKEN_VALUES)
@pytest.mark.parametrize("where", ["equals_first_token", "equals_second_token"])
def test_sweep_a_stray_reply_of_any_token_value_never_gives_an_alignment_off_by_one(srv, opened, v, where):
    """The held reply of a query that was missed (answer: the value `v`) is released when the first `*ESE?` arrives, so it sits ahead of
    both token replies. Whatever it is, afterwards the next queries are their own replies and `*ESE` is as found."""
    other = 33 if v != 33 else 36
    s = session(srv, opened)
    orig = srv.fake.ese
    srv.override[":TIMebase:SCALe?"] = f"{v}\n".encode()
    force_tokens(s, [v, other] if where == "equals_first_token" else [other, v])
    srv.hold_on[":TIMebase:SCALe?"] = 1
    srv.release_on["*ESE?"] = 1
    with pytest.raises(NoReply):
        s.query(":TIMebase:SCALe?", timeout=0.2)
    assert s.sync_method == "ese" and s._ese_off_why() is None
    srv.override.pop(":TIMebase:SCALe?")
    check_in_step(s)
    assert srv.fake.ese == orig


@pytest.mark.parametrize("v", TOKEN_VALUES)
def test_sweep_an_unasked_stray_of_any_token_value_before_a_plain_query(srv, opened, v):
    other = 33 if v != 33 else 36
    s = session(srv, opened)
    force_tokens(s, [v, other])
    srv.inject(f"{v}\n".encode())
    srv.delay["*ESE?"] = 0.05  # the token reply is late: the check for unasked bytes after the realignment cannot catch a one-off
    time.sleep(0.1)
    check_in_step(s)


@pytest.mark.parametrize("release", ["at_first_token_write", "at_first_token_query"])
@pytest.mark.parametrize("v", [32, 48, 61])
def test_sweep_a_stray_released_at_each_step_of_the_realignment(srv, opened, v, release):
    s = session(srv, opened)
    orig = srv.fake.ese
    srv.override[":TIMebase:SCALe?"] = f"{v}\n".encode()
    force_tokens(s, [v, 36])
    srv.hold_on[":TIMebase:SCALe?"] = 1
    srv.release_on[f"*ESE {v}" if release == "at_first_token_write" else "*ESE?"] = 1
    with pytest.raises(NoReply):
        s.query(":TIMebase:SCALe?", timeout=0.2)
    srv.override.pop(":TIMebase:SCALe?")
    check_in_step(s)
    assert srv.fake.ese == orig


# ------------------------------------------------------------------------------------------------------------ R50-2
def test_a_unit_that_is_slow_twice_in_a_row_keeps_its_ese_route(srv, opened):
    """The missed reply comes late (0.35 s, miss declared at 0.2 s), and the unit is busy again: it answers `*ESE?` 0.55 s after it arrived,
    later than the liveness timeout (0.3 s) after the stray, within the budget (0.6 s) of a read that follows a reply."""
    s = session(srv, opened)
    srv.hold_on[":TIMebase:SCALe?"] = 1
    srv.release_after(0.35)
    srv.delay["*ESE?"] = 0.55
    with pytest.raises(NoReply):
        s.query(":TIMebase:SCALe?", timeout=0.2)
    assert s.sync_method == "ese" and s._ese_off_why() is None and s.dead is None
    time.sleep(0.5)
    check_in_step(s)


def test_the_session_sync_reads_its_strays_with_the_whole_budget_too(srv, opened):
    s = make_scope(sock_transport(srv, opened), srv.fake)
    srv.inject(b"37\n")
    srv.delay["*ESE?"] = 0.0
    assert s.sync() == "ese"


# ------------------------------------------------------------------------------------------------------------ R50-3
def test_the_ese_verdict_is_per_session_over_lan_and_per_process_on_usb(srv, opened, monkeypatch):
    monkeypatch.setattr(Scope, "_ese_disabled", None)
    a = session(srv, opened)
    a._disable_ese("a reason")
    assert a._ese_off_why() == "a reason" and Scope._ese_disabled is None
    a.transport.close()
    b = make_scope(sock_transport(srv, opened), srv.fake)
    b.sync()
    assert b.sync_method == "ese" and b._ese_off_why() is None
    # a process-wide verdict set by anything else is not applied to a LAN session
    monkeypatch.setattr(Scope, "_ese_disabled", "queued errors in an earlier USB session")
    b.transport.close()
    c = make_scope(sock_transport(srv, opened), srv.fake)
    c.sync()
    assert c.sync_method == "ese"


def run_fetch(s, fake):
    fake.advance(10)
    try:
        s.fetch_waveform("C1", points=200, stop_first=True)
        return None
    except Exception as e:  # noqa: BLE001
        return e


def test_the_pointer_restore_runs_after_a_missed_data_page_even_with_a_process_wide_verdict(srv, opened, monkeypatch):
    monkeypatch.setattr(scope_mod, "WAVEFORM_TIMEOUT_S", 0.3)
    monkeypatch.setattr(Scope, "_ese_disabled", "an earlier session of this process")
    s = session(srv, opened)
    assert s.sync_method == "ese"
    srv.override[":WAV:DATA?"] = None  # the page reply is missed
    err = run_fetch(s, srv.fake)
    assert isinstance(err, NoReply)
    tail = srv.log[srv.log.index(":WAV:DATA?"):]
    restores = [c for c in tail if c.startswith(":WAV:") and c != ":WAV:DATA?"]
    assert ":TRIG:STAT?" in tail and len(restores) >= 6, tail  # realigned first, then the six pointers
    assert not any("could not be read" in n for n in getattr(err, "__notes__", []))


def test_without_an_ese_route_the_session_closes_and_the_error_says_which_restores_were_not_sent(srv, opened, monkeypatch):
    monkeypatch.setattr(scope_mod, "WAVEFORM_TIMEOUT_S", 0.3)
    s = session(srv, opened, mode="idn")
    srv.override[":WAV:DATA?"] = None
    err = run_fetch(s, srv.fake)
    notes = " ".join(getattr(err, "__notes__", []))
    assert "NOT done" in notes and "pointer restore" in notes and "SOUR, WIDT, STAR, POIN, INT, BYT not put back" in notes, notes
    assert "no run" in notes  # after silence no run is owed: the note says none was sent
    assert s.transport._sock is None  # closed, nothing more sent
    tail = srv.log[srv.log.index(":WAV:DATA?"):]
    assert not [c for c in tail if c.startswith(":WAV:") and c != ":WAV:DATA?"]
    with pytest.raises(TransportError):
        s.query("*OPC?")


# ------------------------------------------------------------------------------------------------------------ R50-4
def test_the_texts_claim_no_more_than_was_observed():
    safety = (REPO / "docs" / "safety.md").read_text()
    notes = (REPO / "docs" / "protocol-notes.md").read_text()
    scope_src = (REPO / "src" / "siglent_sds2354xhd" / "scope.py").read_text()
    transport_src = (REPO / "src" / "siglent_sds2354xhd" / "transport.py").read_text()
    for text in (safety, scope_src, transport_src):
        assert "immune" not in text and "is never answered from a suspect stream" not in text
    assert "the scope answers in order, so nothing from before" not in notes + scope_src
    assert "unique `*ESE` token" not in notes + safety and "unique-token" not in scope_src + transport_src
    assert "only assumed" in safety.lower() and "only assumed" in notes.lower() and "assumed, not observed" in scope_src
    # the counts of the live ordering probe: 15 trials behind a render, 10 without (not "25 behind a render")
    assert "15 of 15" in safety and "15 of 15" in notes and "10 of 10" in notes and "5 of 5" in notes
    assert "25 of 25" not in safety + notes + scope_src and "2.4 s twice" in notes
    assert "drains before the identity read" not in transport_src
    assert "not raw pyusb or a raw socket" in (REPO / "CLAUDE.md").read_text()
    assert "in a lookup bounded by the session's timeout" in safety and "The name lookup has its own bound" in transport_src


# ------------------------------------------------------------------------------------------------- first exchange (live probe)
def test_the_first_exchange_waits_for_a_unit_that_is_finishing_old_work(opened):
    """After a close with a render pending the new connection's first reply came 1.4-2.4 s late (live, 2026-12-10): a 0.5 s query timeout
    must not report silence for it."""
    server = FakeLanServer(FakeScope(points=2000))
    try:
        server.delay["*IDN?"] = 2.5
        t0 = time.monotonic()
        t = sock_transport(server, opened, timeout=0.5)  # the per-query timeout stays as it is
        assert 2.4 <= time.monotonic() - t0 < 4.5
        assert t.timeout == 0.5 and server.received == ["*IDN?"]
        s = make_scope(t, server.fake)
        s.sync()
        s.verify_identity()
        assert s.query("*OPC?") == "1"
    finally:
        server.close()


def test_a_unit_that_never_answers_the_first_exchange_is_reported_after_the_longer_timeout(opened):
    server = FakeLanServer(FakeScope(points=2000))
    try:
        server.mute = True
        t0 = time.monotonic()
        with pytest.raises(LanSilent, match="still be finishing a previous connection's work") as e:
            sock_transport(server, opened, timeout=0.5)
        assert 4.9 <= time.monotonic() - t0 < 8
        assert "closed" in str(e.value) and "nothing was retried" in str(e.value)
        time.sleep(0.2)
        assert server.received == ["*IDN?"]  # sent once, never again
        assert_lock_free()
    finally:
        server.close()

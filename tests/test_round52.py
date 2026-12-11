"""Round 52 (R52-1 .. R52-3, R52-5): the restore read-back of a waveform fetch, LAN and USB.

R52-1: a read-back cut short by a status that is not a known stopped one (or by a missed reply) is judged BEFORE any pointer found
wrong: the outcome is "running" / "unknown", and `:TRIG:RUN` goes out only if the last `:TRIG:STAT?` answered Stop or FStop. The
checker works on the DRIVER's view (every write, every query and what it returned), and a sweep flips each status read of a fetch
after the first to `Auto` and to an empty reply, one at a time, over LAN and USB, BYTE and WORD, with no restore error, an error
queued before the restore, and a refused restore write."""

import pytest

from fake_scope import FakeScope
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd.errors import SdsError
from siglent_sds2354xhd.transport import SocketTransport, UsbtmcTransport
from siglent_sds2354xhd.waveform import Waveform
from test_lan_transport import FakeLanServer, make_scope

STOPPED = {"stop", "fstop"}
RUNNING = {"auto", "trig'd", "ready", "arm", "roll"}


def kind(reply):
    t = (reply or "").strip().lower()
    return "stopped" if t in STOPPED else ("running" if t in RUNNING else "unknown")


def wrap(t, items):
    """Log what the DRIVER wrote and what each query returned (nested transport calls are not logged twice)."""
    w, q, qb = t.write, t.query, t.query_bytes
    depth = [0]

    def write(cmd, timeout=None, *a, **k):
        if depth[0] == 0:
            items.append(("w", cmd.strip(), None))
        depth[0] += 1
        try:
            return w(cmd, timeout, *a, **k)
        finally:
            depth[0] -= 1

    def query(cmd, timeout=None, *a, **k):
        entry = ["q", cmd.strip(), None]
        if depth[0] == 0:
            items.append(entry)
        depth[0] += 1
        try:
            r = q(cmd, timeout, *a, **k)
        finally:
            depth[0] -= 1
        entry[2] = r
        return r

    def query_bytes(cmd, timeout=None, *a, **k):
        entry = ["q", cmd.strip(), "<bytes>"]
        if depth[0] == 0:
            items.append(entry)
        depth[0] += 1
        try:
            return qb(cmd, timeout, *a, **k)
        finally:
            depth[0] -= 1

    t.write, t.query, t.query_bytes = write, query, query_bytes


def violations(items) -> list[str]:
    """The stop-first invariant, from the driver's view: every `:WAV:` command has a `:TRIG:STAT?` that READ Stop/FStop as the last
    command before it (only `:WAV:` commands and `:SYST:ERR?` in between); none after a status read that read running or unknown
    (once the fetch had stopped or seen stopped); `:TRIG:RUN` only if the LAST status read answered Stop/FStop; nothing `:WAV:` after it."""
    v = []
    armed = poisoned = ran = False
    ctx = last = None
    for i, (_, cmd, rep) in enumerate(items):
        if ran:
            if cmd.upper().startswith(":WAV"):
                v.append(f"{i}: {cmd} after :TRIG:RUN")
            continue
        if cmd == ":TRIG:STOP":
            armed = True
        if cmd == ":TRIG:STAT?":
            k = kind(rep) if rep is not None else None
            if k == "stopped":
                armed = True
            elif armed and k is not None:
                poisoned = True
            last = k
        if cmd.upper().startswith(":WAV"):
            if poisoned:
                v.append(f"{i}: {cmd} after a status read that was not stopped")
            if ctx != ":TRIG:STAT?" or last != "stopped":
                v.append(f"{i}: {cmd} not preceded by a stopped status read (ctx {ctx}, status {last})")
        if cmd == ":TRIG:RUN":
            if poisoned or last != "stopped":
                v.append(f"{i}: :TRIG:RUN although the last status read answered {last!r}")
            ran = True
        if not (cmd.upper().startswith(":WAV") or cmd == ":SYST:ERR?"):
            ctx = cmd
    return v


ENV: dict = {}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    ENV.update(mp=monkeypatch, tmp=tmp_path, n=0)
    yield
    ENV.clear()


def fresh() -> None:
    """A new data directory and the process caches reset for every fetch (as the repo's conftest does per test)."""
    import siglent_sds2354xhd.liveness as liveness_mod
    import siglent_sds2354xhd.state as state_mod
    from siglent_sds2354xhd.scope import Scope

    ENV["n"] += 1
    d = ENV["tmp"] / f"f{ENV['n']}"
    d.mkdir()
    ENV["mp"].setenv("SDS2354XHD_DATA_DIR", str(d / "data"))
    ENV["mp"].setenv("SDS2354XHD_LOCK", str(d / "sds2354xhd.lock"))
    state_mod._RESOLVED = {}
    state_mod.PROCESS["changed_at"] = None
    state_mod.PROCESS["write_failed"] = {}
    liveness_mod._CACHE = {}
    Scope._ese_disabled = None


class Lan52(FakeLanServer):
    """`flip[n]`: the n-th `:TRIG:STAT?` (0-based, counted from when it is set) answers that reply. `refuse`: after `:WAV:DATA?` a
    write of that text draws -200 and changes nothing. `drop`: {(text, n)}: the n-th occurrence of the text gets no reply."""

    def __init__(self, fake):
        super().__init__(fake)
        self.flip, self.refuse, self.drop, self.counts, self.nstat, self.after_data = {}, set(), set(), {}, 0, False

    def _answer(self, text):
        n = self.counts.get(text, 0)
        self.counts[text] = n + 1
        if text == ":WAV:DATA?":
            self.after_data = True
        if self.after_data and text in self.refuse:
            self.fake.push_error(-200, "Execution error")
            return None
        reply = super()._answer(text)
        if text == ":TRIG:STAT?":
            i, self.nstat = self.nstat, self.nstat + 1
            if i in self.flip:
                reply = self.flip[i]
        if (text, n) in self.drop:
            return None
        return reply


def lan_fetch(*, width="BYTE", found="LSB", change="taken", flip=None, refuse=(), drop=(), pre_error=False, **kw):
    fresh()
    fake = FakeScope(points=2000)
    server = Lan52(fake)
    server.byt_change = change
    t = None
    try:
        fake.state["WAVeform:BYTeorder"] = found
        if pre_error:
            fake.after_data_hook = lambda f: f.push_error(-200, "Execution error")
        t = SocketTransport("127.0.0.1", server.port, timeout=0.5, lock_timeout=0.5)
        s = make_scope(t, fake)
        s.sync()
        s.verify_identity()
        fake.advance(10)
        items = []
        wrap(t, items)
        server.flip, server.refuse, server.drop = dict(flip or {}), set(refuse), set(drop)
        server.nstat, server.counts = 0, {}
        try:
            out = s.fetch_waveform("C1", points=100, width=width, **kw)
        except (SdsError, ValueError) as e:
            out = e
        return out, items, fake
    finally:
        if t is not None:
            t.close()
        server.close()


def usb_fetch(*, width="BYTE", found="LSB", flip=None, refuse=(), drop=(), pre_error=False, **kw):
    fresh()
    fake = FakeScope(points=2000)
    fake.state["WAVeform:BYTeorder"] = found
    if pre_error:
        fake.after_data_hook = lambda f: f.push_error(-200, "Execution error")
    st = {"n": 0, "on": False, "after": False}
    flip = dict(flip or {})
    counts: dict = {}

    def responder(text):
        if text == ":WAV:DATA?":
            st["after"] = True
        if st["after"] and text in refuse:
            fake.push_error(-200, "Execution error")
            return None
        if st["on"]:
            k = counts.get(text, 0)
            counts[text] = k + 1
            if (text, k) in drop:
                fake.respond(text)
                return None  # answered by the unit, never delivered
        reply = fake.respond(text)
        if text == ":TRIG:STAT?" and st["on"]:
            i, st["n"] = st["n"], st["n"] + 1
            if i in flip:
                return flip[i]
        return reply

    t = UsbtmcTransport(device=FakeUsbDevice(responder), timeout=0.5, lock_timeout=0.5)
    try:
        s = make_scope(t, fake)
        s.sync()
        s.verify_identity()
        fake.advance(10)
        items = []
        wrap(t, items)
        st["on"] = True
        try:
            out = s.fetch_waveform("C1", points=100, width=width, **kw)
        except (SdsError, ValueError) as e:
            out = e
        return out, items, fake
    finally:
        t.close()


def fetch(transport, **kw):
    return (lan_fetch if transport == "lan" else usb_fetch)(**kw)


def status_reads(items) -> int:
    return sum(1 for it in items if it[1] == ":TRIG:STAT?")


def word_codes(fake, n=100):
    return [(c << 8) | ((i % 16) << 4) for i, c in enumerate(fake.codes(1, 0, n))]


# --------------------------------------------------------------------------------------------------------------- R52-1
@pytest.mark.parametrize("reply", [b"Auto\n", b"\n", b"Weird\n"])
@pytest.mark.parametrize("transport", ["lan", "usb"])
@pytest.mark.parametrize("width", ["BYTE", "WORD"])
def test_no_run_after_a_read_back_that_met_a_status_that_is_not_stopped(transport, width, reply):
    """POIN 0 of the restore is refused (-200, the pointer keeps the fetch's value) and the status read before the INT read-back
    answers something that is not Stop: the read-back is unfinished, so NO `:TRIG:RUN` (it went out at the base of this round)."""
    _, items, _ = fetch(transport, width=width, refuse={":WAV:POIN 0"})
    target = None
    n = -1
    for i, it in enumerate(items):
        n += it[1] == ":TRIG:STAT?"
        if it[1] == ":WAV:INT?" and items[i - 1][1] == ":TRIG:STAT?":
            target = n  # the last such: the read-back's, not the start-of-fetch pointer read
    out, items, _ = fetch(transport, width=width, refuse={":WAV:POIN 0"}, flip={target: reply})
    assert isinstance(out, Waveform), out
    assert violations(items) == []
    assert ":TRIG:RUN" not in [it[1] for it in items], (target, [it[1:] for it in items][-24:])
    assert any("read-back did not complete" in w for w in out.warnings)
    said = " ".join(out.warnings + out.notes)
    if reply == b"Auto\n":
        assert "left STOPPED" not in said and "left stopped" not in said  # it reads running: not said to be stopped
    else:  # R53-1: an empty or unknown status: whether it runs is NOT known, and the note must not say it is left stopped
        assert "NOT set running again" in said and "is not known" in said
        assert "left STOPPED" not in " ".join(out.notes) and "left stopped" not in said


def test_a_running_status_in_the_read_back_does_not_say_the_unit_is_left_stopped():
    """R52-2: the unit read `Auto` during the read-back: it is running, and the result must not say it was left stopped."""
    _, items, _ = lan_fetch(refuse={":WAV:POIN 0"})
    target, n = None, -1
    for i, it in enumerate(items):
        n += it[1] == ":TRIG:STAT?"
        if it[1] == ":WAV:INT?" and items[i - 1][1] == ":TRIG:STAT?":
            target = n
    out, items, _ = lan_fetch(refuse={":WAV:POIN 0"}, flip={target: b"Auto\n"})
    text = " ".join(out.warnings + out.notes)
    assert "'Auto'" in text and "read a running status" in text
    assert "STOPPED" not in text and "left stopped" not in text
    assert "no run was sent" in text


def test_a_missed_reply_to_the_restore_byte_order_read_is_named_and_sends_no_second_liveness_check():
    """R52-3: `:WAV:BYT?` before the restore gets no reply: nothing of the restore was sent, the text says so, and no run follows."""
    _, items, _ = lan_fetch()
    nbyt = [it[1] for it in items].count(":WAV:BYT?")  # (the start read and the restore's)
    out, items, _ = lan_fetch(drop={(":WAV:BYT?", nbyt - 1)})
    cmds = [it[1] for it in items]
    assert violations(items) == []
    assert ":TRIG:RUN" not in cmds
    assert not any(c.startswith(":WAV:SOUR ") for c in cmds[cmds.index(":WAV:DATA?"):])  # no restore write went out
    text = " ".join(out.warnings) if isinstance(out, Waveform) else " ".join(getattr(out, "__notes__", []))
    assert "pointer restore was NOT sent" in text and "`:WAV:BYT?`" in text and "may not all have been restored" not in text
    assert "confirmation read" not in text


def readback_status_index(transport, **kw) -> int:
    """The index (among the fetch's status reads) of the status read before the `:WAV:INT?` of the restore read-back."""
    _, items, _ = fetch(transport, **kw)
    target, n = None, -1
    for i, it in enumerate(items):
        n += it[1] == ":TRIG:STAT?"
        if it[1] == ":WAV:INT?" and items[i - 1][1] == ":TRIG:STAT?":
            target = n
    return target


@pytest.mark.parametrize("transport", ["lan", "usb"])
def test_a_missed_status_in_the_read_back_withholds_the_run_and_says_the_state_is_not_known(transport):
    """R53-1: no reply to the status read inside the read-back: no run, and the result says whether it runs is NOT known."""
    target = readback_status_index(transport, refuse={":WAV:POIN 0"})
    out, items, _ = fetch(transport, refuse={":WAV:POIN 0"}, drop={(":TRIG:STAT?", target)})
    assert isinstance(out, Waveform), out
    assert violations(items) == [] and ":TRIG:RUN" not in [it[1] for it in items]
    said = " ".join(out.warnings + out.notes)
    assert "is not known" in said and "left STOPPED" not in said and "left stopped" not in said


@pytest.mark.parametrize("transport", ["lan", "usb"])
def test_a_missed_reply_to_a_read_back_query_withholds_the_run(transport):
    """R53-2 (mutant M9): the read-back's `:WAV:SOUR?` gets no reply (the second one of the fetch; the first is the start read)."""
    out, items, _ = fetch(transport, pre_error=True, drop={(":WAV:SOUR?", 1)})
    assert isinstance(out, Waveform), out
    assert violations(items) == [] and ":TRIG:RUN" not in [it[1] for it in items]
    assert any("`:WAV:SOUR?` got no reply" in w for w in out.warnings)
    assert any("is not known" in w for w in out.warnings) and "left STOPPED" not in " ".join(out.notes)


def test_a_run_whose_confirmation_got_no_reply_is_not_reported_as_left_stopped():
    """R53-3 (at the base commit too): `:TRIG:RUN` was tried, the queue read after it got no reply: the note says the run was not
    confirmed and whether it runs is not known, not "it is left STOPPED"."""
    _, items, _ = lan_fetch()
    k = [it[1] for it in items[:[it[1] for it in items].index(":TRIG:RUN")]].count(":SYST:ERR?")
    out, items, _ = lan_fetch(drop={(":SYST:ERR?", k)})
    assert isinstance(out, Waveform), out
    assert ":TRIG:RUN" in [it[1] for it in items]
    notes = " ".join(out.notes)
    assert "STOPPED" not in notes and "not confirmed" in notes and "is not known" in notes
    assert any("could not be set running again" in w for w in out.warnings)


# --------------------------------------------------------------------------------------------------------------- the sweep
def scenarios():
    for transport in ("lan", "usb"):
        for width in ("BYTE", "WORD"):
            founds = [("LSB", "taken"), ("MSB", "taken"), ("MSB", "ignored"), ("MSB", "rejected")] if transport == "lan" else [("LSB", None), ("MSB", None)]
            for found, change in founds:
                if width == "BYTE" and change not in ("taken", None):
                    continue
                base = dict(transport=transport, width=width, found=found, change=change)
                for err in (None, "pre", "refuse"):
                    yield dict(base, pages=1, restore=True, stop_first=False, err=err)
                if found == "LSB":  # the other shapes of a fetch, once each
                    yield dict(base, pages=4, restore=True, stop_first=False, err="refuse")
                    yield dict(base, pages=1, restore=False, stop_first=False, err=None)
                    yield dict(base, pages=1, restore=True, stop_first=True, err="pre")


def run_scenario(sc, flip=None):
    kw = dict(width=sc["width"], found=sc["found"], restore=sc["restore"], stop_first=sc["stop_first"], flip=flip)
    if sc["pages"] > 1:
        kw["max_chunk"] = 30
    if sc["err"] == "pre":
        kw["pre_error"] = True
    elif sc["err"] == "refuse":
        kw["refuse"] = {":WAV:POIN 0"}
    if sc["transport"] == "lan":
        kw["change"] = sc["change"]
    return fetch(sc["transport"], **kw)


def test_the_stop_first_rules_hold_at_every_failure_point_of_the_fetch_over_both_transports():
    """Every status read of a fetch after the first answered `Auto` and then an empty reply, one at a time, in every scenario: no
    `:WAV:` command after a status read that was not stopped, none without a stopped read right before it, no `:TRIG:RUN` unless the
    last status read answered Stop/FStop, and WORD data returned without a byte order warning equals what the unit holds."""
    bad, total = [], 0
    for sc in scenarios():
        runs = [(None, run_scenario(sc))]
        for k in range(1, status_reads(runs[0][1][1])):
            for rep in (b"Auto\n", b"\n"):
                runs.append(((k, rep), run_scenario(sc, flip={k: rep})))
        for flip, (out, items, fake) in runs:
            total += 1
            problems = violations(items)
            if isinstance(out, Waveform) and sc["width"] == "WORD" and list(out.codes) != word_codes(fake) \
                    and not any("decoded as" in w for w in out.warnings):
                problems.append("WRONG DATA, NO WARNING")
            if problems:
                bad.append((sc, flip, problems))
    assert total > 1000
    assert bad == [], bad[:3]

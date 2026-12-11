"""The waveform byte order over the LAN (`:WAV:BYT`), after the live runs of 2026-12-10.

OBSERVED (docs/protocol-notes.md, "Waveform fetch over LAN"): over the socket the unit answered `:WAV:BYT LSB` with -200 while
`:WAV:BYT?` read LSB, every time it was sent except in five restores after a pause on 2026-12-10 (13 of 13 attributed restore runs in
BYTE width outside those, 5 of 5 start-of-fetch writes in WORD width); on 2026-12-11 it drew -200 in 68 of 70 trials with a pause of 0 to 500 ms before it (9 or 10 of 10
each) and 70 of 70 before a burst, and in 90 of 90 trials over 18 variants (the first command of a connection and 17 preceding commands): the pause observation did NOT reproduce, and nothing
here depends on a pause. Over USB the same text was accepted (4 of 4 on 12-10, 20 of 20 on 12-11). The value stayed LSB. The cause is not established. So over a transport that keeps
late replies (LAN) the driver does not send `:WAV:BYT <value>` when the byte order it has just read already equals the value it
wants. A write of a DIFFERENT value over LAN was NEVER OBSERVED: `FakeLanServer.byt_change` is a labelled test fixture ("taken",
"ignored", "rejected"), and the driver decodes by the order it READS BACK in each. USB sends what it always sent."""

import re

import pytest

from fake_scope import FakeScope
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd.errors import ScopeError
from siglent_sds2354xhd.transport import SocketTransport, UsbtmcTransport
from test_lan_transport import FakeLanServer, make_scope

HEAD = [":CHAN1:SWIT?", ":TRIG:STAT?", ":TRIG:MODE?", ":ACQ:SEQ?", ":TRIG:STAT?", ":TRIG:MODE?", ":TIM:SCAL?", ":ACQ:SEQ?", ":ACQ:TYPE?",
        ":ACQ:MODE?", ":ACQ:MDEP?", ":FUNC1?", ":HISTory?", ":ACQ:NUMACq?", ":ACQ:NUMACq?", ":TRIG:STOP", ":SYST:ERR?", ":TRIG:STAT?",
        ":WAV:SOUR?", ":WAV:WIDT?", ":WAV:STAR?", ":WAV:POIN?", ":WAV:INT?", ":WAV:BYT?", ":CHAN1:SWIT?", ":ACQ:POIN?", ":TRIG:STAT?",
        ":WAV:MAXP?", ":ACQ:SRAT?", ":TRIG:STAT?"]
READ = [":TRIG:STAT?", ":WAV:PRE?", ":TRIG:STAT?", ":WAV:DATA?", ":TIM:DEL?", ":TIM:SCAL?"]
RUN = [":TRIG:RUN", ":SYST:ERR?", ":TRIG:STAT?"]


def start(width: str, byte_write: list[str] | None = None) -> list[str]:
    return ([":WAV:SOUR C1", ":SYST:ERR?", f":WAV:WIDT {width}", ":SYST:ERR?", ":WAV:INT 1", ":SYST:ERR?"] + (byte_write or [])
            + [":WAV:STAR 0", ":SYST:ERR?", ":WAV:POIN 100", ":SYST:ERR?"])


def restore_lan(found: str = "LSB", now: str = "LSB", confirm: bool = False) -> list[str]:
    """The LAN restore: status, the byte order read, the burst (the byte order write only if it differs), the queue read."""
    burst = [":WAV:SOUR C1", ":WAV:WIDT BYTE", ":WAV:STAR 0", ":WAV:POIN 0", ":WAV:INT 1"] + ([f":WAV:BYT {found}"] if now != found else [])
    return [":TRIG:STAT?", ":WAV:BYT?"] + burst + [":SYST:ERR?"] + ([":TRIG:STAT?", ":WAV:BYT?"] if confirm else [])


def assert_status_precedes_every_wav_command(trace: list[str]) -> None:
    """Every run of `:WAV:` commands (and the queue reads between them) is preceded by a `:TRIG:STAT?`; every `:WAV:` command of a
    restore read-back is preceded by its own status read (a run of one)."""
    for i, c in enumerate(trace):
        if not c.startswith(":WAV:"):
            continue
        j = i - 1
        while j >= 0 and (trace[j].startswith(":WAV:") or trace[j] == ":SYST:ERR?"):
            j -= 1
        assert j >= 0 and trace[j] == ":TRIG:STAT?", f"{c!r} at {i} is not preceded by a status read: {trace[max(0, i - 4):i + 1]}"


def assert_run_follows_a_stopped_status(pairs: list[tuple[str, bytes | None]]) -> None:
    """`pairs`: (command, reply) in order. Before every `:TRIG:RUN` the LAST `:TRIG:STAT?` must have ANSWERED Stop or FStop (R52-1:
    the earlier check only looked for a status read, not for what it said). NOTE: no fetch in THIS file combines a refused restore
    write with a status flip during the read-back, so this assertion cannot see the R52-1 ordering revert by itself (round 53, mutant
    M1): `tests/test_round52.py` is the test that guards it."""
    for i, (c, _) in enumerate(pairs):
        if c == ":TRIG:RUN":
            last = [r for cmd, r in pairs[:i] if cmd == ":TRIG:STAT?"]
            assert last and (last[-1] or b"").strip().lower() in (b"stop", b"fstop"), f"run after a status that answered {last[-1:]}"


@pytest.fixture
def lan():
    server = FakeLanServer(FakeScope(points=2000))
    yield server
    server.close()


@pytest.fixture
def opened():
    items = []
    yield items
    for t in items:
        t.close()


def connect_lan(server, opened):
    t = SocketTransport("127.0.0.1", server.port, timeout=0.5, lock_timeout=0.5)
    opened.append(t)
    s = make_scope(t, server.fake)
    s.sync()
    s.verify_identity()
    server.fake.advance(10)
    return s


def fetch(server, opened, *, found: str = "LSB", width: str = "BYTE", **kw):
    """One fetch of 100 points of the RUNNING fake over the LAN fake: (waveform or the error, the commands it sent)."""
    server.fake.state["WAVeform:BYTeorder"] = found
    s = connect_lan(server, opened)
    n = len(server.received)
    m = len(server.transcript)
    try:
        out = s.fetch_waveform("C1", points=100, width=width, **kw)
    except ScopeError as e:
        out = e
    assert_run_follows_a_stopped_status(server.transcript[m:])  # every fetch trace of this file: a run only after a status that said stopped
    return out, server.received[n:]


def word_codes(server) -> list[int]:
    return [(c << 8) | ((i % 16) << 4) for i, c in enumerate(server.fake.codes(1, 0, 100))]


# ------------------------------------------------------------------------------------------------ order already matches
@pytest.mark.parametrize("width", ["BYTE", "WORD"])
def test_a_lan_fetch_sends_no_byte_order_write_when_the_order_already_matches(lan, opened, width):
    wf, trace = fetch(lan, opened, width=width)
    assert trace == HEAD + start(width) + READ + restore_lan() + RUN  # the exact wire sequence
    assert not any(re.match(r":WAV:BYT\S* ", c) for c in trace)  # no byte order write at all, start or restore
    assert wf.warnings == [] and lan.fake.errors == []
    assert lan.fake.state["WAVeform:BYTeorder"] == "LSB" and lan.fake.state["WAVeform:WIDTh"] == "BYTE"
    assert wf.count == 100
    if width == "WORD":
        assert list(wf.codes) == word_codes(lan)
    assert_status_precedes_every_wav_command(trace)


def test_the_unit_that_refuses_a_same_value_write_is_modelled_by_the_fake(lan, opened):
    s = connect_lan(lan, opened)
    from siglent_sds2354xhd.errors import CommandRejected

    with pytest.raises(CommandRejected, match="-200"):
        s.write(":WAV:BYT LSB")  # observed 2026-12-10: refused over LAN while the unit reads LSB
    assert lan.fake.state["WAVeform:BYTeorder"] == "LSB"  # unchanged
    lan.byt_same_rejected = False
    s.write(":WAV:BYT LSB")  # (the switch only exists so that a test can show what the fake does without it)


def test_a_lan_word_fetch_with_the_fetch_not_stopped_first_and_with_stop_first_agree(lan, opened):
    wf, trace = fetch(lan, opened, width="WORD", stop_first=True)
    assert wf.warnings == [] and not any(re.match(r":WAV:BYT\S* ", c) for c in trace)
    assert ":TRIG:RUN" not in trace  # the caller stopped it: it is left stopped
    assert_status_precedes_every_wav_command(trace)


def test_a_lan_word_fetch_without_restore_reads_the_order_and_writes_nothing(lan, opened):
    lan.fake.trigger_status = "Stop"
    wf, trace = fetch(lan, opened, width="WORD", restore=False)
    assert wf.warnings == [] and lan.fake.errors == []
    assert not any(re.match(r":WAV:BYT\S* ", c) for c in trace)
    i = trace.index(":WAV:INT 1")
    assert trace[i + 2:i + 5] == [":TRIG:STAT?", ":WAV:BYT?", ":WAV:STAR 0"]  # the order read, status first, then the next pointer
    assert_status_precedes_every_wav_command(trace)


# ------------------------------------------------------------------------------------------------ order differs at the start
def test_a_differing_order_is_written_read_back_and_the_data_decoded_by_it_when_taken(lan, opened):
    lan.byt_change = "taken"  # TEST FIXTURE: never observed
    wf, trace = fetch(lan, opened, found="MSB", width="WORD")
    assert trace == (HEAD + start("WORD", [":WAV:BYT LSB", ":SYST:ERR?", ":TRIG:STAT?", ":WAV:BYT?"]) + READ
                     + restore_lan(found="MSB", now="LSB", confirm=True) + RUN)
    assert wf.warnings == [] and lan.fake.errors == []
    assert list(wf.codes) == word_codes(lan)  # read as LSB: that is what the unit reports now
    assert lan.fake.state["WAVeform:BYTeorder"] == "MSB"  # put back as found
    assert_status_precedes_every_wav_command(trace)


def test_a_differing_order_that_is_not_taken_is_decoded_as_the_unit_reports_it(lan, opened):
    lan.byt_change = "ignored"  # TEST FIXTURE: never observed (unchanged, no error)
    wf, trace = fetch(lan, opened, found="MSB", width="WORD")
    assert trace.count(":WAV:BYT LSB") == 1
    assert trace == HEAD + start("WORD", [":WAV:BYT LSB", ":SYST:ERR?", ":TRIG:STAT?", ":WAV:BYT?"]) + READ + restore_lan(found="MSB", now="MSB") + RUN
    assert list(wf.codes) == word_codes(lan)  # the fake sent big-endian words, as it reports MSB: decoded as MSB, not as asked (LSB)
    assert len(wf.warnings) == 1 and "did not take" in wf.warnings[0] and "decoded as MSB" in wf.warnings[0]
    assert lan.fake.state["WAVeform:BYTeorder"] == "MSB"
    assert_status_precedes_every_wav_command(trace)


def test_a_differing_order_that_is_rejected_is_decoded_as_the_unit_reports_it(lan, opened):
    lan.byt_change = "rejected"  # TEST FIXTURE: never observed (unchanged, -200)
    wf, trace = fetch(lan, opened, found="MSB", width="WORD")
    assert list(wf.codes) == word_codes(lan)
    assert len(wf.warnings) == 1 and "rejected" in wf.warnings[0] and "-200" in wf.warnings[0] and "decoded as MSB" in wf.warnings[0]
    assert lan.fake.errors == []
    assert_status_precedes_every_wav_command(trace)


def test_a_byte_width_fetch_never_writes_the_order_even_when_it_reads_msb(lan, opened):
    wf, trace = fetch(lan, opened, found="MSB", width="BYTE")
    assert trace == HEAD + start("BYTE") + READ + restore_lan(found="MSB", now="MSB") + RUN
    assert wf.warnings == [] and lan.fake.errors == []


def test_an_order_reply_that_is_neither_lsb_nor_msb_reads_no_data(lan, opened):
    lan.override[":WAV:BYT?"] = b"XYZ\n"
    err, trace = fetch(lan, opened, width="WORD")
    assert isinstance(err, ScopeError) and "neither LSB nor MSB" in str(err)
    assert ":WAV:DATA?" not in trace
    assert_status_precedes_every_wav_command(trace)


# ------------------------------------------------------------------------------------------------ the restore
def test_a_restore_whose_order_write_is_not_taken_names_the_byte_order_pointer(lan, opened):
    lan.byt_change = "taken"
    lan.fake.after_data_hook = lambda fake: setattr(lan, "byt_change", "ignored")  # the restore's write is the one not taken
    wf, trace = fetch(lan, opened, found="MSB", width="WORD")
    assert trace[trace.index(":WAV:DATA?"):] == (
        [":WAV:DATA?", ":TIM:DEL?", ":TIM:SCAL?"] + restore_lan(found="MSB", now="LSB", confirm=True) + RUN)
    assert len(wf.warnings) == 1
    w = wf.warnings[0]
    assert "byte order pointer (BYT)" in w and "BYT reads 'LSB' now, was 'MSB'" in w and "NOT put back" in w
    assert lan.fake.state["WAVeform:BYTeorder"] == "LSB" and lan.fake.state["WAVeform:WIDTh"] == "BYTE"
    assert trace[-3:] == RUN  # the unit read stopped at the read-back: the run still goes out
    assert_status_precedes_every_wav_command(trace)


def test_a_restore_error_is_attributed_by_reading_the_pointers_back(lan, opened):
    lan.byt_change = "taken"
    lan.fake.after_data_hook = lambda fake: setattr(lan, "byt_change", "rejected")  # the restore's write draws -200 and changes nothing
    wf, trace = fetch(lan, opened, found="MSB", width="WORD")
    back = [c for k in ("SOUR", "WIDT", "STAR", "POIN", "INT", "BYT") for c in (":TRIG:STAT?", f":WAV:{k}?")]
    burst = [":WAV:SOUR C1", ":WAV:WIDT BYTE", ":WAV:STAR 0", ":WAV:POIN 0", ":WAV:INT 1", ":WAV:BYT MSB", ":SYST:ERR?", ":SYST:ERR?"]  # (the queue read to its end)
    assert trace[trace.index(":WAV:DATA?"):] == [":WAV:DATA?", ":TIM:DEL?", ":TIM:SCAL?", ":TRIG:STAT?", ":WAV:BYT?"] + burst + back + RUN
    assert len(wf.warnings) == 1
    w = wf.warnings[0]
    assert "-200" in w and "BYT reads 'LSB' now, was 'MSB'" in w and "the others read as found" in w
    assert "does not say which write" in w
    assert_status_precedes_every_wav_command(trace)


def test_an_error_in_the_restore_with_every_pointer_read_back_as_found_is_no_warning_and_never_reports_restored_without_it(lan, opened):
    lan.fake.after_data_hook = lambda fake: fake.push_error(-200, "Execution error")  # queued before the restore, whichever write drew it
    wf, trace = fetch(lan, opened, width="BYTE")
    back = [c for k in ("SOUR", "WIDT", "STAR", "POIN", "INT") for c in (":TRIG:STAT?", f":WAV:{k}?")]
    assert trace[trace.index(":WAV:DATA?"):] == (
        [":WAV:DATA?", ":TIM:DEL?", ":TIM:SCAL?"] + restore_lan()[:-1] + [":SYST:ERR?", ":SYST:ERR?"] + back + RUN)  # the read-back is on the wire
    assert wf.warnings == []  # verified restored: no warning
    assert any("reads as found" in n for n in wf.notes)  # said, as a note
    assert_status_precedes_every_wav_command(trace)


def test_a_restore_read_back_stops_when_the_unit_no_longer_reads_stopped(opened):
    class Flip(FakeLanServer):
        armed = False

        def _answer(self, text):
            if text == ":WAV:POIN 0":
                self.armed = True  # the restore's burst
            if self.armed and text == ":TRIG:STAT?":
                return b"Auto\n"  # someone set it running again
            return super()._answer(text)

    server = Flip(FakeScope(points=2000))
    try:
        server.fake.after_data_hook = lambda fake: fake.push_error(-200, "Execution error")
        wf, trace = fetch(server, opened, width="BYTE")
    finally:
        server.close()
    tail = trace[trace.index(":WAV:DATA?"):]
    assert tail[-2:] == [":SYST:ERR?", ":TRIG:STAT?"]  # the last thing sent is the status read that said running
    assert ":TRIG:RUN" not in trace  # not read as stopped right before the run: no run (R51-4)
    assert not any(c.startswith(":WAV:") and c.endswith("?") for c in tail[tail.index(":SYST:ERR?"):])  # no `:WAV:` command after the status said running
    assert any("read-back did not complete" in w and "'Auto'" in w for w in wf.warnings)
    assert_status_precedes_every_wav_command(trace)


# ------------------------------------------------------------------------------------------------ USB is as it was
def usb_trace(monkeypatch_free_fake: FakeScope, width: str, **kw):
    pairs: list[tuple[str, bytes | None]] = []

    def responder(command):
        reply = monkeypatch_free_fake.respond(command)
        pairs.append((command, reply))
        return reply

    dev = FakeUsbDevice(responder)
    t = UsbtmcTransport(device=dev, timeout=0.5, lock_timeout=0.5)
    try:
        s = make_scope(t, monkeypatch_free_fake)
        s.sync()
        s.verify_identity()
        monkeypatch_free_fake.advance(10)
        n = len(dev.commands)
        m = len(pairs)
        wf = s.fetch_waveform("C1", points=100, width=width)
        assert_run_follows_a_stopped_status(pairs[m:])
        return wf, dev.commands[n:]
    finally:
        t.close()


def test_the_usb_wire_trace_of_a_word_fetch_still_writes_the_byte_order_at_the_start_and_in_the_restore():
    wf, trace = usb_trace(FakeScope(points=2000), "WORD")
    burst = [":WAV:SOUR C1", ":WAV:WIDT BYTE", ":WAV:STAR 0", ":WAV:POIN 0", ":WAV:INT 1", ":WAV:BYT LSB", ":SYST:ERR?"]
    assert trace == HEAD + start("WORD", [":WAV:BYT LSB", ":SYST:ERR?"]) + READ + [":TRIG:STAT?"] + burst + RUN  # the base commit's sequence
    assert wf.warnings == []


def test_the_usb_wire_trace_of_a_byte_fetch_still_writes_the_byte_order_in_the_restore():
    wf, trace = usb_trace(FakeScope(points=2000), "BYTE")
    burst = [":WAV:SOUR C1", ":WAV:WIDT BYTE", ":WAV:STAR 0", ":WAV:POIN 0", ":WAV:INT 1", ":WAV:BYT LSB", ":SYST:ERR?"]
    assert trace == HEAD + start("BYTE") + READ + [":TRIG:STAT?"] + burst + RUN
    assert wf.warnings == []


def test_a_usb_restore_error_is_attributed_by_reading_the_pointers_back_only_after_a_non_empty_queue():
    fake = FakeScope(points=2000)
    fake.after_data_hook = lambda f: f.push_error(-200, "Execution error")
    wf, trace = usb_trace(fake, "BYTE")
    back = [c for k in ("SOUR", "WIDT", "STAR", "POIN", "INT", "BYT") for c in (":TRIG:STAT?", f":WAV:{k}?")]
    burst = [":WAV:SOUR C1", ":WAV:WIDT BYTE", ":WAV:STAR 0", ":WAV:POIN 0", ":WAV:INT 1", ":WAV:BYT LSB", ":SYST:ERR?", ":SYST:ERR?"]
    assert trace == HEAD + start("BYTE") + READ + [":TRIG:STAT?"] + burst + back + RUN  # the clean path above has none of these reads
    assert wf.warnings == []
    assert_status_precedes_every_wav_command(trace)

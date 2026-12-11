"""Interrupts (Ctrl-C, SystemExit) in the middle of a command, review round 19.

The rule: a command may be in flight and its reply unread, so NOTHING is written to the scope after an interrupt (no pointer restore, no
`:TRIG:RUN`, no `*ESE` put-back), the `Scope` object refuses every further command until `sync()`, and the restore is default-deny.
Every scope here is synced first, as `connect()` does, so the `*ESE` sentinel route is the one in use."""
import traceback

import pytest

import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import CommandRejected, ScopeError, with_notes
from siglent_sds2354xhd.scope import Scope


def mk(**kw):
    fake = FakeScope(**kw)
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01, health_timeout=0.01)
    s.allow_unverified = True
    fake.advance(100)
    return fake, s


def hook(fake, on_write):
    """`on_write(text)` runs AFTER the fake has taken the command (it is in the wire log)."""
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        on_write((cmd.decode("ascii") if isinstance(cmd, bytes) else cmd).strip())

    fake.write = write
    return real


def garbled_time(fake) -> None:
    """`:HISTory:TIME?` answers something the driver cannot parse: an ordinary ScopeError after the stop, not silence."""
    def on_write(text):
        if text == ":HISTory:TIME?":
            fake.replies[-1] = b"garbage\n"

    hook(fake, on_write)


def notes_of(info) -> str:
    return " ".join(getattr(info.value, "__notes__", []))


# ------------------------------------------------------------------------------ R19-1: the same object after a caught interrupt
@pytest.mark.parametrize("where", [":ACQ:SRAT?", ":WAV:MAXP?"])
def test_the_same_scope_refuses_commands_after_a_caught_interrupt_until_it_is_synced(where):
    """A REPL, or a script that catches KeyboardInterrupt and goes on: the reply to the interrupted query is still queued and would
    answer the next query (one reply off, silently). The object refuses instead, and `sync()` puts it right."""
    fake, s = mk()
    s.sync()
    fired = []

    def on_write(text):
        if text == where and not fired:
            fired.append(len(fake.log))
            raise KeyboardInterrupt()  # the query is with the scope, its reply is queued and unread

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    assert fake.replies  # the unread reply
    for call in (s.trigger_status, lambda: s.query(":ACQ:MDEP?"), lambda: s.write(":TRIG:RUN"), s.drain_errors, s.clear_status,
                 lambda: s.fetch_waveform("C1", points=10), lambda: s.raw_query(":TRIG:MODE?")):
        with pytest.raises(ScopeError, match="interrupted.*sync\\(\\) on this Scope"):
            call()
    assert fake.commands()[fired[0]:] == []  # and none of the refusals sent anything
    assert s.sync() == "ese" and s.out_of_step is None
    # (the fake was running, so the interrupted fetch had stopped it first; an interrupt sends nothing more, so it stays stopped)
    assert s.trigger_status() == "Stop" and s.query(":ACQ:MDEP?") == "20M" and s.query(":TRIG:MODE?") == "AUTO"


def test_an_interrupt_in_a_plain_query_marks_the_object_too():
    """Not only the fetch: the mark is set where the transport is called."""
    fake, s = mk()
    s.sync()
    fired = []

    def on_write(text):
        if text == ":ACQ:MDEP?" and not fired:
            fired.append(len(fake.log))
            raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.query(":ACQ:MDEP?")
    with pytest.raises(ScopeError, match="interrupted"):
        s.trigger_status()
    assert fake.commands()[fired[0]:] == []
    s.sync()
    assert s.trigger_status() == "Auto"


def test_an_ordinary_error_does_not_mark_the_object():
    fake, s = mk()
    s.sync()
    with pytest.raises(ScopeError):
        s.fetch_waveform("C2")  # the channel is off
    assert s.out_of_step is None and s.trigger_status() == "Auto"


# ------------------------------------------------------------------------------ R19-2: the patient wait after a missed reply
@pytest.mark.parametrize("call", ["fetch_waveform", "history_frames"])
def test_nothing_is_sent_after_an_interrupt_in_the_patient_wait_that_follows_a_missed_reply(call):
    """The likeliest moment for a Ctrl-C: the scope went silent on a query and the driver is in its sentinel wait (2 s + 20 s on the real
    unit). The wait is `_alive_ese`; its `finally` used to write `*ESE <original>` after the interrupt."""
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    assert s.sync() == "ese"  # what every connect() does first
    silent_on = ":WAV:DATA?" if call == "fetch_waveform" else ":HISTory:FRAMe?"
    seen = {"hung": False, "mark": None}

    def on_write(text):
        if text == silent_on and not seen["hung"]:
            seen["hung"] = True
            fake.replies.clear()
            fake.wedged = True  # the scope hangs on this query: nothing is answered from here on (USB writes are still accepted)
        elif text == "*ESE?" and seen["hung"] and seen["mark"] is None:
            seen["mark"] = len(fake.log)  # the sentinel query is in flight ...
            raise KeyboardInterrupt()     # ... and the person presses Ctrl-C during the patient wait

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt) as info:
        if call == "fetch_waveform":
            s.fetch_waveform("C1", points=100, max_chunk=40)
        else:
            s.history_frames()
    assert seen["mark"] is not None and fake.commands()[seen["mark"]:] == []
    said = notes_of(info)
    assert "nothing more was sent" in said and "left STOPPED" in said
    token = s._ese_recorded()["token"]  # (the hung scope did not take it: "may be left" is the honest word)
    assert f"`*ESE` may be left at the sync token {token} instead of 0" in said  # the note is truthful about the one thing left altered
    assert s._ese_recorded()["original"] == 0 and token in Scope._token_values() and s.out_of_step


def test_an_interrupt_raised_by_the_read_of_a_data_page_sends_nothing():
    fake, s = mk()
    s.sync()
    real_read = fake.read_message
    seen = {"armed": False, "mark": None}
    hook(fake, lambda text: seen.__setitem__("armed", seen["armed"] or text == ":WAV:DATA?"))

    def read_message(timeout=None):
        if seen["armed"] and seen["mark"] is None:
            seen["mark"] = len(fake.log)
            raise KeyboardInterrupt()
        return real_read(timeout)

    fake.read_message = read_message
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert fake.commands()[seen["mark"]:] == [] and fake.trigger_status == "Stop" and s.out_of_step


def test_the_cli_close_out_sends_nothing_after_an_interrupt_even_with_the_debug_bracket(monkeypatch, tmp_path):
    """cli.main -> connect() (sync, identity, bracket) -> fetch -> Ctrl-C -> connect's finally."""
    import siglent_sds2354xhd.cli as cli

    log = tmp_path / "bracket.txt"
    monkeypatch.setenv("SDS2354XHD_DEBUG_REMOTE", str(log))
    fake = FakeScope(maxp=40)
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    seen = {"mark": None}

    def on_write(text):
        if text == ":WAV:STAR 40" and seen["mark"] is None:
            seen["mark"] = len(fake.log)
            raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt) as info:  # cli.main does not catch it: Python prints the traceback
        cli.main(["waveform", "C1", "--points", "100", "--no-acquisition-check"])
    shown = "".join(traceback.format_exception(info.value))
    assert fake.commands()[seen["mark"]:] == [] and fake.closed and fake.trigger_status == "Stop"
    assert "nothing more was sent" in shown and "left STOPPED" in shown
    assert "skipped" in log.read_text()


# ------------------------------------------------------------------------------ R19-5: the session sync
def test_the_session_sync_sends_nothing_after_an_interrupt():
    fake, s = mk()
    seen = {"n": 0, "mark": None}

    def on_write(text):
        if text == "*ESE?":
            seen["n"] += 1
            if seen["n"] == 2 and seen["mark"] is None:  # the read-back of the token
                seen["mark"] = len(fake.log)
                raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.sync()
    assert fake.commands()[seen["mark"]:] == [] and s.out_of_step
    assert fake.ese in Scope._token_values() and fake.ese != 0  # the token is what is left in the register


def test_a_new_session_after_an_interrupted_exchange_puts_the_recorded_original_back():
    """The original and the token are in the leftover record before the token goes out, so a NEW session (another process) that
    reads exactly that token writes the original back. (Before the record held it, only the interrupted object could.)"""
    fake, s = mk()
    seen = {"n": 0}

    def on_write(text):
        if text == "*ESE?":
            seen["n"] += 1
            if seen["n"] == 2:
                raise KeyboardInterrupt()

    real = hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.sync()
    token = fake.ese
    fake.write = real
    s2 = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01, health_timeout=0.01)
    assert token != 0 and s2.sync() == "ese" and fake.ese == 0 and s2.sync_info["ese_original"] == 0
    assert any("the token an interrupted sentinel exchange left behind" in n for n in s2.sync_info["notes"])
    assert s2._ese_recorded() is None


# ------------------------------------------------------------------------------ R19-7: default deny
def test_an_interrupt_landing_in_the_handler_of_an_ordinary_error_sends_nothing(monkeypatch):
    """Contrived (the window is a few bytecodes): an ordinary error is being classified when the interrupt arrives. Nothing has been
    allowed yet, so nothing is sent."""
    fake, s = mk()
    s.sync()
    seen = {"mark": None}

    def decode(*a, **k):
        raise RuntimeError("an ordinary error")

    def is_silence(exc):
        seen["mark"] = len(fake.log)
        raise KeyboardInterrupt()

    monkeypatch.setattr(scope_mod, "decode_samples", decode)
    monkeypatch.setattr(Scope, "_is_silence", staticmethod(is_silence))
    with pytest.raises(KeyboardInterrupt) as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert fake.commands()[seen["mark"]:] == [] and "left STOPPED" in notes_of(info) and s.out_of_step


def test_an_interrupt_in_the_classification_of_a_history_error_sends_nothing(monkeypatch):
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    s.sync()
    garbled_time(fake)  # an ordinary ScopeError: unexpected reply
    seen = {"mark": None}

    def is_silence(exc):
        seen["mark"] = len(fake.log)
        raise KeyboardInterrupt()

    monkeypatch.setattr(Scope, "_is_silence", staticmethod(is_silence))
    with pytest.raises(KeyboardInterrupt) as info:
        s.history_frames()
    assert seen["mark"] is not None and fake.commands()[seen["mark"]:] == [] and "left STOPPED" in notes_of(info)


def test_an_interrupt_in_the_restore_after_an_ordinary_error_ends_the_restore_and_keeps_the_error_as_context(monkeypatch):
    fake, s = mk()
    s.sync()
    seen = {"n": 0, "mark": None}

    def decode(*a, **k):
        raise RuntimeError("an ordinary error")

    def on_write(text):
        if text == ":WAV:SOUR C1":
            seen["n"] += 1
            if seen["n"] == 2:
                seen["mark"] = len(fake.log)
                raise KeyboardInterrupt()

    monkeypatch.setattr(scope_mod, "decode_samples", decode)
    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt) as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert isinstance(info.value.__context__, RuntimeError) and len(info.value.__notes__) == 1 and "left STOPPED" in notes_of(info)
    assert fake.commands()[seen["mark"]:] == [] and ":TRIG:RUN" not in fake.commands()


# ------------------------------------------------------------------------------ R19-6: the stop itself fails with a plain error
@pytest.mark.parametrize("really_stops", [True, False])
def test_a_fetch_whose_stop_is_reported_rejected_sends_run_and_leaves_the_acquisition_running(really_stops):
    """`:TRIG:STOP` followed by an error-queue entry is CommandRejected, not silence. The stop may have taken effect all the same (the
    error-queue check blames any queued entry on the last write), so `:TRIG:RUN` follows: the acquisition is left as found."""
    fake, s = mk()
    s.sync()
    real = fake.write

    def write(cmd, timeout=None):
        text = (cmd.decode("ascii") if isinstance(cmd, bytes) else cmd).strip()
        if text == ":TRIG:STOP":
            if really_stops:
                real(cmd, timeout)
            else:
                fake.log.append((text, timeout))  # on the wire, refused by the scope
            fake.push_error(-221, "Settings conflict")
            return
        real(cmd, timeout)

    fake.write = write
    with pytest.raises(CommandRejected, match=":TRIG:STOP") as info:
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    cmds = fake.commands()
    if really_stops:
        assert cmds.count(":TRIG:RUN") == 1 and cmds.index(":TRIG:STOP") < cmds.index(":TRIG:RUN")
        assert not notes_of(info)
    else:
        # the stop was refused: the unit reads running at the restore, so NO run (and no pointer restore) goes out; it is running as found
        assert ":TRIG:RUN" not in cmds
        assert "no pointer restore and no run were sent" in notes_of(info)
    assert fake.trigger_status == "Auto" and s.out_of_step is None


def test_a_run_that_fails_after_a_failed_stop_is_reported_on_the_error_and_shown_by_the_front_ends():
    fake, s = mk()
    s.sync()
    real = fake.write

    def write(cmd, timeout=None):
        text = (cmd.decode("ascii") if isinstance(cmd, bytes) else cmd).strip()
        real(cmd, timeout)
        if text in (":TRIG:STOP", ":TRIG:RUN"):
            fake.push_error(-221, "Settings conflict")

    fake.write = write
    with pytest.raises(CommandRejected, match=":TRIG:STOP") as info:
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    assert "could not be set running again" in notes_of(info) and ":TRIG:RUN" in notes_of(info)
    assert "could not be set running again" in with_notes(info.value)  # what the CLI and the MCP server print


def test_a_history_read_that_fails_and_whose_run_fails_reports_both():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    s.sync()
    garbled_time(fake)
    real = fake.write

    def write(cmd, timeout=None):
        real(cmd, timeout)
        if cmd == ":TRIG:RUN":
            fake.push_error(-221, "Settings conflict")

    fake.write = write
    with pytest.raises(ScopeError, match="unexpected :HISTory:TIME") as info:
        s.history_frames()
    assert "could not be set running again" in notes_of(info)


# ------------------------------------------------------------------------------ R19-3: measure
ENABLE = "measurement may be left switched ON"
SOURCE = "source may be left at C2 (it was C1)"
PKPK, FREQ = "item PKPK may be left switched on", "item FREQ may be left switched on"


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("where,nth,what,left,not_left", [
    # the setup writes
    (":MEAS ON", 1, "a measurement", [ENABLE], [SOURCE, PKPK]),
    (":MEAS:SIMP:SOUR C2", 1, "a measurement", [ENABLE, SOURCE], [PKPK]),
    (":MEAS:SIMP:ITEM PKPK,ON", 1, "a measurement", [ENABLE, SOURCE, PKPK], [FREQ]),
    # the value query in flight (the reviewer's case), and the error-queue read after a setup write
    (":MEAS:SIMP:VAL? PKPK", 1, "a measurement", [ENABLE, SOURCE, PKPK, FREQ], []),
    (":SYST:ERR?", 2, "a measurement", [ENABLE, SOURCE], [PKPK]),
    # the restore itself, after a body that worked
    (":MEAS:SIMP:ITEM PKPK,OFF", 1, "the restore after a measurement", [ENABLE, SOURCE, PKPK, FREQ], []),
    (":MEAS:SIMP:SOUR C1", 1, "the restore after a measurement", [ENABLE, SOURCE, PKPK, FREQ], []),
    (":MEAS OFF", 1, "the restore after a measurement", [ENABLE, SOURCE, PKPK, FREQ], []),
])
def test_measure_sends_nothing_after_an_interrupt_at_any_stage_and_says_what_may_be_left(exc, where, nth, what, left, not_left):
    """No restore and no error-queue read after a Ctrl-C: a command may be half in flight. The accepted cost: the items may stay on the
    display, the source at the measured channel and measurement switched on. The note says which, by how far the call had got."""
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    s.sync()
    seen = {"n": 0, "mark": None}

    def on_write(text):
        if text == where and seen["mark"] is None:
            seen["n"] += 1
            if seen["n"] == nth:
                seen["mark"] = len(fake.log)
                raise exc()

    hook(fake, on_write)
    with pytest.raises(exc) as info:
        s.measure("C2", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert seen["mark"] is not None and fake.commands()[seen["mark"]:] == []
    said = notes_of(info)
    assert len(info.value.__notes__) == 1 and f"interrupted during {what}: nothing more was sent" in said
    assert all(x in said for x in left) and not any(x in said for x in not_left)
    with pytest.raises(ScopeError, match="interrupted.*sync\\(\\)"):  # the same marking as the fetch: refused until sync()
        s.query(":MEAS?")
    assert fake.commands()[seen["mark"]:] == []
    s.sync()
    assert s.query(":MEAS:SIMP:SOUR?") in ("C1", "C2")  # in step again: the reply is the source, not a stray


def test_measure_sends_nothing_after_an_interrupt_between_two_commands(monkeypatch):
    """Nothing in flight (the interrupt lands in the driver's own computation): still no restore, and the object is still marked."""
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    s.sync()
    seen = {"mark": None}

    def implausible(self, src, values):
        seen["mark"] = len(fake.log)
        raise KeyboardInterrupt()

    monkeypatch.setattr(Scope, "_implausible", implausible)
    with pytest.raises(KeyboardInterrupt) as info:
        s.measure("C2", ["PKPK"], enable=True, check_acquisition=False)
    assert fake.commands()[seen["mark"]:] == [] and PKPK in notes_of(info) and s.out_of_step
    assert fake.state["MEASure"] is True  # left on: the accepted cost


def test_measure_still_tries_every_restore_step_after_an_ordinary_error(monkeypatch):
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    s.sync()

    def implausible(self, src, values):
        raise RuntimeError("an ordinary error")

    monkeypatch.setattr(Scope, "_implausible", implausible)
    with pytest.raises(RuntimeError) as info:
        s.measure("C2", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    tail = [c for c in fake.commands() if c.startswith(":MEAS")][-4:]
    assert tail == [":MEAS:SIMP:ITEM PKPK,OFF", ":MEAS:SIMP:ITEM FREQ,OFF", ":MEAS:SIMP:SOUR C1", ":MEAS OFF"]
    assert fake.state["MEASure"] is False and not notes_of(info) and s.out_of_step is None


def test_an_interrupt_in_the_measure_restore_after_an_ordinary_error_ends_the_restore(monkeypatch):
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    s.sync()
    seen = {"mark": None}

    def implausible(self, src, values):
        raise RuntimeError("an ordinary error")

    def on_write(text):
        if text == ":MEAS:SIMP:ITEM PKPK,OFF" and seen["mark"] is None:
            seen["mark"] = len(fake.log)
            raise KeyboardInterrupt()

    monkeypatch.setattr(Scope, "_implausible", implausible)
    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt) as info:
        s.measure("C2", ["PKPK", "FREQ"], enable=True, check_acquisition=False)
    assert fake.commands()[seen["mark"]:] == [] and isinstance(info.value.__context__, RuntimeError)
    assert "the restore after a measurement" in notes_of(info) and ENABLE in notes_of(info)


# ============================================================================== round 20
def interrupt_a_query(fake, s, command=":ACQ:MDEP?"):
    """Leave `s` out of step: Ctrl-C with `command` in flight. Returns the length of the wire log at that moment."""
    fired = []

    def on_write(text):
        if text == command and not fired:
            fired.append(len(fake.log))
            raise KeyboardInterrupt()

    real = hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.query(command)
    fake.write = real
    assert s.out_of_step
    return fired[0]


# ------------------------------------------------------------------------------ R20-1: a sync that fails does not clear the mark
def test_a_sync_that_dies_on_a_transport_error_in_its_flush_leaves_the_object_marked():
    """The realistic one: the Ctrl-C fell in the middle of a long bulk-IN transfer and the read that opens `sync()` meets the debris."""
    from siglent_sds2354xhd.errors import TransportError

    fake, s = mk()
    s.sync()
    interrupt_a_query(fake, s)
    real_read = fake.read_message
    state = {"n": 0}

    def read_message(timeout=None):
        state["n"] += 1
        if state["n"] == 1:
            raise TransportError("no valid USBTMC header in the bulk-IN data (out of step)")
        return real_read(timeout)

    fake.read_message = read_message
    with pytest.raises(TransportError) as info:
        s.sync()
    assert s.out_of_step and "still out of step" in notes_of(info)
    with pytest.raises(ScopeError, match="interrupted"):
        s.trigger_status()  # refused: not answered by the stale reply to :ACQ:MDEP?
    assert s.sync() == "ese" and s.out_of_step is None and s.trigger_status() == "Auto"  # a sync that completes clears it


def test_a_sync_whose_sentinel_fails_with_the_fallback_forbidden_leaves_the_object_marked():
    fake, s = mk()
    s.sync()
    interrupt_a_query(fake, s)
    s.sync_mode = "ese"
    fake.ese_supported = False  # the sentinel cannot work now: `*ESE?` is not answered
    with pytest.raises(ScopeError, match="forbids the fallback"):
        s.sync()
    assert s.out_of_step


def test_a_sync_refused_for_a_bad_mode_sends_nothing_and_leaves_the_object_marked():
    fake, s = mk()
    s.sync()
    mark = interrupt_a_query(fake, s)
    s.sync_mode = "bogus"
    with pytest.raises(ScopeError, match="SDS2354XHD_SYNC"):
        s.sync()
    assert s.out_of_step and fake.commands()[mark:] == [] and fake.replies  # nothing cleared, nothing flushed, nothing sent
    with pytest.raises(ScopeError, match="interrupted"):
        s.trigger_status()


def test_a_sync_that_fails_on_an_object_that_was_not_marked_does_not_mark_it():
    fake, s = mk()
    s.sync_mode = "ese"
    fake.ese_supported = False
    with pytest.raises(ScopeError, match="forbids the fallback") as info:
        s.sync()
    assert s.out_of_step is None and not notes_of(info)


# ------------------------------------------------------------------------------ R20-2: nothing but sync() reaches the transport
def test_health_on_an_out_of_step_scope_is_refused_up_front_and_sends_nothing():
    """`health()` used to go straight to the sentinel: two commands, `*ESE` left at the token, then 'nothing was sent'."""
    fake, s = mk()
    s.sync()
    mark = interrupt_a_query(fake, s)
    with pytest.raises(ScopeError, match="interrupted.*sync\\(\\)"):
        s.health()
    assert fake.commands()[mark:] == [] and fake.ese == 0 and s.out_of_step


def test_no_public_entry_point_sends_anything_on_an_out_of_step_scope(monkeypatch, tmp_path):
    """Everything but an explicit sync(): refused (or, for the liveness wrapper, "unknown" after the refusal), nothing on the wire,
    the mark still set. connect()'s close-out with the debug bracket on is included."""
    monkeypatch.setenv("SDS2354XHD_DEBUG_REMOTE", str(tmp_path / "bracket.txt"))
    fake = FakeScope()
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    with scope_mod.connect() as s:
        s.allow_unverified = True
        mark = interrupt_a_query(fake, s)
        calls = [
            s.health, s.snapshot, s.acquisition_liveness, s._liveness_or_unknown, s.identify, s.verify_identity, s.options, s.errors,
            s.drain_errors, s.clear_status, s.event_status, s.status_byte, s.run, s.stop, s.single, s.force_trigger, s.trigger_status,
            s.wait_for_trigger, s.timebase, s.acquisition, s.trigger, s.dvm, s.counter, s.screenshot, s.history_frames,
            s.remote_state, s.release_panel, s.search_results, s.mask_counts,
            lambda: s.channel(1), lambda: s.set_channel(1, scale=0.5), lambda: s.set_timebase(scale=1e-3),
            lambda: s.set_acquisition(memory_depth="2M"), lambda: s.set_trigger(level=0.1), lambda: s.set_dvm(enabled=True),
            lambda: s.set_counter(enabled=True), lambda: s.measure("C1", ["PKPK"], enable=True),
            lambda: s.fetch_waveform("C1", points=10), lambda: s.fetch_waveform("C1", points=10, stop_first=True),
            lambda: s.raw_query(":TRIG:MODE?"), lambda: s.raw_write(":TRIG:RUN"), lambda: s.query("*IDN?"), lambda: s.write(":TRIG:RUN"),
            lambda: s.slow_write(":TRIG:RUN"), lambda: s.self_cal_start(confirm=True, inputs_disconnected=True),
            lambda: s.reset(confirm=True), lambda: s.recall_factory_default(confirm=True), lambda: s.autoset(confirm=True),
        ]
        for call in calls:
            try:
                out = call()
                assert isinstance(out, dict) and out.get("acquiring") == "unknown", out  # only the swallowing liveness wrapper
            except ScopeError as e:
                assert "interrupted" in str(e), e
            assert fake.commands()[mark:] == [], call
        assert s.out_of_step
    assert fake.commands()[mark:] == [] and fake.closed


# ------------------------------------------------------------------------------ R20-3: the scope had already gone silent
def test_after_an_interrupt_in_the_wait_that_follows_a_missed_reply_the_person_is_told_the_scope_may_be_hung():
    """The scope hangs on `:WAV:DATA?`; the Ctrl-C falls in the sentinel wait, before the hang verdict. Nothing is latched, so the note
    and the refusal must carry what the driver knew: a reply was missed, look at the screen before sync()."""
    fake, s = mk()
    s.sync()
    seen = {"hung": False, "mark": None}

    def on_write(text):
        if text == ":WAV:DATA?" and not seen["hung"]:
            seen["hung"] = True
            fake.replies.clear()
            fake.wedged = True
        elif text == "*ESE?" and seen["hung"] and seen["mark"] is None:
            seen["mark"] = len(fake.log)
            raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt) as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    assert s.dead is None and s._missed_reply == "':WAV:DATA?'"
    for told in (notes_of(info), s.out_of_step):
        assert "HAD NOT ANSWERED ':WAV:DATA?'" in told and "may be hung" in told and "screen and front panel BEFORE" in told
        assert "send nothing (no sync()" in told
    with pytest.raises(ScopeError, match="HAD NOT ANSWERED"):
        s.trigger_status()
    assert fake.commands()[seen["mark"]:] == []


def test_an_ordinary_interrupt_does_not_claim_a_missed_reply_and_a_missed_reply_that_got_its_verdict_is_forgotten():
    fake, s = mk()
    s.sync()
    with pytest.raises(Exception):
        s.query(":NOSUCH:QUERY?")  # a missed reply, the check runs to its verdict: the scope is answering
    assert s._missed_reply is None and s.out_of_step is None
    interrupt_a_query(fake, s)
    assert "HAD NOT ANSWERED" not in s.out_of_step and "Call sync()" in s.out_of_step


def test_a_successful_sync_forgets_the_missed_reply():
    fake, s = mk()
    s.sync()
    state = {"n": 0}

    def on_write(text):
        if text == ":ACQ:MDEP?" and state["n"] == 0:
            state["n"] = 1
            fake.replies.clear()  # this one reply is lost
        elif text == "*ESE?" and state["n"] == 1:
            state["n"] = 2
            raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.query(":ACQ:MDEP?")
    assert s._missed_reply == "':ACQ:MDEP?'" and "HAD NOT ANSWERED" in s.out_of_step
    assert s.sync() == "ese"  # the person looked: it is alive
    assert s._missed_reply is None and s.out_of_step is None and s.query(":ACQ:MDEP?") == "20M"


# ------------------------------------------------------------------------------ R20-4: an interrupt in the put-back itself
def test_an_interrupt_inside_the_put_back_itself_is_remembered_by_the_object():
    fake = FakeScope(ese=24)
    s = Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01, health_timeout=0.01)
    real = fake.write

    def write(cmd, timeout=None):
        if cmd == "*ESE 24":
            raise KeyboardInterrupt()  # the put-back never reached the scope
        real(cmd, timeout)

    fake.write = write
    with pytest.raises(KeyboardInterrupt):
        s.sync()
    assert fake.ese in Scope._token_values() and s._ese_recorded()["original"] == 24 and s.out_of_step
    fake.write = real
    assert s.sync() == "ese" and fake.ese == 24 and s._ese_recorded() is None


# ------------------------------------------------------------------------------ R20-5: the self-calibration close-out read
def test_self_cal_finish_interrupted_in_its_patient_read_marks_the_object():
    fake, s = mk()
    s.sync()
    fake.selfcal_s = 10.0
    s.self_cal_start(confirm=True, inputs_disconnected=True)
    fake.advance(900)

    def read_patient(timeout, clock=None):
        raise KeyboardInterrupt()  # `*IDN?` has been written; its reply is unread

    fake.read_patient = read_patient
    mark = None
    with pytest.raises(KeyboardInterrupt):
        s.self_cal_finish()
    mark = len(fake.log)
    assert s.out_of_step
    with pytest.raises(ScopeError, match="interrupted"):
        s.query(":TRIG:MODE?")  # not answered by the identity string
    assert fake.commands()[mark:] == []


# ------------------------------------------------------------------------------ the decorator
DECORATED = ("_send", "query", "_query_bytes", "query_lf_result", "_read_text", "_read_patient", "_put_ese_back", "_sync_ese", "_wait_for", "_alive_ese",
             "_read_error", "clear_status", "reset", "_realign", "_confirm_tokens", "_note_ese_read_back", "_late_replies_kept")
PURE_READS = ("_late_replies_kept",)  # read one class attribute of the transport: nothing is sent, nothing to interrupt


def test_every_method_that_touches_the_transport_is_wrapped():
    """Structural: any function of Scope or its mixins whose source calls `self.transport.<something>(` must carry the marking
    decorator. This is the test that would have caught the self-calibration read."""
    import inspect

    touching = set()
    for cls in Scope.__mro__:
        for name, fn in vars(cls).items():
            fn = getattr(fn, "__func__", fn)
            if not inspect.isfunction(fn):
                continue
            inner = inspect.unwrap(fn)
            try:
                source = inspect.getsource(inner)
            except (OSError, TypeError):
                continue  # generated by the dataclass: no source, no transport call
            if "self.transport." in source:
                touching.add(name)
                assert inner is not fn and fn.__code__ is scope_mod._in_flight(lambda self: None).__code__, f"{cls.__name__}.{name} is not wrapped"
    assert touching == set(DECORATED)


@pytest.mark.parametrize("name", [n for n in DECORATED if n not in PURE_READS])
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_each_decorated_method_marks_the_object_on_an_interrupt(name, exc):
    fake, s = mk()

    class Raising:
        def __getattr__(self, attr):
            def call(*a, **k):
                raise exc()
            return call

    s.transport = Raising()
    s._ese_original = 0
    s.sync_info = {"notes": []}
    args = {"_send": (":TRIG:RUN", 1.0, False), "query": ("*IDN?",), "_query_bytes": ("*IDN?", 1.0),
            "query_lf_result": (":DEC:BUS1:RES?",), "_read_text": (1.0,),
            "_read_patient": (1.0,), "_wait_for": ("*IDN?", lambda t: True), "_alive_ese": ("x",), "_read_error": (1.0,),
            "_confirm_tokens": ([40, 41], 0, True, "x"), "_note_ese_read_back": (0, False, [])}.get(name, ())
    kwargs = {"confirm": True} if name == "reset" else {}
    with pytest.raises(exc):
        getattr(s, name)(*args, **kwargs)
    assert s.out_of_step and type(exc()).__name__ in s.out_of_step


@pytest.mark.parametrize("error", [RuntimeError("a bug"), ScopeError("an ordinary driver error"), ValueError("v")])
def test_the_decorator_does_not_mark_on_an_ordinary_error_and_passes_the_result_through(error):
    fake, s = mk()
    assert s.query("*IDN?") and s.out_of_step is None  # the result comes through the wrapper

    def boom(*a, **k):
        raise error

    fake.write = boom
    with pytest.raises(type(error)):
        s.query("*IDN?")
    assert s.out_of_step is None


# ------------------------------------------------------------------------------ R20-6: measure, ordinary errors
def test_measure_switches_measurement_off_again_when_the_setup_fails_after_meas_on():
    """`:MEAS ON` went out, then `:MEAS:SIMP:SOUR?` gets no reply (the scope still answers everything else). Not on HEAD: `:MEAS OFF`
    and its error-queue read now follow, and the error says so."""
    from siglent_sds2354xhd.errors import NoReply

    fake, s = mk()
    s.sync()
    seen = {"mark": None}

    def on_write(text):
        if text == ":MEAS:SIMP:SOUR?":
            fake.replies.clear()
            seen["mark"] = len(fake.log)

    hook(fake, on_write)
    with pytest.raises(NoReply) as info:
        s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    after = fake.commands()[seen["mark"]:]
    assert after[-2:] == [":MEAS OFF", ":SYST:ERR?"] and not any(c.startswith(":MEAS:SIMP") for c in after)
    assert fake.state["MEASure"] is False and "switched off again" in notes_of(info)


def test_measure_reports_a_setup_restore_that_fails():
    fake, s = mk()
    s.sync()

    def on_write(text):
        if text in (":MEAS ON", ":MEAS OFF"):
            fake.push_error(-221, "Settings conflict")

    hook(fake, on_write)
    with pytest.raises(CommandRejected, match=":MEAS ON") as info:
        s.measure("C1", ["PKPK"], enable=True, check_acquisition=False)
    assert ":MEAS OFF" in fake.commands() and "measurement restore incomplete" in notes_of(info)
    assert "measurement left switched on" in notes_of(info)


def test_measure_setup_that_fails_before_meas_on_sends_no_restore():
    fake, s = mk()
    s.sync()
    with pytest.raises(ScopeError, match="switched off") as info:
        s.measure("C1", ["PKPK"], check_acquisition=False)  # enable not given: refused, nothing was switched
    assert not any(c.startswith(":MEAS O") for c in fake.commands()) and not notes_of(info)
    fake.state["MEASure"] = True  # already on: a failing source query has nothing to undo

    def on_write(text):
        if text == ":MEAS:SIMP:SOUR?":
            fake.replies.clear()

    hook(fake, on_write)
    with pytest.raises(Exception) as info:
        s.measure("C1", ["PKPK"], check_acquisition=False)
    assert ":MEAS OFF" not in fake.commands() and fake.state["MEASure"] is True and not notes_of(info)


def test_measure_switches_off_an_item_whose_switch_on_was_reported_rejected_but_took_effect():
    """The restore works from what was ATTEMPTED. Not on HEAD: the rejected item gets its `,OFF` too (it stayed on, unreported)."""
    fake, s = mk()
    s.sync()

    def on_write(text):
        if text == ":MEAS:SIMP:ITEM FREQ,ON":
            fake.push_error(-221, "Settings conflict")  # the item is on; the queue also holds an entry

    hook(fake, on_write)
    with pytest.raises(CommandRejected, match="FREQ,ON") as info:
        s.measure("C1", ["PKPK", "FREQ", "MAX"], enable=True, check_acquisition=False)
    offs = [c for c in fake.commands() if c.endswith(",OFF")]
    assert offs == [":MEAS:SIMP:ITEM PKPK,OFF", ":MEAS:SIMP:ITEM FREQ,OFF"]  # MAX was never attempted
    assert fake.measure_items == set() and fake.state["MEASure"] is False and not notes_of(info)


def test_measure_with_leave_on_still_leaves_the_attempted_items_on_after_an_error():
    fake, s = mk()
    s.sync()

    def on_write(text):
        if text == ":MEAS:SIMP:ITEM FREQ,ON":
            fake.push_error(-221, "Settings conflict")

    hook(fake, on_write)
    with pytest.raises(CommandRejected):
        s.measure("C1", ["PKPK", "FREQ"], enable=True, leave_on=True, check_acquisition=False)
    assert not [c for c in fake.commands() if c.endswith(",OFF")] and fake.measure_items == {"PKPK", "FREQ"}


def test_measure_does_not_write_a_source_back_that_it_never_changed():
    fake, s = mk()
    fake.state["CHANnel2:SWITch"] = True
    s.sync()

    def on_write(text):
        if text == ":MEAS:SIMP:SOUR C2":
            fake.push_error(-221, "Settings conflict")

    hook(fake, on_write)
    with pytest.raises(CommandRejected):
        s.measure("C2", ["PKPK"], enable=True, check_acquisition=False)  # the source write was attempted: it is written back
    assert ":MEAS:SIMP:SOUR C1" in fake.commands()
    fake2, s2 = mk()
    s2.sync()
    with pytest.raises(ValueError):
        s2.measure("C1", ["NOSUCH"], enable=True)
    assert not any(c.startswith(":MEAS") for c in fake2.commands())


# ============================================================================== round 21
def test_a_check_that_ends_in_an_ordinary_error_does_not_leave_a_missed_reply_behind():
    """R21-1. The check after a missed reply dies on a transport error (no interrupt, no verdict). A LATER, unrelated interrupt on a
    healthy scope must not be reported as 'THE SCOPE HAD NOT ANSWERED <the old command>'."""
    from siglent_sds2354xhd.errors import TransportError

    fake, s = mk()
    s.sync_mode = "idn"
    s.sync()
    state = {"lost": False, "failed": False}
    real = fake.write

    def write(cmd, timeout=None):
        if cmd == "*IDN?" and state["lost"] and not state["failed"]:
            state["failed"] = True
            raise TransportError("USB write failed: injected")
        real(cmd, timeout)
        if cmd == ":ACQ:MDEP?" and not state["lost"]:
            state["lost"] = True
            fake.replies.clear()

    fake.write = write
    with pytest.raises(TransportError):
        s.query(":ACQ:MDEP?")
    fake.write = real
    assert s._missed_reply is None and s.out_of_step is None and s.query(":TRIG:MODE?") == "AUTO"
    interrupt_a_query(fake, s, ":TRIG:STAT?")
    assert "HAD NOT ANSWERED" not in s.out_of_step


def test_a_missed_error_queue_read_is_named_as_such():
    """The nit: it was the `:SYST:ERR?` after the write that went unanswered, not the write."""
    fake, s = mk()
    s.sync()
    state = {"n": 0}

    def on_write(text):
        if text == ":SYST:ERR?" and state["n"] == 0:
            state["n"] = 1
            fake.replies.clear()
        elif text == "*ESE?" and state["n"] == 1:
            state["n"] = 2
            raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.write(":TRIG:RUN")
    assert "HAD NOT ANSWERED the error-queue read (':SYST:ERR?') after ':TRIG:RUN'" in s.out_of_step


def test_an_interrupted_health_check_of_a_latched_scope_keeps_the_latch():
    """R21-2. `health()` lifts the latch for its fresh look; a Ctrl-C in its patient wait is not a verdict."""
    from siglent_sds2354xhd.errors import InstrumentUnresponsive

    fake, s = mk()
    s.sync()
    fake.wedged = True
    with pytest.raises(InstrumentUnresponsive):
        s.trigger_status()
    latch = s.dead
    assert latch

    def on_write(text):
        if text == "*IDN?":
            raise KeyboardInterrupt()  # the person gives up during the patient wait

    real = hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        s.health()
    fake.write = real
    assert s.dead == latch and s.out_of_step
    with pytest.raises(InstrumentUnresponsive):
        s.trigger_status()  # the latch speaks first


def test_a_health_check_that_ends_in_an_ordinary_error_keeps_the_latch_too():
    from siglent_sds2354xhd.errors import InstrumentUnresponsive, TransportError

    fake, s = mk()
    s.sync()
    fake.wedged = True
    with pytest.raises(InstrumentUnresponsive):
        s.trigger_status()
    latch = s.dead

    def boom(cmd, timeout=None):
        raise TransportError("USB write failed: injected")

    fake.write = boom
    with pytest.raises(TransportError):
        s.health()
    assert s.dead == latch


@pytest.mark.parametrize("call", ["health", "sync"])
def test_an_interrupt_in_a_sentinel_wait_that_went_unanswered_says_the_scope_may_be_hung(call):
    """R21-2. No query went unanswered before these two waits; the sentinel itself did."""
    fake, s = mk()
    s.sync()
    if call == "sync":
        interrupt_a_query(fake, s)
        assert "HAD NOT ANSWERED" not in s.out_of_step
    fake.wedged = True
    fake.replies.clear()
    state = {"n": 0}

    def on_write(text):
        if text == "*IDN?":
            state["n"] += 1
            if state["n"] == 2:  # the first try has timed out; the second, patient one is interrupted
                raise KeyboardInterrupt()

    hook(fake, on_write)
    with pytest.raises(KeyboardInterrupt):
        getattr(s, call)()
    assert "HAD NOT ANSWERED '*IDN?'" in s.out_of_step and "may be hung" in s.out_of_step and s.dead is None


def test_a_sentinel_wait_that_is_answered_or_that_latches_leaves_no_missed_reply_behind():
    from siglent_sds2354xhd.errors import InstrumentUnresponsive

    fake, s = mk()
    s.sync()
    assert s.health()["alive"] and s._missed_reply is None
    fake.wedged = True
    with pytest.raises(InstrumentUnresponsive):
        s.health()
    assert s._missed_reply is None and s.dead


def test_an_object_that_is_both_latched_and_marked_has_a_way_back_through_the_health_check():
    """R21-3. Marked by an interrupt; the advised sync() finds the scope silent and latches it. After the owner's power cycle the
    two refusals used to point at each other."""
    from siglent_sds2354xhd.errors import InstrumentUnresponsive

    fake, s = mk()
    s.sync()
    interrupt_a_query(fake, s)
    fake.wedged = True
    with pytest.raises(InstrumentUnresponsive):
        s.sync()
    assert s.dead and s.out_of_step
    with pytest.raises(InstrumentUnresponsive):
        s.health()  # still silent: the latch stays, and so does the mark
    assert s.dead and s.out_of_step
    fake.reset_wedge()  # the owner power-cycles the scope: it answers again
    with pytest.raises(InstrumentUnresponsive):
        s.sync()  # sync still refuses a latched object: the health check is the way back
    assert s.health()["alive"] is True and s.dead is None and s.out_of_step is None
    assert s.trigger_status()


def test_a_marked_object_that_is_not_latched_is_still_refused_by_the_health_check():
    fake, s = mk()
    s.sync()
    mark = interrupt_a_query(fake, s)
    with pytest.raises(ScopeError, match="interrupted"):
        s.health()
    assert fake.commands()[mark:] == []


# ------------------------------------------------------------------------------ the structure, over the whole package
def _package_trees():
    import ast
    import pathlib

    root = pathlib.Path(scope_mod.__file__).parent
    return {p.name: ast.parse(p.read_text(), filename=str(p)) for p in sorted(root.glob("*.py"))}


def test_no_code_in_the_package_reaches_the_transport_outside_the_marked_methods():
    """By syntax tree, over every module: an attribute named `transport` may appear only (a) inside one of the decorated methods of
    scope.py, (b) as `<x>.transport.name`, or (c) as the first argument of `getattr(<x>.transport, "holds_lock", ...)`. Any other use
    (a call through it, an alias such as `link = self.transport`, a `getattr(x, "transport")`, a helper outside the class) fails
    here, whether or not the function is a method of Scope."""
    import ast

    bad = []
    for module, tree in _package_trees().items():
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

        def function_of(node):
            while node in parents:
                node = parents[node]
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    return node
            return None

        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "transport" and isinstance(parents.get(node), ast.Call):
                bad.append(f"{module}:{node.lineno} the string 'transport' passed to a call")
            if not (isinstance(node, ast.Attribute) and node.attr == "transport"):
                continue
            parent = parents.get(node)
            fn = function_of(node)
            if isinstance(parent, ast.Attribute) and parent.attr == "name":
                continue
            if (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id == "getattr"
                    and parent.args and parent.args[0] is node and isinstance(parent.args[1], ast.Constant)
                    and parent.args[1].value == "holds_lock"):
                continue
            decorated = fn is not None and any(isinstance(d, ast.Name) and d.id == "_in_flight" for d in fn.decorator_list)
            if module == "scope.py" and decorated and fn.name in DECORATED:
                continue
            bad.append(f"{module}:{node.lineno} in {fn.name if fn else 'module level'}")
    assert bad == []


def test_the_decorated_methods_are_exactly_the_ones_that_use_the_transport():
    import ast

    tree = _package_trees()["scope.py"]
    decorated = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                 and any(isinstance(d, ast.Name) and d.id == "_in_flight" for d in n.decorator_list)}
    using = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
             and any(isinstance(a, ast.Attribute) and a.attr == "transport" and isinstance(getattr(a, "ctx", None), ast.Load)
                     for a in ast.walk(n)) and n.name in DECORATED}
    assert decorated == set(DECORATED) == using


def _guess(name):
    table = {"n": 1, "channel": 1, "source": "C1", "src": "C1", "items": ["PKPK"], "command": ":TRIG:MODE?", "confirm": True,
             "frame": 1, "slot": 1, "bus": 1, "name": "x", "timeout": 1.0, "poll": 0.0, "inputs_disconnected": True,
             "enabled": True, "scale": 1e-3, "level": 0.1, "mode": "AUTO", "memory_depth": "2M", "type": "NORMal", "item": 1,
             "x_margin": 0.1, "y_margin": 0.1, "function": 1, "which": 1, "index": 1, "text": "x", "value": 1,
             "area": "trigger", "settings": {}, "protocol": "UART", "kind": "EDGE", "trigger_status": "Stop", "clean": True}
    return table.get(name, 1)


def test_nothing_on_the_public_surface_sends_anything_on_an_out_of_step_scope():
    """Not a fixed list: every public callable and property that Scope and its mixins expose, found by enumeration and called with
    guessed arguments (the required ones, then all of them). Only sync() is exempt. A new public method is in this test the day it
    is written."""
    import inspect

    fake, s = mk()
    s.sync()
    mark = interrupt_a_query(fake, s)
    names = [n for n in dir(Scope) if not n.startswith("_") and n != "sync"
             and (isinstance(inspect.getattr_static(Scope, n), property) or callable(getattr(Scope, n, None)))]
    assert len(names) > 60
    sent = []
    for name in names:
        if isinstance(inspect.getattr_static(Scope, name), property):
            calls = [lambda name=name: getattr(s, name)]
        else:
            fn = getattr(s, name)
            try:
                params = [p for p in inspect.signature(fn).parameters.values() if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)]
            except (TypeError, ValueError):
                params = []
            required = {p.name: _guess(p.name) for p in params if p.default is p.empty}
            everything = {p.name: _guess(p.name) for p in params}
            calls = [lambda fn=fn, kw=required: fn(**kw), lambda fn=fn, kw=everything: fn(**kw)]
        for call in calls:
            try:
                call()
            except Exception:  # noqa: BLE001  (the refusal, or argument validation before it: either way nothing may be sent)
                pass
            if fake.commands()[mark:]:
                sent.append((name, fake.commands()[mark:]))
                del fake.log[mark:]
    assert sent == [] and s.out_of_step


# ------------------------------------------------------------------------------ round 22: other holders of the transport
def test_the_other_holders_of_the_transport_are_pinned_by_name():
    """The syntax-tree test above follows the attribute `transport`. Three other routes exist, each legitimate and pinned here so a
    new use of any of them fails:
    - the local name `transport` in `scope.connect()`: it may only be bound, handed to `RecordingTransport(...)`, `Scope(...)` and
      `Bracket(...)`, and closed (`transport.close()`);
    - `Bracket.rec` (panel.py), the recorder the debug bracket holds: only `.rec.sent` is ever read;
    - `RecordingTransport.inner` (panel.py), a transport wrapper: used only inside that class.
    And nowhere in the package (transport.py apart) may the string "transport" appear except as a dictionary key, nor `vars(...)` or
    `__dict__`: `vars(self)["transport"]` and `getattr(self, "transport")` are both refused."""
    import ast

    bad = []
    for module, tree in _package_trees().items():
        if module == "transport.py":
            continue
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

        def inside(node, kinds):
            names = []
            while node in parents:
                node = parents[node]
                if isinstance(node, kinds):
                    names.append(node.name)
            return names

        for node in ast.walk(tree):
            where = f"{module}:{getattr(node, 'lineno', 0)}"
            parent = parents.get(node)
            if isinstance(node, ast.Constant) and node.value == "transport" and not (isinstance(parent, ast.Dict) and node in parent.keys):
                bad.append(f"{where} the string 'transport' used as something other than a dictionary key")
            if isinstance(node, ast.Name) and node.id == "vars" or isinstance(node, ast.Attribute) and node.attr == "__dict__":
                bad.append(f"{where} vars() / __dict__")
            if isinstance(node, ast.Name) and node.id == "transport" and isinstance(node.ctx, ast.Load):
                ok = module == "scope.py" and "connect" in inside(node, (ast.FunctionDef,)) and (
                    (isinstance(parent, ast.Call) and node in parent.args and isinstance(parent.func, ast.Name)
                     and parent.func.id in ("RecordingTransport", "Scope", "Bracket"))
                    or (isinstance(parent, ast.Attribute) and parent.attr == "close" and isinstance(parents.get(parent), ast.Call)))
                if not ok:
                    bad.append(f"{where} the name `transport` used outside its pinned uses in connect()")
            if isinstance(node, ast.Attribute) and node.attr == "rec" and isinstance(node.ctx, ast.Load):
                if not (module == "panel.py" and isinstance(parent, ast.Attribute) and parent.attr == "sent"):
                    bad.append(f"{where} `.rec` used for something other than `.rec.sent`")
            if isinstance(node, ast.Attribute) and node.attr == "inner":
                if not (module == "panel.py" and "RecordingTransport" in inside(node, (ast.ClassDef,))):
                    bad.append(f"{where} `.inner` outside RecordingTransport")
    assert bad == []


def test_the_methods_whose_guessed_arguments_fail_validation_are_refused_with_valid_ones():
    """The enumerated sweep above passes vacuously for methods that stop at their own argument check. Here they get valid arguments
    (every settings area, the references, storage, the self-calibration calls with a record present) and must reach the refusal."""
    from siglent_sds2354xhd import surface

    fake, s = mk()
    s.sync()
    fake.selfcal_s = 10.0
    s.self_cal_start(confirm=True, inputs_disconnected=True)  # a record exists, so finish gets past its own checks
    fake.advance(900)
    at = interrupt_a_query(fake, s, "*OPC?")
    base = len(fake.selfcal_log)
    calls = {f"area_config({a})": (lambda a=a: s.area_config(a)) for a in surface.AREAS}
    calls.update({f"reference_config({r})": (lambda r=r: s.reference_config(r)) for r in ("REFA", "A", "RA", "REF1", "1", "R1")})
    calls.update({
        "save_waveform": lambda: s.save_waveform("C1", "abc", confirm=True),
        "save_setup": lambda: s.save_setup(1, confirm=True),
        "recall_setup": lambda: s.recall_setup(1, confirm=True),
        "self_cal_finish": s.self_cal_finish,
        "self_calibrate": lambda: s.self_calibrate(confirm=True, inputs_disconnected=True),
        "self_cal_start": lambda: s.self_cal_start(confirm=True, inputs_disconnected=True),
    })
    seen = {}
    for name, call in calls.items():
        try:
            call()
            seen[name] = "returned"
        except ScopeError as e:
            seen[name] = "refused" if "interrupted" in str(e) else f"ScopeError: {str(e)[:60]}"
        except Exception as e:  # noqa: BLE001
            seen[name] = f"{type(e).__name__}: {str(e)[:60]}"
        assert fake.commands()[at:] == [] and len(fake.selfcal_log) == base, name
    for name in ("save_waveform", "save_setup", "recall_setup", "self_cal_finish"):
        assert seen[name] == "refused", (name, seen[name])
    assert sum(v == "refused" for k, v in seen.items() if k.startswith("area_config")) >= len(surface.AREAS) - 2, seen
    assert any(v == "refused" for k, v in seen.items() if k.startswith("reference_config")), seen
    assert s.out_of_step

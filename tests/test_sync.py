"""Session start and missed replies: the reply stream must be brought into step with a
sentinel that cannot be mistaken for a stray, and what the driver restores must be reported
truthfully."""


import pytest

import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from fake_usb import FakeUsbDevice
from siglent_sds2354xhd.errors import InstrumentUnresponsive, NoReply, ScopeError
from siglent_sds2354xhd.scope import Scope, connect
from siglent_sds2354xhd.transport import UsbtmcTransport

IDN = "Siglent Technologies,SDS2354X HD,FAKE0000000001,2.5.0.1.2.3.4"


def rig(monkeypatch, strays=(), **fake_kw):
    """The real transport over the fake USB device, with replies already queued in the
    scope's output queue (as left by a killed process)."""
    fake = FakeScope(**fake_kw)
    dev = FakeUsbDevice(fake.respond)
    dev.outq.extend(s if isinstance(s, bytes) else s.encode() for s in strays)
    made = []

    def open_transport(serial=None, lock_timeout=10.0, timeout=5.0):
        t = UsbtmcTransport(device=dev, timeout=0.05, lock_timeout=lock_timeout)
        made.append(t)
        return t

    monkeypatch.setattr(scope_mod, "open_transport", open_transport)
    return fake, dev, made


def session(**kw):
    return connect(timeout=0.05, **kw)


def fast(s):
    s.liveness_timeout = s.health_timeout = s.quiet_timeout = 0.02
    return s


def use(monkeypatch, strays=(), **kw):
    fake, dev, made = rig(monkeypatch, strays, **kw)
    return fake, dev


def run_session(check):
    with session() as s:
        fast(s)
        check(s)


STRAY_SETS = [
    ["0,\"No error\"\n"],
    ["OFF\n"],
    ["1\n"],
    [IDN + "\n"],
    ["CLK, DATA, CS, EN\n"],  # a quoted label with commas looks like an identity
    ["0\n", "1.00E-06\n"],  # two strays
    ["1\n", "ON\n", IDN + "\n", "0,\"No error\"\n"],  # four
]


@pytest.mark.parametrize("strays", STRAY_SETS)
def test_a_session_starts_in_step_whatever_is_left_in_the_output_queue(monkeypatch, strays):
    fake, dev = use(monkeypatch, strays)
    for _ in range(3):  # and the following sessions stay in step too
        with session() as s:
            assert s.sync_method == "ese"
            assert s.query(":TIM:SCAL?") == "1.00E-06"
            assert s.query("*OPC?") == "1"
            assert s.query(":CHAN1:SWIT?") == "ON"
            assert s.identify().model == "SDS2354X HD"
            assert s.drain_errors() == []
    assert dev.outq == [] and dev.current is None


def test_ctrl_c_in_the_middle_of_a_query_leaves_the_next_session_in_step(monkeypatch):
    fake, dev = use(monkeypatch)
    real = dev.read
    state = {"boom": True}

    def read(ep, length, timeout=None):
        if state["boom"]:
            state["boom"] = False
            raise KeyboardInterrupt  # the process is killed after the request went out
        return real(ep, length, timeout)

    dev.read = read
    with pytest.raises(KeyboardInterrupt):
        with session() as s:
            s.query(":TIM:SCAL?")
    # the request was sent: its reply is still in the scope's queue (or already staged)
    with session() as s:
        assert s.query(":ACQ:POIN?") == "2.00E+04"
        assert s.query("*OPC?") == "1"
        assert s.identify().model == "SDS2354X HD"


def test_the_ese_register_is_put_back(monkeypatch):
    fake, dev = use(monkeypatch, ese=5)
    with session() as s:
        assert s._ese_original == 5
    assert fake.ese == 5
    with session() as s:
        s.query("*OPC?")
        # a missed reply resyncs with the same mechanism and puts it back again
        fake.errors.clear()
        with pytest.raises(NoReply):
            s.query(":ACQ:AVER?")
    assert fake.ese == 5


def test_each_sentinel_uses_a_fresh_value(monkeypatch):
    fake, dev = use(monkeypatch)
    seen = []
    orig = fake.respond

    def respond(cmd):
        if cmd.startswith("*ESE ") and "?" not in cmd:
            seen.append(int(cmd.split()[1]))
        return orig(cmd)

    fake.respond = respond
    dev.responder = respond
    with session() as s:
        for _ in range(4):
            with pytest.raises(NoReply):
                s.query(":ACQ:AVER?")
    tokens = [v for v in seen if v >= 101]  # the rest are the original value being put back
    assert len(tokens) >= 5 and all(a != b for a, b in zip(tokens, tokens[1:]))


def test_a_stray_that_equals_this_sessions_token_is_flushed_before_the_sentinel(monkeypatch):
    fake, dev = use(monkeypatch)
    it = iter([10, 20, 30, 40, 50, 60, 70, 80, 90])
    monkeypatch.setattr(scope_mod.secrets, "randbelow", lambda n: next(it))  # first token: 111
    dev.outq.append(b"111\n")  # the previous session's sentinel reply, never read
    with session() as s:
        assert s._last_token == 111
        assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"
        assert s.identify().model == "SDS2354X HD"


def test_fallback_when_the_scope_does_not_answer_ese(monkeypatch):
    fake, dev = use(monkeypatch, ["1\n", IDN + "\n"], ese_supported=False)
    with session() as s:
        assert s.sync_method == "idn"
        assert s.query(":TIM:SCAL?") == "1.00E-06"
        assert s.query("*OPC?") == "1"
        assert s.drain_errors() == []  # the rejected *ESE? left nothing behind
        # a late reply is handled by the same fallback
        dev.late_next = True
        with pytest.raises(NoReply):
            s.query(":ACQ:POIN?", timeout=0.05)
        assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"


def test_a_scope_that_is_silent_at_session_start_is_unresponsive(monkeypatch):
    fake, dev = use(monkeypatch)
    fake._dead = True
    with pytest.raises(InstrumentUnresponsive, match="forced power-off"):
        with session():
            pass


@pytest.mark.parametrize("late", ["*OPC?", ":TIM:SCAL?", "*ESR?", ":CHAN1:SWIT?", "*ESE?"])
def test_a_late_reply_after_sync_uses_the_same_sentinel(monkeypatch, late):
    fake, dev = use(monkeypatch)
    with session() as s:
        fast(s)
        dev.late_next = True
        with pytest.raises(NoReply) as ei:
            s.query(late, timeout=0.05)
        assert not isinstance(ei.value, InstrumentUnresponsive)
        assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"
        assert s.query(":CHAN1:SWIT?") == "ON" and s.identify().model == "SDS2354X HD"


def test_two_missed_replies_in_a_row_stay_in_step(monkeypatch):
    fake, dev = use(monkeypatch)
    with session() as s:
        fast(s)
        dev.late_next = True
        with pytest.raises(NoReply):
            s.query(":ACQ:POIN?", timeout=0.05)
        dev.late_next = True
        with pytest.raises(NoReply):
            s.query("*OPC?", timeout=0.05)
        assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"


def test_the_confirm_path_resyncs_too(monkeypatch):
    """A setter whose error-queue read is missed: the sentinel runs, nothing stays queued."""
    fake, dev = use(monkeypatch)
    with session() as s:
        fast(s)
        orig = s._drain
        calls = {"n": 0}

        def drain(timeout, limit=32, into=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise NoReply("simulated")
            return orig(timeout, limit, into)

        s._drain = drain
        with pytest.raises(ScopeError, match="may or may not"):
            s.write(":TIM:SCAL 2e-6")
        assert s.query(":TIM:SCAL?") == "2.00E-06" and s.query("*OPC?") == "1"


def test_a_swallowed_restore_drain_no_longer_leaves_the_stream_off(monkeypatch):
    fake = FakeScope(points=100)
    s = fast(Scope(fake, sleep=lambda x: None))
    s.sync()
    fake.busy_for(1)  # the confirmation read of the pointer restore finds the scope busy
    notes = []
    s._restore_waveform({"STAR": "0", "POIN": "0"}, notes)
    assert any("restored" in n for n in notes)
    assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1" and s.identify()


def test_restore_failure_after_a_good_fetch_shows_in_the_warnings():
    fake = FakeScope(points=100)
    s = fast(Scope(fake, sleep=lambda x: None))
    s.sync()
    orig = s._drain
    state = {"after_fetch": False}

    def drain(timeout, limit=32, into=None):
        if state["after_fetch"]:
            raise NoReply("simulated")
        return orig(timeout, limit, into)

    s._drain = drain
    real_restore = s._restore_waveform

    def restore(saved, notes):
        state["after_fetch"] = True
        return real_restore(saved, notes)

    s._restore_waveform = restore
    wf = s.fetch_waveform("C1")
    assert wf.count == 100 and any("may not all have been restored" in w for w in wf.warnings)
    state["after_fetch"] = False
    assert s.query(":TIM:SCAL?") == "1.00E-06"


# ------------------------------------------------------------- R3-2: measure
def measure_rig():
    fake = FakeScope()
    fake.state["CHANnel2:SWITch"] = True
    s = fast(Scope(fake, sleep=lambda x: None))
    return fake, s


def reject(fake, prefix):
    orig = fake.respond

    def respond(cmd):
        if cmd.startswith(prefix):
            fake.push_error(-224, "Illegal parameter value")
            return None
        return orig(cmd)

    fake.respond = respond


def test_every_restore_step_is_tried_and_the_failure_is_reported():
    fake, s = measure_rig()
    reject(fake, ":MEAS:SIMP:ITEM PKPK,OFF")
    out = s.measure("C2", ["PKPK", "FREQ"], enable=True)
    assert out["partial_restore"] and out["items_left_on"] == ["PKPK"]
    assert any("item PKPK left on" in p for p in out["restore_problems"])
    assert fake.measure_items == {"PKPK"}  # FREQ was switched off all the same
    assert fake.state["MEASure:SIMPle:SOURce"] == "C1" and fake.state["MEASure"] is False


def test_a_failed_source_restore_does_not_stop_the_others():
    fake, s = measure_rig()
    reject(fake, ":MEAS:SIMP:SOUR C1")
    out = s.measure("C2", ["PKPK"], enable=True)
    assert out["partial_restore"] and fake.measure_items == set() and fake.state["MEASure"] is False
    assert any("measurement source left at C2" in p for p in out["restore_problems"])
    assert out["items_left_on"] == []


def test_a_failed_enable_restore_is_reported():
    fake, s = measure_rig()
    reject(fake, ":MEAS OFF")
    out = s.measure("C2", ["PKPK"], enable=True)
    assert any("left switched on" in p for p in out["restore_problems"]) and fake.state["MEASure"] is True


def test_a_clean_restore_says_so():
    fake, s = measure_rig()
    out = s.measure("C2", ["PKPK"], enable=True)
    assert out["restore_problems"] == [] and out["partial_restore"] is False and out["items_left_on"] == []


def test_an_error_in_flight_carries_the_restore_problems_as_a_note():
    fake, s = measure_rig()
    fake.measure_values.pop("FREQ")
    reject(fake, ":MEAS:SIMP:ITEM PKPK,OFF")
    with pytest.raises(NoReply) as ei:
        s.measure("C2", ["PKPK", "FREQ"], enable=True)
    assert any("restore incomplete" in n and "item PKPK" in n for n in getattr(ei.value, "__notes__", []))


# ------------------------------------------------- R3-3: sources must be on
def test_dvm_and_counter_readings_need_their_source_channel_on():
    fake = FakeScope()
    s = fast(Scope(fake, sleep=lambda x: None))
    fake.state["DVM"] = fake.state["COUNter"] = True
    fake.state["DVM:SOURce"] = fake.state["COUNter:SOURce"] = "C3"  # off
    d, c = s.dvm(), s.counter()
    assert d["value"] is None and "is off" in d["note"] and c["value"] is None and "is off" in c["note"]
    assert not any("CURR" in x for x in fake.commands()) and not fake.wedged
    fake.state["CHANnel3:SWITch"] = True
    assert s.dvm()["value"] == 1.23 and s.counter()["value"] == 1000.0


def test_raw_gate_needs_the_source_channel_on_too():
    from siglent_sds2354xhd.errors import NotAllowed

    fake = FakeScope()
    s = fast(Scope(fake, sleep=lambda x: None))
    fake.state["DVM"] = True
    fake.state["DVM:SOURce"] = "C4"
    with pytest.raises(NotAllowed, match="source channel"):
        s.raw_query(":DVM:CURR?")
    fake.state["CHANnel4:SWITch"] = True
    assert s.raw_query(":DVM:CURR?") == "1.23E+00"


# ----------------------------------------------------------- R3-7 wording
def test_a_late_completion_reply_is_described_honestly():
    fake = FakeScope()
    s = fast(Scope(fake, sleep=lambda x: None))
    fake.busy_for(1)
    with pytest.raises(ScopeError, match="completion reply came late"):
        s.autoset(confirm=True)
    assert ":SYST:ERR?" in fake.commands()  # the error queue was still read
    assert s.query("*OPC?") == "1"


def test_an_unanswered_query_is_not_called_unknown_when_it_may_just_be_late():
    fake = FakeScope()
    s = fast(Scope(fake, sleep=lambda x: None))
    with pytest.raises(NoReply, match="answered too late"):
        s.query(":ACQ:AVER?")

"""The `*ESE` sync against scopes whose `*ESE` is less ideal than the fake's (the cases a review
found): the sync must never declare the scope hung by itself, must put `*ESE` back, and must fall
back to the `*IDN?` path; only silence on the patient `*IDN?` check latches."""

import asyncio
import time

import pytest

import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import InstrumentUnresponsive, ScopeError
from siglent_sds2354xhd.scope import Scope, connect


class MaskedEse(FakeScope):
    """`*ESE?` answers, but bits 1 and 6 are not implemented (read back as 0)."""

    def _respond(self, command):
        r = super()._respond(command)
        if command.startswith("*ESE ") and self.ese_supported:
            self.ese &= 0b10111101
        return r


class NoCmeBitEse(FakeScope):
    """Bit 5 (the one every token has) is not implemented: the token cannot read back."""

    def _respond(self, command):
        r = super()._respond(command)
        if command.startswith("*ESE ") and self.ese_supported:
            self.ese &= 0b11011111
        return r


class FullyMaskedEse(FakeScope):
    """`*ESE` accepts writes and always reads back 0."""

    def _respond(self, command):
        r = super()._respond(command)
        if command.startswith("*ESE "):
            self.ese = 0
        return r


class RejectEseWrite(FakeScope):
    """`*ESE?` answers; the setter is rejected with an error-queue entry."""

    def _respond(self, command):
        if command.startswith("*ESE "):
            self.push_error(-113, f"Undefined header;{command}")
            return None
        return super()._respond(command)


class SignedEse(FakeScope):
    """`*ESE?` answers signed / padded NR1, e.g. `+0`, `+32`, ` 32 `."""

    def __init__(self, *a, form="+{}", **k):
        super().__init__(*a, **k)
        self.form = form

    def _respond(self, command):
        r = super()._respond(command)
        if command.startswith("*ESE?") and r is not None:
            return self.form.format(int(r)).encode() + b"\n"
        return r


class GarbageEse(FakeScope):
    def _respond(self, command):
        if command.startswith("*ESE?"):
            return b"maybe\n"
        return super()._respond(command)


class ErrorOnEse(FakeScope):
    """The exchange works, but leaves an error-queue entry behind."""

    def _respond(self, command):
        r = super()._respond(command)
        if command.startswith("*ESE ") and "?" not in command:
            self.push_error(-222, "Data out of range")
        return r


def fast(s):
    s.liveness_timeout = s.health_timeout = s.quiet_timeout = 0.01
    return s


def open_(fake, monkeypatch):
    monkeypatch.setattr(scope_mod, "open_transport", lambda *a, **k: fake)
    orig = Scope.__init__

    def init(self, *a, **k):
        orig(self, *a, **k)
        fast(self)

    monkeypatch.setattr(Scope, "__init__", init)


CASES = [
    ("masked bits 1 and 6", lambda: MaskedEse(ese=0), 0),
    ("masked bits, original 32", lambda: MaskedEse(ese=32), 32),
    ("bit 5 not implemented", lambda: NoCmeBitEse(ese=1), 1),
    ("always reads back 0", lambda: FullyMaskedEse(ese=4), 0),  # the restore write is masked too
    ("setter rejected", lambda: RejectEseWrite(ese=0), 0),
    ("setter rejected, original 8", lambda: RejectEseWrite(ese=8), 8),
    ("answers +0", lambda: SignedEse(ese=0), 0),
    ("answers +32", lambda: SignedEse(ese=32), 32),
    ("answers ' 32 '", lambda: SignedEse(ese=32, form=" {} "), 32),
    ("answers 0032", lambda: SignedEse(ese=32, form="00{}"), 32),
    ("garbage", lambda: GarbageEse(ese=3), 3),
    ("error entry left behind", lambda: ErrorOnEse(ese=16), 16),
    ("*ESE unknown", lambda: FakeScope(ese_supported=False), 0),
]


@pytest.mark.parametrize("label,make,original", CASES)
def test_a_flaky_ese_never_latches_and_falls_back(monkeypatch, label, make, original):
    fake = make()
    open_(fake, monkeypatch)
    with connect(timeout=0.05) as s:
        assert s.sync_method in ("ese", "idn")
        # whatever happened, the stream is in step and the scope is not called hung
        assert s.query(":TIM:SCAL?") == "1.00E-06" and s.query("*OPC?") == "1"
        assert s.identify().model == "SDS2354X HD" and not s.dead
        assert s.drain_errors() == []
        info = s.sync_info
    works = label.startswith(("answers +", "answers '", "answers 0", "masked bits"))
    if works:
        # bits the token uses are the ones any device implements: the exchange succeeds
        assert info["method"] == "ese" and Scope._ese_disabled is None, label
    else:
        assert info["method"] == "idn" and Scope._ese_disabled, label
        assert any("disabled" in n for n in info["notes"]), label
    assert fake.ese == original, f"{label}: *ESE left at {fake.ese}"  # the original is put back
    if label == "always reads back 0":
        assert any(c.startswith("*ESE 4") for c in fake.commands())  # it was written back


@pytest.mark.parametrize("form", ["+{}", " {} ", "00{}", "{} "])
def test_signed_and_padded_nr1_forms_are_parsed_and_the_original_restored(monkeypatch, form):
    fake = SignedEse(ese=32, form=form)
    open_(fake, monkeypatch)
    with connect(timeout=0.05) as s:
        assert s.sync_method == "ese" and s.sync_info["ese_original"] == 32
    assert fake.ese == 32  # not written back as 0


def test_nr1_parsing():
    n = Scope._nr1
    assert [n("0"), n("+0"), n(" 12 "), n("+012"), n("255")] == [0, 0, 12, 12, 255]
    assert [n("-1"), n("256"), n("1.0"), n("ON"), n(""), n("1e1"), n("0x10")] == [None] * 7


def test_the_masked_scope_is_probed_once_per_process_then_the_method_stays_off(monkeypatch):
    fake = NoCmeBitEse()
    open_(fake, monkeypatch)
    with connect(timeout=0.05) as s:
        assert s.sync_info["method"] == "idn"
    assert "did not read back" in Scope._ese_disabled
    n = [c for c, _ in fake.log].count("*ESE?")
    with connect(timeout=0.05) as s:
        assert s.sync_info["method"] == "idn"
        assert any("not tried in this sync" in x and "this sync made no *ESE exchange" in x for x in s.sync_info["notes"])
    assert [c for c, _ in fake.log].count("*ESE?") == n  # not tried again
    # a missed reply later in the process uses the fallback too
    with connect(timeout=0.05) as s:
        from siglent_sds2354xhd.errors import NoReply

        with pytest.raises(NoReply):
            s.query(":ACQ:AVER?")
        assert s.query("*OPC?") == "1"
    assert fake.ese == 0


def test_the_sentinel_stopping_working_midway_disables_it_and_never_latches(monkeypatch):
    fake = FakeScope()
    open_(fake, monkeypatch)
    from siglent_sds2354xhd.errors import NoReply

    with connect(timeout=0.05) as s:
        assert s.sync_method == "ese"
        fake.ese_supported = False  # the register stops answering after the session started
        with pytest.raises(NoReply) as ei:
            s.query(":ACQ:AVER?")
        assert not isinstance(ei.value, InstrumentUnresponsive) and not s.dead
        assert s.sync_method == "idn" and Scope._ese_disabled
        assert s.query("*OPC?") == "1"


def test_only_total_silence_latches(monkeypatch):
    for fake in (FakeScope(), NoCmeBitEse(), RejectEseWrite(), FakeScope(ese_supported=False)):
        fake._dead = True
        open_(fake, monkeypatch)
        monkeypatch.setattr(Scope, "_ese_disabled", None)
        with pytest.raises(InstrumentUnresponsive, match="forced power-off"):
            with connect(timeout=0.05):
                pass


def test_the_original_is_restored_when_the_exchange_raises(monkeypatch):
    fake = FakeScope(ese=24)
    s = fast(Scope(fake, sleep=lambda x: None))
    real_query = fake.write

    def write(command, timeout=None):
        real_query(command, timeout)
        if command == "*ESE?" and fake.ese not in (24,):
            raise RuntimeError("an ordinary failure while the token is in the register")

    fake.write = write
    with pytest.raises(RuntimeError):
        s.sync()
    assert fake.ese == 24  # put back by the finally path


def test_after_an_interrupt_in_the_exchange_nothing_is_written_and_the_next_sync_of_the_object_puts_the_original_back():
    """Round 19: a Ctrl-C is not an ordinary failure. A command is in flight, so not even `*ESE <original>` is written; the token stays
    in the register until this object syncs again (a NEW session would read the token as the original: see docs/protocol-notes.md)."""
    fake = FakeScope(ese=24)
    s = fast(Scope(fake, sleep=lambda x: None))
    real = fake.write
    fired = []

    def write(command, timeout=None):
        real(command, timeout)
        if command == "*ESE?" and fake.ese != 24 and not fired:
            fired.append(len(fake.log))
            raise KeyboardInterrupt  # the read-back of the token is in flight

    fake.write = write
    with pytest.raises(KeyboardInterrupt):
        s.sync()
    token = fake.ese
    assert fake.commands()[fired[0]:] == [] and token != 24 and token in Scope._token_values()
    with pytest.raises(ScopeError, match="interrupted.*sync\\(\\)"):
        s.query("*IDN?")  # refused: the object is out of step
    assert fake.commands()[fired[0]:] == []
    assert s.sync() == "ese" and fake.ese == 24 and s.sync_info["ese_original"] == 24
    assert any("interrupted sentinel exchange" in n for n in s.sync_info["notes"])
    assert s.query("*ESE?") == "24" and s.out_of_step is None


def test_a_failed_restore_is_reported_not_raised(monkeypatch):
    fake = FakeScope(ese=12)
    s = fast(Scope(fake, sleep=lambda x: None))
    real = fake.write

    def write(command, timeout=None):
        if command == "*ESE 12":
            from siglent_sds2354xhd.errors import TransportError

            raise TransportError("USB write failed")
        real(command, timeout)

    fake.write = write
    assert s.sync() == "ese"  # the caller still gets its result
    assert any("could not put *ESE back to 12" in n for n in s.sync_info["notes"])


def test_a_leftover_token_is_not_silently_adopted(monkeypatch):
    fake = FakeScope(ese=40)  # looks like something an earlier crashed sentinel left
    s = fast(Scope(fake, sleep=lambda x: None))
    s.sync()
    assert s.sync_info["ese_original"] == 40
    assert any("restored as found" in n for n in s.sync_info["notes"])
    assert fake.ese == 40


def test_tokens_use_only_expected_bits_and_never_repeat_or_equal_the_original():
    s = Scope(FakeScope())
    s._ese_original = 36
    seen = []
    for _ in range(200):
        t = s._token()
        assert t >= 32 and t & ~0b111101 == 0 and t != 36
        assert not seen or t != seen[-1]
        seen.append(t)
    assert len(set(seen)) > 6


# ------------------------------------------------------------ the option
def test_env_var_selects_the_method(monkeypatch):
    for value, expect in (("idn", "idn"), ("ese", "ese"), ("auto", "ese"), ("AUTO", "ese")):
        monkeypatch.setenv("SDS2354XHD_SYNC", value)
        fake = FakeScope()
        open_(fake, monkeypatch)
        with connect(timeout=0.05) as s:
            assert s.sync_method == expect and s.sync_info["requested"] == value.lower()
        if expect == "idn":
            assert "*ESE?" not in fake.commands() and "*ESE 0" not in fake.commands()
    monkeypatch.setenv("SDS2354XHD_SYNC", "bogus")
    open_(FakeScope(), monkeypatch)
    with pytest.raises(ScopeError, match="ese, idn or auto"):
        with connect(timeout=0.05):
            pass


def test_forced_ese_does_not_fall_back(monkeypatch):
    monkeypatch.setenv("SDS2354XHD_SYNC", "ese")
    open_(NoCmeBitEse(), monkeypatch)
    with pytest.raises(ScopeError, match="forbids the fallback"):
        with connect(timeout=0.05):
            pass


def test_forced_idn_never_touches_ese(monkeypatch):
    monkeypatch.setenv("SDS2354XHD_SYNC", "idn")
    fake = FakeScope(ese=7)
    open_(fake, monkeypatch)
    with connect(timeout=0.05) as s:
        s.query("*OPC?")
        from siglent_sds2354xhd.errors import NoReply

        with pytest.raises(NoReply):
            s.query(":ACQ:AVER?")
    assert not any(c.startswith("*ESE") for c in fake.commands()) and fake.ese == 7


def test_the_method_is_in_health_and_identify_output(monkeypatch):
    fake = FakeScope()
    open_(fake, monkeypatch)
    monkeypatch.setattr(srv, "connect", scope_mod.connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    for name in ("sds_health_check", "sds_identify"):
        out = asyncio.run(srv.mcp.call_tool(name, {})).structured_content
        assert out["sync"]["method"] == "ese" and out["sync"]["requested"] == "auto"
    fake2 = NoCmeBitEse()
    open_(fake2, monkeypatch)
    monkeypatch.setattr(Scope, "_ese_disabled", None)
    out = asyncio.run(srv.mcp.call_tool("sds_health_check", {})).structured_content
    assert out["sync"]["method"] == "idn" and any("disabled" in n for n in out["sync"]["notes"])


def test_the_masked_scope_does_not_latch_the_server_and_health_is_ok(monkeypatch):
    """The reported repro: sds_identify / sds_health_check / sds_status all work and nothing latches."""
    for make in (lambda: MaskedEse(), lambda: NoCmeBitEse(), lambda: FullyMaskedEse(), lambda: RejectEseWrite(), lambda: SignedEse(ese=0),
                 lambda: SignedEse(ese=32), lambda: FakeScope(ese_supported=False), lambda: FakeScope(ese=32)):
        fake = make()
        open_(fake, monkeypatch)
        monkeypatch.setattr(srv, "connect", scope_mod.connect)
        monkeypatch.setattr(srv, "_unresponsive", None)
        monkeypatch.setattr(Scope, "_ese_disabled", None)
        t = time.perf_counter()
        for name in ("sds_identify", "sds_health_check", "sds_status"):
            asyncio.run(srv.mcp.call_tool(name, {}))
        assert srv._unresponsive is None and time.perf_counter() - t < 5
        assert not fake.errors, fake.errors


def test_cost_of_each_method_in_commands(monkeypatch):
    """Round trips per session start on the fake (the real cost is each round trip, about 1.5-3 ms, plus the
    0.2 s quiet window both methods share)."""
    counts = {}
    for mode in ("ese", "idn"):
        monkeypatch.setenv("SDS2354XHD_SYNC", mode)
        fake = FakeScope()
        open_(fake, monkeypatch)
        monkeypatch.setattr(Scope, "_ese_disabled", None)
        with connect(timeout=0.05):
            n_sync = len(fake.log)
        counts[mode] = n_sync
    # connect() = sync + *IDN? (verify). ese: *ESE?, *ESE n, *ESE?, *ESE orig, :SYST:ERR?, *IDN? = 6;
    # idn: *IDN?, :SYST:ERR?, *IDN? = 3 (the same fake round trips; the 0.2 s quiet window is shared)
    assert counts["ese"] == 6 and counts["idn"] == 3, counts


def test_an_entry_queued_before_the_session_is_not_blamed_on_the_ese_exchange_and_later_sessions_say_they_made_none(monkeypatch):
    """Stage 3 (2026-12-08, run 3a2 and later): a killed process's unknown query left -113 in the queue; the next session's `*ESE`
    exchange found it, disabled the route for the process and said the scope queued errors DURING the exchange; every later session
    of that process then repeated the reason as if it were a fresh finding, though its wire log shows no `*ESE` exchange."""
    fake = FakeScope()
    fake.push_error(-113, "Undefined header;:MEASure:DITMe1:EDGE1?")
    open_(fake, monkeypatch)
    with connect(timeout=0.05) as s:
        assert s.sync_method == "idn"
        first = list(s.sync_info["notes"])
    assert "may have been queued earlier" in Scope._ese_disabled and "not shown to have failed" in Scope._ese_disabled
    assert not any("queued errors during" in n for n in first)
    assert any(n.startswith("*ESE sentinel disabled for this process") for n in first)
    ese_writes = [c for c in fake.commands() if c.startswith("*ESE")]
    with connect(timeout=0.05) as s:
        assert s.sync_method == "idn"
        later = list(s.sync_info["notes"])
    assert [c for c in fake.commands() if c.startswith("*ESE")] == ese_writes  # this session sent nothing on `*ESE`
    note = next(n for n in later if "not tried in this sync" in n)
    assert "disabled earlier in this process" in note and "this sync made no *ESE exchange" in note
    assert not any("queued errors during" in n or "skipped" in n for n in later)

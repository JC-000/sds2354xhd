"""No waveform fetch of a RUNNING acquisition (2026-12-09, one unit, one firmware, one signal, one timebase).

Observed 4 of 4: a waveform fetch of a running acquisition left the unit apparently fine (the remote lock switched ON at it), but the next stop
followed by a run never acquired again (status `Arm`, counter 0, until a power cycle). A stop and run with stopped fetches between was alive 7 of 7
(8 of 8 with one stop and run without a fetch). The
fake models it (`poisoned`, then `acq_dead` at the next stop, and the lock ON). Which `:WAV:` command does it is not known, so the rule is
stronger than the finding: NO `:WAV:` command at all is sent unless the unit reads a known stopped status at that moment (before the first
one, before `:WAV:MAXP?`, the pointer settings, `:WAV:PRE?`, every `:WAV:DATA?` page, the pointer restore at the end, and on the raw path),
and no run unless it reads stopped then. These tests check the wire log of every public path."""

import asyncio
import json
from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import siglent_sds2354xhd.cli as cli
import siglent_sds2354xhd.mcp_server as srv
import siglent_sds2354xhd.scope as scope_mod
from fake_scope import FakeScope
from siglent_sds2354xhd.errors import BlockError, ScopeError
from siglent_sds2354xhd.scope import Scope, WaveformStopLost


def mk(**kw):
    fake = FakeScope(**kw)
    fake.advance(100)  # no driver change is "recent" at the start
    return fake, Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)


def waveform_commands(cmds):
    return [i for i, c in enumerate(cmds) if c.startswith(":WAV:")]


def assert_stop_precedes_every_waveform_command(cmds):
    wav = waveform_commands(cmds)
    assert wav, "the fetch sent no waveform command at all"
    assert ":TRIG:STOP" in cmds and cmds.index(":TRIG:STOP") < wav[0]
    assert cmds.index(":TRIG:RUN") > wav[-1]  # and it is set running again only after the last one


def lock_off(fake):
    """The remote lock stays OFF across every public fetch path (the fake switches it ON at a `:WAV:DATA?` answered while running)."""
    return fake.state["SYSTem:REMote"] is False


def reject_run(fake):
    """The fake rejects `:TRIG:RUN` (-221) and leaves the status as it is."""
    real = fake.write

    def write(command, timeout=None):
        if command == ":TRIG:RUN":
            fake.errors.append('-221,"Settings conflict"')
            return None
        return real(command, timeout)

    fake.write = write


def still_alive_after_stop_and_run(fake, s):
    s.stop()
    s.run()
    fake.advance(10)
    return fake.trigger_status == "Auto" and not fake.acq_dead and s.query(":ACQ:NUMACq?") != "0"


# ------------------------------------------------------------------------------------------------ the fake models the finding
def test_the_fake_dies_after_a_data_read_while_running_and_the_next_stop_and_run():
    fake = FakeScope()
    fake.write(":WAV:DATA?")
    assert fake.read_message() and fake.running_data_reads == 1 and fake.trigger_status == "Auto" and not fake.acq_dead  # looks fine
    fake.write(":TRIG:STOP")
    fake.write(":TRIG:RUN")
    fake.write(":TRIG:STAT?")
    assert fake.read_message().strip() == b"Arm"
    fake.write(":ACQ:NUMACq?")
    assert fake.read_message().strip() == b"0"


def test_the_fake_stays_alive_after_stopped_reads():
    fake = FakeScope()
    fake.write(":TRIG:STOP")
    fake.write(":WAV:DATA?")
    fake.read_message()
    fake.write(":TRIG:RUN")
    assert fake.running_data_reads == 0 and not fake.poisoned and not fake.acq_dead and fake.trigger_status == "Auto"


# ------------------------------------------------------------------------------------------------ the driver, running AUTO and NORMal
@pytest.mark.parametrize("mode", ["AUTO", "NORMal"])
@pytest.mark.parametrize("kw", [
    {"points": 100},  # one page
    {"points": 100, "max_chunk": 40},  # three pages
    {"points": 100, "width": "WORD"},
    {"points": 100, "restore": False},
    {"points": 100, "check_acquisition": False},
    {},  # the whole record
    {"points": 10, "start": 500},
])
def test_a_fetch_of_a_running_acquisition_stops_first_reads_and_runs_again_whatever_the_page_count(mode, kw):
    fake, s = mk()
    fake.state["TRIGger:MODE"] = mode
    wf = s.fetch_waveform("C1", **kw)
    cmds = fake.commands()
    assert_stop_precedes_every_waveform_command(cmds)
    assert cmds.count(":TRIG:STOP") == 1 and cmds.count(":TRIG:RUN") == 1
    assert fake.running_data_reads == 0 and not fake.poisoned and lock_off(fake)
    assert fake.trigger_status == "Auto" and wf.count > 0
    assert any("stopped for the read and set running again" in n for n in wf.notes)  # the result says so plainly
    assert still_alive_after_stop_and_run(fake, s)


def test_a_fetch_of_a_stopped_acquisition_leaves_it_stopped_and_never_sends_stop_or_run():
    for status in ("Stop", "FStop"):
        fake, s = mk()
        fake.trigger_status = status
        wf = s.fetch_waveform("C1", points=100)
        cmds = fake.commands()
        assert ":TRIG:STOP" not in cmds and ":TRIG:RUN" not in cmds and fake.trigger_status == status
        assert not any("stopped for the read" in n for n in wf.notes) and not fake.poisoned and lock_off(fake)


def test_stop_first_stops_before_every_waveform_command_and_leaves_it_stopped():
    fake, s = mk()
    s.fetch_waveform("C1", points=100, stop_first=True)
    cmds = fake.commands()
    assert cmds.index(":TRIG:STOP") < waveform_commands(cmds)[0] and ":TRIG:RUN" not in cmds and fake.trigger_status == "Stop"
    assert not fake.poisoned and lock_off(fake)


def test_no_pointer_query_is_sent_before_the_stop_either():
    """Which `:WAV:` command does it is unknown, so not even the `:WAV:SOUR?`-style pointer reads go out while it runs."""
    fake, s = mk()
    s.fetch_waveform("C1", points=100)
    cmds = fake.commands()
    first_wav = waveform_commands(cmds)[0]
    assert cmds.index(":TRIG:STOP") < first_wav
    assert [c for c in cmds[:cmds.index(":TRIG:STOP")] if c.startswith(":WAV")] == []


# ------------------------------------------------------------------------------------------------ other running states: refused, nothing sent
@pytest.mark.parametrize("setup", ["single_armed", "ftrig", "roll"])
def test_any_other_running_state_is_refused_before_anything_waveform_related_is_sent(setup):
    fake, s = mk()
    if setup == "single_armed":
        fake.stop_after_polls = 100
        s.single()
        assert fake.trigger_status == "Ready"
    elif setup == "ftrig":
        fake.state["TRIGger:MODE"] = "FTRIG"
        fake.trigger_status = "Ready"
        fake.stop_after_polls = 100
    else:
        fake.trigger_status = "Roll"
    fake.advance(10)
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="running.*unable to acquire until a power cycle.*Stop it first.*wait for the single") as info:
        s.fetch_waveform("C1", points=100, check_acquisition=False)
    sent = fake.commands()[n:]
    assert not any(c.startswith(":WAV:") for c in sent) and ":TRIG:STOP" not in sent and ":TRIG:RUN" not in sent
    assert fake.running_data_reads == 0 and not fake.poisoned
    assert "nothing was sent" in str(info.value)


def test_a_dead_unit_fails_at_the_preamble_as_the_real_one_did_and_the_error_carries_the_not_acquiring_finding():
    """12:02:38 on the real unit: 'preamble field horizontal_interval is not finite'. The liveness verdict used to die with the warnings."""
    fake, s = mk()
    fake.acq_dead = True
    fake.trigger_status = "Arm"
    with pytest.raises(BlockError, match="horizontal_interval is not finite") as info:
        s.fetch_waveform("C1", points=100)
    cmds = fake.commands()
    assert any("NOT ACQUIRING" in n for n in info.value.__notes__)
    assert cmds.index(":TRIG:STOP") < waveform_commands(cmds)[0] and ":WAV:DATA?" not in cmds and ":TRIG:RUN" in cmds  # run sent: it was running
    assert fake.running_data_reads == 0 and lock_off(fake)


# ------------------------------------------------------------------------------------------------ R31-1: the stop must be confirmed
@pytest.mark.parametrize("stop_first", [False, True])
def test_a_stop_that_did_not_take_sends_nothing_waveform_and_no_run(stop_first):
    fake, s = mk()
    fake.stop_ignored = True  # `:TRIG:STOP` accepted, nothing changed
    with pytest.raises(WaveformStopLost, match="the stop did not take effect"):
        s.fetch_waveform("C1", points=100, stop_first=stop_first)
    cmds = fake.commands()
    assert ":TRIG:STOP" in cmds and waveform_commands(cmds) == [] and ":TRIG:RUN" not in cmds
    assert fake.running_data_reads == 0 and not fake.poisoned and lock_off(fake)


# ------------------------------------------------------------------------------------------------ R31-2: a restart during the read
def test_a_restart_between_pages_abandons_the_read_before_the_next_data_command_and_sends_no_run_and_no_restore():
    fake, s = mk()
    fake.after_data_hook = lambda f: setattr(f, "trigger_status", "Auto")  # the unit is restarted after the first page
    with pytest.raises(WaveformStopLost, match="no longer reads stopped before :WAV:DATA\\? \\(page 2\\)") as info:
        s.fetch_waveform("C1", points=100, max_chunk=40)
    cmds = fake.commands()
    first = cmds.index(":WAV:DATA?")
    assert cmds.count(":WAV:DATA?") == 1 and waveform_commands(cmds)[-1] == first  # no later :WAV: at all: no pointer restore either
    assert ":TRIG:RUN" not in cmds[first:] and fake.running_data_reads == 0 and lock_off(fake)
    assert any("nothing was sent after this" in n for n in info.value.__notes__)


def test_a_restart_before_the_preamble_abandons_the_read_before_it():
    fake, s = mk()
    real = fake.write

    def write(command, timeout=None):
        real(command, timeout)
        if command.startswith(":WAV:POIN "):  # the setter (the last pointer write), not the `:WAV:POIN?` query
            fake.trigger_status = "Auto"

    fake.write = write
    with pytest.raises(WaveformStopLost, match="before :WAV:PRE\\?"):
        s.fetch_waveform("C1", points=100)
    cmds = fake.commands()
    assert ":WAV:PRE?" not in cmds and ":WAV:DATA?" not in cmds and ":TRIG:RUN" not in cmds


# ------------------------------------------------------------------------------------------------ R31-3: the raw path
@pytest.mark.parametrize("line", [":WAV:SOUR?", "WAVeform:STARt?", "waveform:maxpoint?", ":WAV:STAR 5", "WAVEFORM:POINT 10", ":WAV:WIDT BYTE"])
def test_the_raw_path_sends_a_waveform_command_only_to_a_unit_that_reads_stopped(line):
    fake, s = mk()
    n = len(fake.commands())
    call_raw = s.raw_query if line.endswith("?") else s.raw_write
    with pytest.raises(ScopeError, match="refused, nothing was sent.*Stop or FStop"):
        call_raw(line)
    assert fake.commands()[n:] == [":TRIG:STAT?"] and not fake.poisoned and lock_off(fake)  # only the status read went out
    fake.trigger_status = "Stop"
    n = len(fake.commands())
    call_raw(line)
    assert len(fake.commands()) > n + 1 and fake.commands()[n] == ":TRIG:STAT?"  # the status read, then the command itself


def test_the_raw_path_reads_the_status_for_a_non_waveform_command_not_at_all():
    fake, s = mk()
    n = len(fake.commands())
    s.raw_query(":TRIG:STAT?")
    assert fake.commands()[n:] == [":TRIG:STAT?"]


# ------------------------------------------------------------------------------------------------ R31-4: fail closed
@pytest.mark.parametrize("word", ["", "Stopped", "garbled", "Single"])
@pytest.mark.parametrize("stop_first", [False, True])
def test_a_status_that_is_not_known_sends_nothing_waveform_and_no_run(word, stop_first):
    fake, s = mk()
    fake.trigger_status = word
    fake.stop_ignored = stop_first  # (stop_first: the stop does nothing, the status stays unknown)
    n = len(fake.commands())
    with pytest.raises(ScopeError, match="not a status the driver knows") as info:
        s.fetch_waveform("C1", points=100, stop_first=stop_first)
    sent = fake.commands()[n:]
    assert not any(c.startswith(":WAV:") for c in sent) and ":TRIG:RUN" not in sent
    assert (":TRIG:STOP" in sent) == stop_first and lock_off(fake)
    if not stop_first:  # refused on the first status read, by _autostop_state
        assert "refused, nothing was sent" in str(info.value) and sent.count(":TRIG:STAT?") == 1


# ------------------------------------------------------------------------------------------------ nothing is run after silence or an interrupt
def test_no_run_after_an_interrupt_during_the_read_and_still_nothing_waveform_while_running():
    fake, s = mk()
    real = fake.write

    def write(command, timeout=None):
        if command == ":WAV:DATA?":
            raise KeyboardInterrupt()
        return real(command, timeout)

    fake.write = write
    with pytest.raises(KeyboardInterrupt):
        s.fetch_waveform("C1", points=100)
    cmds = fake.commands()
    assert ":TRIG:RUN" not in cmds and cmds.index(":TRIG:STOP") < waveform_commands(cmds)[0] and not fake.poisoned


# ------------------------------------------------------------------------------------------------ B: the 5 s rule is gone
def test_the_depth_change_rule_is_gone_and_a_fetch_right_after_a_depth_change_stops_first_instead():
    assert not hasattr(scope_mod, "RUNNING_FETCH_AFTER_DEPTH_S") and not hasattr(Scope, "_depth_change_age")
    fake, s = mk()
    s.set_acquisition(memory_depth="2M")
    fake.advance(1)  # moments later: still inside the old 5 s window, and inside the settle window
    wf = s.fetch_waveform("C1", points=100)
    assert_stop_precedes_every_waveform_command(fake.commands()) and wf.count == 100
    assert not fake.poisoned


# ------------------------------------------------------------------------------------------------ the MCP tool and the CLI
@pytest.fixture
def mcp(monkeypatch):
    fake = FakeScope()

    @contextmanager
    def connect(**kw):
        fake.advance(10)
        yield Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)

    monkeypatch.setattr(srv, "connect", connect)
    monkeypatch.setattr(srv, "_unresponsive", None)
    fake.advance(100)
    return fake


def call(name, **args):
    r = asyncio.run(srv.mcp.call_tool(name, args))
    sc = getattr(r, "structured_content", None)
    return sc if sc else json.loads(r.content[0].text)


def test_the_mcp_tool_stops_first_for_a_running_acquisition_and_says_so(mcp):
    out = call("sds_waveform", points=100)
    assert_stop_precedes_every_waveform_command(mcp.commands())
    assert mcp.running_data_reads == 0 and any("stopped for the read and set running again" in n for n in out["notes"])
    assert mcp.trigger_status == "Auto" and lock_off(mcp)


def test_the_mcp_tool_refuses_a_single_that_is_armed(mcp):
    mcp.stop_after_polls = 100
    call("sds_control", action="single")
    n = len(mcp.commands())
    with pytest.raises(ToolError, match="unable to acquire until a power cycle"):
        call("sds_waveform", points=100, check_acquisition=False)
    assert not any(c.startswith(":WAV:") for c in mcp.commands()[n:])


def test_the_mcp_tool_with_stop_first_leaves_it_stopped(mcp):
    call("sds_waveform", points=100, stop_first=True)
    cmds = mcp.commands()
    assert cmds.index(":TRIG:STOP") < waveform_commands(cmds)[0] and ":TRIG:RUN" not in cmds and mcp.trigger_status == "Stop"


@pytest.fixture
def cli_fake(monkeypatch):
    fake = FakeScope(points=1000)
    fake.advance(100)

    @contextmanager
    def connect(**kw):
        yield Scope(fake, sleep=fake.advance, wallclock=fake.now, monoclock=fake.now, liveness_timeout=0.01)

    monkeypatch.setattr(cli, "connect", connect)
    return fake


def test_the_cli_stops_first_for_a_running_acquisition(cli_fake, capsys):
    assert cli.main(["waveform", "1", "-o", "w.csv", "--points", "100"]) == 0
    assert_stop_precedes_every_waveform_command(cli_fake.commands())
    out = json.loads(capsys.readouterr().out)
    assert any("stopped for the read and set running again" in n for n in out["notes"]) and cli_fake.running_data_reads == 0
    assert lock_off(cli_fake)


def test_the_cli_refuses_a_forced_trigger_state_and_sends_nothing_waveform(cli_fake, capsys):
    cli_fake.state["TRIGger:MODE"] = "FTRIG"
    cli_fake.trigger_status = "Ready"
    cli_fake.stop_after_polls = 100
    assert cli.main(["waveform", "1", "-o", "w.csv", "--points", "100"]) == 1
    assert "unable to acquire until a power cycle" in capsys.readouterr().err
    assert waveform_commands(cli_fake.commands()) == [] and ":TRIG:STOP" not in cli_fake.commands()


def test_every_sequence_of_public_tools_leaves_the_fake_alive(mcp):
    """The fake is running; read it every way the tools allow, then stop and run: it must still acquire."""
    call("sds_waveform", points=100)
    call("sds_waveform", points=100, width="WORD", path="b.npy", format="npy")
    call("sds_waveform", points=20, start=100, preview_points=5, path="c.csv")
    asyncio.run(srv.mcp.call_tool("sds_screenshot", {}))
    call("sds_control", action="stop")
    call("sds_waveform", points=100, path="d.csv")
    call("sds_control", action="run")
    mcp.advance(10)
    assert not mcp.poisoned and not mcp.acq_dead and mcp.running_data_reads == 0 and mcp.trigger_status == "Auto" and lock_off(mcp)


# ------------------------------------------------------------------------------------------------ R31-9: no overwrite over MCP; the file check comes first
def test_neither_mcp_file_tool_has_an_overwrite_argument():
    for name in ("sds_waveform", "sds_screenshot"):
        assert "overwrite" not in srv.mcp._tool_manager.get_tool(name).parameters["properties"]


def test_an_existing_waveform_file_is_refused_before_anything_is_sent_and_the_text_says_what_to_do_over_mcp(mcp, tmp_path):
    call("sds_waveform", points=100, path="w.csv")
    first = (tmp_path / "data" / "w.csv").read_text()
    n = len(mcp.commands())
    with pytest.raises(ToolError, match="already exists: choose another path, or leave the path out") as info:
        call("sds_waveform", points=100, path="w.csv")
    assert "overwrite=true" not in str(info.value)
    assert len(mcp.commands()) == n  # not even the session sync went out: nothing was stopped for a save that cannot happen
    assert (tmp_path / "data" / "w.csv").read_text() == first


def test_an_existing_sidecar_is_refused_before_anything_is_sent(mcp, tmp_path):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "x.csv.json").write_text("{}")
    n = len(mcp.commands())
    with pytest.raises(ToolError, match="x.csv.json already exists: choose another path"):
        call("sds_waveform", points=100, path="x.csv")
    assert len(mcp.commands()) == n and mcp.trigger_status == "Auto"


def test_an_existing_screenshot_file_is_refused_before_anything_is_sent(mcp, tmp_path):
    asyncio.run(srv.mcp.call_tool("sds_screenshot", {"path": "s.png", "return_image": False}))
    n = len(mcp.commands())
    with pytest.raises(ToolError, match="already exists: choose another path"):
        asyncio.run(srv.mcp.call_tool("sds_screenshot", {"path": "s.png", "return_image": False}))
    assert len(mcp.commands()) == n


def test_the_cli_refuses_an_existing_output_file_before_the_scope_is_opened(cli_fake, capsys):
    assert cli.main(["waveform", "1", "-o", "w.csv", "--points", "100"]) == 0
    n = len(cli_fake.commands())
    capsys.readouterr()
    assert cli.main(["waveform", "1", "-o", "w.csv", "--points", "100"]) == 1
    assert "already exists" in capsys.readouterr().err and len(cli_fake.commands()) == n
    cli_fake.advance(10)  # (the first fetch's own stop and run were changes: the second must not meet the settle check)
    assert cli.main(["waveform", "1", "-o", "w.csv", "--points", "100", "--overwrite"]) == 0  # the command line keeps its flag


def test_sds_screenshot_without_image_and_without_path_saves_a_new_timestamped_file_and_returns_its_path(mcp, tmp_path):
    r = asyncio.run(srv.mcp.call_tool("sds_screenshot", {"return_image": False}))
    blocks = r.content if hasattr(r, "content") else r[0]
    info = json.loads([b.text for b in blocks if b.type == "text"][-1])
    saved = info["saved_to"]
    assert saved.startswith(str((tmp_path / "data").resolve())) and saved.endswith(".png")
    assert open(saved, "rb").read() == mcp.png and info["bytes"] == len(mcp.png)
    assert not any(b.type == "image" for b in blocks)


def test_sds_screenshot_with_the_image_and_no_path_saves_nothing_as_before(mcp, tmp_path):
    asyncio.run(srv.mcp.call_tool("sds_screenshot", {}))
    assert not (tmp_path / "data").exists() or list((tmp_path / "data").iterdir()) == []


# ------------------------------------------------------------------------------------------------ R31-5: the boot hint is gone
def test_there_is_no_boot_hint_any_more():
    assert not hasattr(Scope, "_boot_hint")


# ------------------------------------------------------------------------------------------------ R31-6: the note is written from the outcome
def test_the_note_says_the_run_failed_when_it_did_and_never_claims_it_was_set_running_again():
    fake, s = mk()
    reject_run(fake)
    wf = s.fetch_waveform("C1", points=100)
    assert any("could not be set running again" in w for w in wf.warnings)
    assert not any("stopped for the read and set running again" in n for n in wf.notes)
    assert any("NOT set running again" in n and "left STOPPED" in n for n in wf.notes) and fake.trigger_status == "Stop"


# ------------------------------------------------------------------------------------------------ R31-8: after the driver's own run in AUTO
def test_after_the_run_in_auto_the_result_says_the_acquisition_restarted():
    fake, s = mk()
    wf = s.fetch_waveform("C1", points=100)
    assert any("set running again afterwards" in n and "the acquisition restarted" in n and "'Auto'" in n for n in wf.notes)
    assert not wf.warnings


def test_after_the_run_in_auto_an_arm_that_stays_is_said_plainly_without_retry_or_second_run():
    fake, s = mk()
    real = fake.write

    def write(command, timeout=None):
        real(command, timeout)
        if command == ":TRIG:RUN":
            fake.trigger_status = "Arm"  # the unit does not restart

    fake.write = write
    t0 = fake.now()
    wf = s.fetch_waveform("C1", points=100)
    text = " ".join(wf.warnings)
    assert "not been seen to restart" in text and "'Arm'" in text and "dead acquisition state" in text and "no second run" in text
    assert "200 us/div" in text and "still filling" in text and "inferred" in text
    assert fake.commands().count(":TRIG:RUN") == 1  # no retry, no extra run
    assert 2.0 <= fake.now() - t0 < 3.5  # bounded: about 2 s of polling


def test_after_the_run_in_normal_nothing_is_polled():
    fake, s = mk()
    fake.state["TRIGger:MODE"] = "NORMal"
    n_stat = fake.commands().count(":TRIG:STAT?")
    s.fetch_waveform("C1", points=100)
    cmds = fake.commands()
    assert cmds[cmds.index(":TRIG:RUN"):].count(":TRIG:STAT?") == 0 and n_stat == 0


# ------------------------------------------------------------------------------------------------ sequence mode
def test_a_running_acquisition_in_sequence_mode_is_refused_before_anything_waveform_related():
    fake, s = mk()
    fake.state["ACQuire:SEQuence"] = True
    with pytest.raises(ScopeError, match="(?s)nothing was sent.*sequence mode.*UNTESTED"):
        s.fetch_waveform("C1", points=100, check_acquisition=False)
    cmds = fake.commands()
    assert waveform_commands(cmds) == [] and ":TRIG:STOP" not in cmds and ":TRIG:RUN" not in cmds


def test_a_stopped_acquisition_in_sequence_mode_is_read_as_before():
    fake, s = mk()
    fake.state["ACQuire:SEQuence"] = True
    fake.trigger_status = "Stop"
    assert s.fetch_waveform("C1", points=100, check_acquisition=False).count == 100


# ------------------------------------------------------------------------------------------------ the fake models the lock
def test_the_fake_switches_the_remote_lock_on_at_a_data_read_while_running():
    fake = FakeScope()
    assert lock_off(fake)
    fake.write(":WAV:DATA?")
    fake.read_message()
    assert not lock_off(fake)


# ------------------------------------------------------------------------------------------------ the counter settles after it is switched on
def test_set_counter_waits_for_a_counter_it_switched_on_and_reports_how_long():
    fake, s = mk()
    fake.counter_settle_s = 1.2
    out = s.set_counter(enabled=True)
    assert out["value"] == 1000.0 and out["settled_after_s"] == 1.5 and "note" not in out


def test_set_counter_says_so_when_the_value_is_still_zero_after_the_bounded_wait():
    fake, s = mk()
    fake.counter_settle_s = 60.0
    t0 = fake.now()
    out = s.set_counter(enabled=True)
    assert out["value"] == 0.0 and "may not have settled" in out["note"] and out["settled_after_s"] == 2.5
    assert fake.now() - t0 < 4


def test_set_counter_does_not_wait_when_the_counter_was_already_on_or_is_switched_off():
    fake, s = mk()
    s.set_counter(enabled=True)
    fake.advance(60)
    fake.counter_settle_s = 60.0
    t0 = fake.now()
    out = s.set_counter(enabled=True)  # already on: as before
    assert "settled_after_s" not in out and fake.now() == t0
    assert "settled_after_s" not in s.set_counter(enabled=False)


# ------------------------------------------------------------------------------------------------ R32: the restore and the run are gated too
def wav_commands_sent_to_a_running_unit(fake, cmds_with_status):
    return [c for c, st in cmds_with_status if c.startswith(":WAV:") and st not in ("Stop", "FStop")]


def tag_wire(fake, hook=None):
    """(command, trigger status when it arrived); `hook(fake, command)` runs before the command is processed."""
    seen = []
    real = fake.write

    def write(command, timeout=None):
        text = (command.decode() if isinstance(command, bytes) else command).strip()
        if hook:
            hook(fake, text)
        seen.append((text, fake.trigger_status))
        return real(command, timeout)

    fake.write = write
    return seen


def test_a_restart_during_the_last_page_sends_no_pointer_restore_and_no_run():
    fake, s = mk()
    seen = tag_wire(fake)
    fake.after_data_hook = lambda f: setattr(f, "trigger_status", "Auto")  # restarted while the last (only) page was read
    wf = s.fetch_waveform("C1", points=100, check_acquisition=False)
    cmds = [c for c, _ in seen]
    assert wav_commands_sent_to_a_running_unit(fake, seen) == [] and ":TRIG:RUN" not in cmds
    assert cmds[cmds.index(":WAV:DATA?"):].count(":TRIG:STAT?") >= 1 and not any(c.startswith(":WAV:") for c in cmds[cmds.index(":WAV:DATA?") + 1:])
    text = " ".join(wf.notes + wf.warnings)
    assert "'Auto'" in text and "no pointer restore and no run were sent" in text and "left STOPPED" not in text
    assert "set running again afterwards" not in text


def test_a_re_arm_seen_at_the_preamble_sends_no_pointer_restore_and_no_run():
    fake, s = mk()

    def hook(f, c):
        if c == ":WAV:PRE?":
            f.trigger_status = "Arm"

    seen = tag_wire(fake, hook)
    with pytest.raises(ScopeError, match="re-armed during the read") as info:
        s.fetch_waveform("C1", points=100, check_acquisition=False)
    cmds = [c for c, _ in seen]
    after = cmds[cmds.index(":WAV:PRE?") + 1:]
    assert not any(c.startswith(":WAV:") for c in after) and ":TRIG:RUN" not in after
    assert wav_commands_sent_to_a_running_unit(fake, seen) == [":WAV:PRE?"]  # the preamble itself went out on the status read just before
    assert "no pointer restore and no run were sent" in " ".join(info.value.__notes__) and "'Arm'" in " ".join(info.value.__notes__)


def test_a_re_arm_after_the_preamble_of_a_stopped_by_the_caller_fetch_sends_no_pointer_restore():
    fake, s = mk()
    fake.trigger_status = "Stop"  # the caller stopped it: the driver sends no run in any case
    fake.after_data_hook = lambda f: setattr(f, "trigger_status", "Ready")
    seen = tag_wire(fake)
    wf = s.fetch_waveform("C1", points=100, check_acquisition=False)
    cmds = [c for c, _ in seen]
    assert not any(c.startswith(":WAV:") for c in cmds[cmds.index(":WAV:DATA?") + 1:]) and ":TRIG:RUN" not in cmds
    assert any("'Ready'" in w and "no pointer restore" in w for w in wf.warnings)


def test_a_status_read_without_a_reply_at_the_restore_sends_no_pointer_restore_and_no_run():
    fake, s = mk()
    state = {"data": 0, "done": False}

    def hook(f, c):
        if c == ":WAV:DATA?":
            state["data"] += 1
        elif c == ":TRIG:STAT?" and state["data"] == 1 and not state["done"]:
            state["done"] = True
            f.busy_for(1)  # the status read in the page loop gets no reply

    seen = tag_wire(fake, hook)
    with pytest.raises(BaseException):
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    cmds = [c for c, _ in seen]
    assert ":TRIG:RUN" not in cmds
    after = cmds[cmds.index(":WAV:DATA?") + 1:]
    setters = [i for i, c in enumerate(after) if c.startswith(":WAV:") and " " in c]
    # the restore (the unit answers again and reads Stop) goes out only after a status read of its own, after the silent one
    assert not setters or after[:setters[0]].count(":TRIG:STAT?") >= 2
    assert all(st in ("Stop", "FStop") for c, st in seen if c.startswith(":WAV:"))


def test_the_wav_maxp_query_is_preceded_by_a_status_read():
    fake, s = mk()

    def hook(f, c):
        if c == ":ACQ:POIN?":
            f.trigger_status = "Auto"  # restarted between the first check and :WAV:MAXP?

    seen = tag_wire(fake, hook)
    with pytest.raises(WaveformStopLost, match="before :WAV:MAXP\\?"):
        s.fetch_waveform("C1", points=100, check_acquisition=False)
    assert ":WAV:MAXP?" not in [c for c, _ in seen]
    assert wav_commands_sent_to_a_running_unit(fake, seen) == [] and ":TRIG:RUN" not in [c for c, _ in seen]


def test_the_note_of_an_abandoned_fetch_says_what_was_read_not_that_it_is_stopped():
    fake, s = mk()
    fake.after_data_hook = lambda f: setattr(f, "trigger_status", "Auto")
    with pytest.raises(WaveformStopLost) as info:
        s.fetch_waveform("C1", points=100, max_chunk=40, check_acquisition=False)
    notes = " ".join(info.value.__notes__)
    assert "the unit reads 'Auto' (running)" in notes and "does not leave it stopped" in notes
    assert "left STOPPED" not in notes and "set it running again" not in notes
    assert ":WAV: readout pointers" in notes  # the pointers line stays


def test_no_reply_to_the_status_read_right_after_the_drivers_own_stop_says_the_stop_was_sent():
    fake, s = mk()
    state = {"stopped": False, "done": False}

    def hook(f, c):
        if c == ":TRIG:STOP":
            state["stopped"] = True
        elif c == ":TRIG:STAT?" and state["stopped"] and not state["done"]:
            state["done"] = True
            f.busy_for(1)

    seen = tag_wire(fake, hook)
    with pytest.raises(BaseException) as info:
        s.fetch_waveform("C1", points=100, check_acquisition=False)
    cmds = [c for c, _ in seen]
    assert ":TRIG:RUN" not in cmds and not any(c.startswith(":WAV:") for c in cmds)  # nothing more after the missed reply
    notes = " ".join(getattr(info.value, "__notes__", []))
    assert "had sent `:TRIG:STOP`" in notes and "probably left stopped" in notes and "no run was sent" in notes

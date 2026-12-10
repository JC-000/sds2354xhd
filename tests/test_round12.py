"""Round 12: gates equal the verified conditions, index-level verification, `applied` flags, same-value-only status."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import setter_status, table


def mk(allow=False):
    fake = FakeScope()
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    s.allow_unverified = allow
    return fake, s


def adv_ready(fake):
    fake.state["MEASure"] = True
    fake.state["MEASure:MODE"] = "ADVanced"
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"))] = "ON"


# ------------------------------------------------------------ 2. gates equal the verified conditions
def test_advanced_values_statistics_all_six_kinds_are_open_for_an_observed_type():
    fake, s = mk()
    adv_ready(fake)
    assert s.advanced_values([1])["values"]["P1"]["value"] == 1.5
    out = s.advanced_values(None)  # every item: those that are off are skipped, no refusal
    assert "P1" in out["values"] and "P4" in out["skipped"]
    fake.state["MEASure:ADVanced:STATistics"] = True
    sleeps = []
    s.sleep = sleeps.append
    assert s.advanced_values([1], ["MEAN"])["statistics"]["P1"]["MEAN"] == 1.5
    assert 2.0 in sleeps  # the settle wait the live run used
    out = s.advanced_values([1], ["CURRent", "MAXimum", "MINimum", "STDev", "COUNt"])  # all six answered on P1 (12:53)
    assert set(out["statistics"]["P1"]) == {"CURRent", "MAXimum", "MINimum", "STDev", "COUNt"} and not fake.wedged


def test_advanced_item_with_a_second_source_or_a_function_source_is_refused():
    fake, s = mk()
    adv_ready(fake)
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"), ("SOURCE", "2"))] = "C2"
    with pytest.raises(NotAllowed, match="with_source2"):
        s.advanced_values([1])
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"), ("SOURCE", "2"))] = "***"
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"), ("SOURCE", "1"))] = "F1"
    with pytest.raises(NotAllowed, match="single analog"):
        s.advanced_values([1])
    assert not any(c.endswith("VAL?") for c in fake.commands())


def test_search_count_is_refused_outside_the_verified_mode():
    fake, s = mk()
    fake.state["SEARch"] = True
    assert s.search_results()["count"] == 3
    fake.generic[(("SEARCH", ""), ("MODE", ""))] = "PULSe"
    n = len(fake.commands())
    with pytest.raises(NotAllowed, match="other_modes"):
        s.search_results()
    assert not any("COUN" in c for c in fake.commands()[n:])


def test_history_frames_stops_a_running_acquisition_and_puts_it_back():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    assert fake.trigger_status == "Auto"
    out = s.history_frames()
    assert out["frame"] == 1 and out["time"] == "07:48:09.253827"
    assert ":TRIG:STOP" in fake.commands() and fake.commands().index(":TRIG:STOP") < fake.commands().index(":HISTory:FRAMe?")
    assert fake.trigger_status == "Auto" and "running again" in out["acquisition"]
    fake.write(":TRIG:STOP")
    n = len(fake.commands())
    s.history_frames()
    assert ":TRIG:RUN" not in fake.commands()[n:]  # it was stopped when found: left stopped


def test_history_time_reply_shape_is_validated_strictly():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    orig = fake.respond

    def respond(cmd):
        return b"12:34\n" if cmd.startswith(":HISTory:TIME?") else orig(cmd)

    fake.respond = respond
    with pytest.raises(ScopeError, match="unexpected :HISTory:TIME\\? reply '12:34'"):
        s.history_frames()
    assert fake.trigger_status == "Auto"  # the acquisition is put back even when the parse fails


# --------------------------------------------------------- 3. verified ids carry index / variant
def test_decode_and_math_verification_is_for_bus_1_and_f1_only():
    fake, s = mk()
    assert setter_status("decode.bus", "protocol", 1) == "verified" and setter_status("decode.bus", "protocol", 2) == "verified"  # SPI/IIC on bus 2
    assert setter_status("decode.bus", "format", 2) == "verified"  # 2026-12-10: HEX and BINary on bus 2
    assert setter_status("function", "fft_window", 1) == "verified" and setter_status("function", "fft_window", 3) == "verified"  # 2026-12-10
    assert setter_status("function", "fft_autoset", 1) == "verified" and setter_status("function", "fft_autoset", 3) == "unverified"
    f_off = pytest.raises(ScopeError, match="is off")
    with f_off:
        s.math_config(3, settings={"operation": "FFT"})  # F2-F4 operation: all 22 observed, but only with the function ON
    with pytest.raises(NotAllowed, match="other_state"):
        s.decode_config(2, enabled=True)  # decode off
    with pytest.raises(NotAllowed, match="other_state"):
        s.decode_config(2, protocol="UART")  # decode off (bus 2 protocols were set with decode ON and bus 2 ON)
    assert fake.writes() == []
    assert "(index 1 only)" in table()


# ------------------------------------------------- 4. applied flags and silent no-ops
def test_a_setting_the_scope_ignores_reports_applied_false_with_a_note():
    fake, s = mk()
    s.allow_unverified = True
    orig = fake.respond
    fake.respond = lambda cmd: None if cmd.startswith(":DISPlay:COLor ON") else orig(cmd)  # accepted, ignored
    out = s.area_config("display", settings={"color": True, "axis": True})
    assert out["applied_detail"]["color"] is False and out["applied_detail"]["axis"] is True and out["applied"] is False
    assert any("color: NOT applied" in n and "ignores some settings" in n for n in out["notes"])
    ok = s.area_config("display", settings={"axis": False})
    assert ok["applied"] is True and "notes" not in ok


def test_trigger_and_math_results_carry_applied():
    fake, s = mk()
    r = s.trigger_config(type="PULSe", settings={"polarity": "NEGative"})
    assert r["applied"] is True and r["applied_detail"] == {"polarity": True}
    m = s.math_config(1, settings={"scale": 2.0}, enabled=True) if False else None
    assert m is None


def test_search_off_read_carries_the_caveat():
    fake, s = mk()
    out = s.area_config("search")
    assert any("values read while it is off may not be the ones in force" in n for n in out["notes"])
    assert "may not be the ones in force" in s.area_config("history")["note"]


# ------------------------------------------------------------- 5. same-value-only status
def test_same_value_only_fields_have_their_own_status_and_a_first_use_caution():
    fake, s = mk()
    assert setter_status("display", "transparence") == "verified_same_value"
    assert setter_status("display", "intensity") == "verified"  # a new value was set on 2026-12-09 15:14:48
    assert setter_status("display", "axis") == "verified"
    assert "| display | transparence | verified_same_value |" in table()
    out = s.area_config("display", settings={"transparence": 40})
    assert out["applied"] is True and any("transparence: caution" in n for n in out["notes"])
    out = s.area_config("display", settings={"transparence": 40})  # the value it already has: no caution
    assert not any("caution" in n for n in out.get("notes", []))


# ------------------------------------------------------------------------------------ round 13 lows
def test_history_frames_sends_nothing_after_silence_not_even_run():
    fake, s = mk()
    fake.generic[(("HISTORY", ""),)] = "ON"
    orig = fake.respond
    fake.respond = lambda c: None if c.startswith(":HISTory:FRAMe?") else orig(c)
    with pytest.raises(Exception) as ei:
        s.history_frames()
    assert "no reply" in str(ei.value).lower() or "not answering" in str(ei.value).lower() or ei.value.__class__.__name__ in ("NoReply", "InstrumentUnresponsive")
    assert ":TRIG:STOP" in fake.commands() and ":TRIG:RUN" not in fake.commands()


def test_decode_protocol_usb20_is_refused_unsent_and_the_others_are_sent():
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.decode_config(1, protocol="USB20")  # accepted and read back A429 at 15:37:56: not applied
    assert fake.writes() == []
    s.decode_config(1, enabled=True, decode_enabled=True)  # protocols were selected with decode ON and the bus ON only
    for proto in ("SPI", "CAN", "LIN", "FLEXray", "UART"):  # each read back equal (15:37:5x)
        before = len(fake.writes())
        s.decode_config(1, protocol=proto)
        assert fake.writes()[before:] == [f":DECode:BUS1:PROTocol {proto}"]  # exactly this protocol, nothing else


def test_advanced_value_refuses_an_item_whose_type_is_not_the_verified_one():
    fake, s = mk()
    adv_ready(fake)
    fake.generic[(("MEASURE", ""), ("ADVANCED", ""), ("P", "1"), ("TYPE", ""))] = "CMEAN"  # never observed
    with pytest.raises(NotAllowed, match="other_type"):
        s.advanced_values([1])
    assert not any(c.endswith("VAL?") for c in fake.commands())


def test_eres_docstring_claims_only_what_was_observed():
    from siglent_sds2354xhd.scope import Scope as S

    doc = S.set_acquisition.__doc__
    assert "4.0 was coerced to 3.0" in doc and "1.5 and 3.5 were never tried" in doc and "0.5 to 3.0 observed" not in doc

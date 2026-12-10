"""2026-12-10 live sweep, part 1: trigger setters that had a same-value write only now carry a new value (one unit, each type selected, new value
read back, found value written back). Each row: exact wire header, the gates (limit mode, hold-off mode), the quirks (partner source, lower time limit
under LESSthan, UART tx threshold 5.9) and the threshold storage step. The fake models only what was observed; other behaviour is a labelled fixture."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import setter_status


def mk(channels=(1, 2, 3, 4)):
    fake = FakeScope()
    for n in channels:
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def sent(fake, header):
    return [c for c in fake.writes() if c.split(" ")[0] == header]


# (trigger type, group, key, value, header as sent on 2026-12-10 with the leading colon, extra settings the state needs: the limit or hold-off mode)
H = {"hldevent": {"holdoff": "EVENts"}, "hldtime": {"holdoff": "TIME"}}
ROWS = [
    ("VIDeo", "video", "lcnt", 301, ":TRIGger:VIDeo:LCNT", {}), ("VIDeo", "video", "level", -1.2, ":TRIGger:VIDeo:LEVel", {}),
    ("VIDeo", "video", "line", 2, ":TRIGger:VIDeo:LINE", {}), ("VIDeo", "video", "source", "C3", ":TRIGger:VIDeo:SOURce", {}),
    ("WINDow", "window", "hldevent", 2, ":TRIGger:WINDow:HLDEVent", H["hldevent"]), ("WINDow", "window", "hldtime", 1e-6, ":TRIGger:WINDow:HLDTime", H["hldtime"]),
    ("WINDow", "window", "hlevel", 0.3833, ":TRIGger:WINDow:HLEVel", {}), ("WINDow", "window", "llevel", -0.2833, ":TRIGger:WINDow:LLEVel", {}),
    ("WINDow", "window", "source", "C3", ":TRIGger:WINDow:SOURce", {}),
    ("INTerval", "interval", "hldevent", 2, ":TRIGger:INTerval:HLDEVent", H["hldevent"]),
    ("INTerval", "interval", "hldtime", 1e-6, ":TRIGger:INTerval:HLDTime", H["hldtime"]),
    ("INTerval", "interval", "level", 0.3, ":TRIGger:INTerval:LEVel", {}), ("INTerval", "interval", "source", "C3", ":TRIGger:INTerval:SOURce", {}),
    ("INTerval", "interval", "tupper", 2e-3, ":TRIGger:INTerval:TUPPer", {"limit": "INNer"}),
    ("INTerval", "interval", "tlower", 1e-7, ":TRIGger:INTerval:TLOWer", {"limit": "INNer", "tupper": 2e-3}),  # the run set tlower with tupper 2e-3 in force (the lower limit goes against the stored upper one)
    ("DROPout", "dropout", "hldevent", 2, ":TRIGger:DROPout:HLDEVent", H["hldevent"]), ("DROPout", "dropout", "hldtime", 1e-6, ":TRIGger:DROPout:HLDTime", H["hldtime"]),
    ("DROPout", "dropout", "level", 0.3, ":TRIGger:DROPout:LEVel", {}), ("DROPout", "dropout", "source", "C3", ":TRIGger:DROPout:SOURce", {}),
    ("DROPout", "dropout", "time", 3e-4, ":TRIGger:DROPout:TIME", {}),
    ("RUNT", "runt", "hldevent", 2, ":TRIGger:RUNT:HLDEVent", H["hldevent"]), ("RUNT", "runt", "hldtime", 1e-6, ":TRIGger:RUNT:HLDTime", H["hldtime"]),
    ("RUNT", "runt", "hlevel", 0.3, ":TRIGger:RUNT:HLEVel", {}), ("RUNT", "runt", "llevel", -0.35, ":TRIGger:RUNT:LLEVel", {}),
    ("RUNT", "runt", "source", "C3", ":TRIGger:RUNT:SOURce", {}), ("RUNT", "runt", "tupper", 2e-3, ":TRIGger:RUNT:TUPPer", {"limit": "LESSthan"}),
    ("QUALified", "qualified", "elevel", 0.3, ":TRIGger:QUALified:ELEVel", {}), ("QUALified", "qualified", "esource", "C3", ":TRIGger:QUALified:ESource", {}),
    ("QUALified", "qualified", "qlevel", 0.3, ":TRIGger:QUALified:QLEVel", {}), ("QUALified", "qualified", "qsource", "C3", ":TRIGger:QUALified:QSource", {}),
    ("QUALified", "qualified", "tupper", 2e-3, ":TRIGger:QUALified:TUPPer", {"limit": "LESSthan"}),
    ("QUALified", "qualified", "type", "STATE_DLY,HIGH", ":TRIGger:QUALified:TYPE", {}),
    ("NEDGe", "nedge", "source", "C3", ":TRIGger:NEDGe:SOURce", {}), ("NEDGe", "nedge", "idle", 1e-6, ":TRIGger:NEDGe:IDLE", {}),
    ("NEDGe", "nedge", "edge", 2, ":TRIGger:NEDGe:EDGE", {}), ("NEDGe", "nedge", "level", 0.3, ":TRIGger:NEDGe:LEVel", {}),
    ("NEDGe", "nedge", "hldtime", 1e-6, ":TRIGger:NEDGe:HLDTime", H["hldtime"]), ("NEDGe", "nedge", "hldevent", 2, ":TRIGger:NEDGe:HLDEVent", H["hldevent"]),
    ("SHOLd", "shold", "csource", "C3", ":TRIGger:SHOLd:CSource", {}), ("SHOLd", "shold", "cthreshold", 0.3, ":TRIGger:SHOLd:CTHReshold", {}),
    ("SHOLd", "shold", "dthreshold", 0.3, ":TRIGger:SHOLd:DTHReshold", {}), ("SHOLd", "shold", "tupper", 2e-3, ":TRIGger:SHOLd:TUPPer", {"limit": "LESSthan"}),
    ("IIC", "iic", "address", 82, ":TRIGger:IIC:ADDRess", {}), ("IIC", "iic", "dat2", 100, ":TRIGger:IIC:DAT2", {}), ("IIC", "iic", "data", 100, ":TRIGger:IIC:DATA", {}),
    ("IIC", "iic", "dlength", 2, ":TRIGger:IIC:DLENgth", {}), ("IIC", "iic", "sclsource", "C3", ":TRIGger:IIC:SCLSource", {}),
    ("IIC", "iic", "sclthreshold", 1.95, ":TRIGger:IIC:SCLThreshold", {}), ("IIC", "iic", "sdathreshold", 1.95, ":TRIGger:IIC:SDAThreshold", {}),
    ("SPI", "spi", "clkthreshold", 1.95, ":TRIGger:SPI:CLKThreshold", {}), ("SPI", "spi", "csthreshold", 1.95, ":TRIGger:SPI:CSThreshold", {}),
    ("SPI", "spi", "cstype", "CS", ":TRIGger:SPI:CSTYpe", {}), ("SPI", "spi", "dlength", 16, ":TRIGger:SPI:DLENgth", {}),
    ("SPI", "spi", "misothreshold", 1.95, ":TRIGger:SPI:MISOThreshold", {}), ("SPI", "spi", "mosithreshold", 1.95, ":TRIGger:SPI:MOSIThreshold", {}),
    ("SPI", "spi", "ncsthreshold", 1.95, ":TRIGger:SPI:NCSThreshold", {}),
    ("UART", "uart", "baud", "9600", ":TRIGger:UART:BAUD", {}), ("UART", "uart", "data", 99, ":TRIGger:UART:DATA", {}),
    ("UART", "uart", "dlength", 7, ":TRIGger:UART:DLENgth", {}), ("UART", "uart", "rxsource", "C3", ":TRIGger:UART:RXSource", {}),
    ("UART", "uart", "rxthreshold", 1.95, ":TRIGger:UART:RXTHreshold", {}), ("UART", "uart", "stop", "2", ":TRIGger:UART:STOP", {}),
    ("UART", "uart", "txthreshold", 5.0, ":TRIGger:UART:TXTHreshold", {}),
    ("LIN", "lin", "baud", "9600bps", ":TRIGger:LIN:BAUD", {}), ("LIN", "lin", "dat2", 100, ":TRIGger:LIN:DAT2", {}), ("LIN", "lin", "data", 100, ":TRIGger:LIN:DATA", {}),
    ("LIN", "lin", "error_dlength", 3, ":TRIGger:LIN:ERRor:DLENgth", {}), ("LIN", "lin", "error_id", 5, ":TRIGger:LIN:ERRor:ID", {}),
    ("LIN", "lin", "id", 32, ":TRIGger:LIN:ID", {}), ("LIN", "lin", "source", "C3", ":TRIGger:LIN:SOURce", {}), ("LIN", "lin", "threshold", 1.95, ":TRIGger:LIN:THReshold", {}),
    ("CAN", "can", "baud", "100kbps", ":TRIGger:CAN:BAUD", {}), ("CAN", "can", "dat2", 100, ":TRIGger:CAN:DAT2", {}), ("CAN", "can", "data", 100, ":TRIGger:CAN:DATA", {}),
    ("CAN", "can", "id", 292, ":TRIGger:CAN:ID", {}), ("CAN", "can", "source", "C3", ":TRIGger:CAN:SOURce", {}), ("CAN", "can", "threshold", 1.95, ":TRIGger:CAN:THReshold", {}),
]


@pytest.mark.parametrize("gtype,grp,key,value,header,extra", ROWS, ids=[f"{r[1]}-{r[2]}" for r in ROWS])
def test_each_newly_verified_row_goes_out_with_the_header_the_unit_was_given_and_reads_back(gtype, grp, key, value, header, extra):
    assert setter_status(f"trigger.{grp}", key) == "verified"
    fake, s = mk()
    out = s.trigger_config(type=gtype, settings={**extra, key: value})
    assert len(sent(fake, header)) == 1 and fake.errors == []
    assert out["type"].upper() == gtype.upper() and out["applied_detail"][key] is True
    for ex in extra:  # the gating state is written before the field (holdoff mode, limit)
        w = fake.writes()
        i_field = next(i for i, c in enumerate(w) if c.split(" ")[0] == header)
        assert any(c.split(" ")[0].upper().endswith(ex.upper()) for c in w[:i_field])


def test_the_trigger_types_are_selected_first_and_the_call_says_so():
    fake, s = mk()
    out = s.trigger_config(type="RUNT", settings={"hlevel": 0.3})
    w = fake.writes()
    assert w.index(":TRIG:TYPE RUNT") < next(i for i, c in enumerate(w) if c.startswith(":TRIGger:RUNT:HLEVel"))
    assert any("selected first" in n for n in out["notes"])


# ------------------------------------------------------------------------------------------------------- hold-off mode gate
@pytest.mark.parametrize("gtype,key,value,mode", [("WINDow", "hldevent", 2, "OFF"), ("WINDow", "hldevent", 2, "TIME"), ("WINDow", "hldtime", 1e-6, "OFF"),
                                                  ("INTerval", "hldtime", 1e-6, "EVENts"), ("DROPout", "hldevent", 2, "OFF"), ("RUNT", "hldtime", 1e-6, "OFF"),
                                                  ("NEDGe", "hldevent", 2, "TIME")])
def test_a_hold_off_count_or_time_is_refused_in_another_hold_off_mode_with_nothing_sent(gtype, key, value, mode):
    fake, s = mk()
    s.trigger_config(type=gtype, settings={"holdoff": mode})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="trigger.holdoff.other_mode"):
        s.trigger_config(settings={key: value})
    assert len(fake.writes()) == n  # the state was only read


def test_the_hold_off_mode_of_the_same_call_is_written_and_read_back_before_the_field():
    fake, s = mk()
    out = s.trigger_config(type="WINDow", settings={"hldevent": 2, "holdoff": "EVENts"})
    w = [c.split(" ")[0] for c in fake.writes()]
    assert w.index(":TRIGger:WINDow:HOLDoff") < w.index(":TRIGger:WINDow:HLDEVent") and out["applied"] is True
    # a mode of the call that does not match the field refuses the call before anything is written (R43-4)
    fake2, s2 = mk()
    s2.trigger_config(type="WINDow")
    n2 = len(fake2.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s2.trigger_config(settings={"hldtime": 1e-6, "holdoff": "EVENts"})
    assert len(fake2.writes()) == n2


def test_pulse_slope_and_edge_hold_off_fields_are_not_gated_on_the_mode_they_were_verified_before():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"hldevent": 3})
    assert any(c.startswith(":TRIGger:PULSe:HLDEVent") for c in fake.writes())


# ------------------------------------------------------------------------------------------------------- limit mode gate
@pytest.mark.parametrize("gtype,key,value,limit", [("INTerval", "tupper", 2e-3, "LESSthan"), ("INTerval", "tlower", 1e-7, "GREATerthan"),
                                                   ("RUNT", "tupper", 2e-3, "GREATerthan"), ("SHOLd", "tupper", 2e-3, "INNer"),
                                                   ("QUALified", "tupper", 2e-3, "OUTer")])
def test_a_time_limit_is_refused_under_a_limit_it_was_not_applied_under(gtype, key, value, limit):
    fake, s = mk()
    s.trigger_config(type=gtype, settings={"limit": limit})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="trigger.time_limit.other_limit"):
        s.trigger_config(settings={key: value})
    assert len(fake.writes()) == n


@pytest.mark.parametrize("gtype", ["RUNT", "QUALified", "SHOLd"])
def test_the_lower_limit_of_runt_qualified_and_setup_hold_under_lessthan_is_refused_and_the_fake_ignores_it(gtype):
    fake, s = mk()
    s.trigger_config(type=gtype, settings={"limit": "LESSthan"})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="LESSthan"):
        s.trigger_config(settings={"tlower": 1e-7})
    assert len(fake.writes()) == n
    # what the unit did (2026-12-10): accepted without error, read back unchanged. The fake models that (fixture); the gate never lets a write reach it,
    # so the stored value is still the found one
    assert float(fake._gen_value("TRIGGER", gtype.upper(), "TLOWER")) == pytest.approx(2e-9)


@pytest.mark.parametrize("gtype", ["RUNT", "QUALified", "SHOLd"])
def test_the_lower_limit_is_sent_under_greaterthan_in_the_same_call_as_the_limit(gtype):
    fake, s = mk()
    out = s.trigger_config(type=gtype, settings={"limit": "GREATerthan", "tlower": 5e-7})
    assert out["applied_detail"]["tlower"] is True and out["settings"]["tlower"] == pytest.approx(5e-7)
    assert [c.split(" ")[0] for c in fake.writes()].index(f":TRIGger:{gtype}:LIMit") < [c.split(" ")[0] for c in fake.writes()].index(f":TRIGger:{gtype}:TLOWer")


def test_interval_upper_limit_goes_before_the_lower_one():
    fake, s = mk()
    s.trigger_config(type="INTerval", settings={"limit": "INNer", "tlower": 1e-7, "tupper": 2e-3})
    w = [c.split(" ")[0] for c in fake.writes()]
    assert w.index(":TRIGger:INTerval:TUPPer") < w.index(":TRIGger:INTerval:TLOWer")


# ------------------------------------------------------------------------------------------------------- qualified partner sources
def test_the_edge_source_equal_to_the_qualifier_source_is_refused_before_sending():
    fake, s = mk()
    s.trigger_config(type="QUALified", settings={"esource": "C3", "qsource": "C1"})
    n = len(fake.writes())
    with pytest.raises(ScopeError, match="equals the partner source"):
        s.trigger_config(settings={"esource": "C1"})  # 2026-12-10: `ESource C1` with QSource C1 was ignored (read back C3)
    assert len(fake.writes()) == n


def test_the_qualifier_source_may_equal_the_edge_source_and_applies():
    fake, s = mk()
    s.trigger_config(type="QUALified", settings={"esource": "C3", "qsource": "C1"})
    out = s.trigger_config(settings={"qsource": "C3"})  # 2026-12-10: `QSource C3` over `ESource C3` read back C3
    assert out["settings"]["qsource"] == "C3" and out["settings"]["esource"] == "C3" and out["applied"] is True
    assert ":TRIGger:QUALified:QSource C3" in fake.writes()


def test_both_sources_in_one_call_ending_equal_are_still_refused():
    fake, s = mk()
    s.trigger_config(type="QUALified")
    n = len(fake.writes())
    with pytest.raises(ScopeError, match="cannot both be C3"):
        s.trigger_config(settings={"esource": "C3", "qsource": "C3"})
    assert len(fake.writes()) == n


def test_the_setup_hold_partner_rule_is_unchanged_both_ways():
    fake, s = mk()
    s.trigger_config(type="SHOLd", settings={"csource": "C1", "dsource": "C2"})
    n = len(fake.writes())
    for key in ("csource", "dsource"):
        other = "C2" if key == "csource" else "C1"
        with pytest.raises(ScopeError, match="equals the partner source"):
            s.trigger_config(settings={key: other})
    assert len(fake.writes()) == n


# ------------------------------------------------------------------------------------------------------- UART tx threshold and the storage step
def test_uart_tx_threshold_5_0_applies_and_5_9_is_reported_not_applied():
    fake, s = mk()
    s.trigger_config(type="UART", settings={"txthreshold": 5.6})
    ok = s.trigger_config(settings={"txthreshold": 5.0})
    assert ok["applied_detail"]["txthreshold"] is True and ok["settings"]["txthreshold"] == pytest.approx(5.0, abs=0.01)
    bad = s.trigger_config(settings={"txthreshold": 5.9})
    assert bad["applied_detail"]["txthreshold"] is False and bad["applied"] is False
    assert any("NOT applied" in n for n in bad["notes"]) and bad["settings"]["txthreshold"] == pytest.approx(5.0, abs=0.01)  # read back unchanged
    assert len(sent(fake, ":TRIGger:UART:TXTHreshold")) == 3 and fake.errors == []


def test_a_trigger_threshold_is_compared_exactly_not_with_the_decode_step_tolerance():
    # R43-7: the 1/60 V step was seen on DECODE thresholds only; every trigger threshold set on 2026-12-10 read back exactly (the fake keeps trigger thresholds exact)
    fake, s = mk()
    out = s.trigger_config(type="SPI", settings={"misothreshold": 0.41})
    assert out["applied_detail"]["misothreshold"] is True
    assert out["settings"]["misothreshold"] == pytest.approx(0.41, abs=1e-6)
    assert not any("1/60" in n or "not a failure" in n for n in out.get("notes", []))


def test_a_threshold_that_reads_back_more_than_one_step_away_is_not_called_a_step():
    fake, s = mk()
    s.trigger_config(type="UART", settings={"txthreshold": 5.6})
    out = s.trigger_config(settings={"txthreshold": 5.9})
    assert not any("about 1/60 V" in n for n in out["notes"])


# ------------------------------------------------------------------------------------------------------- enum-like text fields, rows left alone
@pytest.mark.parametrize("gtype,key,value", [("SPI", "cstype", "XCS"), ("UART", "baud", "115200"), ("UART", "stop", "1.5"), ("LIN", "baud", "9600"),
                                             ("CAN", "baud", "500kbps"), ("QUALified", "type", "EDGE_DLY,LOW")])
def test_a_text_value_that_was_not_set_on_the_unit_is_refused_with_nothing_sent(gtype, key, value):
    fake, s = mk()
    s.trigger_config(type=gtype)
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified on this firmware"):
        s.trigger_config(settings={key: value})
    assert len(fake.writes()) == n


def test_rows_the_sweep_did_not_apply_keep_their_earlier_status():
    assert setter_status("trigger.spi", "clksource") == "verified_same_value"  # not in the sweep list
    assert setter_status("trigger.video", "fcnt") == "unverified"
    assert setter_status("trigger.iis", "dsource") == "unverified"
    assert setter_status("trigger.pattern", "tupper") == "unverified"
    # the lower limits keep a verified row with the limit gate (GREATerthan evidence of 2026-12-09), no same-value caution left
    for g in ("runt", "shold", "qualified"):
        assert setter_status(f"trigger.{g}", "tlower") == "verified"

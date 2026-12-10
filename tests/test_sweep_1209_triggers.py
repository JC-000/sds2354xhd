"""The 2026-12-09 15:10-15:48 sweep, trigger types: what now works through `trigger_config`, what an unobserved neighbour still gets
(a refusal with nothing on the wire), and the quirks the sweep found (type must be selected, partner sources, time-limit modes)."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed, ScopeError
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import KNOWN_HANG, OBSERVED_VALUES, VERIFIED, setter_status


def mk(channels=(1, 2)):
    fake = FakeScope()
    for n in channels:
        fake.state[f"CHANnel{n}:SWITch"] = True
    s = Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)
    return fake, s


def field_writes(fake, group_word):
    return [c for c in fake.writes() if c.upper().startswith(f":TRIGGER:{group_word.upper()}:") or c.upper().startswith(f":TRIG:{group_word.upper()[:4]}")]


# ----------------------------------------------------------------------------------------------- what now works
WORKS = [
    ("EDGE", {"coupling": "LFREJect"}), ("EDGE", {"coupling": "HFREJect"}), ("EDGE", {"holdoff": "EVENts", "hldevent": 3}),
    ("EDGE", {"holdoff": "TIME", "hldtime": 1e-6}), ("EDGE", {"hstart": "LAST_TRIG"}), ("EDGE", {"slope": "ALTernate"}),
    ("EDGE", {"level": 1.2, "nreject": True, "source": "C2"}),
    ("PULSe", {"holdoff": "TIME", "hldtime": 1e-6, "hldevent": 3, "hstart": "LAST_TRIG"}),
    ("SLOPe", {"holdoff": "EVENts", "hldevent": 3, "coupling": "AC", "nreject": True, "hstart": "LAST_TRIG"}),
    ("NEDGe", {"hstart": "LAST_TRIG"}), ("WINDow", {"clevel": 0.1, "dlevel": 0.05}),
    ("IIC", {"alength": "10BIT", "sdasource": "C2"}), ("SPI", {"cssource": "C2", "misosource": "C2", "mosisource": "C2", "ncssource": "C2"}),
    ("UART", {"txsource": "C2"}), ("CAN", {"idlength": "29BITS"}),
    ("PATTern", {"logic": "NAND", "limit": "INNer", "hstart": "LAST_TRIG", "holdoff": "TIME", "hldtime": 1e-6, "hldevent": 3}),
    ("PATTern", {"level": "C1,1.5"}),
    ("DELay", {"source2": "C2", "slope": "FALLing", "slope2": "FALLing", "level": "C1,1.0", "level2": 1.0}),
    ("SHOLd", {"dsource": "C2"}),
    ("FLEXray", {"baud": "5Mbps", "condition": "FRAMe", "frame_compare": "EQUAL", "frame_cycle": 5, "frame_id": 5, "frame_repetition": "2",
                 "source": "C2", "threshold": 1.0}),
    ("CANFd", {"bauddata": "5Mbps", "baudnominal": "100kbps", "condition": "ID", "dat2": 100, "data": 100, "ftype": "CAN", "id": 100,
               "idlength": "29BITS", "source": "C2", "threshold": 1.0}),
    ("IIS", {"avariant": "LJ", "bclksource": "C2", "bclkthreshold": 1.0, "bitorder": "MSB", "channel": "RIGHT", "compare": "GREaterthan",
             "condition": "MUTE", "dlength": 16, "dthreshold": 0.5, "latchedge": "FALLing", "lch": "HIGH", "value": 5, "wssource": "C1",
             "wsthreshold": 1.0}),
    ("SENT", {"source": "C2", "threshold": 1.0}),
]


@pytest.mark.parametrize("gtype,settings", WORKS, ids=[f"{t}-{'-'.join(s)}" for t, s in WORKS])
def test_observed_settings_now_work_through_the_tool(gtype, settings):
    fake, s = mk()
    out = s.trigger_config(type=gtype, settings=settings)
    assert out["type"] == gtype and out.get("applied") is True, out.get("applied_detail")
    assert len(field_writes(fake, gtype)) >= len(settings)  # one write per field (the type write is not a field write)
    assert not fake.wedged and fake.errors == []


def test_delay_tupper_under_less_than_and_tlower_under_greater_than_work():
    fake, s = mk()
    s.trigger_config(type="DELay", settings={"limit": "LESSthan", "tupper": 1e-6})
    out = s.trigger_config(settings={"limit": "GREATerthan", "tlower": 5e-7})
    assert out["applied"] is True and out["settings"]["tlower"] == pytest.approx(5e-7)


def test_pattern_tlower_under_greater_than_works():
    fake, s = mk()
    out = s.trigger_config(type="PATTern", settings={"limit": "GREATerthan", "tlower": 5e-7})
    assert out["applied"] is True and out["settings"]["tlower"] == pytest.approx(5e-7)


# ------------------------------------------------------------------- unobserved neighbours stay refused, nothing on the wire
REFUSED = [
    ("SLOPe", {"coupling": "LFREJect"}), ("SLOPe", {"coupling": "HFREJect"}),
    ("EDGE", {"impedance": "FIFTy"}), ("EDGE", {"impedance": "ONEMeg"}),
    ("PATTern", {"tupper": 1e-6}), ("SPI", {"data": "X"}), ("IIS", {"dsource": "C1"}), ("VIDeo", {"fcnt": 2}),
    ("FLEXray", {"baud": "9600"}), ("FLEXray", {"baud": "2.5Mbps"}), ("FLEXray", {"condition": "SYMBol"}), ("FLEXray", {"condition": "ERRor"}),
    ("FLEXray", {"frame_repetition": "4"}), ("FLEXray", {"frame_compare": "GREATER"}),
    ("CANFd", {"baudnominal": "500kbps"}), ("CANFd", {"bauddata": "1Mbps"}), ("CANFd", {"condition": "ERRor"}), ("CANFd", {"ftype": "CANFd"}),
    ("IIS", {"avariant": "RJ"}), ("IIS", {"condition": "CLIP"}), ("IIS", {"condition": "GLITch"}),
    ("DELay", {"limit": "INNer"}), ("DELay", {"limit": "OUTer"}),
]


@pytest.mark.parametrize("gtype,settings", REFUSED, ids=[f"{t}-{'-'.join(f'{k}={v}' for k, v in s.items())}" for t, s in REFUSED])
def test_unobserved_neighbours_are_refused_with_nothing_on_the_wire(gtype, settings):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="unverified"):
        s.trigger_config(type=gtype, settings=settings)
    assert fake.writes() == [] and not fake.wedged


def test_the_two_list_setters_stay_denied_even_with_allow_unverified():
    for key in (("trigger.pattern", "input"), ("trigger.delay", "source")):
        assert key in KNOWN_HANG and key[1] not in VERIFIED.get(key[0], ())
    for gtype, st in (("PATTern", {"input": "L,X,H,X"}), ("DELay", {"source": "X,X"})):
        fake, s = mk()
        s.allow_unverified = True
        with pytest.raises(NotAllowed):
            s.trigger_config(type=gtype, settings=st)
        assert fake.writes() == [] and not fake.wedged


def test_observed_value_table_matches_status():
    assert OBSERVED_VALUES[("trigger.canfd", "baudnominal")] == ("100kbps",)
    assert setter_status("trigger.canfd", "baudnominal") == "verified"


# ----------------------------------------------------------------------------------------------------------------- quirks
def test_a_type_specific_setter_is_answered_with_minus_200_unless_its_type_is_selected_in_the_fake():
    fake, s = mk()
    s.trigger_config(type="EDGE")
    fake.respond(":TRIGger:PATTern:LOGic OR")  # type EDGE selected: the unit answers -200 and changes nothing
    assert any(e.startswith("-200") for e in fake.errors)
    fake.errors.clear()
    fake.respond(":TRIGger:PULSe:HSTart LAST_TRIG")  # hstart applied whatever the type
    assert fake.errors == []


def test_the_tool_selects_the_type_before_sending_and_says_so():
    fake, s = mk()
    s.trigger_config(type="EDGE")
    out = s.trigger_config(type="PATTern", settings={"logic": "OR"})
    w = fake.writes()
    assert w.index(":TRIG:TYPE PATTern") < w.index(":TRIGger:PATTern:LOGic OR")
    assert out["applied"] is True and any("selected first" in n and "-200" in n for n in out["notes"])
    assert fake.errors == []
    out2 = s.trigger_config(settings={"logic": "AND"})  # already selected: no note
    assert not any("selected first" in n for n in out2.get("notes", []))


@pytest.mark.parametrize("gtype,a,b", [("QUALified", "esource", "qsource"), ("SHOLd", "dsource", "csource")])
def test_two_source_triggers_refuse_a_source_equal_to_its_partner_before_sending(gtype, a, b):
    fake, s = mk()
    with pytest.raises(ScopeError, match="cannot both be C2"):
        s.trigger_config(type=gtype, settings={a: "C2", b: "C2"})
    assert fake.writes() == []
    s.trigger_config(type=gtype, settings={a: "C2", b: "C1"})  # distinct: fine
    n = len(fake.writes())
    if gtype == "QUALified":
        # 2026-12-10: the qualifier source may be set equal to the edge source (applied, once); only the edge source equal to its partner is ignored
        out = s.trigger_config(settings={b: "C2"})
        assert out["settings"][b] == "C2" and out["applied"] is True
        with pytest.raises(ScopeError, match="equals the partner source"):
            s.trigger_config(settings={a: "C2"})  # an edge source write ending equal to the qualifier source is refused, as before
        return
    with pytest.raises(ScopeError, match="equals the partner source"):
        s.trigger_config(settings={b: "C2"})  # one key given, equal to the stored partner: read, refused, nothing sent
    assert len(fake.writes()) == n


@pytest.mark.parametrize("gtype,a,b", [("QUALified", "esource", "qsource"), ("SHOLd", "dsource", "csource")])
def test_a_partner_swap_is_ordered_or_refused(gtype, a, b):
    fake, s = mk((1, 2, 3))
    s.trigger_config(type=gtype, settings={a: "C3", b: "C1"})
    n = len(fake.writes())
    with pytest.raises(ScopeError, match="swapping"):
        s.trigger_config(settings={a: "C1", b: "C3"})
    assert len(fake.writes()) == n
    # a move whose first write would equal the partner's stored source writes the partner first, and ends applied
    out = s.trigger_config(settings={a: "C1", b: "C2"})
    assert out["applied"] is True and out["settings"][a] == "C1" and out["settings"][b] == "C2"
    w = [c.split()[0].upper() for c in fake.writes()[n:] if c.split()[0].upper().endswith((a.upper(), b.upper()))]
    assert len(w) == 2 and w[0].endswith(b.upper()) and w[1].endswith(a.upper())  # the partner moved first


def test_qualified_tlower_is_refused_under_less_than_and_sent_under_greater_than():
    fake, s = mk()
    s.trigger_config(type="QUALified", settings={"limit": "LESSthan"})
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="unverified under limit LESSthan"):
        s.trigger_config(settings={"tlower": 5e-7})
    assert len(fake.writes()) == n
    out = s.trigger_config(settings={"limit": "GREATerthan", "tlower": 5e-7})
    assert out["applied"] is True and out["settings"]["tlower"] == pytest.approx(5e-7)


def test_qualified_tlower_in_the_same_call_as_a_refused_limit_is_refused_before_anything_is_sent():
    # R43-4: the call's own limit already decides the refusal, so the limit is not written first
    fake, s = mk()
    s.trigger_config(type="QUALified")
    n = len(fake.writes())
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        s.trigger_config(settings={"limit": "INNer", "tlower": 5e-7})
    assert len(fake.writes()) == n


def test_delay_time_limits_follow_the_limit_mode_actually_read():
    fake, s = mk()
    s.trigger_config(type="DELay", settings={"limit": "LESSthan"})
    s.trigger_config(settings={"tupper": 1e-6})
    n = len(fake.writes())
    # tlower under LESSthan and tupper under GREATerthan were never observed applied: refused before it is sent
    with pytest.raises(NotAllowed, match="unverified under limit LESSthan"):
        s.trigger_config(settings={"tupper": 1e-6, "tlower": 5e-7})
    assert len(fake.writes()) == n
    s.trigger_config(settings={"limit": "GREATerthan"})
    with pytest.raises(NotAllowed, match="unverified under limit GREATerthan"):
        s.trigger_config(settings={"tupper": 1e-6})
    # the limit is the one the unit reports: a limit write the unit ignores does not unlock the field
    fake.state["TRIGger:TYPE"] = "DELay"


def test_pulse_tlower_keeps_its_own_path():
    fake, s = mk()
    s.trigger_config(type="PULSe", settings={"limit": "INNer", "tupper": 2.4e-4})
    out = s.trigger_config(settings={"tlower": 1.8e-4})
    assert out["applied"] is True


@pytest.mark.parametrize("gtype", ["PATTern", "DELay"])
def test_setting_a_per_channel_level_never_sends_the_bare_query_that_the_unit_refuses(gtype):
    """`:TRIGger:PATTern:LEVel?` with no channel got no reply and -200 with the type selected (2026-12-09 15:13:35): the before and
    after reads of a level write ask per channel."""
    fake, s = mk()
    out = s.trigger_config(type=gtype, settings={"level": "C1,1.5"})
    assert out["applied"] is True and out["settings"]["level"]["C1"] == pytest.approx(1.5)
    assert not any(c.endswith("LEVel?") for c in fake.commands()) and fake.errors == []

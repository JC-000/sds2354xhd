"""Round 44 fixes: R44-1 (status.py ran a block twice; guard against any repeat), R44-2 (FlexRay frame_compare spelling), R44-4 (interval tupper below tlower),
R44-5 (the search lower limit goes against the upper limit read back), R44-6/7 (wording)."""

from pathlib import Path

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd import status
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope

ROOT = Path(__file__).parent.parent


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


# ---------------------------------------------------------------------------------------------------------------- R44-1
def test_r44_1_no_block_of_status_py_is_defined_twice():
    lines = [ln.strip() for ln in (ROOT / "src" / "siglent_sds2354xhd" / "status.py").read_text().splitlines()]
    window, seen = 6, {}
    for i in range(len(lines) - window):
        chunk = lines[i:i + window]
        if all(len(ln) > 30 for ln in chunk):
            key = tuple(chunk)
            assert key not in seen, f"status.py lines {seen[key] + 1} and {i + 1} start the same {window}-line block"
            seen[key] = i


def test_r44_1_no_note_or_status_text_carries_the_same_clause_twice():
    texts = [("NOTES", k, v) for k, v in status.NOTES.items()] + [("CMDS", k, v[1]) for k, v in status.CMDS.items()]
    for kind, key, text in texts:
        clauses = [c.strip() for c in text.split("; ") if len(c.strip()) > 60]
        assert len(clauses) == len(set(clauses)), (kind, key)
        assert text.count("; BUS 2 (") <= 1, (kind, key)


def test_r44_1_the_search_copy_note_is_the_fixed_one():
    note = status.NOTES[("search", "copy")]
    assert "twice" in note and "source, slope and level" in note and "reads the search EDGE level before and after" not in note
    assert "observed twice" in status.CMDS["search.copy.other_state"][1] and "observed once" not in status.CMDS["search.copy.other_state"][1]
    assert "by extension" in note  # R44-7: C1 was the observed channel


def test_r44_1_the_generated_status_doc_has_no_doubled_bus_2_clause():
    doc = (ROOT / "docs" / "surface-status.md").read_text()
    assert "; BUS 2 (" in doc and "BUS 2 (one unit, 2026-12-10" in doc
    assert not any(line.count("; BUS 2 (") > 1 for line in doc.splitlines())


# ---------------------------------------------------------------------------------------------------------------- R44-2
@pytest.mark.parametrize("typed", ["equal", "EQUAL", "EQUal", " equal "])
def test_r44_2_flexray_frame_compare_goes_out_as_the_text_that_was_sent(typed):
    fake, s = mk()
    s.trigger_config(type="FLEXray", settings={"frame_compare": typed})
    assert fake.writes()[-1] == ":TRIGger:FLEXray:FRAMe:COMPare EQUAL"


def test_r44_2_any_still_goes_out_as_any():
    fake, s = mk()
    s.trigger_config(type="FLEXray", settings={"frame_compare": "any"})
    assert fake.writes()[-1] == ":TRIGger:FLEXray:FRAMe:COMPare ANY"


# ---------------------------------------------------------------------------------------------------------------- R44-4
@pytest.mark.parametrize("up,low", [(1e-7, 1e-3), (1e-3, 1e-3)])
def test_r44_4_interval_tupper_not_above_tlower_sends_nothing(up, low):
    fake, s = mk()
    with pytest.raises(NotAllowed, match="not above tlower"):
        s.trigger_config(type="INTerval", settings={"limit": "INNer", "tupper": up, "tlower": low})
    assert fake.writes() == []


def test_r44_4_interval_tupper_above_tlower_still_goes_out_upper_first():
    fake, s = mk()
    out = s.trigger_config(type="INTerval", settings={"limit": "INNer", "tupper": 2e-3, "tlower": 1e-7})
    w = [c.split(" ")[0] for c in fake.writes()]
    assert w.index(":TRIGger:INTerval:TUPPer") < w.index(":TRIGger:INTerval:TLOWer") and out["applied"] is True


# ---------------------------------------------------------------------------------------------------------------- R44-5
def test_r44_5_the_lower_limit_is_not_sent_when_the_unit_reports_an_upper_limit_not_above_it(monkeypatch):
    fake, s = mk()
    s.area_config("search", settings={"mode": "SLOPe"}, enabled=True)
    real = s._gread
    state = {"n": 0}

    def clamped(gname, n=None, only=None, skip=None):
        out = real(gname, n, only=only, skip=skip)
        if only == {"tupper"} and gname == "search.slope":
            state["n"] += 1
            if state["n"] >= 3:  # the read after the two of _gapply: the unit clamped the upper limit below the requested lower one
                out = {"tupper": 5e-8}
        return out

    monkeypatch.setattr(s, "_gread", clamped)
    out = s.area_config("search", {"mode_settings": {"limit": "INNer", "tupper": 2e-3, "tlower": 1e-7}})
    assert not any("SLOPe:TLOWer" in c and not c.endswith("?") for c in fake.commands())
    assert out["applied_detail"]["search.slope.tlower"] is None and any("tlower was NOT sent" in n for n in out["notes"])


def test_r44_5_the_normal_two_step_still_sends_the_lower_limit():
    fake, s = mk()
    s.area_config("search", settings={"mode": "SLOPe"}, enabled=True)
    out = s.area_config("search", {"mode_settings": {"limit": "OUTer", "tupper": 2e-3, "tlower": 1e-7}})
    assert any("SLOPe:TLOWer" in c and not c.endswith("?") for c in fake.commands()) and out["applied_detail"]["search.slope.tlower"] is True


# ---------------------------------------------------------------------------------------------------------------- R44-6, 7
def test_r44_6_wording_follows_the_fixes():
    notes = (ROOT / "docs" / "protocol-notes.md").read_text()
    assert "read back C3, once)" not in notes and "compares a threshold read-back with a tolerance of one step" not in notes
    assert "0.5, 0.71, 0.433, 0.3 or 0.11 V" in status._DEC_BUS2_THR
    assert "was sent once" not in (ROOT / "src" / "siglent_sds2354xhd" / "surface.py").read_text()

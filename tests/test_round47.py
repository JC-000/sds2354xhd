"""Round 47 findings (review-round47): text-only fixes and one parse-scope fix (R47-6). R47-8 (a pair closer than the read-back resolution) is deferred."""

import pytest

from fake_scope import FakeScope
from siglent_sds2354xhd.errors import NotAllowed
from siglent_sds2354xhd.scope import Scope
from siglent_sds2354xhd.status import CMDS


def mk():
    fake = FakeScope()
    for n in (1, 2, 3, 4):
        fake.state[f"CHANnel{n}:SWITch"] = True
    return fake, Scope(fake, sleep=lambda x: None, liveness_timeout=0.01)


def search_inner(mode):
    fake, s = mk()
    s.area_config("search", settings={"mode": mode}, enabled=True)
    for c in (f":SEARch:{mode}:LIMit INNer", f":SEARch:{mode}:TUPPer 1.10E-03", f":SEARch:{mode}:TLOWer 9.00E-04"):
        s.write(c)
    return fake, s


@pytest.mark.parametrize("mode", ["SLOPe", "PULSe", "RUNT"])
def test_r47_1_the_other_search_modes_keep_the_base_advice_and_do_not_say_give_both_together(mode):
    fake, s = search_inner(mode)
    w0 = len(fake.writes())
    with pytest.raises(NotAllowed) as ei:
        s.area_config("search", {"mode_settings": {"tupper": 2e-5}})
    msg = str(ei.value)
    assert "a lone tlower and a down pair are refused for search (never observed): set limit GREATerthan with tlower" in msg
    assert "give tlower and tupper together" not in msg and fake.writes()[w0:] == []


def test_r47_1_interval_says_give_both_together_and_names_the_lower_first_down_move():
    fake, s = search_inner("INTerval")
    with pytest.raises(NotAllowed, match="give tlower and tupper together") as ei:
        s.area_config("search", {"mode_settings": {"tupper": 2e-5}})
    assert "writes the lower limit first for a down move" in str(ei.value)


def test_r47_2_r47_3_the_clamp_is_stated_as_observed_and_no_never_sent_claim_remains():
    fake, s = search_inner("INTerval")
    with pytest.raises(NotAllowed) as ei:
        s.area_config("search", {"mode_settings": {"tupper": 2e-5}})
    assert "9.01E-04" in str(ei.value) and "lower + 1e-6" not in str(ei.value)
    from siglent_sds2354xhd.status import NOTES
    note = NOTES[("search.interval", "tupper")]
    assert "within 1E-6" not in note and "at or below the stored tlower" not in note and "CLAMPED" not in note
    assert "BELOW the stored tlower" in note and "1E-9 above the stored tlower 2.00E-09" in note and "steps 1-2, 17-18, 34-35 and 37-38" in note
    assert "within 1E-6" not in open(__import__("pathlib").Path(__file__).parent.parent / "docs" / "protocol-notes.md").read()


def test_r47_4_the_search_description_says_a_single_tupper_is_refused_in_every_mode():
    import siglent_sds2354xhd.mcp_server as srv
    import asyncio
    tools = asyncio.run(srv.mcp.list_tools())
    text = next(t.description for t in tools if t.name == "sds_search")
    assert "a single `tupper` that is not above the stored `tlower`" in text and "in every search mode" in text and "tlower + 1E-6" not in text


@pytest.mark.parametrize("n", [1, 2])
def test_r47_5_the_lone_tlower_refusal_for_interval_says_what_applied(n):
    fake, s = search_inner("INTerval")
    with pytest.raises(NotAllowed, match="a lone lower limit below the stored upper one applied") as ei:
        s.area_config("search", {"mode_settings": {"tlower": 1e-5}})
    assert fake.writes()[-1].startswith(":SEARch:INTerval:TLOWer 9.0")  # nothing of this call was written
    fake2, s2 = search_inner("SLOPe")
    with pytest.raises(NotAllowed) as e2:
        s2.area_config("search", {"mode_settings": {"tlower": 1e-5}})
    assert "applied on 2026-12-10 13:03" not in str(e2.value)


def test_r47_6_bus_1_uart_hex_with_allow_unverified_stays_raw_and_gets_no_bus_2_note():
    fake, s = mk()
    s.allow_unverified = True
    fake.state["DECode"] = True
    fake.generic[(("DECODE", ""), ("BUS", "1"))] = "ON"
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("PROTOCOL", ""))] = "UART"
    fake.generic[(("DECODE", ""), ("BUS", "1"), ("FORMAT", ""))] = "HEX"
    fake.trigger_status = "Stop"
    fake.decode_results["UART"] = "uart,rx,rx_err;\n0x41,;\nuart,tx,tx_err;\n0x41,;"
    out = s.decode_result(1)
    assert "uart" not in out and out["result"].startswith("uart,rx,rx_err;")
    assert not any("UART in HEX" in n for n in out.get("notes", []))


def test_r47_7_the_running_row_no_longer_says_the_tool_observed_it():
    why = CMDS["query.decode_result.running"][1]
    assert "by probe, not by the tool" in why and "Observed once" not in why

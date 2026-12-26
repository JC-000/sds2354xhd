"""The wider instrument surface as typed driver methods (mixed into `Scope`): trigger types, serial
decode, and the other subsystems that follow. Settings come from the guide-derived field tables in
`specs.py`; the engine is `groups.py`.

Rule of this firmware (docs/safety.md): ONE command hangs the whole instrument, `:CURSor:MITem?` (never sent, on any path,
in `Scope.query`). Value, result or mode-specific queries for a feature that is off, or in another mode, do not hang it: on
2026-12-09 (15:08) they answered a stale or empty value (statistics, search, history frame, mask counts, decode result, edge
fields under another trigger type, DVM and counter), or got no reply and an execution error (-200) with the unit alive
(history time, cursor values with cursors off). So every method here reads the on/off or mode selector first and only then asks
for anything that depends on it: the answer to an off feature is a stale or meaningless value, and the tool reports the feature
as off instead.
"""

from __future__ import annotations

import re
from typing import Any

from .decode_results import (CANFD_GARBAGE_NOTE, HEADER_ONLY_NOTES, PARSERS, PARTIAL_ROW_NOTES, header_only_shape, PROTOCOL_NOTES, UART_HEX_NOTE, can_wrong_signal_shape,  # noqa: F401
                             canfd_brs_garbage_shape, cut_warnings, parse_uart_hex_result, parse_uart_result, partial_row_shape)  # (parse_uart_result is re-exported)
from .errors import NotAllowed, ScopeError
from .groups import PER_SOURCE_LEVEL_GROUPS, GroupMixin, coerce_bool, group, source_name
from .scpi import canon_reply, choose, onoff, parse_int
from .status import (DECODE_RESULT_FORMATS, DECODE_RESULT_FORMATS_BUS2, DECODE_RESULT_LAN, DECODE_RESULT_LAN_TIMEOUT_S, HOLD_MODES, HOLDOFF_OBSERVED, MATH_SET_OPERATIONS, PARTNER_ONE_WAY, PARTNER_SOURCES,
                     TIME_LIMIT_OBSERVED)
from .transport import usb_hint

TRIGGER_TYPES = ("EDGE", "PULSe", "SLOPe", "INTerval", "PATTern", "RUNT", "WINDow", "DROPout", "VIDeo",
                 "QUALified", "NEDGe", "DELay", "SHOLd", "IIC", "SPI", "UART", "LIN", "CAN", "FLEXray",
                 "CANFd", "IIS", "SENT")
MATH_GENERIC_FIELDS = frozenset({"invert", "label", "label_text", "position", "scale", "source2"})
MATH_INVERT_OPS = ("ADD", "SUBTract", "MULTiply", "DIVision")  # the operations under which INVert? answers (the rest: -200, no reply)
# the operation-specific field group each operation reads (every one was read under its operation with the function ON on F1, 2026-12-09 and 2026-12-10; on F2-F4 only FFT and FILTer)
MATH_OP_PREFIX = {"FFT": "fft_", "FILTer": "filter_", "AVERage": "average_", "INTegrate": "integrate_", "DIFF": "diff_", "ERES": "eres_",
                  "INTErpolate": "interpolate_", "MAXHold": "maxhold_", "MINHold": "minhold_"}
MATH_F2_4_READ_OPS = ("FFT", "FILTer")  # the operations whose fields were read on F2-F4 (2026-12-10: the FFT fields and the filter fields)
MATH_F2_4_FFT_UNREAD = frozenset({"fft_hscale", "fft_load"})  # read on F1 only
MATH_ADD_ONLY_FIELDS = frozenset({"invert", "position", "scale", "source2", "label"})  # set under operation ADD only (2026-12-10)


def _math_canon(op: str) -> str:
    """Canonical spelling of a math operation (the reply or the request), or the text itself if unknown."""
    return canon_reply(op, tuple(group("function").field("operation").options))


PULSE_LIMITS = ("LESSthan", "GREATerthan", "INNer", "OUTer")
_TRIGGER_GATES = (("limit", TIME_LIMIT_OBSERVED, "limit"), ("holdoff", HOLDOFF_OBSERVED, "hold-off mode"))  # (gate key, {(group, key): modes observed applied}, label)
DECODE_PROTOCOLS = ("IIC", "SPI", "UART", "CAN", "LIN", "FLEXray", "CANFd", "IIS", "M1553", "SENT", "MANChester")
DECODE_FORMATS = ("BINary", "DECimal", "HEX", "ASCii")


def _bus(bus: int) -> int:
    if isinstance(bus, bool) or not isinstance(bus, int) or bus not in (1, 2):
        raise ValueError(f"decode bus must be 1 or 2, not {bus!r}")
    return bus


_LAN_DECODE_REFUSED = ("refused over the LAN, the decode result query and its sentinel were not sent ({sent}): over a socket the end of the result is "
                       "found with a sentinel `*IDN?` behind it, which was observed (2026-12-11, one unit) for bus 1 with UART, IIC, SPI, CAN, LIN, Manchester, "
                       "SENT, I2S, CAN FD and FlexRay and for bus 2 with UART, IIC, SPI and CAN only, and {what} is not covered. Read it over USB (docs/protocol-notes.md, \"LAN socket\")")
_LAN_NOTHING_SENT = "nothing at all was sent for this call"
_LAN_READS_SENT = ("the state reads before the result (:DEC?, :DEC:BUS<n>?, :DEC:BUS<n>:PROT?, the source channel reads, :FORM?, the UART parity and CAN "
                   "signal reads and :TRIG:STAT?, up to the refusal) may have gone out")


def top_applied(applied: dict) -> bool | None:
    """The one flag for a call: False when any setting was not applied as asked, None when none was False but any could not be told (no read-back, or a
    read-back that cannot tell a write from no write: it is never reported as applied), True when every one was."""
    if any(v is False for v in applied.values()):
        return False
    return None if any(v is None for v in applied.values()) else True


def merge_applied(out: dict, applied: dict, notes: list[str]) -> None:
    """Put the per-setting `applied` flags (and the notes that explain a False) into a tool result."""
    if applied:
        out["applied_detail"] = applied
        out["applied"] = top_applied(applied)
    if notes:
        out.setdefault("notes", []).extend(notes)


class SurfaceMixin(GroupMixin):
    def _gapply_sources_first(self, gname: str, plan: list, values: dict[str, Any], n: int | None = None) -> tuple[dict[str, Any], list[str]]:
        """`_gapply`, but when the call changes a source AND a level, the source is written and read back first and the level goes out only if the
        source reads as asked: a level belongs to the selected source (observed 2026-12-10, live check: a level written before the source change stayed on the old source)."""
        src_plan = [p for p in plan if p[0].kind == "s"]
        lvl_plan = [p for p in plan if p[0].key.endswith("level")]
        if gname not in PER_SOURCE_LEVEL_GROUPS or not (src_plan and lvl_plan):
            # only the interval, runt and dropout triggers were seen to keep their levels per source: every other group is written in one batch, in spec order
            return self._gapply(gname, plan, values, n) if plan else ({}, [])
        applied, notes = self._gapply(gname, src_plan, values, n)
        rest = [p for p in plan if p not in src_plan]
        if all(applied.get(p[0].key) is True for p in src_plan):
            a2, n2 = self._gapply(gname, rest, values, n)
            return {**applied, **a2}, notes + n2
        other = [p for p in rest if p not in lvl_plan]
        a2, n2 = self._gapply(gname, other, values, n) if other else ({}, [])
        applied.update(a2)
        for p in lvl_plan:
            applied[p[0].key] = None
        return applied, notes + n2 + [f"{', '.join(p[0].key for p in lvl_plan)} NOT sent: the source did not read back as asked, and a level belongs to the selected source "
                                      "(the level would have been written to the old one)"]

    def _pair_order(self, gname: str, vals: dict[str, Any], limit: str | None, written: str = "") -> None:
        """A single upper or lower time limit under a limit mode that uses both (INNer, OUTer) is judged against the partner limit STORED in the unit (read here, before the
        write): the upper limit must stay above the lower one. Observed 2026-12-10 (live check, interval INNer): `TUPPer 5E-5` with the stored tlower 1E-4 was clamped
        and read back 1.01E-4. With both limits in the call the call's own values are compared by the callers."""
        if limit not in ("INNer", "OUTer") or ("tupper" in vals) == ("tlower" in vals):
            return
        key, other = ("tupper", "tlower") if "tupper" in vals else ("tlower", "tupper")
        stored = self._gread(gname, only={other}).get(other)
        self._pair_seen = {other: stored}  # what this judgement rested on (trigger_config reads it again after a type write)
        want = float(vals[key])
        tail = f" Already written by this call: {written}." if written else ""
        if not isinstance(stored, float):
            raise NotAllowed(f"{gname} {key}: the stored {other} could not be read, so the order of the two limits cannot be judged. Nothing of the time fields was sent." + tail)
        if (key == "tupper" and want <= stored) or (key == "tlower" and want >= stored):
            way = (f"Set {other} first (or give both in one call)" if not gname.startswith("search.") else
                   ("Under INNer or OUTer a lone tlower and a single tupper that is not above the stored tlower are refused for search: give tlower and tupper together (search INTerval writes the lower limit first for a down move)"
                    if gname in SEARCH_PAIR_GROUPS else
                    "Under INNer or OUTer a lone tlower and a down pair are refused for search (never observed): set limit GREATerthan with tlower, then limit INNer or OUTer with tupper"))
            raise NotAllowed(f"{gname} {key} {want:g} would not keep the upper limit above the lower one: the unit stores {other} {stored:g}, and the unit clamped an upper limit "
                             + ("written below the stored lower limit (search INTerval, 2026-12-10: 2.00E-05 written over 9.00E-04 read back 9.01E-04)" if gname in SEARCH_PAIR_GROUPS else
                                "below the stored lower limit (interval trigger, 2026-12-10; the same is assumed for the search modes, by extension)")
                             + f". {way}. "
                             "Nothing of the time fields was sent." + tail)

    def _pair_write_order(self, gname: str, vals: dict[str, Any], search: bool = False, written: str = "") -> str:
        """Both limits in one call under INNer or OUTer: read BOTH stored limits (before any write of the call) and return the key to write first. `tupper` first when the new upper
        limit is above the stored lower limit (every up move: no state in between has the upper limit at or below the lower one); otherwise `tlower` first, when the new lower
        limit is below the stored upper limit (the down move that applied on 2026-12-09 15:22:52: `TLOW 2E-4` then `TUPP 4E-4` with 9E-4 and 1.1E-3 stored). The stored values are
        the ones the unit REPORTS (under INNer it reports a tupper below the stored tlower clamped above it, so the reported pair is normally in order). When the reported pair is itself
        out of order (tlower 2E-3 over tupper 4E-4, as under LESSthan at 15:23:24; there `TUPP 1.1E-3` then `TLOW 9E-4` was sent and applied) `tupper` goes first, the order on record. Search
        modes: for search INTerval (2026-12-10, `SEARCH_PAIR_GROUPS`) the lower limit first was observed applied under INNer and OUTer, so a down move returns `tlower`; for the
        other search modes only `tupper` first was ever observed, so a call that would need the lower limit first is refused with nothing written."""
        new_u, new_l = float(vals["tupper"]), float(vals["tlower"])
        stored = self._gread(gname, only={"tlower", "tupper"})
        self._pair_seen = dict(stored)
        old_l, old_u = stored.get("tlower"), stored.get("tupper")
        tail = f" Already written by this call: {written}." if written else ""
        if not (isinstance(old_l, float) and isinstance(old_u, float)):
            raise NotAllowed(f"{gname}: the stored time limits could not be read, so the order in which to write the two limits cannot be judged. Nothing of the time fields was sent." + tail)
        if new_u > old_l:
            return "tupper"
        if not search:
            return "tlower" if new_l < old_u and old_u > old_l else "tupper"
        if gname in SEARCH_PAIR_GROUPS:
            # search INTerval under INNer and OUTer (2026-12-10 13:03, live-probe-results-1210b steps 1-2, 12 and 17-18): with the stored pair in order, the lower limit written first
            # (below the stored upper limit) applies, and the upper limit written after it (above the new lower limit) applies. The new upper limit is not above the stored lower
            # one here, and the new lower limit is below the new upper one (judged before), so the lower limit is below the stored upper limit when the stored pair is in order.
            if new_l < old_u and old_u > old_l:
                return "tlower"
            raise NotAllowed(f"{gname}: the stored time limits read tlower {old_l:g} and tupper {old_u:g}, not an ordered pair, and the new upper limit {new_u:g} is not above the "
                             "stored lower one: the order in which to write the two limits cannot be judged from what was observed (an ordered stored pair only). "
                             "Nothing of the time fields was sent." + tail)
        raise NotAllowed(f"{gname} tupper {new_u:g} is not above the stored tlower {old_l:g}: the upper limit would pass below the lower limit, which the unit clamps, and writing "
                         "the lower limit first was never observed for the search modes. Get there in steps that were observed: set limit GREATerthan with tlower first, then set "
                         "limit INNer or OUTer together with tupper (a single tupper is judged against the stored tlower). Nothing of the time fields was sent." + tail)

    @staticmethod
    def _gate_refusal(gname: str, key: str, gate_key: str, label: str, state: str, ok: tuple[str, ...], sent: list[str]) -> str:
        """The text of a refusal of a gated field (a time limit under the wrong limit mode, a hold-off value under the wrong hold-off mode); `sent` lists every write this call
        made before the refusal, in order (empty: nothing was sent)."""
        cmd_id = "trigger.time_limit.other_limit" if gate_key == "limit" else "trigger.holdoff.other_mode"
        tail = (f"Written by this call, in order: {', '.join(sent)}. Nothing else of this call was sent." if sent else "Nothing was sent.")
        return (f"{gname} {key}: unverified under {label} {state or '(unreadable)'} on this firmware ({cmd_id}): it was seen applied only under {', '.join(ok)}"
                + (" (the unit accepts it without error and ignores it under some other limits)" if gate_key == "limit" else "")
                + f". Set the {label} first. {tail}")

    # ------------------------------------------------------------ triggers
    def trigger_config(self, type: str | None = None, settings: dict[str, Any] | None = None,
                       frequency: bool = False) -> dict:
        """Read or change a trigger type's settings. With no `type` the current type is used; a different
        `type` is selected first. Only the fields of the type in force after the change are read
        (queries of the other types answered in the probe, but a mode-specific read is gated on the mode).
        `frequency` adds `:TRIG:FREQ?` when the trigger source is a channel that is on."""
        cur = canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES)
        if cur not in TRIGGER_TYPES:
            raise ScopeError(f"the trigger type is {cur!r}, which this driver has no settings for")
        want = cur if type is None else choose(type, TRIGGER_TYPES, "trigger type")
        gname = f"trigger.{want.lower()}"
        plan = self._plan(gname, settings)  # validates everything (sources on, enums) before sending
        data_plan = [p for p in plan if p[0].key == "data"] if gname == "trigger.spi" else []
        spi_dlen = group("trigger.spi").header(group("trigger.spi").field("dlength")) + "?"  # `:TRIGger:SPI:DLENgth?`, the spelling that was sent
        if data_plan:
            # The SPI data trigger was observed with the SPI type selected and DLENgth 8 only. Everything is judged BEFORE any write of this call: a dlength of the
            # call, the unit's own DLENgth when the type is already SPI (read here), and the type selected by this call (its stored DLENgth was never read under
            # another type, so the call must set dlength 8 itself). The unit's state is read again right before the data is sent.
            plan = [p for p in plan if p[0].key != "data"]
            dl_req = None
            if settings and "dlength" in settings:
                try:
                    dl_req = int(float(settings["dlength"]))
                except (TypeError, ValueError):
                    dl_req = None
                if dl_req != 8:
                    self._require_verified("trigger.spi.data.other_state")
            if dl_req != 8:
                if want != cur:
                    try:
                        self._require_verified("trigger.spi.data.other_state")
                    except NotAllowed as ex:
                        raise NotAllowed(f"{ex} The call would select the SPI type without setting dlength 8, and the stored DLENgth was never read under another type: "
                                         "select the type first (a call with `type` only), or give dlength 8 in this call. Nothing was sent.") from None
                else:
                    dl_pre = parse_int(self.query(spi_dlen))
                    if dl_pre != 8:
                        try:
                            self._require_verified("trigger.spi.data.other_state")
                        except NotAllowed as ex:
                            raise NotAllowed(f"{ex} The unit reads DLENgth {dl_pre} before any write of this call. Nothing was sent.") from None
        if gname == "trigger.pulse" and settings and "tlower" in settings:
            # the lower limit was applied under limit INNer and GREATerthan, and under OUTer when the upper limit was set first
            # (15:22:06; at 13:57:04 it was accepted but NOT applied when it had not been), and never sent under LESSthan: judged on
            # the limit this call will leave in force, before anything is sent
            if "limit" in settings:
                lim = choose(settings["limit"], PULSE_LIMITS, "limit")
            elif want == cur:
                lim = canon_reply(self.query(":TRIG:PULS:LIM?"), PULSE_LIMITS)
            else:
                lim = ""  # the type is selected in this call: its limit cannot be read before sending anything
            if lim not in ("INNer", "GREATerthan", "OUTer"):
                self._require_verified("trigger.pulse.tlower.other_limit")
            # `tupper` goes before `tlower` in one call (the spec order is the other way round)
            plan.sort(key=lambda p: p[0].key == "tlower")
        partner = PARTNER_SOURCES.get(gname)
        if partner is not None and not (settings and set(partner) & set(settings)):
            partner = None
        if partner is not None and all(k in settings for k in partner) \
                and source_name(settings[partner[0]]) == source_name(settings[partner[1]]):
            raise ScopeError(f"{gname}: {partner[0]} and {partner[1]} cannot both be {source_name(settings[partner[0]])}: the unit accepts "
                             "that without error and ignores it (observed 2026-12-09). Nothing was sent")
        # Everything that can refuse the call is judged HERE, before the first write of the call (the type write included), on what the call asks and on what the unit stores
        # (the stored fields of a trigger type that is not selected read back at what they held, 2026-12-09 part 2). A time limit applies only under some limit modes, and a
        # hold-off event count or time was seen applied only after the hold-off mode was set to the matching mode: a limit or hold-off mode of the call is judged as asked, otherwise
        # the stored one is read now. The mode read again after this call's own write of it is judged below.
        pre_state: dict[str, str] = {}
        for gate_key, observed, label in _TRIGGER_GATES:
            g_keys = [k for k in (settings or {}) if (gname, k) in observed]
            if not g_keys:
                continue
            cmd_id = "trigger.time_limit.other_limit" if gate_key == "limit" else "trigger.holdoff.other_mode"
            if gate_key in settings:
                gate_want = choose(settings[gate_key], group(gname).field(gate_key).options, label)
                for k in g_keys:
                    if gate_want.upper() not in {o.upper() for o in observed[(gname, k)]}:
                        raise NotAllowed(f"{gname} {k}: unverified under {label} {gate_want} on this firmware ({cmd_id}): it was seen applied only under "
                                         f"{', '.join(observed[(gname, k)])}, and this call sets the {label} to {gate_want} itself. Nothing was sent.")
            else:
                lg0 = group(gname)
                pre_state[gate_key] = canon_reply(self.query(lg0.header(lg0.field(gate_key)) + "?"), PULSE_LIMITS if gate_key == "limit" else HOLD_MODES)
                for k in g_keys:
                    if pre_state[gate_key] not in observed[(gname, k)]:
                        raise NotAllowed(self._gate_refusal(gname, k, gate_key, label, pre_state[gate_key], observed[(gname, k)], []))
        interval_first: str | None = None
        self._pair_seen = None
        if gname == "trigger.interval" and settings and ("tupper" in settings or "tlower" in settings):
            if "tupper" in settings and "tlower" in settings:
                if float(settings["tupper"]) <= float(settings["tlower"]):
                    # the interval limits were only ever sent with tupper above tlower (2026-12-09 0.9/1.1 ms; 2026-12-10 2E-3 over 1E-7), as on the search path
                    raise NotAllowed(f"{gname} tupper {settings['tupper']!r} is not above tlower {settings['tlower']!r}: the interval limits were only sent with the upper limit "
                                     "above the lower one. Nothing was sent")
                # both stored limits are read now, and the write order is chosen from them: no state in between has the upper limit at or below the lower one
                interval_first = self._pair_write_order(gname, settings)
            else:
                lim_i = choose(settings["limit"], PULSE_LIMITS, "limit") if "limit" in settings else pre_state["limit"]
                self._pair_order(gname, settings, lim_i)
        # two-source triggers silently ignore a source equal to the partner source: refused before anything is sent, and the two are written in an order that
        # never passes through an equal pair
        if partner is not None:
            pg = group(gname)
            have = {k: source_name(self.query(pg.header(pg.field(k)) + "?").strip()) for k in partner}
            final = {k: (source_name(settings[k]) if k in settings else have[k]) for k in partner}
            a, b = partner
            ignored_key = PARTNER_ONE_WAY.get(gname)  # only a write of this key is ignored when it equals its partner (the other may equal it)
            if final[a] == final[b] and (ignored_key is None or ignored_key in settings):
                other = b if a in settings else a
                raise ScopeError(f"{gname}: {a if a in settings else b} {final[a if a in settings else b]} equals the partner source {other} "
                                 f"({final[other]}): the unit accepts that without error and ignores it, so it is refused. Move the other source "
                                 "first. Nothing was sent.")
            if a in settings and b in settings:
                if final[a] == have[b] and final[b] == have[a]:
                    raise ScopeError(f"{gname}: swapping {a} and {b} would pass through an equal pair, which the unit ignores; use a third "
                                     "source in between. Nothing was sent.")
                first = b if final[a] == have[b] else a
                # the partner order among the sources (as at the base commit: no other reordering of a two-source trigger)
                plan.sort(key=lambda p: p[0].key != first if p[0].key in partner else False)
        sent_type = want != cur
        sent_labels: list[str] = []  # everything this call wrote, in order, for a refusal that can only come after a write
        if sent_type:
            self.write(f":TRIG:TYPE {want}")
            sent_labels.append("the `:TRIG:TYPE` write")
            now = canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES)
            if now != want:
                raise ScopeError(f"asked for trigger type {want}, the scope reports {now}")
            # what the judgements above rested on was read while another type was selected: read again now that this type is, and stop if it reads differently (R46-6)
            changed = []
            if self._pair_seen:
                again = self._gread(gname, only=set(self._pair_seen))
                changed += [f"{k} read {self._pair_seen[k]!r} before and {again.get(k)!r} now" for k in self._pair_seen if again.get(k) != self._pair_seen[k]]
            if partner is not None:
                have_now = {k: source_name(self.query(pg.header(pg.field(k)) + "?").strip()) for k in partner}
                changed += [f"{k} read {have[k]} before and {have_now[k]} now" for k in partner if have_now[k] != have[k]]
            if changed:
                raise ScopeError(f"{gname}: after the `:TRIG:TYPE {want}` write the stored values this call was judged on read differently ({'; '.join(changed)}), so the write order or the "
                                 "judgement made before the write may not hold. Written by this call: the `:TRIG:TYPE` write. Nothing else of this call was sent; the trigger type is now "
                                 f"{want} (the previous type was not restored)")
        pre_applied: dict[str, Any] = {}
        pre_notes: list[str] = []
        gsettings: dict[str, Any] = dict(settings or {})
        gate_writes = any(gk in gsettings and any((gname, k) in obs for k in gsettings) for gk, obs, _l in _TRIGGER_GATES)
        src_pre = [p for p in plan if p[0].kind == "s"] if gate_writes else []
        if src_pre:
            # the source goes and is read back BEFORE the limit and hold-off writes: whether the hold-off or the limit is kept per source was never read, and a level belongs
            # to the selected source (interval, runt and dropout), so the level goes out only against the source the unit now reports
            a_, n_ = self._gapply(gname, src_pre, gsettings)
            pre_applied.update(a_)
            pre_notes += n_
            plan = [p for p in plan if p not in src_pre]
            sent_labels.append(f"the {', '.join(p[0].key for p in src_pre)} write")
            lvl_hold = [p for p in plan if p[0].key.endswith("level")] if gname in PER_SOURCE_LEVEL_GROUPS else []
            if lvl_hold and not all(a_.get(p[0].key) is True for p in src_pre):
                plan = [p for p in plan if p not in lvl_hold]
                for p in lvl_hold:
                    pre_applied[p[0].key] = None
                pre_notes.append(f"{', '.join(p[0].key for p in lvl_hold)} NOT sent: the source did not read back as asked, and a level belongs to the selected source "
                                 "(the level would have been written to the old one)")
        # the state the gated field is judged on is the one the unit reports right before sending, after any write of that state in this call
        for gate_key, observed, label in _TRIGGER_GATES:
            canon_opts = PULSE_LIMITS if gate_key == "limit" else HOLD_MODES
            g_keys = [k for k in gsettings if (gname, k) in observed]
            if not g_keys:
                continue
            wrote = gate_key in gsettings
            if wrote:
                a_, n_ = self._gapply(gname, [p for p in plan if p[0].key == gate_key], {gate_key: gsettings[gate_key]})
                pre_applied.update(a_)
                pre_notes += n_
                plan = [p for p in plan if p[0].key != gate_key]
                del gsettings[gate_key]
                sent_labels.append(f"the {label} write")
            if wrote or sent_type:
                lg = group(gname)
                state_now = canon_reply(self.query(lg.header(lg.field(gate_key)) + "?"), canon_opts)
            else:
                state_now = pre_state[gate_key]  # read before any write of this call and nothing was written since
            for k in g_keys:
                if state_now not in observed[(gname, k)]:
                    raise NotAllowed(self._gate_refusal(gname, k, gate_key, label, state_now, observed[(gname, k)], sent_labels))
        if any((gname, k) in TIME_LIMIT_OBSERVED for k in gsettings):
            plan.sort(key=lambda p: p[0].key == "tlower")  # the upper limit before the lower one
        if interval_first == "tlower":
            iu = next((i for i, p in enumerate(plan) if p[0].key == "tupper"), None)
            il = next((i for i, p in enumerate(plan) if p[0].key == "tlower"), None)
            if iu is not None and il is not None:
                plan[iu], plan[il] = plan[il], plan[iu]  # a down move: the lower limit first (the order that applied 2026-12-09 15:22:52), the other fields keep their places
        if gname == "trigger.pulse" and settings and "tlower" in settings and "limit" in settings:
            # R36-5: the limit alone first, read back, and `tlower` gated on the limit the unit actually reports (a limit write the unit
            # ignored would otherwise send TLOWer under the old limit, OUTer or LESSthan)
            applied, anotes = self._gapply(gname, [p for p in plan if p[0].key == "limit"], {"limit": settings["limit"]})
            got = canon_reply(self.query(":TRIG:PULS:LIM?"), PULSE_LIMITS)
            if got not in ("INNer", "GREATerthan", "OUTer"):
                try:
                    self._require_verified("trigger.pulse.tlower.other_limit")
                except NotAllowed as ex:
                    sent = (f"the `:TRIG:TYPE {want}` write and the limit write WERE sent"
                            if want != cur else "the limit write WAS sent")
                    raise NotAllowed(f"{ex} ({sent}, and the unit now reports limit {got}; tlower and "
                                     "the other settings of this call were not sent)") from None
            rest = {k: v for k, v in settings.items() if k != "limit"}
            a2, n2 = self._gapply_sources_first(gname, [p for p in plan if p[0].key != "limit"], rest)
            applied.update(a2)
            anotes = anotes + n2
        else:
            applied, anotes = self._gapply_sources_first(gname, plan, gsettings) if plan else ({}, [])
            applied = {**pre_applied, **applied}
            anotes = pre_notes + anotes
        if sent_type and settings:
            anotes = anotes + [f"the trigger type was selected first ({want}): this unit answers -200 to a type's settings and changes nothing "
                               "unless that type is the selected type (observed 2026-12-09); the previous type was not restored"]
        if data_plan:
            cur_now = canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES)
            try:
                dl_now = parse_int(self.query(spi_dlen)) if cur_now == "SPI" else None
            except ValueError:
                dl_now = None
            if cur_now != "SPI" or dl_now != 8:
                try:
                    self._require_verified("trigger.spi.data.other_state")
                except NotAllowed as ex:
                    raise NotAllowed(f"{ex} The unit reads trigger type {cur_now}, DLENgth {dl_now} just before the data would be sent; the data was "
                                     f"NOT sent. Already sent by this call: {'the trigger type, ' if sent_type else ''}"
                                     f"{'the other settings' if plan else 'nothing else'}.") from None
            a_, n_ = self._gapply(gname, data_plan, {"data": settings["data"]})
            applied.update(a_)
            anotes = anotes + n_ + ["data: sent as a list of eight 0/1/X values; the unit has no read-back for it (`:TRIGger:SPI:DATA?` gets no reply and "
                                    "no error), so the value is NOT confirmed. Observed 2026-12-09 and 2026-12-10: it fires on that value of the selected line (TTYPe) "
                                    "and not on another; list index 0 is the first bit on the wire (MSB first on the bus that was tested)"]
        out: dict[str, Any] = {"type": want, "mode": self.query(":TRIG:MODE?").strip(),
                               "status": self.trigger_status(), "settings": self._gread(gname)}
        unsent = {k for k, v in applied.items() if v is None and any("NOT sent" in n and k in n for n in anotes)}  # a level that was not sent is not "asked X, the scope reports Y"
        notes = self._gcheck(gname, {k: v for k, v in (settings or {}).items() if k not in unsent}, out["settings"]) + anotes
        if (gname == "trigger.pulse" and settings and "tlower" in settings and applied.get("tlower") is not True
                and str(out["settings"].get("limit", "")).upper().startswith("OUT")):
            notes.append("tlower under limit OUTer: the unit accepted it without error and did not apply it (read-back "
                         f"{out['settings'].get('tlower')!r}). Seen once, 2026-12-09 13:57:04, when the upper limit had not been set "
                         "first; it applied at 15:22:06 with tupper set first (in one call the driver sends tupper first)")
        merge_applied(out, applied, [])
        src = out["settings"].get("source")
        if frequency:
            if isinstance(src, str) and self._source_on(src):
                out["frequency_hz"] = self._f(":TRIG:FREQ?")
            else:
                notes.append("trigger frequency not read: the type has no channel source, or it is off")
        if notes:
            out["notes"] = notes
        return out

    # -------------------------------------------------------------- decode
    def decode_state(self) -> dict:
        """`:DECode?`, the list view and, for each bus, on/off, protocol and number format. The settings
        of a bus's protocol are read only while the bus is on."""
        out: dict[str, Any] = {"enabled": self._b(":DEC?"), "list": self.query(":DEC:LIST?").strip(), "buses": []}
        for n in (1, 2):
            bus: dict[str, Any] = {"bus": n, "enabled": self._b(f":DEC:BUS{n}?"),
                                   **self._gread("decode.bus", n)}
            proto = bus.get("protocol")
            if bus["enabled"] and proto in DECODE_PROTOCOLS:
                # the CAN signal type was read on bus 1 and bus 2 with decode on only
                skip = {"signal"} if proto == "CAN" and not out["enabled"] else None
                bus["settings"] = self._gread(f"decode.{proto.lower()}", n, skip=skip)
            out["buses"].append(bus)
        return out

    def decode_config(self, bus: int, *, enabled: bool | None = None, protocol: str | None = None,
                      format: str | None = None, settings: dict[str, Any] | None = None,
                      list_view: str | None = None, decode_enabled: bool | None = None) -> dict:
        """Configure one decode bus: on/off, protocol, number format and the protocol's settings. The
        protocol of the settings is `protocol` if given, else the bus's current one. The protocol, the number format and the settings
        are sent ONLY with decode ON and that bus ON (every one of them was observed in that state only, and the unit ignores decode settings
        while decode is off): the state is judged after this call's own on/off writes (`decode_enabled`, `enabled`) and read again once they were
        applied; otherwise the call is refused before the setters are sent, and the message lists what was already written. `decode_enabled=false`
        cannot be combined with any of them. Bus 2 does not need bus 1 ON (its protocols and fields were set with bus 1 OFF on 2026-12-10). `list_view` selects the event list: OFF, D1, D2."""
        n = _bus(bus)
        cur_proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        proto = cur_proto if protocol is None else choose(protocol, DECODE_PROTOCOLS + ("A429", "USB20"), "decode protocol")
        bus_values: dict[str, Any] = {}
        if protocol is not None:
            bus_values["protocol"] = proto
        if format is not None:
            bus_values["format"] = format
        bus_plan = self._plan("decode.bus", bus_values, n)  # USB20 (accepted, read back A429) and any unobserved value are refused here
        if settings and proto in ("A429", "USB20"):
            raise ScopeError(f"{proto} has no settings in this driver")
        proto_plan = self._plan(f"decode.{proto.lower()}", settings, n) if settings else []
        if list_view is not None:
            lv = choose(list_view, ("OFF", "D1", "D2"), "list view")
        was_on = self._b(f":DEC:BUS{n}?")
        will_be_on = was_on if enabled is None else bool(coerce_bool(enabled))
        if proto_plan and not will_be_on:
            raise ScopeError(f"decode bus {n} is off: switch it on (enabled=true) before configuring its protocol")
        # every protocol selection, number format and protocol setting of the sweep was made with decode ON and that bus ON (the unit ignores
        # decode settings while decode is off): judged here on the state AFTER this call's own switches, and read again after they were written
        decode_after = bool(coerce_bool(decode_enabled)) if decode_enabled is not None else self._b(":DEC?")
        bus_work = bool(bus_plan or proto_plan)
        if decode_enabled is not None and not decode_after and (bus_work or enabled is not None or list_view is not None):
            raise NotAllowed("decode.settings.other_state: decode_enabled=false cannot be combined with a bus switch, protocol, format, settings or list view in the same call "
                             "(decode settings were only ever sent with decode ON): nothing was sent")
        if bus_work and not (decode_after and will_be_on):
            self._require_verified("decode.settings.other_state")
        if n == 2 and (enabled is not None or protocol is not None) and not decode_after:
            # bus 2 on and off were observed with decode ON, bus 1 ON (2026-12-09 15:40:40-15:40:41) and bus 1 OFF (2026-12-10): bus 1 is not gated
            self._require_verified("decode.bus2.other_state")
        if enabled is not None:
            self._require_verified("decode.enable")
            if n != 1:
                self._require_verified("decode.enable.other_bus")  # bus 2 on and off: 15:40:40-15:40:41
        if list_view is not None:
            self._require_verified("decode.list_view")
            if lv == "D2":
                self._require_verified("decode.list_view.d2")  # D2 was set at 15:40:40 (D1 and OFF earlier)
            # observed with decode ON and bus 1 ON; judged on the state AFTER this call's own switches
            if not (decode_after and will_be_on and n == 1):
                self._require_verified("decode.list_view.other_state")
        written: list[str] = []
        if decode_enabled is not None:
            self._require_verified("decode.enable")
            written.append(f":DEC {onoff(bool(coerce_bool(decode_enabled)))}")
            self.write(written[-1])
        def reread_switches(with_bus: bool, unsent: str) -> None:
            # the state is read back after this call's own switches: a switch the unit ignored must not let a dependent setter go out
            dec_ok = self._b(":DEC?")
            bus_ok = self._b(f":DEC:BUS{n}?") if with_bus else True
            if not (dec_ok and bus_ok):
                try:
                    self._require_verified("decode.settings.other_state")
                except NotAllowed as e:
                    raise NotAllowed(f"{e} Read after this call's own switches: decode {'ON' if dec_ok else 'OFF'}"
                                     f"{', bus ' + str(n) + (' ON' if bus_ok else ' OFF') if with_bus else ''}. Already written by this call: "
                                     f"{', '.join(written) or 'nothing'}; {unsent} not sent.") from e
        if enabled is not None and bool(coerce_bool(enabled)) and not was_on:
            if n == 2:
                reread_switches(False, "the bus 2 switch was")  # the bus 2 switch was observed with decode ON only
            written.append(f":DEC:BUS{n} ON")
            self.write(written[-1])
        if bus_work:
            reread_switches(True, "the protocol, format and settings were")
        applied: dict[str, Any] = {}
        anotes: list[str] = []
        for gname_, plan_, vals_ in (("decode.bus", bus_plan, bus_values), (f"decode.{proto.lower()}", proto_plan, settings or {})):
            if plan_:
                a_, n_ = self._gapply(gname_, plan_, vals_, n)
                applied.update(a_)
                anotes += n_
                if gname_ == "decode.bus" and protocol is not None and proto_plan:
                    # the protocol write is read back: the protocol's settings were observed only while the bus held that protocol
                    now_proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS + ("A429", "USB20"))
                    if now_proto != proto:
                        raise ScopeError(f"decode bus {n} does not read {proto} after this call's protocol write (it reads {now_proto or 'unreadable'}): "
                                         f"the {proto} settings were not sent. Already written by this call: {', '.join(written) or 'nothing'}"
                                         f" and the protocol/format write ({', '.join(bus_values)})")
        if enabled is not None and not bool(coerce_bool(enabled)) and was_on:
            self.write(f":DEC:BUS{n} OFF")
        if list_view is not None:
            reread_switches(True, "the list view was")  # the list view was observed with decode ON and bus 1 ON only
            self.write(f":DEC:LIST {lv}")
        st = self.decode_state()
        if settings and any("threshold" in k for k in settings):
            # a threshold the unit stores off the value asked (steps of about 1/60 V; the tolerance is HALF a step, groups.THRESHOLD_TOLERANCE_V): both values are reported
            proto_now = (st["buses"][n - 1].get("settings") or {})
            anotes += self._gcheck(f"decode.{proto.lower()}", {k: v for k, v in settings.items() if "threshold" in k}, proto_now)
        merge_applied(st, applied, anotes)
        if proto == "UART" and settings and ({"rxthreshold", "txthreshold"} & set(settings)):
            st.setdefault("notes", []).append(
                "UART thresholds: on the one unit observed (2026-12-09, bus 1, both sources C1) setting the rx threshold also changed "
                "the tx threshold (both read 1.65 afterwards); check both values in `settings`")
        if n == 1 and proto == "UART" and protocol is not None:
            # the evidence is bus 1 and UART only (2026-12-08, open input); on bus 2 the live check of 2026-12-10 read 0.2 V after selecting UART and IIC
            st["note"] = ("observed once on bus 1 (2026-12-08, open input): switching decode and the bus on and the protocol to UART rewrote the decode "
                          "thresholds from 0.2 V to 0.041 V, and switching back did not undo it (cause unknown); not seen on bus 2 (2026-12-10: thresholds read "
                          "0.2 V after selecting UART and IIC there). The thresholds in `settings` are the values read back now. "
                          "Decode threshold setters are ignored while decode is off")
        return st

    def _require_decode_sources(self, n: int, g) -> None:
        """Every analog source channel of the selected decode protocol must be on (the state every result was observed in)."""
        for f in g.fields:
            if f.kind == "s" and f.readable:
                src = self.query(g.header(f, n) + "?").strip()
                if src.upper().startswith("C") and not self._source_on(src):
                    raise NotAllowed(f"decode bus {n} reads {src} ({f.key}), which is off: switch it on first")

    def _lan_decode_gate(self, command: str) -> None:
        """LAN only, called by `Scope.query_lf_result` right before the result query goes out (so it cannot be bypassed, `allow_unverified`
        included): the state in which the 2026-12-11 runs read the result over the socket, read from the unit now. A (protocol, bus) pair in
        `DECODE_RESULT_LAN`, the number format that pair was read in, bus 2 UART with parity NONE, for CAN the signal type CANH (the runs were dominant HIGH), and the
        trigger status exactly `Stop` (`FStop` and a running acquisition were never observed over LAN). Anything else is refused and the
        result query is not sent."""
        m = re.search(r"BUS\s*(\d+)", command, re.IGNORECASE)
        n = int(m.group(1)) if m else 0
        if not any(b == n for _, b in DECODE_RESULT_LAN):
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"bus {n}", sent=_LAN_NOTHING_SENT))
        if command.strip() != f":DEC:BUS{n}:RES?":  # only the spelling the runs used (not BUS01, not spaces inside the header)
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"the spelling {command.strip()!r} of the query", sent=_LAN_NOTHING_SENT))
        if not self._b(":DEC?"):
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what="decode switched off (the pairs were read with decode ON)", sent=_LAN_READS_SENT))
        if not self._b(f":DEC:BUS{n}?"):
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"decode bus {n} switched off (the pairs were read with the bus ON)", sent=_LAN_READS_SENT))
        proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        if (proto, n) not in DECODE_RESULT_LAN:
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"protocol {proto or '(unreadable)'} on bus {n}", sent=_LAN_READS_SENT))
        fmt = canon_reply(self.query(f":DEC:BUS{n}:FORM?"), DECODE_FORMATS)
        if fmt != (DECODE_RESULT_FORMATS_BUS2 if n == 2 else DECODE_RESULT_FORMATS).get(proto):
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"number format {fmt or '(unreadable)'} for {proto} on bus {n}", sent=_LAN_READS_SENT))
        if n == 2 and proto == "UART":  # the bus 2 UART reply was read with parity NONE only
            g2 = group("decode.uart")
            parity = canon_reply(self.query(g2.header(g2.field("parity"), n) + "?"), ("NONE", "ODD", "EVEN", "MARK", "SPACe"))
            if parity != "NONE":
                raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"UART parity {parity or '(unreadable)'} on bus 2 (only NONE was read)", sent=_LAN_READS_SENT))
        self._require_decode_sources(n, group(f"decode.{proto.lower()}"))
        if proto == "CAN":
            sig = canon_reply(self.query(group("decode.can").header(group("decode.can").field("signal"), n) + "?"), ("CANH", "CANL"))
            if sig != "CANH":
                raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"CAN signal type {sig or '(unreadable)'}", sent=_LAN_READS_SENT))
        status = self.trigger_status().strip()
        if status.lower() != "stop":
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"trigger status {status[:20]!r} (only Stop was observed)", sent=_LAN_READS_SENT))

    def decode_result(self, bus: int, max_chars: int = 4000) -> dict:
        """The decoded frames of a bus: the raw reply in `result` and, when it has the shape observed, the parsed records under a key named
        for the protocol (`uart`, `iic`, `spi`, `lin`, `can`, `iis`, `manchester`, `sent`, `canfd`, `flexray`; see `decode_results.py` for each shape).

        Asked for only in the state the result was observed in (2026-12-09 and 2026-12-10, one unit, real frames): bus 1, decode on, the bus on, the
        protocol UART (number format ASCii) or IIC, SPI, LIN, CAN, CAN FD, FlexRay, I2S, Manchester or SENT (HEX), every analog source of the protocol a
        channel that is on, and the acquisition STOPPED (this method does not stop it). Each of those is read from the unit right before the
        query. With decode off the unit answered an empty table, `i2c,address,data;` (2026-12-09 15:08:07): meaningless, so the tool reports
        decode as off instead. For CAN the signal type (`CANH` or `CANL`) is read too and returned as `can_signal`.

        CAN FD and FlexRay (bus 1 only, HEX, 2026-12-10, one unit, frames from an ESP32 generator): read in the same state (decode on, bus 1 on, protocol selected,
        source on, acquisition stopped). The CRC cells are the values received, NOT a CRC check (a wrong CRC was shown as received and not marked). Replies that are not
        the full row (blank or missing cells at 500 us/div, a frame cut by the screen edge, the constant record of bit-rate-switched CAN FD frames that did not decode)
        come back raw with a note; a missing `;` sets `frame_cut_suspected`. Bus 2 for these two is refused.

        Bus 2 (2026-12-10, one unit): UART in HEX with parity NONE (read right before), IIC, SPI and CAN in HEX, in the same state with bus 2 on. The IIC, SPI and CAN
        replies were the same text as bus 1 on the same capture. Bus 1 UART in HEX stays refused. Two observations on bus 2, with no cause claimed: a read with the
        acquisition RUNNING gave the same text as the read after the stop (UART, once; the tool still requires it stopped), and a read with bus 2 OFF still returned the
        full UART table (UART, once): that reply is stale, not live, so the tool refuses with the bus off.

        OVER LAN (2026-12-11, one unit): only what `DECODE_RESULT_LAN` lists (bus 1: UART, IIC, SPI, CAN, LIN, Manchester, SENT, I2S, CAN FD, FlexRay; bus 2:
        UART with parity NONE, IIC, SPI, CAN): the result is ended by a sentinel `*IDN?` (`Scope.query_lf_result`, docs/protocol-notes.md "Decode results
        over LAN"), waited for up to `DECODE_RESULT_LAN_TIMEOUT_S` (30 s; one reply took 8.1 s to its first byte), and is the same text as over USB. Any other
        pair is refused after the state reads and before the result query. Everything else here applies on both transports.

        CUT RESULTS: a frame that runs past the right edge of the screen is not returned whole. Where the evidence shows how that looks the
        result carries `frame_cut_suspected` and a `warnings` entry for IIC, CAN FD and FlexRay only (the reply has no closing `;`; the cut IIC reply was the
        address only, the cut CAN FD and FlexRay replies ended inside the data cells).
        For CAN, UART, SPI and I2S no cut reply was ever seen (the `1,0x7F` after a complete CAN record, returned as `trailing_text`, is not shown to
        be a cut frame), and the LIN, Manchester and SENT replies end without a `;` even when complete: for those a cut result CANNOT be detected from
        the reply, so put the whole frame on the screen (a slower timebase) before trusting a short result."""
        n = _bus(bus)
        self._require_verified("query.decode_result")
        over_lan = self._late_replies_kept()  # True over the socket transport only (the same test the LAN re-alignment uses)
        if over_lan and not any(b == n for _, b in DECODE_RESULT_LAN):
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"bus {n}", sent=_LAN_NOTHING_SENT) + usb_hint(self.selected_by))
        if not self._b(":DEC?"):
            raise NotAllowed("decode is switched off: its result was not queried (with decode off the unit answers an empty "
                             "table, which says nothing about the bus). Switch decode on with sds_decode first")
        if not self._b(f":DEC:BUS{n}?"):
            raise NotAllowed(f"decode bus {n} is off: switch it on first")
        proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        if proto not in DECODE_PROTOCOLS:
            raise ScopeError(f"decode bus {n} has protocol {proto!r}")
        if over_lan and (proto, n) not in DECODE_RESULT_LAN:
            raise NotAllowed(_LAN_DECODE_REFUSED.format(what=f"protocol {proto} on bus {n}",
                                                        sent="the reads :DEC?, :DEC:BUS<n>? and :DEC:BUS<n>:PROT? went out, nothing else")
                             + usb_hint(self.selected_by))
        if proto not in DECODE_RESULT_FORMATS:
            self._require_verified("query.decode_result.other_protocol")  # MIL-STD-1553 was never queried (CAN FD and FlexRay: bus 1, HEX, 2026-12-10)
        fmt = canon_reply(self.query(f":DEC:BUS{n}:FORM?"), DECODE_FORMATS)
        if n == 1 and fmt != DECODE_RESULT_FORMATS.get(proto):
            self._require_verified("query.decode_result.other_format")  # each protocol was queried in one number format only
        g = group(f"decode.{proto.lower()}")
        if n == 2:
            # bus 2 was read for UART (HEX, parity NONE), IIC, SPI and CAN (HEX) only (2026-12-10); every other pair, LIN, I2S, Manchester and SENT included, never
            if DECODE_RESULT_FORMATS_BUS2.get(proto) != fmt:
                try:
                    self._require_verified("query.decode_result.other_bus")
                except NotAllowed as ex:
                    raise NotAllowed(f"{ex} Bus 2 reads protocol {proto}, number format {fmt}. The result was not queried.") from None
            if proto == "UART":
                parity = canon_reply(self.query(g.header(g.field("parity"), n) + "?"), ("NONE", "ODD", "EVEN", "MARK", "SPACe"))
                if parity != "NONE":
                    try:
                        self._require_verified("query.decode_result.other_bus")
                    except NotAllowed as ex:
                        raise NotAllowed(f"{ex} Bus 2 UART reads parity {parity or '(unreadable)'}: the HEX reply was seen with parity NONE only. The result was not queried.") from None
        self._require_decode_sources(n, g)
        can_signal = None
        if proto == "CAN":
            can_signal = canon_reply(self.query(g.header(g.field("signal"), n) + "?"), ("CANH", "CANL"))
            if can_signal not in ("CANH", "CANL"):
                self._require_verified("query.decode_result.can_signal")
        if self.trigger_status().strip().lower() not in ("stop", "fstop"):
            # observed with the acquisition stopped only; this method does not stop it
            self._require_verified("query.decode_result.running")
        # USB: the plain query with its 10 s read timeout; LAN: ended by a sentinel (transport.py), under DECODE_RESULT_LAN_TIMEOUT_S in all
        text = self.query_lf_result(f":DEC:BUS{n}:RES?", timeout=DECODE_RESULT_LAN_TIMEOUT_S if over_lan else 10.0)
        out: dict[str, Any] = {"bus": n, "protocol": proto, "format": fmt, "result": text[:max_chars], "truncated": len(text) > max_chars,
                               "length": len(text)}
        if can_signal is not None:
            out["can_signal"] = can_signal
        key, parser = PARSERS[proto] if proto in PARSERS else (proto.lower(), lambda _t: None)
        if n == 2 and proto == "UART" and fmt == "HEX":
            parser = parse_uart_hex_result  # bus 2 only (read there); bus 1 UART HEX is refused above, and with allow_unverified it stays raw
        parsed = parser(text) if len(text) <= max_chars else None
        notes: list[str] = []
        if parsed is not None:
            out[key] = parsed
        else:
            notes.append(f"`{key}` is absent: the reply is not (or is too long to be checked as) a shape observed on one unit "
                         f"for {proto}; the raw text is in `result`")
            if proto == "CAN" and can_wrong_signal_shape(text):
                notes.append(f"this reply has the shape the unit gave on 2026-12-09 when the CAN signal type did not match the wire (id 0x000, length 0, no data, "
                             f"ack `no`): the signal type reads {can_signal}; if the dominant level on the wire is the other one, set the signal type "
                             "(CANH = dominant HIGH, CANL = dominant LOW) and read again. It is NOT returned as a decoded record")
            if header_only_shape(proto, text):
                notes.append(HEADER_ONLY_NOTES[proto])
            elif proto == "CANFd" and canfd_brs_garbage_shape(text):
                notes.append(CANFD_GARBAGE_NOTE)
            elif proto in PARTIAL_ROW_NOTES and len(text) <= max_chars and partial_row_shape(proto, text):
                notes.append(PARTIAL_ROW_NOTES[proto])
        warnings = cut_warnings(proto, text)
        if warnings:
            out["frame_cut_suspected"] = True
            out["warnings"] = warnings
        if proto in PROTOCOL_NOTES:
            notes.append(PROTOCOL_NOTES[proto])
        if n == 2 and proto == "UART" and fmt == "HEX":
            notes.append(UART_HEX_NOTE)
        if notes:
            out["notes"] = notes
        return out


# ---------------------------------------------------------------------------------------------
# Other settings areas: display, search, mask test, history, digital, system, measurement setup, math.
# All reads are state/setting queries the matrix shows answered; the ones that belong to a feature
# are only made while its on/off (or mode) selector, read just before, says it is in force.
# ---------------------------------------------------------------------------------------------
MATH_OPERATIONS_WITH_FIELDS = {  # field-key prefix -> operations it belongs to
    "fft_": ("FFT",), "filter_": ("FILTer",), "integrate_": ("INTegrate",), "diff_": ("DIFF",),
    "eres_": ("ERES",), "average_": ("AVERage",), "maxhold_": ("MAXHold",), "minhold_": ("MINHold",),
    "interpolate_": ("INTErpolate",),
}
# area -> (group, on/off query header or None, mode-specific fields need the area on)
AREAS: dict[str, tuple[str, str | None, bool]] = {
    "display": ("display", None, False),
    "mask_test": ("mtest", ":MTES", False),
    "history": ("history", ":HISTory", True),
    "digital": ("digital", ":DIG", True),
    "system": ("system", None, False),
    "search": ("search", ":SEAR", False),
    "measure_setup": ("measure", None, False),
    "counter": ("counter", ":COUN", True),
    "dvm": ("dvm", ":DVM", True),
    "acquire_extra": ("acquire", None, False),
}
# Search fields whose read-back is the OPPOSITE of the value written (observed 2026-12-09 15:32:59-15:33:01; the EDGE slope is not inverted;
# cause unknown): (group, key) -> pairs
SEARCH_INVERTED: dict[tuple[str, str], dict[str, str]] = {
    ("search.slope", "slope"): {"RISing": "FALLing", "FALLing": "RISing"},
    ("search.interval", "slope"): {"RISing": "FALLing", "FALLing": "RISing"},
    ("search.pulse", "polarity"): {"POSitive": "NEGative", "NEGative": "POSitive"},
    ("search.runt", "polarity"): {"POSitive": "NEGative", "NEGative": "POSitive"},
}
SEARCH_MODES = ("EDGE", "SLOPe", "PULSe", "INTerval", "RUNT")
# The search mode whose limit pairs were observed (2026-12-10 13:03-13:04, live-probe-results-1210b, search INTerval only): the unit stores a separate (tlower, tupper) pair for each of the four
# limit modes and writing LIMit swaps in that mode's pair; under INNer and OUTer the lower limit written first (below the stored upper one) applies, an upper limit written below the stored
# lower one was stored just above it (2.00E-05 written over a lower limit of 9.00E-04 read back 9.01E-04; one value, the rule at other values is not established; an upper
# limit 1E-9 above the lower one applied), a lower limit written above the stored upper one is accepted and not applied. The other search modes were never run that way: their
# time-limit logic is unchanged (upper limit first only).
SEARCH_PAIR_GROUPS = frozenset({"search.interval"})
SEARCH_TIME_RULE = ("the time fields were seen applied under the limits LESSthan (2026-12-09), GREATerthan, INNer and OUTer (2026-12-10), the lower limit under INNer and OUTer "
                    "only after the upper limit was set in the same run: give `tupper` in the same call or set the limit first")


def _time_rule(mode_group: str) -> str:
    if mode_group in SEARCH_PAIR_GROUPS:
        return (SEARCH_TIME_RULE + "; search INTerval: a lone lower limit below the stored upper one applied on 2026-12-10 13:03, the tool still sends it only with `tupper` in the call")
    return SEARCH_TIME_RULE
# measurement-setup fields set with measurement OFF only (15:15:05-15:15:16); `gate` and `gate_ga` were set with it ON, the threshold type and source are older rows
MEASURE_SETUP_OFF_ONLY = {"mode", "astrategy", "astrategy_base", "astrategy_top", "threshold_absolute", "threshold_percent"}
AREA_ONLY: dict[str, set[str]] = {"acquire_extra": {"amode", "mmanagement", "mode", "resolution", "numacq", "srate"}}


class AreasMixin(SurfaceMixin):
    def area_config(self, area: str, settings: dict[str, Any] | None = None, enabled: bool | None = None) -> dict:
        """Read (and optionally change) one settings area. `enabled` switches the area's feature on or off
        (where it has an on/off). Mode- or feature-specific fields are read only while the feature is on."""
        if area not in AREAS:
            raise ValueError(f"unknown area {area!r}; one of {', '.join(AREAS)}")
        gname, on_cmd, needs_on = AREAS[area]
        if area in AREA_ONLY and settings and not set(settings) <= AREA_ONLY[area]:
            raise ValueError(f"{area}: settings are {sorted(AREA_ONLY[area])}; use sds_set_acquisition for the rest")
        mode_vals: dict[str, Any] | None = None
        mode_plan: list = []
        mode_group = ""
        want_mode = ""
        if area == "search" and settings and "mode_settings" in settings:
            settings = dict(settings)
            mode_vals = dict(settings.pop("mode_settings") or {})
            if mode_vals:
                # the settings of the search mode in force after this call: judged before anything is sent
                if enabled is not None and not bool(coerce_bool(enabled)):
                    raise ScopeError("search is switched OFF in this call: its mode and mode settings are sent only with search ON (every search field "
                                     "was set with search ON), so nothing was sent. Change the settings first, or in a later call with search on")
                if enabled is None and not self._b(":SEAR?"):
                    raise ScopeError("search is off: switch it on (enabled=true) before changing the settings of a search mode "
                                     "(values read while search is off are not the ones in force when it is on); nothing was sent")
                if "mode" in settings:
                    want_mode = canon_reply(choose(settings["mode"], group("search").field("mode").options, "search mode"), SEARCH_MODES)
                elif enabled is None:
                    want_mode = canon_reply(self.query(":SEAR:MODE?"), SEARCH_MODES)
                else:
                    raise ValueError("give `mode` together with `mode_settings` when switching search on in the same call")
                mode_group = f"search.{want_mode.lower()}"
                mode_plan = self._plan(mode_group, mode_vals)
                # a `mode` of the call that is the mode already in force changes nothing: the pre-write reads are as valid as without it (R46-2)
                mode_same = enabled is None and ("mode" not in settings or canon_reply(self.query(":SEAR:MODE?"), SEARCH_MODES) == want_mode)
                if "tlower" in mode_vals or "tupper" in mode_vals:
                    # the time fields were seen applied under all four limit modes (LESSthan 2026-12-09, GREATerthan, INNer and OUTer 2026-12-10), but the lower
                    # limit under INNer and OUTer only with the upper limit set first in the same run: judged BEFORE any write of this call, on the limit of the
                    # call or, without one, the limit read now. With a mode change or switch-on and no limit in the call that limit is not
                    # known yet: `_search_apply` judges it after those writes and its refusal lists what was already written
                    lg = group(mode_group)
                    if "limit" in mode_vals:
                        lim = canon_reply(choose(mode_vals["limit"], lg.field("limit").options, "limit"), PULSE_LIMITS)
                    elif mode_same:
                        lim = canon_reply(self.query(lg.header(lg.field("limit")) + "?"), PULSE_LIMITS)
                    else:
                        lim = None  # a mode change or switch-on without a limit: not known before sending (refused below when the time fields need it)
                    pair_group = mode_group in SEARCH_PAIR_GROUPS
                    both_timed = "tlower" in mode_vals and "tupper" in mode_vals
                    # the unit stores one (tlower, tupper) pair per limit mode (search INTerval, 2026-12-10): when this call writes the limit mode (and it is not the one in force) or changes the
                    # search mode, the partner limit that matters is the one stored for the NEW mode, readable only after that write. The limit in force is read here, before any write.
                    fresh_pair = False
                    if pair_group and lim in ("INNer", "OUTer") and "limit" in mode_vals:
                        fresh_pair = (not mode_same) or canon_reply(self.query(lg.header(lg.field("limit")) + "?"), PULSE_LIMITS) != lim
                    if pair_group and lim in ("INNer", "OUTer") and fresh_pair and not both_timed and "tupper" in mode_vals:
                        raise NotAllowed(f"{mode_group} tupper {mode_vals['tupper']!r}: this call " + ("changes the search mode or switches search on" if not mode_same else f"changes the limit mode to {lim}")
                                         + f" with a single time limit, and the unit stores a separate lower/upper pair for each limit mode, so the partner limit that matters is the one stored for "
                                         f"{lim}, which can only be read after the write. Nothing was sent. Two calls work: " + ("change the search mode (or switch search on) first, then give limit and tupper"
                                                                                                                                  if not mode_same else f"set limit {lim} first, then tupper (or give tlower and tupper together)"))
                    if not mode_same and (lim is None or (lim in ("INNer", "OUTer") and "tupper" in mode_vals and not (pair_group and both_timed))):
                        # the stored partner limit could only be read under another mode or with search off, which this module does not trust: refused with nothing written
                        raise NotAllowed(f"{mode_group} time fields: this call switches search on or changes the mode, and the time limits need the stored partner limit (or the limit) read under the "
                                         "mode in force, which cannot be read before the mode is written. Nothing was sent. Change the mode (or switch search on) in one call, then the time limits in the next"
                                         + (" (two calls work; with search INTerval, limit INNer or OUTer and BOTH tlower and tupper, one call works)" if pair_group else ""))
                    if lim is not None and (lim not in PULSE_LIMITS or (lim in ("INNer", "OUTer") and "tlower" in mode_vals and "tupper" not in mode_vals)):
                        raise NotAllowed(f"{mode_group} time fields: unverified under limit {lim or '(unreadable)'} on this firmware ({_time_rule(mode_group)}). "
                                         "Nothing was sent")
                    if lim in ("INNer", "OUTer") and "tlower" in mode_vals and "tupper" in mode_vals and float(mode_vals["tupper"]) <= float(mode_vals["tlower"]):
                        raise NotAllowed(f"{mode_group} tupper {mode_vals['tupper']!r} is not above tlower {mode_vals['tlower']!r}: under limit {lim} the lower limit was seen applied only "
                                         "after an upper limit above it was set (tupper 2E-3 or 3E-3 over tlower 1E-7). Nothing was sent")
                    if lim in ("INNer", "OUTer") and mode_same and not fresh_pair:
                        # the stored partner is read now only when no switch-on or mode change of this call comes first (values read with search off, or under the old mode, may not be the
                        # ones in force then; such a call with a time field that needs it was refused above), and no limit-mode write of this call changes which pair is stored
                        # (with one, the pair is read after that write, in `_search_apply`)
                        if "tupper" in mode_vals and "tlower" not in mode_vals:
                            self._pair_order(mode_group, mode_vals, lim)
                        elif "tupper" in mode_vals and "tlower" in mode_vals:
                            self._pair_write_order(mode_group, mode_vals, search=True)  # refuses with nothing written when the upper limit would pass below the stored lower one
        if area == "search" and settings and "copy" in settings:
            # `SEARch:COPY FROMtrigger` was sent twice (same state): search ON, mode EDGE, trigger type EDGE (2026-12-10); judged on the state read right before, alone in the call
            if set(settings) != {"copy"} or mode_vals or enabled is not None:
                raise NotAllowed("search.copy.other_state: `copy` is sent alone in its call (no search switch, mode or other settings with it), against the state it "
                                 "was observed in (search ON, mode EDGE, trigger type EDGE); nothing was sent")
            if not (self._b(":SEAR?") and canon_reply(self.query(":SEAR:MODE?"), SEARCH_MODES) == "EDGE"
                    and canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES) == "EDGE"):
                self._require_verified("search.copy.other_state")
            # the one observed state also had the trigger on the search's own source and both slopes RISing: read right before the command goes out (nothing
            # is written between this read and the send), and the command is refused in any other source/slope state, which was never observed
            copy_before = self._gread("search.edge", only={"source", "slope", "level"})
            copy_trig = self._gread("trigger.edge", only={"source", "slope"})
            if not (str(copy_before.get("source")).upper() == str(copy_trig.get("source")).upper()
                    and str(copy_before.get("slope")).upper() == "RISING" and str(copy_trig.get("slope")).upper() == "RISING"):
                try:
                    self._require_verified("search.copy.other_state")
                except NotAllowed as ex:
                    raise NotAllowed(f"{ex} The unit reads search EDGE source {copy_before.get('source')!r}, slope {copy_before.get('slope')!r} and trigger EDGE source "
                                     f"{copy_trig.get('source')!r}, slope {copy_trig.get('slope')!r}: it was seen only with the same source and both slopes RISing. "
                                     "Nothing was sent.") from None
        if area == "search" and settings and not mode_vals:
            if enabled is not None and not bool(coerce_bool(enabled)):
                raise ScopeError("search is switched OFF in this call: its mode is sent only with search ON, so nothing was sent")
            if enabled is None and not self._b(":SEAR?"):
                raise ScopeError("search is off: switch it on (enabled=true) before changing its settings; nothing was sent")
        reset_totalizer = False
        if area == "counter" and settings and "totalizer_reset" in settings:
            settings = dict(settings)
            if coerce_bool(settings.pop("totalizer_reset")) is not True:
                raise ValueError("totalizer_reset takes true (it sends the bare reset command); leave it out otherwise")
            reset_totalizer = True
        plan = self._plan(gname, settings)
        if area == "mask_test" and settings and "operate" in settings:
            # :MTESt:OPERate was observed with the mask test already ON (a mask made at the panel); not with it off, not with it
            # switched on in the same call
            # and alone: with other mask test settings in the call the writes would go out in spec order, TYPE/SOURce after OPERate
            if enabled is not None or set(settings) != {"operate"} or not self._b(":MTES?"):
                self._require_verified("mask_test.operate.other_state")
        if area == "mask_test" and settings and {"idisplay", "function_buzzer", "function_sof"} & set(settings):
            # observed with the mask test ON (15:35:47-15:35:50); with it OFF the unit accepted them and ignored them (part 1): refused in that state
            if not (self._b(":MTES?") if enabled is None else bool(coerce_bool(enabled))):
                self._require_verified("mask_test.options.other_state")
        if area == "measure_setup" and settings and ({"threshold_absolute", "threshold_percent"} & set(settings)):
            # the unit keeps ONE stored triple, the one of the active threshold type (PERC? and ABS? read the same numbers); each was set
            # while its own type was active (15:15:14-15:15:15), so a triple is refused unless its type is the one in force after this call
            if "threshold_type" in settings:
                raise NotAllowed("measure.threshold.other_type: a threshold triple is sent only against the threshold type read just before: it cannot be "
                                 "combined with a threshold_type change in the same call (set the type first); nothing was sent")
            ttype = canon_reply(self.query(":MEAS:THR:TYPE?"), ("PERCent", "ABSolute"))
            for key, need in (("threshold_absolute", "ABSolute"), ("threshold_percent", "PERCent")):
                if key in settings and ttype != need:
                    self._require_verified("measure.threshold.other_type")
        if area == "measure_setup" and settings and (set(settings) & MEASURE_SETUP_OFF_ONLY):
            # mode, strategy, strategy base/top and the threshold triples were set with measurement OFF only (15:15:05-15:15:16), read just before
            if self._b(":MEAS?"):
                self._require_verified("measure.setup.other_state")
        staged_strategy = False
        if area == "measure_setup" and settings and ({"astrategy_base", "astrategy_top"} & set(settings)):
            # base and top were set after `ASTR MANual` only: with a strategy write in the same call it goes first, alone, and is read back
            if "astrategy" in settings:
                staged_strategy = True
            elif canon_reply(self.query(":MEAS:ASTR?"), ("AUTO", "MANual")) != "MANual":
                self._require_verified("measure.strategy.other_state")
        if area == "counter" and (reset_totalizer or any(k.startswith("totalizer_") for k in (settings or {}))):
            # every totalizer setter and the reset were sent with the counter ON in mode TOTalizer (15:16:10-15:16:18), both read just before
            if enabled is not None or "mode" in (settings or {}):
                raise NotAllowed("the counter totalizer settings and the reset are sent only with the counter ON and mode TOTalizer, read just before "
                                 "this call: a counter switch or mode change in the same call is not allowed with them; nothing was sent")
            if not (self._b(":COUN?") and self.query(":COUN:MODE?").strip().upper().startswith("TOT")):
                self._require_verified("counter.totalizer.other_state")
        acq_tb: str | None = None
        if area == "acquire_extra" and settings and "mode" in settings:
            acq_tb = self.query(":TIM:SCAL?").strip()  # entering ROLL forces 50 ms/div and leaving it does not restore it (15:14:19)
        if area == "history" and settings and "play" in settings:
            # observed with history ON (15:37:12 onward); never with it off
            if not (self._b(":HISTory?") if enabled is None else bool(coerce_bool(enabled))):
                self._require_verified("history.play.other_state")
        if enabled is not None:
            if on_cmd is None:
                raise ValueError(f"{area} has no on/off switch")
            self._require_verified(f"{area}.enable")
            self.write(f"{on_cmd} {onoff(bool(coerce_bool(enabled)))}")
        written = [f"{on_cmd} {onoff(bool(coerce_bool(enabled)))}"] if enabled is not None else []
        if enabled is not None and bool(coerce_bool(enabled)) and settings and (
                (area == "mask_test" and {"idisplay", "function_buzzer", "function_sof"} & set(settings))
                or (area == "history" and "play" in settings)):
            # the gate above took the state from `enabled`: read the switch back before the dependent settings go out
            if not self._b(f"{on_cmd}?"):
                key = "mask_test.options.other_state" if area == "mask_test" else "history.play.other_state"
                try:
                    self._require_verified(key)
                except NotAllowed as e:
                    raise NotAllowed(f"{e} Read after this call's own switch: {area} OFF. Already written by this call: {', '.join(written)}; "
                                     "the settings were not sent.") from e
        if area == "search" and (settings or mode_vals) and enabled is not None and not self._b(":SEAR?"):
            # search is judged ON after this call's own switch, read back before any mode or mode setting is sent
            raise NotAllowed("search does not read ON after this call's switch: its mode and settings were not sent (every search field was set with "
                             "search ON; search.mode_settings.other_state). Already written by this call: " + ", ".join(written))
        if staged_strategy:
            # the strategy goes first, alone, and is read back: base and top are sent only against the strategy then in force
            applied, anotes = self._gapply(gname, [p for p in plan if p[0].key == "astrategy"], settings or {})
            strat = canon_reply(self.query(":MEAS:ASTR?"), ("AUTO", "MANual"))
            if strat != "MANual":
                try:
                    self._require_verified("measure.strategy.other_state")
                except NotAllowed as e:
                    raise NotAllowed(f"{e} The strategy write WAS sent (the strategy now reads {strat or 'unreadable'}); the base, top and other settings "
                                     "of this call were not sent.") from e
            a2, n2 = self._gapply(gname, [p for p in plan if p[0].key != "astrategy"], settings or {})
            applied.update(a2)
            anotes += n2
        else:
            applied, anotes = self._gapply(gname, plan, settings or {}) if plan else ({}, [])
            if area == "search" and settings and "copy" in settings:
                copy_after = self._gread("search.edge", only={"source", "slope", "level"})
                anotes.append(f"`SEARch:COPY FROMtrigger` was sent: it changes the search level (observed twice in the same state, 2026-12-10: search EDGE C1 RISing, trigger EDGE C1; "
                              "the EDGE search level went from 0 to 1.65 V, the trigger level, and the search source and slope read unchanged). Before: search EDGE source "
                              f"{copy_before.get('source')!r}, slope {copy_before.get('slope')!r}, level {copy_before.get('level')!r}; trigger EDGE source {copy_trig.get('source')!r}, "
                              f"slope {copy_trig.get('slope')!r}. After: search EDGE source {copy_after.get('source')!r}, slope {copy_after.get('slope')!r}, level "
                              f"{copy_after.get('level')!r}. The command has no read-back, so `applied` is null")
        written += [f"{k}" for k in (settings or {})]
        if reset_totalizer:
            self.write(":COUNter:TOTalizer:RESet")  # exactly the bare command observed (15:16:18.953), nothing after it
        if mode_plan:
            # the mode write is read back: the mode settings are sent only against the mode the unit reports (R39-8), with search still ON
            now_on = self._b(":SEAR?")
            now_mode = canon_reply(self.query(":SEAR:MODE?"), SEARCH_MODES)
            if not now_on or now_mode != want_mode:
                try:
                    self._require_verified("search.mode_settings.other_state")
                except NotAllowed as e:
                    raise NotAllowed(f"{e} Read after the mode write: search {'ON' if now_on else 'OFF'}, mode {now_mode or 'unreadable'} (wanted "
                                     f"{want_mode}). Already written by this call: {', '.join(written) or 'nothing'}; the mode settings were not sent.") from e
            a2, n2 = self._search_apply(mode_group, mode_plan, mode_vals or {}, settings or {}, already=", ".join(written))
            applied.update({f"{mode_group}.{k}": v for k, v in a2.items()})
            anotes += n2
        on = self._b(f"{on_cmd}?") if on_cmd else None
        out: dict[str, Any] = {"area": area}
        merge_applied(out, applied, anotes)
        if reset_totalizer:
            out["totalizer_reset_sent"] = True
            out.setdefault("notes", []).append(
                "the bare `:COUNter:TOTalizer:RESet` was sent (no argument; observed once, 2026-12-09 15:16:18, counter ON, mode TOTalizer: the reading went "
                "from 4.44E+03 to 0.00E+00); no read-back of it exists, read the counter to see the result")
        if on is not None:
            out["enabled"] = on
        if acq_tb is not None:
            tb_now = self.query(":TIM:SCAL?").strip()
            out["timebase_before"], out["timebase_after"] = acq_tb, tb_now
            if tb_now != acq_tb:
                out.setdefault("notes", []).append(
                    f"the timebase changed from {acq_tb} to {tb_now} s/div: entering ROLL mode forces 50 ms/div and leaving it does not restore the "
                    "previous timebase (observed 2026-12-09 15:14:19-15:14:23): set it back with sds_set_timebase if you want it")
        if area == "history" and settings and "play" in settings:
            out.setdefault("notes", []).append(
                "history play runs to the last (FORWards) or first (BACKWards) frame within about 0.3 s and then stops (observed 2026-12-09 15:37:23-15:37:35): "
                "the read-back may already show PAUSe, or the direction while the frame reads the end frame; read the frame with sds_history_frames")
            if out.get("applied_detail", {}).get("play") is False:
                out["applied_detail"]["play"] = None  # a read-back of PAUSe after FORWards/BACKWards is the playback having finished
                out["applied"] = top_applied(out["applied_detail"])  # an applied play and an ignored one read the same (PAUSe, as before): never a top-level true
                out["notes"] = [("play: the read-back `PAUSe` cannot tell a finished playback from an ignored write" if n.startswith("play: NOT applied") else n)
                                for n in out.get("notes", [])]
        if area == "history" and enabled is not None:
            out.setdefault("notes", []).append(
                "switching history ON stops the acquisition and switching it OFF resumes it (observed: ON once, OFF twice, one unit, "
                "2026-12-09 12:50); no stop record is kept for this switch")
        if needs_on and not on:
            out["settings"] = {}
            out["note"] = f"{area} is off: its settings are not read while it is off (values read while a feature is off may not be the ones in force when it is on)"
            return out
        skip: set[str] = set()
        if area == "measure_setup":
            mode = self.query(":MEAS:MODE?").strip()
            out["mode"] = mode
            if self._b(":MEAS:GATE?") is False:
                skip |= {"gate_ga", "gate_gb"}
            ttype = canon_reply(self.query(":MEAS:THR:TYPE?"), ("PERCent", "ABSolute"))
            skip.add("threshold_percent" if ttype == "ABSolute" else "threshold_absolute")  # both queries answer the one stored triple of the active type
            out.setdefault("notes", []).append(f"the threshold type is {ttype}: only its triple is read (the unit answers the same stored triple to both queries)")
            out["settings"] = self._gread(gname, skip=skip)
            if mode.upper().startswith("ADV"):
                out["advanced"] = self._gread("measure.adv")
            return out
        if area == "counter" and self.query(":COUN:MODE?").strip().upper() != "TOTALIZER" and not \
                self.query(":COUN:MODE?").strip().upper().startswith("TOT"):
            skip |= {k for k in group(gname).keys(False) if k.startswith("totalizer_")}
        out["settings"] = self._gread(gname, skip=skip, only=AREA_ONLY.get(area))
        if area == "search" and not on:
            out.setdefault("notes", []).append("search is off: values read while it is off may not be the ones in force when it is on "
                                               "(measured: a search slope read RISing with search off and FALLing with it on); the mode "
                                               "settings are not read while it is off")
        if area == "search" and on:
            mode = canon_reply(out["settings"].get("mode", ""), ("EDGE", "SLOPe", "PULSe", "INTerval", "RUNT"))
            if mode in SEARCH_MODES:
                raw = self._gread(f"search.{mode.lower()}")
                out["mode_settings"], inv = self._search_map(f"search.{mode.lower()}", raw)
                if inv:
                    out["raw_readback"] = inv
                    out.setdefault("notes", []).append(
                        "the unit reports the OPPOSITE value for " + ", ".join(sorted(inv)) + " in this search mode (observed 2026-12-09 15:32:59-15:33:01: "
                        "writing RISing reads FALLing and the reverse, POSitive reads NEGative and the reverse; the EDGE slope is not inverted; cause "
                        "unknown): `mode_settings` shows the value as written, `raw_readback` what the unit answered")
        return out

    @staticmethod
    def _search_map(gname: str, raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Map the read-back of the search fields that the unit reports inverted; returns (mapped, {key: raw value})."""
        mapped = dict(raw)
        inv: dict[str, Any] = {}
        for (g_, key), pairs in SEARCH_INVERTED.items():
            if g_ == gname and key in raw:
                inv[key] = raw[key]
                mapped[key] = pairs.get(raw[key], raw[key])
        return mapped, inv

    def _search_apply(self, mode_group: str, plan: list, vals: dict[str, Any], area_vals: dict[str, Any],
                      already: str = "") -> tuple[dict[str, Any], list[str]]:
        """Write the settings of one search mode. The fields the unit reads back inverted are judged against the opposite value; the
        time limits only under the limit modes they were observed applied under (LESSthan); a limit write of the same call goes first.
        `area_vals` and the limit are judged before any write by `area_config`; the read here is the last check, after the limit write, and its
        refusal lists everything already written (`already` is what the caller wrote, the limit write is added)."""
        notes: list[str] = []
        applied: dict[str, Any] = {}
        timed = [p for p in plan if p[0].key in ("tlower", "tupper")]
        two_step = False
        pair_first = "tupper"
        if timed:
            written = already
            if "limit" in vals:
                a_, n_ = self._gapply(mode_group, [p for p in plan if p[0].key == "limit"], {"limit": vals["limit"]})
                applied.update(a_)
                notes += n_
                written = (written + ", " if written else "") + f"{mode_group} limit"
                plan = [p for p in plan if p[0].key != "limit"]
                vals = {k: v for k, v in vals.items() if k != "limit"}
            lg = group(mode_group)
            lim = canon_reply(self.query(lg.header(lg.field("limit")) + "?"), PULSE_LIMITS)
            if lim not in PULSE_LIMITS or (lim in ("INNer", "OUTer") and any(p[0].key == "tlower" for p in timed) and not any(p[0].key == "tupper" for p in timed)):
                raise NotAllowed(f"{mode_group} {', '.join(p[0].key for p in timed)}: unverified under limit {lim or '(unreadable)'} on this firmware ({_time_rule(mode_group)}). "
                                 f"Nothing of the time fields was sent. Already written by this call: {written or 'nothing'}")
            if lim in ("INNer", "OUTer") and len(timed) == 2:
                # the lower limit under INNer and OUTer applied only after an upper limit ABOVE it was in force: the upper one is written alone and read back first
                if float(vals["tupper"]) <= float(vals["tlower"]):
                    raise NotAllowed(f"{mode_group} tupper {vals['tupper']!r} is not above tlower {vals['tlower']!r}: under limit {lim} the lower limit was seen applied only after an "
                                     f"upper limit above it was set (tupper 2E-3 or 3E-3 over tlower 1E-7). Nothing of the time fields was sent. Already written by this call: {written or 'nothing'}")
                # the stored pair is read here, after this call's own limit write (it is the pair stored for the limit mode now in force): the upper limit first when it is above the stored
                # lower limit; for search INTerval the lower limit first otherwise (a down move); refused with nothing of the time fields written in any other case
                pair_first = self._pair_write_order(mode_group, vals, search=True, written=written)
                two_step = True
            elif lim in ("INNer", "OUTer") and len(timed) == 1:
                self._pair_order(mode_group, vals, lim, written)  # (tlower alone is refused above; a single tupper is judged against the stored tlower)
        inverted = [p for p in plan if (mode_group, p[0].key) in SEARCH_INVERTED]
        normal = [p for p in plan if p not in inverted]
        normal.sort(key=lambda p: p[0].key == "tlower")  # the upper time limit before the lower one (the lower limit under INNer and OUTer applied after it)
        batches = [normal]
        if two_step and pair_first == "tupper":
            batches = [[p for p in normal if p[0].key != "tlower"], [p for p in normal if p[0].key == "tlower"]]
        elif two_step:
            # a down move (search INTerval): the lower limit alone first, read back, then the rest including the upper limit
            batches = [[p for p in normal if p[0].key == "tlower"], [p for p in normal if p[0].key != "tlower"]]
        for bi, batch in enumerate(batches):
            if not batch:
                continue
            if bi == 1 and two_step and pair_first == "tlower":
                if applied.get("tlower") is not True:
                    # the upper limit is below the stored lower one: written over a lower limit that did not take, the unit would store it just above the lower limit (observed once, 9.01E-04 over 9.00E-04)
                    batch = [p for p in batch if p[0].key != "tupper"]
                    applied["tupper"] = None
                    notes.append(f"tupper was NOT sent: the lower limit written first did not read back as asked (applied: {applied.get('tlower')!r}), and an upper limit below the "
                                 "stored lower limit was stored just above the lower limit by the unit (observed once, 2026-12-10: 9.01E-04 over 9.00E-04)")
                    if not batch:
                        continue
            elif bi == 1:
                # the lower limit goes only against the upper limit the unit now reports (a clamped or ignored tupper is `applied` False, and the value read back is judged too)
                up_now = self._gread(mode_group, only={"tupper"}).get("tupper") if applied.get("tupper") is True else None
                if not isinstance(up_now, float) or up_now <= float(vals["tlower"]):
                    applied["tlower"] = None
                    seen = (f"the upper limit read back from the unit is {up_now!r}, not above the requested tlower {vals['tlower']!r}" if isinstance(up_now, float)
                            else f"the upper limit was not read (tupper applied: {applied.get('tupper')!r})")
                    notes.append(f"tlower was NOT sent: {seen}, and under this limit the lower limit was seen applied only after an upper limit above it was in force")
                    continue
            drag = "llevel" in vals and "hlevel" not in vals and mode_group in ("search.slope", "search.runt")
            h_before = self._gread(mode_group, only={"hlevel"}).get("hlevel") if drag else None
            a_, n_ = self._gapply_sources_first(mode_group, batch, {p[0].key: vals[p[0].key] for p in batch})
            applied.update(a_)
            notes += n_
            if drag:
                h_after = self._gread(mode_group, only={"hlevel"}).get("hlevel")
                if h_after != h_before:
                    notes.append(f"hlevel moved from {h_before!r} to {h_after!r} although it was not written: raising the lower level above the upper level "
                                 "drags the upper level along (observed 2026-12-10: `LLEVel 0.3` with both levels 0 left HLEVel at 0.3, and writing LLEVel 0 back did not "
                                 "bring it back); check both levels in `settings` and write the upper level back if it matters")
        for f, _cmd, _arg in inverted:
            pairs = SEARCH_INVERTED[(mode_group, f.key)]
            before = self._gread(mode_group, only={f.key})[f.key]
            self._gwrite([(f, _cmd, _arg)])
            after = self._gread(mode_group, only={f.key})[f.key]
            want = choose(vals[f.key], f.options, f.key)
            # the raw read-back is interpreted through the inversion (what the unit holds), then the driver's usual rule applies: the value
            # in force equals the request means applied, changed or not; unchanged and different means NOT applied
            ma = pairs.get(after, after)  # what the unit holds now, by the observed inversion
            if ma == want:
                applied[f.key] = True
                if before == after:
                    notes.append(f"{f.key}: {want} was already in force (raw read-back {after!r}, the inverted form, before and after the write)")
            elif before == after:
                applied[f.key] = False
                notes.append(f"{f.key}: NOT applied: the raw read-back {after!r} is unchanged and, read inverted, means {ma!r}, not {want!r}")
            else:
                applied[f.key] = None  # moved to the literal value written: the inversion seen on 2026-12-09 did not show; cannot tell
                notes.append(f"{f.key}: the raw read-back changed from {before!r} to {after!r}, the value as written: the inversion did not show, cannot tell")
            notes.append(f"{f.key}: the unit reports the OPPOSITE value for this field in this search mode (read back {after!r} after writing {want!r}; "
                         "observed 2026-12-09, cause unknown); the result shows the value as written and the raw read-back")
        return applied, notes

    # ----------------------------------------------------------------- math
    def math_config(self, function: int, settings: dict[str, Any] | None = None,
                    enabled: bool | None = None) -> dict:
        """Math function F1-F4: operation, sources, scale/position and the settings of the operation in
        force (FFT, filter, integrate, ...). Operator-specific fields are read and written only while the
        function is on and its operation matches (the filter frequency queries gave -200 otherwise)."""
        if isinstance(function, bool) or not isinstance(function, int) or function not in (1, 2, 3, 4):
            raise ValueError("function must be 1-4")
        n = function
        settings = dict(settings or {})
        g = group("function")
        want_op = settings.get("operation")
        cur_op = self.query(f":FUNC{n}:OPER?").strip()
        op = cur_op if want_op is None else choose(want_op, g.field("operation").options, "operation")
        def check_fields(keys, opname: str) -> None:
            for key in keys:
                for prefix, ops in MATH_OPERATIONS_WITH_FIELDS.items():
                    if key.startswith(prefix) and not any(opname.upper() == o.upper() or o.upper().startswith(opname.upper())
                                                          for o in ops):
                        raise ScopeError(f"{key} belongs to the {ops[0]} operation; function {n} has {opname}: set "
                                         "operation first")

        check_fields(settings, op)
        if want_op is not None and op.upper() not in {o.upper() for o in MATH_SET_OPERATIONS}:
            self._require_verified("math.operation.other_values")  # all 22 values of the guide were set: this stops only a value that is not one of them
        if n != 1 and "source1" in settings and _math_canon(op if want_op is not None else cur_op) != "ADD":
            # F2-F4: source1 was set under ADD only (2026-12-09 15:31:44-15:31:49); the other F2-F4 fields are limited by the index rows of the status table
            self._require_verified("math.source1.other_operation")
        plan = self._plan("function", settings, n)
        # an operation change together with any other field: the operation goes alone first, is read back, and the rest is
        # sent only against the operation then in force (an operation-specific field is never written under the old operation)
        split = want_op is not None and len(settings) > 1
        if plan:
            # the unit accepts and IGNORES these while the function is off (operation read back unchanged, 2026-12-09 13:27:17), so
            # nothing is sent: switch it on first (or in the same call)
            if not (self._b(f":FUNC{n}?") if enabled is None else bool(coerce_bool(enabled))):
                raise ScopeError(f"math function {n} is off: the unit ignores its settings while it is off, so nothing was sent. "
                                 "Switch it on (enabled=true, alone or in the same call) first")
            # source1 was set under ADD and FFT only, and judged on the operation IN FORCE (read just above): with an operation change
            # in the same call the requested one is checked here and the operation actually read back is checked again below
            gate_op = op if want_op is not None else cur_op
            if "source1" in settings and _math_canon(gate_op) not in ("ADD", "FFT"):
                self._require_verified("math.source1.other_operation")
            if MATH_ADD_ONLY_FIELDS & set(settings) and _math_canon(gate_op) != "ADD":
                self._require_verified("math.generic.other_operation")  # invert, position, scale, source2 and label were set under ADD only (2026-12-10)
            fgate = {"filter_lfrequency": "LPASs", "filter_hfrequency": "BPASs"}  # the filter type each frequency setter was set under
            if any(k in settings for k in fgate):
                if enabled is not None or want_op is not None or "filter_type" in settings:
                    raise NotAllowed("a filter frequency is sent only against the filter type read just before: it cannot be combined with a function "
                                     "switch, an operation change or a filter type change in the same call (set those first); nothing was sent")
                ftype_now = canon_reply(self.query(f":FUNC{n}:FILT:TYP?"), tuple(g.field("filter_type").options))
                if any(k in settings and ftype_now != need for k, need in fgate.items()):
                    self._require_verified("math.filter_frequency.other_type")
        if enabled is not None:
            self._require_verified("math.enable")
            self._require_verified("math.enable.other_function")  # F2-F4 on and off: 2026-12-09 15:31:44-15:31:49
            self.write(f":FUNC{n} {onoff(bool(coerce_bool(enabled)))}")
            if plan and bool(coerce_bool(enabled)) and not self._b(f":FUNC{n}?"):
                # the settings were judged on `enabled`; the unit ignores them while the function is off: read the switch back first
                raise ScopeError(f"math function {n} does not read ON after this call's switch: its settings were not sent (the unit ignores them while "
                                 f"the function is off). Already written by this call: :FUNC{n} ON")
        if split:
            # operation alone first, read it back, then the rest against the operation the unit reports
            applied, anotes = self._gapply("function", [p for p in plan if p[0].key == "operation"],
                                           {"operation": settings["operation"]}, n)
            now_op = self.query(f":FUNC{n}:OPER?").strip()
            rest = {k: v for k, v in settings.items() if k != "operation"}
            check_fields(rest, now_op)
            if "source1" in rest and _math_canon(now_op) not in (("ADD", "FFT") if n == 1 else ("ADD",)):  # F2-F4: ADD only was observed
                try:
                    self._require_verified("math.source1.other_operation")
                except NotAllowed as e:
                    # the operation (and an `enabled` write, if there was one) WAS written: say so, the refusal alone reads as if nothing was sent
                    raise NotAllowed(f"{e} The operation write WAS sent: {op} was written and the unit now reports {now_op}; "
                                     "source1 and the other settings of this call were not sent (an `enabled` write of this call, "
                                     "if there was one, had already gone out).") from e
            if MATH_ADD_ONLY_FIELDS & set(rest) and _math_canon(now_op) != "ADD":
                try:
                    self._require_verified("math.generic.other_operation")
                except NotAllowed as e:
                    raise NotAllowed(f"{e} The operation write WAS sent: {op} was written and the unit now reports {now_op}; the other settings of "
                                     "this call were not sent (an `enabled` write of this call, if there was one, had already gone out).") from e
            a2, n2 = self._gapply("function", [p for p in plan if p[0].key != "operation"], rest, n)
            applied.update(a2)
            anotes = anotes + n2
        else:
            applied, anotes = self._gapply("function", plan, settings, n) if plan else ({}, [])
        on = self._b(f":FUNC{n}?")
        op_now = self.query(f":FUNC{n}:OPER?").strip()
        # What is read follows the operation IN FORCE and only what was observed under it (one unit, 2026-12-09, F1 ON):
        #   every operation: operation, source1, source2, position, scale, label, label text (each operation keeps its own source1);
        #   `invert` only under ADD, SUBTract, MULTiply and DIVision (silent, -200 and no reply, under the other 18 operations);
        #   FFT with the function on: the fft_* fields; FILTer with the function on: filter_type, filter_lfrequency, and filter_hfrequency
        #   only under BPASs and BREJect. With the function OFF only ADD was observed answering the generic fields: any other operation
        #   reads the operation alone. Operation-specific fields of the other operations were never read (TODO-VERIFY).
        canon = _math_canon(op_now)
        keep = {"operation"}
        if canon == "ADD" or on:
            keep |= (MATH_GENERIC_FIELDS - {"invert"}) | {"source1", "label", "label_text"}
            if canon in MATH_INVERT_OPS:
                keep.add("invert")
        prefix_ok = MATH_OP_PREFIX.get(canon) if on else None
        f2_4_unread = n != 1 and on and canon in MATH_OP_PREFIX and canon not in MATH_F2_4_READ_OPS
        if n != 1 and canon not in MATH_F2_4_READ_OPS:
            prefix_ok = None  # F2-F4 were read under FFT and FILTer only (2026-12-10): the other operations' fields were read on F1 alone
        skip = {f.key for f in g.fields if f.key not in keep and not (prefix_ok and f.key.startswith(prefix_ok))}
        if n != 1 and prefix_ok == "fft_":
            skip |= MATH_F2_4_FFT_UNREAD  # the FFT fields read on F2-F4 were the fifteen without HSCale and LOAD
        if canon == "FILTer" and on:
            skip.discard("filter_hfrequency")
            ftype = self.query(f":FUNC{n}:FILT:TYP?").strip()
            if canon_reply(ftype, tuple(g.field("filter_type").options)) not in ("BPASs", "BREJect"):
                skip.add("filter_hfrequency")  # answers under BPASs and BREJect only (-200 and no reply under LPASs and HPASs)
        out = {"function": n, "enabled": on, "operation": op_now,
               "settings": self._gread("function", n, skip=skip)}
        if skip:
            out["not_read"] = sorted(skip)
        notes_m: list[str] = []
        if on and canon not in MATH_INVERT_OPS and canon:
            notes_m.append(f"invert is not read under {op_now}: the unit answers no reply and -200 under every operation except ADD, SUBTract, "
                           "MULTiply and DIVision (the unit stayed alive, 2026-12-09)")
        if not on and canon != "ADD":
            notes_m.append(f"with the function off only the operation is read under {op_now or 'this operation'} (the other fields were observed with "
                           "the function on)")
        if on and canon not in MATH_OP_PREFIX and canon != "ADD" and canon:
            notes_m.append("the operation-specific fields of this operation were never read on this unit (TODO-VERIFY)")
        if f2_4_unread:
            notes_m.append(f"not read back: the {canon} fields of function {n}: they were read on F1 only (2026-12-09 and 2026-12-10), never on F2-F4 (only the FFT and filter fields "
                           "and the generic fields under ADD were read there), so a setting of them cannot be confirmed here")
        if n != 1 and prefix_ok == "fft_":
            notes_m.append("not read back on F2-F4: fft_hscale and fft_load (read on F1 only)")
        if "fft_autoset" in settings:
            notes_m.append("fft_autoset changes the span, the centre frequency and the reference level (observed 2026-12-09 15:30:50: span 5.00E+08, "
                           "centre 9.54E+02, reference level +14 after an autoset that found span 5.00E+06, centre 2.00E+06, level -13): read them "
                           "in `settings` and restore span before centre")
        if notes_m:
            out["notes"] = notes_m
        merge_applied(out, applied, anotes)
        return out

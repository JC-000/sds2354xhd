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

from .decode_results import PARSERS, PROTOCOL_NOTES, can_wrong_signal_shape, cut_warnings, parse_uart_result  # noqa: F401  (parse_uart_result is re-exported)
from .errors import NotAllowed, ScopeError
from .groups import GroupMixin, coerce_bool, group, source_name
from .scpi import canon_reply, choose, onoff, parse_int
from .status import DECODE_RESULT_FORMATS, MATH_SET_OPERATIONS, PARTNER_SOURCES, TIME_LIMIT_OBSERVED

TRIGGER_TYPES = ("EDGE", "PULSe", "SLOPe", "INTerval", "PATTern", "RUNT", "WINDow", "DROPout", "VIDeo",
                 "QUALified", "NEDGe", "DELay", "SHOLd", "IIC", "SPI", "UART", "LIN", "CAN", "FLEXray",
                 "CANFd", "IIS", "SENT")
MATH_GENERIC_FIELDS = frozenset({"invert", "label", "label_text", "position", "scale", "source2"})
MATH_INVERT_OPS = ("ADD", "SUBTract", "MULTiply", "DIVision")  # the operations under which INVert? answers (the rest: -200, no reply)


def _math_canon(op: str) -> str:
    """Canonical spelling of a math operation (the reply or the request), or the text itself if unknown."""
    return canon_reply(op, tuple(group("function").field("operation").options))


PULSE_LIMITS = ("LESSthan", "GREATerthan", "INNer", "OUTer")
DECODE_PROTOCOLS = ("IIC", "SPI", "UART", "CAN", "LIN", "FLEXray", "CANFd", "IIS", "M1553", "SENT", "MANChester")
DECODE_FORMATS = ("BINary", "DECimal", "HEX", "ASCii")


def _bus(bus: int) -> int:
    if bus not in (1, 2) or isinstance(bus, bool):
        raise ValueError(f"decode bus must be 1 or 2, not {bus!r}")
    return bus


def merge_applied(out: dict, applied: dict, notes: list[str]) -> None:
    """Put the per-setting `applied` flags (and the notes that explain a False) into a tool result."""
    if applied:
        out["applied_detail"] = applied
        out["applied"] = False if any(v is False for v in applied.values()) else True
    if notes:
        out.setdefault("notes", []).extend(notes)


class SurfaceMixin(GroupMixin):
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
        sent_type = want != cur
        if sent_type:
            self.write(f":TRIG:TYPE {want}")
            now = canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES)
            if now != want:
                raise ScopeError(f"asked for trigger type {want}, the scope reports {now}")
        pre_applied: dict[str, Any] = {}
        pre_notes: list[str] = []
        gsettings: dict[str, Any] = dict(settings or {})
        sent_say = " The `:TRIG:TYPE` write WAS sent." if sent_type else " Nothing was sent."
        if partner is not None:
            # two-source triggers silently ignore a source equal to the partner source: refuse that before sending, and write the
            # two in an order that never passes through an equal pair
            pg = group(gname)
            have = {k: source_name(self.query(pg.header(pg.field(k)) + "?").strip()) for k in partner}
            final = {k: (source_name(gsettings[k]) if k in gsettings else have[k]) for k in partner}
            a, b = partner
            if final[a] == final[b]:
                other = b if a in gsettings else a
                raise ScopeError(f"{gname}: {a if a in gsettings else b} {final[a if a in gsettings else b]} equals the partner source {other} "
                                 f"({final[other]}): the unit accepts that without error and ignores it, so it is refused. Move the other source "
                                 f"first.{sent_say}")
            if a in gsettings and b in gsettings:
                if final[a] == have[b] and final[b] == have[a]:
                    raise ScopeError(f"{gname}: swapping {a} and {b} would pass through an equal pair, which the unit ignores; use a third "
                                     f"source in between.{sent_say}")
                first = b if final[a] == have[b] else a
                plan.sort(key=lambda p: p[0].key != first if p[0].key in partner else False)
        tl_keys = [k for k in gsettings if (gname, k) in TIME_LIMIT_OBSERVED]
        if tl_keys:
            # a time limit applies only under some limit modes: judge it on the limit the unit reports after any limit write of this call
            if "limit" in gsettings:
                a_, n_ = self._gapply(gname, [p for p in plan if p[0].key == "limit"], {"limit": gsettings["limit"]})
                pre_applied.update(a_)
                pre_notes += n_
                plan = [p for p in plan if p[0].key != "limit"]
                del gsettings["limit"]
                sent_say = " The limit write WAS sent." + (" So was the `:TRIG:TYPE` write." if sent_type else "")
            lg = group(gname)
            lim = canon_reply(self.query(lg.header(lg.field("limit")) + "?"), PULSE_LIMITS)
            for k in tl_keys:
                ok = TIME_LIMIT_OBSERVED[(gname, k)]
                if lim not in ok:
                    raise NotAllowed(f"{gname} {k}: unverified under limit {lim or '(unreadable)'} on this firmware: it was seen applied only under "
                                     f"{', '.join(ok)} (the unit accepts it without error and ignores it under some other limits). Set the limit "
                                     f"first.{sent_say} Nothing else of this call was sent.")
            plan.sort(key=lambda p: p[0].key == "tlower")  # the upper limit before the lower one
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
            a2, n2 = self._gapply(gname, [p for p in plan if p[0].key != "limit"], rest)
            applied.update(a2)
            anotes = anotes + n2
        else:
            applied, anotes = self._gapply(gname, plan, gsettings) if plan else ({}, [])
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
                                    "no error), so the value is NOT confirmed. Observed 2026-12-09: it fires on that value of the selected line (TTYPe) "
                                    "and not on another"]
        out: dict[str, Any] = {"type": want, "mode": self.query(":TRIG:MODE?").strip(),
                               "status": self.trigger_status(), "settings": self._gread(gname)}
        notes = self._gcheck(gname, settings or {}, out["settings"]) + anotes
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
                # the CAN signal type was read only on bus 1 with decode on
                skip = {"signal"} if proto == "CAN" and (n != 1 or not out["enabled"]) else None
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
        cannot be combined with any of them. Bus 2 also needs bus 1 ON. `list_view` selects the event list: OFF, D1, D2."""
        n = _bus(bus)
        cur_proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        proto = cur_proto if protocol is None else choose(protocol, DECODE_PROTOCOLS + ("A429", "USB20"), "decode protocol")
        bus_values: dict[str, Any] = {}
        if protocol is not None:
            bus_values["protocol"] = proto
        if format is not None:
            bus_values["format"] = format
        if protocol is not None and n == 2 and proto not in ("IIC", "SPI"):
            self._require_verified("decode.protocol.bus2.other_values")  # bus 2 was set to SPI and back to IIC only (15:40:41)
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
        if n == 2 and (enabled is not None or protocol is not None):
            # bus 2 on, protocol SPI and IIC, off were observed with decode ON and bus 1 ON (2026-12-09 15:40:40-15:40:41)
            if not (decode_after and self._b(":DEC:BUS1?")):
                self._require_verified("decode.bus2.other_state")
        if enabled is not None:
            self._require_verified("decode.enable")
            if n != 1:
                self._require_verified("decode.enable.other_bus")  # bus 2 on and off: 15:40:40-15:40:41
        if list_view is not None:
            self._require_verified("decode.list_view")
            if lv == "D2":
                self._require_verified("decode.list_view.d2")  # D1 and OFF were set, D2 never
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
            b1_ok = self._b(":DEC:BUS1?") if n == 2 else True
            if not (dec_ok and bus_ok and b1_ok):
                try:
                    self._require_verified("decode.settings.other_state" if not (dec_ok and bus_ok) else "decode.bus2.other_state")
                except NotAllowed as e:
                    raise NotAllowed(f"{e} Read after this call's own switches: decode {'ON' if dec_ok else 'OFF'}"
                                     f"{', bus ' + str(n) + (' ON' if bus_ok else ' OFF') if with_bus else ''}"
                                     f"{'' if n == 1 else ', bus 1 ' + ('ON' if b1_ok else 'OFF')}. Already written by this call: "
                                     f"{', '.join(written) or 'nothing'}; {unsent} not sent.") from e
        if enabled is not None and enabled and not was_on:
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
        if enabled is not None and not enabled and was_on:
            self.write(f":DEC:BUS{n} OFF")
        if list_view is not None:
            reread_switches(True, "the list view was")  # the list view was observed with decode ON and bus 1 ON only
            self.write(f":DEC:LIST {lv}")
        st = self.decode_state()
        merge_applied(st, applied, anotes)
        if proto == "UART" and settings and ({"rxthreshold", "txthreshold"} & set(settings)):
            st.setdefault("notes", []).append(
                "UART thresholds: on the one unit observed (2026-12-09, bus 1, both sources C1) setting the rx threshold also changed "
                "the tx threshold (both read 1.65 afterwards); check both values in `settings`")
        if enabled or decode_enabled or protocol is not None:
            st["note"] = ("measured on this unit: switching decode and a bus on and the protocol to UART rewrote the decode "
                          "thresholds from 0.2 V to 0.041 V on an open input, and switching back did not undo it (cause unknown, "
                          "it looks like an automatic threshold); the thresholds in `settings` are the values read back now. "
                          "Decode threshold setters are ignored while decode is off")
        return st

    def decode_result(self, bus: int, max_chars: int = 4000) -> dict:
        """The decoded frames of a bus: the raw reply in `result` and, when it has the shape observed, the parsed records under a key named
        for the protocol (`uart`, `iic`, `spi`, `lin`, `can`, `iis`, `manchester`, `sent`; see `decode_results.py` for each shape).

        Asked for only in the state the result was observed in (2026-12-09, one unit, real frames): bus 1, decode on, the bus on, the
        protocol UART (number format ASCii) or IIC, SPI, LIN, CAN, I2S, Manchester or SENT (HEX), every analog source of the protocol a
        channel that is on, and the acquisition STOPPED (this method does not stop it). Each of those is read from the unit right before the
        query. With decode off the unit answered an empty table, `i2c,address,data;` (2026-12-09 15:08:07): meaningless, so the tool reports
        decode as off instead. For CAN the signal type (`CANH` or `CANL`) is read too and returned as `can_signal`.

        CUT RESULTS: a frame that runs past the right edge of the screen is not returned whole. Where the evidence shows how that looks the
        result carries `frame_cut_suspected` and a `warnings` entry for IIC only (the reply has no closing `;`; the cut reply was the address only).
        For CAN, UART, SPI and I2S no cut reply was ever seen (the `1,0x7F` after a complete CAN record, returned as `trailing_text`, is not shown to
        be a cut frame), and the LIN, Manchester and SENT replies end without a `;` even when complete: for those a cut result CANNOT be detected from
        the reply, so put the whole frame on the screen (a slower timebase) before trusting a short result."""
        n = _bus(bus)
        self._require_verified("query.decode_result")
        if n != 1:
            self._require_verified("query.decode_result.other_bus")  # only bus 1 was queried
        if not self._b(":DEC?"):
            raise NotAllowed("decode is switched off: its result was not queried (with decode off the unit answers an empty "
                             "table, which says nothing about the bus). Switch decode on with sds_decode first")
        if not self._b(f":DEC:BUS{n}?"):
            raise NotAllowed(f"decode bus {n} is off: switch it on first")
        proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        if proto not in DECODE_PROTOCOLS:
            raise ScopeError(f"decode bus {n} has protocol {proto!r}")
        if proto not in DECODE_RESULT_FORMATS:
            self._require_verified("query.decode_result.other_protocol")  # FlexRay, CAN FD and MIL-STD-1553 were never queried
        fmt = canon_reply(self.query(f":DEC:BUS{n}:FORM?"), DECODE_FORMATS)
        if fmt != DECODE_RESULT_FORMATS.get(proto):
            self._require_verified("query.decode_result.other_format")  # each protocol was queried in one number format only
        g = group(f"decode.{proto.lower()}")
        for f in g.fields:
            if f.kind == "s" and f.readable:
                src = self.query(g.header(f, n) + "?").strip()
                if src.upper().startswith("C") and not self._source_on(src):
                    raise NotAllowed(f"decode bus {n} reads {src} ({f.key}), which is off: switch it on first")
        can_signal = None
        if proto == "CAN":
            can_signal = canon_reply(self.query(g.header(g.field("signal"), n) + "?"), ("CANH", "CANL"))
            if can_signal not in ("CANH", "CANL"):
                self._require_verified("query.decode_result.can_signal")
        if self.trigger_status().strip().lower() not in ("stop", "fstop"):
            # observed with the acquisition stopped only; this method does not stop it
            self._require_verified("query.decode_result.running")
        text = self.query(f":DEC:BUS{n}:RES?", timeout=10.0)
        out: dict[str, Any] = {"bus": n, "protocol": proto, "format": fmt, "result": text[:max_chars], "truncated": len(text) > max_chars,
                               "length": len(text)}
        if can_signal is not None:
            out["can_signal"] = can_signal
        key, parser = PARSERS[proto] if proto in PARSERS else (proto.lower(), lambda _t: None)
        parsed = parser(text) if len(text) <= max_chars else None
        notes: list[str] = []
        if parsed is not None:
            out[key] = parsed
        else:
            notes.append(f"`{key}` is absent: the reply is not (or is too long to be checked as) a shape observed on one unit on 2026-12-09 "
                         f"for {proto}; the raw text is in `result`")
            if proto == "CAN" and can_wrong_signal_shape(text):
                notes.append(f"this reply has the shape the unit gave on 2026-12-09 when the CAN signal type did not match the wire (id 0x000, length 0, no data, "
                             f"ack `no`): the signal type reads {can_signal}; if the dominant level on the wire is the other one, set the signal type "
                             "(CANH = dominant HIGH, CANL = dominant LOW) and read again. It is NOT returned as a decoded record")
        warnings = cut_warnings(proto, text)
        if warnings:
            out["frame_cut_suspected"] = True
            out["warnings"] = warnings
        if proto in PROTOCOL_NOTES:
            notes.append(PROTOCOL_NOTES[proto])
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
                if "tlower" in mode_vals or "tupper" in mode_vals:
                    # the time fields were seen applied under limit LESSthan only: judged BEFORE any write of this call, on the limit of the
                    # call or, without one, the limit read now. With a mode change or switch-on and no limit in the call that limit is not
                    # known yet: `_search_apply` judges it after those writes and its refusal lists what was already written
                    lg = group(mode_group)
                    if "limit" in mode_vals:
                        lim = canon_reply(choose(mode_vals["limit"], lg.field("limit").options, "limit"), PULSE_LIMITS)
                    elif enabled is None and "mode" not in settings:
                        lim = canon_reply(self.query(lg.header(lg.field("limit")) + "?"), PULSE_LIMITS)
                    else:
                        lim = None  # a mode change or switch-on without a limit: not known before sending, judged after those writes, which the refusal lists
                    if lim is not None and lim != "LESSthan":
                        raise NotAllowed(f"{mode_group} time fields: unverified under limit {lim or '(unreadable)'} on this firmware: they were seen applied "
                                         "under LESSthan only (2026-12-09 15:32-15:33). Nothing was sent")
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
                out["applied"] = False if any(v is False for v in out["applied_detail"].values()) else True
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
            if lim != "LESSthan":
                raise NotAllowed(f"{mode_group} {', '.join(p[0].key for p in timed)}: unverified under limit {lim or '(unreadable)'} on this firmware: the time "
                                 "fields were seen applied under LESSthan only (2026-12-09 15:32-15:33). Nothing of the time fields was sent. "
                                 f"Already written by this call: {written or 'nothing'}")
        inverted = [p for p in plan if (mode_group, p[0].key) in SEARCH_INVERTED]
        normal = [p for p in plan if p not in inverted]
        if normal:
            a_, n_ = self._gapply(mode_group, normal, {p[0].key: vals[p[0].key] for p in normal})
            applied.update(a_)
            notes += n_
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
        if function not in (1, 2, 3, 4) or isinstance(function, bool):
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
            self._require_verified("math.operation.other_values")  # only ADD, FFT and FILTer were ever set
        if n != 1 and settings:
            # F2-F4 were observed with the function ON: operation ADD (a same-value write) and source1 C2 then C1 under ADD, nothing else
            # (2026-12-09 15:31:44-15:31:49); every other setting of F2-F4 was never sent
            other = set(settings) - {"operation", "source1"}
            # the operation is written only as ADD over an operation that already READS ADD (each of F2-F4 read `OPER? ADD` before `OPER ADD`)
            if other or (want_op is not None and (_math_canon(op) != "ADD" or _math_canon(cur_op) != "ADD")) or \
                    ("source1" in settings and _math_canon(op if want_op is not None else cur_op) != "ADD"):
                self._require_verified("math.function2to4.other_settings")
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
        prefix_ok = {"FFT": "fft_", "FILTer": "filter_"}.get(canon) if on else None
        skip = {f.key for f in g.fields if f.key not in keep and not (prefix_ok and f.key.startswith(prefix_ok))}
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
        if on and canon not in ("ADD", "FFT", "FILTer") and canon:
            notes_m.append("the operation-specific fields of this operation were never read on this unit (TODO-VERIFY)")
        if "fft_autoset" in settings:
            notes_m.append("fft_autoset changes the span, the centre frequency and the reference level (observed 2026-12-09 15:30:50: span 5.00E+08, "
                           "centre 9.54E+02, reference level +14 after an autoset that found span 5.00E+06, centre 2.00E+06, level -13): read them "
                           "in `settings` and restore span before centre")
        if notes_m:
            out["notes"] = notes_m
        merge_applied(out, applied, anotes)
        return out

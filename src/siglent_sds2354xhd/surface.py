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

from .errors import NotAllowed, ScopeError
from .groups import GroupMixin, coerce_bool, group
from .scpi import canon_reply, choose, onoff
from .status import MATH_SET_OPERATIONS

TRIGGER_TYPES = ("EDGE", "PULSe", "SLOPe", "INTerval", "PATTern", "RUNT", "WINDow", "DROPout", "VIDeo",
                 "QUALified", "NEDGe", "DELay", "SHOLd", "IIC", "SPI", "UART", "LIN", "CAN", "FLEXray",
                 "CANFd", "IIS", "SENT")
MATH_GENERIC_FIELDS = frozenset({"invert", "label", "label_text", "position", "scale", "source2"})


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


_UART_HEADER = re.compile(r"uart,(rx|tx),(rx|tx)_err")
_UART_CHAR = re.compile(r"([^,;\s]),")


def parse_uart_result(text: str) -> dict[str, Any] | None:
    """The UART decode result in the one shape observed (one unit, 2026-12-09, "SDS2" at 9600 8N1):
    `uart,rx,rx_err;\\nS,;\\nD,;...\\nuart,tx,tx_err;\\n...`, one `<char>,;` record per character (empty error field). Returns
    `{"rx": [chars], "tx": [chars], "rx_text": str, "tx_text": str}` or None for anything else (another shape, a longer token, a
    non-empty error field, a missing channel): the caller then returns the raw text."""
    records = text.split(";")
    if not records or records[-1].strip():
        return None  # the observed text ends with `;`: a last record without it is cut off or another shape
    records.pop()
    chans: dict[str, list[str]] = {}
    cur: str | None = None
    for rec in records:
        rec = rec.lstrip("\r\n")
        h = _UART_HEADER.fullmatch(rec)
        if h:
            if h.group(1) != h.group(2) or h.group(1) in chans or (h.group(1) == "tx" and "rx" not in chans):
                return None
            cur = h.group(1)
            chans[cur] = []
            continue
        c = _UART_CHAR.fullmatch(rec)
        if cur is None or not c:
            return None
        chans[cur].append(c.group(1))
    if list(chans) != ["rx", "tx"]:
        return None
    return {"rx": chans["rx"], "tx": chans["tx"], "rx_text": "".join(chans["rx"]), "tx_text": "".join(chans["tx"])}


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
        if want != cur:
            self.write(f":TRIG:TYPE {want}")
            now = canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES)
            if now != want:
                raise ScopeError(f"asked for trigger type {want}, the scope reports {now}")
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
            applied, anotes = self._gapply(gname, plan, settings or {}) if plan else ({}, [])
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
                bus["settings"] = self._gread(f"decode.{proto.lower()}", n)
            out["buses"].append(bus)
        return out

    def decode_config(self, bus: int, *, enabled: bool | None = None, protocol: str | None = None,
                      format: str | None = None, settings: dict[str, Any] | None = None,
                      list_view: str | None = None, decode_enabled: bool | None = None) -> dict:
        """Configure one decode bus: on/off, protocol, number format and the protocol's settings. The
        protocol of the settings is `protocol` if given, else the bus's current one; settings need the bus
        on (it is switched on first when `enabled` is true). `list_view` selects the event list: OFF, D1, D2."""
        n = _bus(bus)
        cur_proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        proto = cur_proto if protocol is None else choose(protocol, DECODE_PROTOCOLS, "decode protocol")
        bus_values: dict[str, Any] = {}
        if protocol is not None:
            bus_values["protocol"] = proto
        if format is not None:
            bus_values["format"] = format
        if protocol is not None and proto not in ("UART", "IIC"):
            self._require_verified("decode.protocol.other_values")  # UART and IIC (the restore) were exercised, nothing else
        bus_plan = self._plan("decode.bus", bus_values, n)
        proto_plan = self._plan(f"decode.{proto.lower()}", settings, n) if settings else []
        if list_view is not None:
            lv = choose(list_view, ("OFF", "D1", "D2"), "list view")
        was_on = self._b(f":DEC:BUS{n}?")
        will_be_on = was_on if enabled is None else bool(coerce_bool(enabled))
        if proto_plan and not will_be_on:
            raise ScopeError(f"decode bus {n} is off: switch it on (enabled=true) before configuring its protocol")
        if enabled is not None:
            self._require_verified("decode.enable")
            if n != 1:
                self._require_verified("decode.enable.other_bus")  # verified for bus 1 only
        if list_view is not None:
            self._require_verified("decode.list_view")
            if lv == "D2":
                self._require_verified("decode.list_view.d2")  # D1 and OFF were set, D2 never
            # observed with decode ON and bus 1 ON; judged on the state AFTER this call's own switches
            decode_after = bool(coerce_bool(decode_enabled)) if decode_enabled is not None else self._b(":DEC?")
            if not (decode_after and will_be_on and n == 1):
                self._require_verified("decode.list_view.other_state")
        if decode_enabled is not None:
            self._require_verified("decode.enable")
            self.write(f":DEC {onoff(bool(coerce_bool(decode_enabled)))}")
        if enabled is not None and enabled and not was_on:
            self.write(f":DEC:BUS{n} ON")
        applied: dict[str, Any] = {}
        anotes: list[str] = []
        for gname_, plan_, vals_ in (("decode.bus", bus_plan, bus_values), (f"decode.{proto.lower()}", proto_plan, settings or {})):
            if plan_:
                a_, n_ = self._gapply(gname_, plan_, vals_, n)
                applied.update(a_)
                anotes += n_
        if enabled is not None and not enabled and was_on:
            self.write(f":DEC:BUS{n} OFF")
        if list_view is not None:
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
        """The decoded frames of a bus. Asked for only while decode is on, the bus is on, it has a
        protocol and every analog source of its protocol is a channel that is on (with decode off the unit answered an empty table,
        `i2c,address,data;`, 2026-12-09 15:08:07: meaningless, so the tool reports decode as off instead)."""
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
        if proto != "UART":
            self._require_verified("query.decode_result.other_protocol")  # only UART was queried
        fmt = canon_reply(self.query(f":DEC:BUS{n}:FORM?"), DECODE_FORMATS)
        if fmt != "ASCii":
            self._require_verified("query.decode_result.other_format")  # only ASCii was queried
        g = group(f"decode.{proto.lower()}")
        for f in g.fields:
            if f.kind == "s" and f.readable:
                src = self.query(g.header(f, n) + "?").strip()
                if src.upper().startswith("C") and not self._source_on(src):
                    raise NotAllowed(f"decode bus {n} reads {src} ({f.key}), which is off: switch it on first")
        if self.trigger_status().strip().lower() not in ("stop", "fstop"):
            # observed with the acquisition stopped only; this method does not stop it
            self._require_verified("query.decode_result.running")
        text = self.query(f":DEC:BUS{n}:RES?", timeout=10.0)
        out: dict[str, Any] = {"bus": n, "protocol": proto, "result": text[:max_chars], "truncated": len(text) > max_chars,
                               "length": len(text)}
        parsed = parse_uart_result(text) if len(text) <= max_chars else None
        if parsed is not None:
            out["uart"] = parsed
        else:
            out["notes"] = ["`uart` is absent: the reply is not (or is too long to be checked as) the shape observed once, one unit, "
                            "2026-12-09 (`uart,rx,rx_err;` and `uart,tx,tx_err;` blocks, one `<char>,;` record per character); "
                            "the raw text is in `result`"]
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
        plan = self._plan(gname, settings)
        if area == "mask_test" and settings and "operate" in settings:
            # :MTESt:OPERate was observed with the mask test already ON (a mask made at the panel); not with it off, not with it
            # switched on in the same call
            # and alone: with other mask test settings in the call the writes would go out in spec order, TYPE/SOURce after OPERate
            if enabled is not None or set(settings) != {"operate"} or not self._b(":MTES?"):
                self._require_verified("mask_test.operate.other_state")
        if enabled is not None:
            if on_cmd is None:
                raise ValueError(f"{area} has no on/off switch")
            self._require_verified(f"{area}.enable")
            self.write(f"{on_cmd} {onoff(bool(coerce_bool(enabled)))}")
        applied, anotes = self._gapply(gname, plan, settings or {}) if plan else ({}, [])
        on = self._b(f"{on_cmd}?") if on_cmd else None
        out: dict[str, Any] = {"area": area}
        merge_applied(out, applied, anotes)
        if on is not None:
            out["enabled"] = on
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
            if mode in ("EDGE", "SLOPe", "PULSe", "INTerval", "RUNT"):
                out["mode_settings"] = self._gread(f"search.{mode.lower()}")
        return out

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
        if enabled is not None:
            self._require_verified("math.enable")
            if n != 1:
                self._require_verified("math.enable.other_function")  # verified for F1 only
            self.write(f":FUNC{n} {onoff(bool(coerce_bool(enabled)))}")
        if split:
            # operation alone first, read it back, then the rest against the operation the unit reports
            applied, anotes = self._gapply("function", [p for p in plan if p[0].key == "operation"],
                                           {"operation": settings["operation"]}, n)
            now_op = self.query(f":FUNC{n}:OPER?").strip()
            rest = {k: v for k, v in settings.items() if k != "operation"}
            check_fields(rest, now_op)
            if "source1" in rest and _math_canon(now_op) not in ("ADD", "FFT"):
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
        # What is read follows the operation IN FORCE (on or off alike) and only what was observed under it:
        #   ADD: the generic fields (all answered, many times); FFT: operation, source1, label, label text (13:57:06) and, with the
        #   function on, the fft_* fields; INVert? under FFT got no reply and -200 (2026-12-09 13:27:37), position, scale and source2
        #   were never asked under FFT (TODO-VERIFY); FILTer: operation and, with the function on, filter_*; any other operation: operation.
        canon = _math_canon(op_now)
        keep = {"operation"}
        if canon == "ADD":
            keep |= MATH_GENERIC_FIELDS | {"source1", "label", "label_text"}
        elif canon == "FFT" and on:
            keep |= {"source1", "label", "label_text"}
        prefix_ok = {"FFT": "fft_", "FILTer": "filter_"}.get(canon) if on else None
        skip = {f.key for f in g.fields if f.key not in keep and not (prefix_ok and f.key.startswith(prefix_ok))}
        out = {"function": n, "enabled": on, "operation": op_now,
               "settings": self._gread("function", n, skip=skip)}
        if skip:
            out["not_read"] = sorted(skip)
        if canon == "FFT":
            out["notes"] = ["under FFT only the operation, source1, label and label text (and the fft_* fields, with the function on) are "
                            "read: `:FUNCtion1:INVert?` got no reply and -200 under FFT (one unit, 2026-12-09, the unit stayed alive); "
                            "position, scale and source2 are not read because nothing shows they exist under FFT (TODO-VERIFY)"
                            + ("" if on else "; with the function off only the operation is read (the rest was observed with it on)")]
        elif canon != "ADD":
            out["notes"] = [f"under {op_now or 'this operation'} only the operation" + (" and the filter_* fields" if prefix_ok == "filter_" else "")
                            + " are read: the other fields were observed under operation ADD only (TODO-VERIFY)"]
        merge_applied(out, applied, anotes)
        return out

"""The wider instrument surface as typed driver methods (mixed into `Scope`): trigger types, serial
decode, and the other subsystems that follow. Settings come from the guide-derived field tables in
`specs.py`; the engine is `groups.py`.

Safety rule of this firmware (docs/safety.md): a cursor value query with cursors off hung the whole instrument
(handled in `Scope.query`, on every path). Other value, result or mode-specific queries for a feature that is off,
or in another mode, were mostly never tried, so every method here reads a known-safe state query first (the on/off
or mode selector the matrix shows answered) and only then asks for anything that depends on it: an automatic
precaution, not a finding (five such queries were tried and did not hang).
"""

from __future__ import annotations

from typing import Any

from .errors import NotAllowed, ScopeError
from .groups import GroupMixin, coerce_bool, group
from .scpi import canon_reply, choose, onoff

TRIGGER_TYPES = ("EDGE", "PULSe", "SLOPe", "INTerval", "PATTern", "RUNT", "WINDow", "DROPout", "VIDeo",
                 "QUALified", "NEDGe", "DELay", "SHOLd", "IIC", "SPI", "UART", "LIN", "CAN", "FLEXray",
                 "CANFd", "IIS", "SENT")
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
        if want != cur:
            self.write(f":TRIG:TYPE {want}")
            now = canon_reply(self.query(":TRIG:TYPE?"), TRIGGER_TYPES)
            if now != want:
                raise ScopeError(f"asked for trigger type {want}, the scope reports {now}")
        applied, anotes = self._gapply(gname, plan, settings or {}) if plan else ({}, [])
        out: dict[str, Any] = {"type": want, "mode": self.query(":TRIG:MODE?").strip(),
                               "status": self.trigger_status(), "settings": self._gread(gname)}
        notes = self._gcheck(gname, settings or {}, out["settings"]) + anotes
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
        if enabled or decode_enabled or protocol is not None:
            st["note"] = ("measured on this unit: switching decode and a bus on and the protocol to UART rewrote the decode "
                          "thresholds from 0.2 V to 0.041 V on an open input, and switching back did not undo it (cause unknown, "
                          "it looks like an automatic threshold); the thresholds in `settings` are the values read back now. "
                          "Decode threshold setters are ignored while decode is off")
        return st

    def decode_result(self, bus: int, max_chars: int = 4000) -> dict:
        """The decoded frames of a bus. Asked for only while decode is on, the bus is on, it has a
        protocol and every analog source of its protocol is a channel that is on (a result query with decode off was
        never tried; an automatic precaution)."""
        n = _bus(bus)
        self._require_verified("query.decode_result")
        if not self._b(":DEC?"):
            raise NotAllowed("decode is switched off: its result was not queried (never tried with it off; a precaution). "
                             "Switch decode on with sds_decode first")
        if not self._b(f":DEC:BUS{n}?"):
            raise NotAllowed(f"decode bus {n} is off: switch it on first")
        proto = canon_reply(self.query(f":DEC:BUS{n}:PROT?"), DECODE_PROTOCOLS)
        if proto not in DECODE_PROTOCOLS:
            raise ScopeError(f"decode bus {n} has protocol {proto!r}")
        g = group(f"decode.{proto.lower()}")
        for f in g.fields:
            if f.kind == "s" and f.readable:
                src = self.query(g.header(f, n) + "?").strip()
                if src.upper().startswith("C") and not self._source_on(src):
                    raise NotAllowed(f"decode bus {n} reads {src} ({f.key}), which is off: switch it on first")
        text = self.query(f":DEC:BUS{n}:RES?", timeout=10.0)
        return {"bus": n, "protocol": proto, "result": text[:max_chars], "truncated": len(text) > max_chars,
                "length": len(text)}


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
        for key in settings:
            for prefix, ops in MATH_OPERATIONS_WITH_FIELDS.items():
                if key.startswith(prefix) and not any(op.upper() == o.upper() or o.upper().startswith(op.upper())
                                                      for o in ops):
                    raise ScopeError(f"{key} belongs to the {ops[0]} operation; function {n} has {op}: set "
                                     "operation first")
        plan = self._plan("function", settings, n)
        if enabled is not None:
            self._require_verified("math.enable")
            if n != 1:
                self._require_verified("math.enable.other_function")  # verified for F1 only
            self.write(f":FUNC{n} {onoff(bool(coerce_bool(enabled)))}")
        applied, anotes = self._gapply("function", plan, settings, n) if plan else ({}, [])
        on = self._b(f":FUNC{n}?")
        op_now = self.query(f":FUNC{n}:OPER?").strip()
        skip = set()
        for f in g.fields:
            for prefix, ops in MATH_OPERATIONS_WITH_FIELDS.items():
                if f.key.startswith(prefix) and (not on or not any(
                        op_now.upper() == o.upper() or o.upper().startswith(op_now.upper()) for o in ops)):
                    skip.add(f.key)
        out = {"function": n, "enabled": on, "operation": op_now,
               "settings": self._gread("function", n, skip=skip)}
        if skip:
            out["not_read"] = sorted(skip)
        merge_applied(out, applied, anotes)
        return out

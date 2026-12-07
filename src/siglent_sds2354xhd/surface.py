"""The wider instrument surface as typed driver methods (mixed into `Scope`): trigger types, serial
decode, and the other subsystems that follow. Settings come from the guide-derived field tables in
`specs.py`; the engine is `groups.py`.

Safety rule of this firmware (docs/safety.md): a value, result or mode-specific query for a feature that
is off, or in another mode, can hang the whole instrument. So every method here reads a known-safe state
query first (the on/off or mode selector the matrix shows answered) and only then asks for anything that
depends on it.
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
        self._gwrite(plan)
        out: dict[str, Any] = {"type": want, "mode": self.query(":TRIG:MODE?").strip(),
                               "status": self.trigger_status(), "settings": self._gread(gname)}
        notes = self._gcheck(gname, settings or {}, out["settings"])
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
                      list_view: str | None = None) -> dict:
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
        bus_plan = self._plan("decode.bus", bus_values, n)
        proto_plan = self._plan(f"decode.{proto.lower()}", settings, n) if settings else []
        if list_view is not None:
            lv = choose(list_view, ("OFF", "D1", "D2"), "list view")
        was_on = self._b(f":DEC:BUS{n}?")
        will_be_on = was_on if enabled is None else bool(coerce_bool(enabled))
        if proto_plan and not will_be_on:
            raise ScopeError(f"decode bus {n} is off: switch it on (enabled=true) before configuring its protocol")
        if enabled is not None or list_view is not None:
            self._require_verified("decode on/off and list view")
        if enabled is not None and enabled and not was_on:
            self.write(f":DEC:BUS{n} ON")
        self._gwrite(bus_plan)
        self._gwrite(proto_plan)
        if enabled is not None and not enabled and was_on:
            self.write(f":DEC:BUS{n} OFF")
        if list_view is not None:
            self.write(f":DEC:LIST {lv}")
        return self.decode_state()

    def decode_result(self, bus: int, max_chars: int = 4000) -> dict:
        """The decoded frames of a bus. Asked for only while decode is on, the bus is on, it has a
        protocol and every analog source of its protocol is a channel that is on (a result query for a
        feature that is off may hang this firmware)."""
        n = _bus(bus)
        if not self._b(":DEC?"):
            raise NotAllowed("decode is switched off: a result query for a disabled decoder can hang the scope "
                             "(switch decode on with sds_decode first)")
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

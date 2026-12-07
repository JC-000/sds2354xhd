"""Spec-driven settings groups: the engine behind the trigger, decode, math, measurement-setup,
search, display, mask-test and similar tools.

A group is a prefix (`TRIGger:PULSe`, `DECode:BUS{n}:SPI`, ...) and a list of fields from `specs.py`
(key, SCPI tail, kind, options, flags). The engine validates every value before anything is sent
(enum membership, finite numbers, source channels that are on), sends the setters in the order of the
spec, reads the group back, and reports what the scope says (it clips and coerces).

Reading a group queries only fields that the matrix shows answered; write-only fields are never
queried. Callers decide *which* group may be read (the type that is active, a function whose operator
matches, ...): that gating is the safety rule of this firmware (see docs/safety.md).
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, NamedTuple

from .errors import NotAllowed, ScopeError
from .scpi import canon_reply, choose, fmt_num, onoff, parse_bool, parse_float, parse_int
from .specs import SPECS

_FREE = re.compile(r"[A-Za-z0-9_.,+\-]{1,40}")
_SRC = re.compile(r"(?:C|CH|CHAN)?([1-4])")


class Field(NamedTuple):
    key: str
    tail: str
    kind: str
    options: tuple[str, ...]
    flags: str

    @property
    def writable(self) -> bool:
        return "r" not in self.flags

    @property
    def readable(self) -> bool:
        return "w" not in self.flags and "n" not in self.flags


class Group(NamedTuple):
    name: str
    prefix: str
    fields: tuple[Field, ...]

    def field(self, key: str) -> Field:
        for f in self.fields:
            if f.key == key:
                return f
        raise ValueError(f"unknown setting {key!r} for {self.name}; valid: {', '.join(self.keys())}")

    def keys(self, writable_only: bool = True) -> list[str]:
        return [f.key for f in self.fields if f.writable or not writable_only]

    def header(self, f: Field, n: int | None = None) -> str:
        return ":" + self.prefix.format(n=n) + ":" + f.tail


@lru_cache(maxsize=None)
def group(name: str) -> Group:
    prefix, fields = SPECS[name]
    return Group(name, prefix, tuple(Field(k, t, kd, tuple(o.split("|")) if o else (), fl)
                                     for k, t, kd, o, fl in fields))


def describe(name: str) -> str:
    """One line per field for tool descriptions: `key (kind or options)`."""
    parts = []
    for f in group(name).fields:
        if not f.writable:
            continue
        what = {"b": "on/off", "i": "integer", "f": "number", "s": "channel C1-C4 (must be on)", "t": "text",
                "pat": "list of X/L/H", "f3": "three numbers upper,middle,lower", "i3": "three whole numbers upper,middle,lower", "srcval": "'C1,<volts>'"}.get(f.kind, "")
        if f.kind == "e":
            what = "|".join(f.options)
        parts.append(f"{f.key}={what}")
    return "; ".join(parts)


def source_name(value: Any) -> str:
    m = _SRC.fullmatch(str(value).strip().upper())
    if not m:
        raise ValueError(f"source must be C1-C4, not {value!r}")
    return f"C{m.group(1)}"


def coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    t = str(value).strip().upper()
    if t in ("ON", "1", "TRUE", "YES"):
        return True
    if t in ("OFF", "0", "FALSE", "NO"):
        return False
    raise ValueError(f"not a boolean: {value!r}")


class GroupMixin:
    """Mixed into `Scope`; needs `query`, `write`, `_b`, `_source_on`."""

    def _require_verified(self, cid: str) -> None:
        """Refuse a one-off setter that has not been verified live (status.CMDS)."""
        from .status import cmd_refusal

        why = cmd_refusal(cid)
        if why and (not getattr(self, "allow_unverified", False) or "withheld" in why):
            raise NotAllowed(why)

    # ---------------------------------------------------------------- parse
    def _parse_value(self, f: Field, text: str) -> Any:
        t = text.strip()
        k = f.kind
        try:
            if k == "b":
                return parse_bool(t)
            if k == "i":
                return parse_int(t)
            if k == "f":
                return parse_float(t)
            if k == "e":
                return canon_reply(t, f.options)
            if k == "pat":
                return [p.strip() for p in t.split(",") if p.strip()]
            if k in ("f3", "i3"):  # measured: the unit answers THREE values (upper, middle, lower)
                return [parse_float(p) for p in t.split(",")]
            if k == "srcval":
                src, comma, val = t.partition(",")
                if not comma:  # measured on DELay:LEVel? with no argument: the bare level
                    return {"source": None, "level": parse_float(t)}
                return {"source": src.strip(), "level": parse_float(val)}
        except ValueError:
            return t
        return t.strip('"') if k == "t" and t.startswith('"') else t

    def _encode(self, f: Field, value: Any, gname: str) -> str:
        """Validate one value and return the argument text. Raises ValueError / ScopeError."""
        k = f.kind
        if k == "b":
            return onoff(coerce_bool(value))
        if k == "i":
            if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
                raise ValueError(f"{f.key} must be an integer")
            return str(int(value))
        if k == "f":
            if isinstance(value, bool):
                raise ValueError(f"{f.key} must be a number")
            return fmt_num(float(value))
        if k == "e":
            from .status import blocked_option

            opt = choose(value, f.options, f.key)
            if blocked_option(opt):
                raise NotAllowed(f"{gname} {f.key}: {opt} implies hardware, an input or an option this unit does not "
                                 "have (or needs the user's confirmation, as 50 ohm does): refused")
            return opt
        if k in ("f3", "i3"):
            vals = value.split(",") if isinstance(value, str) else (list(value) if isinstance(value, (list, tuple)) else [value])
            if len(vals) != 3:
                raise ValueError(f"{f.key} takes three numbers (upper, middle, lower): the unit answers three values")
            if k == "i3":  # the guide writes the percentages as NR1 integers (80,45,10)
                if any(isinstance(x, bool) or float(x) != int(float(x)) for x in vals):
                    raise ValueError(f"{f.key} takes three whole numbers (percent: upper, middle, lower)")
                return ",".join(str(int(float(x))) for x in vals)
            return ",".join(fmt_num(float(x)) for x in vals)
        if k == "s":
            src = source_name(value)
            if not self._source_on(src):
                raise ScopeError(f"channel {src} is off: switch it on before using it as {gname} {f.key} "
                                 "(an off channel is refused or switched on by side effect)")
            return src
        if k == "pat":
            if isinstance(value, str):
                raw = value.split(",") if "," in value else list(value)
            else:
                raw = list(value)
            items = [str(x).strip().upper() for x in raw if str(x).strip()]
            if not items or any(x not in ("X", "L", "H") for x in items):
                raise ValueError(f"{f.key} is a list of X, L or H (don't care, low, high)")
            return ",".join(items)
        if k == "srcval":
            if isinstance(value, str):
                src, _, val = value.partition(",")
            else:
                src, val = value[0], value[1]
            s = source_name(src)
            if not self._source_on(s):
                raise ScopeError(f"channel {s} is off: switch it on before using it in {gname} {f.key}")
            return f"{s},{fmt_num(float(val))}"
        text = str(value).strip()
        if not _FREE.fullmatch(text):
            raise ValueError(f"{f.key}: use letters, digits and . , + - _ only (at most 40 characters)")
        return text

    # ---------------------------------------------------------------- build
    def _plan(self, gname: str, values: dict[str, Any] | None, n: int | None = None,
              allowed: set[str] | None = None) -> list[tuple[Field, str, str]]:
        """Validate `values` against the group and return [(field, command, arg)] in spec order."""
        g = group(gname)
        values = dict(values or {})
        out = []
        from .status import KNOWN_HANG, refusal

        for key in values:
            f = g.field(key)
            if not f.writable:
                raise ValueError(f"{gname}: {key} is read-only")
            why = refusal(gname, key, n)
            if why and not (getattr(self, "allow_unverified", False) and (gname, key) not in KNOWN_HANG):
                raise NotAllowed(why)
            if allowed is not None and key not in allowed:
                raise ValueError(f"{gname}: {key} is not available now")
        for f in g.fields:
            if f.key in values:
                arg = self._encode(f, values[f.key], gname)
                out.append((f, f"{g.header(f, n)} {arg}", arg))
        return out

    def _gwrite(self, plan: list[tuple[Field, str, str]]) -> None:
        for _, cmd, _ in plan:
            self.write(cmd)

    def _gread(self, gname: str, n: int | None = None, only: set[str] | None = None,
               skip: set[str] | None = None) -> dict[str, Any]:
        """Query every readable field of the group (optionally only/skipping some)."""
        g = group(gname)
        out: dict[str, Any] = {}
        for f in g.fields:
            if not f.readable:
                continue
            if only is not None and f.key not in only:
                continue
            if skip and f.key in skip:
                continue
            if f.kind == "srcval":
                # measured: with this type active the bare query is refused (-200, no reply); it needs the
                # source as an argument and answers `C1,<volts>`. One query per analog channel that is on.
                levels = {}
                for ch in (1, 2, 3, 4):
                    if self._channel_on(ch):
                        levels[f"C{ch}"] = self._parse_value(f, self.query(f"{g.header(f, n)}? C{ch}"))["level"]
                out[f.key] = levels
                continue
            out[f.key] = self._parse_value(f, self.query(g.header(f, n) + "?"))
        return out

    def _gapply(self, gname: str, plan: list, values: dict[str, Any], n: int | None = None) -> tuple[dict[str, Any], list[str]]:
        """Write `plan` and report, per setting, whether it took effect: `applied` is True when the read-back is the request (or
        the scope coerced it to something else), False when the scope accepted the command but the read-back is still the OLD value
        (this firmware silently ignores some settings in the current state: feature off, wrong mode). Also a caution when a
        setting that was verified only with a same-value write gets a new value."""
        from .status import setter_status

        g = group(gname)
        before = {f.key: self._parse_value(f, self.query(g.header(f, n) + "?")) for f, _, _ in plan if f.readable}
        self._gwrite(plan)
        after = self._gread(gname, n, only={f.key for f, _, _ in plan})
        applied: dict[str, Any] = {}
        notes: list[str] = []
        for f, _cmd, _arg in plan:
            k = f.key
            if k not in after:
                applied[k] = None
                continue
            want = values[k]
            if not self._gcheck(gname, {k: want}, {k: after[k]}):
                applied[k] = True
            elif k in before and before[k] == after[k]:
                applied[k] = False
                notes.append(f"{k}: NOT applied: the scope accepted the command without error but the read-back is unchanged "
                             f"({after[k]!r}); this firmware ignores some settings in the current state (the feature is off, or "
                             "another mode is selected)")
            else:
                applied[k] = True  # coerced: _gcheck's note says what the scope uses
            if setter_status(gname, k, n) == "verified_same_value" and k in before and self._gcheck(gname, {k: want}, {k: before[k]}):
                notes.append(f"{k}: caution: this setting was verified on the unit only by writing back the value it already had; "
                             f"{want!r} was sent for the first time (check the read-back)")
        return applied, notes

    def _gcheck(self, gname: str, values: dict[str, Any], readback: dict[str, Any]) -> list[str]:
        """Notes for requested values the scope reports differently (clipped, coerced, ignored)."""
        notes = []
        g = group(gname)
        for key, want in values.items():
            f = g.field(key)
            got = readback.get(key)
            if got is None:
                continue
            if f.kind == "f" and isinstance(got, float):
                w = float(want)
                if abs(got - w) > 1e-3 * max(abs(w), 1e-12) + 1e-12:
                    notes.append(f"{key}: asked {w:g}, the scope reports {got:g}")
            elif f.kind == "i" and isinstance(got, int):
                if got != int(want):
                    notes.append(f"{key}: asked {int(want)}, the scope reports {got}")
            elif f.kind == "b" and isinstance(got, bool):
                if got != coerce_bool(want):
                    notes.append(f"{key}: asked {coerce_bool(want)}, the scope reports {got}")
            elif f.kind == "e" and isinstance(got, str):
                if got.upper() not in {x.upper() for x in choose_forms(f.options, want)}:
                    notes.append(f"{key}: asked {want}, the scope reports {got}")
        return notes


def choose_forms(options: tuple[str, ...], want: Any) -> set[str]:
    """The canonical option for `want` and its short/long spellings (for comparing read-backs)."""
    from .scpi import forms

    opt = choose(want, options, "value")
    return {opt, *forms(opt)}

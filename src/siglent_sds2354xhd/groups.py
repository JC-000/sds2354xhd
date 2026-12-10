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

import math
import re
from functools import lru_cache
from typing import Any, NamedTuple

from .errors import NotAllowed, ScopeError
from .scpi import canon_reply, choose, fmt_num, onoff, parse_bool, parse_float, parse_int
from .specs import SPECS

_FREE = re.compile(r"[A-Za-z0-9_.,+\-]{1,40}")
# DECODE thresholds were seen stored in steps of about 1/60 V with every channel that was on at 1 V/div (2026-12-10 bus 2: 0.41 V read back 0.417, 0.71 read 0.717,
# 0.11 read 0.117); the cause is not established. No TRIGGER threshold was seen off that step (every one set was already a multiple of 1/60 V and read back
# exactly), and no other vertical scale was tried: the tolerance applies to decode thresholds at 1 V/div only, everything else compares exactly
THRESHOLD_STEP_V = 1 / 60
# every observed offset was under half a step (0.0067 V, half a step is 0.0083 V); the half unit of the third digit of the read-back (0.0005 V) is added. A neighbouring
# step (0.0167 V away) is NOT the request
THRESHOLD_TOLERANCE_V = 0.5 * THRESHOLD_STEP_V + 0.0005
# the unit answers a number in NR3 form with three significant digits (`1.65E+00`, `-2.83E-01`, `1.01E-04`): a read-back is "the request" when it is within half a unit of the
# third significant digit of it (either rounding of a tie counts); anything else within 0.1 % also counts as equal (the older rule)
READ_PRECISION = 1e-3


def same_reading(got: float, want: float) -> bool:
    """The read-back is the request: equal within 0.1 %, or within half a unit in the third significant digit of the request (the unit answers three digits)."""
    if abs(got - want) <= READ_PRECISION * max(abs(want), 1e-12) + 1e-12:
        return True
    if want == 0:
        return False
    return abs(got - want) <= 0.5 * 10 ** (math.floor(math.log10(abs(want))) - 2) * (1 + 1e-9)


THRESHOLD_STEP_SCALE_V = 1.0
# the trigger types whose level fields belong to the SELECTED source (observed 2026-12-10, live check: C3 read its own levels while C1 kept 0.3 / 0.6 / -0.4): the source goes
# before the level in a call that changes both. No other group was seen to do this
PER_SOURCE_LEVEL_GROUPS = frozenset({"trigger.interval", "trigger.runt", "trigger.dropout"})


def observed_spelling(seen: tuple[str, ...], value: Any) -> str | None:
    """The entry of `seen` that `value` matches (case-insensitive; numbers by value), in the spelling that was sent on the unit, or None."""
    text = str(value).strip()
    for s in seen:
        if s.upper() == text.upper():
            return s
    if isinstance(value, bool):
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    for s in seen:
        try:
            if float(s) == num:
                return s
        except ValueError:
            continue
    return None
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
                "pat": "list of X/L/H", "bits": "list of 0/1/X, one per bit (comma separated)", "f3": "three numbers upper,middle,lower", "i3": "three whole numbers upper,middle,lower", "srcval": "'C1,<volts>'"}.get(f.kind, "")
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
            if isinstance(value, str):  # a number typed as text ("4.0", "1.6e1"): accepted when it is a whole number (average_num took such text as a text field before)
                fv = float(value)
                if not fv.is_integer():
                    raise ValueError(f"{f.key} must be an integer")
                return str(int(fv))
            return str(int(value))
        if k == "f":
            if isinstance(value, bool):
                raise ValueError(f"{f.key} must be a number")
            return fmt_num(float(value))
        if k == "e":
            from .status import BLOCKED_OPTION_ALLOWED, blocked_option

            opt = choose(value, f.options, f.key)
            if blocked_option(opt) and opt.upper() not in BLOCKED_OPTION_ALLOWED.get((gname, f.key), ()):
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
        if k == "bits":
            from .status import BIT_LIST_LENGTH

            if isinstance(value, str):
                raw = value.split(",") if "," in value else list(value.strip())
            elif isinstance(value, (list, tuple)):
                raw = list(value)
            else:
                raw = [value]
            if any(isinstance(x, bool) for x in raw):
                raise ValueError(f"{f.key} is a list of 0, 1 or X, one per bit")
            items = [str(x).strip().upper() for x in raw]
            if not items or any(x not in ("0", "1", "X") for x in items):
                raise ValueError(f"{f.key} is a list of 0, 1 or X, one per bit (for example 1,0,1,0,0,1,0,1)")
            want = BIT_LIST_LENGTH.get((gname, f.key))
            if want is None:  # fail closed: a bit-list field with no recorded length was never verified
                raise NotAllowed(f"{gname} {f.key}: no list length was recorded as verified on this firmware: refused. Nothing was sent")
            if len(items) != want:
                raise NotAllowed(f"{gname} {f.key}: a list of {len(items)} values is unverified on this firmware (never accepted): only lists of exactly {want} values, "
                                 "each 0, 1 or X, one per bit and comma separated, were sent and accepted (a single value or a short list answered -200 and a "
                                 "number or hex string -224). Nothing was sent")
            return ",".join(items)  # upper-case X always: lower-case input is normalised, never sent as typed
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
            if s != "C1":
                # the per-channel level setters (pattern, delay) were set on C1 only (2026-12-09 15:13:35, 15:44:24): no other channel was ever set
                self._require_verified("trigger.level.other_channel")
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
        from .status import KNOWN_HANG, OBSERVED_RANGES, OBSERVED_VALUES, OBSERVED_VALUES_INDEX, RANGE_WHY, REFUSED_BY_UNIT, refusal

        for key in values:
            f = g.field(key)
            if not f.writable:
                raise ValueError(f"{gname}: {key} is read-only")
            why = refusal(gname, key, n)
            if why and not (getattr(self, "allow_unverified", False) and (gname, key) not in KNOWN_HANG):
                raise NotAllowed(why)
            seen = OBSERVED_VALUES.get((gname, key))
            if seen is not None and not getattr(self, "allow_unverified", False):
                # enum-like setters are not generalised: only the values set and read back on this unit
                text = str(values[key]).strip()
                if f.kind == "e":
                    text = choose(text, f.options, f.key)
                entry = observed_spelling(seen, text)
                if entry is None:
                    sent_why = REFUSED_BY_UNIT.get((gname, key), {}).get(text.lower())
                    raise NotAllowed(f"{gname} {key}: the value {values[key]!r} is unverified on this firmware ({sent_why or 'never sent to the instrument'}); "
                                     f"only {', '.join(seen)} were set and read back: refused until it has been verified live")
                if f.kind == "t":
                    values[key] = entry  # sent in the spelling that was observed, never as typed (the unit's own parsing of case and short forms was not tried)
            rng = OBSERVED_RANGES.get((gname, key))
            if rng is not None and not getattr(self, "allow_unverified", False) and f.kind == "f":
                # numeric setters whose accepted range is bounded by an observed value the unit did not apply (math scale: 5E4 applied, 2E5 accepted and ignored)
                try:
                    v = float(values[key])
                except (TypeError, ValueError):
                    raise ValueError(f"{gname} {key} must be a number") from None
                if not (rng[0] <= v <= rng[1]):
                    raise NotAllowed(f"{gname} {key}: {v:g} is outside {rng[0]:g} to {rng[1]:g}, the range between the values that were set and read back on this unit "
                                     f"({RANGE_WHY.get((gname, key), 'a value beyond it was accepted and not applied')}); never sent. Nothing was sent")
            seen_n = OBSERVED_VALUES_INDEX.get((gname, key, n)) if n is not None else None
            if seen_n is not None and not getattr(self, "allow_unverified", False):
                # enum-like setters with more than two options that were set only on this index (decode bus 2): only the values set and read back there
                text = str(values[key]).strip()
                if f.kind == "e":
                    text = choose(text, f.options, f.key)
                entry_n = observed_spelling(seen_n, text)
                if entry_n is None:
                    raise NotAllowed(f"{gname} {key} on index {n}: the value {values[key]!r} is unverified on this firmware (never sent to the instrument); "
                                     f"only {', '.join(seen_n)} were set and read back there: refused until it has been verified live")
                if f.kind == "t":
                    values[key] = entry_n
            if allowed is not None and key not in allowed:
                raise ValueError(f"{gname}: {key} is not available now")
        for f in g.fields:
            if f.key in values:
                arg = self._encode(f, values[f.key], gname)
                out.append((f, f"{g.header(f, n)} {arg}", arg))
        if gname in PER_SOURCE_LEVEL_GROUPS and any(p[0].key.endswith("level") for p in out):
            # a level belongs to the SELECTED source (observed 2026-12-10, live check, interval, runt and dropout triggers only: a level written before a source change in
            # one call stayed on the old source): the source fields are sent first, in spec order, and the callers that read back judge the source before the level
            # goes out. Every other group keeps the wire order of its spec (no per-source level was observed there)
            out.sort(key=lambda p: p[0].kind != "s")
        return out

    def _gwrite(self, plan: list[tuple[Field, str, str]], gname: str | None = None) -> list[str]:
        """Send the commands of a plan. A setter listed in `status.TOLERATED_ERRORS` may log the listed error codes and still apply
        (the measurement threshold triples answer -108 and take effect): the error is read (drained) and reported in the returned notes,
        and the caller reads the value back to see what the unit did. Any other error is raised."""
        from .errors import CommandRejected
        from .status import TOLERATED_ERRORS

        notes: list[str] = []
        for f, cmd, _ in plan:
            ok = TOLERATED_ERRORS.get((gname, f.key)) if gname else None
            try:
                self.write(cmd)
            except CommandRejected as e:
                if ok and e.errors and all(x.code in ok for x in e.errors):
                    notes.append(f"{f.key}: the unit logged {', '.join(f'{x.code} ({x.message})' for x in e.errors)} (the same setting applied on 2026-12-09 "
                                 "despite it): the error was read and cleared, the read-back says what is in force")
                    continue
                raise
        return notes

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
        """Write `plan` and report, per setting, whether it took effect: `applied` is True when the read-back is the request, compared in the unit's own
        spelling (`_gcompare`: three significant digits for numbers, `9600bps` for `9600`, `EQUal` for `EQUAL`, decode thresholds within half a 1/60 V step); False whenever
        it is not: the old value still there (this firmware silently ignores some settings in the current state: feature off, wrong mode) AND a value the unit clipped, clamped,
        coerced or put elsewhere; None when the read-back cannot tell (no read-back, one that does not parse, or a threshold within half a step of the value that was already
        there: a write and no write cannot be told apart). Also a caution when a setting that was verified only with a same-value write gets a new value."""
        from .status import NOT_APPLIED_NOTES, setter_status

        g = group(gname)
        # (`_gread` asks an argument-taking level field per channel: the bare query is refused with -200 and no reply)
        before = self._gread(gname, n, only={f.key for f, _, _ in plan})
        notes: list[str] = list(self._gwrite(plan, gname))
        after = self._gread(gname, n, only={f.key for f, _, _ in plan})
        applied: dict[str, Any] = {}
        for f, _cmd, _arg in plan:
            k = f.key
            if k not in after:
                applied[k] = None
                continue
            want = values[k]
            if f.kind == "srcval":
                src, lvl = (want.partition(",")[0], want.partition(",")[2]) if isinstance(want, str) else (want[0], want[1])
                src = source_name(src)
                got = after[k].get(src)
                if got is None:
                    applied[k] = None
                elif same_reading(got, float(lvl)):
                    applied[k] = True
                else:
                    applied[k] = False  # the read-back is not the request, changed or not
                    notes.append(f"{k}: asked {float(lvl):g} on {src}, the scope reports {got:g}")
                continue
            verdict, why = self._gcompare(gname, k, want, after[k])
            if verdict == "same":
                applied[k] = True
            elif verdict == "unknown":
                applied[k] = None  # a read-back that cannot be compared is never "applied"
                notes.append(why or f"{k}: asked {want!r}, the read-back {after[k]!r} could not be compared, so whether the write took effect cannot be told")
            elif verdict == "near" and k in before and before[k] == after[k]:
                applied[k] = None  # within half a storage step of the value that was already there: a write and no write cannot be told apart
                notes.append(f"{k}: asked {float(want):g} V, the scope still reports {after[k]:g} V, within half a storage step (about 1/60 V, seen on decode thresholds "
                             "at 1 V/div) of the value that was already there: whether the write was applied cannot be told from the read-back")
            elif verdict == "near":
                applied[k] = True  # the one documented tolerance: a decode threshold stored within half a 1/60 V step of the request at 1 V/div (both values are in the notes)
            elif k in before and before[k] == after[k]:
                applied[k] = False
                special = NOT_APPLIED_NOTES.get((gname, k))
                notes.append(f"{k}: NOT applied: the scope accepted the command without error but the read-back is unchanged ({after[k]!r}); "
                             + (special or "this firmware ignores some settings in the current state (the feature is off, or another mode is selected)"))
            else:
                # the read-back differs from the request (clipped, clamped, coerced, or written to another place): that is NOT "applied as asked"
                applied[k] = False
                notes.append(f"{k}: NOT applied as asked: asked {want!r}, the scope reports {after[k]!r} (changed from {before.get(k)!r}: the unit clipped, clamped or "
                             "coerced it, or took it for another place)")
            if setter_status(gname, k, n) == "verified_same_value" and k in before and self._gcheck(gname, {k: want}, {k: before[k]}):
                notes.append(f"{k}: caution: this setting was verified on the unit only by writing back the value it already had; "
                             f"{want!r} was sent for the first time (check the read-back)")
        return applied, notes

    def _threshold_step_applies(self, gname: str, key: str) -> bool:
        """The 1/60 V storage step was seen on DECODE thresholds only, with every channel that was on at 1 V/div (2026-12-10): it is allowed for
        those, and only while every channel that is on reads 1 V/div now (read here, only when a difference needs the answer). Trigger thresholds and
        every other field compare exactly."""
        if not (gname.startswith("decode.") and key.endswith("threshold")):
            return False
        for ch in (1, 2, 3, 4):
            if self._channel_on(ch) and abs(self._f(f":CHAN{ch}:SCAL?") - THRESHOLD_STEP_SCALE_V) > 1e-9:
                return False
        return True

    def _gcompare(self, gname: str, key: str, want: Any, got: Any) -> tuple[str, str | None]:
        """Compare one request with the read-back, in the unit's own spelling. Returns (verdict, note); the verdict is `same` (the read-back is the request),
        `near` (a decode threshold within half a storage step of the request: both values are reported), `differs`, or `unknown` (the read-back could not be
        parsed into the kind of the field, or there is none: nothing can be said). Kinds: numbers by `same_reading`; text without case, quotes and a trailing
        `bps` (the unit answers `9600bps` to `9600`, `EQUal` to `EQUAL`, `10k` to `10K`) and numerically (`1` and `1.0`); lists and triples element-wise."""
        f = group(gname).field(key)
        k = f.kind
        if got is None:
            return "unknown", None
        if k == "f":
            if not isinstance(got, float):
                return "unknown", f"{key}: the read-back {got!r} is not a number, so whether the request {want!r} took effect cannot be told"
            w = float(want)
            if same_reading(got, w):
                return "same", None
            if abs(got - w) <= THRESHOLD_TOLERANCE_V and self._threshold_step_applies(gname, key):
                return "near", (f"{key}: asked {w:g} V, the scope reports {got:g} V (decode thresholds were seen stored in steps of about 1/60 V with every "
                                "channel that is on at 1 V/div; both values reported; the cause is not established)")
            return "differs", f"{key}: asked {w:g}, the scope reports {got:g}"
        if k == "i":
            if isinstance(got, bool) or not isinstance(got, int):
                return "unknown", f"{key}: the read-back {got!r} is not an integer, so whether the request {want!r} took effect cannot be told"
            want_i = int(float(want)) if isinstance(want, str) else int(want)
            return ("same", None) if got == want_i else ("differs", f"{key}: asked {want_i}, the scope reports {got}")
        if k == "s":
            if not isinstance(got, str):
                return "unknown", None
            try:
                same = source_name(got) == source_name(want)
            except ValueError:
                same = False
            return ("same", None) if same else ("differs", f"{key}: asked {source_name(want)}, the scope reports {got}")
        if k == "b":
            if not isinstance(got, bool):
                return "unknown", f"{key}: the read-back {got!r} is not on/off, so whether the request {want!r} took effect cannot be told"
            return ("same", None) if got == coerce_bool(want) else ("differs", f"{key}: asked {coerce_bool(want)}, the scope reports {got}")
        if k == "e":
            if not isinstance(got, str):
                return "unknown", None
            same = got.upper() in {x.upper() for x in choose_forms(f.options, want)}
            return ("same", None) if same else ("differs", f"{key}: asked {want}, the scope reports {got}")
        if k in ("t", "bits"):
            if not isinstance(got, str):
                return "unknown", None
            same = _same_text(want, got) if k == "t" else _norm_list(want) == _norm_list(got)
            return ("same", None) if same else ("differs", f"{key}: asked {str(want).strip()!r}, the scope reports {got!r}")
        if k == "pat":
            if not isinstance(got, (list, str)):
                return "unknown", None
            return ("same", None) if _norm_list(want) == _norm_list(got) else ("differs", f"{key}: asked {want!r}, the scope reports {got!r}")
        if k in ("f3", "i3"):
            if not (isinstance(got, list) and len(got) == 3 and all(isinstance(x, float) for x in got)):
                return "unknown", f"{key}: the read-back {got!r} is not three numbers, so whether the request {want!r} took effect cannot be told"
            wants = [float(x) for x in (want.split(",") if isinstance(want, str) else list(want))]
            if len(got) == len(wants) and all(same_reading(a, b) for a, b in zip(got, wants)):
                return "same", None
            return "differs", f"{key}: asked {wants!r}, the scope reports {got!r}"
        return "same", None

    def _gcheck(self, gname: str, values: dict[str, Any], readback: dict[str, Any]) -> list[str]:
        """Notes for requested values the scope reports differently (clipped, coerced, ignored) or that cannot be compared."""
        notes = []
        for key, want in values.items():
            verdict, note = self._gcompare(gname, key, want, readback.get(key))
            if note and verdict != "same":
                notes.append(note)
        return notes


def _norm_text(x: Any) -> str:
    """A text request or read-back in one spelling: no quotes, upper case, no trailing `bps` (`9600` and `9600bps`, `EQUAL` and `EQUal`, `10K` and `10k`)."""
    s = str(x).strip().strip('"').strip().upper()
    return s[:-3].strip() if s.endswith("BPS") else s


def _same_text(want: Any, got: Any) -> bool:
    a, b = _norm_text(want), _norm_text(got)
    if a == b:
        return True
    try:
        return float(a) == float(b)  # `1` and `1.0`
    except ValueError:
        return False


def _norm_list(x: Any) -> list[str]:
    """A list of X/L/H or 0/1/X items, as a list, a comma list or a string of single characters, in upper case."""
    if isinstance(x, (list, tuple)):
        return [str(i).strip().upper() for i in x if str(i).strip()]
    s = str(x).strip().strip('"')
    return [i.strip().upper() for i in (s.split(",") if "," in s else list(s)) if i.strip()]


def choose_forms(options: tuple[str, ...], want: Any) -> set[str]:
    """The canonical option for `want` and its short/long spellings (for comparing read-backs)."""
    from .scpi import forms

    opt = choose(want, options, "value")
    return {opt, *forms(opt)}

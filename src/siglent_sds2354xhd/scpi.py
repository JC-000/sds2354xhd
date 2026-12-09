"""Small SCPI helpers: mnemonic matching, number formatting, reply parsing.

Replies from this firmware look like `1.00E-06`, `NORMal`, `ONEMeg`, `"text"`
and `0,"No error"` (docs/protocol-notes.md).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


# Simple-mode measurement items, guide EN11D pp.278-280.
MEASURE_ITEMS = (
    "PKPK", "MAX", "MIN", "AMPL", "TOP", "BASE", "MEAN", "CMEAN", "STDEV", "VSTD", "RMS", "CRMS",
    "MEDIAN", "OVSN", "FPRE", "OVSP", "RPRE", "PER", "FREQ", "TMAX", "TMIN", "PWID", "NWID", "DUTY",
    "NDUTY", "WID", "NBWID", "DELAY", "TIMEL", "RISE", "FALL", "RISE20T80", "FALL80T20", "CCJ",
    "PAREA", "NAREA", "AREA", "ABSAREA", "CYCLES", "REDGES", "FEDGES", "EDGES", "PPULSES",
    "NPULSES", "PACAREA", "NACAREA", "ACAREA", "ABSACAREA",
)


def forms(spelling: str) -> tuple[str, str]:
    """(short, long) forms of a mnemonic written in SCPI style, e.g.
    `ONEMeg` -> (`ONEM`, `ONEMEG`). The short form is the leading run of
    capitals; the long form is the whole word."""
    short = []
    for ch in spelling:
        if ch.islower():
            break
        short.append(ch)
    return "".join(short).upper(), spelling.upper()


def mnemonic_matches(spelling: str, token: str, *, lenient: bool = False) -> bool:
    """Does `token` (as sent) name the mnemonic `spelling`? A spelling ending in
    `<n>` takes a numeric suffix (`CHANnel<n>` matches `CHAN1`). `lenient` also
    accepts any prefix of the long form that is at least as long as the short
    form (at least three letters), which is how the deny-list guards against firmware that is more
    forgiving than the standard."""
    numbered = spelling.endswith("<n>")
    base = spelling[:-3] if numbered else spelling
    m = re.fullmatch(r"([A-Z_]+)(\d*)", token.upper())
    if not m:
        return False
    name, digits = m.groups()
    if numbered and not digits and not lenient:
        return False
    if digits and not numbered and not lenient:
        return False  # lenient matching ignores any numeric suffix: it is for refusing, not allowing
    short, long_ = forms(base)
    if name in (short, long_):
        return True
    return lenient and len(name) >= min(len(short), 3) and long_.startswith(name)


def header_parts(command: str) -> tuple[list[str], bool, str]:
    """Split one command line into (mnemonics, is_query, arguments). Common
    commands (`*IDN?`) are a single mnemonic including the star."""
    text = command.strip()
    parts = re.split(r"\s+", text, maxsplit=1)
    header = parts[0] if parts and parts[0] else ""
    args = parts[1].strip() if len(parts) > 1 else ""
    is_query = header.endswith("?")
    header = header.rstrip("?")
    if header.startswith("*"):
        return [header.upper()], is_query, args
    header = header.lstrip(":")
    return [p for p in header.split(":")] if header else [], is_query, args


def header_matches(pattern: str, mnemonics: list[str], *, prefix: bool = False,
                   lenient: bool = False) -> bool:
    """Match a SCPI-style pattern like `SYSTem:REBoot` against the mnemonics of a
    command. With `prefix`, deeper commands under the pattern match too."""
    if pattern.startswith("*"):
        return mnemonics == [pattern.upper()]
    pats = pattern.split(":")
    if len(mnemonics) < len(pats) or (not prefix and len(mnemonics) != len(pats)):
        return False
    return all(mnemonic_matches(p, m, lenient=lenient) for p, m in zip(pats, mnemonics))


def fmt_num(value: float) -> str:
    """NR3 text for a setter argument."""
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"not a finite number: {value!r}")
    return f"{v:.9E}"


_NUM = re.compile(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


def parse_float(text: str) -> float:
    """`1.00E-06` -> 1e-06. A trailing unit is ignored."""
    m = _NUM.match(text)
    if not m:
        raise ValueError(f"not a number: {text!r}")
    return float(m.group(1))


def parse_float_or_none(text: str) -> float | None:
    """Like parse_float, but a non-numeric reply (`****`, `NaN`, ...) is None."""
    try:
        return parse_float(text)
    except ValueError:
        return None


def parse_bool(text: str) -> bool:
    t = text.strip().upper()
    if t in ("ON", "1", "TRUE"):
        return True
    if t in ("OFF", "0", "FALSE"):
        return False
    raise ValueError(f"not an ON/OFF value: {text!r}")


def parse_int(text: str) -> int:
    return int(round(parse_float(text)))


def unquote(text: str) -> str:
    t = text.strip()
    if len(t) >= 2 and t[0] == '"' and t[-1] == '"':
        return t[1:-1].replace('""', '"')
    return t


def quote(text: str) -> str:
    """A double-quoted SCPI string, or ValueError. Refuses non-printable or non-ASCII text, and the characters `"`, `;`, `?` and `'`:
    whether this firmware splits a program message at a `;` inside a quoted string, treats a `?` inside one as a query, or accepts
    single-quoted strings is unknown and must not be tested live, so none of them may reach the wire (a query or a second command
    smuggled into a label could hang the instrument or bypass the typed checks). Fails closed."""
    if not text.isascii() or not text.isprintable():
        raise ValueError("a label or file name must be printable ASCII (no control characters, no non-ASCII)")
    for ch in '";?\'':
        if ch in text:
            raise ValueError(f"a label or file name must not contain {ch!r}: whether the instrument treats it specially inside a "
                             "quoted string is unknown, so it is refused (nothing was sent)")
    return f'"{text}"'


def onoff(flag: bool) -> str:
    return "ON" if flag else "OFF"


def choose(value, options: tuple[str, ...], what: str, aliases: dict[str, str] | None = None) -> str:
    """Resolve user input to one of `options` (spelled in SCPI mixed case),
    accepting the short or long form in any case, or an alias."""
    key = str(value).strip().upper()
    if aliases and key in aliases:
        return aliases[key]
    for opt in options:
        if key in forms(opt):
            return opt
    raise ValueError(f"invalid {what} {value!r}; choose one of {', '.join(options)}")


def canon_reply(text: str, options: tuple[str, ...]) -> str:
    """Canonical spelling of a keyword reply, or the text itself if unknown."""
    key = text.strip().upper()
    for opt in options:
        if key in forms(opt):
            return opt
    return text.strip()


@dataclass
class ScpiError:
    code: int
    message: str
    raw: str = ""

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


_ERROR_ENTRY = re.compile(r'^([+-]?\d+),"(.*)"$', re.S)


def parse_error(text: str) -> ScpiError:
    """`-113,"Undefined header;:ACQ:AVER?"` -> ScpiError(-113, 'Undefined header;...').
    Strictly `<integer>,"<text>"`: a bare number or anything else is not an
    error-queue entry (it is a stray reply to some other query)."""
    m = _ERROR_ENTRY.match(text.strip())
    if not m:
        raise ValueError(f"not an error-queue entry: {text!r}")
    return ScpiError(int(m.group(1)), m.group(2).replace('""', '"'), text.strip())

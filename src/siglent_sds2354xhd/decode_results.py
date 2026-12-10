"""Parsers for the serial-decode result text (`:DECode:BUS<n>:RESult?`), one per protocol whose reply was observed.

Every parser accepts the observed shape and these neighbours: CAN fields 2-4 and 8 and the trailing text of any token (their meaning is unknown), SENT
sync/state/id of any value of the column's form, Manchester words of any width, LIN parity 0 or 1 and two or more data bytes; anything else returns None (for
example an empty block, a single data byte or word, one CAN record without trailing text, two CAN records): the caller then returns the raw text and says the
shape is not the observed one. Nothing here guesses a field's meaning that the observation does not show: fields whose meaning is not known are returned by
position (CAN `unexplained_fields`, `trailing_text`) or under the header's own name with the text seen (LIN `parity`, SENT `sync`); the notes say their
meaning is unknown. The raw text is always kept by the caller.

Observed shapes (HEX number format except UART, which was ASCii):

- UART: `uart,rx,rx_err;` then one `<char>,<error text>;` per character, then the same for `uart,tx,tx_err;`. The error text was empty,
  or `Parity Err` (parity ODD against an EVEN signal). In HEX, read on bus 2 only (2026-12-10, parity NONE): the same layout with `<0xNN>,;` records.
- IIC: `i2c,address,data;` then `0xA0(W) A,0x12 A 0x34 A ;` (address, `(W)`, address ack `A`, a comma, each data byte followed by
  its ack and a space, a closing `;`). With the frame running past the right edge of the screen only `0xA0(W) A` came back.
- SPI: `spi,miso;` and its words `0x5A;`, then `spi,mosi;` and its words. MISO block first.
- LIN: `lin,sync,id,parity,data,checksum;` then `0x55,0x10,1,0x11 0x22,0xCC`, no closing `;`.
- CAN: `can,id,length,data,crc,ack;` then `0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;` (nine fields, the header names five), then `\n1,0x7F` (an
  unexplained trailing field, seen after the record twice, at two timebases; returned as `trailing_text`).
- I2S: `i2s,type,data;` then `Left CH,0xA5C3;` / `Right CH,0x3C5A;` lines.
- Manchester: `manchester,header,data,trailer,error;` then the words as `B4,69,` (a trailing comma, no `;`).
- SENT: `sent,sync,state,id,data,crc,pause;` then `0000,0010,,1 2 3 4 5 A,7` (five fields, the header names six, no `;`).
- CAN FD (bus 1, HEX, 2026-12-10): `canfd,id,brs,esi,length,data,crc,ack;` then ONE row of ten cells and a line `1,0x7F` (see `parse_canfd_result`).
- FlexRay (bus 1, HEX, 5 Mbit/s, 2026-12-10): `flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;` then one row of nine cells ending with `;` (see `parse_flexray_result`).
  For both, the CRC cells are the values received: the unit marked no wrong CRC. Replies of other shapes (partial rows, the CAN FD constant garbage record) come back raw.

A result cut short by the screen edge is recognisable in the reply for IIC, CAN FD and FlexRay only (`cut_warnings`).
"""

from __future__ import annotations

import re
from typing import Any

_HEXV = r"0x[0-9A-F]+"
_UART_HEADER = re.compile(r"uart,(rx|tx),(rx|tx)_err")
_UART_RECORD = re.compile(r"([^,;\s]),(Parity Err)?")

UART_ERROR_TEXTS = ("Parity Err",)


def parse_uart_result(text: str) -> dict[str, Any] | None:
    """The UART decode result in the shapes observed (one unit, 2026-12-09): `uart,rx,rx_err;\\nS,;\\nD,;...\\nuart,tx,tx_err;\\n...`,
    one `<char>,<error text>;` record per character; the error text is empty or `Parity Err` (seen with the parity set to ODD against
    an EVEN signal). Returns `{"rx": [chars], "tx": [chars], "rx_text": str, "tx_text": str}` (plus `rx_errors` / `tx_errors`, one
    entry per character, only if any character has an error text) or None for anything else (another shape, a longer token, any other
    error text, a missing channel, a last record without its `;`): the caller then returns the raw text."""
    return _parse_uart(text, _UART_RECORD, hex_form=False)


_UART_HEX_RECORD = re.compile(r"(0x[0-9A-F]{2}),()")


def parse_uart_hex_result(text: str) -> dict[str, Any] | None:
    """The UART decode result in the HEX number format, as read on bus 2 (2026-12-10, parity NONE, 19200 8N1, the four bytes 0x41 0x62 0x23 0x37 on rx and on tx):
    `uart,rx,rx_err;\\n0x41,;\\n0x62,;\\n0x23,;\\n0x37,;\\nuart,tx,tx_err;\\n0x41,;...`, one `<0xNN>,;` record per byte. Returns `{"rx": [tokens], "tx": [tokens]}` (the tokens
    exactly as the unit wrote them) or None for anything else (an error text, which was never seen in HEX, a token of another form, a missing channel, a last record
    without its `;`): the caller then returns the raw text."""
    return _parse_uart(text, _UART_HEX_RECORD, hex_form=True)


def _parse_uart(text: str, record_re: re.Pattern[str], hex_form: bool) -> dict[str, Any] | None:
    records = text.split(";")
    if not records or records[-1].strip():
        return None  # the observed text ends with `;`: a last record without it is cut off or another shape
    records.pop()
    chans: dict[str, list[str]] = {}
    errs: dict[str, list[str]] = {}
    cur: str | None = None
    for rec in records:
        rec = rec.lstrip("\r\n")
        h = _UART_HEADER.fullmatch(rec)
        if h:
            if h.group(1) != h.group(2) or h.group(1) in chans or (h.group(1) == "tx" and "rx" not in chans):
                return None
            cur = h.group(1)
            chans[cur] = []
            errs[cur] = []
            continue
        c = record_re.fullmatch(rec)
        if cur is None or not c:
            return None
        chans[cur].append(c.group(1))
        errs[cur].append(c.group(2) or "")
    if list(chans) != ["rx", "tx"] or not chans["rx"] or len(chans["rx"]) != len(chans["tx"]):
        return None  # empty blocks and an rx/tx count mismatch were never seen (rx and tx were on one channel)
    if hex_form:
        return {"rx": chans["rx"], "tx": chans["tx"]}
    out: dict[str, Any] = {"rx": chans["rx"], "tx": chans["tx"], "rx_text": "".join(chans["rx"]), "tx_text": "".join(chans["tx"])}
    if any(errs["rx"]) or any(errs["tx"]):
        out["rx_errors"] = errs["rx"]
        out["tx_errors"] = errs["tx"]
    return out


_IIC_FULL = re.compile(rf"i2c,address,data;\n({_HEXV})\(W\) A,((?:{_HEXV} A )+);")
_IIC_ADDR_ONLY = re.compile(rf"i2c,address,data;\n({_HEXV})\(W\) A")
_IIC_BYTE = re.compile(rf"({_HEXV}) A ")


def parse_iic_result(text: str) -> dict[str, Any] | None:
    """`i2c,address,data;\\n0xA0(W) A,0x12 A 0x34 A ;` (HEX): one write transaction, the address and every data byte acknowledged (`A`).
    The cut form `i2c,address,data;\\n0xA0(W) A` (address only, no comma, no `;`: the frame ran past the right edge of the screen) is
    parsed too, with `complete` False. Read transactions, a NACK, a transaction without data and several transactions were not
    observed: they return None."""
    m = _IIC_FULL.fullmatch(text)
    if m:
        data = [{"value": v, "ack": True} for v in _IIC_BYTE.findall(m.group(2))]
        return {"transactions": [{"address": m.group(1), "direction": "W", "address_ack": True, "data": data}], "complete": True}
    m = _IIC_ADDR_ONLY.fullmatch(text)
    if m:
        return {"transactions": [{"address": m.group(1), "direction": "W", "address_ack": True, "data": []}], "complete": False}
    return None


_SPI_HEADER = re.compile(r"spi,(miso|mosi);")
_SPI_WORD = re.compile(rf"({_HEXV});")


def parse_spi_result(text: str) -> dict[str, Any] | None:
    """`spi,miso;\\n0x5A;\\n0xC3;\\nspi,mosi;\\n0xA5;\\n0x3C;` (HEX): the MISO block, then the MOSI block, each word ending with `;`."""
    out: dict[str, list[str]] = {}
    cur: str | None = None
    for line in text.split("\n"):
        h = _SPI_HEADER.fullmatch(line)
        if h:
            if h.group(1) in out:
                return None
            cur = h.group(1)
            out[cur] = []
            continue
        w = _SPI_WORD.fullmatch(line)
        if cur is None or not w:
            return None
        out[cur].append(w.group(1))
    if list(out) != ["miso", "mosi"] or not out["miso"] or len(out["miso"]) != len(out["mosi"]):
        return None  # an empty block and different word counts were never seen
    return out


_HEX2 = r"0x[0-9A-F]{2}"
_LIN = re.compile(rf"lin,sync,id,parity,data,checksum;\n({_HEX2}),({_HEX2}),([01]),({_HEX2}(?: {_HEX2})+),({_HEX2})")


def parse_lin_result(text: str) -> dict[str, Any] | None:
    """`lin,sync,id,parity,data,checksum;\\n0x55,0x10,1,0x11 0x22,0xCC` (HEX): one frame, no closing `;`. The `parity` column read `1`
    for a PID whose parity bit P0 is 1; what the column means is not known (no error frame was made): it is returned as the text seen under the
    header's own name. Only `0`/`1` in that column and two or more data bytes are accepted (one value and two bytes were seen)."""
    m = _LIN.fullmatch(text)
    if not m:
        return None
    return {"frames": [{"sync": m.group(1), "id": m.group(2), "parity": m.group(3), "data": m.group(4).split(" "),
                        "checksum": m.group(5)}]}


_CAN_HEADER = "can,id,length,data,crc,ack;\n"
_CAN_ROW = re.compile(rf"({_HEXV}),([^,;\n]*),([^,;\n]*),([^,;\n]*),({_HEXV}),((?:{_HEXV}(?: {_HEXV})*)?),({_HEXV}),([^,;\n]*),(yes|no)")


def parse_can_result(text: str) -> dict[str, Any] | None:
    """`can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;` (HEX). A row has nine fields: the id, three whose meaning is
    not known (positions 2 to 4), the length as `0x02` (position 5, it must equal the number of data bytes), the data bytes, the CRC, a field `1` whose
    meaning is not known (position 8) and the text `yes` (position 9, returned as `ack` text). What follows the last `;` (`1,0x7F` was seen, twice, at two
    timebases) is returned as `trailing_text`, its meaning is not known. A row whose length differs from its data count, or whose last field is not `yes`
    (the only other text seen, `no`, came only with garbage replies: the wrong signal type, `can_wrong_signal_shape`, and once at 16:32:18 with `CANL` set on the dominant-low wire, text in docs/protocol-notes.md) returns None."""
    if not text.startswith(_CAN_HEADER):
        return None
    rest = text[len(_CAN_HEADER):]
    parts = rest.split(";")
    trailing = parts.pop().lstrip("\n")  # what follows the last `;` (empty when the reply ends with `;`)
    if len(parts) != 1 or not trailing:
        return None  # one record followed by trailing text was the only shape seen
    records = []
    for i, p in enumerate(parts):
        if i:
            if not p.startswith("\n"):
                return None
            p = p[1:]
        m = _CAN_ROW.fullmatch(p)
        if not m:
            return None
        data = m.group(6).split(" ") if m.group(6) else []
        if m.group(9) != "yes" or int(m.group(5), 16) != len(data):
            return None
        records.append({"id": m.group(1), "length": int(m.group(5), 16), "length_field": m.group(5), "data": data, "crc": m.group(7),
                        "ack": m.group(9), "unexplained_fields": {"2": m.group(2), "3": m.group(3), "4": m.group(4), "8": m.group(8)}})
    if "\n" in trailing or ";" in trailing:
        return None
    out: dict[str, Any] = {"records": records}
    if trailing:
        out["trailing_text"] = trailing
    return out


_CAN_GARBAGE = re.compile(r"\n0x000,0,,0,0x00,,0x[0-9A-F]+,1,no;")


def can_wrong_signal_shape(text: str) -> bool:
    """True for the reply the unit gave on 2026-12-09 when the CAN signal type did not match the wire (id 0x000, length 0x00, no data, ack `no`)."""
    return text.startswith(_CAN_HEADER) and _CAN_GARBAGE.search(text) is not None


_IIS_WORD = re.compile(rf"(Left CH|Right CH),({_HEXV});")


def parse_iis_result(text: str) -> dict[str, Any] | None:
    """`i2s,type,data;\\nRight CH,0x3C5A;\\nLeft CH,0xA5C3;...` (HEX): one `<Left CH|Right CH>,<value>;` line per word, in capture order."""
    lines = text.split("\n")
    if lines[0] != "i2s,type,data;" or len(lines) < 3:
        return None
    words = []
    for line in lines[1:]:
        m = _IIS_WORD.fullmatch(line)
        if not m:
            return None
        words.append({"channel": m.group(1), "value": m.group(2)})
    if any(a["channel"] == b["channel"] for a, b in zip(words, words[1:])):
        return None  # the channels alternated in every observed reply
    return {"words": words}


_MANCH = re.compile(r"manchester,header,data,trailer,error;\n((?:(?:[0-9A-F]+|err),){2,})")


def parse_manchester_result(text: str) -> dict[str, Any] | None:
    """`manchester,header,data,trailer,error;\\nB4,69,` (HEX): the words as `<value>,` each, a trailing comma, no `;`. The header, data,
    trailer and error columns are not separated in the reply (observed with the header, start and trailer sizes at their found values).
    `err` stands for a word the unit marked as an error (seen with a changed start-bit setting)."""
    m = _MANCH.fullmatch(text)
    if not m:
        return None
    return {"words": m.group(1).rstrip(",").split(",")}


_SENT = re.compile(r"sent,sync,state,id,data,crc,pause;\n([0-9A-F]+),([0-9A-F]+),([^,;\s]*),([0-9A-F](?: [0-9A-F])*),([0-9A-F])")


def parse_sent_result(text: str) -> dict[str, Any] | None:
    """`sent,sync,state,id,data,crc,pause;\\n0000,0010,,1 2 3 4 5 A,7` (HEX): five fields (the header names six; no `pause` value), no
    closing `;`. `sync` read `0000` and is not understood; `state` read `0010` for status nibble 0x2; `id` was empty (fast channel)."""
    m = _SENT.fullmatch(text)
    if not m:
        return None
    return {"frames": [{"sync": m.group(1), "state": m.group(2), "id": m.group(3), "data": m.group(4).split(" "),
                        "crc": m.group(5)}]}


# CAN FD and FlexRay, bus 1, HEX (2026-12-10, one unit, frames from a bit-banged ESP32 generator checked offline, no external reference vector). The row is
# split on its commas; only the cell forms seen are accepted, everything else (fewer or more cells, another cell form, a length that differs from the data,
# a last cell other than `yes`, other trailing text) returns None and the caller keeps the raw text.
_CANFD_HEADER = "canfd,id,brs,esi,length,data,crc,ack;\n"
_CANFD_BODY = re.compile(
    r"(0x[0-9A-F]{3}),(0),(1?),([01]),(0?),(0x[0-9A-F]{2}),(0x[0-9A-F]{2}(?: 0x[0-9A-F]{2})*),(0x[0-9A-F]{6}),(0x01|0x03|),(yes);\n(1,0x7F)")


def parse_canfd_result(text: str) -> dict[str, Any] | None:
    """`canfd,id,brs,esi,length,data,crc,ack;\\n0x123,0,1,0,0,0x08,0x12 0x34 ...,0x004BCF,0x01,yes;\\n1,0x7F` (HEX, bus 1): one row of TEN cells for the eight header
    names (the header's first word is the protocol), then a line `1,0x7F`. Cell 1 is the id (three hex digits); cells 2 to 5 (each one of the forms seen in a full row: `0`,
    blank or `1`, `0` or `1`, blank or `0`; a blank cell 2 occurred only in partial rows) and cell 9 (`0x01`, `0x03` or blank) are returned by POSITION under `unexplained_fields`, their meaning is not established
    (the notes say what was seen); cell 6 is the length as `0xNN` and must equal the number of data bytes; cell 7 the data bytes (one or more `0xNN` separated by a
    space); cell 8 the CRC as six hex digits, shown as received; cell 10 the text `yes`. The line after the row (`1,0x7F`) is returned as `trailing_text`. Anything else
    returns None: a row of other length (the partial rows of a slow timebase), the constant garbage record of the frames with bit-rate switching that did not decode,
    a length that differs from the data, any other trailing line (`0` and `1` were seen with rows that are not this shape)."""
    if not text.startswith(_CANFD_HEADER):
        return None
    m = _CANFD_BODY.fullmatch(text[len(_CANFD_HEADER):])
    if not m:
        return None
    data = m.group(7).split(" ")
    if int(m.group(6), 16) != len(data):
        return None
    return {"records": [{"id": m.group(1), "length": len(data), "length_field": m.group(6), "data": data, "crc": m.group(8), "ack": m.group(10),
                         "unexplained_fields": {"2": m.group(2), "3": m.group(3), "4": m.group(4), "5": m.group(5), "9": m.group(9)}}],
            "trailing_text": m.group(11)}


_CANFD_BRS_RECORD = re.compile(r"0x[0-9A-F]{3},0,1,1,1,0x40(?:,0xFF)?(?=,|$)")


def canfd_brs_garbage_shape(text: str) -> bool:
    """True for the constant record the unit answered for CAN FD frames with bit-rate switching that did not decode (2026-12-10, every payload and many timings at
    nominal 100 kbit/s with data 5 Mbit/s): `0x123,0,1,1,1,0x40,0xFF` (only the id changed with the frame, also seen cut after `0x40`). The reply starts with that record
    and is not a decoded frame: it holds a length cell `0x40`, a `1` in cell 5 and the data `0xFF`, and did not vary with the payload sent."""
    return text.startswith(_CANFD_HEADER) and _CANFD_BRS_RECORD.match(text, len(_CANFD_HEADER)) is not None


_FLEXRAY_HEADER = "flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;\n"
_FLEXRAY_BODY = re.compile(r",TSS,([01]{5}),(0x[0-9A-F]{3}),(0x[0-9A-F]{2}),(0x[0-9A-F]{3}),(0x[0-9A-F]{2}),(0x[0-9A-F]{2}(?: 0x[0-9A-F]{2})*),(0x[0-9A-F]{6});")


def parse_flexray_result(text: str) -> dict[str, Any] | None:
    """`flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;\\n,TSS,00100,0x123,0x04,0x3B4,0x05,0x12 0x34 ...,0x6E2112;` (HEX, bus 1, 5 Mbit/s): one row of NINE cells
    ending with `;`: a blank `symbol`, the text `TSS`, `indicator` as five binary digits, `id` (three hex digits), `pl` (two hex digits, the payload length in words: the
    data must have twice that many bytes, at least two), `hcrc` (three hex digits) and `fcrc` (six) shown as received, `cyc` (two) and the data bytes. The cell
    names are the header's own; `indicator` is returned as the text seen, its five positions are not named here (the notes say what was seen). Anything else returns None:
    a shorter row (the partial rows of a slow timebase), a row without its closing `;` (a frame cut by the screen edge), a payload length that differs from the data,
    any other cell form, a header with no row."""
    if not text.startswith(_FLEXRAY_HEADER):
        return None
    m = _FLEXRAY_BODY.fullmatch(text[len(_FLEXRAY_HEADER):])
    if not m:
        return None
    data = m.group(6).split(" ")
    words = int(m.group(3), 16)
    if words < 1 or len(data) != 2 * words:
        return None
    return {"frames": [{"indicator": m.group(1), "id": m.group(2), "pl": m.group(3), "payload_words": words, "hcrc": m.group(4), "cyc": m.group(5),
                        "data": data, "fcrc": m.group(7)}]}


def partial_row_shape(proto: str, text: str) -> bool:
    """True for a CAN FD or FlexRay reply that has its header and a row but is not the full row of its protocol and not the bit-rate-switching garbage record: the
    partial or blank-cell rows seen at 500 us/div (2026-12-10), and the other unparsed rows (a frame cut by the screen edge, bit-rate-switching frames that did not decode)."""
    header = {"CANFd": _CANFD_HEADER, "FLEXray": _FLEXRAY_HEADER}.get(proto)
    if header is None or not text.startswith(header) or len(text) == len(header):
        return False
    if proto == "CANFd" and canfd_brs_garbage_shape(text):
        return False
    parsed = parse_canfd_result(text) if proto == "CANFd" else parse_flexray_result(text)
    return parsed is None


# protocol (canonical spelling of the driver) -> (result key, parser)
PARSERS = {"UART": ("uart", parse_uart_result), "IIC": ("iic", parse_iic_result), "SPI": ("spi", parse_spi_result),
           "LIN": ("lin", parse_lin_result), "CAN": ("can", parse_can_result), "IIS": ("iis", parse_iis_result),
           "MANChester": ("manchester", parse_manchester_result), "SENT": ("sent", parse_sent_result),
           "CANFd": ("canfd", parse_canfd_result), "FLEXray": ("flexray", parse_flexray_result)}


# What decoded whole at which timebase (2026-12-10; each timebase was a new capture): said as an observation, not as an instruction
TIMEBASE_OBSERVED = ("Observed: full rows came back at 10 us/div for FlexRay 5 Mbit/s frames of 24 to 35 us, at 50 us/div for CAN FD at nominal 1 Mbit/s, and at 500 us/div for "
                     "CAN FD at nominal 100 kbit/s without bit-rate switching; at 500 us/div the faster frames came back partial")


def cut_warnings(proto: str, text: str) -> list[str]:
    """Warnings for a reply that looks cut short. Detected where a cut reply was seen: IIC (a reply with its header and a record that does not end with `;`;
    complete replies ended with ` ;`; the cut one was the address only), CAN FD and FlexRay (2026-12-10: a frame cut by the screen edge came back with its data
    cells and no `;`, no CRC and, for CAN FD, no `1,0x7F` line; the CAN FD constant garbage record is not reported as cut).
    A cut result CANNOT be detected from the reply for the others: no cut CAN, UART, SPI or I2S reply was ever seen (the `1,0x7F` after a complete CAN record
    came at two timebases and is not shown to be a cut frame), and the complete LIN, Manchester and SENT replies already end without a `;`."""
    out: list[str] = []
    if proto == "IIC" and text.startswith("i2c,address,data;\n") and len(text) > len("i2c,address,data;\n") and not text.rstrip().endswith(";"):
        out.append("the IIC result has no closing `;`: on 2026-12-09 a frame running past the right edge of the screen came back like this "
                   "(the address only, with no data and no `;`). Fields may be missing: put the whole frame on the screen (a slower "
                   "timebase, or the trigger point earlier) and read again")
    header = {"CANFd": _CANFD_HEADER, "FLEXray": _FLEXRAY_HEADER}.get(proto)
    if header is not None and text.startswith(header) and len(text) > len(header) and ";" not in text[len(header):]:
        if not (proto == "CANFd" and canfd_brs_garbage_shape(text)):
            out.append(f"the {'CAN FD' if proto == 'CANFd' else 'FlexRay'} reply has no `;`: on 2026-12-10 a frame running past the right edge of the screen came back like this "
                       "(its data cells and then nothing: no CRC, no closing `;`). Rows with no `;` were also seen with a frame that was fully on the screen "
                       "(partial rows at 500 us/div, CAN FD frames with bit-rate switching that did not decode), so this says the reply is incomplete, not why. "
                       "Put the whole frame on the screen (for a frame cut at the right edge: a slower timebase or the trigger earlier) and read again. " + TIMEBASE_OBSERVED)
    return out


# UART in HEX, bus 2 only (one read, 2026-12-10): said in the tool result next to the parsed tokens
UART_HEX_NOTE = ("UART in HEX: the bytes come as `0xNN` tokens in capture order for rx and for tx. The shape was read once, on bus 2 (2026-12-10, parity NONE, 19200 baud, 8 data bits, "
                 "one stop bit, four bytes on rx and the same four on tx); an error text in HEX was never seen, so a reply with one is returned raw")

# What a result's fields do not tell, said once per protocol in the tool result (only what the observation supports)
PROTOCOL_NOTES = {
    "IIC": "IIC: the whole frame must be inside the acquired screen; a frame running past the right edge comes back cut (observed 2026-12-09, "
           "the address only). Only a write transaction with acknowledged data bytes, in the HEX format, was observed",
    "CAN": "CAN: the unit's CAN decode reads the signal type (`:DECode:BUS1:CAN:SIGNal`, CANH or CANL) as which level is dominant: with "
           "the wrong one the same frame decoded as garbage (id 0x000, crc 0x76E7, ack no) with a result of the same shape, so a parsed record "
           "is only as good as that setting (CANH = dominant HIGH on the wire, observed; CANL = dominant LOW, observed). Fields 2, 3, 4 and 8 "
           "of a record are returned by position and the text after the last `;` as `trailing_text`: their meaning was not worked out. A record whose length "
           "does not match its data, or that ends in `no`, is not parsed (`no` was seen only on garbage replies: with the wrong signal type, and once at 16:32:18 with `CANL` set on the dominant-low wire)",
    "LIN": "LIN: the `parity` column read `1` for a PID with parity bit P0 = 1; what it means was not established (returned as the text seen). No error frame was decoded, so how a checksum or parity error appears is unknown",
    "IIS": "I2S: a line is labelled `Left CH` for the word-select-low word with LCH LOW (the first line of a capture may be the word-select-high "
           "word). The I2S TRIGGER value is not aligned with these words (see docs/protocol-notes.md)",
    "MANChester": "Manchester: the header, data, trailer and error columns are not separated in the reply; the words come out as one list. "
                  "BITorder MSB gave the words as sent MSB first, LSB the bit-reversed words. A frame's leading bit before the first word is "
                  "counted as data",
    "SENT": "SENT: `sync` (read 0000) is not understood; LENGth counts all nibbles after the calibration pulse (status, data and CRC); how a bad "
            "CRC appears was not seen (the CRC was correct); there is no `pause` value in the row",
    "CANFd": "CAN FD (bus 1, HEX; read on 2026-12-10 from frames of a bit-banged ESP32 generator checked offline, no external reference vector, so neither the generator "
             "nor the decoder is established as right where they differ). A CRC in this result is NOT a CRC check: a frame sent with a wrong CRC came back with that CRC as "
             "received, `yes` in the ack cell and nothing marking it, so a good-looking CRC proves nothing. Cells 2 to 5 and 9 are returned by position in `unexplained_fields`, "
             "their meaning is not established: position 4 read 0 for frames sent without bit-rate switching and 1 for frames sent with it; cell 9 read 0x03 for some "
             "frames and 0x01 for others, for good and wrong-CRC frames alike; a blank cell is not 'nothing found' (blanks appeared in cells 3, 5 and 9 of rows that were "
             "otherwise right and moved between frames). The unit returned the sent data and CRC for frames without bit-rate switching (nominal 100 kbit/s) and for frames with it "
             "at nominal 1 Mbit/s with data 2 Mbit/s and with 5 Mbit/s when the generator switched rate near the middle of the BRS bit; none decoded at nominal 100 kbit/s with data 5 Mbit/s "
             "(docs/protocol-notes.md). A new capture of the bit-rate-switched frames came back partial at 500 us/div and whole at 50 us/div.",
    "FLEXray": "FlexRay (bus 1, HEX, 5 Mbit/s only; read on 2026-12-10 from frames of a bit-banged ESP32 generator checked offline, no external reference vector). `hcrc` "
               "(header CRC) and `fcrc` (frame CRC) are NOT CRC checks: a frame sent with a wrong header CRC and one with a wrong frame CRC each came back with the CRC as received, "
               "decoded otherwise and with nothing marking it. `indicator` is five binary digits, returned as the text seen: `00100` for a frame with neither sync nor startup bit, "
               "`00111` for sync and startup set, `00000` for a null frame (nothing in the reply says `null`); the positions are not named here. The tool has no FlexRay channel A/B "
               "field, so which channel the unit decodes is not known. A new capture of the same frame came back with blank or partial cells at 500 us/div and whole at 10 us/div",
}

# Said when a CAN FD reply starts with the constant garbage record (bit-rate-switching frames that did not decode): the reply is returned raw, not as a frame
CANFD_GARBAGE_NOTE = ("this reply starts with the constant record the unit gave for CAN FD frames with bit-rate switching that did not decode (2026-12-10: `0x123,0,1,1,1,0x40,0xFF`, "
                      "at nominal 100 kbit/s with data 5 Mbit/s): the record holds a length cell 0x40, a 1 in cell 5 and the data 0xFF, and it read the same for every payload tried (only the id changed with the frame). "
                      "It is NOT a decoded frame and is not parsed. Whether the cause is the sender's timing or the unit's decoder is not established (docs/protocol-notes.md)")

# Said when the reply is the header line only (no row)
HEADER_ONLY_HEADERS = {"CANFd": "canfd,id,brs,esi,length,data,crc,ack;", "FLEXray": "flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;"}
HEADER_ONLY_NOTES = {
    "CANFd": "this CAN FD reply is the header line only: it has no rows. That was not seen for CAN FD in the 2026-12-10 runs; for FlexRay it was seen twice (see its note)",
    "FLEXray": ("this FlexRay reply is the header line only: it has no rows. Seen on 2026-12-10 in two states: with the wire idling low between frames (nothing decoded), and "
                "with a 112-byte-payload frame that did not fit on the screen at 10 us/div. The reply itself does not show a cut, so no cut warning is set; it is returned raw"),
}


def header_only_shape(proto: str, text: str) -> bool:
    """True when the whole reply is the header line of CAN FD or FlexRay and nothing else (a trailing line feed allowed)."""
    return proto in HEADER_ONLY_HEADERS and text.rstrip("\n") == HEADER_ONLY_HEADERS[proto]


# Said when the reply has its header and a row that is not the full row (and is not the garbage record)
PARTIAL_ROW_NOTES = {
    "CANFd": ("this CAN FD row is not the full row of ten cells followed by `1,0x7F` (2026-12-10): partial rows, with blank or missing cells, came back at 500 us/div where a new capture "
              "at 50 us/div decoded fully, and for bit-rate-switched frames that did not decode. It is returned raw and is not a decoded frame. " + TIMEBASE_OBSERVED),
    "FLEXray": ("this FlexRay row is not the full row of nine cells ending with `;` (2026-12-10): partial rows (some cells missing, e.g. no id, length or cycle; or no frame CRC) came back at "
                "500 us/div where a new capture at 10 us/div decoded fully. It is returned raw and is not a decoded frame. " + TIMEBASE_OBSERVED),
}

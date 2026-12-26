# SDS2354X HD: first USB probe (read-only)

Findings from a read-only probe of one Siglent SDS2354X HD over USB from macOS
(Apple silicon, Darwin 27). Only queries were sent, plus `*CLS` and one write
to the remote-readout pointer `:WAV:SOUR C1` (which was already `C1`, so
nothing changed). No settings, autoset, calibration, self-test or save/recall
commands were sent. Serials, addresses and local paths are redacted.

> Note added 2026-12-26: this is the record of the first probe (2026-12-07). The LAN socket, untried here, was used later, and a
> spelling listed here as not recognised does not mean the feature is absent (`:HIST?` got no reply; `:HISTory?` answers). Current
> state: ../surface-status.md, ../protocol-notes.md and ../safety.md.

## Identity

```
*IDN?  ->  Siglent Technologies,SDS2354X HD,<serial>,2.5.0.1.2.3.4
*OPT?  ->  0,0,0,0,0,0,0,0,0,0,0
```

- The firmware field is `2.5.0.1.2.3.4`. It is a dotted seven-part string,
  not the `x.y.z.R` style older Siglent instruments report, and there is no
  separate hardware-version field.
- `*OPT?` returns eleven zeros: no options are reported as installed.
- `:SYST:VERS?` returns `1999.0` (SCPI version, not firmware).
- USB: vendor `0xf4ec`, product `0x100c`, high speed (480 Mb/s), one USBTMC
  interface (class `0xFE`/`0x03`/`0x01`, i.e. USB488) with bulk OUT `0x01`,
  bulk IN `0x81` and interrupt IN `0x82`. `GET_CAPABILITIES` returned
  `01 00 00 01 00 00 00 00 00 00 00 00 00 01 07 0f ...`: status success,
  USBTMC 1.0 (`0x0100`), interface and device capability bytes 0 (no
  indicator pulse, not talk-only or listen-only), USB488 1.0 (`0x0100`),
  USB488 interface capabilities `0x07` (488.2, REN_CONTROL, TRIGGER) and
  USB488 device capabilities `0x0f` (SCPI, SR1, RL1, DT1). libusb reports
  `wMaxPacketSize` 64 for all three endpoints even though the link is high
  speed (the real bulk packet size is presumably 512; clients should not rely
  on the descriptor value).

## Transport stack

| Stack | Result |
|---|---|
| pyusb 1.3.1 + `libusb-package` 1.0.30.1 (bundled libusb 1.0.x), hand-written USBTMC framing, no VISA install | Works. Every query, the 20 kB PNG and 20 kB waveform transfers, timeout behaviour and class-specific control requests all worked. No kernel driver claims the device on macOS, so `claim_interface(0)` succeeds directly. |

Other stacks (pyvisa-py, NI-VISA, `python-usbtmc`, LAN on TCP 5025 or VXI-11)
were not tried. The scope is also on the LAN (it has a DHCP lease), so a LAN
transport is available but untested.

Framing used (standard USBTMC): `DEV_DEP_MSG_OUT` (msg id 1, EOM set) for
writes with the command plus a trailing LF, padded to 4 bytes; then
`REQUEST_DEV_DEP_MSG_IN` (msg id 2) and a bulk-IN read for replies, looping
until the EOM bit is set. The tag byte (`bTag`) was checked on every reply.

## Command sets

Both command sets answer on this firmware:

- Modern long/short SCPI (`:ACQ:TYPE?`, `:CHAN1:SCAL?` ...): answered, with
  replies such as `NORMal`, `1.00E+00`, `ONEMeg`.
- Legacy LeCroy-style (`C1:VDIV?`, `TDIV?`, `SARA?` ...): answered, with the
  command echoed in the reply because `CHDR?` is `SHORT` (for example
  `C1:VDIV 1.00E+00V`, `TDIV` returns `1.00E-06S`).

Abbreviations are accepted (`:TIM:SCAL?` for `:TIMebase:SCALe?`), and
`SYST:ERR?` worked with and without the leading colon (other commands were
only tried with a colon). A query the firmware does not know gets **no reply
at all**.

## Error handling and timeout recovery

- An unknown query is silent: the bulk-IN read times out, and the error queue
  gains `-113,"Undefined header;<command>"` (the command is quoted after a
  semicolon, inside the quotes).
- `*ESR?` then reports 32 (command error bit) until read or `*CLS`.
- `SYST:ERR?` returns `0,"No error"` when empty. The queue was empty at
  first contact.
- **No recovery was needed after a timeout.** The next query after an
  unanswered one always worked, with no stale reply and no tag mismatch:
  checked with four unknown queries followed immediately by `*IDN?` and no
  recovery at all. In the survey, 54 timeouts were each followed by a
  recovery step (4 of them with only `clear_halt`, because the abort request
  was malformed, see below; 50 with the full sequence below) and a health
  check, and every health check passed. A late reply never appeared (after one
  idle second following a timeout, `*OPC?` returned `1`).
- Recovery that also worked (used after 50 of the survey timeouts):
  `INITIATE_ABORT_BULK_IN` (control request 3, bmRequestType `0xA2`, the
  endpoint-recipient form; wValue = the tag of the pending request, wIndex =
  `0x81`) returned status `01` (success) with a tag echo, and
  `CHECK_ABORT_BULK_IN_STATUS` returned `01`, then `clear_halt` on both bulk
  endpoints. A first attempt using bmRequestType `0xA1` (interface recipient)
  was rejected by libusb with `Invalid parameter`; that was a bug in the probe
  client, not a device fault.
- `INITIATE_CLEAR` (device clear) was not needed and not used.
- Reply timing: a normal query answers in about 1 to 4 ms; 200 back-to-back
  `*IDN?` queries with no delay all succeeded (median 1.0 ms, max 2.5 ms).
  `*OPC?` took about 10 ms.
- One oddity: legacy `SANU? C1` was answered (`SANU 2.00E+04pts`) but also
  logged `-108,"Parameter not allowed"`.

## Probed commands

Every command sent, from the final run of each. "No reply" rows are queries
the firmware does not recognise (`-113` in the queue each time). Unless noted,
the survey used a 6 s timeout and 120 ms between commands, and drained the
error queue after every query.

| Command | Result | Response | Latency | Error queue afterwards |
|---|---|---|---|---|
| `*IDN?` | answered | `Siglent Technologies,SDS2354X HD,<serial>,2.5.0.1.2.3.4` | 1.3 ms |  |
| `*OPT?` | answered | `0,0,0,0,0,0,0,0,0,0,0` | 2.3 ms |  |
| `*STB?` | answered | `0` | 1.2 ms |  |
| `*ESR?` | answered | `0` | 1.2 ms |  |
| `*OPC?` | answered | `1` | 10.8 ms |  |
| `SYST:ERR?` | answered | `0,"No error"` | 1.3 ms |  |
| `:SYST:ERR?` | answered | `0,"No error"` | 1.3 ms |  |
| `:ACQ:TYPE?` | answered | `NORMal` | 1.7 ms |  |
| `:ACQ:MODE?` | answered | `YT` | 1.7 ms |  |
| `:ACQ:SRAT?` | answered | `2.00E+09` | 3.1 ms |  |
| `:ACQ:MDEP?` | answered | `20M` | 1.7 ms |  |
| `:ACQ:POIN?` | answered | `2.00E+04` | 1.8 ms |  |
| `:ACQ:AVER?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:ACQ:AVER?"` |
| `:ACQ:RES?` | answered | `16Bits` | 2.1 ms |  |
| `:ACQ:SEQ?` | answered | `OFF` | 1.8 ms |  |
| `:ACQ:SEQ:CNT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:ACQ:SEQ:CNT?"` |
| `:ACQ:INT?` | answered | `ON` | 1.8 ms |  |
| `:TIM:SCAL?` | answered | `1.00E-06` | 2.5 ms |  |
| `:TIM:DEL?` | answered | `0.00E+00` | 1.7 ms |  |
| `:TIM:REF:POS?` | answered | `5.00E+01` | 1.8 ms |  |
| `:TIM:WIND?` | answered | `OFF` | 1.8 ms |  |
| `:TIM:WIND:ENAB?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:TIM:WIND:ENAB?"` |
| `:TIM:WIND:SCAL?` | answered | `5.00E-07` | 2.4 ms |  |
| `:TIM:MODE?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:TIM:MODE?"` |
| `:CHAN<n>:SWIT?` (n=1-4) | answered | CH1: `ON`, CH2: `OFF`, CH3: `OFF`, CH4: `OFF` | 1.9-3.6 ms |  |
| `:CHAN<n>:SCAL?` (n=1-4) | answered | `1.00E+00` (same on CH1-4) | 2.0-2.5 ms |  |
| `:CHAN<n>:OFFS?` (n=1-4) | answered | `0.00E+00` (same on CH1-4) | 1.9-2.1 ms |  |
| `:CHAN<n>:COUP?` (n=1-4) | answered | `DC` (same on CH1-4) | 1.9-2.0 ms |  |
| `:CHAN<n>:BWL?` (n=1-4) | answered | `FULL` (same on CH1-4) | 1.9-2.7 ms |  |
| `:CHAN<n>:PROB?` (n=1-4) | answered | `1.00E+00` (same on CH1-4) | 1.9-2.0 ms |  |
| `:CHAN<n>:IMP?` (n=1-4) | answered | `ONEMeg` (same on CH1-4) | 1.8-2.0 ms |  |
| `:CHAN<n>:UNIT?` (n=1-4) | answered | `V` (same on CH1-4) | 1.8-2.0 ms |  |
| `:CHAN<n>:INV?` (n=1-4) | answered | `OFF` (same on CH1-4) | 2.0-2.1 ms |  |
| `:CHAN<n>:SKEW?` (n=1-4) | answered | `0.00E+00` (same on CH1-4) | 1.9-2.1 ms |  |
| `:CHAN<n>:VIS?` (n=1-4) | answered | `ON` (same on CH1-4) | 1.9-2.1 ms |  |
| `:TRIG:MODE?` | answered | `AUTO` | 2.7 ms |  |
| `:TRIG:TYPE?` | answered | `EDGE` | 1.9 ms |  |
| `:TRIG:STAT?` | answered | `Auto` | 2.8 ms |  |
| `:TRIG:EDGE:SOUR?` | answered | `C1` | 3.1 ms |  |
| `:TRIG:EDGE:LEV?` | answered | `0.00E+00` | 3.0 ms |  |
| `:TRIG:EDGE:SLOP?` | answered | `RISing` | 1.8 ms |  |
| `:TRIG:EDGE:COUP?` | answered | `DC` | 1.9 ms |  |
| `:TRIG:EDGE:HLDT?` | answered | `8.00E-09` | 2.5 ms |  |
| `:TRIG:RUN?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:TRIG:RUN?"` |
| `:TRIG:HOLD?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:TRIG:HOLD?"` |
| `:WAV:SOUR?` | answered | `C1` | 3.7 ms |  |
| `:WAV:STAR?` | answered | `0` | 2.8 ms |  |
| `:WAV:INT?` | answered | `1` | 2.8 ms |  |
| `:WAV:POIN?` | answered | `0` | 2.8 ms |  |
| `:WAV:WIDT?` | answered | `BYTE` | 1.5 ms |  |
| `:WAV:MAXP?` | answered | `5000000` | 2.9 ms |  |
| `:WAV:PRE?` | answered | `#9000000346` + 346-byte WAVEDESC block + LF (358 bytes total) | 6.5 ms |  |
| `:WGEN:OUTP?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:OUTP?"` |
| `:WGEN:WAV?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:WGEN:WAV?"` |
| `:WGEN:FREQ?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:FREQ?"` |
| `:WGEN:PER?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:PER?"` |
| `:WGEN:AMP?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:AMP?"` |
| `:WGEN:OFFS?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:OFFS?"` |
| `:WGEN:PHAS?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:PHAS?"` |
| `:WGEN:DUTY?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:DUTY?"` |
| `:WGEN:LOAD?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:LOAD?"` |
| `:WGEN:HIGH?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:WGEN:HIGH?"` |
| `:WGEN:LOW?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:LOW?"` |
| `:WGEN:SQU:DUTY?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:SQU:DUTY?"` |
| `:WGEN:RAMP:SYMM?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:RAMP:SYMM?"` |
| `:WGEN:STAT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:WGEN:STAT?"` |
| `:DVM:STAT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:DVM:STAT?"` |
| `:DVM:ENAB?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DVM:ENAB?"` |
| `:DVM:SOUR?` | answered | `C1` | 3.0 ms |  |
| `:DVM:MODE?` | answered | `DCavg` | 3.6 ms |  |
| `:DVM:CURR?` | answered | `0.00E+00` | 3.1 ms |  |
| `:COUN:STAT?` | answered | `OFF` | 3.3 ms |  |
| `:COUN:ENAB?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:COUN:ENAB?"` |
| `:COUN:SOUR?` | answered | `C1` | 3.2 ms |  |
| `:COUN:MODE?` | answered | `FREQuency` | 3.2 ms |  |
| `:MEAS:MODE?` | answered | `SIMPle` | 3.8 ms |  |
| `:MEAS:STAT?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:MEAS:STAT?"` |
| `:MEAS:ADV:STAT?` | answered | `OFF` | 3.6 ms |  |
| `:MEAS:ADV:P1?` | answered | `ON` | 3.2 ms |  |
| `:MEAS:SIMP:SOUR?` | answered | `C1` | 3.3 ms |  |
| `:DISP:TYPE?` | answered | `VECTor` | 2.5 ms |  |
| `:DISP:GRID?` | answered | `FULL` | 2.4 ms |  |
| `:DISP:INT?` | answered | `50` | 2.5 ms |  |
| `:DISP:PERS?` | answered | `OFF` | 2.5 ms |  |
| `:DISP:PERS:TIME?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DISP:PERS:TIME?"` |
| `:DISP:TRAN?` | answered | `80` | 2.5 ms |  |
| `:DISP:MENU?` | answered | `EMBedded` | 2.6 ms |  |
| `:DISP:COL?` | answered | `OFF` | 2.5 ms |  |
| `:DISP:GRAD?` | no reply (timeout) | none | 6.0 s (timeout) | queue: `-113,"Undefined header;:DISP:GRAD?"` |
| `:DISP:BRIG?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DISP:BRIG?"` |
| `:DISP:INT:GRID?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DISP:INT:GRID?"` |
| `:SYST:DATE?` | answered | `YYYYMMDD` (8 digits) | 1.3 ms |  |
| `:SYST:TIME?` | answered | `HHMMSS` (6 digits) | 1.3 ms |  |
| `:SYST:LANG?` | answered | `ENGLish` | 1.9 ms |  |
| `:SYST:BUZZ?` | answered | `ON` | 1.9 ms |  |
| `:SYST:COMM:LAN:IPAD?` | answered | `"<ip>"` | 1.5 ms |  |
| `:SYST:COMM:LAN:SMAS?` | answered | `"<ip>"` | 1.3 ms |  |
| `:SYST:COMM:LAN:GAT?` | answered | `"<ip>"` | 1.5 ms |  |
| `:SYST:COMM:LAN:DHCP?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:SYST:COMM:LAN:DHCP?"` |
| `:SYST:COMM:LAN:MAC?` | answered | `<mac>` | 1.5 ms |  |
| `:SYST:COMM:LAN:STAT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:SYST:COMM:LAN:STAT?"` |
| `:SYST:VERS?` | answered | `1999.0` | 1.4 ms |  |
| `:SYST:FAN?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:SYST:FAN?"` |
| `:SYST:CLK:SOUR?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:SYST:CLK:SOUR?"` |
| `:DIG?` | answered | `OFF` | 3.1 ms |  |
| `:DIG:STAT?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DIG:STAT?"` |
| `:DIG:THR?` | answered | `TTL` | 3.7 ms |  |
| `:DIG:ENAB?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DIG:ENAB?"` |
| `:DEC?` | answered | `OFF` | 3.4 ms |  |
| `:DEC:STAT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:DEC:STAT?"` |
| `:FUNC1?` | answered | `OFF` | 3.7 ms |  |
| `:FUNC1:OPER?` | answered | `ADD` | 3.6 ms |  |
| `:FUNC1:SOUR?` | answered | `C1` | 2.8 ms |  |
| `:MATH1?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:MATH1?"` |
| `:REF1:SWIT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:REF1:SWIT?"` |
| `:REF1:STAT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:REF1:STAT?"` |
| `:REF:STAT?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:REF:STAT?"` |
| `:HIST?` | no reply (timeout) | none | 6.0 s (timeout) | queue: `-113,"Undefined header;:HIST?"` |
| `:HIST:ENAB?` | no reply (timeout) | none | 6.0 s (timeout) | queue: `-113,"Undefined header;:HIST:ENAB?"` |
| `:MTES?` | answered | `OFF` | 3.4 ms |  |
| `:MTES:ENAB?` | no reply (timeout) | none | 6.0 s (timeout) | queue: `-113,"Undefined header;:MTES:ENAB?"` |
| `:CURS:MODE?` | answered | `MANual,X` | 2.6 ms |  |
| `:CURS:SOUR?` | answered | `C1` | 2.7 ms |  |
| `:BUS?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:BUS?"` |
| `:FFT?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:FFT?"` |
| `C1:VDIV?` | answered | `C1:VDIV 1.00E+00V` | 2.1 ms |  |
| `C1:OFST?` | answered | `C1:OFST 0.00E+00V` | 1.5 ms |  |
| `C1:CPL?` | answered | `C1:CPL D1M` | 1.6 ms |  |
| `C1:ATTN?` | answered | `C1:ATTN 1` | 1.6 ms |  |
| `C1:TRA?` | answered | `C1:TRA ON` | 1.6 ms |  |
| `C1:BWL?` | answered | `C1:BWL OFF` | 1.5 ms |  |
| `C1:UNIT?` | answered | `C1:UNIT V` | 1.5 ms |  |
| `TDIV?` | answered | `1.00E-06S` | 1.5 ms |  |
| `TRDL?` | answered | `TRDL -0.00E+00S` | 1.8 ms |  |
| `SARA?` | answered | `SARA 2.00E+09Sa/s` | 1.5 ms |  |
| `SANU? C1` | answered | `SANU 2.00E+04pts` | 1.9 ms | queue: `-108,"Parameter not allowed"` |
| `INR?` | answered | `INR 8193` | 1.8 ms |  |
| `CHDR?` | answered | `CHDR SHORT` | 1.5 ms |  |
| `TRMD?` | answered | `TRMD AUTO` | 2.0 ms |  |
| `TRSE?` | answered | `TRSE EDGE,SR,C1,HT,OFF` | 2.5 ms |  |
| `TRLV?` | answered | `C1:TRLV 0.00E+00V` | 2.1 ms |  |
| `MSIZ?` | answered | `MSIZ 20M` | 1.4 ms |  |
| `WFSU?` | answered | `WFSU SP,1,NP,0,FP,0` | 1.7 ms |  |
| `:DVM?` | answered | `OFF` | 3.4 ms |  |
| `:WGEN?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:WGEN?"` |
| `:WGEN:WAV:TYPE?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:WAV:TYPE?"` |
| `:WGEN:STATe?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:WGEN:STATe?"` |
| `:COUN?` | answered | `OFF` | 3.3 ms |  |
| `:ACQ:AMO?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:ACQ:AMO?"` |
| `:TRIG:SWE?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:TRIG:SWE?"` |
| `:CHAN<n>:LAB?` (n=1-4) | answered | `OFF` (same on CH1-4) | 2.0-2.0 ms |  |
| `:CHAN1:LAB:TEXT?` | answered | `"1"` | 1.9 ms |  |
| `:DISP:SCR?` | no reply (timeout) | none | 6.2 s (timeout) | queue: `-113,"Undefined header;:DISP:SCR?"` |
| `:HIST:FRAM?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:HIST:FRAM?"` |
| `:SEAR?` | answered | `OFF` | 3.3 ms |  |
| `:PASS?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:PASS?"` |
| `:ZOOM?` | no reply (timeout) | none | 6.1 s (timeout) | queue: `-113,"Undefined header;:ZOOM?"` |
| `:SYST:COMM:LAN:SMASK?` | answered | `"<ip>"` | 2.0 ms |  |
| `:SYST:COMM:LAN:GATEway?` | answered | `"<ip>"` | 1.5 ms |  |

Summary of what the survey shows about subsystems:

- Present and answering: acquisition, timebase, all four channels, edge
  trigger, waveform readout, DVM (`:DVM:SOUR?`/`MODE?`/`CURR?`/`?`), counter,
  measurement mode, display, cursors, search (`:SEAR?`), function/math
  (`:FUNC1?`), mask test (`:MTES?`), decode (`:DEC?`), digital (`:DIG?`,
  `:DIG:THR?`), system date/time/language/buzzer/LAN settings.
- Not recognised on this unit (the names that were tried): every `:WGEN:*`
  form, `:DVM:STAT?`/`:DVM:ENAB?`, `:COUN:ENAB?`, `:HIST*`, `:MATH1?`,
  `:REF1:*`/`:REF:*`, `:BUS?`, `:FFT?`, `:ACQ:AVER?`/`:ACQ:AMO?`, `:TRIG:RUN?`,
  `:TRIG:HOLD?`/`:TRIG:SWE?`, `:SYST:COMM:LAN:DHCP?`/`:STAT?`, `:SYST:FAN?`,
  `:SYST:CLK:SOUR?`. Absence here means these spellings are not valid, not
  necessarily that the feature is missing (the programming guide may use other
  names). The unit reports no options (`*OPT?` all zeros), which is
  consistent with no arbitrary waveform generator.
- Not sent on purpose: `*TST?`, `*CAL?`, `:SYST:SET?`, `*LRN?`.

## Binary block format

- `:WAV:PRE?` returns an IEEE 488.2 definite-length block with a **nine-digit**
  length: `#9000000346`, then 346 bytes, then LF: 358 bytes in all.
- The 346 bytes are a LeCroy-style `WAVEDESC` descriptor, little-endian. It
  starts with the ASCII text `WAVEDESC` at offset 0 and `WAVEACE` (the
  template name) at offset 16; offset `0x24` holds `0x15a` (346, the descriptor
  length); offset `0x3c` holds `0x4e20` (20000, the data length in bytes); the
  text `Siglent SDS` appears at offset `0x4c`; floats such as `1.0`
  (`00 00 80 3f`) appear around `0x9c` and `0x150`. Not decoded further.
- `:WAV:DATA?` returns `#5` + five-digit length (`#520000`), then 20000 data
  bytes, then **two** LF bytes (`\n\n`): 20009 bytes in all. A reader that
  strips one terminator will leave a stray LF, so use the declared length.
- Waveform samples are **signed 8-bit** (`:WAV:WIDT?` is `BYTE`). With the
  input open and 1 V/div, all 20000 samples were -1 or 0 (16980 and 3020),
  a clean zero line with no spikes. As unsigned bytes they read 255 and 0,
  so the sign must be applied.
- `:WAV:STAR?` 0, `:WAV:INT?` 1, `:WAV:POIN?` 0 (meaning all available),
  `:WAV:MAXP?` 5000000.
- Other replies are plain ASCII with a trailing LF: floats as `1.00E-06`,
  keywords in mixed case (`NORMal`, `RISing`, `ONEMeg`), strings in quotes
  (`:SYST:COMM:LAN:*`, `:CHAN1:LAB:TEXT?`).

## Screenshot

- `:PRIN? PNG` works as a query. The reply is a **raw PNG with no `#` block
  header**, followed by one LF. The PNG is 1024 x 600, 20590 bytes (20591 on
  the wire). Strip the final LF before saving.
- It took 1.77 s from query to full reply: almost all of that is the
  scope rendering the image, not transfer time (the transfer itself is tiny).
  Only PNG was tried; `:PRIN? BMP` and the legacy `SCDP` were not needed.
- The screenshot showed a normal user interface: menu bar, C1 trace, timebase
  and trigger boxes, clock, and no error banners.

## Large reads

- Reads of 20 kB (waveform) and 20 kB (PNG) worked with a 1 MiB request size
  and with a 4 KiB request size (the latter exercises multi-message
  reads). Waveform fetch took 0.18 to 0.21 s for 20000 points, which is
  dominated by the scope, not the bus. Three repeated fetches were identical
  in structure.
- Nothing larger than about 20 kB was fetched, so behaviour with the 20 Mpts
  memory depth (several MB) is untested. The scope's `:WAV:MAXP?` of 5,000,000
  points suggests multi-chunk reads with `:WAV:STAR`/`:WAV:POIN` will be needed
  for deep memory.

## Anomalies and health impression

Nothing indicated damage:

- Clean error queue and zero status registers at first contact.
- Every state query that exists returned a sane value (defaults: CH1 on at
  1 V/div, DC, 1 MOhm, 1X; CH2-4 off; 1 us/div; 2 GSa/s; 20 Mpts; AUTO edge
  trigger at 0 V).
- The display renders correctly, and the ADC output with open inputs is a
  flat line.

Things that are odd or worth noting, none of them evidence of damage:

- The firmware string format (`2.5.0.1.2.3.4`) is unlike older Siglent
  versions; compare it with Siglent's release notes before assuming it is
  current.
- The scope's clock was not set to local time.
- `*OPT?` shows no options; whether the unit should have any is not known.
- libusb reports 64-byte packets on a high-speed link (descriptor quirk).
- The firmware ignores unknown queries silently instead of answering with an
  empty line, so every spelling mistake costs a full timeout.

What this probe cannot show: the analog front end, the ADC accuracy, probe
compensation output, fans, ports, the touchscreen or the power supply under
load were not exercised. A function check with a known signal applied is still
needed to rule out shipping damage.

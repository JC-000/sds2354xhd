# Protocol notes: SDS2354X HD over USBTMC

What the instrument does, as observed by a read-only probe of one unit
(`docs/research/probe-findings.md` has the full command log), and what the
driver assumes beyond that. Where the programming guide and the probe
disagree, the probe wins.

## Link

- USB vendor `0xf4ec`, product `0x100c`, high speed, one USBTMC interface
  (class `0xFE`/`0x03`/`0x01`, USB488): bulk OUT `0x01`, bulk IN `0x81`,
  interrupt IN `0x82`. libusb reports 64-byte packets although the link is
  high speed: the transport sizes reads for 512 and never trusts the
  descriptor.
- No kernel driver claims the interface on macOS, so libusb claims it
  directly (pyusb + `libusb-package`, no VISA). On Linux the transport detaches
  `usbtmc` first (untested here).
- Writes: `DEV_DEP_MSG_OUT` with EOM, command plus LF, padded to 4 bytes.
  Reads: `REQUEST_DEV_DEP_MSG_IN`, loop until EOM, check every reply's tag
  and inverse tag. The driver asks for 64 KiB per request, so a multi-megabyte
  reply takes many requests; this is conservative on purpose (other Siglent
  models have hung on very large requests) and tunable (`max_transfer`).
  Within a transfer a **short packet ends it** (shorter than the endpoint packet
  size, a zero-length one included). The first bulk read is one packet (enough
  to learn the size from the 12-byte header); the rest of the declared
  `12 + size` bytes is read in whole packets, so a transfer that ends exactly on
  a packet boundary needs no extra read, and as soon as the declared bytes are
  in, or a short packet has ended the transfer, the transfer is over. Alignment
  padding after the data is tolerated if the device sends it and never waited
  for if it does not; zero-length packets are skipped; a timeout after the
  header is a stalled transfer (`TransportError`), not "no reply". Replies to
  earlier requests are read to their end and dropped. The probe client read
  each transfer with one large bulk read, which is indifferent to padding, and
  did not log transfer lengths, so whether this scope pads is unknown; the fake
  models both and the tests cover every reply length from 1 to 600 bytes in
  each case. All of it has only run against the fake USB device (TODO-VERIFY).
- A reply that arrives *after* its query timed out answers the next request,
  stamped with that request's tag, so the tag check cannot see it, and it can
  look like anything (`1`, `0`, `ON`, `1.00E-06`, an error entry). After every
  missed reply the driver therefore runs a sentinel exchange that cannot be
  confused with a stray (below), then reads the error queue accepting only the
  strict shape `<integer>,"<text>"`; any other reply is a stray and is discarded.
- **Sync at session start and after a missed reply.** Replies can be left in the
  scope's output queue by a killed process, a Ctrl-C in the middle of a query, or
  a failure that was swallowed, and they would answer the next queries one off,
  across sessions. `connect()` therefore syncs before anything else, and the same
  mechanism runs after every missed reply. `SDS2354XHD_SYNC=ese|idn|auto` (default
  auto) selects the method; `sds_identify` and `sds_health_check` report the
  method used, the original `*ESE` read and any notes (`sync`).
  - **"ese"**: discard what is queued (until nothing comes for 0.2 s), read
    `*ESE?` (the original; signed or padded NR1 such as `+0` or ` 32 ` is
    parsed), write `*ESE` with a token, read `*ESE?` discarding every reply until
    the token returns (strays are queued ahead of it, and nothing else the scope
    says looks like it), then write the original back, in a `finally` path, a
    failed restore is noted in `sync_info`, not raised. Tokens use only bits any
    IEEE 488.2 device is expected to implement (OPC, QYE, DDE, EXE, CME) with
    CME set, so they are never 0 or 1, never the original and never the
    previous token (a scope that does not implement bits 1 and 6 still reads them
    back). If the original value is one a crashed sentinel could have left, it is
    noted and restored as found.
  - **"idn"** (the fallback): discard until quiet, then wait for the exact `*IDN?`
    text, then drain the error queue.
  - The `*ESE` method **never declares the scope hung by itself**. A rejection, an
    error-queue entry, a token that does not read back, an unexpected shape or
    silence puts the original back, disables the method for the rest of the
    process (reason in `sync_info["notes"]`) and falls back to "idn"; this is also
    how a missed reply later in the session is handled. Only silence for the
    whole patient `*IDN?` check (2 s, then 20 s on the same sentinel) latches
    `InstrumentUnresponsive`. `SDS2354XHD_SYNC=ese` forbids the fallback and
    raises `ScopeError` instead; `idn` never touches `*ESE`.
  - Cost per session start, counted on the fake (each is one round trip, about
    1.5-3 ms on the real unit, plus the 0.2 s quiet window both share): "ese" 6
    (`*ESE?`, `*ESE n`, `*ESE?`, `*ESE orig`, `:SYST:ERR?`, `*IDN?`), "idn" 3
    (`*IDN?`, `:SYST:ERR?`, `*IDN?`). After a missed reply: "ese" 3 commands
    (`*ESE n`, `*ESE?`, `*ESE orig`), "idn" 1.
  - **TODO-VERIFY, first on hardware:** `*ESE` is IEEE 488.2 but has never been sent
    to this unit and is the first write the package makes. Choose the method there
    (try `SDS2354XHD_SYNC=idn` first if in doubt). Candidate to evaluate, not
    implemented: USBTMC `INITIATE_CLEAR` at connect, the standard way to flush a
    device's I/O buffers. It returned success at USB level on the unit while it was
    hung; its effect on a healthy unit is untested.
  - Assumption not yet checked: the pending reply survives the USBTMC abort the
    transport sends after a timed-out read (`INITIATE_ABORT_BULK_IN`); if this
    firmware drops it, a merely busy scope would be called hung after 22 s. A safe
    read-only check: `screenshot(timeout=0.5)` (the scope needs about 1.8 s to
    render), then read again with a normal timeout and see whether the PNG still
    arrives.
- Queries answer in 1 to 4 ms, `*OPC?` in about 10 ms, `:PRIN? PNG` in
  about 1.8 s, a 20 kpt waveform read in about 0.2 s.

## Silent unknown queries

A query the firmware does not know gets **no reply**: the bulk-IN read times
out and the error queue gains `-113,"Undefined header;<command>"`. `*ESR?`
then shows bit 5 (32) until read or `*CLS`. No recovery was needed in the
probe; the transport still sends `INITIATE_ABORT_BULK_IN` (control request 3,
`bmRequestType 0xA2`, `wValue` = tag of the pending request, `wIndex` = `0x81`),
polls `CHECK_ABORT_BULK_IN_STATUS` (4) and clears both bulk halts after every
timeout, which the probe showed to be harmless. The driver raises `NoReply`
carrying the error-queue text. Every misspelt query therefore costs the full
timeout (default 5 s).

## Busy is not dead

Operations that keep the scope busy (autoset, `*RST`, recall default, memory
depth changes) are sent without reading the error queue, then waited on with
`*OPC?` and a 30 s timeout (TODO-VERIFY that `*OPC?` waits for them), and only
then is the error queue read. Waveform pages and the screenshot get their own
generous timeouts (30 s, 10 s for the preamble, 20 s). A missed reply is not
called a hang until a patient check fails: one `*IDN?` sentinel, waited on for
2 s and then 20 s more (a single sentinel, not a burst, since each extra command
only queues another reply); if it answers, the scope was busy or the query was
unknown, and the stream is back in step. A setter whose confirming read gets no
reply says the setting may or may not have been applied.

## Reply shapes

- Floats: `1.00E-06`. Keywords in mixed case: `NORMal`, `RISing`, `ONEMeg`,
  `DCavg`, `FREQuency`. Booleans `ON`/`OFF`. Strings in quotes (`"1"`).
- `SYST:ERR?` -> `0,"No error"` when empty.
- `*IDN?` -> `Siglent Technologies,SDS2354X HD,<serial>,2.5.0.1.2.3.4`.
  `*OPT?` -> eleven zeros (no options).
- Abbreviations work (`:TIM:SCAL?`), with or without the leading colon for
  `SYST:ERR?`. Both the tree-style and the legacy LeCroy-style dialects
  answer; the driver uses only the tree style.

## The hang

On the real scope, `:CURSor:IXDelta?` and `:CURSor:MITem?` sent while cursors
were off logged `-200,"Execution error"` and then the whole SCPI processor
stopped answering (`*IDN?` included). The hang is total: the display froze, the
front panel was dead, unplugging USB did not help, and only a forced power-off
recovered it (all settings were intact afterwards). USBTMC abort, device clear
and close/reopen all reported success at the USB level but did not restore SCPI.
The class is wider than "values": `:CURS:MIT?` is a
setting query for one cursor mode. The driver and the fake therefore treat any
value, result, list, statistics or cursor query of a possibly disabled feature
as dangerous (docs/safety.md), and the fake models the hang (cursor queries
observed; measurement values, DVM and counter readings with the function off,
and edge-trigger queries under another trigger type are *assumed* to be in the
same class: not observed).

When a missed reply is followed by silence on `*IDN?` for the whole patient
check, or by a `-200` in the error queue (the signature observed on the real
unit: `-200` logged, then silence), the driver raises `InstrumentUnresponsive`
(not answering / probably hung, do not retry, forced power-off required) on the
first call and refuses to send anything more through that `Scope`. The MCP
server latches the same state (per process: the CLI and other server instances
do not see it) until `sds_health_check` passes; persistent USB transport
failures (two in a row) latch it too. Setting and clearing the latch happen
under the server's lock.

## Binary formats

| Query | Reply |
|---|---|
| `:WAV:PRE?` | `#9` + nine digits (`000000346`) + 346-byte WAVEDESC + LF |
| `:WAV:DATA?` | `#5` + five digits + data + **two** LF |
| `:PRIN? PNG` | a raw PNG, no `#` header, + one LF |

The block parser uses the declared length (never strips terminators blindly,
since sample bytes can equal `0x0A`), skips a stale LF before the `#`, and
refuses truncated blocks. The PNG is cut after its `IEND` chunk.
Samples with `:WAV:WIDT BYTE` are **signed 8-bit** (an open input gave only
-1 and 0). **Measured on hardware:** the WAVEDESC reports codes per division
7680 and 16 ADC bits in both BYTE and WORD width; WORD samples are
little-endian (`:WAV:BYT?` answers `LSB`) with the 12-bit value left-aligned in
the 16-bit word (low nibble zero in all 30 000 samples read), scaled at 7680
codes per division directly; BYTE equals the word shifted right by 8, i.e. 30
codes per division. The WORD data block has the same shape as BYTE (`#5`-style
header, data, two LF) and `:WAV:PRE?` is `#9000000346` + 346 bytes + one LF. The WAVEDESC layout and the voltage formula are in
`src/siglent_sds2354xhd/wavedesc.py` with the guide revision cited.

The real descriptor (CH1 at 1 V/div, `:WAV:WIDT BYTE`) is committed as
`tests/fixtures/wavedesc_c1_byte.bin`. It says **codes per division 7680.0 and
ADC bits 16**: the 12-bit ADC's 480 codes per division left-aligned in 16 bits.
A BYTE sample is the top byte of that 16-bit value, so BYTE codes are scaled at
`7680 / 2**(16 - 8) = 30` codes per division (full scale -128..127 is about
8.5 divisions). The first implementation used 7680 for BYTE and made every
BYTE voltage 256 times too small; no value of "30 vs 480" from the guide
applies. The fixture was inspected field by field: the only text is `WAVEDESC`,
`WAVEACE` and `Siglent SDS`, the timestamp area is zero and there is no serial
number, so nothing was removed. (A constant `0xCDAB` at offset 0x5c is
presumably a template marker.)

**Off channels (measured on hardware):** selecting a channel that is off as the
waveform source and reading it switched that channel **on** (and halved the
sample rate and memory depth as a consequence); the reply was a 24-byte non-block
text of the form `C2:WF DAT2,#90000000` plus LF. So the driver checks
`:CHANn:SWIT?` before it sends `:WAV:SOUR`, and a previous waveform source that
is off is not selected again when the pointers are restored.

## Waveform read sequence

0. The channel must be on (checked first, before any `:WAV:SOUR` is sent).
1. Remember `:WAV:SOUR?`, `:WIDT?`, `:STAR?`, `:POIN?`, `:INT?`, `:BYT?`
   (restored afterwards, except a source that is off).
2. `:ACQ:POIN?` gives the record length, `:WAV:MAXP?` the per-read limit
   (5 000 000 here). Pages are `min(MAXP, 1 000 000, remaining)` points.
3. `:WAV:SOUR Cn`, `:WAV:WIDT`, `:WAV:STAR`, `:WAV:POIN`, then `:WAV:PRE?`.
4. For each page: `:WAV:STAR k`, `:WAV:DATA?`. The announced page size is
   never trusted (ngscopeclient reports firmware that ignores it): `STAR`
   advances by the points that actually arrived.
5. The channel must be on first (a waveform read of a disabled channel is not
   attempted). `:WAV:INT 1` is set (and restored) so the preamble interval is
   1; WORD also sends `:WAV:BYT LSB` (the query answers LSB; the setter is
   TODO-VERIFY) and carries on with a warning if the scope rejects it.
6. Time of sample `i`: `t0 + i*dt`, `t0 = delay - timebase*10/2 + start*dt`
   (guide EN11G p.759). `dt` = data interval / `:ACQ:SRAT?`, not the float32
   preamble interval (which drifts by 0.57 sample over 20 Mpts); a disagreement
   above 0.1 % is reported as a warning.

## Not yet verified on hardware

Every item is marked `TODO-VERIFY` in the code. The first probe sent only
queries (plus `*CLS` and `:WAV:SOUR C1`), so **no setter has been run on the
instrument**.

Setters (spelling from the guide; the matching queries were probed):
- All channel setters (`:CHANn:SWIT/SCAL/OFFS/COUP/BWL/PROB/IMP/UNIT/INV/
  SKEW/LAB/LAB:TEXT`). The probe ratio is sent as `:CHANn:PROB VALue,<ratio>`
  (or `DEFault`), the form in the guide (EN11D p.57).
- `:TIM:SCAL/DEL/REF:POS/WIND/WIND:SCAL`, and `:TIM:WIND:DEL` (neither setter
  nor query probed).
- `:ACQ:TYPE/MDEP/INT/SEQ`, `:ACQ:SEQ:COUN` (not probed; `:ACQ:SEQ:CNT?` was
  undefined, `:ACQ:AVER` is undefined, so no average count is offered). Whether
  memory depth can change in the current run state.
- `:TRIG:MODE/TYPE/EDGE:SOUR/LEV/SLOP/COUP/HLDT`. Whether a hold-off enable
  exists.
- `:DVM`, `:DVM:SOUR`, `:DVM:MODE`, `:COUN`, `:COUN:SOUR`, `:COUN:MODE`.

Acquisition control:
- `:TRIG:RUN`, `:TRIG:STOP` (the `?` forms are undefined, as expected for
  commands). `single` = `:TRIG:STOP` then `:TRIG:MODE SING` (the sequence
  ngscopeclient uses). `force_trigger` = `:TRIG:MODE FTRIG`: whether the mode
  reverts afterwards (AUTO/NORMal are put back; SINGle is not re-armed).
- `:AUToset` spelling and whether `*OPC?` waits for it; `*RST` duration and
  `*OPC?` after it; `:RECall:FDEFault`.

Queries not probed:
- `:MEAS?`, `:MEAS ON|OFF` (guide p.336), `:MEAS:SIMP:ITEM <item>,ON`,
  `:MEAS:SIMP:VAL? <item>` and the `:MEAS:SIMP:SOUR` setter; the reply for a
  value it cannot compute. The driver switches the item on before reading (the
  guide says the value is the one shown on the screen) and never reads while
  measurement is off; if `:MEAS?` goes unanswered it refuses.
- `:COUN:CURR?` (the counter reading; read only while the counter is on, and not
  in the raw allow-list). `:MEAS:SIMP:ITEM` cannot be queried, so the driver
  switches the items it used off again (an item the user already had on the
  screen is switched off too) unless `leave_on`.

Waveform:
- WAVEDESC fields marked TODO-VERIFY in `wavedesc.py` (everything not
  consistent with the one capture), in particular the vertical and horizontal
  offsets, `comm_order`, `comm_type` for WORD, and the sequence-mode fields. The
  capture has probe 1.0 at both offset 328 and 336; offset 328 is the guide's.
- Whether the guide's formula multiplies the offset by the probe ratio, and
  the probe setter form `:CHANn:PROB VALue,<n>` / `DEFault` (guide EN11D p.57).
- What `:ACQ:RES? 16Bits` means for the 12-bit ADC.
- Sign of the trigger delay in the time axis.
- Behaviour with 20 Mpt records (several MB per page), and whether
  `:WAV:INT` other than 1 changes the preamble interval.
- Sequence-mode frames.
- Whether the scope locks its front panel during transfers (seen on another
  HD model).

## What the first live session should verify, in order

1. **Choose the sync method** (`SDS2354XHD_SYNC`): does `*ESE?` answer, does
   `*ESE <n>` then `*ESE?` return `n`, is the original value put back; compare with
   `idn`; read `sync` in `sds_health_check`. Consider `INITIATE_CLEAR` at connect
   (not implemented).
2. `sds_identify`, `sds_status` (read-only typed paths), one command at a time.
3. The abort check above (does a reply survive the USB abort?).
4. A WORD and a BYTE waveform read of a channel that is on, then a screenshot.
5. Only then typed setters, one at a time, reading each back: probe ratio form,
   timebase, trigger, then acquisition (memory depth with `*OPC?`), then `:MEAS?` and
   the measurement items (probe `:MEAS?` read-only first), DVM and counter.
6. Run control (`:TRIG:RUN/STOP`, single, force) and, last, autoset, reset, recall
   default with the owner present.
Triggering on a channel that is off (`set_trigger(source=)`) is deliberately not gated:
it is legitimate, unlike reading the channel's waveform.
Avoid Ctrl-C in the middle of a command; if a call fails with "replies are out of
step", run `sds_health_check` (it syncs) before anything else.

## Exercised only offline

Behaviour of this package that exists only against the fakes: packet-aware
reads (both padding and non-padding devices) and the abort/clear recovery
(`tests/fake_usb.py`), the sentinel resync, busy-versus-dead, the unresponsive
latch, the file confinement. Treat these as designed, not proven, until a live
session has exercised them.

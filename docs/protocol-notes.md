# Protocol notes: SDS2354X HD over USBTMC

What the instrument does, as observed on one unit, first by a read-only probe
(`docs/research/probe-findings.md` has the full command log) and then in live
sessions, and what the driver assumes beyond that. Where the programming guide
and the unit disagree, the unit wins.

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
  **Measured on hardware** (first live session, macOS, libusb 1.0): the bulk-IN endpoint
  delivers **64-byte packets** and every bulk read returns at most one packet, however
  much is asked for (a 74-byte `*IDN?` transfer came back as reads of 64 and 12 bytes),
  so a short read is **not** the end of a transfer: the declared `12 + size` bytes are
  authoritative and reading goes on until they are in. The device **pads transfers to
  4 bytes** (76 bytes received for 74 declared, 24 for 21), the padding arriving in the
  same read as the data. A transfer of exactly a multiple of 64 bytes (every full 64 KiB
  transfer) is followed by a **zero-length packet**, which the next transfer's first read
  returns as an empty read and skips; each 64 KiB transfer also starts with a 12-byte
  read of just the header. Bytes before a valid header (the tail of a transfer abandoned
  by a killed process, measured: `implausible transfer size 775106098`) are dropped by
  scanning for a header with the expected tag. The reader asks for whole packets (the
  rounded-up remainder), tolerates padding and zero-length packets, and treats a timeout
  after the header as a stalled transfer.
  **Throughput** is set by the 64-byte reads: about 0.6 MB/s (BYTE) and 0.5 MB/s
  (WORD), roughly 100 us per read. 100 kpts BYTE 0.26 s, 1 Mpts 1.65 s, 2 Mpts 3.1 s,
  **20 Mpts (the whole 20M record, 20 pages of 1 Mpts) 33 s**; `:WAV:MAXP?` is 5 000 000
  but pages are capped at 1 Mpts (about 1.7 s BYTE, 3.5 s WORD, inside the 30 s page
  timeout).
- **Sync at session start and after a missed reply.** Replies can be left in the
  scope's output queue by a killed process, a Ctrl-C in the middle of a query, or
  a failure that was swallowed, and they would answer the next queries one off,
  across sessions. `connect()` therefore syncs before anything else, and the same
  mechanism runs after every missed reply. `SDS2354XHD_SYNC=ese|idn|auto` (default
  auto) selects the method; `sds_identify` and `sds_health_check` report the
  method used, the original `*ESE` read and any notes (`sync`).
  - **"ese"**: discard what is queued (until nothing comes for 0.05 s), read
    `*ESE?` (the original; signed or padded NR1 such as `+0` or ` 32 ` is
    parsed), write `*ESE` with a token, read `*ESE?` discarding every reply until
    the token returns (strays are queued ahead of it, and nothing else the scope
    says looks like it), then write the original back, in a `finally` path, a
    failed restore is noted in `sync_info`, not raised. Tokens use only bits any
    IEEE 488.2 device is expected to implement (OPC, QYE, DDE, EXE, CME) with
    CME set, so they are never 0 or 1, never the original, never the previous
    token, never the value just read from `*ESE?` and never a token in the
    leftover record (a token equal to a value already in the register would not
    show that its own write arrived; fixed 2026-12-09, it had shown up as a
    flaky test: 2 failures in 20 runs observed; 1 in 16 is the computed chance) (a scope that does not implement bits 1 and 6 still reads them
    back). If the original value is one a crashed sentinel could have left, it is
    noted and restored as found.
  - **Over USB the `*ESE` route is switched off for the whole PROCESS** (a class attribute; over LAN only for that session) by the first problem it meets: a later session of
    the same process, or a later sync in the same session, makes no `*ESE` exchange and its note says so ("`*ESE` sentinel not tried in
    this sync: it was disabled earlier in this process (<reason>); this sync made no `*ESE` exchange"). No safety reason for the process-wide scope
    is written down anywhere; it is the plain "do not retry a method that failed". The error-queue reason is worded as what is
    known: the queue is not read before the exchange, so an entry queued earlier (stage 3, 2026-12-08, run 3a2: the `-113` of a killed
    process's unknown query) is found after it and also switches the route off, and the exchange itself is not shown to have failed.
    The old note ("the scope queued errors during the `*ESE` exchange") was repeated by every later session of the runner process
    although their wire logs show no `*ESE` exchange (stage 3, runs 3b, 3c1-3c3). Consequence for a long-lived process (the MCP
    server): one stray entry costs it the `*ESE` route until it is restarted (the `*IDN?` route is used instead).
  - **An interrupt (Ctrl-C, `SystemExit`) inside the exchange is the one case where
    the original is NOT written back**: a command may be in flight, so nothing more is
    sent (docs/safety.md, "Interrupts"). `*ESE` then holds the token (32 plus any of
    1, 4, 8, 16: a value from 32 to 61). The original and the token are in the
    leftover record (docs/safety.md) BEFORE the token is written, so the next sync
    by this route, in this object, a new session or another process, that reads
    EXACTLY the recorded token writes the original back; the same after a process
    killed inside the exchange or a put-back that failed. Any other value read (a
    token-shaped one included) is taken as found and the entry dropped. If the
    record cannot be written the exchange goes ahead all the same (the stronger
    sync is kept) and the sync notes and status say the original was not recorded;
    an exchange that finds the entry still applying keeps its original and the
    earlier token beside its own, so two cut-offs in a row do not lose it. (0 is
    the original on this unit; `*RST` and the factory default do not touch `*ESE`;
    TODO-VERIFY whether a power cycle resets it: if it does, the token is gone and
    the entry is dropped, which is the designed outcome.)
  - **"idn"** (the fallback): discard until quiet, then wait for the exact `*IDN?`
    text, then drain the error queue.
  - The `*ESE` method **never declares the scope hung by itself**. A rejection, an
    error-queue entry, a token that does not read back, an unexpected shape or
    silence puts the original back, disables the method for the rest of the
    process (over LAN: of the session; reason in `sync_info["notes"]`) and falls back to "idn"; this is also
    how a missed reply later in the session is handled. Only silence for the
    whole patient `*IDN?` check (2 s, then up to 20 s more in re-sent tries of at most 5 s: a reply whose request timed out is lost) latches
    `InstrumentUnresponsive`. `SDS2354XHD_SYNC=ese` forbids the fallback and
    raises `ScopeError` instead; `idn` never touches `*ESE`.
  - Cost per session start, counted on the fake (each is one round trip, about
    1.5-3 ms on the real unit, plus the 0.05 s quiet window both share): "ese" 6
    (`*ESE?`, `*ESE n`, `*ESE?`, `*ESE orig`, `:SYST:ERR?`, `*IDN?`), "idn" 3
    (`*IDN?`, `:SYST:ERR?`, `*IDN?`). After a missed reply: "ese" 3 commands
    (`*ESE n`, `*ESE?`, `*ESE orig`), "idn" 1.
  - **Measured on hardware:** `*ESE?` answers a plain `0`; `*ESE 44` then `*ESE?` reads
    back `44`; the original (0) is written back and a fresh session reads 0 again, with
    no error-queue entry anywhere. `auto` therefore uses "ese". Session start costs
    about 130 ms with "ese" and 69 ms with "idn" (median of five, including the 50 ms
    quiet window and the `*IDN?` identity check); a command round trip is about
    1.0 ms (`*IDN?` median over 50). Candidate to evaluate, not implemented: USBTMC
    `INITIATE_CLEAR` at connect; it returned success at USB level on the unit while it
    was hung, its effect on a healthy unit is untested.
  - **Measured on hardware: a reply whose request timed out is LOST.** After
    `:PRIN? PNG` with a 0.5 s timeout the PNG (ready after about 1.8 s) never came back
    on a later read, with the abort and clear_halt, with clear_halt only, and with
    neither. So late replies do not desync the stream on this unit (the stale-tag glitch
    the mapper saw was something else), and waiting longer on the same request cannot work:
    the patient check **re-sends** the sentinel (one try of 2 s, then tries of at most
    5 s up to 20 s). The late-reply tests in the suite model a firmware that queues them
    (`late_next`) as well as this one (`lose_next`).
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
`*OPC?` and a 30 s timeout (measured: `*OPC?` does wait: autoset 3.46 s, a memory-depth change 0.9 s), and only
then is the error queue read. Waveform pages and the screenshot get their own
generous timeouts (30 s, 10 s for the preamble, 20 s). A missed reply is not
called a hang until a patient check fails: the sentinel is sent, waited on for 2 s and
then re-sent for up to 20 s more in tries of at most 5 s (re-sent because a reply whose
request timed out is lost); if it answers, the scope was busy or the query was
unknown, and the stream is back in step. A setter whose confirming read gets no
reply says the setting may or may not have been applied.

**Just after power-on (observed once, 2026-12-09).** The unit appears on USB (the host lists it) before it answers. A `:TRIG:STAT?` sent about 5 s after the unit
re-appeared on USB got no reply and `-200` was logged (the log shows the failure at 11:15:01, a call that took 5.38 s in all; the "about 5 s after the unit re-appeared" is the
session's own account of the launch, not in the log), so the driver then reported "probably hung" and sent nothing more; the unit was fine once it had finished booting (a health
check at 11:34:48 was clean, and the owner confirmed it had booted). Since the rule change described in "No reply plus execution error" below, a missed reply
with `-200` whose follow-up the unit answers is `NotApplicableNow` (nothing is latched; the error text states what was observed, lists this booting case among the
ones seen, and says that a unit just powered on needs time: wait and try again): after a power cycle, wait until the unit has booted before the first session, as before.
A `:TRIG:STAT?` is a query that always applies, so this case is a unit that is not ready, not a query that does not apply.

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

One unit, one firmware (`*IDN?` version field `2.5.0.1.2.3.4`), a handful of
observations. Everything below is what was seen, not a rule of the firmware.

**What hangs it: a single `:CURSor:MITem?`, with cursors off (three times) and with cursors ON (once, see below): every send so
far hung the unit (five hangs in all: four single sends, plus the 2026-12-07 sequence that included it with cursors off).** A lone
`:CURSor:MITem?` with cursors OFF stopped the whole SCPI processor (`*IDN?`
included, display, touch and keys too) until a forced power-off. It was sent
first and alone, after `:CURSor?` answered `OFF` and `:CURSor:TAGStyle?` answered
`FOLLowing` (both of those are safe with cursors off). Reproduced three times:
2026-12-08 22:12 (no abort sent), 2026-12-09 03:33 (the driver's USBTMC abort and
clear-halt sent after the 6 s timeout) and 2026-12-09 03:41. Earlier, on
2026-12-07, `:CURSor:IXDelta?` (twice, `-200` logged, scope still answering)
and then `:CURSor:MITem?` (twice) froze it: that sequence is why the first
guards existed, but the three single-query runs show the second query alone is
enough. (Live-run logs of the three runs; not committed.)

- **No software recovery.** The abort and clear-halt after the timeout did not
  rescue it (the 03:33 run: `*IDN?` then got no reply in 10 s). Earlier,
  device clear and close/reopen did not help either, and a USB unplug did not.
  Only press-and-hold on the power key did (channel and trigger settings were as
  found afterwards; `*ESE` and the `:WAV:` pointers were not: see below).
- **The frozen clock, one timed observation.** In the third run the scope clock
  had been checked against the host just before (0.33 s behind); the query went
  out at 03:41:43.149 host time (about 03:41:42.8 scope time); the owner, before
  being told the send time, read the frozen clock as 03:41:42, which matched the
  send time to the second. The first run's frozen clock was read as 22:12:13
  against a send at 22:12:18 host time, with no clock check before it: about 9 s
  earlier than expected, unexplained (a misread is one possibility). Nothing more
  general than this is known about when the display freezes.
- **Cursors ON, 2026-12-09 (one unit, one mode: `MANual,X`, cursors switched on at
  the front panel, a 1 kHz square wave on C1).** Each query sent once, the unit
  alive and the error queue empty after each (live-run log of the cursor probe,
  not committed): `:CURSor:MODE?` -> `MANual,X`; `:CURSor:SOURce1?` -> `C1`;
  `:CURSor:X1?` -> `-6.50E-04`; `:CURSor:X2?` -> `5.00E-05`; `:CURSor:XDELta?` ->
  `7.00E-04`; `:CURSor:IXDelta?` -> `1.429E+03`; `:CURSor:Y1?`, `Y2?` and
  `YDELta?` -> `***` (not applicable in X mode). These six reads are verified in
  that mode only; other modes (track, measure, manual Y and XY) and the Y values
  were never tried at that point. Of the cursor setters only on/off and the X positions were sent at 13:22:40
  ("Verified live on 2026-12-09"). The other modes, their values and the mode, axis, source and Y setters were run
  at 15:20 ("The 2026-12-09 probe sweep").
  - **`:CURSor:SOURce2?` in the MANual modes: no reply and `-200`, seven times, and the unit
    stayed alive; it answered in TRACk and MEASure modes** (probe log 2026-12-09, 15:2x, the lines around 1554 to 1580; the other five
    silences were 15:20:04 in `MANual,X`, 15:20:13 in `MANual,Y` and 15:20:17, :28 and :32 in `MANual,XY`). The two at 12:13:36 and 12:15:58 in `MANual,X` (once through `sds_cursors` at 12:13:36, once alone at
    12:15:55; the clock kept counting, traces stayed live, the owner's keys
    worked, `*IDN?` answered; the exact time of the second is 12:15:58 in the probe log). It is not a hang. The driver had called it one
    ("probably hung", the old `-200` rule) and stopped; that rule was replaced on 2026-12-09 (see "No reply plus execution error").
    The driver sends the query only in the TRACk and MEASure modes (the state read and the value read); in the
    MANual modes it is not sent (it only costs a timeout) and source 2 is reported as null with a note.
    The guide documents the query without saying in which modes it applies.
  - **`:CURSor:MITem?` with cursors ON (`MANual,X`), 2026-12-09 12:16: no reply, then
    `:SYST:ERR?` and `*IDN?` silent: hung, forced power-off.** With the three
    single sends with cursors OFF (2026-12-08 22:12, 2026-12-09 03:33 and 03:41) that is four single sends, four
    hangs, in both cursor states, and the 2026-12-07 sequence (cursors off) is a fifth hang that included it. Whether it answers in a measure cursor mode is unknown
    and must not be tried casually. No path sends it, in any cursor state; the set
    form `:CURSor:MITem <...>` was never sent and is refused too.
  - **Cursors stayed ON across the forced power-off** (`:CURSor?` read ON at
    12:33:38), so cursors being ON at the next session says nothing about the
    cursors having been switched on by a person in that session.
- **Cursor queries other than these:** the 2026-12-07 `IXDelta?` logged `-200`
  with cursors OFF and the unit kept answering. The queries that were observed to
  answer with cursors off are `:CURSor?`, `:CURSor:TAGStyle?`,
  `:CURSor:XREFerence?` and `:CURSor:YREFerence?` (docs/research/command-matrix.md), and, on
  2026-12-09 15:08:17, `:CURSor:MODE?` (`MANual,X`) and `:CURSor:SOURce1?` (`C1`). With cursors off `X1?`, `X2?`, `XDELta?`, `IXDelta?` and `Y1?`
  each got no reply and `-200`, and the unit was alive after each (see "No reply plus execution error"). They all still
  count as value queries (guarded: the guard saves the timeout). With cursors ON they
  were answered in all five modes at 15:20 ("The 2026-12-09 probe sweep").
- **Guard in the driver:** the raw path (`sds_raw_query`, CLI `raw`) carries no
  cursor value query at all, only `:CURSor?`, `TAGStyle?`, `XREFerence?` and `YREFerence?`
  (`MODE?` and `SOURce1?` are not on it, although they answered with cursors off). The
  typed methods go through `Scope.query`, which reads `:CURSor?` immediately
  before every cursor value query and sends nothing unless the answer is exactly
  ON (silence, OFF, or anything else: nothing more is sent). No flag, no
  environment switch. Text that is not one line of printable ASCII is refused
  before anything is written (a line break may run the second line as a new
  message, never tested), every `;`-separated segment is examined (the older
  LeCroy-style cursor names `CRVA`, `CRMS`, `CRST`, `CRAU` and `CURSOR_...`
  count too, with or without a `C1:` prefix; whether this firmware implements
  them is unknown), and the write path refuses a `?` ANYWHERE in the text, quoted
  or not (so no write can leave a reply queued for the gate read to mistake for
  its own); the one exception is the self-calibration close-out `*IDN?`. Whether
  the firmware treats a `;` or `?` inside a quoted string as a separator or a
  query was never tested and must not be, so labels and file names may not
  contain `;`, `?`, `'` or `"` (the driver refuses them before anything is sent).
  `query` and `_query_bytes` also refuse any `;` (no compound queries). It is not
  atomic: a person at the front panel can switch cursors off between the read and
  the query.
- **A reply cut off mid-transfer:** a transfer that fails part way
  through a reply (`TransportError`, not silence) now marks the `Scope` out of
  step until `sync()`; a plain timeout is still handled by the sentinel sync.

**Value queries of other features that are off: none hung (five tried on 2026-12-08, more on 2026-12-09, below).** One
run each on 2026-12-08 (22:10, healthy unit; live-run log, not committed), each
followed by a liveness check that passed. The source channel of the DVM and the
counter was not read in those runs (presumably the default, on):

| Query | State | Reply |
|---|---|---|
| `:DVM:CURRent?` | DVM OFF | `0.00E+00` |
| `:MEASure:SIMPle:VALue? PKPK` | measurement OFF | `The number of measurements is zero` |
| `:MEASure:ADVanced:P1:VALue?` | measurement OFF, mode SIMPle (item P1's own switch reads ON) | `0.000000E+00` |
| `:TRIGger:EDGE:LEVel?` | trigger type PULSe (no other non-EDGE type tried) | `0.00E+00` |
| `:COUNter:CURRent?` | counter OFF | `0.00E+00` |

(The counter query had also answered `0.00E+00` in the earlier scan.) So the
driver does not treat these as hang risks: the typed readings (`dvm()`,
`counter()`, `advanced_values()`) report an off feature as off instead of passing
a meaningless zero or a stale value on, and the raw path answers the DVM, counter and edge level
readings without any manual step. On 2026-12-09 15:08 the other feature-off queries (statistics, search, history, mask,
decode, edge fields under other trigger types) were sent too: see "No reply plus execution error" below. What is still
never tried: `:TRIGger:EDGE:LEVel?` and the other edge fields under the remaining trigger types, and a DVM or counter
reading whose source channel is off (whatever the feature state): those keep an automatic check that refuses and says so.
(Since 2026-12-09, see "Verified live on 2026-12-09" below, mask counts, search event, history frame and time
and the UART decode result were also sent once each with their feature ON.)

When a missed reply is followed by silence on `*IDN?` for the whole patient
check, or by silence on any later step of the follow-up (the error-queue read, the final `*IDN?`; the signature observed on the real
unit for `:CURSor:MITem?`: no reply, then nothing), the driver raises `InstrumentUnresponsive`
(not answering, do not retry, forced power-off required) on the
first call and refuses to send anything more through that `Scope`. A follow-up that is answered in full, with `-200` and
nothing else in the queue, raises `NotApplicableNow` instead and latches nothing. The MCP
server latches the hang state (per process: the CLI and other server instances
do not see it) until `sds_health_check` passes; persistent USB transport
failures (two in a row) latch it too. Setting and clearing the latch happen
under the server's lock.

### No reply plus execution error: not a hang (2026-12-09)

One unit, one firmware. The driver used to assume that "a query gets no reply and the error queue then shows `-200`" is how a hang
begins, and latched "probably hung". The live logs show otherwise. Every row is a query that got no reply, with `-200,"Execution error"`
in the queue, and the unit answering the next queries normally (error-queue read, `*IDN?`):

| Query | State | When (log) |
|---|---|---|
| `:HISTory:TIME?` | history OFF | 15:08:07 (probe log) |
| `:CURSor:X1?` | cursors OFF | 15:08:20 |
| `:CURSor:X2?` | cursors OFF | 15:08:24 |
| `:CURSor:XDELta?` | cursors OFF | 15:08:27 |
| `:CURSor:IXDelta?` | cursors OFF | 15:08:31 |
| `:CURSor:Y1?` | cursors OFF | 15:08:34 |
| `:CURSor:SOURce2?` | cursors ON, `MANual,X` | 12:13:36 (MCP log), 12:15:58 (cursor probe log), 15:20:04 (probe log) |
| `:CURSor:SOURce2?` | cursors ON, `MANual,Y` | 15:20:13 (probe log) |
| `:CURSor:SOURce2?` | cursors ON, `MANual,XY` | 15:20:17, 15:20:28, 15:20:32 (probe log) |
| `:FUNCtion1:INVert?` | math F1 ON, operation FFT | 13:27:37 (MCP log) |
| `:FUNCtion1:INVert?` | math F1 ON, every operation tried except ADD, SUBTract, MULTiply, DIVision (16 times, INTegrate, DIFF and the others) | 15:29:06 to 15:30:02, and once at 15:31:09 (probe log) |
| `:FUNCtion1:FILTer:HFRequency?` | math F1 ON, operation other than BPASs/BREJect | 15:31:06, 15:31:20 (probe log) |
| `:TRIGger:PATTern:LEVel?` | the bare form, without a source argument (`:TRIG:PATT:LEV? C1` answered `C1,0.00E+00` at 15:13:21) | 15:13:24 (probe log) |
| `:CURSor:IXDelta?` | cursors OFF | 2026-12-07, twice (notes above; not in the 2026-12-09 logs) |

That is 34 observations on 2026-12-09 in the three logs (6 at 15:08, 1 pattern level, 5 `SOURce2?` at 15:20, 17 `INVert?` from 15:29 to 15:31, 2
`HFRequency?`, `SOURce2?` at 12:13:36 and 12:15:58, `INVert?` at 13:27:37), 36 with the two of 2026-12-07, none followed by a hang. A separate case, with a
different cause, is the 11:15:01 `:TRIG:STAT?` on a unit that was still booting (see "Just after power-on"); it is not counted. `:CURSor:SOURce2?` ANSWERED in TRACk
and MEASure modes (probe log 15:2x, lines 1554 to 1580), so the earlier statement that it never answered is withdrawn; the driver sends it in those two modes only.
(An earlier note counted `:CURSor:SOURce2?` three times for 12:13 to 12:15; the
logs read for this section show two in that window, 12:13:36 and 12:15:58.) What the cases have in common is only what was observed: no reply, `-200`, and
a unit that answered afterwards. The cause is not shown: it was a query that does not exist in the current state in every case but one (the booting unit).
The same sweep at 15:08 (liveness check after each) found these
feature-off queries ANSWERING, the unit alive:

| Query | State | Reply (probe log) |
|---|---|---|
| `:MEAS:ADV:P1:STAT? MEAN` | measurement OFF | `OFF` (15:08:03) |
| `:SEARch:COUNt?`, `:SEARch:EVENt?` | search OFF | `0`, `0` (15:08:03) |
| `:HISTory:FRAMe?` | history OFF | `0` (15:08:03) |
| `:MTESt:COUNt?` | mask test OFF | `FAIL,0,PASS,38,TOTAL,38` (the stale counts of the earlier run; 15:08:07) |
| `:DECode:BUS1:RESult?` | decode OFF | `i2c,address,data;` (an empty table; 15:08:07) |
| `:TRIG:EDGE:LEVel?`, `SOURce?`, `SLOPe?` | trigger type SLOPe | `1.50E+00`, `C2`, `RISing` (15:08:16) |
| `:TRIG:EDGE:LEVel?` | trigger type UART, INTerval | `1.50E+00` (15:08:16, 15:08:17) |
| `:DVM:CURRent?` | DVM OFF | `-2.76E-03` (the stale last reading, not a zero; 15:08:17) |
| `:COUNter:CURRent?` | counter OFF | `4.40E+02` (stale; 15:08:17) |
| `:CURSor:MODE?`, `:CURSor:SOURce1?` | cursors OFF | `MANual,X`, `C1` (15:08:17) |

**The hang signature is different.** `:CURSor:MITem?` (five of five, cursors off and on): no reply, and then the error-queue read and `*IDN?` get no reply
either (12:16:12 to 12:16:20 in the cursor probe log: the query, the error-queue read and the liveness query all `NoReply`). The 03:33 run's `*IDN?` was silent for 10 s.

**The driver's rule (from 2026-12-09).** After a missed reply the driver runs ONE follow-up exchange and decides only when it is complete:
(1) the liveness query (the `*ESE` sentinel or `*IDN?`, as before); (2) the error queue read to its end (cap 32 entries: a queue not empty
after the cap is not "read to its end" and latches); (3) if the queue held only `-200`: ONE `*IDN?` with the ordinary timeout (no `*ESE`
write, no retry, no patient exchange: a unit that died after step 2 costs exactly one more query than before this rule). Silence on any step: latched as a hang,
nothing more is sent. All answered and the queue held only `-200`: `NotApplicableNow`
(subclass of `NoReply`), nothing latched, no retry. `-200` together with other entries, or in a queue that could not be read to its end, still latches
(not a pattern seen with the unit alive). `-113` (unknown header) is unchanged. The review objection "a unit that answers the error queue and then
dies" is covered by step 3 and by the per-step tests; a unit that dies after step 3 would be caught by the next command (that command plus a full liveness
exchange). Residual, the same as for a plain `NoReply`: a late reply that arrives after step 3 is not discarded and the next query takes it (a reply
whose request timed out was measured as lost, not queued). A second limit, shown in the offline model only and never seen on the unit: an execution
error left in the queue by an EARLIER command whose confirmation read was lost (`_confirm`, the pointer restore: liveness check only, the queue is not
re-read) can make a later, merely slow query look like the no-reply-plus-execution-error case (`NotApplicableNow` for a `-200` it did not cause), and a
late reply can then be returned once to the next query before the stream is back in step. The order (liveness, queue, liveness) was run on the unit once (2026-12-09, `:HISTory:TIME?` with history off: `NotApplicableNow` after 3.4 s, the
next queries answered and the error queue was empty afterwards); the probes' order was queue, then `*IDN?`. A `:SYST:ERR?` slower than the liveness timeout after any missed reply latches at once (no patient look again): the same shape as the hang, not
proof of it. `*OPC?` after a slow write, unanswered with `-200`, latches with the `-200` named. In a waveform fetch a `NotApplicableNow` sends nothing afterwards
(no pointer restore, no run).

**What is still unknown.** One unit, one firmware. `:CURSor:MITem?` in a measure cursor mode was never tried (it hung the unit in `MANual,X` and with cursors off, and
it must not be tried). Whether another unit or firmware hangs on one of the queries above is unknown. The queries that did not apply are not proven
harmless in other states. The 15:08 sweep sent each feature-off query once.

### What a forced power cycle resets (observed once, 2026-12-09)

After the forced power-off that cleared the 2026-12-08 22:12 hang (owner: press
and hold, booted normally; how long it was off is not recorded; live-run log, not
committed, read at 03:26), against values set at 22:11:04:

| Item | Set before | After the boot |
|---|---|---|
| `*ESE` | 44 | 0 |
| `:WAV:WIDT` | WORD | BYTE |
| `:WAV:STAR` | 1000 | 0 |
| `:WAV:POIN` | 40 | 0 |
| `:WAV:INT`, `:WAV:BYT`, `:SYSTem:REMote`, `:TRIG:TYPE` | not set | unchanged (1, LSB, OFF, EDGE) |

- **No IEEE power-on bit seen:** the first `*ESR?` after boot read 0 (did not
  show bit 7; one observation). The scope came up `Auto`
  with the CH1 trace and an empty error queue.
- Only the forced variant was run (one observation). Channel and trigger settings were already at a
  defaults-like baseline, so whether those persist was not tested by this run.
- **A normal shutdown and power-on (observed 2026-12-09, owner at the bench):** the settings set that morning, 200 us/div, CH1 at 1 V/div and a trigger level of
  1.5 V, were still set after it (`sds_status` at 11:08:42: timebase 0.0002, CH1 scale 1.0, level 1.5), and the clock was right. The acquisition came back with a trace
  (status `Trig'd`). Whether the `*ESE` and `:WAV:` pointers survive a normal shutdown was not read. Twice (11:07, and one before 11:15:01, the call that met the boot; the settings were read back at 11:34:52); a third power cycle preceded 11:59:49 (not read back by a
  status call); one unit.
- The `*ESE` and `:WAV:` pointers set before the hang were therefore not kept
  across it; the driver's leftover record is what tells a later session that
  an earlier one did not end cleanly.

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

0. The channel must be on (checked first, before any `:WAV:SOUR` is sent). Then the trigger status (and, if not stopped, the mode) is read: a running AUTO or
   NORMal acquisition is STOPPED before anything below is sent and set running again at the end, and any other running state is refused. No `:WAV:` command
   goes to a running acquisition (see "Dead acquisition", "Fetch policy").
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
   1; over USB, WORD also sends `:WAV:BYT LSB` (measured: accepted) and carries on with a warning if
   the scope ever rejects it. Over LAN it sends the byte order only if the unit reads a different one
   ("Waveform fetch over LAN").
6. Time of sample `i`: `t0 + i*dt`, `t0 = delay - timebase*10/2 + start*dt`
   (guide EN11G p.759). `dt` = data interval / `:ACQ:SRAT?`, not the float32
   preamble interval (which drifts by 0.57 sample over 20 Mpts); a disagreement
   above 0.1 % is reported as a warning.
7. BYTE against WORD of the same stopped record (observed 2026-12-09, 1 kHz square wave, 1 V/div, probe factor 10, 20000 points at start 1990000, both widths read
   with the acquisition stopped and no run in between): the mean of BYTE minus the mean of WORD was -14.2 mV (BYTE 1.6127 V, WORD 1.6269 V) and -15.6 mV (1.6120 V
   against 1.6276 V); a third pair with a run between the reads (not the same record) gave -12.3 mV. One BYTE step is 33.3 mV (1/30 V at 1 V/div). A mean BYTE value
   below the WORD value by about half a step is what BYTE being the truncated high byte of the 12-bit sample would give (the descriptor and the WORD data fit this:
   12-bit values left-aligned in 16 bits). That is an observation with these numbers, not a specification.

## Measured on hardware (first live session)

Unit: SDS2354X HD, firmware string `2.5.0.1.2.3.4`, nothing on the inputs, found state
CH1 on (1 V/div, DC, 1 Mohm, 1X), CH2-4 off, 1 us/div, 2 GSa/s, 20M, AUTO edge trigger
on C1. Every setter was read back and restored; the final state matched the found state.

- **Channel setters (CH2):** `:SWIT`, `:SCAL`, `:OFFS`, `:COUP` (DC/AC/GND), `:BWL`
  (FULL/20M/200M), `:INV`, `:LAB` + `:LAB:TEXT`, `:UNIT` (V/A), `:SKEW` all accepted and
  read back exactly, each in 30-90 ms. Switching CH2 on halves the acquisition to
  1 GSa/s and 10M, off restores 2 GSa/s and 20M.
- **Probe ratio:** `:CHANn:PROB VALue,10` and `VAL,10` accepted (read back `1.00E+01`),
  `DEFault` accepted (`1.00E+00`), the **bare number is rejected** (`-224`, "Illegal
  parameter value", no hang). With a 10x probe the scale and offset read back 10x.
- **A probe with a sense pin sets the channel by itself (observed 2026-12-09):** connecting a stock probe to CH1 made the unit show "probe connected: channel 1" (owner's
  report) and set the probe factor to 10 and the scale to 10 V/div with no command from the driver. The next `sds_set_channel` at 10:59:33 read back probe 10.0 and was given
  1 V/div. So the channel settings read at the start of a session may differ from what the session left, whenever a probe is plugged in or out; read state first.
- **Timebase:** scale, delay, `:TIM:REF:POS` (changes the delay readout), `:TIM:WIND`,
  `:TIM:WIND:SCAL` and `:TIM:WIND:DEL` accepted. A scale write was **silently ignored** (no
  error) twice in a row right after autoset, and once at the start of an unrelated session;
  `*OPC?` does not prevent it. The driver reads the scale and delay back after `*OPC?` and
  re-sends up to twice (three reads).
- **Acquisition:** `NORMal`, `PEAK` accepted. **`AVERage` and `ERES` are rejected (`-200`)
  without their argument** and read back as `AVERage,16` / `ERES,1.0` with it (`AVERage,4`,
  `AVERage,64`, `ERES,1.0`, `ERES,2.5` tried). Memory depth `2M` accepted (0.89 s including
  `*OPC?`), `20M` back; `:ACQ:INT` and `:ACQ:SEQ` accepted, `:ACQ:SEQ:COUN` accepted (default 2).
  The unit survived the `-200` replies: the error queue read normally afterwards.
- **Trigger:** level, slope (RISing/FALLing/ALTernate), coupling (DC/AC/LFReject/HFReject),
  mode (AUTO/NORMal) accepted. `:TRIG:EDGE:HLDTime` changes nothing visible while
  `:TRIG:EDGE:HOLDoff` is `OFF`; the driver sets `HOLDoff TIME` with it and `OFF` for 0.
  So `sds_set_trigger(holdoff=...)` itself switches the hold-off MODE to TIME (it sends
  `:TRIG:EDGE:HOLD TIME` with the time): 2026-12-09 12:33:57, `holdoff=1e-6` then `8e-9` left the
  mode reading `TIME` where it had read `OFF`; the same TIME result was seen again through the tool at 13:05:06 (`holdoff=0.02`).
  **`:TRIG:EDGE:HOLD OFF` was then sent live (2026-12-09, one unit), twice:** at 12:54:06 as a single command
  (`:TRIG:EDGE:HOLD?` read `TIME` before, `OFF` after, the error queue stayed empty and the unit kept triggering), and at 13:06:15
  through `sds_set_trigger(holdoff=0)` (`holdoff_mode` read back `OFF`). So `holdoff=0` switches the mode back to OFF (observed twice);
  `sds_trigger_config(settings={"holdoff": "OFF"})` had been refused as unverified (12:36:33), and the row stayed
  unverified after the two OFF sends because EVENts had not been sent on the edge trigger. EVENts, TIME and OFF were each set and read back at 15:10:41; the edge `holdoff` row is verified and
  `sds_trigger_config` now sends all three. `sds_set_trigger` has no table gate and only ever sends OFF (`holdoff=0`) or
  TIME. It reports `holdoff_mode_before` and `holdoff_mode` and says so in a note.
  Edge trigger source: switching off the channel that is the edge trigger source was accepted once, no error,
  nothing odd seen afterwards (12:40:49, C3, one unit; nothing was read between the switch-off and the next trigger move, and it is not documented as safe anywhere else), and the driver now refuses
  it as a consistency rule (the trigger tool already requires a source that is on).
  **An off channel is refused as the edge trigger source (`-200`, no hang, no side effect)**;
  the driver refuses it without sending.
- **Run control:** `:TRIG:STOP` -> status `Stop`; `:TRIG:RUN` -> `Auto`. `single()` (STOP then
  `:TRIG:MODE SING`) -> mode `SINGle`, status `Ready`, and with an open input it never triggers.
  `:TRIG:MODE FTRIG` is a mode that stays: from SINGle the status goes `Ready` and then
  `FStop` about a second later, the mode reads `FTRIG` (not re-armed, left for the caller);
  from AUTO or NORMal the driver puts that mode back. While armed (`Ready`) `:WAV:PRE?` has a non-finite
  horizontal interval. The driver now refuses a fetch of an armed single before any `:WAV:` command ("Fetch policy"
  below); it reports "waiting for a trigger" only if the acquisition is re-armed during a read.
- **DVM, counter, measure:** `:DVM ON` + all five modes and `:COUN ON` read `0.0` with the
  input open; `:MEAS?` answers `OFF`; `sds_measure` with measurement switched on for the read (then `enable=True`) returned
  `0.000000E+00` for PKPK/MEAN/FREQ/RMS (the reply has six decimals) and the restore left
  `:MEAS?` OFF and the source C1 with no error.
- **Autoset (open input):** `*OPC?` waited 3.46 s, no error-queue entry; it changed the
  timebase (500 ns/div and a non-zero delay) and nothing else the snapshot shows.
- **Waveform:** BYTE and WORD of C1 through `sds_waveform` (CSV and NPY with sidecar), 20 000
  points each; all `:WAV:SOUR/WIDT/STAR/POIN/INT/BYT` unchanged afterwards. WORD means were
  within 3 mV of 0 at 1 V/div (steps of 2.1 mV = 16/7680 V); BYTE means were -14 to -26 mV
  (a code is 33 mV and BYTE truncates, a bias of about half a code), consistent. A request for
  C2 while it was off was refused with **no `:WAV:SOUR` and no `:CHAN2:SWIT` change sent**
  (only the sync and `:CHAN2:SWIT?`), and CH2 stayed off.
- **`*RST` and `:RECall:FDEFault` (owner-approved, last step):** each takes **8.3 s and 9.0 s**;
  `*OPC?` waits for them (it answered `1` only after that time), so the 30 s timeout is right;
  the error queue stays empty; the USB session survives and a new session works at once.
  Both restore channel (enable, scale, offset, coupling, bandwidth, label), timebase (scale, delay),
  acquisition (type, memory depth, interpolation, so also sample rate and points), edge trigger
  (mode, level, slope, coupling) and switch DVM and counter off. **Neither touches `*ESE`, the
  `:WAV:SOUR/WIDT/STAR/POIN/INT/BYT` readout pointers, the display queries, the language or the LAN
  address queries.** `:RECall:FDEFault` additionally switched the buzzer from ON to OFF; `*RST` left it
  ON. (In the recall run the CH2 scale and offset were not in the diff although the readback before
  it said 0.5 and 0.25; the scope showed 1 and 0 afterwards, so the diff most likely missed them:
  not established.) With CH2 on, `:ACQ:MDEP 2M` is rejected (`-224`): with two channels the depths
  are 10k/100k/1M/10M. The unit was left at factory defaults, the `:WAV:` pointers back at
  BYTE / start 0, `*ESE` 0, and that is the baseline.
- **Screenshot:** `:PRIN? PNG` 1024 x 600 RGB PNG, about 20 kB, 1.8 s.

## Verified live on 2026-12-09, 12:50-13:22 (history, advanced measurement, search event, mask test, UART decode, cursor setters)

One unit, one observation per item (nothing here was repeated). Every command was sent alone, followed by an error-queue read, `*IDN?` and a
trigger-status read: the unit was alive and the error queue empty after each one (probe log of the session, not committed: it holds the
device serial and local paths). Times are host time. A status row gates a whole setter or field, so for each row marked verified the code
allows only what was observed and refuses the rest as unverified (named in each item). docs/surface-status.md is generated from the table.

- **History (12:50).** At the first line of the log (12:50:25) history was already ON (`:HISTory?` ON) with the acquisition `Stop`
  (no command in the log switched it on). Sent:
  `:HISTory:FRAMe 1`, `24`, `48` (12:50:25.646, 12:50:25.968, 12:50:26.294), each read back as set, each followed by `:HISTory:TIME?`
  which answered `12: 49: 51. 583414`, `12: 49: 51. 709414` and `12: 49: 51. 839414`: the form is `HH: MM: SS. uuuuuu`, with a space after each colon and
  after the point. `:HISTory OFF` (12:50:33.960) read back OFF, the status went to `Trig'd` (acquisition resumed, `:ACQ:NUMACq?` 35);
  `:HISTory ON` (12:50:34.287) read back ON, the status went to `Stop`, the frame read 48 and the time `12: 50: 33. 280414` (the newest
  frame); `:HISTory OFF` again (12:50:45.374): `Trig'd`. So switching history ON stops the acquisition and OFF resumes it.
  A 20 000-point waveform fetch of C1 through `sds_waveform` with history ON and the acquisition stopped (12:50:41, start 990000, frame 48
  selected) worked. Marked: `history.enable` (ON and OFF both sent), `history.frame` (numeric: the driver accepts any positive integer;
  the unit had 48 frames and a larger number was never sent, so the tool reports a read-back that differs from the request). Not sent:
  `:HISTory:PLAY`, and the frame or time queries with history OFF (the tool still refuses them).
- **Advanced measurement (12:53, measurement ON, mode ADVanced, statistics ON, set at the panel).** Queries: `:MEAS:ADV:P1:STAT?` with
  `MEAN` `3.5895833E+00`, `CURRent` `3.58542E+00`, `MAXimum` `3.60000E+00`, `MINimum` `3.58125E+00`, `STDev` `3.1670E-03` and `COUNt` `1.93E+02`
  (12:53:29.192-.254, item P1 type PKPK); `:MEAS:ADV:P2:TYPE?` `OVSP`, `:P2:VAL?` `9.103E+00` and `:P2:STAT? MEAN` `9.10254E+00`
  (12:53:43). Setters: `:MEAS:ADV:STATistics:RESet` (12:53:43.513; `:P1:STAT? COUNt` read `2E+00` after it), `:MEAS:ADV:P3:TYPE FREQ`
  (12:53:43.939), `:P3:SOUR1 C2` (12:53:44.260), `:P3 ON` (12:53:44.577: `:P3:VAL?` `1.0000002E+03`, `:P3:STAT? MEAN` `1.000000200E+03`),
  `:P3 OFF` (12:53:45.088), `:MEAS:ADV:STATistics OFF` (12:53:45.415) and `ON` (12:53:45.899), each read back. **With statistics OFF,
  `:MEAS:ADV:P1:STAT? MEAN` answered the text `OFF`** (12:53:45.588; no hang). Marked: `advanced.statistics` (ON, OFF, RESet);
  `advanced.config` (widened by the 13:37 run below); `query.advanced_value` and `query.advanced_statistics` (widened below); the statistics
  query with statistics off, for P1 MEAN only. The code refuses (rows `advanced.config.other_types|source2`, `advanced.other_state`,
  `advanced.statistics.reset_when_off`, `query.advanced_value.other_type`, `query.advanced_statistics.when_off`): `SOURce2`, a setter
  with measurement off or the mode not ADVanced, a reset with statistics off, any statistics query with statistics off other than P1 MEAN.
  `STYLe`, not sent in that run, was set at 15:15 and is sent with measurement OFF only (row `measure.setup.other_state`).
- **Advanced measurement, 13:37:32-13:37:41 (one unit; measurement ON, mode ADVanced, statistics ON, a 1 kHz square wave on C2).** `:MEAS:ADV:P3:SOUR1 C2`
  and `:P3 ON`, then `:MEAS:ADV:P3:TYPE <t>` was set and read back for fifteen types, in this order: PKPK, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER,
  RISE, FALL, PWID, NWID, DUTY (13:37:34.004-13:37:39.020); after each, `:P3:VAL?` and `:P3:STAT? MEAN` answered numbers (for example PKPK
  `3.56250E+00`, FREQ `1.0000000E+03`, DUTY `4.9999E+01`), the error queue empty and the unit alive. With DUTY, the other five statistics answered on P3 as well
  (CURRent `4.9999E+01`, MAXimum `4.9999E+01`, MINimum `4.9999E+01`, STDev `0.0000E+00`, COUNt `1E+00`, 13:37:39.052-.099). `:P3:SOUR1 C1` read back `C1`
  (13:37:39.406) and its value then answered **`****`** (13:37:39.423): the input on C1 was a flat 3.3 V line and the type was DUTY, so a non-numeric
  reply means "not measurable on this signal". Item 4: `:MEAS:ADV:P4?` `OFF` and `:P4:TYPE?` `ALL` (13:37:39.431-.444), then `TYPE FREQ`, `SOUR1 C2`, `P4 ON`
  (13:37:39.759-40.378): value `9.99999928E+02`, MEAN `9.9999992754E+02` and COUNt `1E+00` answered; `P4 OFF` read back OFF (13:37:40.719-.728). Widened from this:
  `advanced.config` allows any item number the driver validates (1-12; P3 and P4 were set), exactly those fifteen types as set values (OVSP and ALL were only
  read: still refused as a set value), source1 any of C1-C4 that is on (C1 and C2 were set; C3 and C4 by extension, never sent); value and statistics reads
  are allowed for any item that is on and whose type reads as one of the fifteen or PKPK/OVSP, all six statistics kinds, with statistics ON. A `****` (or `***`)
  value or statistic is returned as null with a note. Still refused: other types (CMEAN, RISE20T80, ...), `SOURce2`, other states (`STYLe` goes out with measurement OFF only), and every
  statistics query with statistics off but P1 MEAN (with P1 on and of type PKPK, the type being read, not assumed). Not sent: types other than the fifteen, C3/C4 as an
  advanced source, items 1, 2 and 5-12 as setters (allowed by extension), values and statistics of items 5-12 (allowed by extension). Of the 13:37 setters only the
  `TYPE` writes on P3, `SOUR1 C1` and `P4 OFF` were read back; the other setters (`P3:SOUR1 C2`, `P3 ON`, `P3 OFF`, `P4:TYPE/SOUR1/ON`) were followed by value answers.
  Note added 2026-12-26: the record above is as of these runs. The value and all six statistics of item 5 were read later (2026-12-10 11:47):
  docs/mcp-tools.md, "Value queries verified on this unit (exactly these)".
- **Search event (12:54:07).** With search ON, mode EDGE and the acquisition stopped (`:TRIG:STOP` 12:54:07.189), `:SEARch:COUNt?` answered `2`
  and `:SEARch:EVENt?` answered `1` (12:54:07.206). Marked: `query.search_event`. The code refuses it while the acquisition is running
  (row `query.search_event.running`: read once while running, in SLOPe mode on 2026-12-10, not in EDGE mode; the tool does not stop the acquisition) and in any mode other than EDGE (the count row).
  Not sent: the event query with search OFF (still refused by the tool).
- **Mask test (12:55, mask made and test switched on at the panel).** `:MTESt?` ON and `:MTESt:OPERate?` OFF at the first read (12:55:26), source `C1`,
  type `ALL_IN`: `:MTESt:COUNt?` answered `FAIL,0,PASS,0,TOTAL,0` (12:55:26.404). `:MTESt:OPERate ON` (12:55:31.370) read back ON and the count read
  `FAIL,0,PASS,38,TOTAL,38`; `:MTESt:OPERate OFF` (12:55:31.702) read back OFF and the count stayed `FAIL,0,PASS,38,TOTAL,38`; `:MTESt OFF` (12:55:37.235)
  read back OFF. The reply shape is `FAIL,<n>,PASS,<n>,TOTAL,<n>`: `sds_mask_counts` returns the three integers in `counts` and the text in `raw`.
  Marked: `query.mask_counts`; the `mtest` `operate` setter (ON and OFF, but only with the mask test already ON before the call: row
  `mask_test.operate.other_state`). Not sent: `:MTESt ON` (switched on at the panel; the `mask_test.enable` row stays as an earlier session left it),
  mask creation, `:MTESt:COUNt?` with the mask test OFF (the tool still refuses it), operate with the mask test OFF.
- **UART decode, bus 1 (13:05-13:06, a real 9600 baud signal of the text "SDS2" on C1, format ASCii, decode ON, bus ON).** The UART rx threshold
  setter with `1.65` (13:05:50): the read-back showed rx 1.65 AND tx 1.65, so setting rx also changed tx (both sources were C1); the tx threshold setter with
  `1.65` then read back rx 1.65, tx 1.65. With the acquisition stopped, `:DEC:BUS1:RES?` (13:06:02) answered
  `uart,rx,rx_err;\nS,;\nD,;\nS,;\n2,;\nuart,tx,tx_err;\nS,;\nD,;\nS,;\n2,;` (63 characters, the line feeds inside the reply). Marked:
  `decode.uart` `rxthreshold` and `txthreshold` (bus 1 in that run; bus 2 was set on 2026-12-10, "Decode bus 2"); `query.decode_result` for bus 1, UART, number
  format ASCii and a stopped acquisition (rows `query.decode_result.other_bus|other_protocol|other_format|running` refuse the rest; widened to the other protocols on 2026-12-09 16:18-16:38, see "The 2026-12-09 serial decode runs", and to bus 2, CAN FD and FlexRay on 2026-12-10, see the sections below). `sds_decode_result` keeps the
  raw text and adds `uart` (the rx and tx characters as lists, and their text) only when the reply has exactly that shape; anything else is returned raw with a
  note. Not sent: the results of other protocols, bus 2, the result with decode or the bus OFF (the tool still refuses it).
- **Cursor setters (13:22:40, `MANual,X`).** `:CURSor OFF` (13:22:40.384) read OFF; `:CURSor ON` (13:22:40.702) read ON and the mode still read `MANual,X`;
  `:CURSor:X1 -2.00E-04` (13:22:41.029) read back `-2.00E-04`; `:CURSor:X2 3.00E-04` (13:22:41.351) read back `3.00E-04`; `:CURSor:XDELta?` `5.00E-04`;
  `:CURSor OFF` again at 13:22:50. Marked: `cursor.enable` and `cursor.positions` (X1 and X2, numeric). After switching cursors ON, `sds_cursors` reads the mode and sets
  positions only if the mode accepts them; with cursors already ON it reads the mode first. Not sent in that run: mode, axis, source and the
  Y setters. They were set at 15:20 ("The 2026-12-09 probe sweep"), and `sds_cursors` now sends each only where it was seen: mode and
  axis (MEASure only with measurement OFF); source 1 in `MANual,XY` and TRACk; source 2 in TRACk; Y in `MANual,XY`; X in `MANual,X`
  and `MANual,XY`, and X1 only in TRACk. Every cursor value read stays behind the `:CURSor?` gate and `:CURSor:MITem?` is never sent.

- **Trigger, math and decode setters, 13:38:32-13:38:34 (one unit; sent through the driver's own `trigger_config`, `math_config` and `decode_config` with
  `allow_unverified`, so the command spellings are the driver's for those fields, not quoted wire lines; each step was read back with an empty error queue, unit alive).**
  Pulse trigger: `source` C1 then C2, `tlower` 1.8e-4 (read back 0.00018, limit INNer, tupper 0.00024). Slope trigger: `source` C2 then C1. UART trigger: `ttype` TX then RX.
  Math F1 switched ON, operation ADD: `source1` C2 then C1. Decode ON with bus 1 ON: list view D1 then OFF (log lines 336-373). Marked: `trigger.pulse` `source` and
  `tlower`, `trigger.slope` `source` (C3 and C4 by extension), `trigger.uart` `ttype` (the whole enum RX|TX), `function` `source1` (function 1 at the time; F2-F4 were added at 15:31,
  under ADD only; on F1 the tool refuses it under any operation but ADD and FFT, see the 13:57 entry), `decode.list_view` (D1 and OFF; D2 was added at 15:40:40; allowed only with decode and bus 1 on). `tlower` was observed
  under limit INNer here, under GREATerthan at 13:57 and under OUTer at 15:22:06 with the upper limit set first (below). The list view is also allowed after this call's own `:DEC ON` and `:DEC:BUS1 ON` (stated extension).
  Not sent in that run: pulse and slope sources C3/C4, `source2` of a function, functions 2-4, a list view D2.
- **Math, 13:27:17 and 13:27:37 (through the tool).** `operation` FFT sent while F1 was OFF was accepted and read back ADD (ignored): `sds_math` now refuses settings while the
  function is off, before sending. With F1 ON, FFT was applied (13:27:37), but the read-back then sent `:FUNCtion1:INVert?`, which got no reply and `-200` with the unit alive
  (clock, FFT trace and touch fine, health check clean at 13:29:46); the driver then latched a probable hang (the old rule; today it would be `NotApplicableNow`, nothing latched). `sds_math` does not read invert
  under FFT. Position, scale and source2 were left unread too until the 15:25-15:32 sweep saw them answer under every operation tried; they are read again with the function on. Operation ADD set again with F1 ON (13:29:48) was applied.
  (The 13:27:37 call itself ended in the old probable-hang error; that FFT was applied is known from the owner's screen. FFT then ADD through the tool, each read back: 13:57:06-07, below.)
- **Round 35 evidence, 13:57:01-13:57:07 (probe log; one unit; single-command probes of three open points).** (1) Measurement ON, mode ADVanced, **statistics OFF**
  (`:MEAS:ADV:STATistics?` OFF): `:MEAS:ADV:P3:TYPE PKPK`, `:P3:SOUR1 C2` and `:P3 ON` each read back, `:P3:VAL?` answered `3.56042E+00`, then `:P3 OFF`; the unit alive.
  So the advanced item setters are observed with statistics off as well as on; the row states both. (2) Pulse trigger lower limit: under limit **OUTer**
  `:TRIGger:PULSe:TLOWer 1.0E-04` was accepted without error and read back `2.00E-09` (not applied at 13:57:04, when the upper limit had not been set first;
  later, at 15:22:06 (part 2 of the probe, row 55), `LIM OUTer; TUPP 2E-4; TLOW 1E-4` read back `1.00E-04` / `2.00E-04` and fired as expected. The logs show only that; two readings fit: the upper limit had to be set first, or `tlower` is held below `tupper` (under INNer with `tupper` 2E-4 a `tlower` of `8E-4` read back `1.99E-04`, which fits the second; lowering both limits with `tupper` first was not observed)); under **GREATerthan** `1.5E-04` read back `1.50E-04`
  (applied); at 13:38 `1.8e-4` applied under INNer. `sds_trigger_config` therefore reads the limit itself (`:TRIG:PULS:LIM?`, or takes the `limit` of the same call) and
  sends `tlower` under INNer, GREATerthan and OUTer (with `limit` in the same call, the limit is written and read back first and `tlower` is judged on the limit the unit reports; when `tupper` and `tlower`
  arrive in one call `tupper` is written first; `tlower` is read back and the result says so if it was not applied; the row `trigger.pulse.tlower.outer` was removed on 2026-12-09 after the 15:22:06 observation); under LESSthan (never sent) and
  when a different trigger type is selected in the same call without `limit` (the limit cannot be read first) it refuses as `trigger.pulse.tlower.other_limit`. (3) Math F1
  ON, operation **FFT**: `:FUNCtion1:SOURce1?` answered `C1`; `:FUNCtion1:SOURce1 C2` read back `C2`, then `C1` was set; `:FUNCtion1:LABel?` answered `OFF`;
  `:FUNCtion1:LABel:TEXT?` answered `"F1"`; then operation ADD (read back ADD) and F1 OFF. What `sds_math` reads today (widened by the 15:25-15:32 sweep, "Math" below) follows
  the operation IN FORCE: with the function on, under any operation, the generic fields (label, label text, position, scale, source1, source2), `invert` only under ADD,
  SUBTract, MULTiply and DIVision, and the fields of the operation in force where they were read (FILTer's `filter_hfrequency` only under BPASs and BREJect; on F2-F4 only the FFT and
  filter fields); with the function off, the generic fields under ADD and otherwise only the operation. Every `sds_math` call sends `:FUNC<n>:OPER?` first to know the operation,
  and that query with a function OFF under FFT or FILTer is not recorded as observed (TODO-VERIFY). `source1` is allowed with the function on when the operation in force is ADD or
  FFT on function 1, ADD on functions 2-4; a call that changes the operation and `source1` together applies the operation first, re-reads it and judges `source1` on that (and refuses
  before sending if the requested operation does not allow it). The `operation` setter was narrowed at that time to ADD, FFT (13:57:06-07 and 13:29:48) and FILTer (stage 4b,
  2026-12-07 16:00:05, set and read back with F1 ON); all 22 values were set later the same day and are all allowed. Allowed by extension and not sent at that time: `source1` C3 and C4, `tlower` values other than 1.8e-4,
  1.5E-04 (numeric), advanced items 1, 2 and 5-12 as setters and their values (numeric item number), history frames other than 1, 24 and 48, cursor X positions other than
  -2e-4 and 3e-4, UART thresholds other than 1.65 V on bus 1.

## Not yet verified on hardware

- History ON with the acquisition running was never observed. Observed 2026-12-26 (one unit, over LAN, through the MCP tools): `:TRIG:STAT?`
  `Auto` with history off; after history ON `:TRIG:STAT?` `Stop`, `:TRIGger:MODE?` `AUTO`, history play `PAUSe`; after history OFF `Auto` again, error
  queue empty. NOT tried: starting a run (panel or SCPI) while history is ON, so it is not known whether the unit can run with history ON. The
  history read does not depend on it: it sends no stop and no run, and refuses unless the status reads Stop or FStop.
- TODO-VERIFY, the leftover record (docs/safety.md): it sends nothing, but what it assumes about the unit was not observed. (a) What
  the next session's USB layer meets after a process is KILLED in the middle of a bulk-IN transfer, and that the session sync then
  succeeds (the stop entry and the session marker are only useful if the next session opens). (b) The vocabulary of `:TRIG:STAT?`: the stop entry is dropped only on `Auto`, `Arm`, `Ready`, `Trig'd` or `Roll` (the strings seen or
  documented so far), read as "no longer stopped", not as "acquiring"; in the dead-acquisition state the status read `Auto` while
  nothing was acquired. The strings after a driver stop followed by Run, Single and Normal at the panel were collected on
  2026-12-08 (open inputs; "`:TRIG:STAT?` vocabulary" below): `Auto`, `Stop`, `Ready`, `Arm`, `FStop`. `Trig'd` and `Roll` were not seen then (no signal, no roll timebase tried); both have been seen since: `Trig'd` with a real signal and `Roll` in ROLL mode, 2026-12-09. (c) What a scope power cycle does to the run state: the
  host cannot see one, and a stop entry is kept across it until the status is read. (d) The self-calibration `asking` phase: first
  exercised with a real calibration on 2026-12-08 (one run: the close-out reported `finished: true`, answered after 900.0 s, empty error queue,
  panel not locked, no release command sent); one observation.
- TODO-VERIFY, the entries that restore (`ese`, `wav`) and the `measure` entry. Each answer changes a constant or one branch:
  (e) what a scope power cycle does to `*ESE`, to the six `:WAV:` pointers and to the simple-measurement items, source and enable.
  The code already assumes the worst (it cannot see one) and restores only while the scope reads what the driver left; if a power
  cycle keeps a value, the entry simply still applies. (f) The reply forms of the six `:WAV:` pointer queries are measured on
  this unit (earlier session logs): `:WAV:SOUR?` answered `C1`; `:WAV:WIDT?` `BYTE` and `WORD`; `:WAV:STAR?` `0` and `10`;
  `:WAV:POIN?` `5000000` and `0`; `:WAV:INT?` `1`; `:WAV:BYT?` `LSB` (plain digits, no exponent form, no long form), and a
  read-back after a set equalled the value written in every logged case. Still TODO-VERIFY: whether a page-sized points value
  and a non-zero page start read back as written (no log has a read after a page write; if they do not, a cut-off read's entry
  stops matching and is dropped), and the forms after a scope power cycle. `leftover.wav_value` decides what is a pointer value (C1..C4, BYTE/WORD, LSB/MSB, whole numbers in digits or exponent
  form) and `Scope._wav_still_ours` compares the validated values with exactly what the driver set. A reply in a form these do not
  expect is never written to the scope: that pointer is left as the read set it (a note says so), and an entry it cannot be matched
  against is dropped or kept untouched. What CAN still be wrong is stated in docs/safety.md (a change by someone else to exactly a
  value the driver set). **Never test this on the unit by sending a malformed pointer value**: this unit has hung after one set
  command (a list setter whose values addressed hardware it does not have); what it does with a malformed one is unknown and must not be found out live. Only the six QUERIES are to be read. (g) Whether `:MEAS:SIMP:ITEM <x>,OFF` for an item that is already
  off queues an error: if it does, the `measure` entry must stay report only (it is) and `_restore_measure` must not be given items
  from a record. (h) Whether leaving `*ESE` at a token changes anything visible (status byte, service request): decides only how
  loudly `leftover.ese_left` is reported.
- Open, from the last review of the missed-reply rule (no code change): (i) the final `*IDN?` of the follow-up accepts a stray reply that looks
  like an identity (three commas, not starting with a digit) when the session never called `identify()`; shown in the offline model only, it
  needs a late reply from the missed query arriving out of order, and the stream is back in step after one query.
  (j) After a slow write whose `*OPC?` got no reply and `-200` in the queue, the follow-up sends one more `*IDN?` and then latches anyway; the
  extra query changes nothing (within the one-query cost of the rule).
- `*TST?`, `*CAL?` and the self-calibration STATUS query `:SYSTem:SELFCal?` (never sent, by decision; the guide's example text
  blurs the command and the query form, and the same header might start a second calibration). The duration of a calibration was
  first known only as less than 900 s; on the second run (2026-12-08) the owner saw it finish in about 6 minutes or less, one observation (see "Self-calibration (observed)").
- The sign of the trigger delay in the waveform time axis (needs a signal).
- WAVEDESC offsets that read 0 on the open input (vertical and horizontal offset) and the
  sequence-mode fields; sequence-mode frames; `:WAV:BYT MSB`; `:WAV:INT` other than 1.
- TODO-VERIFY (scope.py, the byte swap in `fetch_waveform`): that WORD data is sent MSB-first while `:WAV:BYT?` reads MSB. The unit was only ever read as LSB; over LAN the driver
  decodes by the order the unit reports, and every path that decodes as MSB carries a warning saying so ("never verified on this unit").
- Whether the guide's formula multiplies the offset by the probe ratio (needs a signal).
- What `:ACQ:RES? 16Bits` means for the 12-bit ADC.
- Whether the scope locks its front panel during transfers.
- Measurement values with signals other than the ones tried: with open inputs only zeros were seen on 2026-12-07; on 2026-12-09 a 1 kHz square wave read 1000.0002 Hz and a duty of 49.999 %.
- Why timebase writes are sometimes ignored (settling after autoset is the only hint).
- Open (round 34): prefixed forms such as `C1:CURS:MIT?` are not recognised by the cursor matcher; they are reachable only from library `Scope.query` (the raw path refuses them, no typed method builds them).

## Exercised only offline

The reply-loss handling beyond the one measured case, the busy-scope paths (the fakes model
them; the unit was never busy long enough), the latch, the file confinement, and the
`INITIATE_ABORT_BULK_IN` recovery as a means of recovery (it is sent after each timeout and
did no harm).

## Leftover transfer tails and coerced timebase values (review round 5)

- **Abandoned-transfer tail.** A read killed mid-transfer leaves the rest of that transfer (up to 64 KiB)
  in the bulk-IN pipe. The reader now skips such a tail in one session, bounded by bytes
  (4 x `max_transfer`) rather than packets, accepting a header only if it carries the tag being
  waited for once it is past the first 16 bytes (so sample bytes cannot pass for a header). Offline
  tests use the measured device model (64-byte one-packet reads, ZLP) for tails of 1 byte to 140 kB.
  Not exercised on hardware (needs a deliberately abandoned transfer).
- **Timebase read-back.** A write is retried only while the read-back still equals the value from
  before the write (silently ignored). A different value is the scope snapping or clipping the request:
  it is reported with `coerced: true` and a note, not retried. Whether the real unit snaps off-grid
  scale or delay values is TODO-VERIFY (not measured yet).

## Second event: USB writes time out after a list-valued trigger setter (measured on hardware)

- **What was sent:** `:TRIGger:PATTern:INPut L,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,X,H`, 20 comma-separated values,
  while the trigger type was PATTern (selected a moment earlier, read back as PATTern, no error queued).
  The unit has four analog channels and no logic probe. `:TRIGger:PATTern:INPut?` reads back 20 `X` entries.
- **What was observed:** the next command, `:SYST:ERR?`, failed with a USB bulk-OUT write timeout (`Errno 60`; not
  just "no reply"), and so did a fresh `*IDN?` from a new session 30 s later, and again after the owner had looked
  at the unit (a later fresh-session `*IDN?` also failed in the write). The owner reported that the front panel
  stayed responsive (they navigated the Utility menu) and that they had not power-cycled the scope. So this is
  not a confirmed total hang as the cursor case was: for a period at least, the USB side stopped accepting
  writes while the user interface was alive. Whether it was a long busy state or a stuck USB function is
  unknown. No recovery was attempted from software (no reset, no re-enumeration).
- **Hypothesis, unproven:** the list addresses C1-C4 plus D0-D15; setting a digital input state without MSO
  hardware (or setting the whole list at once) is what hung it. It is not known whether a shorter list, a single
  channel, or any of these settings with the type not selected would also hang.
- **Only `:TRIGger:PATTern:INPut` was sent in this event.** `:TRIGger:DELay:SOURce` takes the same X/L/H list; it was read (it answers 20 `X`) but never sent as a set,
  so it has not been shown to hang. It is denied because it is the same kind of setter (by analogy, not by observation).
- **Policy:** `:TRIGger:PATTern:INPut` and `:TRIGger:DELay:SOURce` (the same X/L/H list) are never sent: the typed
  tools and the raw-write deny list refuse them in every spelling, with this reason. Reading them stays allowed.
  General rule since then (docs/safety.md): a setter reaches the instrument from a tool only after it was verified
  live on this unit; the per-setter status is in `src/siglent_sds2354xhd/status.py` and `docs/surface-status.md`.

## Trigger types (measured on hardware)

- All 22 types' settings (EDGE, PULSe, SLOPe, INTerval, PATTern, RUNT, WINDow, DROPout, VIDeo, QUALified, NEDGe,
  DELay, SHOLd, IIC, SPI, UART, LIN, CAN, FLEXray, CANFd, IIS, SENT) read back with the type selected; `:TRIG:TYPE`
  accepted every one of them; a health check passed after each type.
- **`-200` and no reply on a bare query, not a hang:** `:TRIGger:PATTern:LEVel?` with the PATTern type active
  logged `-200` and gave no reply, and the scope kept answering (patient `*IDN?`). With a source argument,
  `:TRIGger:PATTern:LEVel? C1` answers `C1,0.00E+00`. With another type active the bare query answers
  `C1,0.00E+00`. `:TRIGger:DELay:LEVel? C1` also answers with the argument. So level queries of these two
  types are sent with the source of every channel that is on.
- **Time limits are clipped depending on the limit mode:** on PULSe with limit GREATerthan, `tupper` 1e-6 read
  back 2e-09; on SLOPe with INNer, `tlower` 1e-6 read back 2e-09 while `tupper` 2e-6 took. The tools report the
  read-back and a note when it differs from the request.
- Setters verified live (before the hang): PULSe polarity, limit, tupper, level, coupling, nreject; SLOPe slope,
  limit, tupper, tlower, hlevel, llevel. More were verified in later runs (sections below); the current status of every
  setter is docs/surface-status.md.
- **The edge trigger level is clamped by the unit (observed once, 2026-12-09):** with CH1 at 1 V/div, 0 V offset and a probe factor of 10, in NORMal mode,
  a level of 5.0 V read back 4.1 V (11:01:09); 1.5 V read back 1.5 V. The tool returns the read-back, so the result shows the clamp; the rule behind 4.1 V was not
  investigated.

## Implemented from the guide, not yet verified on hardware (status table: docs/surface-status.md)

Anything unverified is refused by the tools until it has been sent live once (accepted, read back, health check). The list is
the `unverified` rows of docs/surface-status.md, which is generated from the code. The `withheld` and `known-hang` rows there
are different: they are never to be sent, by any tool, raw path or live test. Later sections of this file record what was
verified since this section was first written. Among what is still unverified: the digital channel on/off and
settings; reference settings and saving into a reference; internal storage (setup slots, local waveform files); clearing the
sweeps; the generator (`C1:BSWV`, `C1:OUTP`); advanced-measurement `source2`; and the states named by the `.other_*` rows.
Cursor values were read with cursors ON in `MANual,X` first and in all five modes on 2026-12-09 at 15:20 (see "The 2026-12-09
probe sweep"). `MITem?` is never sent by any tool, in any cursor state: it hung the unit every time it was sent (four single
sends, three with cursors off and one with cursors on, plus the 2026-12-07 sequence). `SOURce2?` is not sent in the MANual
modes. TODO-VERIFY: a cursor mode other than the five (the state read sends nothing more there). The reply shapes of the
queries never observed are unknown; the fake invents plausible ones (marked assumed in tests/fake_scope.py).
Self-calibration: see "Self-calibration (observed)" below.

### Outcome of the second event (observed)

- The state lasted more than an hour. A fresh-session `*IDN?` timed out in the bulk-OUT write at about 30 s, 40 min and
  later; a patient wait alone did not recover it. The device still enumerated (vendor `0xf4ec`, product `0x100c`) throughout.
- **Unplugging and replugging the USB cable at the scope (no power-cycle) recovered it:** the next fresh session's `*IDN?`
  answered at once. One observation, not a general rule.
- After recovery: the error queue was **empty** (the scope logged nothing readable about the pattern-input write),
  `*ESR?` read 16 once (execution-error bit; the queue had nothing) and 0 afterwards, `*STB?` 0. The trigger type was
  still PATTern, all other settings as before, the screenshot showed the normal screen (no dialog), and the clock had been
  set approximately from the front panel by the owner. Not read back: the pattern input list (reading it was dropped from
  the plan).
- So: not a confirmed total hang. The front panel stayed responsive and the USB function recovered by a cable replug.

## Measured on hardware: first live verification of settings (display, acquisition extras, system, measure)

- `:TRIG:TYPE EDGE` accepted (the unit had stayed in PATTern); then, one setter at a time with `*IDN?` and the error queue
  checked after each and the original value written back and read back: DISPlay AXIS, AXIS:MODE, AXIS:POSition, COLor,
  GRIDstyle, MENU, MENU:HIDE, TYPE (a different value, read back, restored); GRATicule, INTensity, PERSistence, TRANsparence
  (same-value writes only); ACQuire AMODe SLOW and MMANagement FSRate (restored: 20M / 2 GSa/s afterwards); SYSTem BUZZer and SSAVer
  (1MIN, restored). All accepted, no error-queue entry.
- MEASure: ASTRategy MANual, RDISplay FLOating, THReshold:TYPE ABSolute (restored), THReshold:SOURce C1 (same value): accepted.
  `:MEASure:GATE ON` was **accepted without error but read back OFF** (ignored in the default state); `:MTESt:FUNCtion:BUZZer ON`
  likewise. `:MTESt:FUNCtion:COF ON` was **rejected with `-200,"Execution error"`** (no hang, nothing changed): mask-test function
  options appear to need mask test on or a mask. The run stopped there by design; the rest of stage 3 was not run.

### Stage 3 outcome (measured on hardware)

Accepted, read back, health ok, restored: mask-test SOURce (same value) and TYPE (ALL_OUT); search EDGE source, slope (FALLing) and level
(same value); history INTerval (same value); counter LEVel, MODE (PERiod), SOURce and STATistics (on); DVM MODE (DCRMs) and SOURce (same).
**Accepted without error but ignored (read back unchanged) while their feature is off:** `:MTESt:IDISplay ON`, `:SEARch:MODE SLOPe`
(search off), `:DVM:ALARm ON`, `:DVM:ARANge ON`, `:DVM:HOLD ON` (DVM off), `:MEASure:GATE ON`, `:MTESt:FUNCtion:BUZZer ON`;
`:MTESt:FUNCtion:COF ON` was rejected with `-200` (mask test off). These are candidates for a later "feature on" stage, not failures.
The mode-gated search groups (slope, pulse, interval, runt) could not be reached because the search mode cannot be changed while
search is off. Search, mask test, history and DVM were all left off, as found.

### Clock (measured on hardware)

`:SYSTem:DATE` in the `YYYYMMDD` form then `:SYSTem:TIME` in the 6-digit `HHMMSS` form (the guide's text says 8 digits; its example and the
unit's replies are 6): both accepted, read back exactly, health ok, error queue empty. The unit has no time-zone command, so the
host's local wall-clock time is what is written. `sds_set_clock` is verified.

### Guide typo: serial bit order

The programming guide lists the SPI/UART/I2S bit order as `{LSM|MSB}`; the unit answers `LSB` for SPI and UART (both read on this unit; I2S was never read) and `LSM` is a typo. The field tables use
`LSB|MSB`; `tests/test_surface.py` fails if `LSM` returns.

### Measured on hardware: setters are ignored while their feature is off (a pattern)

`:FUNCtion1:OPERation FFT` was accepted without error but read back `ADD` while F1 was off; after `:FUNCtion1 ON` the function read back ON.
Same pattern as `:MEASure:GATE`, `:SEARch:MODE`, `:MTESt:IDISplay` and the DVM alarm, auto-range and hold options: an operator, mode or
option setter of a feature that is off is accepted and ignored. The sequence for a feature is therefore: switch it on, then set its mode
and settings, then restore the settings, then switch it off. The first stage-4 plan had the operation before the switch and stopped at its
gate (nothing but F1 left on, restored by the plan's own `:FUNCtion1 OFF`). The stage-5 (decode) plan has the same flaw (protocol and format
before decode and the bus are on) and was not run.

### Stage 6 outcome: the 13 standard trigger types (measured on hardware)

INTerval, RUNT, WINDow, DROPout, VIDeo, QUALified, NEDGe, SHOLd, IIC, SPI, UART, LIN, CAN: each type was selected, its settings were read, written
(a different value where there is a choice, otherwise the same value), read back, restored, and the type returned to EDGE; `*IDN?` and the error
queue were checked after every setter. No rejection, no hang, no side effect at the end of any run (trigger type EDGE, C2-C4 off, 20M / 2 GSa/s).
Accepted but ignored: `:TRIGger:VIDeo:FCNT` (a custom-standard setting, unchanged under NTSC). Skipped by the runner because the value had changed
since the plan was made: `:TRIGger:NEDGe:HSTart` (it read LAST_TRIG after the hold-off mode had been toggled EVENts and back to OFF earlier in the
same run, then read ACQ_START again at the end of the run; the hold-off start looks coupled to the hold-off mode). Settings that were written with
their own value only are marked as such in docs/surface-status.md. Sources that were off (C2-C4: IIC SDA, SPI MISO/MOSI/CS/NCS, UART TX, SHOLd DSource)
were not written.

### Feature-on stage and the decode stage (measured on hardware)

With the feature switched on first, then its mode, then its settings (restored in reverse order): DVM alarm, auto-range and hold; measure gate (on) and its
GA/GB window; mask-test buzzer, SOF and the invert display option; search mode (SLOPe, PULSe, INTerval, RUNT read back) and the slope/pulse/interval/runt
settings; decode on, bus 1 on, protocol UART, format HEX and the UART settings: accepted and read back. Still not accepted with the feature on:
`:MTESt:FUNCtion:COF ON` (rejected `-200`), `:MTESt:FUNCtion:FTH ON` (ignored), and the search PULSe and RUNT polarity (read back unchanged; on 2026-12-09 15:32 these two were found to read back inverted and are now verified, "The 2026-12-09 probe sweep").
**Side effect:** switching decode and bus 1 on and the protocol to UART rewrote the decode thresholds of bus 1 from 0.2 V to 0.041 V (UART RX/TX and
IIC SCL/SDA read 0.041 V afterwards), and restoring the protocol and switching decode off did not undo it; the stage stopped at its end-of-stage
re-read with that as LEFT CHANGED. The threshold steps of the plan were skipped (the values had changed since the plan).

### Decode thresholds (measured side effect, precise statement)

With nothing on the inputs, switching decode on, bus 1 on and the protocol to UART rewrote the decode thresholds of bus 1 from 0.2 V to 0.041 V (UART RX and TX,
and the IIC SCL and SDA thresholds read 0.041 V afterwards). Switching the protocol back to IIC and decode and the bus off did not undo it. Sending the plan's own
`:DECode:BUS1:UART:RXTHreshold 2.0E-01` (and TX) with decode OFF was accepted and ignored (read back 0.041 V): decode setters are ignored while decode is off,
like every other mode setter. Cause unknown; it looks like an automatic threshold. `sds_decode` therefore reports the thresholds read back, with a note, after it
enables decode, a bus or a protocol. The IIC thresholds were left as they are (no unreviewed setter was sent).

### First computed-value queries (measured on hardware, features on, gates read just before)

With the feature on, in the matching mode and with the source channel on, on an open input, each followed by `*IDN?` and an empty error queue:
- `:MEASure:ADVanced:P1:VALue?` -> `7.708E-04` (a number); `:MEASure:ADVanced:P1:STATistics? MEAN` -> `8.93229E-04` (a number, more digits; only MEAN was sent).
- `:SEARch:COUNt?` -> `0` (an integer, EDGE mode). `:SEARch:EVENt?` was not sent in that run (sent later, with a signal: see "Verified live on 2026-12-09").
- `:HISTory:FRAMe?` -> an integer (acquisition stopped, history on); `:HISTory:TIME?` -> `HH: MM: SS. uuuuuu` with spaces after the colons (the driver strips them).
  `:TRIG:STOP` and `:TRIG:RUN` through the runner: the acquisition was running again afterwards (status Auto).
- `:MTESt:COUNt?` was **not** sent: `:MTESt:OPERate ON` was accepted and ignored (read back OFF) even with mask test on, so its gate (operate on) could not be met. It needs a
  mask (or a signal) first. (Cursor values, the UART decode result, `:SEARch:EVENt?` and the mask counts were sent in later runs: see "The hang" and
  "Verified live on 2026-12-09".)
- Setters accepted but ignored even with the feature on: `:MTESt:FUNCtion:FTH ON`, `:MTESt:OPERate ON`, the search PULSe and RUNT polarity; rejected with `-200`: `:MTESt:FUNCtion:COF ON`.
  These needed a signal or a precondition not known then. Later, on 2026-12-09, `:MTESt:OPERate ON` applied with a mask made (12:55), and the search polarities were found to read back inverted (15:32);
  `FTH` and `COF` are still not verified.
- FFT stage (F1 on, operation FFT, 14 fields, FILTer, back): no slowdown, health checks 4-16 ms.

### Recall factory default as the baseline (measured on hardware)

After `:RECall:FDEFault`: trigger EDGE/AUTO, 20M, 2 GSa/s, C1 on and C2-C4 off, every feature off, generator output OFF. Date and time **survived** the default (no jump). The display
settings and the buzzer/screen saver were unchanged (as measured before). The IIC decode thresholds returned from 0.041 V to 0.2 V; the UART decode thresholds stayed at 0.041 V
(UART RX and TX), so the threshold side effect partly survives a default.

### Math F1 and FFT (measured on hardware, corrected order)

F1 on first, then the operation: FFT accepted and read back, 14 FFT fields (centre, mode, points, reference level, scale, search mode and order, table options,
excursion, threshold, span, window; eight of them with a same-value write only), operation FILTer and `filter_type`, then operation back to ADD and F1 off.
The filter HF/LF frequency queries and `fft_unit` were not sent. No rejection, no side effect, health checks 4-16 ms (no slowdown with FFT at 2M points).

### Correction: search settings (round 12)

The feature-on stage verified the search mode and the settings of the SLOPe, PULSe, INTerval and RUNT groups **except the two slope settings (`search.slope.slope` and
`search.interval.slope`), which were skipped by the runner as changed since the plan and never sent**, and except the pulse and runt polarity (ignored). All four were set on 2026-12-09 at 15:32 and are verified (they read back inverted). Values read
while search is off may not be the ones in force: a search slope read RISing with search off and FALLing with search on, so the tools do not read the mode
settings while search is off. Several verifications are same-value-only; the status table lists them as `verified_same_value`.

## Measured on hardware, function check part A (inputs open)

About 6 400 driver operations, no hang. Facts that changed the driver (details and tables: docs/function-check/part-a-no-signal.md):

- **Simple measurements lag a setting change.** After a vertical-scale change the first `measure()` call returned the previous range's values in 12 of 12 cases;
  `:MEAS:SIMP:VAL?` also answers error text instead of a number (`The number of measurements is zero`), and in the lag experiment the same values
  (`5.208E-02`, `6.1078E-03`) came back unchanged for 8 s while the acquisition was running. The acquisition counter is no evidence of freshness (stale values were seen
  0.3 s after two new acquisitions). The driver marks every change it makes in a state file shared by all sessions and processes (next to the lock; the lock path is normalised once, so a relative `SDS2354XHD_LOCK` pairs lock and state; a failed write is retried, stamped in place, remembered per path and healed by the next successful write); a measurement within 10 s of a change waits
  1.5 s, reads twice 0.4 s apart and reports `settled: true` only when the values changed between the reads, otherwise `settled: false` with the note that the readout can lag
  for several seconds; error text is returned as `invalid` (value null).
- **`:ACQ:SRAT?` and `:ACQ:POIN?` are stale for about 1-1.5 s after a memory-depth change even after `*OPC?`** (38 of 48 accepted changes). Settled values satisfy
  rate = min(max rate, depth / window) and points = min(depth, rate x window) (window = 10 divisions, max rate 2 GSa/s, or 1 GSa/s with the slow channel
  combinations). `set_acquisition` polls (3 s bound) until they do and returns `settled: false` otherwise; `fetch_waveform` refuses to size pages from values read
  within 5 s of a change until they are consistent.
- **ERES:** 0.5, 1.0, 2.0 and 3.0 bits were accepted as asked; 4.0 was coerced to 3.0 with no error (2 GSa/s; the limit may depend on the sample rate). The driver reports `coerced`.
- **Timebase:** 2e-10 s/div from 1e-6 was clipped to 1 ns/div (the minimum); a request below 1 ns/div while the scale already sits there is accepted without error and
  nothing changes: reported as coerced (clipped at the limit) instead of a failure.
- **`fetch_waveform` right after `run()` then `stop()`:** the restart clears the record and the descriptor's interval is not a finite number; the driver now says so.
- **DVM:** the reading lags a mode change by about 1 s; `set_dvm` waited 1.5 s then (the earlier value; the wait is now 2.5 s) and says so (`settled_after_s`).
- **Counter:** `:COUN:CURR?` answers 1.0 when the frequency is below the counter's range (the screen shows `< 2.0 Hz`): returned as `below_range: true`, value null.
- **Memory depth by channel combination:** one channel, or C1+C3, C2+C4, C1+C4, C2+C3: 20k, 200k, 2M, 20M (2 GSa/s per channel); C1+C2, C3+C4, or three or four channels:
  10k, 100k, 1M, 10M (1 GSa/s). Other values answer `-224`; the driver checks before sending and names the allowed set.
- `*ESR?` read 48 at the end of the check with an empty error queue (the `-224` rejections explain the execution-error bit; the command-error bit has no queued error).

### Live check of the function-check fixes (open inputs; verified setters; health after each operation)

- Depth by channel combination: with C1+C2 on, `2M` is refused by the driver before sending (no `-224` in the queue) and `1M` accepted; back to one channel, `20M` accepted.
- Settling at 1 ms/div: depth changes 20M -> 2M -> 20M -> 200k -> 20M each returned the settled rate and point count (200 MSa/s and 2M points; 2 GSa/s and 20M; 20 MSa/s and
  200k points) in 0.3-0.4 s, `settled` true.
- Timebase: a request of 0.5 ns/div at 1 ns/div returned `coerced` (clipped at the minimum) in 0.8 s.
- Measurements: 0.3 s after a range change the values were still the previous range's (17 mV pk-pk at 2 mV/div, where 0.5 mV is right) although two new acquisitions had
  completed, so the driver also waits 1.5 s after a change; then the first call was correct (0.46 mV pk-pk, 62 uV sigma at 2 mV/div; 40 mV and 5.7 mV at 1 V/div). A second
  call straight after answered `The number of measurements is zero` (returned as `invalid`) or a repeated STDEV (flagged): re-enabling the items makes the scope recompute for a while.
- DVM: the reading after a mode change was returned after the 1.5 s settle (`settled_after_s`). Counter: with C1 as source and nothing connected, `:COUN:CURR?` answered 1.0:
  returned as `below_range`.

### Acquisition counter and the shared settle state (measured on hardware, round 13)

- `:ACQ:NUMACq?` read 48 on every one of eight reads 0.5 s apart, and 48 again when stopped; after `run()` it read 0 (it had read 9644 in an earlier
  state). That was first taken to mean the counter is not live. It is live: it was seen climbing fast earlier, and the flat 48 and the 0 were the
  symptom of the dead-acquisition state described below (see "Dead acquisition"). It is still not used as evidence of freshness for a change (it does not
  say which acquisition it counts), only to tell whether the scope is acquiring at all.
- Through the MCP tool path with a fresh process per call: a vertical-scale change followed by `sds_measure` in the next process waited out the settle time (1.6 s), read twice and
  reported `settled: true` with the evidence (0.48 mV pk-pk at 2 mV/div, 40 mV at 1 V/div); an immediate second call returned error text (`invalid`, `settled: false`). A depth change
  followed by `sds_waveform` in the next process returned the settled rate and point count (200 MSa/s and 2M points at 1 ms/div) and fetched.

### Settle state, round 14 (design, not a hardware measurement)

The state that says "a setting was just changed" is fail-safe (docs/mcp-tools.md): only an absent file means no known change; a file that is unreadable, not regular, another user's,
hard-linked, corrupt, NaN, dated more than 5 s ahead of the clock or oversized counts as "just changed"; a change that cannot be written is remembered in memory; every driver write marks a change (one choke point, the
exceptions are `*CLS`, the `:WAV:` readout pointers and the driver's own measurement plumbing). Front-panel changes are invisible to the driver. A measurement is `settled` when the
values changed between two reads and at least 1.5 s have passed since the last known change, or at least 10 s have passed (or nothing is on record), and voltage-type values fit the
current screen range (a stale 17 mV reading at 2 mV/div does not and is listed under `implausible`).

## `:TRIG:STAT?` vocabulary and run control (measured on hardware, 2026-12-08)

Open inputs (nothing connected), edge trigger on C1 at 0 V, 1 us/div, one channel on. Each row is a block of reads one second apart of `:TRIG:STAT?` and
`:TRIG:MODE?` after the action. The panel keys were pressed by the owner, who watched the screen; the driver stop, run, single, force-trigger and
trigger-mode calls went through the typed driver methods.

| Action | Mode | Status reads (in order) |
|---|---|---|
| running in AUTO (baseline), 4 reads | AUTO | `Auto` x4 |
| driver stop in AUTO, 2 reads | AUTO | `Stop` x2 |
| panel Run/Stop key from stopped (owner: key light green, trace changed brightness) | AUTO | `Auto` x4 |
| driver stop, then panel Single key from stopped (owner: the trace line disappeared) | SINGle | `Ready` x4 |
| driver stop, then panel Normal key from stopped (owner: screen text changed from stop to normal) | NORMal | `Ready` x4 |
| driver mode AUTO, then run | AUTO | `Ready`, `Auto`, `Auto`, `Auto` |
| driver mode NORMal, running, 4 reads | NORMal | `Ready` x4 |
| driver stop in NORMal, 2 reads | NORMal | `Stop` x2 |
| driver run in NORMal | NORMal | `Arm`, `Ready`, `Ready`, `Ready` |
| driver `single()` (stop, then mode SINGle) | SINGle | `Arm`, `Ready`, `Ready`, `Ready` |
| driver `force_trigger()` from SINGle (returned mode before SINGle, after FTRIG, not restored), 5 reads | FTRIG | `Arm`, `FStop`, `FStop`, `FStop`, `FStop` |
| driver mode AUTO, then run (again) | AUTO | `Ready`, `Auto`, `Auto`, `Auto` |
| driver `:TRIG:MODE AUTO` from FTRIG/`FStop` (the status read the setter itself returns, before the run above) | AUTO | `Arm` |

- Distinct strings seen: `Auto`, `Stop`, `Ready`, `Arm`, `FStop`. `Trig'd` and `Roll` (in the guide) were not seen: with no signal nothing triggered, and no roll
  timebase was tried. **Update 2026-12-09: `Trig'd` has now been seen**, for the first time, with a real signal (a probe on the 1 kHz probe-compensation
  output, AUTO, 200 us/div): the first read of it was 10:59:33, and a running unit with a signal read `Trig'd` on the status calls and the trigger waits that day (the driver's own acquisition check gave the
  verdict "unknown" with the counter flat at 48 on those runs). `Roll` had not been seen then; it was seen later that day, in ROLL mode.
- `Arm` and `Ready` can be one-read transients. `Arm` was the first read after a run in NORMal, after `single()` and after a forced trigger; `Ready` was the first
  read after a run in AUTO, before `Auto` took over. In the same session `Arm` was also the status in proof-of-life reads taken moments after a run in
  AUTO (during the offset sweeps). A single status read right after an action therefore does not identify the settled state.
- A forced trigger from SINGle leaves the mode at `FTRIG` (the driver reports mode before SINGle, after FTRIG, `restored: false`) and the status at `FStop`. A later
  `:TRIG:MODE AUTO` and run returned to `Auto`.
- **The panel Normal key re-arms a stopped unit.** The unit had been stopped by the driver (the screen text read "stop"); the owner pressed Normal once, did not press
  Run, and the status read `Ready` with mode `NORMal` on all four reads. So a stop does not stay a stop: a mode change at the front panel arms the unit again without
  Run. Anything that assumes "stopped stays stopped" while someone is at the panel (a fetch that stopped the acquisition for the read) can be wrong. The leftover stop
  record drops its entry on `Ready` at the next status read, by design (docs/safety.md). The Single key from stopped did the same (`Ready`, mode SINGle). A mode set
  through the driver did the same from `FStop`, once (`:TRIG:MODE AUTO` returned status `Arm` before any run). One observation per key.
- **`:TRIG:RUN` while already running** (AUTO, 9644 on the counter, status `Auto`): no error, status still `Auto` at the end, error queue empty. The counter read 9644 from
  0.1 s on; after a stop and run it reads 0 or low at first (see "Dead acquisition"), so this run did not reset the counter as a stop-and-run does. Whether it restarted the
  acquisition in any other sense is not shown.
- Not tested here: the Run/Stop key while running, any key while NORMal is waiting for a trigger. (`Trig'd` with a real signal was seen on 2026-12-09, above.)

## Self-calibration (observed)

One run, warm unit, factory defaults, every input and the generator output open, the owner at the unit:

- `:SYSTem:SELFCal` (no argument) was accepted: a set with no reply. Nothing at all was sent during the quiet period (the unit may
  ignore or hang on anything sent while busy; see the first hang class).
- `*IDN?` written 900 s after the start was answered at once, so the calibration took less than 900 s. The real duration is NOT
  known (nothing was sent earlier).
- The error queue was empty afterwards and no setting changed (a state snapshot before and after was identical, volatile fields
  aside).
- The screen showed a "Self Cal finished" dialog that asks for a touch or a key press; the front panel showed "Remote" in red. The
  unit answered SCPI while that dialog was still up, so an answer to `*IDN?` does not mean the dialog was dismissed.
- Not verified: the status query `:SYSTem:SELFCal?` (never sent), whether the calibration changes anything with a signal connected,
  the duration, what a USB write during the calibration does (the driver never sends one before the quiet period is over).

Driver behaviour: `docs/safety.md` ("Self-calibration is the one operation..."). A bulk-OUT write to a busy unit may be NAKed, so the
`*IDN?` that closes the calibration out is written with a timeout equal to the time left to the deadline; the read that follows is a
single request that is never aborted before the deadline (`Transport.read_patient`).

### Second run (2026-12-08, healthy warm unit)

Through the driver's own self-calibration path (`Scope.self_calibrate`), every input and the probe-compensation output open, nothing else connected
except the USB cable, the owner at the unit. The unit had been on continuously for about 10.5 hours (the owner's power-on time, read as 632 minutes
before the start of the run) and was acquiring (`:ACQ:NUMACq?` 9644 flat, trigger status `Auto`, trace on screen, remote lock off, error queue empty).
The unit had been moved about half a metre away from other powered equipment, still powered on, earlier that day; the slopes measured before the
calibration equalled those measured before the move (docs/function-check/part-a-no-signal.md, "Follow-ups on 2026-12-08").

- Command sent at 20:11:47 local (host clock). The driver then sent nothing for 900 s, then one `*IDN?`, which was answered at once (`answered_after_s` 900.0);
  the error queue was empty and the panel was not locked (the remote-lock read), so the driver sent no release command.
- **Duration: about 6 minutes or less, one observation.** Two readings from two clocks, so no difference is quoted: the command went out at 20:11:47 by the
  runner's (host) clock; the owner's observations were a progress percentage on screen (9 % at about 20:12:30) and "Self Cal finished" with relay clicks "by about
  20:17:30", an approximate reading of their own clock, not a timing. The earliest finish is not known. The 900 s quiet period is conservative against this one
  observation. The driver's 300 s minimum quiet period (`quiet_s`) is probably shorter than this one observed duration; this text promises no change to it.
- The dialog text read "touch screen or press any key to exit". At the end of the quiet period (about 15 minutes after the command) it was still on screen,
  no `Remote` text was shown, and one touch cleared it. So `*IDN?`, the error queue and the remote-lock read were answered with the dialog still up, and in this
  run the front panel was not locked (compare "Remote lock (observed)": the lock seen after the first run was on before it).
- The state snapshot taken just after the calibration equalled the baseline in all 52 compared values (the first calibration also changed none).
  Trigger status `Auto`, `:ACQ:NUMACq?` 9644 and a trace on screen (2 652 pixels) followed 13 s after the owner cleared the dialog.
- What it changed: the 5, 2 and 10 V/div offset-step slopes moved (docs/function-check/part-a-no-signal.md, "Follow-ups on 2026-12-08"). That is the only
  measured effect of a calibration so far, with inputs open.
- Still not verified: the status query `:SYSTem:SELFCal?` (never sent), a calibration with a signal connected, what a write during the calibration does.

## Remote lock (observed)

- After the self-calibration the front panel was dead: `:SYSTem:REMote?` read ON (a scan at an earlier time read OFF). No client ever sent a
  REMote set or a USB488 REN/GTL/LLO request. The owner reports that the red "Remote" label had been on screen for hours BEFORE the
  self-calibration, so the calibration is not the cause. The trigger is unknown; candidates in the gap: `*RST`, `:RECall:FDEFault`,
  clock sets, buzzer or screen-saver setters, bulk reads.
- While ON, touch and keys are dead, and the "Self Cal finished! Touch screen or press any key to exit!" dialog cannot be dismissed.
- `:SYSTem:REMote OFF` sent once: accepted, read back OFF, error queue empty, panel and touch came back, the dialog was then dismissed by touch.
- `:SYSTem:TOUCh?` answers (ON while the panel was dead). No TOUCh set was ever sent.
- 2026-12-08: after a power cycle that morning the lock read OFF, and it stayed OFF through a second self-calibration (no `Remote` on screen, panel not
  locked, nothing sent to release it). One more observation that the calibration does not lock the panel by itself.
- Not verified: `:SYSTem:REMote ON` (never sent), what turns the lock on, whether it survives a power cycle. `SDS2354XHD_DEBUG_REMOTE` collects the
  open/close bracket data (docs/safety.md).

## Dead acquisition (observed)

For about five hours the unit looked normal to every status the driver read, yet acquired nothing:
- `:TRIG:STAT?` read `Auto`, and `Arm` after a stop/run; `:ACQ:SRAT?` and `:ACQ:POIN?` were normal; settings were accepted and read back; the error queue was empty.
- The screen showed no trace, and `:ACQuire:NUMAcq?` was flat (48 on one read series, 0 after a run, 0 for hours).
- It survived `:RECall:FDEFault` and `*RST`; it was not caused by the self-calibration (it began earlier). The cause was unknown then; a fetch of a RUNNING
  acquisition is the reproduced cause on 2026-12-09 (below), one unit.
- A forced trigger never completed (the status did not go on to `FStop`).
- **A hard power cycle cleared it.** The owner power-cycled the unit the next morning (2026-12-08): the acquisition was back, with a trace on
  the screen, trigger status `Auto`, factory defaults and the remote lock off. `*RST` and the factory default had not cleared it, so the only
  known cure is a power cycle. One observation.

### Reproduced cause: a waveform fetch of a running acquisition (observed 2026-12-09, 4 of 4)

Scope of the finding: one unit, one firmware, one signal (a probe on the 1 kHz probe-compensation output, 0 to 3 V square), one timebase (200 us/div),
20M depth with a 4M-point record, AUTO edge trigger on C1, everything through the real MCP server (live log, not committed).
- **The sequence.** A single-page waveform fetch (20000 points, BYTE) of a RUNNING acquisition left the unit apparently fine: the trigger status read `Trig'd`
  (in cases 2 and 3 below a status read or a trigger wait right after the fetch also read `Trig'd`; the driver's own acquisition check never passed that day: its verdict was "unknown"). The NEXT stop followed by a run never
  acquired again: the trigger status read `Arm` and stayed there, `:ACQ:NUMACq?` read 0 (three reads over 6.3 s at the first occurrence, 11:00:52), the
  screenshot showed no trace, a single read `Ready` for 3 s and never `Stop` (11:00:59), and a forced trigger left the status at `Arm` (11:01:09; that
  test ran in NORMal mode with the trigger level read back as 4.1 V, above the 3.3 V maximum of the signal, so it is a weak test). The owner reported that the
  front-panel Run/Stop key toggled `Stop`/`Arm` without a trace and that a timebase change at the panel did not revive it (owner's report, not in the log).
  Only a power cycle (a normal one was enough) cured it. This is the dead-acquisition state of 2026-12-07 above.
- **Reproduced 4 of 4** (the run that followed each running fetch read `Arm`; the check for a trigger found none after 5 s in case 2, 7 s in case 3 and 6 s in case 4, and
  the counter read 0 for 6.3 s in case 1):
  1. 10:59:37 running fetch; 10:59:59 stop; three stopped fetches; 11:00:06 run: dead.
  2. 11:09:27 running fetch; 11:09:32 stop; 11:09:52 run: dead.
  3. Fresh boot: 11:34:53 running fetch (the status before it read `Trig'd`, and the unit still read alive after it), stop, run: dead (a health check and an error read, then a status read, preceded it in that run; nothing else).
  4. Fresh boot: 11:59:49 `:SYSTem:REMote?` read OFF; running fetch; 11:59:50 `:SYSTem:REMote?` read ON while a trigger wait still read `Trig'd`; `sds_release_panel` released it (read back
     OFF); 11:59:51 stop, run: `Arm`, no trigger after 6 s (11:59:57): dead.
- **Controls that stayed alive, 8 of 8** (each followed by a run and a check that read `Trig'd`): stop then run; stop, 20000 points BYTE at start 0,
  run; the same at start 1990000; stop, WORD 20000 points at start 1990000, run; stop, the full 4M record BYTE in pages (about 6 s), run; and the whole sequence of
  the first occurrence (stop, three stopped fetches, run) preceded by a screenshot (7 with stopped fetches
  between the stop and the run: 11:08:44, 11:08:45, 11:08:46, 11:08:47-53, 11:09:16-24, 12:06:55-56 and 12:07:50-12:08:21, the last two after the
  fourth power cycle with two channels on, 1 GSa/s and a 2M-point record; and 1 stop then run with no fetch, 11:08:43). `sds_measure` (it switches measurements on and off) and screenshots while
  running were followed by acquisition checks and are not the cause (case 3 contained neither).
- **Every control was made as SEPARATE tool calls** (stop, fetch and run each in a session of their own, each with its own sync, the stop at least 0.2 s before the first
  `:WAV:` command). The driver's own stop, read and run inside ONE call, milliseconds apart, was run on the unit later the same day (12:37: a 20,000-point and a full-record fetch of a running acquisition in AUTO; 13:27: one in NORMal): the acquisition restarted each time and `:SYSTem:REMote?` stayed OFF.
- **The 2026-12-07 batch** that preceded the first dead state also contained fetches while running (100 points, twice). The memory-depth change that was
  blamed then was not part of the 2026-12-09 runs, so it is not needed to produce the state.
- **Not known:** which command inside the running fetch does it. `:WAV:DATA?` is the suspect; the source, start, point and width setters and `:WAV:PRE?` were not
  separated from it (the finding is "a waveform fetch", not one command). Not known either: whether it happens at other timebases or depths, or with no signal on the input
  (the 2026-12-07 batch had open inputs and was followed by the dead state, but several other things were in it); whether a running fetch that is NOT followed by a stop
  is harmless for good (the unit looked fine after it in all four cases); and whether the lock comes on with every running fetch (read once).
- **The remote lock.** A running fetch switched it on: on a fresh boot `:SYSTem:REMote?` read OFF just before a running
  fetch and ON just after it, with the unit still triggering (11:59:49-11:59:50, case 4; nothing the driver sends sets it; one reading each side).
  A screenshot taken after the first running fetch of case 1, while the unit still triggered, already showed the red "Remote" label (screenshot,
  not the log), and the owner saw the red label at the shutdown after case 2. In the dead state it read ON after case 3 (11:36:04) but OFF in
  case 1 (11:00:52 and 11:01:18, after a stop, three stopped fetches and a run); what switched it off there is not known. Releasing it does not
  help: released BEFORE the stop and run (case 4, 11:59:50) the unit still died; released in the dead state (11:36:04) it did not revive it
  (stop, run: `Arm`, 11:36:09). So the lock and the red label are a tell-tale of the running fetch, seen before the unit dies, not the mechanism.
  On 2026-12-07/08 the lock read ON in the dead state (22:31) and the owner saw the label for hours.
- **Recovery attempts in the dead state that did NOT cure it** (12:02-12:04, 2026-12-09), each one observation: run; timebase 500 us/div and back over USB; memory depth 2M and
  back to 20M; acquisition type PEAK and back; CH2 on and off; auto setup, which still chose 0.5 V/div, offset -1.52 V, level 1.52 V and 500 us/div for the 0-3 V square wave,
  so the input and trigger path still saw the signal. Earlier the same day: lock release, single, forced trigger and trigger mode changes; and, by the owner's report (not in the
  log), the panel Run/Stop key and a timebase knob change. The owner also reported that the display kept redrawing as settings changed and the clock kept running.
- **A fetch attempted in the dead state failed** with a non-finite horizontal interval in the preamble (12:02:38): `:WAV:PRE?` was answered, but the descriptor
  had no finite sample interval. The driver reports that error with the "NOT ACQUIRING" finding attached when the fetch itself found the unit running and the acquisition check said NOT
  ACQUIRING (the fake does the same in its dead state); a fetch after an explicit stop, as at 12:02:38 (stop, then the fetch), gets the bare error.
- **The counter right after it is switched on** (live unit, healthy, 12:07-12:08), two switch-ons: `sds_counter` returned 0.0 at once and 0.3 s later (12:07:01); and 0.0 at once
  and 1000.0 about 2.3 s later (12:07:19-21). The tool now waits for it (below).
- **Two channels on** (12:06-12:08): 1 GSa/s, 2M points at 200 us/div, the memory depth read 10M; a second sense-pin probe set CH2 to probe 10 as well.
- **Signals on the real unit** (12:07:55-12:08:15, committed driver 0e55895, observed in the live session, not in the MCP log; the logged sessions in and after that window are at 12:08:01 and 12:08:19-12:08:22), during a full-record fetch of a STOPPED 2M-point record with stdin left open: MCP server SIGINT -> the error reply was delivered,
  exit status 130 about 0.5 s after the signal; MCP server SIGTERM -> 143 after about 0.45 s; CLI SIGINT -> 130 and CLI SIGTERM -> 143 within about 0.01 s. The next session synced by
  the `*ESE` route with an empty error queue, the leftover record showed the interrupted sessions and the `:WAV:` pointers left, the next fetch restored the pointers, and a
  run then read `Arm` (12:08:21) and the liveness check a moment later read `Trig'd` (12:08:22).
- **What the driver does about it.** No driver path sends a waveform command, or the pointer restore, to an acquisition that does not read stopped at that moment, and no waveform
  path sends a run unless the unit reads stopped right before it (the history read sends no stop and no run: docs/safety.md, "Acquisition liveness"; a restart inside the window between a status read and the command after it is not caught, below): the status and trigger mode are read first, a running AUTO or NORMal acquisition is stopped, the stop is confirmed by a status read, the fetch is made (any page
  count) and the acquisition is set running again, and every other running state is refused before anything is sent (below). Whether that is enough rests on the finding above:
  the driver's own stop, read and run inside one call was run on the unit later that day and the acquisition restarted each time (above); it is also tested offline against a fake that models the finding, including the lock.

The driver now checks the one reading that showed it, with the following caution. `:ACQ:NUMACq?` read 9644 on a live unit in the mapping scan and
`:HISTory:FRAMe?` read 9644 hours later: the counter may SATURATE at the history-frame capacity, so a healthy, long-running unit may read flat at a
non-zero value. Observed since: after the power cycle, on the healthy unit (live trace on the screen, trigger status `Auto`), `:ACQ:NUMACq?` read 9644 on ten
consecutive reads one second apart. So the counter does sit flat at a non-zero value on a healthy unit. That 9644 is a cap, and how it depends on depth and timebase, is still
not characterised (planned: read it once a second for two minutes at a few depths and timebases).

Observed on 2026-12-08, healthy unit, running in AUTO, 20M depth, open inputs (two timebases only):
- At 5 us/div the counter read 1964 on ten reads one second apart (and 1964 on later pairs of reads). At 1 us/div it read 9644 on every pair of reads taken once
  the unit had run for a while, over about 1.5 hours and across a self-calibration. The ratio 9644 / 1964 is about 4.9, against a ratio of 5 in record length
  (points = rate x window: about 20k at 1 us/div, 100k at 5 us/div). Two points do not fix a law, but they show that 9644 is not one fixed cap. The values
  are consistent with a cap that scales inversely with the record length, as a history-capacity explanation would; `:HISTory:FRAMe?` was not read at these
  timebases, so that is not tested.
- **A third point (2026-12-09, healthy unit with a 1 kHz signal, AUTO, 200 us/div, 20M depth, 4M-point record):** `:ACQ:NUMACq?` read 48 on both reads of each of
  two acquisition checks (0.3 s apart, 11:08:42 and 11:34:52, the unit running and `Trig'd`). 9644 x 20000 / 4 000 000 = 48.2, so three points (20k points: 9644,
  100k: 1964, 4M: 48) fit a cap inversely proportional to the record length; three timebases of one unit with two reads at the last do not make a law. A flat 48 was
  also read on 2026-12-07 in the state first called dead (above); the record length then is not written down, so whether that 48 was this cap is open.
- It climbs after a restart: a read pair at 1 us/div just after the timebase was set back from 5 us/div read 2319 then 8702. Other pairs were taken right after a driver
  fetch (stop, then run) in the offset sweeps, which ran at 5 us/div: they read `0` then 1964 (the first read after a restart can be 0), or `0` then 1837, `0` then 1861,
  1413 then 1964 (non-zero but below the flat value). One pair, 1964 then 1913, is a fall from the flat value, a reset, which `acquisition_liveness` reads as `unknown`.
  So a read right after a restart can be 0 on a live unit; only a counter that stays at 0 through a long wait is the dead signature, as the liveness check already requires.
- A flat non-zero counter (9644 or 1964) therefore does not mean a dead acquisition.

So `acquisition_liveness()` reads the counter an interval apart (25 x the time per division, 0.3 to 3 s) and answers:
- `true` only if the counter ROSE (a fall is a reset: `unknown`);
- `false` only if it is flat AT ZERO through that wait and a longer second wait (2 s plus 1 s per 5M points of depth, at most 8 s), while running in AUTO at a
  timebase below 20 ms/div, with no legitimate-flat condition: a live unit climbs away from 0, and the dead one read 0;
- `"unknown"` otherwise: stopped; a setting changed by the driver moments ago; NORMal or SINGle trigger; roll (trigger status or `:ACQ:MODE`); sequence;
  AVERage, ERES or peak acquisition; math F1 on; history on; a timebase of 20 ms/div or slower; a counter that went down; and a counter flat at a non-zero value ("it may have
  reached its cap").
The figures are proposals. The verdict (other than `false`) is cached 15 s per lock path until a setting changes: a unit that dies is therefore reported `true` for up to 15 s more (front-panel changes do not invalidate it; another process's driver changes do, through the shared state). It appears in `sds_status` (`acquiring`,
`acquiring_note`, `acquisition_check`; not in `sds_health_check`, which is the latch-recovery path and stays minimal), in `sds_measure` (`acquiring`; `settled: false`
when it is false, the numbers are still returned) and at the top level of the `sds_waveform` result (`acquiring`, `live_data`). `check_acquisition=false` (MCP) or
`--no-acquisition-check` (CLI) skips it. `:ACQ:NUMACq?` is a read-only field of the acquisition settings, so it has no entry in the setter status table. It is
a detector, not a cure: what to do about a dead acquisition is for the person at the instrument.

Fetch policy that came with it (rewritten 2026-12-09, after the reproduced cause above): **no waveform command is sent to a running acquisition**, for any page
count. The status (`:TRIG:STAT?`) and, if it is running, the trigger mode (`:TRIG:MODE?`) are read first. **Fail closed:** only a status the driver knows leads anywhere
(stopped: `Stop`, `FStop`; running: `Auto`, `Trig'd`, `Ready`, `Arm`, `Roll`); an empty reply, a garbled one or an uncatalogued word is refused with nothing waveform-related
sent, nothing stopped and no run. Then:
- already stopped (`Stop` or `FStop`): fetch and leave it stopped, as before; the driver sends neither stop nor run;
- running in AUTO or NORMal mode (and not `Roll`): the driver writes its stop to the leftover record, sends `:TRIG:STOP`, **reads `:TRIG:STAT?` and goes on only if it reads
  `Stop` or `FStop`**, reads (pointer queries, setters, `:WAV:PRE?`, `:WAV:DATA?`), restores the pointers and sends `:TRIG:RUN`; the result's `notes` say that the acquisition was stopped for
  the read and, from what happened, whether it was set running again. After the run in AUTO the status is polled for up to 2 s and the result says whether it reached `Auto` or
  `Trig'd`; if it stays `Arm` the result carries a warning that the acquisition has not been seen to restart: that is how the dead state above looked on this unit at 200 us/div, and at a slow
  timebase `Arm` can simply mean that the next acquisition is still filling (inferred, not observed); no retry, no second run.
  Wire order for a running AUTO fetch after the round-31 fixes: `:CHAN<n>:SWIT?`, `:TRIG:STAT?`, `:TRIG:MODE?`, `:ACQ:SEQ?`, the acquisition-liveness check (`:TRIG:STAT?`, `:TRIG:MODE?`,
  `:TIM:SCAL?`, `:ACQ:SEQ?`, `:ACQ:TYPE?`, `:ACQ:MODE?`, `:ACQ:MDEP?`, `:FUNC1?`, `:HISTory?`, `:ACQ:NUMACq?` twice; none is `:WAV:`; skipped with
  `check_acquisition=false`), `:TRIG:STOP` and its `:SYST:ERR?`, `:TRIG:STAT?` (must read stopped), the six `:WAV:<pointer>?` queries, `:CHAN<n>:SWIT?`, `:ACQ:POIN?`, `:TRIG:STAT?`, `:WAV:MAXP?`, `:ACQ:SRAT?`,
  `:TRIG:STAT?`, the `:WAV:` setters (`SOUR`, `WIDT`, `INT`, `STAR`, `POIN`, each followed by `:SYST:ERR?`), `:TRIG:STAT?`, `:WAV:PRE?`, then per page `:TRIG:STAT?`, (from the second page) `:WAV:STAR`/`:WAV:POIN` and their
  `:SYST:ERR?`, and `:WAV:DATA?`, then `:TIM:DEL?`, `:TIM:SCAL?`, `:TRIG:STAT?` (must read stopped, or neither the restore nor the run goes out), the pointer restore and its `:SYST:ERR?`, `:TRIG:RUN` and its `:SYST:ERR?`, then `:TRIG:STAT?` (up to about 2 s). Not even
  a pointer query goes out before the stop, because which `:WAV:` command does the damage is not known;
- any other running state (SINGle armed and waiting, forced trigger, roll; anything that is not AUTO or NORMal): refused before anything waveform-related, and before
  any stop, with the reason and the way out (stop it first, or wait for the single acquisition to complete). A plain run would not put such a state back, which was the
  reason the multi-page path never stopped them either. **Sequence mode** (`:ACQ:SEQ?` ON) while running is refused the same way, worded as untested: a stop and run in the middle
  of a sequence capture restarts it and cannot be shown to restore it as it was;
- **a status that no longer reads stopped.** The status is read again immediately before the first `:WAV:` command, before `:WAV:MAXP?`, before the pointer settings, before `:WAV:PRE?`, before each
  `:WAV:DATA?` page and at the top of the restore after the fetch (after the last page of any fetch, and after any error that reaches the restore). If it does not read `Stop` or `FStop` (the driver's stop did not take, or the acquisition was restarted with the front panel, a mode key or another client), the fetch is
  abandoned before that command: nothing more of `:WAV:` is sent (the pointer restore is `:WAV:` too, so it is not sent) and no run is sent, and the error or the result says what was read and what was left (at the restore: the pointers are left as the read set them and the acquisition as the unit has it). **The window
  that remains** is the exchanges between a status read and the command after it (a key press between the read of the status and the arrival of `:WAV:DATA?` is not caught: the `:WAV:STAR`/`:WAV:POIN` writes and their error-queue reads of a later page, then the
  data query itself, milliseconds; and a restart during the transfer of a page, which takes up to about 1 s for a 1M-point page, is caught only at the next page's check, or at the restore's check after the last page). The raw path (typed `WAVeform:` queries and sets, any spelling) reads the status first
  and refuses unless it reads stopped.
- `stop_first` still means "stop, then read, and leave it stopped"; the same status read after its stop applies.
- `:TRIG:RUN` is never sent after a missed reply or a transport error, nor after an interrupt (Ctrl-C or `SystemExit` in the middle of the fetch: nothing is sent
  after it, neither the pointer restore nor the `*ESE` put-back of a sentinel exchange it fell into, the acquisition may be left stopped, and the `Scope` object
  refuses further commands until `sync()`; docs/safety.md, "Interrupts"); if the stop itself is reported rejected the restore and the run are still tried, because the stop may have taken
  effect, but only if the status read at the restore reads stopped (otherwise neither is sent and the result says what was read) (what the unit does with `:TRIG:RUN` while running: measured on 2026-12-08 in AUTO, no error and the status stayed `Auto`, see "`:TRIG:STAT?` vocabulary and run control").
- **The 5 s rule after a memory-depth change is gone.** It refused a fetch of a RUNNING acquisition within 5 s of a depth change (`RUNNING_FETCH_AFTER_DEPTH_S`, with
  the shared "depth changed at" record and the write-side recognition of depth changes); its only reason was the suspicion that the 2026-12-07 batch (timebase, depth 2M, a
  100-point fetch while running, depth 20M, another fetch, timebase) died of the depth changes. The 2026-12-09 runs produced the state with no depth change at all, and
  with no running fetch there is nothing left for the rule to guard, so it was removed (the settle check that waits for the sample rate and point count to agree after a
  change, a different matter, stays). The 2026-12-07 batch is now explained by the fetches it contained, as far as one unit tells.
- **What a fetch of a running acquisition costs:** the acquisition restarts (the counter and any averaging start over, and in NORMal trigger mode there is a blind window for the length
  of the read: 6 to 7 s for 4M points). Reading several times from one frozen record is `stop_first=true` plus an explicit `sds_control run` afterwards.
- Limits of all this: it is derived from one unit, one firmware, one signal and one timebase, and from a fake that models the finding. The controls were separate calls; the driver's
  own stop, read and run inside one session, milliseconds apart, was run on the unit afterwards (12:37 and 13:27, "Reproduced cause" above).

## The 2026-12-09 probe sweep (five runs, 15:10 to 15:48, one unit)

Five probe runs sent about 3,400 single commands (800, 508, 644, 723 and 697 items) to the real unit between 15:10 and 15:48, each followed by an
error-queue read and a liveness query (`*IDN?`). Nothing hung; the only error codes seen were `-200` (unit alive), `-113` (misspelt headers),
`-224` and `-108`. The runs covered trigger types, cursors, math, search, mask test, history, decode, acquisition, display, measurement setup, DVM
and counter. This section records what the sweep proved for the areas folded into the status table (every area the runs covered, listed above); the
areas it did not reach are listed under "Not reached by any of the five runs". The evidence is the per-command log kept outside the repository; times below are host times.

### Trigger types

- **A type's settings need the type selected.** With EDGE selected, the pulse and slope hold-off group (`HOLDoff`, `HLDEVent`, `HLDTime`), the slope
  `COUPling`, the window `CLEVel`/`DLEVel` and the video `FCNT` each answered `-200` and changed nothing (15:11:08-15:11:23); with their own type selected
  the same commands applied (15:11:32-15:11:45). `HSTart` on pulse, slope and nedge, and `NREJect` on slope, applied whatever the type (15:11:11-15:11:23).
  `trigger_config` selects the type first and says so in the result; the previous type is not restored.
- **Time limits apply only under some limit modes.** Qualified `TLOWer` was accepted without error and not applied under LESSthan (15:43:38, read back
  2.00E-09) and applied under GREATerthan (15:43:49); pattern `TUPPer` was accepted and not applied under GREATerthan (15:13:34) while pattern `TLOWer`
  applied there; delay `TUPPer` applied under LESSthan (15:44:25) and `TLOWer` under GREATerthan (15:44:26). Pulse `TLOWer` under OUTer applied when `TUPPer` had
  been set first (15:22:06). The tool reads the limit in force and refuses a time limit under a limit mode in which it was never seen applied.
- **Two-source triggers ignore a source equal to the partner.** Qualified `ESOURce` C1 with `QSOURce` C1 was accepted and read back C2 (15:43:36); setup/hold
  `DSOURce` C1 with `CSOURce` C1 likewise (15:13:01, 15:45:13). It applied once the partner had been moved first (15:43:47, 15:45:14).
- **Value forms.** Baud values need a unit token (`5Mbps`, `10Mbps`, `9600bps`); FlexRay `FRAMe:COMPare EQUAL` reads back `EQUal` (15:45:53). CAN FD
  trigger `BAUDNominal` was only written with the value found (`100kbps`) and `500kbps`, which answered `-224` (15:46:09; the decode setter took more values on 2026-12-10, see "The 2026-12-10 CAN FD and FlexRay results"). I2S `DSOurce` on an off channel answered `-200` even for the
  same value (15:46:47-15:46:48). SPI `CSSource` and `MOSISource` answered `-200` for an off channel and `NCSSource` accepted it without applying it
  (15:13:01-15:13:14). The per-channel level queries (`PATTern:LEVel`, `DELay:LEVel`) need the channel (`LEV? C1`): the bare query answered no reply and `-200`.
  Video `FCNT` was accepted and not applied under NTSC and CUSTom (15:12:49, part 5). The query spellings `SHOLd:DSOURCE?`, `IIS:BCLKThreshold?`, `IIS:BITorder?` and
  `IIS:WSTHreshold?` need these long forms.
- Not changed: `:TRIGger:PATTern:INPut` and `:TRIGger:DELay:SOURce` (the list setters) were not sent; their reads answered (`X,X,...`, 20 values).

### Cursors (cursors on, 15:20:00 to 15:20:49)

- Mode `MANual,X`, `MANual,Y`, `MANual,XY`, `TRACk` and `MEASure` (set with measurement off) each set and read back. The value queries
  X1?, X2?, XDELta?, IXDelta?, SOURce1? answered in all five; Y1?, Y2?, YDELta? answered `***` in `MANual,X` and numbers in the other four; SOURce2? answered in
  TRACk and MEASure and got no reply and `-200` (the unit alive) in the three MANual axes, as a query and as a set. In MEASure X1 and X2 read 0 and XDELta has more digits;
  in TRACk and MEASure Y1 and Y2 read the trace value at the cursor.
- Set and read back: SOURce1 C1/C2 in `MANual,XY` and `TRACk`; SOURce2 C2/C1 in `TRACk`; Y1/Y2 in `MANual,XY`; X1/X2 in `MANual,XY` and X1 in `TRACk`. `:CURSor:MITem` was never sent.

### Math (F1 on unless stated, 15:25 to 15:32)

- All 22 operations were set and read back (SUBTract 15:25:54; MULTiply to MINHold 15:29:02-15:29:58). Position, scale, source1, source2, label and label text answered under
  every operation tried; `INVert?` answered under ADD, SUBTract, MULTiply and DIVision and got no reply and `-200` (the unit alive) under the other 18 operations (16 of them 15:29:06-15:30:02, FFT 13:27:37, FILTer 15:31:09).
  Each operation keeps its own source1 (C1 under ADD and FILTer, C2 under FFT, 15:30:16).
- FFT: all 15 settable fields were set to a new value, read back and restored (15:30:40-15:30:50); `FFT:AUToset NORMal` was accepted and changed the span (5.00E+08),
  the centre (9.54E+02) and the reference level (+14) (15:30:50); `FFT:SEARch:MON` was accepted without a read-back; `FFT:LOAD` and `FFT:RESET` were not sent.
  FILTer: `FILTer:TYPe` (four values), `LFRequency` (1E7 then 2.5E7) and `HFRequency` (under BPASs, 15:31:42) were set and read back; `HFRequency?` answered only under
  BPASs and BREJect and got no reply and `-200` under LPASs and HPASs (15:31).
- F2, F3 and F4: on, operation ADD (a same-value write), source1 C2 then C1, off (15:31:44-15:31:49).

### Search (search on, 15:32:05 to 15:33:01)

- The mode setter was set and read back for all five modes (`PULSE` reads `PULSe`, 15:32:05). In each mode every field was set to a new value, read back, the found value written back and
  read back (15:32:25-15:32:46): EDGE source, slope, level; SLOPe source, hlevel, llevel, limit (GREATerthan), tupper (1E-6), tlower (5E-7); PULSe, INTerval and RUNT alike with their own fields.
  All time fields were set under the found limit LESSthan and applied there, and the 2E-9 floor was restored exactly.
- Four fields READ BACK THE OPPOSITE of the value written: slope in SLOPe and INTerval, polarity in PULSe and RUNT (RISing reads FALLing, POSitive reads NEGative, and the reverse;
  repeated with the found value at 15:32:59-15:33:01, so not a toggle and not a lag). The EDGE slope is not inverted (FALLing reads FALLing). Whether the unit applies the opposite or reports it
  is not known (no screen check). The tool maps the read-back for exactly those four fields, keeps the raw value in `raw_readback` and says so in `notes`.
- `:SEARch:COUNt?` in modes other than EDGE was not read.

### Mask test and history (15:35:36 to 15:37:35)

- `:MTESt ON` from OFF over the remote (15:35:36) and OFF (15:35:54) read back. With the mask test ON: type ANY_IN and ALL_IN, source C2 and C1, idisplay, `FUNCtion:BUZZer` and
  `FUNCtion:SOF` ON and OFF each read back (15:35:47-15:35:53). `FUNCtion:COF ON` answered `-200` and read back OFF; `FUNCtion:FTH ON` was accepted and read back OFF (15:35:49). With the mask
  test OFF these display options had been accepted and ignored.
- `:MTESt:MASK:CREate 0.50,0.50` (source C2, mask test ON) was accepted without error at 15:35:52; no query shows the mask, and `:MTESt:COUNt?` did not change until `:MTESt:OPERate ON`
  (38 to 50 within about 0.3 s, then kept after OFF). A mask made from C2 remained on the unit.
- History ON stopped the acquisition (status `Stop`, 15:37:12) and OFF resumed it (`Trig'd`, 15:37:25). `HISTory:INTERval` 2E-6 then 1E-6 read back (15:37:33). `HISTory:PLAY` FORWards, BACKWards
  and PAUSe were set (15:37:23-15:37:35): playback runs through the 48 frames within about 0.3 s, so the first FORWards read back PAUSe at the last frame (15:37:23.657) and a later one read FORWards with
  the frame already at 48. The header is `HISTory:INTERval` (`HIST:` and `HISTory:INT?` are undefined).
- The unit accepts only the full `HISTory` header for the whole history subsystem (`:HISTory?`, `:HISTory:FRAMe?`, `:HISTory:TIME?`, `:HISTory:INTERval`, `:HISTory:PLAY`); the short form `HIST` is an undefined header (`-113`, no reply), observed 2026-12-09 (15:17 to 15:37 in the probe runs, and 17:38 through the MCP server, where the driver's own `:HIST?` check failed `sds_history` play), so the driver and the fake scope use and accept only `HISTory`.

### Decode (decode ON, bus 1 ON, 15:37:52 to 15:40:41)

- Protocol selection on bus 1 read back equal for SPI, UART, CAN, LIN, FLEXray, CANFd, IIS, M1553, SENT and A429; `MANchester` reads back `MANChester`; `USB20` was accepted without error
  and read back A429 (15:37:56, not applied). 80 fields over the eleven protocols were each set to a new value, read back, and the found value written back (15:38:40-15:40:19).
- CAN, FlexRay and CAN FD baud values need the unit token (`100kbps`, `10Mbps`): a bare number answered `-224` (15:39:43); UART, LIN and Manchester accept bare numbers (read back `19200bps`, `250000`).
  CAN FD nominal baud: only the found value `100kbps` and `500kbps` were written that day; `500kbps` answered `-224` (15:40:39). On 2026-12-10 the nominal values `1Mbps`, `250kbps`, `50kbps`, `25kbps`, `10kbps` applied too (`500kbps` answered `-224` again): the "only `100kbps`" reading was wrong, see "The 2026-12-10 CAN FD and FlexRay results".
- The unit quantises thresholds: 0.41 reads back 4.17E-01 (25/60), so the four found values of 4.10E-01 (CAN, FlexRay, CAN FD, M1553) could not be restored.
- `:DECode:LIST D2` then OFF read back (15:40:40). Bus 2: ON, protocol SPI, protocol IIC, OFF each read back (15:40:40-15:40:41), with decode ON and bus 1 ON.
- Decode results for protocols other than UART, and for bus 2, were not read in this run (the other protocols on 2026-12-09 16:18-16:38, bus 2 on 2026-12-10 13:00-13:03: see "The 2026-12-10 bus 2 results and search limit pairs").

### Acquisition, display, measurement setup, DVM and counter (15:10 to 15:17)

- Acquisition (two channels on, 200 us/div): memory depth 100K, 1M, 10K and 10M each set and read back (the unit answers lower-case `100k`, `10k`; the sample rate followed, 15:14:02); sequence count 4, 3, 2
  and sequence ON and OFF (15:14:12-15:14:13); mode XY (the timebase unchanged) and ROLL (status `Roll`, 15:14:18); interpolation OFF and ON (15:14:32); type PEAK (15:14:33).
  Entering ROLL changed the timebase from 2.00E-04 to 5.00E-02 and going back to YT did NOT restore it (restored with `:TIMebase:SCALe`, 15:14:19-15:14:23). `:ACQuire:RESolution` 8Bits and
  10Bits and `:ACQuire:SRATe` 5E8 were accepted without error and read back unchanged (`16Bits`, 1.00E+09; 15:14:33-15:14:38): not applied. The unit reports `16Bits`, a value the driver's
  enum lacked; the reader now accepts it.
- Display: persistence `1S`, `5S`, `30S`, `INFinite` and OFF set and read back; `1`, `5`, `AUTO` and `1.0` answered `-224` (15:14:46-15:14:47). Graticule 20 and 40, intensity 60 and 50, backlight 80 and 100
  (15:14:48-15:14:49). `:DISPlay:CLEar` and `:ACQuire:CSWeep` were accepted without error and have no read-back (15:14:50).
- Measurement setup (measurement OFF unless stated): strategy MANual, base MIN and HISTogram, top MAX and HISTogram (15:15:12); `:MEASure:ADVanced:STYLe` M2 and M1 and `:MEASure:MODE` ADVanced and SIMPle
  (15:15:15-15:15:16); gate ON, gate A -2E-4 and -4E-4, gate OFF with measurement ON (15:15:50). The threshold triples `:THReshold:PERCent 80,50,20` and `:ABSolute 2.0,1.0,0.5` each logged `-108`
  (Parameter not allowed) and were applied (read back `8.00E+01,5.00E+01,2.00E+01` and `2.00E+00,1.00E+00,5.00E-01`; 15:15:14-15:15:15). `:PERCent?` and `:ABSolute?` both answer the one stored triple of the
  active type, so the absolute triple that had been stored before the probe is unknown.
- DVM (15:15:57-15:16:01): modes DCRMs, ACRMs, PKPK, AMPLitude and DCavg set and read back; alarm, auto range and hold ON and OFF; source C2, C3 and C1. Counter (15:16:09-15:16:20): modes PERiod, TOTalizer
  and FREQuency; source C2 and C3; level 1.0 and 0; statistics ON and OFF; totalizer slope, gate, gate type, gate slope and gate level (each both values); the bare `:COUNter:TOTalizer:RESet` (no argument; the only spelling ever sent) took the reading from
  4.44E+03 to 0.00E+00 (15:16:18.953); `:COUNter:STATistics:RESet` was accepted without a read-back. A DVM or counter value read within 0.3 s of a mode or source change answered the old or a stale number;
  settled values appeared after about 2 s.
- Reference waveforms: `:REF1:...` and `:REF2:...` are undefined (`-113`); the headers are `REFA` to `REFD` (15:42:56), which is what the driver sends. The reference setters were not probed.

### States the setters were observed in (round 39: nothing is sent outside them)

Each setter is sent only in the state it was observed in, read by the driver immediately before (after the call's own switches where the call makes them), and refused with nothing sent otherwise:

- Decode protocol selection, number format and every protocol setting: decode ON and that bus ON (all 50 bus-1 protocol sets, both bus-2 protocol sets and all 266 field sets were made so; the unit ignores decode settings while decode is off). Bus 2 was first observed with bus 1 ON (2026-12-09) and then with bus 1 OFF (2026-12-10): bus 1 is not gated.
- Search mode and mode settings: search ON (15:32:05-15:33:02). Time fields: under limit LESSthan on 2026-12-09, and under GREATerthan, INNer and OUTer on 2026-12-10 (lower limit after the upper one under INNer and OUTer). For the four fields read back inverted the read-back is interpreted through the inversion: the requested value in force is applied, an unchanged read-back showing the other value is NOT applied.
- Counter totalizer fields and the reset: counter ON, mode TOTalizer (15:16:10-15:16:18). The reset was the bare `:COUNter:TOTalizer:RESet` (15:16:18.953); a form with an argument was never sent.
- Measurement top/base strategy: strategy MANual (15:15:12). Measurement mode, strategy, base/top, threshold triples and advanced style: measurement OFF (15:15:05-15:15:16).
- Filter frequencies: `HFRequency` under BPASs (15:31:42-43), `LFRequency` under LPASs (15:31:16-17); `HFRequency?` answers under BPASs and BREJect only, `LFRequency?` under all four types.
- Math functions 2-4: the function ON; `source1`, `source2` and `position` under ADD (15:31:44-49 and 2026-12-10); the 22 operations written with the function ON (2026-12-10). What was READ on F2-F4: `source1`, `source2`, `scale` and `position` under ADD only (`label`, `label text` and `invert` never; the tool reads the generic fields on F2-F4 under every operation by extension from F1, where they answered under all 22),
  the fifteen FFT fields under FFT (without `HSCale` and `LOAD`, which were read on F1 only) and the filter fields under FILTer; the operation-specific fields of the other operations were read on F1 only, so the tool
  does not query them on F2-F4 (it lists them in `not_read` with a note). Advanced items: `SOURce2?` was sent on the unit for items 1, 2 and 12 only; the 2026-12-10 run read enable, type and source1 of all twelve.
- Pattern and delay per-channel levels: channel C1 only (15:13:35, 15:44:24).
- Decode result reads (2026-12-09 16:18-16:38): bus 1, decode ON, bus ON, the protocol selected, every source channel on, the acquisition stopped, and the number format seen for that protocol (UART ASCii; IIC, SPI, LIN, CAN, I2S, Manchester, SENT HEX). CAN: the signal type read just before (CANH or CANL). Bus 2 (2026-12-10 13:00-13:03): the same state with bus 2, for UART in HEX with parity NONE (read just before), IIC, SPI and CAN in HEX only.
- CAN signal type setter: decode ON, that bus ON, CAN selected (bus 1 at 16:27-16:38 on 2026-12-09, bus 2 on 2026-12-10). SPI data trigger: the SPI type selected and DLENgth 8 (judged before any write, and type and DLENgth read again just before the data); any list of eight 0/1/X values (list index 0 = first bit on the wire; sections "SPI data trigger" below).
- Mask creation: margins 0.50,0.50 only. The command has no read-back (no query shows the mask; the counts moved only after operate ON), so no numeric range can be extended from it.

### Not reached by any of the five runs

Reference scale, position and label setters; advanced-measurement `source2` and other item types; the search count in modes other than EDGE; decode results for MIL-STD-1553, and for bus 2 other than UART HEX, IIC, SPI and CAN HEX (the other protocols were read on bus 1 on 2026-12-09 16:18-16:38, see "The 2026-12-09 serial decode runs"; bus 2 on 2026-12-10, see "The 2026-12-10 bus 2 results and search limit pairs"; FlexRay and CAN FD on bus 1 on 2026-12-10, see "The 2026-12-10 CAN FD and FlexRay results"); `FFT:LOAD`
(skipped; read only on F1); `FFT:RESET` (reached once on 2026-12-10: accepted, nothing observable); the operation-specific math fields on F2-F4 (they were set on F1 only: `eres_bits`, `average_num`, `integrate_gate`, `integrate_offset`, `interpolate_coef`, `maxhold_sweeps`, `minhold_sweeps`; `diff_dx` was tried on F1 and not applied); display `hidemenu`; memory depths above
10M; `:TRIGger:PATTern:INPut` and `:TRIGger:DELay:SOURce` (denied, never sent).


## The 2026-12-09 serial decode runs (two runs, 16:18 to 16:38, one unit)

Real frames from an ESP32 (MicroPython) on the four probes, a few hundred probe items per run; each result was read with the acquisition stopped
(`:TRIG:STOP`, the query, `:TRIG:RUN`), decode ON, bus 1 ON, the protocol selected, the frame start as an EDGE trigger. Nothing hung. This section is what
`decode_results.py`, the `query.decode_result` rows, `decode.can` `signal` and `trigger.spi` `data` rest on.

### Result replies (verbatim, the line feeds inside the reply written as `\n`)

| Protocol (format) | Reply | Notes |
|---|---|---|
| UART (ASCii), 19200 8E1, "Ab#7" | `uart,rx,rx_err;\nA,;\nb,;\n#,;\n7,;\nuart,tx,tx_err;\nA,;\nb,;\n#,;\n7,;` | Both blocks repeat the data with rx and tx on the same channel. With parity ODD against the even signal each record read `A,Parity Err;` (rx and tx). Earlier, 9600 8N1 "SDS2": same shape |
| IIC (HEX), 10 kbit/s, 0xA0 (write) 0x12 0x34 | `i2c,address,data;\n0xA0(W) A,0x12 A 0x34 A ;` | At 1 ms/div. Format DECimal and ASCii were read only on the cut frame (below): `160(W) A`, `0xA0(W) A` |
| SPI (HEX), MOSI 0xA5 0x3C, MISO 0x5A 0xC3 | `spi,miso;\n0x5A;\n0xC3;\nspi,mosi;\n0xA5;\n0x3C;` | MISO block first. Read twice, same text |
| LIN (HEX), PID 0x50, data 0x11 0x22, checksum 0xCC | `lin,sync,id,parity,data,checksum;\n0x55,0x10,1,0x11 0x22,0xCC` | No closing `;`. The `parity` column read `1` (the PID's parity bit P0 is 1; what the column means was not established, no error frame was made) |
| CAN (HEX), id 0x123, DLC 2, A5 5A, CRC 0x495C | `can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;\n1,0x7F` | Nine fields in a row, five in the header. The trailing `1,0x7F` (no `;`) came after the complete record both at 1 ms/div (frames every 50 ms, a 10 ms screen) and at 500 us/div: what it is was not established (it is not shown to be the next frame or a cut frame) |
| I2S (HEX), words 0xA5C3 (WS low) and 0x3C5A (WS high) | `i2s,type,data;\nRight CH,0x3C5A;\nLeft CH,0xA5C3;\n...` (12 lines in all, same alternation) | With LCH LOW the WS-low word is labelled `Left CH`; the capture began at a WS rising edge, so the first line is the WS-high word |
| Manchester (HEX), words 0xB4 0x69, BITorder MSB | `manchester,header,data,trailer,error;\nB4,69,` | BITorder LSB gave `2D,96,` (bit-reversed). A frame with a leading `1` bit before 0xA5 0x3C gave `4B,79,` (LSB) and `D2,9E,` (MSB): the leading bit is counted as data. Trailing comma, no `;`, the header/data/trailer/error columns are not separated (header and trailer sizes at their found values 0). `STARt 2` gave `err,err,` |
| SENT (HEX), status 0x2, data 1 2 3 4 5 A, CRC 7 | `sent,sync,state,id,data,crc,pause;\n0000,0010,,1 2 3 4 5 A,7` | LENGth 8. With LENGth 6: `0000,0010,,1 2 3 4,5` (the fifth nibble taken as the CRC): LENGth counts all nibbles after the calibration pulse. Five fields, no `pause` value, no `;`. `sync` read `0000` (not understood) |

The CAN decode reads the signal type `:DECode:BUS1:CAN:SIGNal` (header `SIGNal`, not `SIGType`): `CANH` was the found value and decoded a frame whose dominant level is
HIGH on the wire; the same frame with the dominant level LOW decoded as garbage of the same shape (`can,id,length,data,crc,ack;\n0x000,0,,0,0x00,,0x76E7,1,no;\n0`), and
decoded correctly with `SIGNal CANL`. `CANH` and `CANL` were accepted and read back; `RX`, `TX`, `DIFFerential`, `DIFF`, `TXRX` and `CAN_L` answered -224 (unit alive);
`SIGType`, `STYPe`, `TYPE`, `POLarity`, `LEVel`, `DOMinant` under `DEC:BUS1:CAN:` and `TRIG:CAN:SIGType`, `STYPe`, `SIGNal` were undefined headers (-113). The CAN
trigger fired on both polarities and has no such setting. `ack` `no` was seen only on garbage replies: with the wrong signal type (`0x000,0,,0,0x00,,0x76E7,1,no;`) and once, at 16:32:18, with `CANL` set on the dominant-low wire (the same setting decoded the frame correctly at 16:32:27), the cause not established: `can,id,length,data,crc,ack;\n0x15555555,,1,0,0x0A,0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA 0xAA,0x5555,0,no;\n0`. The driver returns such replies raw.

### Truncation

At 500 us/div the IIC frame came back as `i2c,address,data;\n0xA0(W) A` (the address only: no comma, no data, no `;`); at 1 ms/div the whole frame came back. Rule seen: the whole
frame must be inside the acquired screen. The report that came with the observation said the frame started at the trigger point (centre) with 3.5 ms to the right edge and the
frame took 3.3 ms; those two numbers do not by themselves explain the cut (the frame length was computed, not measured), so the cause of the cut is stated here as "the frame
ran past the edge, as judged by the observer", not as an arithmetic fact. How a cut shows in a reply is known for ONE case: IIC (no closing `;`). For CAN, UART, SPI and I2S no cut reply was seen (the CAN `1,0x7F` is not shown to be one), and complete LIN, Manchester and SENT replies already end without `;`: a cut result cannot be
detected from the reply for them, and the tool says so.

### SPI data trigger

`:TRIGger:SPI:DATA` takes a list of one value per bit, DLENgth values, comma separated, wire order (MSB first for 0xA5): `1,0,1,0,0,1,0,1` was accepted and fired on MOSI 0xA5
(TTYPe MOSI; not with TTYPe MISO); `1,1,1,1,1,1,1,1` did not fire; `X,X,X,X,X,X,X,X` was accepted. With the type SPI selected and DLENgth 8 `1`, `0,1`, `1,1`, `1,X` and
`X` answered -200 (the lone `X` was sent once, DLENgth not recorded) and `10100101`, `165`, `0xA5`, `A5`, `7,1`, `8,1`, `2,0` answered -224. `DATA?` gets no reply and no error, so the value cannot be read back. On 2026-12-09 three lists were accepted
(`1,0,1,0,0,1,0,1`, `1,1,1,1,1,1,1,1`, `X,X,X,X,X,X,X,X`; no other length was accepted). On 2026-12-10 a live sweep sent 22 pattern sets (twelve fixed patterns, six fully specified and six with X
among them, and ten random ones from seed 1210, five fully specified and five with X) with the type SPI, TTYPe MOSI, DLENgth 8, NCS, latch RISing, MSB first, thresholds 1.65 V: 91 bytes were sent
on the bus and each pattern fired on its match byte only (every byte that differed in one specified bit, in every specified bit, or was the bit-reversed match did not fire); the error queue was empty after
every set and the unit answered `*IDN?` each time. List index 0 is the first bit on the wire (the generator sent MSB first): `1,1,1,1,0,0,0,0` fired on 0xF0 and not on 0x0F, `0,0,0,0,1,1,1,1` on 0x0F and not on 0xF0, `1,X,X,X,X,X,X,X` on 0xA4 and not on 0x7B.
Lower-case `1,x,0,x,0,x,0,x` was accepted too (its first run read `Arm` rather than `Trig'd` on the match byte about 4 s after the set, a retry without re-sending fired; the cause of the first `Arm` is not established);
the driver sends upper-case X always. The driver therefore sends any list of eight 0/1/X values; there is still no read-back and no other length was accepted. The driver's earlier single-value enum (`0|1|X`) was wrong. Serial trigger results of the same runs (fires on the matching value or condition and does
not fire on another): IIC (START; 7-bit address 80 write vs 81), SPI (see above), UART (data 98 vs 99), LIN (break; ID 16 vs 17), CAN (ID 291 vs 292), I2S (a value, see below).

### Open observations (not explained, not resolved)

- **I2S trigger value offset by one bit.** The I2S trigger did not fire on the decode's words (0xA5C3 = 42435, 0x3C5A = 15450) with CHANnel LEFT or RIGHT and COMPare EQUal.
  It fired with CHANnel RIGHT on 19334 (0x4B86, the WS-low word 0xA5C3 shifted left by one bit with the next bit 0) and not on 19335; a GREaterthan bisection put the word between 19000
  and 19500. With CHANnel LEFT 19334 and 30900 (0x78B4, the 0x3C5A word shifted the same way) did not fire; AVARiant LJ with the unshifted words did not fire either. So the
  trigger reads the word one clock later than the decode does (as if the one-bit delay were counted twice) and its Right/Left labelling is swapped relative to the decode's. RJ and the DLENgth, LCH and
  LATChedge variants were not tried. The cause is open; the mechanism (fires on a matching value, not on another) works. The tool does not correct the value.
- **SENT trigger did not fire** on a signal that decodes (LENGth 8, CRC correct): status `Ready` after 4 s and 6 s with source C1, threshold 1.65 and 1.2, and with source C2 (no signal).
  The SENT trigger has only `SOURce` and `THReshold` (`TRIG:SENT:CLOCk`, `TOLerance`, `FORMat`, `LENGth` and `CONDition` are undefined headers). Possible causes (untested): the trigger takes its
  tick time from somewhere that was not set, or needs the pause pulse or another frame length. Open: that the SENT trigger ever fires stays unverified
  (only its `SOURce` and `THReshold` setters are verified), and no condition for it can be set over SCPI.
- **MIL-STD-1553 was not tried** (no frame could be generated with confidence: a 1 Mbit/s Manchester word at +-1 V); its result stays refused (`query.decode_result.other_protocol`). CAN FD and FlexRay were tried the next day (2026-12-10, see "The 2026-12-10 CAN FD and FlexRay results"). There is no Manchester trigger type in the driver (not tried).
- **Not explained in the CAN row**: fields 2, 3, 4 and 8 of a record (read `0`, empty, `0` and `1`); the observer's guesses (remote-frame bit, extended-id bit, a CRC-ok flag) are not evidence and are not used.
- **Not explained elsewhere**: the LIN `parity` column (above), the SENT `sync` field `0000`, the Manchester STARt and IBITs settings (`STARt 0` is not applied and reads 1; `STARt 2` gave `err,err,`; DSIZe 2 changed nothing).
  A bad SENT CRC, a bad LIN checksum or parity, a NACK or a read transaction on IIC, and IIC with other number formats were never decoded.
- The status after a change that stops a trigger from firing stays `Trig'd` for up to about a second; the verdicts above were read 4 s or more after the change.

## The 2026-12-10 probe sweeps (one unit, four runs, nothing hung)

Four live runs on 2026-12-10 recorded settings that had been verified only by writing back the found value, the second decode bus, the math fields of functions 1 to 4, the search modes and the advanced measurement items.
Each setting was sent as one command, followed by an error-queue read and a liveness query; every set below answered with an empty error queue and the unit alive unless stated. The SPI data trigger is
described in "SPI data trigger" above. The driver sends nothing outside the state a row was observed in.

### Trigger setters with a new value (part 1; each type selected, one new value, the found value written back)

- State: the unit answers `-200` to a type's settings and changes nothing unless that type is the selected type (as on 2026-12-09); the tool selects the type first and says so. The sources were set to C3 (found C1) and written back; other channels that are on are allowed by extension (never sent).
- Verified with a new value: video `lcnt`, `level`, `line`, `source`; window `hldevent`, `hldtime`, `hlevel`, `llevel`, `source`; interval `hldevent`, `hldtime`, `level`, `source`, `tupper`, `tlower`; dropout `hldevent`, `hldtime`, `level`, `source`, `time`;
  runt `hldevent`, `hldtime`, `hlevel`, `llevel`, `source`, `tupper`; qualified `elevel`, `esource`, `qlevel`, `qsource`, `tupper`, `type`; nedge `source`, `idle`, `edge`, `level`, `hldtime`, `hldevent`; setup/hold `csource`, `cthreshold`, `dthreshold`, `tupper`;
  IIC `address`, `dat2`, `data`, `dlength`, `sclsource`, `sclthreshold`, `sdathreshold`; SPI `clkthreshold`, `csthreshold`, `cstype` (CS, found NCS), `dlength` (16, found 8), `misothreshold`, `mosithreshold`, `ncsthreshold`; UART `baud` (`9600`, read back `9600bps`; found `19200bps`), `data`, `dlength`,
  `rxsource`, `rxthreshold`, `stop` (2, found 1), `txthreshold` (5.0 only, see below); LIN all eight; CAN `baud` (`100kbps`, found `50kbps`), `dat2`, `data`, `id`, `source`, `threshold`. The SPI `clksource` was not in the run and keeps its same-value status.
- Hold-off fields: `hldevent` and `hldtime` were set after the hold-off mode had been set to EVENts (for the count) or TIME (for the time) from the found OFF, and the mode was put back. Nothing was sent in another hold-off mode, so the tool sends them only with the mode read as EVENts or TIME just before (`trigger.holdoff.other_mode`).
- Time limits: interval `tupper` and `tlower` were applied under limit INNer, runt and setup/hold `tupper` under LESSthan. The lower limit of runt, qualified and setup/hold under LESSthan was accepted without error and read back unchanged (`TLOWer 1.000E-07` sent, `2.00E-09` read back, the upper limit having been set to 2e-3 first); under GREATerthan it applied on 2026-12-09 (runt 1E-6 at 15:24:38 with levels 5.0/1.0, qualified 15:43:49, setup/hold 15:45:14).
  The tool reads the limit mode right before and refuses a time field under any other limit than the one it was observed applied under (`trigger.time_limit.other_limit`).
- Qualified sources: the edge source set equal to the qualifier source is accepted without error and ignored (`ESource C1` with `QSource C1` read back C3, as on 2026-12-09), while the qualifier source set equal to the edge source applied (`QSource C3` over `ESource C3` read back C3, and the hand restore `QSource C1` over `ESource C1` read back C1: two observations). The tool refuses the first before sending and allows the second. Setup/hold keeps both directions refused.
- UART `TXTHreshold`: 5.0 applied (read back 5.00E+00, found 5.60E+00); 5.9 was accepted without error and read back 5.60E+00 (unchanged, the rx threshold stayed 1.65). The cause is not established; a value that reads back unchanged is reported as not applied.
- Threshold storage: thresholds were stored in steps of about 1/60 V on the decode bus (0.41 V read back 0.417, 0.71 read 0.717, 0.11 read 0.117; found 0.410 could not be written back, every restore read 0.417); the trigger thresholds that were set (1.95, 0.3, 0.5 V) are whole steps. The driver compares a DECODE threshold read-back with a tolerance of HALF a step (0.0083 V, plus a fixed 0.0005 V) only while every channel that is on reads 1 V/div, reports both values and does not name a cause; trigger thresholds compare exactly.
- `QUALified` write order: after `ESource C3` the restore `ESource C1` was ignored (qualifier source C1); restored by writing `QSource C2`, `ESource C1`, `QSource C1`.

### Decode bus 2 (part 2; decode ON, bus 2 ON, bus 1 OFF)

- State: found `:DECode?` OFF, bus 2 `IIC`/`BINary`, bus 1 `CAN`/`HEX` OFF. `:DECode ON` then `:DECode:BUS2 ON` (each read back); bus 1 stayed OFF and its CAN settings read the same before and after. Each protocol was selected on bus 2 and read back
  equal (IIC, SPI, UART, CAN, LIN, FLEXray, CANFd, IIS, M1553, SENT, MANchester which reads back `MANChester`, A429), and the bus was put back to IIC, off, decode off.
- Fields set to a new value and read back, with the found value written back (headers as sent, long form): IIC `RWBit`, `SCLSource`, `SCLThreshold`, `SDASource`, `SDAThreshold`; SPI all fourteen; UART `BAUD`, `BITorder`, `DLENgth`, `IDLE`, `PARity`, `RXSource`, `RXTHreshold`, `STOP`, `TXSource`, `TXTHreshold`;
  CAN `BAUD`, `SIGNal` (CANL, found CANH), `SOURce`, `THReshold`; LIN, FlexRay `BAUD`, `SOURce`, `THReshold`; CAN FD `BAUDData`, `SOURce`, `THReshold` (the nominal baud was not tried); I2S all thirteen; M1553 `LTHReshold`, `SOURce`, `UTHReshold`; SENT all nine; Manchester all fourteen; the number format `HEX` (found `BINary`).
  Sources were set to C3 (found C1). The sweep chooser sent the found UART baud `9600` first and saw no change; retried by hand, `19200` read back `19200bps` and `9600` read back `9600bps`. LIN baud was sent in the unit's own form (`19200bps`, found `9600bps`), the earlier bus 1 runs sent bare numbers.
- Stored thresholds: found 0.410 V on CAN, FlexRay, CAN FD and M1553 (both thresholds); after the run all of them read 0.417 V (steps of about 1/60 V: 0.71 read back 0.717, 0.11 read 0.117); the found value could not be written back exactly. The cause is not established.
- Not applied: nothing of the settings; the one `NOT APPLIED` of the run was the by-hand UART baud above. Not tried: the CAN FD `BAUDNominal` on bus 2 (only the found value had been seen accepted on bus 1; later runs applied more values there), `USB20` on bus 2 and the bus 2 decode RESULT.
- Gate used by the driver: decode ON and that bus ON (bus 2 does not need bus 1; the 2026-12-09 observations had bus 1 ON, these have it OFF). The multi-valued enums are limited on bus 2 to the values set there: number format BINary and HEX, UART parity NONE and ODD.

### Math (part 3; each function ON with the named operation, one new value, found value written back)

- Start: F1 to F4 off, operation ADD, source1 and source2 C1, scale 1.00E+05, position 0, label off. Headers as sent (long form): `FUNCtion<n>:...`.
- F1 under ADD: `INVert ON`, `POSition 1.0`, `SOURce2 C2`, `LABel ON` applied; `SCALe 2.000E+05` was accepted without error and read back unchanged (1.00E+05) on F1, F2, F3 and F4, while the variation `SCALe 5.000E+04` applied on F1 (read back 5.00E+04, restored). Not established why 2E5 is ignored.
- F1 operation-specific, each under its own operation: `INTegrate:GATE ON`, `INTegrate:OFFSet 0.1`, `ERES:BITS 1.0` (found 0.5), `INTErpolate:COEF 5` (found 2), `MAXHold:SWeeps 1`, `MINHold:SWeeps 1` (found 0), `AVERage:NUM 16` (found 4; read back 16).
  `AVERage:NUM 8` answered `-224` (Illegal parameter value) and read back 4: 4 and 16 are accepted, 8 is not. `DIFF:DX 5` and the variation `2` (found 4) were accepted without error and read back 4: not applied.
- Label text: `LABel:TEXT FA` (unquoted) answered `-200` and the label stayed `"F1"`. The read-back carries quotes; the sweep's generic restore wrote the found text back WITH its quotes (`FUNCtion1:LABel:TEXT "F1"`) once, by accident: accepted, error queue empty, read back `"F1"`. That is one quoted string
  that the unit took; it does NOT lift the rule that `quote()` refuses quotes (whether the firmware honours quotes is unknown) and that nothing sends quoted text. Label text stays unverified.
- `FUNCtion1:FFT:RESET` (no argument, F1 ON, FFT) was accepted with an empty error queue and none of the 13 FFT fields read back changed (they may already have been the defaults): unverified, no read-back. `FFT:LOAD` (the 50 ohm reference load of the dBm unit) and `FFT:SEARch:MON` were not sent.
- F2, F3 and F4: all 22 `OPERation` values were each sent with the function ON and read back equal, then ADD written back and the function switched off. Under ADD: `SOURce1 C2`, `SOURce2 C2`, `POSition 1.0` applied. Under FFT the 15 FFT fields (span, hcenter, mode, points, rlevel, scale, search, search excursion, porder, table, table delta,
  table frequency, threshold, unit, window) and under FILTer `TYPe HPASs`, `LFRequency 1E7` and `HFRequency 5E7` (with the type set to BPASs first) applied on each of the three. `FFT:AUToset` was not sent on F2-F4 (nor the operation-specific fields).
- Invert read under every operation as before (answers only under ADD, SUBTract, MULTiply and DIVision). The driver sends the generic fields (invert, position, scale, source2, label) only with the operation read as ADD just before, and reads the fields of the operation in force (they were read under each operation).

### Search modes and `SEARch:COPY` (part 4; search ON, mode selected, found value written back)

- SLOPe, PULSe, INTerval and RUNT: `SOURce C2` (found C1), `LEVel` or `HLEVel`/`LLEVel` (0.3; RUNT llevel -0.3) and `LIMit GREATerthan` (found LESSthan) applied in each mode. `SLOPe` (SLOPe, INTerval) and `POLarity` (PULSe, RUNT) READ BACK INVERTED in all four modes again (the found value written
  read back its opposite and the opposite read back the found value).
- Time fields (found 2.00E-09): under GREATerthan `TLOWer 1E-7` and `TUPPer 3E-3` applied; under INNer and OUTer `TUPPer 3E-3` applied and `TLOWer 1E-7` applied after `TUPPer 2E-3` had been set (the lower limit alone under INNer or OUTer was not tried); the limit was set first as the state of those rows (its own
  read-back is not listed in the run's table). Under INNer and OUTer the unit read tupper 3.00E-09 where it read 2.00E-09 under LESSthan and GREATerthan (observed; no cause was established).
- Raising the lower level above the upper level drags the upper level along: SLOPe with both levels 0, `LLEVel 3.0E-01`, then writing `LLEVel 0` back left `HLEVel` at 3.00E-01 until it was written back by hand. With `LLEVel -3.0E-01` in RUNT nothing moved.
- `SEARch:COPY FROMtrigger` (search ON, mode EDGE, trigger EDGE C1 1.65 V): accepted, error queue empty, the search EDGE level went from 0.00E+00 to 1.65E+00 (the trigger level); search source C1 and slope RISing unchanged (the trigger slope was not read in the run). Restored with `SEARch:EDGE:LEVel 0`. The command has no query form. It was run twice by accident (the same script, same result). `TOTRigger` and `CANCel` were not sent.
- With search ON and the acquisition running, `SEARch:COUNt?` read 0 in SLOPe, PULSe, INTerval and RUNT, and `SEARch:EVENt?` read 1 in SLOPe (errors empty): not added to the verified reads (the running state stays refused).

### Advanced measurement items 1, 2 and 5 to 12 (part 4; measurement ON, mode ADVanced, statistics OFF)

- Item 1 (found ON, PKPK, C1) and item 2 (found ON, OVSP, C1): `TYPE FREQ`, `SOURce1 C2` and the item OFF were each read back, then PKPK/OVSP, C1 and ON written back. Items 5 to 12 (found OFF, type ALL, source1 `***`): `TYPE FREQ`, `SOURce1 C2` and ON were each read back, then type ALL and OFF written back.
- The found source `***` cannot be written back: `SOURce1 ***` answered `-101` (Invalid character) twice per item, and the items read source1 C2 afterwards (they are OFF). Header spelling of the run: `MEASure:ADVanced:P<n>:TYPE`, `:SOURce1`, `MEASure:ADVanced:P<n> ON|OFF`.
- The type values written back as restores (PKPK on item 1, OVSP on item 2, ALL on items 5 to 12) read back equal; the driver does not add OVSP or ALL to the types it sends (it keeps the fifteen of items 3 and 4).

### Per-source trigger levels, the interval `tupper` clamp and the advanced `reach` sequence (live checks 2026-12-10, one unit)

- **Levels belong to the selected source** (interval, runt and dropout triggers; live check and re-run, 11:44 to 11:48): after a source change the new source read its own stored levels (C3: level 0 / hlevel 0 / llevel -0.05 while C1 kept 0.3 / 0.6 / -0.4), and a level written
  BEFORE the source change in the same call stayed on the old source. Not observed on the other trigger types, the search modes, the counter, math or setup/hold, which keep the order of their spec. The driver writes and reads back the source first for these three types.
- **Limits are not per source** (interval tlower identical after C3 to C1 in the live check); whether the hold-off mode and count or time are per source was never read, so the driver writes the source before the limit and hold-off writes of a call.
- **The interval `tupper` is reported clamped under INNer** (11:26:26): `TUPPer 5E-5` with the stored tlower 1E-4 read back 1.01E-4. On 2026-12-09 15:23:27, INNer, tlower 2E-3 stored, `TUPPer 1.1E-3` then `TLOWer 9E-4` read back tupper 1.10E-03: the unit appears to keep the raw
  value and only REPORT it clamped (inferred, not established). Both write orders applied on record: tlower first for the down move at 15:22:52 (`TLOW 2E-4`, `TUPP 4E-4`, stored 9E-4 and 1.1E-3), tupper first at 15:23:27. The search modes read tupper 3.00E-09 under INNer and OUTer for a stored 2.00E-09 (part 3, 2026-12-10).
  The driver judges a single limit against the stored partner (refused, nothing sent, when the upper limit would not stay above the lower one), and chooses the write order of a pair from the stored pair; for the search modes SLOPe, PULSe and RUNT a pair that needs tlower first is refused (never observed there); for search INTerval it is written lower then upper (2026-12-10 13:03, see "The 2026-12-10 bus 2 results and search limit pairs").
- **Advanced measurement `reach`** (one unit): `MEASure ON` (09:27:53.895) then `MEASure:MODE ADVanced` (09:27:54.203, read ADVanced), and back `MEASure:MODE SIMPle` (09:28:17.138) then `MEASure OFF` (09:28:17.446, read SIMPle after). Each second step was sent from exactly the state the first
  step leaves (ON with SIMPle): the same pair at 2026-12-09 13:37:32 and 13:37:41, 13:57:01 and 13:57:03; `MEASure ON` alone from SIMPle and `MEASure OFF` at 15:15:50 and 15:15:51; `MEASure:MODE ADVanced` and `SIMPle` with measurement OFF at 15:15:16. The 2026-12-10 lines use the long forms, the 2026-12-09 lines the short ones (`MEAS ON`, `MEAS:MODE`); the strongest leave evidence is 2026-12-09 12:53:51.869 (`MEAS:MODE SIMPle` with `MEAS?` ON and `MODE?` ADVanced read at 12:53:29) and 12:53:52.185 (`MEAS OFF` after `MODE?` SIMPle at 12:53:51.878); measurement was read OFF at 15:15:05.511 before the 15:15:16.791 `MODE SIMPle`;
  the reads are `:MEAS?` and `:MEAS:MODE?`. `MEASure ON` with the mode ADVanced and measurement OFF was never sent.

## The 2026-12-10 bus 2 results and search limit pairs (one unit, 13:00-13:05 host time, nothing hung, error queue empty after every item)

Evidence file (outside the repo): the live-probe results of run 1210b. Bus 2 result reads went out as single `:DEC:BUS2:RES?` queries (`DEC:BUS2:RES?`, and the spelling the driver sends, `:DEC:BUS{n}:RES?`), each followed by the error queue, `*IDN?` and `:TRIG:STAT?`; the search writes went out as single commands with the unit's read-back after each.

### Decode results on bus 2

State for every read: decode ON, bus 2 ON (set through `sds_decode`), bus 1 OFF, that protocol selected on bus 2, generator running, trigger NORMal, 1 ms/div, the acquisition stopped (`sds_control stop`, status `Stop`) with the frame on screen; then bus 1 switched on with the same protocol and read with `sds_decode_result` on the same capture for comparison.

- **UART** (19200 baud 8N1, "Ab#7"; bus 2 settings read back baud 19200bps, parity NONE, format HEX; the variation of the run, because bus 2 refused ASCii and parity EVEN as unverified values): `uart,rx,rx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;\nuart,tx,tx_err;\n0x41,;\n0x62,;\n0x23,;\n0x37,;` (the layout of the ASCii reply with `0xNN` tokens). Bus 1, same capture, format ASCii: `A,;b,;#,;7,;` for rx and tx (the same four bytes). UART in HEX on bus 1 was refused by the tool and stays refused.
- **IIC** (0xA0 W, 0x12, 0x34): `i2c,address,data;\n0xA0(W) A,0x12 A 0x34 A ;`, identical to bus 1. **SPI** (MOSI A5 3C, MISO 5A C3): `spi,miso;\n0x5A;\n0xC3;\nspi,mosi;\n0xA5;\n0x3C;`, identical to bus 1. **CAN** (50 kbit/s, ID 0x123, DLC 2, A5 5A, dominant HIGH): `can,id,length,data,crc,ack;\n0x123,0,,0,0x02,0xA5 0x5A,0x495C,1,yes;\n1,0x7F`, identical to bus 1.
- Two observations, no cause claimed: (1) the UART read with the acquisition RUNNING (status `Trig'd`) gave the same text as the read after the stop (only UART was tried; the other protocols were read stopped only); (2) with bus 2 OFF (decode on, bus 1 on, stopped) the same UART text came back (a stale or retained result, not the empty table the unit gives with decode off; only UART was tried). The driver keeps both gates: the acquisition must read stopped, and bus 2 must read ON (the reply with the bus off is not a live read).
- What the driver does: `sds_decode_result(2)` is allowed for exactly UART in HEX (parity NONE, read right before), IIC, SPI and CAN in HEX, in the state above; every other protocol or number format on bus 2 is refused with the result not queried. The IIC, SPI and CAN parsers are the bus 1 ones; the UART HEX parser accepts the observed layout only (`<0xNN>,;` records, rx then tx, equal counts, no error text) and returns the tokens as the unit wrote them; anything else comes back raw with a note.
- Not read on bus 2: LIN, I2S, Manchester, SENT, FlexRay, CAN FD (both were read on bus 1 on the same day, see below), MIL-STD-1553; UART in ASCii, BINary or DECimal; UART with parity other than NONE; the other number formats of IIC, SPI and CAN; a reply cut by the screen edge.

### Search INTerval time limits: one pair per limit mode

Setup: search ON, mode INTerval (two calls: enabled, then mode). First read: limit INNer, tlower 9.00E-04, tupper 1.10E-03 (left by an earlier run). Headers `SEARch:INTerval:LIMit`, `:TLOWer`, `:TUPPer`; every write was followed by the error queue (`0,"No error"`) and a liveness query.

- The unit stores a separate (tlower, tupper) pair for EACH of the four limit modes (LESSthan, GREATerthan, INNer, OUTer). Writing `LIMit` swaps in that mode's pair and the other pairs stay: INNer 9.00E-04 / 1.10E-03 -> `LIMit OUTer` -> OUTer 2.00E-09 / 3.00E-09 -> `LIMit INNer` -> INNer 9.00E-04 / 1.10E-03 again; `LIMit LESSthan` read 2.00E-09 / 2.00E-09 (the found pair, never lost), `LIMit GREATerthan` 2.00E-09 / 2.00E-09 (LESSthan's 1.00E-05 / 5.00E-06 were not carried), and going back to LESSthan restored 1.00E-05 / 5.00E-06 exactly.
- INNer and OUTer behave alike, with the stored pair in order: tlower written first below the stored tupper applied (`TLOWer 1.00E-05` over 9.00E-04 / 1.10E-03, then `TUPPer 2.00E-05`: both applied; the same under OUTer; also steps 34-35 and 37-38, `TLOWer 2.00E-09` then `TUPPer 3.00E-09`, which also shows a tupper 1E-9 above the stored tlower applied under INNer and OUTer); an up move written upper then lower applied (`TUPPer 1.10E-03` then `TLOWer 9.00E-04`); a `TUPPer 2.00E-05` written below the stored tlower 9.00E-04 was accepted without error and STORED as 9.01E-04 (just above the lower limit: +1E-6 here; one value, the rule at other values is not established), and a following `TLOWer 1.00E-05` applied while the tupper stayed at 9.01E-04; a `TLOWer 1.00E-05` written above the stored tupper 3.00E-09 (OUTer) was accepted without error and NOT applied.
- LESSthan and GREATerthan: both limits independent, no ordering and no clamp (`TUPPer 5.00E-06` below tlower 1.00E-05 applied).
- Search slope reads inverted in INTerval mode (already known; unrelated).
- What the driver does (search INTerval only; the other search modes were not run this way and keep the old logic): with BOTH limits in the call under INNer or OUTer, the call's limit mode or search mode is written first, the pair stored for the mode then in force is read, and `tupper` goes first when it is above the stored `tlower`, otherwise `tlower` first and `tupper` only if `tlower` read back as asked, so no state has the upper limit at or below the lower one. This makes `mode` INTerval, `limit` INNer or OUTer and both limits work in one call. Under INNer or OUTer, with ONE limit and a limit-mode, search-mode or switch-on change in the same call the call is refused before any write (the stored partner of the new mode cannot be read before the write); two calls work. A call that changes the search mode or switches search on and gives a time limit without `limit` is refused too. A lone `tlower` under INNer or OUTer stays refused. Under LESSthan and GREATerthan no order is checked. The interval TRIGGER was not part of this run and is unchanged.
- Never sent, so refused or unmodelled: a limit equal to the stored partner, a stored pair that is not in order under INNer or OUTer, a lone `TLOWer` below the stored tupper through the tool.

## The 2026-12-10 CAN FD and FlexRay results (one unit, 14:38-15:10 host time, nothing hung, error queue empty after every item)

Evidence files (outside the repo): two live runs, CAN FD with and without bit-rate switching (BRS) and FlexRay. The frames came from a bit-banged ESP32 generator (RMT, 12.5 ns tick) on the C1 probe; the pulse width was measured on the scope (a 16-tick square wave read 200 ns per half cycle). The generator's frames were checked OFFLINE only, with a second parser and a second CRC implementation (polynomial long division against the shift register: 0 mismatches on 600 random messages for each CAN FD polynomial, and on 41 FlexRay frames), but there is NO external reference vector or hardware transmitter: the polynomials, the register initial values, "CRC over the stuffed bits" and the fixed-stuff-bit layout of CAN FD, and the FlexRay field order, polynomials and initial values come from the generator author's memory of the standards. The scope's decode is the only independent evidence, and it agreed with the generator wherever it decoded; that does not show the frames are standard-conformant.

State for every read: decode ON, bus 1 ON, that protocol selected, number format HEX, source C1, threshold 1.65 V (0.5 V gave the identical 12-byte CAN FD result once), trigger EDGE NORMal on C1 RISing, one capture (run, 2 s, stop), status `Stop`, then ONE `:DEC:BUS1:RES?` through a one-query probe (the tool refused at the time), each preceded by `*IDN?` and followed by the error queue. Bus 2 was NOT read for either protocol.

### Reply shapes (raw text always kept; fields not understood are returned by position)

- **CAN FD**: `canfd,id,brs,esi,length,data,crc,ack;` then ONE row of ten cells for the seven names, then a line `1,0x7F`. E.g. `0x123,0,1,0,0,0x08,0x12 0x34 0x56 0x78 0x9A 0xBC 0xDE 0xF0,0x004BCF,0x01,yes;\n1,0x7F`. Cell 1 id; cells 2 to 5 four single-bit cells (blank or one digit); cell 6 the length as hex bytes (`0x01`, `0x08`, `0x0C`, `0x14`); cell 7 the data bytes separated by spaces; cell 8 the CRC as six hex digits (the 17-bit CRC `0x1521E` reads `0x01521E`; the 21-bit one `0x64106` reads `0x064106`); cell 9 a value that read `0x03` or `0x01` or blank; cell 10 `yes`. Against what the generator sent: cell 4 read 0 for frames sent without BRS and 1 for frames sent with it, the length, data and CRC equalled what was sent. The meaning of cells 2, 3, 5 and 9 is not established: cell 9 read `0x03` for 1, 12 and 20 byte frames and for a frame with a wrong CRC, `0x01` for the 8-byte good frame (twice), and `0x01` in the full BRS rows read at 50 us/div with nominal 1 Mbit/s (blank once); it is not the stuff count the generator sent and not a CRC flag (`0x03` for the good frames and the wrong-CRC frame alike). Blank cells moved between frames (`0,,1,,` and `0,1,1,,` forms) in rows that were otherwise right.
- **FlexRay**: `flx,symbol,tss,indicator(sync),id,pl,hcrc,cyc,data,fcrc;` then ONE row of nine cells ending with `;`: blank symbol, `TSS`, the indicator as five binary digits, id (`0x123`), pl (payload length in words, hex), hcrc (header CRC, three hex digits), cyc (cycle, hex), the data bytes separated by spaces, fcrc (frame CRC, six hex digits). The indicator read `00100` for a frame sent with neither the sync nor the startup bit, `00111` with both, `00000` for a null frame (sent with the null-frame bit 0): nothing in the reply says "null". Id, length, both CRCs, cycle and data equalled what was sent in the six full rows (ids 0x123, 0x2A5, 0x055, 0x010; cycles 5, 33, 10, 0; 2 to 8 payload bytes).
- **CRCs are shown as received, not checked**: CAN FD CRC with the sent value XOR 5 (twice, at 500 us/div and 50 us/div), FlexRay frame CRC XOR 5, FlexRay header CRC `0x3B1` for `0x3B4` (frame CRC consistent with the header as sent), and a channel-B-initialised frame CRC (`0x003427`, the decode channel cannot be set): each came back with the value as sent, the rest of the row unchanged, no error text and no marker (CAN FD ack still `yes`). So a CRC in a result is not evidence that the frame's CRC is right.
- **A frame cut by the screen edge** ends without its terminator: CAN FD 12 bytes at 200 us/div (frame 1.27 ms, screen 2 ms with the trigger at the centre): `0x2A5,0,1,0,0,0x0C,0x11 0x22 ... 0x99` and nothing else (no CRC, no `;`, no `1,0x7F`, no error text); FlexRay 240 payload bytes at 50 us/div (frame 497 us, right edge 250 us after the trigger): id, length (`0x78`), header CRC and cycle right, the data cut after byte 103, no frame CRC, no `;`. The driver flags a CAN FD or FlexRay reply with a row and no `;` (`frame_cut_suspected`); the same missing `;` also came back for frames fully on the screen (partial rows at 500 us/div, BRS frames that did not decode), so the flag says the reply is incomplete, not why.

### What decoded at which timebase (the same generator frame, captured anew at each timebase: set timebase, run, 2 s, stop, query)

- FlexRay 5 Mbit/s (frame 24 to 35 us, trigger at the centre): **10 us/div decoded fully** (every row above). At **500 us/div** the same frame came back partial: `,TSS,00100,0x3B4,0x12 0x78 0xBC,0x6E2112;` (six cells: id, pl and cyc missing, 3 of the 8 data bytes, CRCs right), and rows such as `,TSS,00100,0x254,0x11 0x44 0x66` (no `;`, no frame CRC; seen twice). At 50 us/div only the long frame was read (cut, above).
- CAN FD without BRS at nominal 100 kbit/s: **500 us/div decoded fully** for 1, 8, 12 and 20 bytes; 200 us/div cut the 12-byte frame.
- CAN FD with BRS, nominal 1 Mbit/s with data 2 Mbit/s: **500 us/div partial** (1 byte: CRC right, length and data blank at every switch position; 8 bytes: 3 of 8 data bytes `0x34 0x78 0xDE`, no length, CRC right; 12 bytes: 5 of 12; wrong CRC likewise; and with data 1 Mbit/s and the BRS flag set 5 of 8 bytes) and **50 us/div full** (1, 8, 12 bytes and the wrong-CRC frame, ten cells each). Nominal 1 Mbit/s with data 5 Mbit/s: tried at 50 us/div. Nominal 100 kbit/s with data 5 Mbit/s: tried at 100 us/div and, in the first run, at 500 us/div.
- Not established: why. A single guess that was not tested (a field is returned only when it is wide enough on screen; a one-bit field such as ESI came back blank even at 50 us/div). Blank does not mean "nothing found". The tool says so in a note on a reply with the partial shape.

### Open observations: CAN FD with bit-rate switching and FlexRay (nothing here is a finding about the unit or the generator)

- Bit-rate-switched CAN FD frames decoded at nominal 1 Mbit/s with data 2 Mbit/s (at 500 us/div the 1-byte frame came back as the same partial row for switch positions 0.5 to 0.875; at 50 us/div, switch position 0.8, full rows), and with data 5 Mbit/s (200 ns bits) only when the generator switched rate near the middle of the BRS bit: of ten switch positions (fraction of the BRS bit that stays at the nominal rate) 0.4, 0.45, 0.5 and 0.55 decoded as sent, 0.3 and 0.6 to 0.875 did not (0.35 and 0.58 untried). None decoded at nominal 100 kbit/s with data 5 Mbit/s (ratio 50; about eleven switch positions between 0.2 and 1.0, 100 us/div and 500 us/div, data 10 Mbit/s once): the replies were the constant record `0x123,0,1,1,1,0x40,0xFF` (same for every payload and for a wrong-CRC frame; the id changes with the frame; sometimes cut after `0x40`) or short rows such as `0x123,0,1,1,,0x30,0x00 0x00`, and once at 0.5 `0x123,0,1,1,,0x00,,0x0142DC,0x03,yes;` (CRC not the one sent). At ratio 50 one data bit is about 0.02 of the nominal bit: the steps used (0.05) are too coarse to say whether a narrow window exists; a fine sweep was not run.
- With the BRS flag set and NO speed change (data phase at 100 kbit/s) the unit read ESI 1, length `0x40` and data `0xFF` followed by more cells (`0x123,0,1,1,1,0x40,0xFF,,0x0D2,0,0,,0x01,,0x00378A,0x01,yes;\n1`), as if it switched to a data rate and sampled recessive.
- **Neither the generator's timing nor the decoder is established as the cause of any of this**: the generator is bit-banged, unchecked against a reference, and the BRS bit and CRC delimiter timing around the switch (sample point, transmitter delay) is exactly what an independent implementation may do differently. The tool returns these replies raw with a note and never as a frame.
- FlexRay was run at 5 Mbit/s only (10 Mbit/s untried); the tool has NO FlexRay channel A/B field (valid fields: baud, source, threshold), so which channel the unit decodes is unknown; idle was high, the first try with idle low returned the header and no row (nothing decoded); a 112-byte-payload frame at 10 us/div, which did not fit on the screen, also returned the header line only (2026-12-10 live check through the tool). The tool returns a header-only reply raw with a note stating this and sets no cut warning, since the reply itself shows no cut. No polarity or longer-TSS variation was needed.
- The `signal` field is refused by the tool for CAN FD (`unknown setting 'signal' for decode.canfd; valid: bauddata, baudnominal, source, threshold`, nothing sent): the frames were sent dominant = wire HIGH (the CAN finding of 2026-12-09) and the CAN FD dominant level could not be varied.
- No ISO / non-ISO setting was found: the tool and driver have no such field for CAN FD, and the unit's own setting, if any, was not read. The generator sent ISO frames (stuff count field, CRC register initialised with the MSB set).
- The decode lane on the display stayed empty in the screenshots of BRS frames (500 us/div and zoomed views); not compared for frames without BRS.

### CAN FD baud setters (bus 1, decode ON, bus 1 ON, CAN FD selected; 2026-12-10 14:54-15:03; long header spelling)

`:DECode:BUS1:CANFd:BAUDNominal <v>` and `:DECode:BUS1:CANFd:BAUDData <v>`, the value with its unit token, each followed by the read back, the error queue and `*IDN?`. Found nominal `100kbps`, data `5Mbps`. Nominal: `1Mbps`, `250kbps`, `50kbps`, `25kbps`, `10kbps`, `100kbps` applied and read back equal; **`500kbps` answered `-224` "Illegal parameter value" and the value stayed `50kbps`** (it is not in the guide's list of nominal values: 10k, 25k, 50k, 100k, 250k, 1M). Data: `2Mbps`, `500kbps`, `1Mbps`, `8Mbps`, `5Mbps` applied and read back equal (`10Mbps` read back equal in the first run). So the earlier note that the nominal baud takes only `100kbps` was wrong: the earlier runs had written only the found value and `500kbps`. The values were set one at a time, so only the pairs that happened to be in force were ever in force together (the log lines show which); a pair such as nominal `1Mbps` with data `500kbps` was never in force; the tool allows any pair of listed values and reports whether each applied. Not tried: data `CUSTom`, the nominal baud on bus 2, any value on bus 2 other than the earlier `5Mbps`. The TRIGGER `baudnominal` was not part of this run and keeps its note (only the found value was written there).

### What the driver does

`sds_decode_result(1)` is allowed for CAN FD and FlexRay in HEX in the state above (decode ON, bus ON, protocol selected, every source channel on, acquisition STOPPED; each read right before). Replies are parsed only in the full shapes above; partial rows, the constant record, cut rows and anything else come back raw with a note (a partial-row note naming the timebase observation, a garbage-record note, a "not a CRC check" note on every parsed or unparsed reply, a cut warning). Bus 2, other number formats and a running acquisition are refused as before, with the result not queried. The CAN FD baud setter takes the values above on bus 1 (the nominal baud on bus 1 only, the data baud `5Mbps` and `10Mbps` on bus 2).

## mDNS announcement (observed 2026-12-26, one unit)

Seen with `dns-sd` from a host on the same network segment: the service `_scpi-raw._tcp` (the unit also announces `_lxi._tcp`), SRV
port 5025, target `SDS2354XHD.local`; instance name of the form `Siglent Technologies Oscilloscope SDS2354X HD - <start of the
serial>`; TXT keys `txtvers`, `Manufacturer`, `Model` (`SDS2354X HD`), `SerialNumber` (the full serial), `FirmwareVersion`,
`Address` (a VISA resource string). The driver reads `Model` and `SerialNumber`. The system resolver on macOS took 5.0 s for
the `.local` name when asked for IPv4 and IPv6 together and 0.0 s for IPv4 alone (two runs each). Not established: the
announcement while the unit boots, after its address changes, or on another firmware; two units on one segment.

## LAN socket (observed 2026-12-10, one unit, one run, 16:26-16:29 host time; TCP 5025 from the same LAN segment)

What the `SocketTransport` (`transport.py`) rests on. The probe used plain sockets, one connection at a time except where stated, and
after every command read the error queue to its end and `*IDN?`. USB and LAN were never in use at the same moment. No address, serial or
MAC of the unit is recorded here or anywhere in the repository (the tests use 127.0.0.1 and a fake serial).

**Observed**

- Ports: 5025 accepted a connection (3 ms); 5024 and 111 also accepted one. Nothing was sent to 5024 or 111, so what they speak is not known.
- Connect to 5025: nothing arrives unprompted (0 bytes in 2 s: no banner, no prompt).
- `*IDN?` + LF: the same text as over USB, LF-terminated (62 bytes, one TCP segment, 0.6 to 0.9 ms). `*IDN?` + CR LF is accepted too (the driver never
  sends CR). `*IDN?` with NO terminator: silence for 1.5 s, and a bare LF sent afterwards completed it (the scope waits for the LF).
- `:SYSTem:ERRor?` 0.3 to 0.5 ms; `:TRIGger:STATus?` 1.9 ms; `*OPC?` 10.6 to 10.8 ms (twice). 50 `*IDN?` in a row: mean 0.56 ms, worst 0.96 ms,
  none wrong (USB median 1.0 ms). After 60 s idle the socket was still open and answered in 0.7 ms.
- Unknown query (`:NOSUCH:THING?`): no reply in 3.001 s, nothing late in another 3 s, then `-113,"Undefined header;..."` in the queue and `*IDN?`
  answered normally and in step. The connection stayed usable: the same as USB (silent, -113, nothing latched).
- Two queries in ONE write: both answered in order. A query split over two writes 0.5 s apart: one correct reply (the scope accumulates input to the LF).
- `*IDN?` sent and the socket closed with the reply unread; reopened 0.3 s later: nothing arrived before the next command, and `*OPC?` was answered
  `1` with no stale `*IDN?` ahead of it (one observation).
- ONE CLIENT AT A TIME: a second connection is accepted at TCP level but not served while the first is open (its `*OPC?`, `:SYSTem:ERRor?` and
  `*IDN?` got no reply in 5 s each). Once, with `*IDN?` queued on the second connection, closing the first made the scope answer it 1.1 ms later, and
  the second connection then worked: the scope serves one socket at a time and keeps the bytes of the others. Replies never crossed. The first
  script of the run took this silence for a hang; USB `:TRIGger:STATus?` straight afterwards answered, nothing was wrong with the scope.
- Sets give no reply and need no wait before the next command (0.5 s was waited; shorter was not tried): `:TIMebase:SCALe 2.0E-04`, error queue empty,
  read back `2.00E-04`; set back, read back `5.00E-04`.
- Screenshot (`:PRIN? PNG` with the acquisition running): a raw PNG, no `#` header, 26093 bytes (the IEND chunk ends there, CRC included) plus
  exactly ONE LF (26094 in all, nothing more within 1 s). First byte 1.721 s after the request, then the whole image in 17 TCP segments within 2 ms
  (16 of 1448 bytes and one of 1478). Same shape as over USB.
- The remote lock: after LAN queries, a set and a screenshot, `:SYSTem:REMote?` read OFF (over LAN and over USB). A waveform fetch was not made, so the
  tell-tale that a running fetch switches the lock on was not provoked. `*ESR?` read 48 at first contact (event bits left by earlier sessions; not caused by the probe).
- A USB session while a LAN socket stays open was not tried (by rule); an idle LAN socket closed after 3 s did not disturb USB.

**What the transport does with that**

- Framing. A command is one LF-terminated line sent in ONE write (`TCP_NODELAY`). A reply is read by its own shape, never by waiting for quiet:
  text up to its LF; a `#<n><n digits>` block by its declared length, then its LF; a PNG by walking its chunks to IEND (length and CRC of each checked), then
  its LF. TCP has no end-of-message, which the USB path relies on for every reply: the places are listed in "Where the USB path relied on the end-of-message" below.
- `:WAV:DATA?` ends with two LF over USB (the notes above); the probe did not read a data block over LAN. The transport takes the first LF as part of the block and,
  ONLY after a `:WAV:DATA?` query (the one reply observed with two LF), skips ONE further LF if it is already there, arrives right behind the block, or is the first byte of the next
  reply. Any other reply (`:WAV:PRE?` with its one LF, an empty reply) loses nothing. This rests on the USB observation, not on a LAN one.
- **A late reply is KEPT over TCP (USB: lost).** Over USB the driver aborts the pending bulk-IN request after a timeout and drops any reply with an older tag, so "a reply whose
  request timed out is lost, not queued" (measured, above) is a USB fact. TCP has neither: a reply that arrives after its request timed out stays in the stream and is delivered to
  the next read. The probe could not see it (its only silent query, the unknown one, never answers); a KNOWN query answered late over LAN was NOT observed, so this rests on how TCP
  works, not on the unit. What the driver does about it (docs/safety.md, "The LAN socket"): the transport records that a reply was owed and did not come in time, or that a read was
  interrupted, or that bytes arrived that no query asked for (`stream_suspect`); the liveness sentinel is sent ONCE and waited for in full (its re-sending is USB's rule); and while the flag
  is set `Scope` sends two different `*ESE` tokens, each followed by `*ESE?`, and reads until their replies come in a row, in order (every reply ahead of them is discarded, and one
  stray reply cannot pass for the pair) before it sends anything else. This assumes that the scope answers in order and that at most one stray is in the stream. OBSERVED live
  (2026-12-10, second LAN probe, TCP 5025 only): behind a slow reply (`:PRIN? PNG`, first byte about 1.5 s, 2.4 s twice) fast queries sent while it renders were answered in send
  order after the whole PNG and its LF (15 of 15 trials, one, two or three queries, in one write or several; plus 10 of 10 trials of fast queries sent in a row with no render pending); a set and a query behind a pending render were applied in order (`*ESE 1`
  then `*ESE?` read 1; 5 of 5); an unknown query followed by a query gave exactly one reply, the identity, and `-113` in the queue (5 of 5); replies left unread 30 s on an open socket
  were intact and in order (5 of 5 fast, 5 of 5 PNG); `*ESE` writes and queries behave in order and the value SURVIVES a close (`*ESE 48`, close, new connection: 48; 5 of 5), so it
  is not per connection. After a close with a reply pending, the NEXT connection received no stale byte: no PNG byte (5 of 5 closed at 0.3 s, 5 of 5 after 5 s) and nothing from an
  unread fast `*IDN?` reply (5 of 5); fresh connections were clean (10 of 10) and a half-sent command without LF was discarded at close (5 of 5). SETTLED ON 2026-12-11 (see "LAN socket, second day" below): the order behind slow commands other than a screenshot (a timebase change, a measurement value right after one, `*OPC?`
  after one, `:WAV:PRE?`, a memory depth change: 160 of 160 trials in order) and idle connections of 180 s and 600 s (survived). STILL ONLY ASSUMED: order behind a full-record `:WAV:DATA?` fetch (not tried on 12-11; the
  earlier fetches were driver-side), `*OPC?` after a long acquisition (only `*OPC?` right after a timebase change, 47 to 124 ms, was tried) and order behind a render longer than the screenshot's; a render longer than about 2.5 s; whether the delay after a close is the render or a general busy state; unread waits
  longer than 30 s; `*ESE` shared with USB (no tool reads it); and a late reply that arrives on the SAME connection after its request timed out was not observed (TCP keeps it by
  construction; the unit never produced one in these trials). Where that is not possible (no `*ESE` route in the session) the LAN connection is closed with an error. This was exercised
  only against the fake server: late replies of every kind (text, a screenshot, an error-queue entry) at each point of the follow-up.
  Where a reply can be missed, and what happens next: (1) the first `*IDN?` of the session: `LanSilent`, socket closed, MCP latch; (2) a query (`query`, `_query_bytes`): `NoReply`,
  the flag is set, the follow-up's token clears it, the call then reports `NoReply` / `NotApplicableNow` or latches on silence; (3) the error-queue read that confirms a write: the same
  follow-up, and a `ScopeError` saying the setting may or may not have been applied; (4) a liveness sentinel (`_wait_for`: session sync, `_alive`, the health check, the last `*IDN?`):
  sent once, silence for the whole budget is the hang signature and latches; (5) `errors()` and the readers built on `drain_errors()`: the raw `NoReply` goes up with the flag set, and the next
  send re-aligns first; (6) an interrupted read: the flag is set and `Scope` is out of step; the next `sync()` re-aligns (with the token, before it reads `*ESE?`) when the session has an `*ESE` original;
  (7) bytes that arrive unasked: the flag is set when they are seen (before the next send); (8) a reply that stops half way: the socket is closed.
- Timeouts: the same values as USB, applied as "nothing for that long": before a reply starts it is `NoReply` (the socket stays open, as the unknown query showed); once bytes of a
  reply have arrived, silence for that long is an error that CLOSES the socket (a half-read stream cannot be trusted, and there is no abort over TCP). A text reply is also bounded
  as a whole: `timeout` seconds from its first byte and 64 KiB (a peer that trickles one byte at a time is not waited for). Nothing reconnects and nothing retries.
- Where the USB transport sends a USBTMC abort and clears the endpoints (`_recover`, after a timed-out or stalled read), the LAN transport sends nothing after a plain missing reply
  (the probe needed no recovery: the stream stayed in step) and closes the socket after a reply that stopped half way or had a shape it does not know.
- Identity first. Before anything else the transport sends `*IDN?` and refuses unless the reply is a Siglent `SDS2354X HD` (and, when a serial is configured, the serial field equals
  it; neither serial is shown in the error). That first exchange waits at least 5 s (`FIRST_EXCHANGE_S`, whatever the query timeout): after a close with a screenshot render pending the new connection is accepted at once
  but served only when the render has ended, and its first reply came 1.4 s late (4 trials) and 2.4 s late (1 trial). Silence on it closes the socket and says that another network client may hold the port (it serves one at a time), that the unit may still be finishing a previous connection's work, or that the unit is not
  answering; it is not retried (`LanSilent`, and the MCP server latches on it until `sds_health_check` passes, as it does for silence at session start over USB). The self-calibration gate that
  runs under the lock runs BEFORE this first `*IDN?`. Silence later is the driver's liveness check and latch, exactly as over USB (`docs/safety.md`).
- One client at a time is why the same file lock as USB is taken BEFORE the connect: the CLI, the MCP server, USB and LAN cannot be in use on the instrument together from one machine.
  Another machine's client is not covered by any lock here; it shows as silence on the first exchange.

**Where the USB path relied on the end-of-message** (every reader of the transport: `Scope._query_bytes`, `query`, `_read_text`, `_read_patient`, `Transport.query_block`)

- `:PRIN? PNG` (the only reply with neither a length header nor an LF after the data): found by the PNG chunk walk above.
- `:WAV:PRE?` and `:WAV:DATA?`: blocks with a declared length (above).
- Every other text reply is one line ending with an LF, so it needs no end-of-message. The exception is the serial-decode result (`:DECode:BUS<n>:RESult?`, `sds_decode_result`): over USB
  it is ONE message with LF between its rows and no length header (the verbatim replies are in "The 2026-12-09 serial decode runs"). Its end cannot be told from the end of a row (the populated CAN reply ends with ONE LF,
  like every row separator), so `SocketTransport.write`, `query` and `query_bytes` still REFUSE the query (`NotAllowed`, nothing sent, any spelling of the header). Since 2026-12-11 there is ONE named path for it,
  `SocketTransport.query_lf_result` (reached through `Scope.query_lf_result`, used only by `decode_result`): it sends the query and a sentinel `*IDN?` in one write, reads until the buffer ends with LF + the exact identity line received at connect + LF,
  and returns everything before that identity line, decoded and stripped as USB does (the evidence is the section "Decode results over LAN" below). What it covers is ONE table, `DECODE_RESULT_LAN` in `status.py`: bus 1 UART, IIC, SPI, CAN, LIN, Manchester, SENT, I2S, CAN FD and FlexRay, and bus 2 UART, IIC, SPI and CAN (the pairs of both live runs of 2026-12-11); every other pair (bus 2 LIN, I2S, Manchester, SENT, CAN FD, FlexRay, and MIL-STD-1553) stays refused over LAN, the result query not sent.
  STATED LIMIT: a result that itself ends with the identity line (or contains it followed by more rows) cannot be told from the sentinel; no guard is added beyond requiring the sentinel to be the final bytes.
- `Transport.read_patient` (the self-calibration close-out): not implemented over LAN. Self-calibration is refused over LAN (start) and the close-out does not open over LAN.

**Not tried over LAN (no claim)**

- A cable pull, a query timing out and being retried over a known query (only the unknown query was), what a LAN socket does while USB is used, another client's effect beyond the
  two-connection case. (The waveform fetch, stop and run, blocks other than the PNG, a long idle, the remote lock under a fetch and the `*ESE` sync were run later: see the next section.)
- Nothing network-related is configurable beyond host, port and timeout; `:SYSTem:COMMunicate` setters stay refused on every path.

### Waveform fetch over LAN: run on 2026-12-10 (one unit; 18:28-18:46 host time)

Before this run, "not yet run over LAN" was all this file could say. The driver's own fetch (`fetch_waveform`, working tree of that day: stop first, a status read before every `:WAV:` command, the six
pointers read, set, `:WAV:PRE?`, `:WAV:DATA?`, the pointers put back, the run) was run over LAN and over USB on the same unit, running, four channels on, 5000-point and larger fetches of C1.

- Data: identical in kind to USB. 100000 points of C1 in BYTE width, and the full 5000000-point record in BYTE width, came back with the same width, sample rate, `dt`, `t0` and point count over both; the first three and the last three samples of the
  two full-record files were equal (the means differed slightly: different captures, the input was a live signal). The `#9` block and its LF framed correctly over the socket (no stray or out-of-step reply after any fetch).
- Timings (one run each unless stated): 100000 points 1.02 s over LAN (1.03 s in a second run), 1.19 s over USB; 5000000 points 3.76 s over LAN, 10.81 s over USB. Per-query round trip about 1.7 ms over LAN and
  2.5 ms over USB; the data read of the diagnosis runs took 80 ms over LAN and 100 ms over USB. Short calls took the same time over both.
- Final run, 2026-12-10 20:33-20:40 (driver with the byte order rule below, one unit): on ONE stopped capture fetched over LAN and then over USB, the sample arrays were identical for BYTE width (5000000 samples, 0 differ) and for
  WORD width (5000000 samples, 0 differ); the unit reported LSB on every `:WAV:BYT?`, no `:WAV:BYT` write went out over LAN (two `:WAV:BYT?` reads in the WORD trace: start and restore; over USB `:WAV:BYT LSB` was written twice), and no restore warning
  was returned on either path (0 warnings in 12 LAN and 5 USB fetches). The WORD words agreed with BYTE (the word shifted right 8 bits equals the BYTE code on all samples). The MSB branch was never exercised (the unit never reported MSB) and keeps its TODO-VERIFY.
  Full-record fetch times observed: BYTE about 2 s over LAN (1.54 s stopped; 2.0 to 2.5 s running) and about 9 s over USB (8.60 s stopped; 9.4 s running); WORD 1.60 s over LAN and 15.96 s over USB.
  Also observed, no cause given: the first simple measurement of one LAN session (PKPK and FREQ, about 6 s after the signal source was started) returned "The number of measurements is zero" for both items, and the 14 later LAN measurements returned values (the USB call 8 s earlier returned values).
- After every fetch (three over LAN, two over USB in that run, more in the diagnosis runs) the status read `Trig'd` at once and 3 s later, the readout updated, the error queue was empty and the remote lock read OFF.
- Both paths put the acquisition back as found (stopped for the read, run afterwards).

**`:WAV:BYT LSB` drew -200 over LAN, and not over USB (observed 2026-12-10 and 2026-12-11, one unit; the cause is NOT established).**

- The write `:WAV:BYT LSB` over the LAN socket drew error -200 (`Execution error`) every time it was sent on 2026-12-10 EXCEPT in the five restores that followed a pause before the first restore write (see the timing bullet, which did NOT reproduce on 2026-12-11): 13 of 13 attributed restore runs in BYTE width outside that pattern, and 5 of 5 as the driver's own
  start-of-fetch write in WORD width: the driver's earlier warning "the scope does not accept :WAV:BYT; WORD byte order assumed LSB"; also 1 of 1 with a 500 ms pause before the first pointer write). In that WORD fetch the restore's
  `:WAV:BYT LSB` was refused too (5 of 5). Over USB the same text, in the same state (BYTE width, stopped, the same values), was accepted: 4 of 4 fetches with the error queue read after every restore write (and 1 of 1 for the WORD start write).
- The value the unit reports stayed LSB throughout (`:WAV:BYT?` read LSB before and after). The other five restore writes (`SOUR`, `WIDT`, `STAR`, `POIN`, `INT`), with the error queue read after each, drew no error (0 every time over LAN, in about 25 runs); nothing earlier
  left an entry in the queue. The pointers were put back (the next fetch read `C1 BYTE 0 0 1 LSB` again, after fetches that drew the -200, in BYTE and WORD width). BYTE data matched USB (the first runs); WORD data was compared in the final run below. The driver's warning "scope rejected the restore of the waveform
  pointers (-200)" was therefore a false alarm in those runs: the restore's error-queue read, made once after the six back-to-back writes, did not say which write drew the entry.
- Not different between LAN and USB, as far as it was checked: the trigger status before the first restore write (`Stop` on both), the values written (the values read), an entry left in the queue earlier. The restore's timing differed (USB gaps longer) but varying the LAN gap did not remove the -200 except in the
  one pattern of 2026-12-10 below, which did not reproduce on 2026-12-11.
- 2026-12-10, a timing observation that was NOT REPRODUCED the next day (so it is not a finding, and no pause is relied on anywhere): with the six restore writes back to back after a single pause of 300 ms or more before the first of them, `:WAV:BYT LSB` was accepted: 5 of 5 (300 ms 1 of 1, 500 ms 3 of 3, 700 ms 1 of 1). A pause of 20 ms or 100 ms before the first write drew the -200 (2 of 2), as did
  a pause of 20, 100 or 500 ms between ALL six writes (3 of 3) and a pause of 500 ms before the last write only (1 of 1). The time since the end of the data read at the byte order write did not separate accepted from rejected either (accepted at about 520 to 530 ms; rejected at 20 ms, 180 ms, 528 ms, 650 ms, 3.0 s).
- 2026-12-11 (raw socket under the lock, the driver's sequence: six pointer reads, `:WAV:MAXP?`, the pointer sets, `:WAV:PRE?`, `:WAV:DATA?` of 5000 points, then the restore `:WAV:SOUR C1`, `:WAV:WIDT BYTE`, `:WAV:STAR 0`, `:WAV:POIN 0`, `:WAV:INT 1`, `:WAV:BYT LSB`, the unit stopped
  and `:TRIG:STAT?` read `Stop` before each part; the pointers were `SOUR C1, WIDT BYTE, STAR 0, POIN 0, INT 1, BYT LSB` before and after every part): `:WAV:BYT LSB` drew `-200,"Execution error"` in 68 of the 70 trials with a pause before the write alone and in 70 of 70 trials with a pause before a burst (details below).
  - Zero pause: 10 of 10 trials. Pause before the `:WAV:BYT LSB` write only (the five other restore writes first), 10 trials each: 0 ms 10 of 10, 10 ms 10 of 10, 30 ms 9 of 10, 100 ms 10 of 10, 200 ms 10 of 10, 300 ms 9 of 10, 500 ms 10 of 10 (the two trials without -200 had nothing that distinguished them).
  - Pause before the FIRST restore write, then the six writes as a burst (the pattern of the 2026-12-10 observation), 10 trials each at 0, 10, 30, 100, 200, 300 and 500 ms: -200 in 10 of 10 every time, so 0 of 20 accepted at 300 ms and 500 ms against the earlier 5 of 5. Differences from the 2026-12-10 runs that are known, and not shown to matter: on 2026-12-11 the unit stayed stopped across all trials and the sequence was raw, on 2026-12-10 the driver stopped and ran per fetch.
  - After which preceding command (fresh connection per trial, 5 trials each, `:WAV:BYT LSB` immediately after): none (the first command of the connection), `:WAV:BYT?`, `:WAV:SOUR C1`, `:WAV:WIDT BYTE`, `:WAV:INT 1`, `:WAV:STAR 0`, `:WAV:POIN 0`, `:WAV:SOUR?`, `:WAV:WIDT?`, `:WAV:STAR?`, `:WAV:POIN?`, `:WAV:INT?`, `:WAV:MAXP?`, `:WAV:PRE?`, `:WAV:POIN 1000` then `:WAV:DATA?`, and for contrast `*IDN?`, `:SYST:ERR?`, `:TRIG:STAT?`:
    -200 in 5 of 5 after every one of the 18 (90 of 90). Nothing that precedes it, including nothing at all, made the write accepted.
  - Other spellings: `:WAVeform:BYTeorder LSB` drew -200 (and again in 3 more sends; read-back LSB); `:WAV:BYT MSB` drew -200 in 5 of 5 sends and the read-back `:WAV:BYT?` stayed `LSB` each time. The unit never accepted MSB over LAN, so no WORD capture with MSB was taken: THE MSB BRANCH OF THE DRIVER STAYS UNEXERCISED (and keeps its TODO-VERIFY). The byte order read LSB throughout, so nothing needed restoring; `:WAV:BYT LSB` sent anyway drew -200 (also after a 500 ms wait and one retry).
  - Over USB (the driver's USB transport, the same sequence, zero pause): -200 in 0 of 20, `:WAV:BYT LSB` accepted every time. Not tried: `:WAV:BYT MSB` over USB; any byte order other than LSB being accepted anywhere; the cause of the LAN/USB difference.
  - What this means for the earlier readings ("a burst after 300 ms or more of an idle connection", "a state window in the unit"): neither is supported by the second day, and neither is claimed. The write drew -200 over LAN in 68 of 70 pause-before-the-write trials and 70 of 70 pause-before-a-burst trials, in 5 of 5 as the first command of a connection and after each of the 17 other preceding commands (90 of 90 over the 18 variants); the two trials without -200 had nothing that distinguished them. The one thing that separated LAN from USB in both days is the transport.
- Not tried: `:WAV:BYT MSB` over LAN is the one change of value tried, and it was refused (above): a write of a DIFFERENT accepted value was never observed over LAN; the tests model it as a labelled fixture in three variants, taken, ignored, rejected. Whether the byte order was ever changeable over LAN is not established. The driver's rule below does not depend on any pause: it never writes the order when the unit already reports the wanted one.
- What the driver does about it (no cause is assumed): over a transport that keeps late replies (LAN) it does not send `:WAV:BYT <value>` when the byte order it has just read already equals the value it wants (the start of a WORD fetch, and the restore: the restore reads `:WAV:BYT?` first); when they differ it writes, reads
  the order back, decodes the data by what the unit reports (never by what was asked) and says so if the unit did not take the request; a restore write that was sent is read back, and a mismatch is reported naming the byte order pointer. On both transports, after a NON-EMPTY error queue at the restore, the written pointers are read back (each read behind
  its own status read), the warning names the pointers that read differently with what they read now, and a restore whose read-back says every pointer is as found returns no warning (a note says the queue held an entry). The error queue is not read after each restore write: that would add commands to the path where nothing went wrong. USB sends the same writes in the same order as before.

### LAN socket, second day (2026-12-11, one unit; raw socket or the driver's `connect(host=...)`, under the lock)

Observed facts with their counts; where one settles a "not tested" or "still assumed" line above, that line says so.

- **Idle connections** (`*IDN?` three times, idle, then the first exchange, then `*IDN?` three times and the error queue): a raw socket idle 180 s and 600 s, and a driver session idle 180 s and 600 s, all survived; the first exchange after the idle took 0.78 to 0.99 ms (raw `*IDN?`) and 2.5 to 2.8 ms (driver `trigger_status()`), later exchanges 0.7 to 0.8 ms, the error queue was empty. A connection closed for 180 s (no connection, no lock) then opened again: connect 0.7 ms, `*IDN?` first byte 0.76 ms. Not established: idle times beyond 10 minutes; the effect of another network client.
- **Order behind slow commands** (one connection per case, 10 repeats with the quick queries `*IDN?`, `:TRIGger:MODE?`, `*ESE?` as separate back-to-back writes and 10 in ONE write; 8 cases, 160 of 160 repeats answered in order, no late or extra byte, no missing reply, no -200, the error queue empty after every repeat):
  `:TIM:SCAL 1E-3` (first reply 6 to 17 ms), `:TIM:SCAL 1E-3` then `:MEAS:SIMP:VAL? PKPK` (first reply 19 to 522 ms, above 50 ms in 19 of 20: the slowest found, the measurement value first and the three quick replies at the same instant), `:TRIG:EDGE:LEV 1.5`, `:CHAN1:SCAL 2`, `:TRIG:MODE NORM`,
  `:TIM:SCAL 1E-3` then `*OPC?` (first reply 47 to 124 ms, the `*OPC?` reply `1` first), `:WAV:PRE?` on a stopped 10M capture (4 to 9 ms, the block then the quick replies) and `:ACQ:MDEP 1M` (3.7 to 4.5 ms). Not established: order behind a full-record `:WAV:DATA?` and behind a render longer than the screenshot's.
- **Connect cycles**: 50 connect / `*IDN?` / close cycles back to back and 50 with a 100 ms gap, 100 in all: all 100 answered, none silent or late (none over 50 ms), first byte 0.6 to 1.1 ms (median 0.8), connect 0.2 to 1.9 ms. Not established: cycles with a pending slow reply (see the screenshot trials above).
- **"The number of measurements is zero" on the first `sds_measure`** (a fresh MCP server per start, measure switched on for the call): over LAN the first call returned at least one null in 6 of 10 starts and the second call (1 s later) in 8 of 10; over USB the first call in 1 of 5 and the second in 2 of 5. The command text of the driver's `measure` is identical on both paths and the error queue was empty. In both transports the null replies came sooner (3 to 4 ms) than replies with values (5 to 20 ms). Raw exchanges, 10 sessions each: LAN null on both items in 2 of 10, USB null on at least one item in 7 of 10 (two of those USB runs also returned `****`, with the signal possibly absent: unclear). The cause is not established, and neither is whether LAN is more or less prone than USB. SETTLED later the same day, see the next section.

### The first value query after `:MEAS ON` (2026-12-11, one unit, live-lan-probe4 B2; the evidence for the re-query in `Scope.measure`)

Raw exchanges with the driver's command text (`:MEAS ON`, `:SYST:ERR?` after every write, `:MEAS:SIMP:SOUR?`, `:MEAS:SIMP:ITEM PKPK,ON` and `FREQ,ON`, then `:MEAS:SIMP:VAL? PKPK` and `FREQ`), 1 kHz PWM on C1, acquisition running unless stated; LAN, and USB through the driver's transport where stated. A null is the reply `The number of measurements is zero` (106 of the 108 null replies in the timed runs; the other two, both items of one trial, read `****`).

- What decides it is the time between `:MEAS ON` and the first value query (host side, includes the 2 to 4 ms of each round trip). Pooled, LAN (170 trials) / USB (60 trials), null over n: under 10 ms 16/17 and 5/6; 10 to 14 ms 14/22 and 5/8; 14 to 18 ms 11/18 and 5/11; 18 to 22 ms 0/19 and 0/2; 22 to 30 ms 0/20 and 0/6; 30 to 60 ms 2/54 and 0/17; 60 ms and more 0/20 and 0/10. Under about 18 ms: 41 of 57 LAN (72 %) and 15 of 25 USB (60 %); at 18 ms or more: 2 of 113 LAN and 0 of 35 USB. The two LAN exceptions (at 32 ms with the null text, at 41 ms with `****` on both items, a value 647 ms later) have no known cause.
- Not the deciding quantity: the delay after the last item write (a measurement switched on 3 s earlier with items added just before the query: 0 of 10; 0 of 70 at 22 to 127 ms since `:MEAS ON`; 0 of 60 at 50 to 2000 ms after the last item write). Not changed by: running versus stopped (6 of 10 null stopped), the item (FREQ, PKPK, MEAN, PER at delay 0: 9, 8, 7, 8 of 10), the time since the previous trial, a new connection per trial (5 of 10), LAN versus USB, dropping the error-queue reads between the writes (8 of 10 and 18 of 20 LAN, 6 of 10 USB). Baseline at delay 0: LAN 20 of 20 and 10 of 20 in two runs, USB 9 of 20 (the variation between runs is not explained).
- CORRECTION (2026-12-11, after the raw trials `b2.jsonl` were counted again; the report's own summary covered only 71 of the null trials): over ALL 128 LAN null trials (15 on USB) the figures below are 128, 107 and 21, not 71, 62 and 9, and the slowest wait is 746.1 ms, not 737 ms.
- The error queue after a null: `0,"No error"` in 128 of 128 LAN null trials and 15 of 15 USB. A null reply came in 2.8 to 15 ms (median about 3 ms), a good first reply in 3 to 20 ms for most (a minority 650 to 720 ms).
- After a null the same query again (the probe re-queried the first null item every 20 ms and recorded when a number came): over the 128 LAN null trials a number within 100 ms in 107 and later in 21, at 646.8 to 746.1 ms (15 of 15 USB null trials within 100 ms). In 20 of the 21 slow cases the probe had polled twice (3 times once): the first re-query was answered at once with the null text (19) or `****` (2: 6.2 ms and 3.3 ms), and the SECOND query's reply itself arrived 0.65 to 0.75 s later carrying the number. So the slow class is a slow reply, not a long window of null answers (INFERRED from the poll counts); the bound that covers it is the query timeout, not the driver's polls. Two of the 21 first showed `****` (`****` turned into a number after 646.8 and 716.7 ms). No case without a number within 3 s.
- What the driver does: when `Scope.measure` itself switched measurement on in this call and a value reply is that text, it asks again every 0.1 s, ONE budget of 15 rounds per call (1.5 s of sleeping, 2.0 times the longest wait seen, 0.746 s; the settle path's two reads share it), only the items still null, and returns `null_requeries`, `null_waited_s` and a note built from the final values (it names the items re-asked, says that values may come up to that much apart, and lists any item that still has no number with the text it gave; only when a null was seen); at the bound the null is returned as read. It does not retry when it did not switch measurement on (0 of 10 null with measurement already on), nor on `****` (a real "not measurable" answer; two cases of `****` turning into a number after 0.65 to 0.72 s were seen), and it sleeps nothing when no reply is null. The same on USB and LAN. Not established: the unit's own settling time (only host-side times were measured), and advanced measurement (no driver path switches it on and reads a value in one call).

### Decode results over LAN (2026-12-11, one unit, bus 1; the evidence for `SocketTransport.query_lf_result`)

Query `:DEC:BUS1:RES?`, decode on, bus 1 on, the acquisition STOPPED, a stopped capture read ten times over USB and then, on the same capture, over a raw socket in three series of ten: the query alone (read until 1.5 s of silence), the query then `*IDN?` as two back-to-back writes, and both in ONE write.

| case | reply bytes | ends with | LAN = USB | first byte after the query | sentinel answered after the complete result (two writes / one write) |
|---|---|---|---|---|---|
| UART 19200 8E1 | 65 | `;` LF LF | 10 of 10 | 108 to 127 ms | 10 / 10 |
| I2C | 45 | `;` LF LF | 10 of 10 | 199 to 260 ms | 10 / 10 |
| SPI | 45 | `;` LF LF | 10 of 10 | 449 to 516 ms | 10 / 10 |
| CAN (dominant HIGH) | 75 | `0x7F` LF (ONE LF, no `;`) | 10 of 10 | 112 to 143 ms | 10 / 10 |
| long UART, 177 LF | 729 | `;` LF LF | 10 of 10 | 125 to 226 ms | 10 / 10 |
| long UART, 351 LF | 1425 | `;` LF LF | 10 of 10 | 145 to 246 ms | 10 / 10 |
| long UART, 453 LF | 1833 | `;` LF LF | 10 of 10 | 186 to 263 ms | 10 / 10 |
| empty table, UART | 33 | `;` LF LF | 10 of 10 | 112 to 178 ms | 10 / 10 |
| empty table, IIC | 19 | `;` LF LF | 10 of 10 | 201 to 268 ms | 10 / 10 |
| empty table, CAN | 29 | `;` LF LF | 10 of 10 | 124 to 147 ms | 10 / 10 |

- The reply comes as one burst: the unit computes it first (first byte 108 to 516 ms after the query), then all bytes within 0.1 ms (one TCP chunk up to 1425 bytes, two chunks, 1448 and 385, for 1833 bytes). No pause inside a reply in any trial.
- Nine of ten cases end with `;` LF LF with ONE LF between rows; the populated CAN reply ends with ONE LF, the same as every row separator, so nothing in the reply tells its end from an internal LF. A LF LF never occurred before the end in the 360 saved replies of the first nine cases. LIN, Manchester and SENT (reported to end without `;`) were not tried over LAN in this run (the second run did: see "Second run" below; they end with a single LF).
- A sentinel `*IDN?` sent right behind the result query, as a second write or in the same write, was answered AFTER the complete result, as the next bytes in the stream, in 20 of 20 trials in each of the 10 cases (200 of 200), with exactly one LF-terminated identity line and nothing else after the result part; the result part was byte-identical to the standalone reply every time. No error in the queue, no hang.
- What the driver does with it: the sentinel path of "What the transport does with that" above, for exactly the pairs of the table. The reply is complete when the buffer ENDS with LF + the identity line of the session's own first `*IDN?` + LF. The result is everything before the identity line, kept with its own closing LF and then stripped, as the USB path strips. The query and the sentinel go out in one write (observed 10 of 10 per case). A reply with NO bytes before the identity line was never observed (the empty tables are a header line and LF LF) and is not accepted as complete.
  The total wait is the call's timeout from the write: 30 s for `decode_result` over LAN (`DECODE_RESULT_LAN_TIMEOUT_S`; USB keeps its 10 s read timeout), because one bus 2 UART reply took 8104 ms to its first byte (complete and correct, cause not established; the only reply in 1360 over 0.6 s), which a 10 s deadline passes with 1.9 s to spare and 30 s with about 3.7 times that. A caller's shorter timeout is honoured and fails closed (below), never as a truncated result. The cap on the result is 32 KiB (`MAX_RESULT`): 3.5 times the largest reply seen (9226 bytes, I2S, 560 rows), more than the 20000 characters the tool can hand back, half of the 64 KiB text limit. Without the sentinel by the deadline, over the cap, or when the peer closes or the read fails mid-reply, the LAN socket is CLOSED at once and `DecodeResultIncomplete` is raised (an interrupt closes the socket too and is re-raised as the interrupt) (a `ScopeError`, not a `TransportError`: not counted toward the MCP "not answering" latch; the message says the result query and the identity query went out, how many bytes had arrived and why it failed). NOTHING IS RE-ALIGNED after a failed result read: a late result is many rows (a row such as `#,;` reads as a block header, and the re-alignment reads only a handful of strays), so the stream cannot be shown to be in step again. The next MCP tool call opens a new connection through the normal connect path (lock, self-calibration gate, identity check, first-exchange wait); a library user opens a new session. A partial result is never returned as complete. This failure path was exercised only against the fake server; the live runs had no late or incomplete result apart from the one 8104 ms first byte, which completed.
- Enforced in the Scope right before the query (`Scope.query_lf_result` over LAN, so `allow_unverified` cannot widen it): the table, the number format the pair was read in (bus 1 UART ASCii, the other bus 1 protocols HEX; bus 2 HEX; the report text states the format only for the bus 2 UART, but the B1 batch files show it was set explicitly: 32 of the 36 batches set `"format": "HEX"` through `sds_decode`, the UART ones ASCii), bus 2 UART with parity NONE (set explicitly in the three bus 2 UART batches; the bus 1 UART batches set EVEN, which is not gated), for CAN the signal type CANH (set explicitly in the five CAN batches, dominant HIGH), decode on, the bus on, every source channel on, and the trigger status exactly `Stop`. The reads for that go out right before the query.
- Not established, so refused over LAN with the result query not sent: bus 2 LIN, I2S, Manchester, SENT, CAN FD and FlexRay (not run) and MIL-STD-1553 (never read); a running acquisition and `FStop` (only `Stop` is accepted: see the second run's raw running read below, an observation only); CAN with the signal type CANL; a sentinel other than `*IDN?` (`*ESE?` was also observed, 40 of 40, and is not used). Not established but NOT refused: replies larger than 9.3 KB (the driver accepts up to the 32 KiB cap, and over it is the incomplete-result error above); CAN FD with bit-rate switching, FlexRay at 10 Mbit/s and a screen content that really differs between reads (not run). TODO-VERIFY: extend `DECODE_RESULT_LAN` only after a live run covers a pair.
- STATED LIMIT: a result that ends with the identity line, or contains it followed by more bytes, cannot be told from the sentinel. No guard is added beyond requiring the sentinel to be the final bytes.

#### Second run (2026-12-11, one unit, live-lan-probe4 B1): the other protocols and bus 2

Same method (ten USB reads of a stopped capture, then on the same capture L1 the query alone, L2 the query then the sentinel as two writes, L3 both in one write, ten each; `:TRIG:STAT?` read `Stop` before every query), generators on the ESP32, decode set through `sds_decode`; 34 case sets (each protocol populated, longest made, and empty), 1360 saved replies.

- **Sentinel `*IDN?`: 640 of 640** (32 case sets x 20 trials: 30 phase cases and the two running cases): the stream was the complete result followed by exactly ONE LF-terminated identity line as the final line, the identity text exactly once, the result part byte-identical to the L1 result in every trial; no early, interleaved or missing reply; the error queue empty after every case set. With `*ESE?` as the sentinel (bus 1 UART and CAN, populated, 10 trials as two writes and 10 as one write each): 40 of 40, the result then `0` LF as the final line (not used by the driver).
- **LAN = USB**: each L1 reply was byte-identical to a USB read in 10 of 10 in every case; a LF LF occurred nowhere except at the very end in any of the 680 replies.
- **Pairs and shapes** (bytes; first byte after the query in L1): bus 1 LIN populated 61 (108 to 109 ms), long 189 (110 to 122 ms), empty 35; Manchester 45, 84, 39 (70 to 125 ms); SENT 60, 263, 36 (107 to 125 ms); I2S 214, long 9226 (560 LF; more than one TCP chunk in 10 of 10, largest gap 0.2 ms; first byte 484 to 569 ms), empty 16 (183 to 247 ms); CAN FD (no bit-rate switch, 100 kbit/s) 123, long 336, empty 39 (69 to 135 ms); FlexRay (5 Mbit/s) 141 at 10 us/div (18 to 19 ms), long 78 at 20 ms/div (226 to 329 ms), empty 58; bus 2 UART (HEX, parity NONE) 89, long 2721 (387 LF; more than one chunk, gap 0.1 ms), empty 33; bus 2 IIC cut by the screen edge 28 (`0xA0(W) A` LF, the address only), long 193, empty 19; bus 2 SPI 45, 237, 21 (245 to 562 ms); bus 2 CAN 75, 179, 29.
- **Endings**: `;` LF LF in 20 of the 34 case sets, ONE LF without `;` in 14 (LIN populated and long, Manchester populated and long, SENT populated and long, CAN FD populated and long, FlexRay long, bus 2 IIC cut, bus 2 CAN populated and long, and the CAN populated sets of the running and `*ESE?` runs). Every empty reply (10 of 10 protocols tried) ends `;` LF LF. In the single-LF sets nothing inside the reply tells an internal LF from the end; in the long LIN, SENT and CAN replies the rows end `;` except the last, so a closing `;` does not mean the last row. The driver depends on neither ending: only the sentinel ends a result.
- **One slow reply**: bus 2 UART populated, L1 trial 10, first byte after 8104 ms (the 89-byte reply complete and correct, one chunk; the status reads before and after answered in 2 ms; the next 30 trials of that case 108 to 122 ms). The only reply in 1360 over 0.6 s; cause not established. This is why the LAN deadline for the result is 30 s.
- **Running acquisition, raw (an observation only; the driver stays at exactly `Stop`)**: bus 1 UART (ASCii, parity EVEN) and CAN, NORMal trigger, generator running, `:TRIG:STAT?` read `Trig'd` in 58 of 60 and `Arm` in 2 of 60: the USB read and L1 returned the same bytes (10 of 10 each, the same text as after the stop), the sentinel was in order 40 of 40, first byte 109 to 296 ms, error queue empty. Not established: behaviour when the screen content really differs between reads (the frame was identical every time).
- **Not run**: CAN FD with bit-rate switching (the generator did not decode it in earlier reports), FlexRay at 10 Mbit/s, MIL-STD-1553, bus 2 LIN, I2S, Manchester, SENT, CAN FD and FlexRay, replies larger than 9.3 KB. CAN FD and FlexRay long (20 ms/div) returned blank or partial cells, as in the earlier findings.

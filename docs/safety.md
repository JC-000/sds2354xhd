# Safety

An oscilloscope is a measuring instrument, so the risks are to the scope, to
the circuit under test, and to the person at the bench (their settings and
screen). This firmware adds one more: it can hang. One command is known to do it.

## The hang

One unit, one firmware, **one command** hangs it, five of five times (details and logs: docs/protocol-notes.md,
"The hang"). Every send of `:CURSor:MITem?` stopped the whole SCPI processor, `*IDN?`
included: four single sends (three with cursors OFF, 2026-12-08 22:12, 2026-12-09 03:33 and
03:41; one with cursors ON in `MANual,X`, 2026-12-09 12:16) and the 2026-12-07 sequence that
included it with cursors off. The display froze at the moment of the query, the front
panel was dead, and only a forced power-off recovered it (settings kept, but see "what a
forced power cycle resets" in protocol-notes.md). The driver's own USBTMC abort and
clear-halt after the timeout did not help, so there is no software recovery. **`:CURSor:MITem?`
is never sent by any path, in any cursor state** (`Scope.query`, `_query_bytes` and `_send` refuse
it, query or set form, before anything is written, not even the guard's `:CURSor?` read).
The other cursor value queries need cursors ON to answer: with cursors ON the reads of mode,
source 1, X1, X2, X delta and 1/delta answered in all five modes (one unit, 2026-12-09); with cursors OFF X1, X2, X delta, 1/delta and Y1 got **no reply and `-200`** and the
unit answered the next query (2026-12-09 15:08:20 to 15:08:34): they do not hang it.
- **No reply plus `-200`, with the unit answering everything after it, is not the hang signature.** What was OBSERVED (not a
  cause): a query got no reply, the unit logged `-200` (execution error) and then answered the follow-up, every time. On this unit that
  has been seen when the query does not exist in the current state, and once on a unit that was still starting up (11:15:01,
  `:TRIG:STAT?` right after a power-on, a different cause). The kinds, on 2026-12-09 unless dated (34 observations in the three logs,
  the unit alive after each, none followed by a hang): cursor value queries with cursors off (`:CURSor:X1?`, `X2?`, `XDELta?`,
  `IXDelta?`, `Y1?`, 15:08:20 to 15:08:34: 5); `:HISTory:TIME?` with history off (15:08:07: 1); `:TRIGger:PATTern:LEVel?` without its
  source argument (15:13:24: 1; `:TRIG:PATT:LEV? C1` answered `C1,0.00E+00` at 15:13:21); `:CURSor:SOURce2?` in the MANual modes
  (12:13:36 and 12:15:58 in `MANual,X`; at 15:20 in `MANual,X` once, `MANual,Y` once and `MANual,XY` three times: 7; it answered in
  TRACk and MEASure modes, see the log); `:FUNCtion1:INVert?` under every math operation tried except ADD, SUBTract, MULTiply and
  DIVision (13:27:37 under FFT, and 15:29 to 15:31 under the non-ADD operations, the invert query: 18); `:FUNCtion1:FILTer:HFRequency?`
  (twice, 15:31:06 and 15:31:20; it answers only under BPASs/BREJect: 2); and `:CURSor:IXDelta?` with cursors off twice on
  2026-12-07 (carried over, not in the 34). The hang signature is
  different: no reply, and then the error-queue read and `*IDN?` get no reply either (`:CURSor:MITem?`, five of five). So after a
  missed reply the driver does ONE follow-up exchange and decides only when it is complete: the liveness query, the error
  queue read to its end (at most 32 entries: a queue that is not empty after that is not "read to its end" and is latched, and the error
  says so), and (if it held only `-200`) ONE more short `*IDN?` with the ordinary timeout (no `*ESE` write, no retry). A unit that
  stops answering after the error queue read therefore costs one more query than before this rule, no more. All answered, queue
  holding only `-200`, read to its end: `NotApplicableNow` (a `NoReply` subclass; nothing is latched, the session is usable and the
  caller decides; the tool returns an error that says what was observed, with the hint that a unit that was just powered on needs
  time: wait and try again). Silence on any step: latched as a hang, nothing more is sent. A `-200` whose own error-queue read
  was silent is the signature, as before; a `:SYST:ERR?` slower than the liveness timeout after any missed reply is latched at
  once (the same shape as the hang, not proof of it: no patient look again). `-200` together with other entries, or
  in a queue that cannot be read to its end, is treated as a hang too (not a pattern seen with the unit alive). `*OPC?` after a slow
  write, unanswered with `-200` in the queue, is latched as before with the `-200` named (it may be the write's own rejection). A late
  reply that arrives after the final liveness query is not discarded and the next query takes it (the same exposure a plain `NoReply`
  has always had). A second limit, shown in the offline model only and never seen on the unit: an execution error left in the queue
  by an EARLIER command whose confirmation read was lost (`_confirm` and the pointer restore check liveness only and do not read the
  queue again) can make a later, merely slow query look like the no-reply-plus-execution-error case, so it is reported as
  `NotApplicableNow` for a `-200` it did not cause (before this rule it was latched); a late reply can then be returned once to the next
  query before the stream is back in step. A death after the final liveness query is caught by the next command, at the cost of that command plus a full
  liveness exchange. The order liveness, queue, liveness was run on the unit once (2026-12-09, `:HISTory:TIME?` with history off: `NotApplicableNow`
  after 3.4 s, the next queries answered, error queue empty afterwards); the probes' order was queue, then `*IDN?`. `-113`
  (unknown header) is unchanged: a plain `NoReply`. Changed on 2026-12-09 after the probe sweep (15:20): `:CURSor:SOURce2?` is sent only in
  TRACk and MEASure mode, where it answered; it is silent in all three MANual axes (no reply and -200, the unit alive, seven queries and two sets), so there `source2`
  is reported as null with a note (it only costs a timeout). The state and value reads (SOURce1?, X1?, X2?, XDELta?, IXDelta?, and Y1?, Y2?, YDELta? where they
  answered) were observed in all five modes; in a mode that is none of the five the state read sends only the mode. Unknown: one unit, one
  firmware; whether some other query is a real hang is not excluded by these observations.

- **The cursor guard (automatic, narrow, not switchable).** `Scope.query` reads
  `:CURSor?` itself, in the same session, immediately before ANY cursor value query, and
  sends nothing unless the answer is exactly ON (silence or any other reply: refused, nothing
  more is sent, no retry). Its reason today: with cursors off those queries get no reply and an
  execution error, they do not hang (it avoids a timeout and an error in the queue; `MITem` is refused
  by name, before the guard). That covers every typed path, because they all end in `query`:
  `cursor_values`, `snapshot`/`sds_status`, `sds_cursor_values` and the CLI. There is no
  flag, confirmation or environment variable that bypasses it, and nothing for the user to
  approve. Which queries count: every query under `:CURSor` except `:CURSor?`,
  `:CURSor:TAGStyle?`, `:CURSor:XREFerence?` and `:CURSor:YREFerence?` (the ones seen
  answering with cursors off), matched fail-closed: EVERY `;`-separated segment is
  examined, any abbreviation of two letters or more counts, and a detached `?`, an
  argument or any text after the `?` makes it a value query. Text that is not exactly one
  line of printable ASCII (no CR, LF, NUL, TAB or other control character) is refused by
  `query`, `_query_bytes` and `_send` before anything is written, because a line break may
  run what follows as a new message. The write path refuses every query (a `?` anywhere in
  the text, quoted or not: whether the firmware reads a `?` or `;` inside a quoted string
  as a query or a separator is unknown and must not be tested), so no write can leave a
  reply queued for the guard's `:CURSor?` read to mistake for its own; the one named
  exception is the self-calibration close-out `*IDN?`. For the same reason `quote()` refuses
  `;`, `?`, `'` and `"`: channel and reference labels cannot contain them (file names for
  saving are already limited to letters, digits, `-` and `_`). `query` and `_query_bytes`
  refuse any `;` (no compound queries), and the older LeCroy-style cursor queries (`CRVA?`,
  `CRMS?`, `CRST?`, `CRAU?`, `CURSOR_...`, with or without a `C1:` prefix) count as cursor
  value queries.
  The raw path (`sds_raw_query`, `raw`) carries NO cursor value query: it allows only the
  four safe ones above; `X1/X2/XDELta/Y1/Y2/YDELta`, `MODE`, `SOURce1/2` and the rest are
  refused as not on the allow-list (never seen answered on the raw path), and
  `:CURSor:IXDelta?` and `:CURSor:MITem?` are refused by name (`MITem` is also refused by
  `Scope` itself, on every path). The read is not atomic:
  someone at the front panel can switch cursors off between it and the query.
- **Off-feature value queries did not hang when tried.** 2026-12-08 (one run each): `:DVM:CURRent?` (DVM off),
  `:MEASure:SIMPle:VALue? PKPK` (measurement off),
  `:MEASure:ADVanced:P1:VALue?` (measurement off), `:TRIGger:EDGE:LEVel?` (type PULSe) and
  `:COUNter:CURRent?` (counter off) answered a zero (`0.00E+00`) or, for the simple measurement
  value, the text "The number of measurements is zero". 2026-12-09 15:08, each followed by the error queue and a liveness
  check, the unit alive after all: advanced statistics with measurement off (`:MEAS:ADV:P1:STAT? MEAN` -> `OFF`), search
  count and event with search off (`0`), history frame with history off (`0`), mask count with the mask test off (the stale
  counts of the earlier run), decode result with decode off (an empty `i2c,address,data;` table), edge level, source and
  slope under trigger types SLOPe, UART and INTerval (the stored values), DVM and counter current value (the stale last
  readings, `-2.76E-03` and `4.40E+02`, not zeros), cursor mode and source 1 with cursors off. Only `:HISTory:TIME?` with
  history off got no reply plus `-200` (alive). So these need no approval and no flag. The typed tools still report an off feature as
  off (`dvm`/`counter` give `value: null`, `sds_measure_advanced_values` lists the item
  under `skipped`) because a zero or a stale value is not a measurement, not because of a hang. `sds_measure` with measurement off
  switches it on for the read, off again afterwards, and says so in the result (`measurement_switched_on`; owner's decision
  2026-12-09, no flag to pass any more). The raw path answers the DVM, counter and edge
  level readings (the measurement values are not on the raw allow-list).
- **Feature-off checks: what they do now.** The driver reads the owning feature's state first and does not send the value
  query if it is off, because the answer would be stale or empty (see the list above), or no reply and an execution error:
  the mask counts with the mask test off (stale counts), the search results with search off (`0`), the history frame and
  time with history off (`0`; no reply plus `-200`), the decode result with decode or the bus off (an empty table), the advanced
  statistics with statistics off (the text `OFF`; the tool may still send `P1 MEAN` with P1 of type PKPK, reading P1's type first,
  and reports `statistics_off`), edge fields under another trigger type (the stored edge values, which are not the trigger in
  force: the raw path is not widened and still refuses `:TRIGger:EDGE:LEVel?` under any type but EDGE and PULSe), and a DVM or counter reading whose
  source channel is off, whatever the feature state (never tried: the runs did not read the source channel). The refusals say what
  the unit answers, or "never tried" for that last combination; none says "hang" or "precaution". No confirmation flag exists for them either.
- Not a hang theory, still checked: `fetch_waveform` needs the channel on *before it sends
  `:WAV:SOUR`* (selecting an off channel and reading it switched it on, measured).
- **Not a hang, but unrecoverable without a power cycle: a waveform fetch of a RUNNING acquisition** (4 of 4 on one unit; see the fetch policy paragraph below and
  docs/protocol-notes.md, "Dead acquisition"). The driver stops first and sends no `:WAV:` command unless it reads a stopped status at that moment. The raw path has no `:WAV:DATA?`
  or `:WAV:PRE?`, but it does have `:WAV:` pointer queries and three setters: it reads `:TRIG:STAT?` itself before ANY `WAVeform:` command (automatic, no flag) and refuses unless
  the unit reads Stop or FStop. Never work around it.
- **Raw queries are allow-listed** (below), not deny-listed: a spelling nobody
  thought of is refused.
- **Busy is not dead.** Slow operations (autoset, reset, recall default,
  memory-depth changes) are waited on with `*OPC?` before the error queue is
  read, with generous timeouts. After any missed reply the driver runs its sentinel
  check (the `*ESE` token exchange the session synced with, then `*IDN?`) and waits 2 s
  and then 20 s on `*IDN?`; only silence for all of that is called a hang. A scope that answers is never latched for being slow.
- **Triggering:** an off channel is refused as the edge trigger source (the scope answers
  `-200`; the driver refuses without sending). Starting an armed acquisition (`single`) on an
  open input leaves it `Ready` forever: force a trigger or run to leave it.
- **Every session syncs first.** Replies left queued by a killed process or a
  Ctrl-C would answer the next queries one off, so `connect()` runs the sentinel
  exchange described in protocol-notes.md (a token in `*ESE`, original put back, or
  the `*IDN?` fallback) before it trusts any reply, and the same exchange runs after a
  missed reply. The sync never declares a hang by itself: only silence on the patient
  `*IDN?` check does.
- **A hang is reported once**, as `InstrumentUnresponsive` ("not answering, do
  not retry, forced power-off required"), on the first call: either total
  silence for the patient check, or silence on any later step of the follow-up after a missed
  reply (the error-queue read, the final liveness query: the observed signature, `:CURSor:MITem?`: no
  reply, then nothing). A missed reply followed by a complete, answered follow-up whose queue held `-200` is
  `NotApplicableNow`, not a hang (see above). That `Scope` then sends
  nothing more (no retry storm, no timeouts spent). The MCP server latches the
  state (per process: the CLI and other server instances do not see it; set and
  cleared under the server's lock), as it does for two USB transfer failures in
  a row, and every tool fails fast until the owner has forcibly powered the
  scope off and on and `sds_health_check` passes. A setter whose confirming
  error-queue read gets no reply says the setting may or may not have been
  applied.
- Among queries, only `:CURSor:MITem?` hung the unit (the `:TRIGger:PATTern:INPut` list setter
  hung its USB writes, see below). If a scope stops answering: stop and tell the user,
  do not retry (the abort does not help). Whether the scope's own state can be inspected
  after a hang is unknown (it cannot, over SCPI).

## The checks, in the order a request meets them

1. **Argument validation** in the driver, before any byte is sent: enum values,
   positive scales, finite numbers, a channel in 1-4, printable-ASCII labels without
   `;`, `?`, `'` or `"`.
   A bad argument sends nothing.
2. **50 ohm guard.** The 50 ohm input is limited to about 5 Vrms (the 1 Mohm
   input is rated 400 Vpk). `Scope.set_channel(impedance="50")` raises
   `NotAllowed` unless `allow_50_ohm=True`; the MCP tool maps that flag to
   `confirm_50_ohm_source`, which Claude may pass only after the user has
   confirmed what is connected. Raw writes of `IMPedance FIFTy`/`50` are
   refused in every spelling. Going back to 1 Mohm needs no flag.
3. **Confirmation flags** for operations that replace the user's setup:
   `autoset` (3.5 s), `reset` (`*RST`, 8.3 s) and `recall_factory_default` (9.0 s) raise
   `NotConfirmed` without `confirm=True`, and so do `save_setup`, `recall_setup` and `save_waveform` (the
   scope's internal storage; with the flag they are still refused, as unverified, for now). Raw `:AUToset` is refused. The generator
   output, self-calibration and its `clear` have their own flags (below).
4. **Raw policy** (`safety.py`), parsed structurally and default-deny. A raw
   command is split into header mnemonics (letters with an optional numeric
   suffix) and arguments; the decision is made on the parsed form and anything
   that does not parse is refused. One command per call (no `;`, no line breaks,
   at most one leading colon).
   - Queries must match an entry of the allow-list exactly: the short or the long
     form of every mnemonic (no other abbreviation), a numeric suffix only where
     the entry has one and inside its range (`CHANnel1`-`4`, `FUNCtion1`-`4`, `BUS1`-`2`),
     no leading zeros, no arguments. The entries are queries the probe saw
     answered while idle (state and setting queries: acquisition, timebase,
     channel, trigger mode/type/status, waveform pointers, DVM/counter/measure
     state, display, a few system reads). Some entries are gated by the driver
     (the edge fields other than `LEVel` need type EDGE, and `LEVel` type EDGE or PULSe;
     history, digital, counter and DVM settings need the feature on; the DVM and counter
     readings need their source channel on, whatever the feature state). Measurement values
     and statistics, every cursor value query, search/decode/history/mask results and
     lists, `:WAV:PRE?`, `:WAV:DATA?` and `:PRIN?` are not on it, and neither are
     `:CURSor:IXDelta?` and `:CURSor:MITem?`.
   - Writes must match an entry of the write allow-list the same way: the
     configuration setters the driver itself uses, and nothing else. In
     particular raw writes **cannot touch `:CHANnel<n>:IMPedance` at all** (50 ohm
     goes through `set_channel` with confirmation), nor `:WAVeform:INTerval` and
     `:WAVeform:BYTeorder`, nor autoset, nor any *source* selection (waveform, DVM,
     counter, measurement, trigger): the typed methods check the channel is on first.
     A `?` anywhere in a write (`:TRIG:EDGE:SOUR ?`) is refused as an
     ambiguous query, and so is any character other than printable ASCII and space
     (a tab is refused, with the driver's own message). Also refused: `*RST/*RCL/*SAV/*TST/*CAL/*LRN`,
     recall, save, memory, reboot, shutdown, self-calibration, network, clock, touch
     and remote lock, the generator, firmware and delete mnemonics, and the whole
     legacy LeCroy-style dialect (`C1:CPL`, `ASET`, `RCPN`, ...) that this
     firmware also answers.
   - A short list of deny rules (matched leniently, ignoring numeric suffixes)
     runs first only to give a specific reason.
   The allow-lists are a seatbelt, not a sandbox: the specific tools are the
   supported way to operate the scope.
5. **Error queue** after every setter: anything the scope queued is raised as
   `CommandRejected` with the codes.
6. **Say what was left changed.** `sds_measure` tries every restore step whatever
   the others did and reports `restore_problems`, `partial_restore` and the items
   still on; a waveform read whose pointer restore could not be confirmed adds a
   warning.
7. **Leave it as found.** Waveform reads restore `:WAV:SOUR/WIDT/STAR/POIN/INT/BYT`
   (a previous source that is off is not selected again); measurements restore
   the simple-measurement source and the measurement on/off state, and switch the
   items they used off again unless `leave_on` (items cannot be queried, so an
   item the user already had on the screen is switched off too). What stays
   changed: `stop_first` (leaves the acquisition stopped), and `force` from
   SINGle (the mode is left FTRIG).

## Files

`sds_screenshot`, `sds_waveform` and the CLI write only inside the data
directory (`SDS2354XHD_DATA_DIR`, default a `sds2354xhd` directory under the
system temp directory). A path is resolved and must stay inside it; `..`, absolute
paths elsewhere and any symlink on the way are refused. Files are written to a
temporary name and linked into place, so they appear whole or not at all; an
existing file is never replaced over MCP (`sds_screenshot` and `sds_waveform` have no `overwrite` argument; the error text says to choose another path or omit it; the CLI has `--overwrite`).
An existing data file or `<file>.json` is found BEFORE anything is sent to the scope (MCP and CLI), so nothing is stopped for a save that cannot happen.
`sds_screenshot(return_image=false)` without a `path` saves to a new timestamped file and returns its path; a data file
may not end in `.json` (the sidecar is `<file>.json`); nothing is written if the
metadata cannot be built. These tools are annotated as writing files (not
read-only).

## Things never to send without the user

Firmware update, storage format or delete, network reconfiguration, reboot,
shutdown, `*RST` and the factory default. Self-calibration (needs a 30 minute warm-up and every input
disconnected) only through `sds_self_cal_start` / `sds_self_cal_finish` with the owner's confirmation; `*TST?`/`*CAL?` and the
self-calibration status query `:SYSTem:SELFCal?` were never exercised on this unit and are refused everywhere.

## Server behaviour

- The scope is opened per tool call; a process lock and a cross-process flock
  (`/tmp/sds2354xhd.lock`, override `SDS2354XHD_LOCK`; opened without following
  symlinks) mean one command in flight at a time, across the CLI and the MCP
  server.
- The server refuses to talk to anything whose `*IDN?` is not Siglent
  (Tektronix emulation, for one, changes the SCPI dialect).
- The server's instructions do not assume this unit's options; they tell the
  model to read them from `sds_identify`.

## Setter exposure policy and the second hang class

- **A tool may only send a set command that was verified live on this unit** (accepted, read back, health check
  passed afterwards). Settings implemented from the guide but never sent are refused with "unverified on this
  firmware"; settings that hung the instrument are refused with the hang described. The status of every
  spec-driven setter is one table in `src/siglent_sds2354xhd/status.py`; `docs/surface-status.md` is generated
  from it and a test keeps them equal. `Scope.allow_unverified` exists for live verification only; no tool sets
  it, and known-hang setters stay refused even then.
- **A setter is also sent only in the state it was observed in** (round 39). Every gate that depends on instrument state reads that state itself
  immediately before (after the call's own on/off writes where the call makes them), fails closed and sends nothing when it refuses; a refusal
  that can only come after some writes says exactly what was already written, in order (every write: the type, the source, the limit, the hold-off mode), and every read that can decide a refusal is made before the first write of the call, the
  type write included (round 45: the trigger limit, hold-off mode, partner sources and stored partner limit; the search partner limit when the call has no switch-on or mode change before it). The states: decode ON and that bus ON for decode protocol, format and
  settings; search ON for the search mode and its settings; counter ON in mode TOTalizer for the totalizer fields and the bare reset; measurement OFF for
  the measurement-setup rows; strategy MANual for base and top; filter type LPASs for `LFRequency` and BPASs for `HFRequency`; the function ON for every math setting, the operation read as ADD for `invert`, `position`, `scale`, `source2` and `label` (F1; F2-F4 `position` and `source2`) and for `source1` (ADD or FFT on F1,
  ADD on F2-F4), the operation read as the field's own for an operation-specific math field; the hold-off mode read as EVENts for `hldevent` and TIME for `hldtime`, and the limit mode read as one the time
  limit was seen applied under (trigger interval, runt, setup/hold, qualified, pattern, delay; search modes): a `holdoff` or `limit` in the call itself that does not fit the field refuses the call before
  anything is written, the unit's own state is read right before sending; `SEARch:COPY FROMtrigger` only with search ON, mode EDGE, trigger EDGE, the trigger source equal to the search source and both
  slopes RISing (read right before it goes out); the stored partner limit for a time limit under INNer or OUTer (a single `tupper` or `tlower`, and `tupper` against the stored `tlower` when both are given for a search mode: the unit clamped an upper limit
  below the stored lower one, observed on the interval trigger and on search INTerval; with both in one interval call the stored pair decides the write order). For search INTerval (2026-12-10 13:03) the unit stores a separate pair per limit mode and writing the limit mode swaps it in, so a
  call that writes the limit mode (and has both limits) reads the pair after that write, and the order is chosen from it, `tupper` first or `tlower` first, with the second limit sent only against a first one that read back as asked;
  with ONE limit under INNer or OUTer, a call that also changes the limit mode, the search mode or switches search on is refused before any write (the partner stored for the new mode cannot be read before it); for the other search modes the old rules stand (a read after the mode or limit write can only refuse with a message that lists what was written); the advanced item setters (items, statistics, reset) only with measurement ON and mode ADVanced (both read first), the style only with measurement OFF, and `reach` only from the
  states its steps were observed in (read first, nothing sent otherwise): `enter` from OFF+SIMPle (both steps) and ON+SIMPle (the mode step only), `leave` from ON+ADVanced (both steps), ON+SIMPle (the OFF step only) and OFF+ADVanced (the mode step only), the other combinations
  already there or refused; for the interval, runt and dropout triggers the source is written and read back before the level, and before a limit or hold-off write of the same call; channel C1 for pattern and delay levels; the SPI type selected and DLENgth 8 for the SPI data trigger (read before any write and again before the data; a list of eight 0/1/X values only); decode ON, that bus ON and CAN selected for the CAN signal type (bus 1 or bus 2; bus 2 does not need bus 1 on). docs/protocol-notes.md, "States the setters were observed in", lists the evidence.
- **Second event (measured):** setting a 20-value X/L/H list, `:TRIGger:PATTern:INPut`, on a unit with four
  channels and no logic probe was followed by USB bulk-OUT write timeouts on every later command for a long period,
  while the front panel stayed responsive (see docs/protocol-notes.md; not a confirmed total hang). Only `:TRIGger:PATTern:INPut` was sent in that event;
  `:TRIGger:DELay:SOURce` takes the same list and was never sent as a set, it is denied by analogy. Both setters are denied in the raw path
  in every spelling and refused by the driver. Reading them is allowed.
- **A query that logs `-200` and gets no reply is not the hang signature if the unit answers what follows** (`:FUNCtion1:FILTer:HFRequency?`,
  `:TRIGger:PATTern:LEVel?` without its source argument, and the cases in "The hang" above): the driver raises
  `NotApplicableNow`; find the argument or mode the query needs, never retry blind.
- Live-test discipline: check a new setter's syntax against the guide and the shape of its query reply on this
  unit (how many elements it holds); never send list-valued or multi-argument setters whose element count was not
  confirmed; one new setter at a time with an `*IDN?` health check after each first-time command; features in
  their default or off state first.

## Round-6 additions

- **Value and result queries follow the same policy as setters.** `status.CMDS` lists them (`query.*`): cursor values,
  advanced measurement values and statistics, mask counts, search count and event, history frame and time, decode
  results. Until one has been sent to this unit and answered, the tool refuses it (nothing is sent), and the tools that
  read them are not annotated read-only (that is about their being unverified, not about a hang). Their gates (feature
  on, mode, item on, source channel on) still apply once verified; the cursor guard applies whether verified or not.
  A verified row gates a whole query or setter, so where only part of it was observed the code allows exactly the observed part and
  refuses the rest through further unverified rows (docs/surface-status.md, "Command" table, the `.other_*`, `.running`, `.when_off`
  rows), with nothing sent: for example the decode result is allowed for bus 1, the protocols and number formats read on 2026-12-09 (UART in ASCii; IIC, SPI, LIN, CAN, I2S, Manchester and SENT in HEX; on 2026-12-10 CAN FD and FlexRay in HEX, bus 1 only), and for bus 2 UART in HEX with parity NONE and IIC, SPI and CAN in HEX (2026-12-10), and a stopped acquisition only (a bus 2 read with the acquisition running gave the same text once; no cause is known, the gate stays), with the bus on (a read with bus 2 off returned the full table once: a stale reply, so the tool does not ask); a result cut by the screen edge is flagged only where the evidence shows how it looks (IIC, CAN FD and FlexRay only); the CRC cells of CAN FD and FlexRay results are the values received, not a CRC check (the unit marked no wrong CRC).
- **USB write timeouts are a hang.** A bulk-OUT write timeout (the second hang class) latches the driver at once and the
  server after two in a row, including failures inside the session sync; the message says to check whether the display
  is frozen and to power-cycle. Cleared by `sds_health_check` once the scope answers.
- **Self-calibration is the one operation that makes the scope unreachable for minutes**, so it has its own shape:
  - `sds_self_cal_start` needs `confirm=true` AND `inputs_disconnected=true` (pass the latter only after the owner has confirmed
    that every input and the probe compensation output are disconnected and the scope has been warm for 30 minutes). It is refused
    unless every channel reads 1 MOhm, the error queue is empty, no calibration record exists and this one can be written and read
    back. The record goes to its own file BEFORE the command (phase `sending`); then `:SYSTem:SELFCal` is sent once (no reply
    expected, no error-queue check), the phase becomes `sent`, and the call returns at once.
  - **The record is its own file, `<lock path>.selfcal`, deliberately not part of the settle state**: written whole, atomically and
    fsync-ed, never merged or stamped in place, judged only by its own content (not by the settle rules, `changed_at`, link count
    or clock). **The gate fails closed: the only "no calibration" state is that the file does not exist.** A file that is there but is
    not a clean regular file of ours (hard-linked, oversized, corrupt, a directory or symlink, another user's, an odd phase or
    number) refuses everything too. Deleting or corrupting the settle state file therefore cannot open the gate.
  - While a calibration is recorded EVERY other tool and every CLI run refuses, before the USB interface is opened, so no command
    can reach the busy scope (hang class 1 froze the whole instrument). **The gate holds for processes that share the same lock path
    (`SDS2354XHD_LOCK`)**: a server or CLI started with a different lock path has a different record and a different flock and is
    not stopped. Keep one lock path per instrument.
  - **Observed duration (2026-12-08, second run; docs/protocol-notes.md, "Self-calibration (observed)"):** about 6 minutes or less, one
    observation, on a healthy, running unit with open inputs. Two readings from two clocks: the command went out at 20:11:47 by the runner's
    (host) clock; the owner reported "Self Cal finished" with relay clicks "by about 20:17:30" (an approximate reading of their own clock,
    not a timing). The earliest finish is not known. The 900 s default quiet period is conservative against this observation. **The 300 s
    minimum is probably SHORTER than this one observed duration**: a 300 s quiet period would probably have reached a calibration still running. This
    text promises no code change.
  - **Run it on a warm, healthy unit (a precaution, not a shown requirement).** The 30-minute warm-up is the manual's figure; the second run
    was on a unit about 10.5 hours after power-on, acquiring normally (trace on screen, `acquiring` not false), every input open. The two
    calibrations of this unit differ in health, not in warmth: the unit was warm both times, but the first calibration ran while the unit was in the
    dead-acquisition state. After the first, the 5 V/div offset-step slope was found 0.25 to 0.85 % off on all four channels (three low,
    one high); after the second it was back towards the 2026-12-07 values
    (docs/function-check/part-a-no-signal.md, "Follow-ups on 2026-12-08"). One observation each, not a shown cause: the re-measurement after
    the first calibration was also made on a cold unit after a `*RST`, a factory-default recall and a power cycle, and a warm re-measurement
    of the slope (7 h after power-on) did not change it.
  - `sds_self_cal_finish` is refused until the quiet period (default 900 s, the only figure proven on this unit; minimum 300 s)
    is over, before even opening the USB device. The time since the start is the SMALLER of the wall-clock and the monotonic
    elapsed time (the monotonic clock is one that counts through host sleep, and it is believed only within the boot that wrote the
    record: the record carries the boot id, Linux `boot_id` or macOS `kern.bootsessionuuid`, and a different boot is read by the wall clock
    alone): a forward wall-clock step cannot end the quiet period early, a backward one only lengthens it, after a reboot
    (monotonic clock behind the recorded one) the wall clock alone is used, and host sleep stalls the monotonic clock, which only
    lengthens the wait. It then writes ONE `*IDN?` with a timeout equal to the time left to the deadline (1800 s after the start;
    a busy scope may NAK bulk-OUT) and does ONE patient read: no re-send, no abort, no clear-halt, no device clear, no latch for
    silence before the deadline. The reply must be this unit's identity (and equal the identity recorded at the start): a USBTMC
    unit answers the current request with whatever is queued, so a stale reply cannot be told from a fresh one by its tag; the
    gate is the real defence and this is the backstop. Then the error queue; then the record is removed. A USB write timeout
    there is the hang-class-2 signature and latches as usual. Silence until the deadline raises, never retries, and every tool
    keeps refusing.
  - **Record before send, for the close-out too:** the phase becomes `asking` (written and read back) BEFORE the one `*IDN?` goes out; if
    that cannot be recorded the `*IDN?` is not sent. A finish that is interrupted or killed from there on leaves `asking`, and every later
    finish, in any process, reads it like `unanswered`: **no second `*IDN?`** to a scope that may still be calibrating, the person at the
    instrument looks at the screen, and `clear` is refused until the deadline has passed. The cost: a finish killed between the record
    and the write also needs the owner, because whether the question went out cannot be known. **As soon as the scope has answered with
    its identity the record leaves `asking` again** (back to `sent`), before the error queue is read; **an ordinary USB error on the
    `*IDN?` write or in the patient read is recorded as `unanswered`, not left as `asking`** (it is not a cut-off close-out: the text
    says what failed, no second `*IDN?` is sent, and the owner's clear is not held back to the deadline): a lost error-queue reply, an
    interrupt or a failed removal after the answer leaves a record that the next finish simply closes out, and the error says so. (TODO-VERIFY: exercised on the fake
    only; a real calibration was not run for it.)
  - **A record whose phase is still `sending`** means the process that started it ended before it could note that the command went
    out: whether the scope received it is UNKNOWN. After the quiet period finish still checks the unit, but reports
    `finished: false, command_sent: "unknown"` and tells the caller to ask the person at the instrument whether the screen showed
    a calibration.
  - **Releasing a stuck record is for the person at the instrument only.** `sds_self_cal_finish(clear=true, owner_checked_screen=true)`
    (CLI: `self-cal-finish --clear --owner-checked-screen`) sends nothing and needs no session. It is refused without the flag,
    refused while the calibration may still be running (before the deadline), and the refusal texts of the other tools do not point
    at it while it may be running. Recovery after a hang-class-2 latch during the calibration: the person at the instrument looks at
    the screen (and replugs the cable or power-cycles if needed); `clear` with the flag works although the MCP server is latched;
    then `sds_health_check` (the gate is open now) clears the latch. No server restart is needed. As a last resort a person can
    delete `<lock path>.selfcal` by hand; the settle-state recovery steps do not touch it. `clear` also marks the settle state as changed
    just now (a calibration may have shifted the readings). A record that cannot be read at all cannot be cleared before
    3600 s after the file was last written (its modification time stands in for the start). If the `unanswered` mark itself cannot be
    written, this process still sends no second `*IDN?` (another process would not know). The CLI `devices` command is gated too: it
    reads USB descriptors, which is USB traffic.
  - Ctrl-C cannot interrupt the long USB read (the close-out's patient `*IDN?` read, up to the calibration deadline): SIGINT and
    SIGTERM wait for it, a second signal does not shorten it, and stopping at once means SIGKILL (the record then stays `asking`: the next
    session is refused and no second `*IDN?` is sent). After any stop nothing is sent until the owner has confirmed the screen. Since 2026-12-09 the CLI's `self-cal` also ends at once on SIGINT or SIGTERM during the quiet
    period (the quiet-period loop is a plain sleep, nothing is in flight; "Signals", below): the record stays in the phase it had, so
    every session is refused until `self-cal-finish`. Nothing about the calibration itself changes.
  - The result says plainly that completion is inferred from `*IDN?` answering and an empty error queue, that the scope shows a
    "Self Cal finished" dialog that needs a touch or key at the panel (it answers SCPI while that dialog is up), and that the
    status query was not used.
  - **The status query `:SYSTem:SELFCal?` is never sent by any tool or raw path**, even in live-test mode (status `withheld`): the
    guide's example blurs the command and query forms and the same header might start a second calibration.
  - After the close-out the remote lock is read; if it is ON the finish step SENDS `:SYSTem:REMote OFF` (the only set it ever sends besides the
    start command) and reads it back, and the result says the finished dialog needs a touch. Errors that were already in the queue are
    drained and reported before that write; only new ones are attributed to it.
  - The CLI form `self-cal` does both halves in one process (holds the lock for 15+ minutes, sleeping without traffic);
    `self-cal-finish` recovers after a killed run (and `--clear --owner-checked-screen` as above).
- **The generator is read-only:** every `sds_wavegen` set command, output OFF included, is refused until the generator
  has been verified; the amplitude cap is 5 Vpp (2.5 Vpp with a 50 ohm load setting).
- Every header the tools can emit is checked against the matrix in `tests/test_headers.py`.

## System commands that are never exposed

`:SYSTem:REBoot`, `:SHUTdown`, `:PON`, `:EDUMode`, `:NSTorage` (and CONNect/DISConnect), `:REMote`, `:TOUCh`, `:CLOCk`,
`:LANGuage` and `:COMMunicate` (network) are never set by the raw path, in any spelling, and are not settings of any tool
(the system tool offers only the buzzer and the screen saver). The exceptions: the read-only queries `:REMote?`, `:TOUCh?`,
`:LANGuage?` and `:COMMunicate:LAN:IPADdress?` / `SMASk?` / `GATeway?` / `MAC?` are on the raw query allow-list (the LAN
ones return the unit's address and MAC), and `:REMote OFF` goes out through `sds_release_panel` (see below). Reasons: a reboot or shutdown ends the session and may need
the owner at the bench; `:REMote` and `:TOUCh` lock the front panel; `:NSTorage` and `:COMMunicate` can lock this link out or
reconfigure the network; `:CLOCk` changes the clock source; `:EDUMode` changes the instrument mode; `:PON` the power-on
behaviour; `:LANGuage` the owner's interface language. Tests: `tests/test_safety.py` (raw, long and short forms, with
arguments) and the system-area test.

## What to do when the scope stops answering (one text, `errors.hang_guidance`)

Two states have been observed: (a) display and clock frozen, front panel dead (a single `:CURSor:MITem?` did it, and the abort did not help):
only a forced power-off recovered it; (b) front panel alive, USB writes time out (after the list-valued pattern-input
setter): the USB interface was stuck; unplugging and replugging the USB cable at the scope (no power-cycle) recovered it once,
waiting alone did not (one observation; the single place to update is `errors.USB_STUCK_RECOVERY`). Both messages tell the model and the user to stop and not retry; the first USB write timeout
inside a session already carries that text.

## The settle state

A measurement made soon after a setting change can return the previous range's values, so the driver records every change it makes in a
small state file next to the scope lock (`<lock path>.state`) and waits out a settle time. The file is advisory and fail-safe: a missing
file means no known change; an unusable one (not a regular file of yours, hard-linked, corrupt, oversized, dated more than 5 s ahead), an unwritable location or a
failed write all count as "a change may have just happened", so no measurement is reported `settled` until it is fixed. The lock path
is normalised in one place, so a relative `SDS2354XHD_LOCK` pairs the lock with its state file. A failed write is retried, stamped in place
when the file exists, remembered per state path and cleared by the next successful write; to recover from a permanent problem fix the
location (or remove the file) and **restart the MCP server**. Changes made at the front panel are invisible to the driver. Details in
docs/mcp-tools.md.

## Acquisition liveness

`sds_status` says whether the scope is actually acquiring (`acquiring: true | false | "unknown"`), because in the dead-acquisition state
(docs/protocol-notes.md) every label, rate and count looked normal while nothing was acquired. The counter it uses may saturate on a healthy unit, so
only "flat at 0 through a long wait while running in AUTO at a fast timebase" is called false; a flat non-zero counter, a fall, and every state where a flat
counter is legitimate are "unknown". `sds_measure` flags its values and `sds_waveform` returns `acquiring` and `live_data` at the top level when it is false;
neither is refused for it (the memory can still be read). `sds_health_check` does not carry the check. **Fetch policy: no waveform command is sent unless the unit reads stopped at that moment (the exchanges between that read and the command remain; below).**
On one unit (one firmware, one signal, one timebase, 2026-12-09) a waveform fetch of a RUNNING acquisition left it unable to acquire after the next stop
and run, until a power cycle: 4 of 4 (docs/protocol-notes.md, "Dead acquisition"). Which `:WAV:` command does it is not known, so none goes out before the
stop, not even a pointer query. **Fail closed:** only a status the driver knows (stopped: Stop, FStop; running: Auto, Trig'd, Ready, Arm, Roll) leads to a stop, a fetch or a run; an
empty, garbled or unknown reply is refused with nothing waveform-related sent. Already stopped (`Stop`/`FStop`): the fetch reads and leaves it stopped. Running in AUTO or NORMal trigger mode: the driver stops it,
confirms by a status read that it reads Stop/FStop, reads (any page count) and sets it running again, and the result says so in `notes` (also when the stop itself is reported rejected: it may have taken effect, and a run
that then fails is added to the error and the note says it was left stopped), except after silence (a missed reply, a transport error: no `:TRIG:RUN`) or an interrupt (next section). A missed reply that the unit explained with `-200` (`NotApplicableNow`) sends nothing at all afterwards, as when it was latched: no pointer restore and no run, whatever the error queue held (the error says the pointers may be left changed and the acquisition probably stopped). The restore after the fetch starts with a status read of its own:
the pointer restore and the run go out only if it reads Stop/FStop; otherwise nothing is sent and the result or error says what was read and what was left. No run goes out either when the pointer restore could not be completed or confirmed (a missed reply in it, or a read-back cut short): the result says the acquisition was not set running again. In AUTO the status is
then watched for up to 2 s and the result says whether it reached Auto or Trig'd; if it stays Arm the result says that the acquisition has not been seen to restart: that is how the dead state looked on this unit at 200 us/div, and at a slow timebase Arm can simply mean that the next acquisition is still filling (inferred, not observed); no retry and no second run.
Any other running state (SINGle armed and waiting, forced trigger, roll), and sequence mode ON while running (untested), is refused before anything waveform-related is sent and before any stop, with the reason and the way out (stop it
first, or wait for the single to complete). `stop_first` stops and leaves it stopped (and its stop is confirmed by a status read too). **The status is read again** before the first `:WAV:` command, before `:WAV:MAXP?`, before the pointer
settings, before `:WAV:PRE?`, before every `:WAV:DATA?` page and at the top of the restore; if it no longer reads stopped (the front panel or another client restarted it), the fetch is abandoned before that command: no further `:WAV:` command
(the pointer restore included) and no run are sent, and the error says what was left. **The window that remains:** a key press between a status read and the command that follows it (the `:WAV:STAR`/`:WAV:POIN`
writes of a later page and the data query: milliseconds), and a restart during the transfer of a page (up to about 1 s for a 1M-point page) until the next page's check (after the last page: until the restore's check), are not caught. The controls that stayed alive were separate calls
(stop, fetch, run each a session of their own); the driver's own stop, read and run in one call, milliseconds apart, was then run on the unit on 2026-12-09 (a 20,000-point and a full-record fetch of a running acquisition in AUTO, and later one in NORMal: the acquisition restarted each time and the remote lock stayed off). The history read (`sds_history_frames`) sends no `:WAV:` command and was not part of the finding; it follows the same stop/run rule, from the same classification:
Stop/FStop is read with no stop and no run; running in AUTO or NORMal with sequence mode off is stopped, the stop confirmed by a status read, read, and set running again only if a status read right before the run reads Stop/FStop (otherwise no run is sent, and the result, or the error, says what the status was); any other running state and an unknown or empty status are refused before any stop; after a stop that did not take, no history query and no run are sent and the call is an error; no run after silence or an interrupt. With history ON this unit reads `Stop` (2026-12-09), so the stop and run of this path were never run on the unit (TODO-VERIFY). The earlier refusal of a fetch within 5 s of a memory-depth change
is gone: its only reason was a suspicion that the running fetch explains better, and with no running fetch it guards nothing.

## The leftover record

What the driver knows it left changed is kept across sessions and processes in `<lock path>.leftover` (leftover.py), because a call that
is interrupted, a process that is killed in mid-command and an MCP server that dies in mid-call can tell the next session nothing from
memory. It holds six entries. Four are report only (`stop`, `session`, `previous_session`, `measure`): nothing is sent to the scope
because of them. Two (`ese`, `wav`) make the next sync or the next waveform read put an original back, under the rule below.

- **`stop`: the driver stopped the acquisition and has not confirmed a run since.** Written BEFORE `:TRIG:STOP` goes out for a
  waveform read of a running acquisition or a history read; removed after the confirmed `:TRIG:RUN`. A later `sds_status`, `sds_identify` or CLI
  `status` says `leftover.stopped_by_driver`: which operation, how long ago, and that nothing is restarted automatically. There is
  **never an automatic run**: the person decides. The entry goes:
  - when the trigger status no longer reads stopped, that is when it is POSITIVELY one of `Auto`, `Arm`, `Ready`, `Trig'd`, `Roll`
    (someone set it running; this also covers an entry that outlived its own restore). Any other reply, a stray or garbled one
    included, keeps the entry. The report says "no longer reads stopped", not "running": in the dead-acquisition state this unit read
    `Auto` (and `Arm` after a stop and run) with nothing acquired, and whether it is really acquiring is what `acquiring` says.
    Measured on 2026-12-08 with open inputs (docs/protocol-notes.md, "`:TRIG:STAT?` vocabulary"): `Auto`, `Stop`, `Ready`, `Arm`, `FStop`;
    `Trig'd` and `Roll` were not seen then (both were seen on 2026-12-09: `Trig'd` with a real signal, `Roll` in ROLL mode). `Stop` and `FStop` (after a forced trigger) are stopped statuses and keep the entry, as designed; the
    panel Normal and Single keys re-arm a stopped unit (`Ready`), which drops the entry at the next status read;
  - on an explicit `run` once it is confirmed (never before), and on an explicit `stop`, `single` or `stop_first` through the driver,
    the raw path's `:TRIG:RUN` / `:TRIG:STOP` included, and on `force_trigger()` and a SINGle or FTRIG mode set through
    `set_trigger` (AUTO and NORMal change no run state and keep it; TODO-VERIFY: from `FStop` a driver `:TRIG:MODE AUTO` was followed by an `Arm` read at once, 2026-12-08, so a mode set can re-arm a stopped unit; not tried from `Stop`): the run state is then the caller's choice. A stop, typed or raw,
    that went out but whose error-queue check failed counts too; one that was refused before sending does not.
  **The driver cannot see the front panel.** Run and then Stop pressed there, with no status call in between, leave an entry that says
  the driver stopped it when the person did; the report says so. An entry recorded for another instrument (the identity hash differs;
  the serial itself is never stored) is reported as such, not judged by this unit's status, and not dropped by this unit's run or stop.
- **`session`: the marker of an open session.** Written by `connect()` once the lock is held, before the session sync sends anything;
  removed at a clean close (an ordinary error is a clean close). A session that ends on an interrupt, or whose `Scope` is out of step at
  the close, leaves it marked "interrupted"; a killed process leaves it as it is. The next session holds the lock, so a marker it finds
  is the trace of a session that is gone: it becomes `previous_session` (the first one is kept, with a count). A status or identify
  call shows it and, as the LAST thing it does (after every query of the snapshot has been answered), marks it shown; it is dropped
  when the next session opens after that. So a status call that fails cannot use the report up, and it is shown by every status call
  of the session that first shows it. A call whose result nobody reads still counts as showing it (an `sds_identify` at client
  start-up, the snapshots returned by autoset, reset and recall). It names the operation only if that session had recorded a stop;
  it is not updated per command.
- **The entries that lead to a write hold the value the driver LEFT as well as the original**, and are acted on only while the scope
  still reads the left value. The host cannot see a scope power cycle or a change at the front panel, so a recorded original is never
  written over a state the driver did not leave. No confirmation is asked for these two: they are writes the driver makes anyway.
  - **`ese`: the original `*ESE` and the sentinel token**, written BEFORE the token goes out (the session sync, and the check after a
    missed reply), removed after the original has been written back. The next sync by the `*ESE` route, in ANY session or process, that
    reads EXACTLY a recorded token writes the recorded original back; if it reads anything else (a power cycle, another client, a
    person: a token-shaped value too) that value is taken as found and the entry is dropped, with a note in `sync_info`. First writer
    wins for the original: an exchange that finds the entry still applying keeps its original and keeps the earlier token in the entry
    beside its own (up to eight), because until the new token has been written the register still holds the earlier one; two exchanges
    cut off in a row do not lose the original. A sync by the `*IDN?` route never reads or writes `*ESE`: it reports the entry
    (`sync_info`, and `leftover.ese_left` in status) and leaves it. The one value that is overwritten wrongly: someone setting `*ESE`
    to exactly a recorded token (one value in 256).
  - **`wav`: the `:WAV:` readout pointers as found, and exactly what the read sets them to**, written BEFORE the first `:WAV:` write of
    a waveform read, removed after the restore is confirmed (every write out, the error queue empty). Before each page's `:WAV:STAR` /
    `:WAV:POIN` write the entry learns the value about to be written, so the later match is against the values the driver really set,
    not against a range.
    - **The safety property: nothing that is not a valid pointer value is ever recorded or written** (`leftover.wav_value`, one
      function, used on every reply before it can be recorded, on every value read from the record, and again at the last moment
      before each restore write). Source: a channel `C1`..`C4` only, the one form the driver itself sets (a math or digital source
      found selected is NOT written back; it used to be). Width `BYTE`/`WORD`, byte order `LSB`/`MSB`. Start, points, interval: a
      non-negative whole number (interval at least 1), written in plain decimal digits whatever form the reply had. A reply that fails
      is left alone, with a note in the result: that pointer is not restored after the read and not recorded as an "original". A
      record holding such a value is odd (unreadable), never acted on. This unit has hung after one set command (a list setter whose values addressed hardware it does not have); what it does with a malformed one is unknown; a stray or
      garbled reply must never become one, in this session or a later one. **Do NOT test this on the unit by sending a malformed
      pointer value**: what the scope does with one is exactly what must not be found out live.
    - The next waveform read restores to the RECORDED originals, not to what it finds, if each pointer reads either exactly what the
      driver set or its recorded original (a read can be cut off after any of its pointer writes); otherwise the pointers are taken as
      found and the entry is dropped, with a note in the result. If a pointer reply cannot be read as a pointer value the question
      cannot be decided: the entry is kept untouched and that read neither uses nor replaces it.
    - **An entry whose restore the scope REJECTED** (an error queued for it) is dropped, and the result says so with the error codes:
      it is not tried again by every later read. A restore whose confirmation got no reply keeps the entry for the next read.
    - A second read while the entry still applies keeps the first originals in the entry, but renews the "left" values to its own
      only. So a second CUT-OFF read keeps the first originals only once it has written its own last pointer. Cut off after only
      some of its pointer writes, it leaves the scope holding values of the first read that are no longer in the entry (where the
      two reads set different values): the next read then finds pointers that match neither, drops the entry and takes the
      pointers as found. The first originals are lost, and the note's reason (a power cycle, another client or the front panel)
      is then not the real one. That is the outcome every cut-off read had before this record existed; nothing unsafe is written.
      The rule that an off channel is never selected as the source applies to the
      recorded source at every restore. Nothing is sent at session start for it; meanwhile only a client that reads `:WAV:DATA?`
      without setting the pointers itself is affected (`leftover.wav_pointers_left`). A read with `restore=False` records nothing.
    - **Known limit:** a later change by someone else to exactly a value the driver had set (the same start, say) cannot be told from
      the leftover, and is replaced by the recorded originals at the next read.
- **Two instruments on one lock path** (not this bench; stated so that nothing is lost silently). The `stop`, `wav` and `measure`
  entries carry the identity hash. Another instrument's `stop` entry is reported as such and not dropped by this one's run or stop.
  Another instrument's `wav` entry is never matched, replaced, updated or dropped: a read on this instrument then goes ahead WITHOUT
  recording its own pointers (there is one slot), and says so in its warnings. The `ese` entry carries NO identity (it is written
  before the identity is known): a sync on the other instrument reads its own `*ESE`, which is not the token, and drops the entry,
  saying in its sync notes that it may have been the other instrument's; that instrument then keeps the token in `*ESE` (cosmetic:
  0 was the original on this unit). The `measure` entry is merged regardless of the instrument (report only). Use one lock path per
  instrument.
- **`measure`: what a measurement attempted to switch** (the items, the simple-measurement source and what it was, whether measurement
  was switched on), written BEFORE the first write that changes anything, removed after a restore that reported no problem (with
  `leave_on` too: the items then stay on by the caller's choice). **Report only** (`leftover.measure_left`): items cannot be read back,
  so nothing is repaired from it. An older entry is merged, never replaced; a later measurement that ends cleanly takes the items it
  dealt with off the entry, but not the earlier call's source or enable, which it did not repair. Those go with the clear.
- **TODO-VERIFY, and where the answer lands** (docs/protocol-notes.md): what a scope power cycle does to `*ESE`, the pointers and the
  measurement items; whether `:WAV:STAR?` / `:WAV:POIN?` read back a non-zero page start and a page-sized points value as written (the reply forms
  of the six pointer queries are measured); whether `:MEAS:SIMP:ITEM <x>,OFF` for an item that is
  already off queues an error. Each changes a constant or one documented branch (the forms `leftover.wav_value` accepts, the
  comparison in `Scope._wav_still_ours`, the token match in `_sync_ese`, the item list in `_restore_measure`), not the design: an
  entry that does not match what the scope reads is dropped and the state is taken as found; a reply in a form the validator does
  not accept is not written back at all (the pointer is then left as the read set it, with a note).
- **The rules** (the self-calibration record's, not the settle state's): record before send; only under the scope lock; the whole file
  replaced atomically, fsync-ed and read back, never merged or stamped in place; read without following a symlink and without blocking;
  only a small regular file of this user with one link and well-formed entries counts. The CODE never deletes an entry for its age or
  boot id (a host reboot does not change the scope): each entry carries the wall clock, the sleep-proof monotonic clock and the boot
  id, and its age is the smaller of the two clocks within one boot, the wall clock alone across boots.
- **Where it lives, and what that loses.** The record sits next to the lock, and the default lock path is in the system temp directory
  (`/tmp/sds2354xhd.lock`). The operating system empties that directory: at a reboot, and by its periodic cleaner for files not touched
  for some days (the cleaner exists on this host; its exact rule was not checked). A stop left over a weekend, or across a host reboot,
  can therefore be forgotten. **An absent record means "nothing is known", never "nothing was left".** For a bench where that matters,
  set `SDS2354XHD_LOCK` to a lock file in a directory that is kept (the settle state and the self-calibration record move with it).
- **A wall clock stepped back.** An entry dated more than 5 s ahead of the clock makes the record odd (below). The session that wrote
  an entry never sees its own entry that way (it reads the record with a clock no earlier than its own last write, so it can still
  remove its marker at a clean close). An entry that stays on disk across the step (a stop) is odd for LATER sessions until the clock has
  caught up with it, at most the size of the step; then it reads normally again. Nothing is lost and nothing needs clearing; meanwhile
  the tier below applies. (The object that was open across the step reads an entry dated ahead by less than the step as ok, where a
  fresh one reads it as odd: harmless.)
- **Fail closed: only a file that does not exist means "nothing is recorded".** A file that is there but not clean (corrupt, hard-linked,
  a symlink, a directory, oversized, another user's, dated more than 5 s ahead of the clock) is `record: "odd"`: leftovers are UNKNOWN, nothing is concluded from it, and no session replaces, merges or repairs it. What
  that does, by harm:
  - the driver **does not stop a running acquisition by itself**: a waveform read and a history read of a running acquisition
    are refused, with the way out (`stop_first=true`, or stop it yourself); the same when the record cannot be written (an unwritable
    directory, a write that does not read back). No record, no automatic stop;
  - the session sync and the check after a missed reply **keep the `*ESE` sentinel and go ahead**: the token is a reply nothing else
    can produce, and giving up the stronger sync to protect the value of `*ESE` would trade the session's integrity for a cosmetic
    guarantee. What is lost is said in `sync_info` AND in status (`leftover.ese_not_recorded`): had that exchange been cut off,
    `*ESE` would have stayed at the token with no record to put it back from. So a session always opens, whatever
    `SDS2354XHD_SYNC` says, and the clear below can always be reached;
  - a waveform read and a measurement **go ahead**, with a warning in the result that the pointers, or what the measurement switched,
    could not be recorded (if that call is then cut off, a later session cannot be told);
  - the driver never makes the record unreadable itself: what it is about to write is checked with the reader's own rules and for
    size BEFORE the file is replaced, and a reply that does not fit an entry (too long, not a valid value) is simply not recorded,
    the call following its tier above;
  - everything else works: reads of an acquisition that is already stopped, `stop_first` reads, settings, explicit run and stop;
  - the session still opens (its marker is then not written, and status says so under `leftover.problem`).
- **Clearing is the person's explicit act:** `sds_status(clear_leftover=true)` or `status --clear-leftover` removes the entries (an
  unreadable record included) before the snapshot is taken, and returns what they said (`leftover.cleared.removed`: operation, age,
  trigger mode, process id), because this may be the only time anyone sees them. THE REMOVAL ITSELF sends nothing to the scope; the
  call around it is an ordinary status call (session sync, identity check, the snapshot's queries), so the scope must be answering.
  It is for after someone has looked at the instrument; over MCP the tool is annotated read-only, so the docstring is the only thing
  that tells a model not to pass the flag unasked. A record that cannot be removed (another user's file in a shared sticky directory,
  a directory in its place) is said so with the two ways out: remove that file yourself if you may, or point `SDS2354XHD_LOCK` at a
  lock file in a directory you own and restart the server. On a shared host any local user can put the automatic stop out of action
  this way (the same class as the self-calibration record there); on a single-user bench it does not arise.
- The format stays `"v": 1`: the later entries are new keys, which a process running the first version of the record reads past
  and writes back untouched (it does not call the record odd, and its clear does not remove them).
- `sds_health_check` does not report the record (it stays the minimal latch-recovery path).

## Interrupts (Ctrl-C, `SystemExit`)

An interrupt can land between a USB write and the read of its reply: a command may be half in flight and a reply unread. It is treated like
silence, more strictly:

- **Nothing is written to the scope after it**, by the waveform fetch, the history read, `measure` and the sync exchanges: no pointer
  restore, no `:TRIG:RUN`, no measurement restore (items off, source back, measurement off), no error-queue read, no `*ESE` put-back. The
  restore after a fetch, a history read or a measurement is default-deny: it is sent only once the body has completed or after an ordinary
  error (for the run: one classified as not silence), so an interrupt that lands anywhere (in the classification or in the restore itself
  too) sends nothing more. Ordinary errors keep their restore: `measure` still tries every step, for everything it ATTEMPTED to switch (an
  item or `:MEAS ON` whose write was reported rejected may have taken effect), and also when the failure comes in its setup after `:MEAS ON`
  went out; what could not be put back is added to the error.
- **What may be left changed:** the acquisition stopped (if the driver had stopped it), the `:WAV:` readout pointers, after `measure` the
  items it switched on (they stay on the display), the simple-measurement source and measurement switched on, and `*ESE` at a sync
  token (a value from 32 to 61) if the interrupt fell inside a sentinel exchange, which includes the patient wait after a missed reply. The
  interrupt carries a note listing them. A `KeyboardInterrupt` that reaches the top shows it in the traceback; a `SystemExit` or a killed
  process shows nothing. Durable (the leftover record, above): that the driver stopped the acquisition, and that a session did not end
  cleanly, the pointers, `*ESE` and what a measurement switched. The next status call reports them; the next sync and the next
  waveform read put `*ESE` and the pointers back while the scope still reads what the driver left.
- **The same `Scope` object refuses every further command** (`ScopeError`: "interrupted ... call sync()") until an explicit `sync()` that
  SUCCEEDS, because the unread reply would answer the next query (wrong values, silently). Every method refuses, `health()` included; nothing
  syncs implicitly (one exception, below: `health()` on an object that is also latched); a `sync()` that fails (a transport error, a failing sentinel with the fallback forbidden, a bad `SDS2354XHD_SYNC`)
  leaves the object marked. The mark is set by every driver method that calls the transport, the patient read of the self-calibration
  close-out included. Tests: by syntax tree over every module of the package, no attribute named `transport` is used outside those
  methods; the three other holders of the transport object (the local name in `connect()`, the debug bracket's recorder and the
  recording wrapper's inner transport) are pinned to their present uses by name; and every public method and property of `Scope`,
  found by enumeration, sends nothing on a marked object (those that stop at argument validation are called again with valid ones).
- **If the interrupt fell in the check that follows a missed reply** (the scope had not answered a command and the driver was waiting on its
  sentinel, up to 22 s: the likeliest moment for a Ctrl-C; also a health check or a session sync whose own sentinel had already gone
  unanswered once), no hang is latched, because the verdict never came. The note and the refusal then
  name the unanswered command and say the scope may be hung: look at its screen and front panel first, and if the display is frozen or
  the panel is dead send nothing, no `sync()` and no new session ("if a scope stops answering, stop"). `sync()` writes to the scope.
  A check that ends in an ordinary error instead is reported as that error and leaves no such warning behind.
- **`health()` and the latch:** a health check of a scope latched as not answering lifts the latch for its fresh look and puts it back
  if the check ends without a verdict (an interrupt, an error). An object that is BOTH latched and out of step is the one case where
  `health()` runs the `sync()` itself: `sync()` refuses a latched object and `health()` would refuse a marked one, so after the owner
  has recovered the scope the health check is the way back (library use; the MCP server and the CLI open a new object per call).
- `sync()` discards the unread reply and, if `*ESE` still reads the token that the leftover record holds, puts the recorded original
  back. That holds for this object, for a new session and for another process alike (the original used to be remembered only in
  the interrupted object, and a new session then kept the token for good).
- The MCP server runs the driver in a worker thread, where no interrupt is delivered; for SIGINT and SIGTERM it has its own, cooperative
  path ("Signals", below). This section is about the CLI and library use.

## Signals (SIGINT, SIGTERM)

Handlers exist only in the entry points (`cli.main`, `mcp_server.main`), are installed only in the main thread, are put back when the
entry point ends, and are never installed at import: a program that uses `Scope` as a library keeps its own handlers
(`src/siglent_sds2354xhd/signals.py`). A handler never writes to the scope; it raises in the main thread, or sets a flag and starts the
stop thread. A signal that was ignored (SIG_IGN) when the entry point started, such as SIGINT in a background job of a non-interactive
shell, stays ignored: the entry point does not take it over.

- **CLI:** the first SIGINT or SIGTERM raises `StopRequested` (a `KeyboardInterrupt`) in the main thread, so everything above applies
  unchanged (a Ctrl-C and a SIGTERM now end the same way): nothing more is sent, the object is out of step, the session closes as
  "interrupted" in the leftover record, an acquisition the command had stopped stays stopped and on record. The command prints what it
  left changed and exits with 128 + the signal number (130, 143).
- **MCP server:** the tool call runs in a worker thread that cannot be interrupted, so the handler only records the signal and starts a
  stop thread. The call in flight stops at its next CHECKPOINT: the start of the next request-reply exchange (`Scope._guard`), the top of
  the session sync (so a signal during the lock wait or the USB open stops before the sync writes anything), between the steps of a LAN
  discovery (after the browse, after the name lookup, after a remembered address is dropped), right after the session has opened, and a missed reply (after it
  is noted and before the liveness check is sent), never inside an exchange, so no reply is left unread by the stop itself. The
  confirmation of a write is part of the write's exchange and has no checkpoint: the error-queue read after it, `slow_write`'s `*OPC?`
  wait, and the error-queue read of the panel release (its read-back of the lock is a new exchange, and a checkpoint). It then ends exactly as an interrupted CLI command does (`StopRequested` through the same
  paths; the session is closed and recorded as "interrupted"), and the client is sent an error reply (best effort: the process ends
  right after). The stop thread waits until the tool lock is free, keeps it (no new call opens a session; a call that arrives meanwhile is
  refused with "the server is stopping", sending nothing), and ends the process with 128 + the signal number without waiting for the
  stdin reader thread, which cannot be interrupted (that wait is why the server used to stay alive until its client closed stdin).
- **Idle server:** it exits at once, no session was open and nothing is written.
- **Between two pages of a fetch:** the signal is acted on at the next exchange; the pages already read are lost (the fetch writes its
  file only at the end), the acquisition stays stopped and on record, the `:WAV:` pointers stay as the fetch left them (recorded).
- **After a missed reply:** if the stop was already asked for when the miss is noted, the call stops at once at the checkpoint after it:
  the liveness check (about a dozen commands, two of them `*ESE` writes, tens of seconds of read timeouts on a silent scope) is NOT
  run. (A signal that arrives after the check has started does not stop it: see "Waits that remain long", below.) The Scope ends out of step (this is
  so on the write-confirmation path too), the leftover
  record says the session was "interrupted, reply outstanding" (the scope had not answered a command; whether it still answers was
  not determined), and the interrupt note carries the hang warning (look at the screen first). Without a pending stop nothing changes:
  a scope that stops answering is still checked, latched and reported, and the rule "stop and tell the user" stands.
- **At the last step of a missed reply** (the one `*IDN?` after the error queue read) there is a second checkpoint: a stop asked for
  by then ends the call there, nothing more is sent, and the object ends out of step with "reply outstanding" on record for the
  reply that was missed (the unit had answered the earlier steps).
- **In the middle of an exchange (a pending read):** the read is never cut short. A signal is acted on at the next checkpoint, after the
  read returns or times out: a read's timeout (5 s by default, `PREAMBLE_TIMEOUT_S` 10 s, `SCREENSHOT_TIMEOUT_S` 20 s, `WAVEFORM_TIMEOUT_S` 30 s per page, `SLOW_TIMEOUT_S` 30 s for the `*OPC?` wait after autoset, reset, recall default and a memory-depth change) is the usual
  bound, but not the only one. **Waits that remain long** (the one list; README.md and docs/mcp-tools.md refer to it):
  - the patient read of the self-calibration close-out (up to the calibration deadline, 1800 s by default and up to 3600 s);
  - before a LAN session: the mDNS browse (3 s, waited for at most 5 s) and the name lookups (at least 10 s each for a named host; for the default name, used when the browse finds nothing, 2 s and then at least 10 s again at the connect), then the connect;
  - a read that is itself a patient wait (the session sync's `*IDN?` check on a silent scope, about 22 s);
  - the LAN decode result read (`DECODE_RESULT_LAN_TIMEOUT_S`, 30 s for the result and its sentinel, plus the few state reads before it; one reply took 8.1 s to start): no checkpoint inside it, a stop waits for it, and a concurrent tool call gives up after its 20 s lock wait with the "busy" message;
  - a liveness check that has already started when the signal comes (after a missed reply, on a silent scope): it runs to its end,
    about 45 to 50 s in the offline model (a dozen commands, two `*ESE` writes; a figure from the fake scope, not a property of the
    instrument). The call then ends with the hang report (the server latches) and the session is closed normally, not as
    "interrupted";
  - a call that waits for the cross-process lock: it waits until it gets it or gives up, up to its limit (20 s in the MCP server, 10 s
    in the CLI; no checkpoint in that wait).

  Further signals do not shorten any wait; only SIGKILL ends such a process at once, and the next session then
  finds a record that says "killed or crashed" (for the self-calibration, `asking`: fail closed) and syncs first. Observed once (stage 3, run 3a2, one unit): a SIGINT 1 s into a 5 s wait for a query the scope
  never answers ended the process 4.0 s later. The same holds for the CLI: the Python handler cannot run while libusb is blocked in
  `bulk_read`. The transport is deliberately not changed for this (shorter read slices would change the timing the verified exchanges rely on).
- **During the cleanup:** the cleanup sends nothing (it writes the record and closes the USB interface). A second signal while a stop
  is under way is IGNORED, with a line on stderr naming it, so the cleanup is not skipped; the exit status is the first signal's.
  SIGKILL still ends a stuck process at once and leaves "killed or crashed".
- **Self-calibration:** nothing changes in the calibration's own protocol. In the CLI's quiet period (a sleep loop, no traffic) a signal ends
  the command at once, as Ctrl-C did before; the self-cal record stays in its phase and every session is refused until `self-cal-finish`.
  In the MCP server the quiet period is between two tool calls, so a signal then meets an idle server (exit, record untouched on disk);
  a signal during `sds_self_cal_start` is acted on only before the start command is written (once it is, the call ends without
  another exchange), and during `sds_self_cal_finish` before the close-out `*IDN?` is asked, or after the scope has answered it, at the
  error-queue read (the record has been moved back from `asking` by then, so the next finish may close it out). The close-out's
  write-and-read of that `*IDN?` itself has no checkpoint, and its patient read is not interruptible (above): SIGINT and SIGTERM wait
  for it, only SIGKILL ends the process at once. What a stop in `sds_self_cal_finish` loses, by where it lands: (a) at the error-queue
  read, the calibration is NOT yet closed out and the record is kept: the error says to call `sds_self_cal_finish` again, which is the
  only call that works then (the calibration gate refuses `sds_status` while a record is left, so the stop text does not point at it);
  nothing is lost but time. (b) At the panel-release exchanges (after the record was removed) the calibration IS closed out and must
  not be finished again: the lost items are the call's result (the error-queue content is put in the error's note) and the check of
  the remote lock, so the person at the instrument looks at the screen (a red "Remote" label: `sds_release_panel`; the "Self Cal
  finished" dialog needs a touch), and `sds_status` works again. The protocol itself is unchanged. (From the code and the fake; not exercised on the unit.)
- **Evidence:** the behaviour before this change is from single live runs on one unit (stage 3, 2026-12-08): SIGINT to the CLI exited
  at once with "interrupted" on record; SIGINT to the MCP server mid-fetch did not stop the fetch and the server stayed alive 93.1 s,
  until stdin was closed; SIGTERM and SIGKILL left "killed or crashed" and the acquisition stopped; in every case the next session
  synced first time. The behaviour after this change is tested offline against the fake scope (tests/test_signals.py, real signals to
  real subprocesses) and was observed in the live session of 2026-12-09 (12:07:55-12:08:15, the committed driver, a full-record fetch of a
  STOPPED 2M-point record, MCP stdin left open; observed in the live session, not in the MCP log): MCP server SIGINT -> the error reply was delivered, exit status 130
  about 0.5 s after the signal; MCP server SIGTERM -> 143 after about 0.45 s; CLI SIGINT -> 130 and CLI SIGTERM -> 143 within about 0.01 s. The next session synced by the
  `*ESE` route with an empty error queue, the leftover record showed the interrupted sessions and the `:WAV:` pointers left, the next fetch restored the pointers, and a run then
  read `Arm` (12:08:21) and the liveness check a moment later `Trig'd` (the sessions at 12:08:01 and 12:08:19-12:08:22 are in the log). One unit, one run each; stopped acquisition only (a fetch of a running one is not signalled in these runs).

## The remote lock (front panel and touch screen)

`:SYSTem:REMote?` and `:SYSTem:TOUCh?` are read-only queries that answer, and they appear in `sds_identify` / `sds_status` under `panel`
(with a plain note when the lock is ON: the front panel and touch screen are locked). The only set the driver ever sends is
`:SYSTem:REMote OFF`, through `sds_release_panel` / `release-panel` (and the self-calibration close-out), and only when the lock reads ON; it
reads the value back. `REMote ON` and every `TOUCh` set are refused everywhere, raw paths and live-test mode included.

The lock is NOT released automatically at session close: why it comes on is unknown (see docs/protocol-notes.md). To collect the data,
set `SDS2354XHD_DEBUG_REMOTE=1` (stderr) or to a file path: every session then logs one line `remote-bracket session=<n> open=<state>
close=<state> sent=[<headers>]` (the lock read at open and at close, and the headers sent in between; no serial). It adds two
`:SYSTem:REMote?` queries per session and is skipped while a self-calibration is recorded and in the close-out session.

## Choosing the transport

A selection made before the session, without a command to the instrument: `open_transport` (`transport.py`), `discovery.py`.

- **Modes.** `auto` (the default), `usb`, `lan` (`--transport`, `SDS2354XHD_TRANSPORT`, `connect(mode=...)`). A host (`--host`,
  `SDS2354XHD_HOST`, `connect(host=...)`) means the LAN socket of that host and nothing else; together with `usb` it is refused.
  A port (`--port`, `port=`) applies to a named host and to the default name `SDS2354XHD.local`. It is
  ignored over USB and for a unit found by mDNS, whose announced port is used. With the transport set to `usb` a port other than
  5025 draws a warning that it was ignored; `auto` that takes USB, and a unit found by mDNS, say nothing. The MCP server reads
  `SDS2354XHD_PORT` only together with `SDS2354XHD_HOST`; without a host it is ignored and nothing says so.
  The library reads neither environment variable (only `SDS2354XHD_SERIAL`): the entry points do.
- **Order in `auto`.** USB first. Only if no matching unit is listed on USB is the network used. A unit that is listed and fails to
  open or sync, a listing that fails, and a unit whose serial cannot be read while one is configured are errors: no fall-through.
- **Discovery** sends nothing to the scope's SCPI port: an mDNS browse for `_scpi-raw._tcp` (3 s, waited for at most 5 s;
  SDS2354X HD instances only; the configured serial only), then, only if no SDS2354X HD announced itself, one lookup of
  `SDS2354XHD.local` (2 s; the connect then looks the name up again, with at least 10 s). Of several addresses one unit
  announces, only the first is tried (IPv4 before IPv6). A name lookup keeps the zone of a link-local IPv6 address (not tried on
  such a network); an address given with its zone (`fe80::...%en0`) is used as given.
  Several units seen and no serial: refused and listed, none picked. The limit of that: with no serial the browse ends at 1.5 s
  once a unit has resolved and no other announced instance is still unresolved (otherwise it goes on to 3 s), so a unit
  that first shows itself after 1.5 s is not seen. Unresolved names are asked one after another, up to 0.5 s each, and the 3 s
  limit is checked before each, so about six names that do not resolve use up the 3 s, and a unit listed behind them is then not seen: if it is the only one, nothing is found; if another SDS2354X HD has resolved, that
  one is used and nothing says so. With more than one unit on the network, set the serial. Without it a
  remembered address (below) that passes to another SDS2354X HD is accepted, and a unit that joins later is not noticed.
- **Identity on every path.** The first `*IDN?` of the session must name an SDS2354X HD, with the configured serial if there is
  one, before any tool traffic. On LAN it is the first thing sent; on USB it is the check after the session sync, as before.
- **Remembered endpoint.** A process keeps the last LAN endpoint that answered correctly and uses it without a browse; if it cannot
  be connected to, or is something else, discovery runs once. After any other transport failure of the first exchange (silence,
  the connection closed or reset, a reply that is not a line) it is forgotten and nothing more is tried in that call: the next
  one discovers again. USB is still looked at first on every session.
- **Three failures, three messages:** nothing found on USB or LAN (what was tried, for how long); found on the LAN but the socket
  could not be opened, or was silent (another client may hold it); found but not the wanted unit.
- **The same guards.** The lock is taken before the USB look and held through discovery and the session. Gates, the sync, the hang
  latch and the LAN-only refusals are unchanged. The MCP server's latches are per process, not per transport: after "not
  answering" on one link, plugging in the other does not clear it; `sds_health_check` does.

## The LAN socket (a second way to carry the same bytes)

A LAN session, whether its host was named or discovered ("Choosing the transport"), carries SCPI over the scope's raw TCP socket
(port 5025) instead of USB. What was observed and what the transport does with it: docs/protocol-notes.md, "LAN socket". What this changes and what it does not:

- **Nothing above it changes.** `Scope` and everything over it is the same code: every guard, gate, refusal, status row, allow-list, the session sync, the cursor and
  waveform rules, the hang latch, the leftover record and the signal checkpoints. No command was relaxed or reworded to suit the socket. The commands sent are
  the same text as over USB, with ONE difference: the waveform byte order pointer (`:WAV:BYT`) is not written over LAN when the unit already reports the wanted order, and
  `:WAV:BYT?` is read in the restore (see "A waveform fetch is NOT refused" below). (A test compares the text of about 850 commands from a broad sample of tool calls, over the real USB transport against the fake USB device
  and over the socket against a fake TCP server). The one extra command of a clean LAN session is the `*IDN?` that opens it; after a missed reply a LAN session sends a second token and its `*ESE?` (two more commands), and a `sync()` that began on a suspect stream one `*ESE?` more (the read-back).
- **No change of transport inside a session.** A session is USB or LAN from start to end: a LAN failure is a LAN error, a USB failure is a USB
  error, and the choice is made again only when the next session opens.
- **One lock.** The same lock file as USB is taken before the socket is opened and held until it is closed, so the CLI, the MCP server, USB and LAN cannot be in use on the
  instrument together from one machine. The scope serves ONE TCP client at a time (a second connection is accepted and left waiting, silently): a client on another
  machine is not covered by the lock and shows up as silence (next point).
- **A late reply is kept, not lost.** Over USB a reply whose request timed out is dropped (the transport aborts the request); over a socket it stays in the stream and would answer
  the next read. So the transport sets `stream_suspect` when a reply was owed and did not come in time, when a read was interrupted, and when bytes arrive that no query asked for; the
  liveness sentinel is sent once and waited for in full (never re-sent), and each further stray is waited for as long again, the whole wait ending at twice that budget (a unit that trickles strays does not keep a call alive for ever: the call fails and the LAN connection is closed); and while the flag is set every query and every write first
  sends two different `*ESE` tokens (`*ESE t1`, `*ESE?`, `*ESE t2`, `*ESE?`; the same commands the USB sync sends) and reads until their replies come in a row, t1 then t2, discarding
  everything ahead of them: one stray reply cannot pass for the pair, whatever its value. This assumes that the scope answers in order and that at most one stray is in the stream. Observed live (docs/protocol-notes.md, "LAN socket"): fast queries and a set
  sent behind a pending screenshot render were answered and applied in send order after it (15 of 15 trials for fast queries behind a pending render, 10 of 10 more without one, and 5 of 5 for a set and a query), and no stale byte reached the next connection after a close with a reply pending (5 of 5 and 5 of 5).
  On 2026-12-11 the order behind slow commands other than a screenshot (a timebase change, a measurement value right after one, `*OPC?`, `:WAV:PRE?`, a memory depth change) was also observed: 160 of 160 trials in order; idle connections of 180 s and 600 s survived; 100 connect cycles all answered (docs/protocol-notes.md, "LAN socket, second day"). Still only assumed: the order behind a full-record `:WAV:DATA?` fetch, a render longer than about 2.5 s, and that the delay after such a close is the render and not a general busy state. The follow-up after a missed
  reply keeps its meaning (liveness, error queue to its end, one short `*IDN?`; silence on any step is the hang signature, nothing retried); the readers of the error queue and of the
  `*IDN?` discard strays. A session without an `*ESE` route (`SDS2354XHD_SYNC=idn`, or the route failed in THIS session: over LAN the verdict is per session, a new session tries the route
  again) cannot do this: after a missed reply its next send closes the LAN connection with an error instead, and a fetch that ends there says which restores (the `:WAV:` pointers, the run) were not sent. The
  host name of the LAN address is looked up before the connect timeout starts, in a lookup bounded by the session's timeout, at least 10 s (discovery first tries the default announced name with a 2 s lookup of its own). A `.local` name is asked for its IPv4 addresses first (both families together took 5.0 s on macOS, IPv4 alone 0.0 s). Where a missed reply can occur and what follows is listed in docs/protocol-notes.md, "LAN socket".
- **Identity first, and silence on the first exchange.** The self-calibration gate runs under the lock before anything is sent. The first thing sent is `*IDN?`. The reply must be a Siglent SDS2354X HD, and when a serial is configured
  (`SDS2354XHD_SERIAL` or `--serial`) the serial in the reply must equal it; otherwise the connection is closed and refused (neither serial is shown). That first
  exchange waits at least 5 s whatever the query timeout (after a close with a screenshot render pending, the next connection's first reply came 1.4 s late in 4 trials and 2.4 s late in 1). If it
  gets no reply, the message says: no reply, another network client may hold the scope's SCPI port, or the unit may still be finishing a previous connection's work, or the unit is not answering; the socket is closed and nothing
  is retried. That is not a hang finding (the scope was never seen to answer on that connection), so the `Scope` follow-up does not apply, but the MCP server latches on it
  (as it does on silence at session start over USB) so that no later tool call sends another `*IDN?` to the port; `sds_health_check` is the deliberate way to look again. After a session has answered once, silence
  is the driver's usual rule: a missed reply, then the follow-up exchange; silence on the follow-up too is a hang, the object is latched and nothing more is sent, no retry.
- **No abort over TCP.** A reply that stops half way (nothing for the timeout after it started) or has a shape the transport does not know closes the socket (a half-read stream cannot
  be trusted) and the session is over; nothing reconnects by itself. A plain missing reply leaves the socket open (the probe's unknown query did: the stream stayed in step) and the
  driver's follow-up and sync run as on USB. Signals: the handlers still never write to the scope and the checkpoints are the same; closing the socket is part of closing the session.
- **What is refused over LAN (the refused command itself is not sent):** `sds_decode_result` except for what was observed on 2026-12-11 (bus 1 UART, IIC, SPI, CAN, LIN, Manchester, SENT, I2S, CAN FD, FlexRay; bus 2 UART with parity NONE, IIC, SPI, CAN; one table, `DECODE_RESULT_LAN` in `status.py`): for any other pair (bus 2 LIN, I2S, Manchester, SENT, CAN FD, FlexRay, MIL-STD-1553) the state reads before the result query have gone out and the result query has not. The wait for the sentinel is up to 30 s (one reply took 8104 ms to its first byte). The decode result has line feeds inside it and no length header, and a socket has no end-of-message, so `write`, `query` and `query_bytes` keep refusing its query on a socket (any spelling) and it has ONE named path, `SocketTransport.query_lf_result` (via `Scope.query_lf_result`, accepting only that query): the query and a sentinel `*IDN?` go out in one write from the transport itself, never through `_send` or `query`, so the "no `?` in a write", "one line" and "no `;`" rules are untouched; the result is what comes before the session's own identity line (the reply must END with LF + that line + LF), under the call's total deadline and a 32 KiB cap. Observed 2026-12-11: the LAN reply byte-identical to USB (10 of 10 per case) and the sentinel answered after the complete result in 200 of 200 trials (first run) and 640 of 640 (second run); 14 of 34 case sets ended with a single LF, so the end is found by the sentinel only. The table is enforced in `Scope.query_lf_result` itself, from reads of the unit right before the query (bus and protocol in the table, the protocol's number format, CAN signal CANH, status exactly `Stop`), so `allow_unverified` cannot widen it. Without the sentinel by the deadline, over the cap, or when the peer closes or the read fails mid-reply, the LAN socket is CLOSED at once (an interrupt closes it too and is re-raised as the interrupt) and `DecodeResultIncomplete` (a `ScopeError`, so it does not count toward the MCP "not answering" latch) says the query and the identity query went out, how many bytes had arrived and why; NOTHING is re-aligned after a failed result read (a late result is many rows, and a re-alignment cannot read them), and the next tool call opens a new connection through the normal connect path. A partial result is never returned as complete. STATED LIMIT: a result that ends with the identity line cannot be told from the sentinel (no guard beyond the sentinel being the final bytes). The other pairs (bus 2 LIN, I2S, Manchester, SENT, CAN FD, FlexRay, and 1553) are read over USB until a live run covers them (docs/protocol-notes.md, "Decode results over LAN"). The self-calibration (its close-out is USB only and was never tried over a socket; a calibration cannot be started from a session that could not finish it).
  A waveform fetch is NOT refused: it is the same code as on USB (stop first, the status re-checks) with a LAN branch for the byte order pointer, and it was run over LAN on the instrument on 2026-12-10 (on one stopped capture the BYTE and WORD sample arrays, 5M samples each, were identical over LAN and USB, the unit reporting LSB; the MSB branch was never exercised; docs/protocol-notes.md, "Waveform fetch over LAN"). Over LAN `:WAV:BYT <value>` is written only when the byte order the unit reports differs from the value wanted (the unit answered the same-value write with -200 over the socket and not over USB, in 68 of 70 trials with a pause of 0 to 500 ms before the write and 70 of 70 before a burst, and in 5 of 5 as the first command of a connection, on 2026-12-11, 0 of 20 over USB; `:WAV:BYT MSB` drew -200 too and the read-back stayed LSB, so the MSB branch stays unexercised; the 2026-12-10 pause observation did not reproduce and nothing depends on a pause; cause not established), a write that was sent is read back, and the data is decoded by the order the unit reports. After a non-empty error queue at the pointer restore, on either transport, the pointers are read back (each behind a status read of Stop or FStop) and the warning names the ones that do not read as found; the run goes out only if the LAST status read answered Stop or FStop: a read-back cut short by a running or unknown status (or a missed reply) ends the restore with no run, and the result says what was read, not that the unit is left stopped. The data decode as MSB (when the unit reports MSB) is TODO-VERIFY: it was never observed.
- **Network settings.** Nothing network-related is configurable beyond host, port and timeout. The `:SYSTem:COMMunicate` setters stay refused on every path.
- **The SCPI socket has no authentication and sends plain text.** Anyone who can reach port 5025 can run any SCPI command the scope accepts, bypassing every rule in this file, which only
  binds this driver. Use it on a trusted network only. The unit's address is discovered or is a setting of the caller (`--host`, an environment variable), never in a file of this repository.

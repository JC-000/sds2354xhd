# Safety

An oscilloscope is a measuring instrument, so the risks are to the scope, to
the circuit under test, and to the person at the bench (their settings and
screen). This firmware adds one more: it can hang.

## The hang

On the real unit, cursor value queries (`:CURSor:IXDelta?`, `:CURSor:MITem?`)
sent while cursors were off logged `-200,"Execution error"` and then the whole
SCPI processor stopped answering, `*IDN?` included. The hang is total: the
display froze, the front panel was dead, unplugging USB did not help, and only a
forced power-off recovered it (settings were intact afterwards). USB-level
recovery (abort, device clear, reopen) reported success and did not help. So:

- **Never ask for a computed value of a feature that is off.** The driver
  checks first (the DVM and counter readings also need their *source channel*
  on): `measure` needs the channel on, `:MEAS?` on (or `enable=True`)
  and switches each item on before reading it; `fetch_waveform` needs the
  channel on *before it sends `:WAV:SOUR`* (selecting an off channel and reading
  it switched it on, measured); the DVM and counter readings are only requested
  while the function is on; the trigger's edge fields are only read while the
  type is EDGE; cursors are not offered at all.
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
  silence for the patient check, or a `-200` in the error queue after a missed
  reply (the observed signature: `-200`, then silence). That `Scope` then sends
  nothing more (no retry storm, no timeouts spent). The MCP server latches the
  state (per process: the CLI and other server instances do not see it; set and
  cleared under the server's lock), as it does for two USB transfer failures in
  a row, and every tool fails fast until the owner has forcibly powered the
  scope off and on and `sds_health_check` passes. A setter whose confirming
  error-queue read gets no reply says the setting may or may not have been
  applied.
- Only the cursor case was observed. That the same holds for measurement values,
  DVM/counter readings and edge-trigger queries under another trigger type is an
  assumption, and the checks above are strict on purpose. Whether the scope's own
  state can be inspected after a hang is unknown (it cannot, over SCPI).

## The checks, in the order a request meets them

1. **Argument validation** in the driver, before any byte is sent: enum values,
   positive scales, finite numbers, a channel in 1-4, printable-ASCII labels.
   A bad argument sends nothing.
2. **50 ohm guard.** The 50 ohm input is limited to about 5 Vrms (the 1 Mohm
   input is rated 400 Vpk). `Scope.set_channel(impedance="50")` raises
   `NotAllowed` unless `allow_50_ohm=True`; the MCP tool maps that flag to
   `confirm_50_ohm_source`, which Claude may pass only after the user has
   confirmed what is connected. Raw writes of `IMPedance FIFTy`/`50` are
   refused in every spelling. Going back to 1 Mohm needs no flag.
3. **Confirmation flags** for operations that replace the user's setup:
   `autoset` (3.5 s), `reset` (`*RST`, 8.3 s) and `recall_factory_default` (9.0 s) raise
   `NotConfirmed` without `confirm=True`. Raw `:AUToset` is refused.
4. **Raw policy** (`safety.py`), parsed structurally and default-deny. A raw
   command is split into header mnemonics (letters with an optional numeric
   suffix) and arguments; the decision is made on the parsed form and anything
   that does not parse is refused. One command per call (no `;`, no line breaks,
   at most one leading colon).
   - Queries must match an entry of the allow-list exactly: the short or the long
     form of every mnemonic (no other abbreviation), a numeric suffix only where
     the entry has one and inside its range (`CHANnel1`-`4`, `FUNCtion1`),
     no leading zeros, no arguments. The entries are queries the probe saw
     answered while idle (state and setting queries: acquisition, timebase,
     channel, trigger mode/type/status, waveform pointers, DVM/counter/measure
     state, display, a few system reads). The edge queries and the DVM reading
     are gated: the driver confirms the owning feature is on first. Cursors,
     measurement values and statistics, search/decode/history/mask results and
     lists, counter readings, `:WAV:PRE?`, `:WAV:DATA?` and `:PRIN?` are not on it.
   - Writes must match an entry of the write allow-list the same way: the
     configuration setters the driver itself uses, and nothing else. In
     particular raw writes **cannot touch `:CHANnel<n>:IMPedance` at all** (50 ohm
     goes through `set_channel` with confirmation), nor `:WAVeform:INTerval` and
     `:WAVeform:BYTeorder`, nor autoset, nor any *source* selection (waveform, DVM,
     counter, measurement, trigger): the typed methods check the channel is on first.
     A `?` outside a quoted string in a write (`:TRIG:EDGE:SOUR ?`) is refused as an
     ambiguous query, and so is any character other than printable ASCII, space or
     tab. Also refused: `*RST/*RCL/*SAV/*TST/*CAL/*LRN`,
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
existing file is never replaced over MCP (the CLI has `--overwrite`); a data file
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
- **Second event (measured):** setting a 20-value X/L/H list, `:TRIGger:PATTern:INPut`, on a unit with four
  channels and no logic probe was followed by USB bulk-OUT write timeouts on every later command for a long period,
  while the front panel stayed responsive (see docs/protocol-notes.md; not a confirmed total hang). `:TRIGger:PATTern:INPut` and `:TRIGger:DELay:SOURce` setters are denied in the raw path
  in every spelling and refused by the driver. Reading them is allowed.
- **A query that logs `-200` and gets no reply is not always a hang** (`:FUNCtion1:FILTer:HFRequency?`,
  `:TRIGger:PATTern:LEVel?` without its source argument): treat it as gated, find the argument or mode it
  needs, never retry blind.
- Live-test discipline: check a new setter's syntax against the guide and the shape of its query reply on this
  unit (how many elements it holds); never send list-valued or multi-argument setters whose element count was not
  confirmed; one new setter at a time with an `*IDN?` health check after each first-time command; features in
  their default or off state first.

## Round-6 additions

- **Value and result queries follow the same policy as setters.** `status.CMDS` lists them (`query.*`): cursor values,
  advanced measurement values and statistics, mask counts, search count and event, history frame and time, decode
  results. Until one has been sent to this unit and answered, the tool refuses it (nothing is sent), and the tools that
  read them are not annotated read-only. Their gates (feature on, mode, item on, source channel on) still apply
  once verified.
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
  - `sds_self_cal_finish` is refused until the quiet period (default 900 s, minimum 300 s: the only figure proven on this unit)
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
  - Ctrl-C cannot interrupt the long USB read: stopping means killing the process, and after any stop nothing is sent until
    the owner has confirmed the screen.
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
`:LANGuage` and `:COMMunicate` (network) are refused by the raw path in every spelling and are not settings of any tool
(the system tool offers only the buzzer and the screen saver). The exception is the read-only `:REMote?` / `:TOUCh?` queries and `:REMote OFF` through `sds_release_panel` (see below). Reasons: a reboot or shutdown ends the session and may need
the owner at the bench; `:REMote` and `:TOUCh` lock the front panel; `:NSTorage` and `:COMMunicate` can lock this link out or
reconfigure the network; `:CLOCk` changes the clock source; `:EDUMode` changes the instrument mode; `:PON` the power-on
behaviour; `:LANGuage` the owner's interface language. Tests: `tests/test_safety.py` (raw, long and short forms, with
arguments) and the system-area test.

## What to do when the scope stops answering (one text, `errors.hang_guidance`)

Two states have been observed: (a) display and clock frozen, front panel dead (after cursor value queries with cursors off):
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
neither is refused for it (the memory can still be read). `sds_health_check` does not carry the check. Fetch policy: a multi-page fetch of a running acquisition
in AUTO or NORMal trigger mode stops it and sets it running again (also when the stop itself is reported rejected: it may have taken effect, and a run
that then fails is added to the error), except after silence (a missed reply, a transport error: no `:TRIG:RUN`) or an interrupt (next section); the
history read's stop and run follow the same rule, without the trigger-mode condition; a fetch of a running acquisition within 5 s of a memory-depth change is refused (a precaution, not a finding).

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
  process shows nothing, and nothing durable records it: the next session finds the trigger status `Stop` with no reason given.
- **The same `Scope` object refuses every further command** (`ScopeError`: "interrupted ... call sync()") until an explicit `sync()` that
  SUCCEEDS, because the unread reply would answer the next query (wrong values, silently). Every method refuses, `health()` included; nothing
  syncs implicitly; a `sync()` that fails (a transport error, a failing sentinel with the fallback forbidden, a bad `SDS2354XHD_SYNC`)
  leaves the object marked. The mark is set by every driver method that calls the transport, the patient read of the self-calibration
  close-out included (a test checks that no transport call sits outside them).
- **If the interrupt fell in the check that follows a missed reply** (the scope had not answered a command and the driver was waiting on its
  sentinel, up to 22 s: the likeliest moment for a Ctrl-C), no hang is latched, because the verdict never came. The note and the refusal then
  name the unanswered command and say the scope may be hung: look at its screen and front panel first, and if the display is frozen or
  the panel is dead send nothing, no `sync()` and no new session ("if a scope stops answering, stop"). `sync()` writes to the scope.
- `sync()` discards the unread reply and, if this object's exchange left a token in `*ESE`, puts
  the original back. A new session syncs anyway, but it reads a leftover token as the original and keeps it: the original is then lost (it was 0
  on this unit; `*RST` does not reset `*ESE`).
- The MCP server runs the driver in a worker thread, where no interrupt is delivered; this is about the CLI and library use.

## The remote lock (front panel and touch screen)

`:SYSTem:REMote?` and `:SYSTem:TOUCh?` are read-only queries that answer, and they appear in `sds_identify` / `sds_status` under `panel`
(with a plain note when the lock is ON: the front panel and touch screen are locked). The only set the driver ever sends is
`:SYSTem:REMote OFF`, through `sds_release_panel` / `release-panel` (and the self-calibration close-out), and only when the lock reads ON; it
reads the value back. `REMote ON` and every `TOUCh` set are refused everywhere, raw paths and live-test mode included.

The lock is NOT released automatically at session close: why it comes on is unknown (see docs/protocol-notes.md). To collect the data,
set `SDS2354XHD_DEBUG_REMOTE=1` (stderr) or to a file path: every session then logs one line `remote-bracket session=<n> open=<state>
close=<state> sent=[<headers>]` (the lock read at open and at close, and the headers sent in between; no serial). It adds two
`:SYSTem:REMote?` queries per session and is skipped while a self-calibration is recorded and in the close-out session.

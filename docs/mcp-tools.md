# MCP tools

Server: `sds2354xhd-mcp` (stdio). Install the optional extra
(`uv sync --extra mcp`, or `uv tool install "sds2354xhd[mcp]"`) and register it
with your MCP client, with `SDS2354XHD_SERIAL` set if more than one scope is on
USB. Every tool opens the scope, does its work and releases it. Results are
JSON objects; failures are tool errors with an explanatory message.

Transport: chosen anew for every tool call. By default USB if the scope is there, else the scope discovered on the LAN by mDNS. `SDS2354XHD_TRANSPORT`
(`auto`, `usb`, `lan`) limits the choice; `SDS2354XHD_HOST` (and optionally `SDS2354XHD_PORT`, default 5025) names a host and uses that for every call
(docs/safety.md, "Choosing the transport"). `sds_identify` reports `transport` (`"lan"`, never the address) and `selected_by` (`explicit host`, `auto: usb`,
`auto: lan via mDNS`, `auto: lan via default name`, `explicit usb`, `explicit lan: via ...`); `sds_status` and `sds_health_check` carry the same under `link`. The tools, their guards and refusals are the same on both; over LAN `sds_decode_result` is
read for bus 1 UART, IIC, SPI, CAN, LIN, Manchester, SENT, I2S, CAN FD and FlexRay and bus 2 UART (parity NONE), IIC, SPI and CAN (a sentinel `*IDN?` behind the result query ends it, up to 30 s; observed 2026-12-11 in two runs: 840 of 840 in order, LAN bytes identical to USB) and is refused for every other pair, bus 2 LIN, I2S, Manchester, SENT, CAN FD and FlexRay and MIL-STD-1553 (its state reads go out, never the result query); a failed read closes the LAN connection and the next call reconnects, and the
self-calibration tools (`sds_self_cal_start`, and `sds_self_cal_finish`, which cannot open a LAN session) are refused, and a waveform fetch was run over LAN on
the instrument on 2026-12-10 (on one stopped capture fetched over LAN and then over USB the sample arrays were identical for BYTE width and for WORD width, 5M samples each, the unit reporting LSB; the MSB branch was never exercised). Over LAN `sds_waveform` sends `:WAV:BYT <value>` only when the byte order
the unit reports differs from the one wanted, and reads the order back (docs/safety.md, "The LAN socket"; docs/protocol-notes.md, "LAN socket" and "Waveform fetch over LAN").

Annotations: **RO** read-only, **change** non-destructive state change
(idempotent), **action** non-destructive and not idempotent (this includes the
tools that write files, the value and result readers
(`sds_cursor_values`, `sds_decode_result`, `sds_measure_advanced_values`,
`sds_mask_counts`, `sds_search_results`, `sds_history_frames`; each has been read live on this unit, see "Value queries verified on this unit" below, within the states listed there) and
`sds_raw_query`, which is not read-only because two allow-listed queries change
instrument state (`:SYSTem:ERRor?` pops the error queue, `*ESR?` clears the event status
register); none of this is a manual-approval step in the driver), **destructive** replaces the user's
setup or can do anything.

| Tool | Kind | What it does |
|---|---|---|
| `sds_identify` | RO | Model, serial, firmware, options, transport, and `leftover` (see `sds_status`) |
| `sds_health_check` | RO | Patient `*IDN?` and the error queue; clears the "scope not answering" latch (per process) once they pass |
| `sds_status` | RO | Snapshot of acquisition, timebase, channels, trigger, DVM/counter state, and `leftover`: what the driver knows earlier sessions left changed (`stopped_by_driver`: it stopped the acquisition for a read and never restarted it, nothing is restarted automatically; `previous_session`: a session was killed or interrupted, shown once; `record: "odd"`: the record is unreadable, leftovers unknown, and the driver will not stop a running acquisition by itself; `wav_pointers_left`, `ese_left`: a cut-off read or sync left the `:WAV:` pointers or `*ESE` changed, and the next waveform read or sync puts the recorded originals back if the scope still reads what was left; `measure_left`: items, source or the enable a cut-off measurement may have left on, report only). `clear_leftover=true` removes the entries first and returns what they said; the removal itself sends nothing to the scope (the status queries follow as usual). This tool never changes the scope, but it does rewrite that local file: with the flag, and without it when it marks `previous_session` shown or drops a stop entry whose acquisition no longer reads stopped. The driver cannot see the front panel, and the record sits in the system temp directory by default: absent means nothing known, not nothing left |
| `sds_errors` | action | Read and clear the error queue |
| `sds_control` | action | `run`, `stop`, `single`, `force` (AUTO/NORMal put back afterwards) |
| `sds_trigger_status` | RO | Trigger status, optionally waiting until stopped or triggered |
| `sds_autoset` | destructive | Autoset; needs `confirm=true` |
| `sds_set_channel` | change | Any channel setting; 50 ohm needs `confirm_50_ohm_source`; switching off the edge trigger source is refused (change the trigger source first) |
| `sds_set_timebase` | change | Scale, delay, reference, zoom window |
| `sds_set_acquisition` | change | Type, memory depth, interpolation, sequence |
| `sds_set_trigger` | change | Edge trigger: mode, source, level, slope, coupling, hold-off. The tool sends `:TRIG:EDGE:HOLD TIME` with a hold-off time (the mode becomes TIME); `holdoff=0` sends `:TRIG:EDGE:HOLD OFF`, which switched it back (observed twice, one unit); with `holdoff` the result has `holdoff_mode_before`, `holdoff_mode` and, for a time above zero, a note |
| `sds_trigger_config` | change | Read or change the settings of any trigger type (22 types incl. serial triggers); only the active type's fields are read; only verified setters can be sent |
| `sds_decode_state` | RO | Serial decode state per bus (settings only while a bus is on) |
| `sds_decode` | change | Configure a decode bus (on/off, protocol, format, settings, list view D1/D2/OFF); the fields of all eleven protocols on bus 1 and on bus 2 (except the CAN FD nominal baud on bus 2), bus 2 on/off and its protocol; protocol, format and settings only with decode ON and that bus ON (read after the call's own switches); unverified setters and values are refused |
| `sds_decode_result` | action | Decoded frames of bus 1 (parsed for UART, IIC, SPI, LIN, CAN, I2S, Manchester, SENT, and CAN FD and FlexRay in HEX) and of bus 2 (UART in HEX with parity NONE, IIC, SPI, CAN in HEX), raw text kept; carries a warning when an IIC result looks cut by the screen edge or a CAN FD or FlexRay reply has no closing `;` (a cut result of the other protocols cannot be detected from the reply); refused unless decode, the bus and its source channels are on and the acquisition is stopped (with decode off the unit answers an empty table, `i2c,address,data;`: the tool reports decode as off instead) |
| `sds_math` | change | Math function F1-F4; all 22 `operation` values on F1 to F4, the fields set on 2026-12-09 and 2026-12-10 (F1: generic fields under ADD, operation-specific fields under their operation; F2-F4: `source1`, `source2`, `position`, the FFT and filter fields); what is read depends on the operation in force (`invert` only under ADD, SUBTract, MULTiply, DIVision); operator-specific fields only while the function is on and has that operation |
| `sds_measure_setup` | change | Measurement mode, thresholds (the triple of the active threshold type; the unit logs -108 and applies it: the error is drained and reported), gate, strategy, style; mode, strategy, base/top and the triples only with measurement OFF (base/top only under strategy MANual) |
| `sds_search` | change | Search on/off, mode and mode settings (`settings.mode_settings`; the mode and its settings only with search ON, read after the call's own switch; the slope in SLOPe/INTerval and the polarity in PULSe/RUNT read back inverted: mapped, with `raw_readback`) |
| `sds_mask_test` | change | Mask test configuration |
| `sds_history` | change | History on/off, play, interval (read only while on) |
| `sds_display` | change | Persistence (`OFF`, `1S`, `5S`, `30S`, `INFinite`: the suffix is required), backlight, grid, intensity, transparency, colour grade, menu |
| `sds_system` | change | Buzzer and screen saver only |
| `sds_digital` | change | Digital channel configuration (no logic probe on this unit) |
| `sds_counter_settings` / `sds_dvm_settings` | change | Counter (totalizer, statistics, level) and DVM (hold, alarm, auto range) extras; read only while on; the totalizer fields and `totalizer_reset` (the bare command) only with the counter ON in TOTalizer mode |
| `sds_acquisition_extras` | change | Acquire mode (YT, XY, ROLL: the result gives the timebase before and after, ROLL forces 50 ms/div) and memory management; sample rate and resolution (reads `16Bits`) are read-only |
| `sds_measure_advanced` | change | Advanced measurement items (verified: items 3 and 4, the fifteen types PKPK MAX MIN AMPL TOP BASE MEAN RMS FREQ PER RISE FALL PWID NWID DUTY, source1 C1 and C2, on/off, with statistics on or off; by extension, never sent: items 1, 2, 5-12 and source1 C3/C4; other types and `source2` are refused as unverified), statistics on/off and reset (measurement on, mode ADVanced; a reset only with statistics already on); `reach` = `enter`/`leave` switches measurement on and the mode to ADVanced and back, alone in the call, from the one state the 2026-12-10 run observed |
| `sds_measure_advanced_values` | action | Item values and statistics; the item is listed under `skipped` while measurement is off (the unit answers a meaningless 0, no hang); refused unless mode ADVanced, the item and its source channel are on |
| `sds_cursors` | change | Cursor state and setup; on/off, mode and axis, sources and positions, each only in the mode where it was observed (see Cursors); needs cursors on |
| `sds_cursor_values` | action | Cursor values: `x1`, `x2`, `xdel`, `ixdel`, `source1` in each of the five observed modes, `y1`/`y2`/`ydel` where the unit answers them, `source2` in TRACk and MEASure only; refused unless cursors are on, the mode is one of the five and source 1 is on. The driver reads `:CURSor?` before every cursor value query and sends nothing unless it answers ON (no confirmation). Never sends `MITem?` (every send hung the unit: four single sends, three with cursors off and one on); `SOURce2?` is not sent in the MANual modes (one unit, 2026-12-09) |
| `sds_reference` | change | Reference waveforms A-D: read, scale, position, label, save a channel into one |
| `sds_mask_counts` / `sds_mask_create` | action / change | Pass/fail counts as three integers plus the raw text (mask test and source on); create the mask from the trace (`sds_mask_create`: exactly the margins 0.50,0.50 that were sent, mask test on; no read-back exists, so the result says it was sent, not verified by read-back) |
| `sds_search_results` | action | Event count and central event; search and source on |
| `sds_history_frames` | action | Current frame, select a frame, acquisition timestamp; history on |
| `sds_save_setup` / `sds_recall_setup` | destructive | Internal setup slots 1-10; `confirm=true` |
| `sds_save_waveform` | destructive | Save a channel to `local/<name>.<bin|csv|ref>` in internal storage only; `confirm=true` |
| `sds_clock` / `sds_set_clock` | RO / change | Read the scope clock; set it to this computer's local time |
| `sds_release_panel` | change | If the remote lock reads ON (front panel and touch screen dead, red "Remote" label), send `:SYSTem:REMote OFF`, read it back, report. Never sends REMote ON or a touch setting. Releasing the lock does not revive a dead acquisition, nor prevent it after a running fetch (observed, docs/protocol-notes.md). `sds_identify` and `sds_status` show the state under `panel` |
| (all) `acquiring` | - | `sds_status` reports `acquiring: true / false / "unknown"` with a plain note; `sds_measure` flags its values (`settled: false`) and `sds_waveform` returns `acquiring` and `live_data` at the top level. `true` only if the counter rose; `false` only if it stayed at 0 while running in AUTO at a fast timebase; everything else (including a flat non-zero counter, which may be a cap) is "unknown". Cost: a wait of 0.3 to 3 s the first time (cached 15 s); `check_acquisition=false` or `--no-acquisition-check` skips it. `sds_health_check` does not carry it. `sds_waveform` of a running acquisition in AUTO or NORMal mode stops it first and sets it running again, whatever the page count (never after a missed reply, a transport error or an interrupt such as Ctrl-C in the CLI: it is then left stopped; nor when the pointer restore could not be confirmed or its read-back met a status that is not Stop/FStop: the result says whether it runs is not known, or that it is left as the unit has it; a restore step that fails after an error is appended to the error text in brackets); other running states are refused (see "Waveforms"); the verdict can be up to 15 s stale |
| `sds_self_cal_start` | destructive | START self-calibration and return at once; `confirm=true` and `inputs_disconnected=true`; every channel must read 1 MOhm and the error queue be empty; writes the calibration record (its own file next to the lock) first, so every other tool refuses until it is closed out (for processes using the same `SDS2354XHD_LOCK`) |
| `sds_self_cal_finish` | action | After the quiet period (default 900 s; refused earlier without opening USB): one `*IDN?`, one patient read (the reply must be this unit's identity), the error queue, then removes the record, then reads the remote lock and, if it is ON, sends `:SYSTem:REMote OFF`. Completion is inferred, the status query is never used. `clear=true` with `owner_checked_screen=true` is ONLY for the person at the instrument after looking at the screen: it sends nothing, works while the server is latched, and is refused before the deadline |
| `sds_clear_sweeps` | action | Clear persistence and averaging |
| `sds_wavegen` | destructive | SDG-style generator: state, basic wave (limited to 5 Vpp), output on needs `confirm_output_load` |
| `sds_measure` | change | Simple-mode measurements of a channel that is on. No flag to pass: if measurement is switched off (the unit then answers "The number of measurements is zero", it does not hang) the tool switches it on for the read and off again, and says so: `measurement_switched_on` (true if it was off), `measurement_left_on`, `items_switched_on` (every item the call commanded on, whether or not it was on before: items cannot be read), and a note that says which part, if any, could not be switched off again (an item, or measurement itself). Items are switched off again unless `leave_on`; with `leave_on` everything the call switched on stays on, measurement itself included if the call switched it on (`measurement_left_on` true, and the note says so). The old `enable` parameter was removed (owner's decision, 2026-12-09); a caller that still passes it is not refused, the value is ignored (checked against the installed `mcp` version). When this call switched measurement on and a value reply is "The number of measurements is zero" (observed 2026-12-11, LAN and USB alike, within about 18 ms of `:MEAS ON`), the tool asks again every 0.1 s, one budget of 15 rounds per call (1.5 s of sleeping; the longest wait seen was 0.746 s), and returns `null_requeries`, `null_waited_s` and a note built from the final values (an item still without a number is listed), only when a null was seen; at the bound the null is returned as read with a note; nothing is retried when measurement was already on |
| `sds_dvm` | change | Read or change the digital voltmeter (`value` is null while it is off, and a note says so when the source channel is off; `:DVM:CURRent?` with the DVM off answered 0.00E+00, no hang) |
| `sds_counter` | change | Read or change the frequency counter (same rule; `:COUNter:CURRent?` with it off answered 0.00E+00). A counter this call switches ON is waited for: in two switch-ons on the live unit it read 0.0 at once and 0.3 s later, and 0.0 at once and 1000.0 about 2.3 s later (2026-12-09), so the tool polls up to 2.5 s, reports `settled_after_s`, and says in `note` if the value is still 0.0 (it may not have settled). A counter that was already on is not waited for |
| `sds_screenshot` | action | Screen as image content; optional save to a new file in the data directory (`path`; an existing file is never replaced: choose another path or omit it, checked before anything is sent). With `return_image=false` and no `path` it saves to a new timestamped file and returns `saved_to` |
| `sds_waveform` | action | Waveform of a channel that is on, to a new file (an existing data file or `.json` is refused before anything is sent; never replaced over MCP) plus statistics and optional preview. A running AUTO/NORMal acquisition is stopped for the read and set running again (any page count; `notes` say so and whether the acquisition restarted); `stop_first=true` leaves it stopped; any other running state, sequence mode ON while running, or a status the driver does not know is refused before anything is sent |
| `sds_raw_query` | action | One query from the allow-list; reply cut at 8000 characters |
| `sds_raw_write` | destructive | One command from the write allow-list |
| `sds_reset` | destructive | `*RST`; needs `confirm=true` |
| `sds_recall_default` | destructive | Factory default; needs `confirm=true` |

Setters return the value read back from the scope, so clipping or an ignored
request is visible.

## Waveforms

`sds_waveform` never returns samples. It saves `<name>.csv` (columns
`time_s,volts`) or `<name>.npy` (raw sample codes, `int8` for BYTE and `int16`
for WORD, loadable with `numpy.load`) plus `<name>.csv.json` / `<name>.npy.json` with the scaling
(`volts = code * volts_per_code + volts_offset`, `time = t0_s + index * dt_s`),
statistics and the decoded preamble. The reply has the file paths, point count,
sample rate, min/max/mean/rms/peak-to-peak in volts, warnings (for example a
scope that returned fewer points than asked) and, with `preview_points`, a thin
`[time, volts]` list. CSV is limited to 5 million points (refused before
anything is read; use `npy`). Files are written only inside `SDS2354XHD_DATA_DIR`
(default a `sds2354xhd` directory under the system temp directory); relative
paths are taken inside it, anything else is refused, and an existing file is
never replaced over MCP (there is no `overwrite` argument; the error says to choose another path or omit it, and it is raised before anything is sent to the scope, for the
data file and for its `.json`).

**No waveform command goes to an acquisition that does not read stopped at that moment.** On one unit (one firmware, one signal, one timebase, 2026-12-09) a waveform fetch of a RUNNING acquisition
left the unit unable to acquire after the next stop and run, until a power cycle (4 of 4; docs/protocol-notes.md, "Dead acquisition"). So `sds_waveform` reads the
trigger status first and fails closed (an empty, garbled or unknown status is refused): already stopped (`Stop`/`FStop`) it reads and leaves it stopped; running in AUTO or
NORMal mode it stops the acquisition, confirms by a status read that it is stopped, reads, and sets it running again (any page count; the result's `notes` say so, and in AUTO
whether the acquisition reached `Auto`/`Trig'd` within 2 s, or a warning that it has not been seen to restart (`Arm`); the restore and the run go out only if a status read right
before them reads stopped, and never after a missed reply, a transport error or an interrupt: it is then left stopped; nor when the pointer restore's confirmation or read-back did not end on a status of Stop or FStop: the result says so); any other running state (SINGle armed, forced trigger, roll), or sequence mode ON while running (untested), is refused before anything
waveform-related is sent: stop it (`stop_first=true`, or `sds_control stop`) or wait for the single to complete. The status is read again before `:WAV:MAXP?`, the pointer settings, `:WAV:PRE?`,
every data page and the restore after the last page; if it no longer reads stopped the read is abandoned there (nothing more is sent, no run). `sds_raw_query`/`sds_raw_write` read the status themselves before any `WAVeform:` command and
refuse unless it reads stopped. **What a read of a running acquisition costs:** the acquisition restarts (the counter and any averaging start over, and in NORMal there is a blind window for
the length of the read, 6 to 7 s for 4M points); to read several times from one frozen record use `stop_first=true`, then `sds_control run` yourself afterwards. The driver's own stop, read and run in one call was run on the unit on 2026-12-09 (a 20k-point and a full-record fetch of a running
acquisition, each one call: stopped, read, run; the status read `Trig'd` after the run and the remote lock stayed off). The old 5 s refusal after a memory-depth change
is gone. BYTE data are scaled at `code_per_div / 256` codes per division
from the real descriptor (30 at the default), WORD (never read from the
instrument yet) at the descriptor's figure.

## Adding a tool

Add a driver method with a validation step, a setter that goes through
`Scope.write` (which drains the error queue), and a readback; then an
`@mcp.tool` in `mcp_server.py` that calls it through `_run`. Add the fake's
entry in `tests/fake_scope.py` (queries the probe saw answered; unknown ones
stay silent), make the driver confirm the owning feature is on before asking
for any value (and model the hang in the fake if the query could hang), add the
tool to `tests/test_wedge.py`'s sweep, and mark anything the probe did not
verify `TODO-VERIFY`, with a line in `docs/protocol-notes.md`.

## Cursors and the raw tools

`sds_cursors` and `sds_cursor_values` are the cursor tools. `sds_raw_query` allows only
the cursor state queries (`:CURSor?`, `TAGStyle?`, `XREFerence?`, `YREFerence?`, which
answered with cursors off). Every cursor value query (`MODE`, `SOURce1/2`, `X1/X2/XDELta`,
`Y1/Y2/YDELta`, ...) is refused on the raw path like any query never seen answered, and
`:CURSor:IXDelta?` and `:CURSor:MITem?` are refused by name. A single `:CURSor:MITem?` hung the
scope every time it was sent (five of five: four single sends, cursors off three times, cursors on once; plus the
2026-12-07 sequence), so no path ever sends it, typed or raw, in any cursor state. `sds_cursor_values` (typed) sends the others only after
`Scope.query` has read `:CURSor?` in the same session and it answered exactly ON (with cursors off those queries get no reply and an
execution error, `-200`, and the unit stays alive: the check avoids the timeout and the error in the queue; it does not prevent a hang); there is no
flag that skips the check, and nobody has to approve anything. With cursors on, the mode and source 1 and X1, X2, X delta and 1/delta
answered in each of the five modes `MANual,X`, `MANual,Y`, `MANual,XY`, `TRACk` and `MEASure` (one unit, 2026-12-09 15:20), so
`sds_cursor_values` reads those (`x1`, `x2`, `xdel`, `ixdel`) in all five; `y1`, `y2` and `ydel` are numbers in the four modes where the unit
answered them (in TRACk and MEASure they are the trace values at the cursors) and null with a note in `MANual,X` (the unit answers `***`).
In MEASure mode x1 and x2 read 0 and `xdel` has more digits (the result says so). `:CURSor:SOURce2` is silent in the three MANual
modes (no reply and `-200`, the unit alive, seven queries and two sets; the driver calls it `NotApplicableNow`, not a hang) and answers in TRACk and MEASure, so
`sds_cursors` and `sds_cursor_values` read `source2` in those two modes only and it is null with a note in the MANual modes. A mode that is none of the
five is refused. The cursor setters work in the modes where they were observed and are refused (`unverified`, nothing sent) elsewhere:
`enabled` in any state; `mode` MANual with axis X, Y or XY, TRACk, and MEASure (set with measurement OFF only; refused with measurement on);
`source1` in `MANual,XY` and `TRACk` (C1 and C2; other channels that are on by extension); `source2` in `TRACk` only (in a MANual mode the tool says that the unit
answers -200 and does nothing); `y1`/`y2` in `MANual,XY` only; `x1`/`x2` in `MANual,X` and `MANual,XY`, and `x1` only in `TRACk`. The mode a
setting is judged on is the one in the same call, else the one read (cursors must be on); with the switch-on in the same call and no mode given, an X position the
mode does not allow is skipped (`positions_set` false, with a note).
Labels (`sds_set_channel` `label`, `sds_reference` `label_text`) are printable ASCII without `;`,
`?`, `'` or `"`: the driver refuses them with nothing sent, because whether the firmware treats
those inside a quoted string as separators or queries was never tested and must not be. File names
for saving are limited to letters, digits, `-` and `_`. Every write with a `?` anywhere in it is
refused, quoted or not.
`sds_raw_query` takes only the exact allow-listed state queries (no arguments, a
timeout of at least one second); `sds_raw_write` only the driver's own configuration
setters, never impedance, autoset, waveform interval or byte order. See
[safety.md](safety.md).

## When a tool says the scope is not answering

Stop. Do not retry or try other commands. The hang freezes the display and the
front panel, a USB unplug does not help, and only a forced power-off recovers it.
Every tool then fails fast (the latch is per server process) until the owner has
done that and `sds_health_check` passes.

A different message is not the hang signature: "no reply to ...; the unit logged an execution error (-200) and then answered a
liveness query, the error queue ... and a second liveness query. That is what was observed, not a cause" (`NotApplicableNow`). The unit
answered what followed, nothing is latched, and the session is usable; the caller decides what to do. On this unit the same has been seen
when the query does not exist in the current state (a feature that is off, a mode or operation without the field, history off) and once on
a unit that was still starting up: if it was just powered on, wait and try again. Report what was asked and what happened.
`sds_health_check` afterwards is clean. A real hang is silence on any step of the follow-up (the message says
"the follow-up got no reply either" or "not answering").

`sds_measure` results carry `restore_problems` (what could not be put back),
`partial_restore` and `items_left_on`; check them. When the call fails, what could not be
put back is appended to the error text in brackets. After an interrupt (Ctrl-C in the CLI or
in library use, or a SIGINT/SIGTERM to the CLI or to the MCP server, see "Signals" below) nothing is restored: the items, the source
and the enable are left as they were (docs/safety.md, "Interrupts"). `sds_dvm`/`sds_counter` refuse a
source channel that is off.

## Signals (SIGINT, SIGTERM)

`sds2354xhd-mcp` ends in order on SIGINT or SIGTERM (docs/safety.md, "Signals"): the tool call in flight is abandoned at its next
checkpoint between two exchanges with the scope: the start of the next exchange, the top of the session sync (a signal during the lock
wait or the USB open stops before anything is written) and a missed reply (the liveness check is not run; the record then says
"interrupted, reply outstanding" and the scope may be hung: look at its screen first). A pending read is never cut short, so the stop
waits for it (usually at most its timeout). Other waits remain long, all listed in docs/safety.md ("Signals", "Waits that remain
long"): the self-calibration close-out read (up to the calibration deadline), a liveness check that had already started when the signal
came (it runs to its end, about 45 to 50 s in the offline model; the call then ends with the hang report and the session is closed
normally, not as "interrupted"), and a call waiting for the cross-process lock (up to its 20 s limit). A second
signal does not shorten any wait, only SIGKILL does (the next session then finds "killed or crashed" and syncs first). The
session is closed and recorded as "interrupted" (nothing more is sent: an acquisition the call had stopped stays stopped, and
`sds_status` says so under `leftover`), the client gets an error reply for that call (best effort), the tool lock is kept so no further
call opens a session, and the process exits with 128 + the signal number WITHOUT waiting for the client to close stdin. An idle server
exits at once. A second signal while this is under way is ignored (a line on stderr says so). SIGKILL cannot be handled. The server
answers a call that arrives after the signal with "the server is stopping" and sends nothing.

## Setter status

Tools built on the spec tables (`sds_trigger_config`, `sds_decode`, ...) read freely but send only setters that
were verified live on this unit. The per-setter table is [surface-status.md](surface-status.md), generated from
`src/siglent_sds2354xhd/status.py`. The two list-valued trigger setters (`:TRIGger:PATTern:INPut`, which hung the instrument, and `:TRIGger:DELay:SOURce`, which takes the same list and was never sent as a set) are never sent.

## Results of setters: `applied`

Tools built on the settings engine return the value read back for every setting plus `applied` (and `applied_detail` per setting). A setting is `applied: true` only when
the read-back is what was asked, compared in the unit's own spelling: numbers to three significant digits (either rounding of a tie), text without case, quotes and a
trailing `bps` (`9600` reads `9600bps`, `EQUAL` reads `EQUal`, `10K` reads `10k`), lists and triples element by element, decode thresholds within half a 1/60 V storage step
(seen at 1 V/div, 0.41 reads 0.417). `applied: false` means it is not: the read-back still shows the OLD value (this firmware silently ignores a setting in the current
state: feature off, wrong mode, or a text setter it ignores) AND a value the unit clipped, clamped, coerced or put somewhere else (an interval `tupper` below the stored
`tlower` reads back clamped). `applied: null` means the read-back cannot tell (no read-back; one that does not parse; a threshold within half a step of the value that was
already there, where a write and no write look the same), and the call's top-level `applied` is then never `true`: it is `false` if any setting is false, else `null` if any is
null. A `notes` entry says why. Settings marked `verified_same_value` in [surface-status.md](surface-status.md) were verified only by writing back the value
they already had; a new value carries a caution in `notes` on its first use. Values read while a feature is off may not be the ones in force when it is on (a search
slope read RISing with search off and FALLing with search on), so features that are off are not read beyond their on/off state and mode.

## Value queries verified on this unit (exactly these)

- `sds_measure_advanced_values`: any item that is on, one analog source that is on, no second source, mode ADVanced, measurement on, and an item **type** that was observed answering
  (PKPK, OVSP, MAX, MIN, AMPL, TOP, BASE, MEAN, RMS, FREQ, PER, RISE, FALL, PWID, NWID, DUTY); statistics: **all six kinds** (CURRent, MEAN, MAXimum, MINimum, STDev, COUNt) with statistics on,
  asked for after a 2 s settle wait. Values were read on items 1-5 (item 5: the value and all six statistics, 2026-12-10 11:47): **items 6-12 are allowed by extension, never queried**. With statistics off only **P1 MEAN** is asked, with P1 on and of type PKPK (read, not assumed)
  (the unit answered the text `OFF`, observed once: reported as `statistics_off` with null values, not as a number). A value or statistic answered with `****` (not measurable on the current
  signal, observed once) is null with a note. Other types and items with a second source are refused as unverified.
- `sds_measure_advanced` (setters): **the fifteen types above except OVSP, source1 C1 and C2, item on/off, statistics on/off and reset**, with measurement on and mode ADVanced, the item setters observed with statistics
  on and off (2026-12-09 13:57). **Items 1, 2 and 5-12 were set on 2026-12-10** (type FREQ, source1 C2 and on/off, each read back); **by extension, never sent: source1 C3 and C4 (any of C1-C4 that is on).** A reset only with statistics already on
  and not in the same call as a statistics switch; other types (OVSP and ALL were only read), `source2` and the style are refused as unverified with nothing sent.
  `reach` (`enter` or `leave`, alone in its call) gets to and from the state these setters need (measurement ON, mode ADVanced), each step sent only in a state it was observed in (2026-12-09 and 2026-12-10).
  It reads `:MEAS?` and `:MEAS:MODE?` first. **`enter`**: from OFF+SIMPle it sends `:MEASure ON`, reads `:MEAS?` (must be ON), sends `:MEASure:MODE ADVanced`, reads `:MEAS:MODE?` (must be ADVanced); from
  ON+SIMPle (measurement left on, or a unit that ignored the mode step) only the mode step; ON+ADVanced is already there (nothing sent). **`leave`**: from ON+ADVanced it sends `:MEASure:MODE SIMPle`, reads it,
  sends `:MEASure OFF`, reads it; from ON+SIMPle only `:MEASure OFF`; from OFF+ADVanced only `:MEASure:MODE SIMPle`; OFF+SIMPle is already there. Every other start (`enter` from OFF+ADVanced, a mode that
  reads neither SIMPle nor ADVanced) is refused with nothing written. A step that does not read back as sent stops the sequence; the error says what was written, in order, and what the unit then reads. No
  state of the two switches is left that no tool can leave. The run read once after each pair (before and after), the tool reads after every step. Statistics were not read or set in the run.
- Setters verified on 2026-12-09 13:38 and 13:57 (one unit; through the driver's own methods at 13:38, spellings are the driver's): `sds_trigger_config` pulse `source` and `tlower` (`tlower` is sent only under limit INNer,
  GREATerthan or OUTer, all observed applied; the tool reads the limit itself just before; under OUTer it was not applied at 13:57:04 (accepted without error, when the upper limit had not been set first) and applied at 15:22:06 with `tupper` set first: in one call the tool sends `tupper` first, reads `tlower` back and says so if it was not applied; under LESSthan it is refused because it was never sent; numeric
  values other than 1.8e-4 and 1.5E-04 are by extension), slope `source`
  (sources C1-C4 that are on; C3 and C4 by extension), UART `ttype` (RX and TX); `sds_math` `source1` on function 1 with the function on, allowed when the operation in force (read by the driver just before) is ADD or FFT (C3 and C4 by extension; other operations and functions 2-4 are refused);
  the math `operation` setter takes all 22 values of the guide on F1 (all were set and read back, 2026-12-09);
  `sds_decode` `list_view` D1 and OFF with decode and bus 1 on, also after this call's own `:DEC ON` and `:DEC:BUS1 ON` (stated extension; D2 and any other state refused). `sds_math` refuses settings while the function is off (the unit ignores them) and reads by operation in force (function on): operation, source1, source2, position, scale, label and label text under every operation, `invert` only under ADD,
  SUBTract, MULTiply and DIVision (`:FUNCtion1:INVert?` got no reply and -200 under the other 18, the unit alive, 2026-12-09: listed in `not_read` with a note), the fft_* fields under FFT and, under FILTer, filter_type, filter_lfrequency and
  filter_hfrequency (the last answers only under BPASs and BREJect and is not read otherwise); with the function off only ADD reads the generic fields and any other operation reads the operation alone. Each operation keeps its own source1.
  `fft_autoset` NORMal (the only value sent) changes the span, the centre frequency and the reference level: the result says so (the filter and FFT setters were all set with new values; `fft_unit` Vrms and DBVrms only).
- `sds_search_results`: the event **count** in **EDGE** mode, and with `include_event` the event index, verified with the acquisition **stopped**. It is refused while the acquisition runs and the
  tool does not stop it: **the user must stop the acquisition first** (`sds_control stop`).
- `sds_history_frames`: frame and time with history on and the acquisition **stopped**; the driver stops a running acquisition first and sets it running again (never after a missed reply, a transport error or an interrupt: it is then left stopped). The time
  reply (`HH: MM: SS. uuuuuu`, spaces inside) is validated strictly and returned as `time` (`HH:MM:SS.uuuuuu`) and `time_raw`. Selecting a frame (1, 24 and 48 were set) is verified;
  a read-back that differs from the request is reported in `notes`. `sds_history` `enabled` (ON stops the acquisition, OFF resumes it; the result carries a note saying so and no stop record is kept) is verified; `play` (FORWards, BACKWards, PAUSe, history on) is verified: playback runs to the last or first frame within about 0.3 s, so the read-back may already be PAUSe (the result says so).
- `sds_mask_counts`: the count with the mask test **on** (observed with operate off and on): `counts` is `{fail, pass, total}` as integers and `raw` the unit's text
  `FAIL,n,PASS,n,TOTAL,n`; another shape comes back raw with a note. `sds_mask_test` `operate` is verified only with the mask test already on (the tool checks that the mask test is on but **cannot tell whether a mask exists**; one existed in the observation); mask creation was sent once with margins 0.50,0.50 and has no read-back; only those margins are allowed. `sds_mask_test` `type` takes ANY_IN and ALL_IN, `source`, `idisplay`, `function_buzzer` and `function_sof` work with the mask test on (and are refused with it off, where the unit ignored them); `function_cof` (-200) and `function_fth` (accepted, not applied) stay refused.
- `sds_decode_result`: bus **1** (bus 2: see the end of this entry), decode and the bus on, the protocol selected, every source channel on, the acquisition **stopped** (the tool does not stop it: **the user must stop the acquisition first**), in the
  number format seen for the protocol (2026-12-09, one unit, real frames): **UART** in **ASCii** (an error shows as `Parity Err`), **IIC, SPI, LIN, CAN, I2S and Manchester and SENT** in **HEX**. The raw text is kept in `result`; the
  parsed records appear under `uart`, `iic`, `spi`, `lin`, `can`, `iis`, `manchester` or `sent` only when the reply has the observed shape and these neighbours (CAN fields 2-4 and 8 and the trailing text any token, SENT sync/state/id any value of the column's form, Manchester words of any width, LIN parity 0 or 1 and two or more data bytes; anything else, for example an IIC read transaction or a NACK, comes back raw
  with a note). Fields whose meaning was not worked out are returned by position (`unexplained_fields` and `trailing_text` of a CAN record; LIN `parity` and SENT `sync` keep their header names, meaning unknown). For CAN the signal type is read and returned as `can_signal`
  (`CANH` = dominant HIGH on the wire, `CANL` = dominant LOW): with the wrong one the unit returns garbage of the same shape, which the tool returns raw with a note (a reply with id 0x000, length 0, no data and ack `no`, or a length that does not match the data). **Truncation**: the whole frame must be inside the acquired screen. An IIC result without its closing `;`
  (the cut one was the address only) sets `frame_cut_suspected` and a `warnings` entry; for CAN (the `1,0x7F` after a complete record is not shown to be a cut frame), UART, SPI and I2S no cut reply was ever seen and the
  complete LIN, Manchester and SENT replies end without `;`, so for those a cut result **cannot be detected** from the reply (put the whole frame on the screen). Other formats, MIL-STD-1553 and a running
  acquisition are refused as unverified (1553 was not tried).
  **CAN FD and FlexRay** (bus 1 only, **HEX**, 2026-12-10, one unit; frames from a bit-banged ESP32 generator checked offline, no external reference vector; protocol-notes, "The 2026-12-10 CAN FD and FlexRay results"): the same state (decode ON, bus 1 ON, the protocol selected, source on, acquisition stopped). The full row seen is parsed under `canfd` (one record: id, length, data, CRC as received, ack text, cells 2 to 5 and 9 by position in `unexplained_fields`, the line `1,0x7F` as `trailing_text`) or `flexray` (one frame: `indicator` as the five digits seen, `id`, `pl` and `payload_words`, `hcrc`, `cyc`, `data`, `fcrc`). **A CRC in the result is not a CRC check**: a wrong CAN FD CRC, FlexRay header CRC and FlexRay frame CRC were each shown as received with nothing marking them, and every result of these two protocols carries a note saying so. Rows that are not the full row (cells blank or missing, which came back at 500 us/div where a new capture at 10 to 50 us/div decoded fully) and the constant garbage record of CAN FD frames with bit-rate switching that did not decode (`0x123,0,1,1,1,0x40,0xFF`) come back raw with a note, not as a frame; a row with no closing `;` sets `frame_cut_suspected` (a frame cut by the screen edge came back so; so did partial rows of frames that were fully on the screen: the flag says the reply is incomplete, not why). **Timebases that decoded**: FlexRay 5 Mbit/s at 10 us/div (frame 24 to 35 us); CAN FD at nominal 100 kbit/s without BRS at 500 us/div; CAN FD with BRS at nominal 1 Mbit/s with data 2 Mbit/s and 5 Mbit/s at 50 us/div (data 5 Mbit/s only with the switch near the middle of the BRS bit; none decoded at nominal 100 kbit/s with data 5 Mbit/s; open, see protocol-notes). FlexRay was run at 5 Mbit/s only and the tool has no FlexRay channel A/B field. **Bus 2 for CAN FD and FlexRay was never read and is refused.**
  **Bus 2** (2026-12-10 13:00-13:03, one unit, real frames from an ESP32; evidence in protocol-notes, "The 2026-12-10 bus 2 results and search limit pairs"): the same state with bus 2 (decode ON, bus 2 ON, the protocol selected on bus 2, every source channel on, the acquisition stopped) for **UART in HEX with parity NONE** (read right before; 19200 baud, 8 data bits, one stop bit), **IIC, SPI and CAN in HEX**. The IIC, SPI and CAN replies were the same text as bus 1 on the same capture and use the same parsers; the UART HEX reply has the layout of the ASCii one with `0xNN` tokens, parsed into `uart.rx` and `uart.tx` as the tokens (an error text in HEX was never seen: such a reply comes back raw with a note). Every other protocol and number format on bus 2 (UART in ASCii, BINary or DECimal, UART with another parity, LIN, I2S, Manchester, SENT, IIC/SPI/CAN in other formats) is refused with the result not queried; **bus 1 UART in HEX stays refused** (never read there). Two observations on bus 2, **no cause claimed**: a read with the acquisition RUNNING gave the same text as the read after the stop (UART, once), and a read with bus 2 OFF (decode on, bus 1 on) still returned the full UART table, not an empty one (once). The tool keeps both gates: it still requires the acquisition stopped, and it refuses with the bus off, because that reply is stale (the unit's retained result, not a live read) and says nothing about the bus.
- Not verified as readings: the mask count and decode result with the feature off (the unit answers the stale counts and an empty table, 2026-12-09 15:08; the tools report the feature as off instead), cursor values in a mode that is none of the five.

## Decode: a side effect on the thresholds

Switching decode, a bus and the UART protocol on rewrote the decode thresholds of bus 1 from 0.2 V to 0.041 V on an open input; switching back did not undo it. The IIC
thresholds returned to 0.2 V after a factory default, the **UART thresholds stayed at 0.041 V**, and **no verified setter restored them while decode was off** (the decode threshold setters are
ignored while decode is off). Since 2026-12-09 the UART `rxthreshold` and `txthreshold` of **bus 1** are verified with decode on (set to 1.65 V, one unit): setting the rx
threshold also changed the tx threshold there (both sources were C1), and `sds_decode` says so in a note. Decode and math verification covers bus 1 and F1 only.

## Measurements after a change, acquisition settling, and other fixes from the function check

- **Settle state is shared and fail-safe.** Every tool call and CLI run opens its own session, so "a setting was changed moments ago" is kept in a small state file next to the
  lock (`<lock path>.state`). The lock path is normalised in one place and used by both the lock and the state file: a relative `SDS2354XHD_LOCK` becomes an absolute path (relative to the directory the process ran in when it first used it: later `chdir()`s do not move it; `~` is expanded), an empty one means the default. It is written (mkstemp, fsync, atomic rename) and read (non-blocking, no
  symlinks, regular files owned by the user, size-capped) only while a session holds the lock. A MISSING file means "no known change"; anything else wrong with it (unreadable,
  not a regular file, wrong owner, corrupt, NaN, dated more than 5 s ahead of the clock, hard-linked, oversized) counts as "a change may have just happened", and a change that could not be written is still
  remembered by the process that made it (the write is retried three times, then stamped into an existing state file in place so other processes still see it; if nothing can be written
  the change stays in that process's memory only: that is the one case where another process can under-wait, and the writing process itself heals it at its next measurement or change). **Changes made at the front panel are invisible to the driver:** `settled` reflects only changes made through this driver.
  Every driver write marks a change (one choke point), except `*CLS`, the waveform readout pointers and the driver's own measurement plumbing.
- `sds_measure` returns `invalid`, `implausible`, `settled`, `evidence` and `notes`. Within 10 s of the last known change it waits out a 1.5 s settle time, reads twice 0.4 s apart and
  reports `settled: true` only if the values changed between the reads and at least 1.5 s have passed since the change; 10 s or more after the last known change, or with no change on
  record, a single read is `settled: true`. In every case voltage-type values must fit the current screen range (a stale 17 mV reading at 2 mV/div does not): otherwise they are listed in
  `implausible` as possibly stale and `settled` is false. Identical values, error text or a stopped acquisition give `settled: false` with the note that **this firmware's
  measurement readout can lag for several seconds after a range change; read again in a few seconds**. The acquisition counter is not used (on a healthy unit that has run for a while it reads flat at a non-zero value (it climbs after a restart), 9644 at 1 us/div and 1964 at 5 us/div, so it does not say which acquisition it counts; docs/protocol-notes.md, "Dead acquisition").
- `sds_set_acquisition`: the memory depth is checked against the channels that are on (the error names the allowed set); the result carries `settled` (rate and points agree
  with depth and timebase) and `coerced` (ERES: 0.5, 1.0, 2.0 and 3.0 were accepted as asked (2.5 was also tried in the first live session), 4.0 was coerced to 3.0 at 2 GSa/s; 1.5 and 3.5 were never tried).
  `sds_waveform` refuses to size pages from unsettled values within 5 s of a change (also across sessions) and has `notes` (informational) apart from `warnings`.
- `sds_set_timebase` reports `coerced` when a request is beyond the limit the scale already sits at. `sds_dvm` waits 2.5 s after a change (`settled_after_s`). `sds_counter`
  returns `below_range: true` (value null) when the counter reads 1.0. `sds_waveform` right after run then stop says the record was cleared.

## When the settle state is unusable

The settle state (`<lock path>.state`) is advisory. If it cannot be relied on (a write failed earlier in this process, its directory is not writable, or the file is not a regular
file of yours, for example owned by another user, corrupt, oversized, hard-linked or dated more than 5 s ahead of the clock) no measurement is called `settled`: the result says why and how to recover. **To recover:**
remove the state file if you own its directory, or set `SDS2354XHD_LOCK` to a lock file in a directory you own (the state file lives next to it), **then restart the MCP server** (a running process cannot have its environment changed from outside). A transient failure (a briefly read-only directory, a full disk) clears itself: the failure is remembered per state path and dropped by the next successful write to that path, and the driver retries the lost write itself while it holds the lock. With the CLI (one process per
call) an unwritable location means every measurement is unsettled for that reason. The settle memory is process-wide (shared by every session in a process). The state is only
updated while the scope lock is held (the driver asserts it): that is why updates need no further locking, and a lost update between two processes cannot happen while one holds the
lock. `sds_measure` also returns `off_screen_or_stale`: voltage values that do not fit the current screen range, which may be legitimately off screen or stale after a range change;
the number is always returned as read.

## Self-calibration: the record and its recovery

The calibration record is `<lock path>.selfcal` (not the settle state): present = a calibration may be running and every other tool and
CLI run that uses the same lock path refuses; absent = no calibration. A file that is there but unreadable also refuses (fail closed).
Recovery: the person at the instrument looks at the screen, then `sds_self_cal_finish(clear=true, owner_checked_screen=true)` (CLI
`self-cal-finish --clear --owner-checked-screen`), which is refused before the deadline and works even while the server is latched; then
`sds_health_check`. Deleting the settle state file (see the settle-state recovery above) does not touch the record.
A close-out (`sds_self_cal_finish`) that was interrupted or killed after it began asking the scope leaves the record in phase `asking`:
every later finish refuses and sends nothing (no second `*IDN?`), and the recovery is the same one, after the deadline.

## The leftover record

`<lock path>.leftover` (docs/safety.md, "The leftover record") is where the driver notes, before it does it, that it is stopping the
acquisition for a `sds_waveform` of a running acquisition or `sds_history_frames`, and that a session is open. `sds_status` and `sds_identify` report
what is found there under `leftover`. Absent = nothing recorded. Unreadable (`record: "odd"`) = unknown: those two tools then refuse to
stop a running acquisition by themselves (use `stop_first=true`, or `sds_control stop` first) until `sds_status(clear_leftover=true)`
(CLI `status --clear-leftover`) has removed it; if it cannot be removed the result names the file and the `SDS2354XHD_LOCK` way out. A third file next
to the lock, separate from the settle state and the calibration record: deleting one does not touch the others.
It also holds the `:WAV:` pointers as found (written before a waveform read changes them), the `*ESE` original (before the sync
writes its token) and what `sds_measure` is about to switch. `sds_waveform` notes say when it restored the pointers from the record or
dropped a record that no longer matched the scope; `sds_identify` / `sds_health_check` `sync.notes` say the same for `*ESE`. When
the record cannot be written, `sds_waveform` adds a warning and `sds_measure` a note and both go ahead; the session sync goes ahead
too and `sds_status` shows `leftover.ese_not_recorded`. A pointer reply that is not a valid pointer value (and a source that is not
C1..C4) is never written back: `sds_waveform` notes say which pointer was left as the read set it. A pointer restore that the scope
rejected is reported in `warnings` with the error codes.

## The 2026-12-09 sweep: what the tools can now do, and the limits (one unit, five probe runs, about 3,400 single commands, nothing hung)

Evidence and times: [protocol-notes.md](protocol-notes.md), "The 2026-12-09 probe sweep"; the per-setter table: [surface-status.md](surface-status.md). Allowed by extension in this sweep, and
nothing else: channel sources C1-C4 that are on (two channels were set); numeric values over the range the driver validates (one new value was set and read back); item numbers of the same
kind (two were set). Enum-like values are NOT generalised: a value that was not set and read back is refused with nothing sent ("unverified"), and the status table lists the allowed values.

- **`sds_trigger_config`**: all fields of the edge, pulse, slope, window, interval, dropout, runt, pattern (not `input`, not `tupper`), qualified, nedge, delay (not `source`), setup/hold, IIC, SPI,
  UART, LIN, CAN, FlexRay, CAN FD, I2S (not `dsource`) and SENT triggers that were set (SPI `data` as any list of eight values, each 0, 1 or X, comma separated and always sent with upper-case X; list index 0 is the first bit on the wire, MSB first on the bus that was tested; 22 patterns fired only on their match byte on 2026-12-10; with the SPI type selected and DLENgth 8: the tool refuses before any write when the call gives a dlength other than 8, selects the SPI type without dlength 8, or (type already SPI, no dlength in the call) the unit reads DLENgth other than 8; it reads the type and DLENgth again just before the data, and a refusal at that point says what the call already sent; there is no read-back; the I2S trigger value is offset by one bit from the decode word and the SENT trigger did not fire on a signal that decodes: both open), with the limits below. EDGE `impedance` (50 ohm) is not marked. The unit answers `-200` to a type's settings unless
  that type is selected, so a different `type` is selected first (the result says so; the previous type is not restored). Time limits: qualified, pattern and delay `tlower` only under limit GREATerthan,
  qualified and delay `tupper` only under LESSthan (2026-12-10: also the interval `tupper` and `tlower` under INNer, the runt and setup/hold `tupper` under LESSthan and their `tlower` under GREATerthan; see the 2026-12-10 entry) (the tool reads the limit in force, or takes the `limit` of the same call, written and read back first); the pulse trigger keeps its own rule. Qualified
  `esource`/`qsource` and setup/hold `dsource`/`csource` must differ (an equal source is accepted by the unit and ignored): refused before sending, and a move that would pass through an equal pair writes
  the partner first (a swap needs a third source). Slope `coupling` takes AC and DC only; FlexRay `condition` TSS and FRAMe, `frame_repetition` 1 and 2, `frame_compare` ANY and EQUal, `baud`
  `5Mbps` and `10Mbps`; CAN FD `bauddata` `5Mbps` and `10Mbps`, `baudnominal` `100kbps` (the only value written on the trigger; the DECODE setter took more, see `sds_decode`), `condition` ID and STARt, `ftype` CAN and BOTH; I2S `avariant` LJ and I2S, `condition` MUTE and DATA.
- **`sds_cursors`, `sds_cursor_values`**: see "Cursors and the raw tools" above.
- **`sds_math`**: see the math paragraph above and the 2026-12-10 entry below: all 22 operations on F1 to F4, F2-F4 on/off and the fields listed there, per-operation reads, `fft_unit` Vrms/DBVrms, `fft_autoset` NORMal,
  filter frequencies (`filter_lfrequency` only under filter type LPASs, `filter_hfrequency` only under BPASs, the type read just before, never in a call that also changes the type, the operation or the function switch), `fft_mode` MAXHold/NORMal, `fft_points` 1M/2M.
  `fft_load`, `fft_reset`, `fft_search_mon`, `diff_dx`, `label_text` and, on F2-F4, `scale`, `invert`, `label`, `fft_autoset` and the operation-specific fields stay refused (the F1 fields `invert`, `position`, `scale`, `source2`, `label` and the operation-specific ones are listed in the 2026-12-10 entry below).
- **`sds_search`**: `settings={"mode": ..., "mode_settings": {...}}`; the mode and its settings are sent only with search ON, read after the call's own switch (a call that switches search OFF and gives a mode or settings is refused with nothing sent; after the mode write the mode is read back and the settings go out only against it); limit LESSthan, GREATerthan, INNer and OUTer, time fields under all four (the lower limit under INNer and OUTer only with `tupper` in the same call; the upper limit goes first; the stored partner limit is read before the first write too and a `tupper` that is not above the stored `tlower` is refused with nothing written, because the unit clamps an upper limit below the stored lower one. **Search INTerval** (2026-12-10 13:03-13:04, see "The 2026-12-10 bus 2 results and search limit pairs" below): the unit stores a separate lower/upper pair for each limit mode and writing the limit mode swaps in that mode's pair, so with BOTH limits in the call under INNer or OUTer the tool writes the call's limit mode (if it changes it) or the search mode first, reads the pair stored for the mode then in force, and writes `tupper` first when it is above the stored `tlower`, otherwise `tlower` first (a down move; `tupper` only if `tlower` read back as asked), so no state in between has the upper limit at or below the lower one; this makes `mode` INTerval + `limit` INNer or OUTer + both limits work in ONE call. With ONE time limit the call is still refused before any write when it changes the search mode or switches search on, or changes the limit mode (the stored partner of the new mode cannot be read before the write): two calls work, the mode or limit first, then the limit value. Under LESSthan and GREATerthan the two limits are independent (no ordering). For the other search modes (SLOPe, PULSe, RUNT) nothing changed: `tupper` first only, a pair that would need `tlower` first is refused with nothing written (lower the limits in steps that were observed, limit GREATerthan with `tlower`, then INNer or OUTer with `tupper`); judged before any write when the call or the unit's limit says so, a `mode` equal to the one in force counts as no change; a call that really changes the mode or switches search on and has a time field that needs the limit or the stored partner limit under INNer or OUTer is refused with nothing sent: change the mode in one call, the time limits in the next), edge slope RISing and FALLing, `copy` FROMtrigger (see the 2026-12-10 entry). For these four fields the read-back is interpreted through the inversion: the requested value in force is applied (a same-value write too, with a note), an unchanged read-back showing the other value is NOT applied; the raw read-back stays in `raw_readback`.
- **`sds_mask_test`, `sds_mask_create`**: see the mask paragraph above; **`sds_history`**: `play` with history on. Mask creation stays limited to the margins 0.50,0.50 that were sent: the command has no read-back (no query shows the mask, and the counts moved only after operate ON), so a numeric range cannot be extended from it.
- **`sds_decode`**: see its description. Protocol selection, number format and protocol settings are sent only with decode ON and that bus ON (read by the driver after the call's own `decode_enabled` and `enabled` writes and read again once they were applied); `decode_enabled=false` cannot be combined with them; bus 2 does not need bus 1 ON (since 2026-12-10: bus 2 was set with bus 1 OFF). UART `baud` takes 19200 and 9600, `stop` 2 and 1. The decode RESULT is read by `sds_decode_result` (see above). The CAN `signal` setting takes `CANH` and `CANL` (bus 1, decode and bus on, CAN selected; the unit answered -224 to RX, TX and differential values).
- **`sds_display`**: persistence needs its suffix; **`sds_acquisition_extras`**: `mode`; **`sds_measure_setup`**: top/base strategy (MIN, MAX, HISTogram; base and top only under strategy MANual, read just before or read back after the same call's strategy write), `mode`, the threshold triples (not in the call that changes `threshold_type`), `style` M1/M2 (`style` is sent through `sds_measure_advanced`'s `settings`). Mode, strategy, base/top, the threshold triples and the style were set with measurement OFF only: they are sent only with measurement read OFF just before.
- **`sds_counter` / `sds_dvm`**: the reading lags a mode or source change by about 2 s, so the tool waits (counter modes FREQuency, PERiod, TOTalizer). The totalizer fields and `totalizer_reset` are sent only with the counter ON and mode TOTalizer, both read just before, and not in a call that also switches the counter or changes its mode; `totalizer_reset: true` sends exactly the bare `:COUNter:TOTalizer:RESet` observed once (no argument, no read-back).
- **Per-channel levels**: `sds_trigger_config` pattern and delay `level` (`C<n>,<volts>`) are sent for channel C1 only (the only channel ever set); other channels are refused as unverified.
- Not covered by the sweep and still refused: reference scale, position and label setters (headers are `REFA` to `REFD`), advanced-measurement `source2`, other item types, search count outside EDGE mode, decode
  results for MIL-STD-1553 and for bus 2 except the four pairs of the 2026-12-10 bus 2 run (see `sds_decode_result`; FlexRay and CAN FD only on bus 1), `fft_load`, `fft_reset`, memory depths above 10M, display `hidemenu` and `clear`.

## The 2026-12-10 sweeps: what the tools can now do, and the limits (one unit, four runs, nothing hung)

Evidence and states: docs/protocol-notes.md, "The 2026-12-10 probe sweeps". Each newly allowed setter is allowed only in the state it was observed in; every gate reads the unit's state itself right before sending, after the call's own switches have been read back, and a refusal sends nothing (or says exactly what was already sent).

- **`sds_trigger_config`, settings that had only a same-value write**: the new-value rows of the video, window, interval, dropout, runt, qualified, nedge, setup/hold, IIC, SPI, UART, LIN and CAN triggers (list in protocol-notes). The type is selected first and the result says so. Text-like fields take only the values that were set and read back, and they are sent in the spelling observed, never as typed (`state_dly,high` goes out as `STATE_DLY,HIGH`): SPI `cstype` CS and NCS, UART `baud` 9600 and 19200 (a bare number; the unit answers `9600bps`) and `stop` 1 and 2, LIN `baud` `9600bps` and `19200bps` (the decode LIN baud takes the bare numbers on bus 1 and the `bps` form on bus 2), CAN `baud` `100kbps` and `50kbps`, qualified `type` `STATE_DLY,LOW` and `STATE_DLY,HIGH`. Sources: C3 was set (found C1), other channels that are on by extension. The SPI `clksource` was not in the run and keeps its same-value status.
- **Hold-off count and time** (window, interval, dropout, runt, nedge): `hldevent` only with the hold-off mode read as EVENts and `hldtime` only with TIME, read just before (a `holdoff` in the same call is written and read back first; a `holdoff` or `limit` in the call that does not fit the field refuses the whole call before anything is sent). The pulse, slope and edge hold-off fields are as before. The limit and hold-off mode the call does not give are read before the FIRST write of the call, the type write included (a stored field of a type that is not selected reads back at what it held, 2026-12-09 part 2), so a refusal sends nothing; a refusal that can only come after a write (the mode read back after this call's own write of it) names every write that went out, in order. When the call changes a source and also writes a hold-off count or time or a time limit (the gated fields), the source is written and read back before the limit and hold-off writes (whether the hold-off or limit is kept per source was never read).
- **Per-source levels and the interval limits**: the level fields of the interval, runt and dropout triggers belong to the SELECTED source (2026-12-10 live check: the new source read its own stored levels; a level written before the source change stayed on the old source), so in a call that changes both the source goes first and the level is sent only if the source reads back as asked (else the level is null, not sent, with a note); no other group was seen to do this and every other tool writes in spec order. The interval `tupper` under INNer read back clamped to 1.01E-4 when the stored `tlower` was 1E-4 and `tupper` 5E-5 was written (2026-12-10 11:26:26), so a single `tupper` or `tlower` is refused, with nothing sent, when it would not keep the upper limit above the stored partner (equal values too); with both limits in one call the stored pair is read first and `tupper` goes first when it is above the stored `tlower`, otherwise `tlower` first (both orders applied on 2026-12-09, 15:22:52 and 15:23:27).
- **Time limits** are gated on the limit mode read just before: interval `tupper` and `tlower` under INNer; runt and setup/hold `tupper` under LESSthan and `tlower` under GREATerthan; qualified `tupper` under LESSthan and `tlower` under GREATerthan. The lower limit of runt, qualified and setup/hold under LESSthan is refused (the unit accepted it and left the value unchanged). The upper limit is sent before the lower one.
- **Qualified sources**: an edge source equal to the qualifier source is refused before sending (the unit ignores it); the qualifier source may be set equal to the edge source (two observations). Setup/hold refuses an equal source in both directions.
- **UART TX threshold**: 5.0 V applied; 5.9 V is accepted by the unit and not applied, so the result reports it as not applied. **Threshold read-backs**: DECODE thresholds were seen stored in steps of about 1/60 V (with every channel that was on at 1 V/div), so a decode threshold read back within HALF a step (0.0083 V plus half a unit of the read-back's third digit; every observed offset was 0.0067 V, and a neighbouring step is not the request) is compared with that tolerance only while every channel that is on reads 1 V/div (read when a difference needs it); the result reports the value asked and the value the scope reports, without naming a cause, and a decode threshold written within half a step of the value already there is reported as not decidable (`applied` null, and the call's own `applied` is then null, never true). Trigger thresholds and every other number are compared exactly (no trigger threshold was seen off the step). The UART `txthreshold` 5.9 result says it was accepted and left unchanged, cause not established.
- **`sds_math`, 2026-12-10**: F1 under operation ADD (read just before; anything else refused with nothing sent): `invert`, `position`, `source2`, `label`, and `scale` from 5E4 to 1E5 only (2E5 was accepted by the unit and read back unchanged on F1, F2, F3 and F4). F1 operation-specific fields under their operation, read back in the result: `average_num` 4 or 16 (8 answered -224), `integrate_gate`, `integrate_offset`, `eres_bits` 1.0 or 0.5 only (sent as `1.0` or `0.5`), `interpolate_coef` 2 or 5, `maxhold_sweeps`, `minhold_sweeps`. F2 to F4 with the function ON (read back on F2-F4: the generic fields under ADD, the FFT fields without `fft_hscale` and `fft_load`, the filter fields; nothing else is queried there): all 22 operations, `source1`, `source2`, `position` under ADD (`source1` under ADD only), the 15 FFT fields under FFT and `filter_type`, `filter_lfrequency` (under LPASs), `filter_hfrequency` (under BPASs) under FILTer; on F2-F4 `fft_search` OFF/PEAK, `fft_window` HAMMing/HANNing and `filter_type` LPASs/HPASs/BPASs only. Still refused: `diff_dx` (5 and 2 accepted and unchanged), `label_text` (unquoted text answered -200; the one quoted string that was sent by accident and accepted does not lift the rule that `quote()` refuses quotes and nothing sends quoted text), `fft_reset` (accepted, nothing observable), `fft_load`, `fft_search_mon`, and F2-F4 `scale`, `invert`, `label`, `fft_autoset` and the operation-specific fields (never applied there).
- **`sds_search`, 2026-12-10**: the SLOPe, PULSe, INTerval and RUNT modes with search ON: source, levels, limit (all four values) and the time fields under GREATerthan, INNer and OUTer as well as LESSthan, upper limit first (INNer and OUTer were never read back as values in the run); the lower limit under INNer or OUTer is refused unless `tupper` is in the same call and above it, and is sent only after `tupper` was written alone and read back as applied (search INTerval with both limits: see the 2026-12-10 13:03 run in the `sds_search` entry above, `tlower` first for a down move). Slope (SLOPe, INTerval) and polarity (PULSe, RUNT) read back inverted in all four modes, as on 2026-12-09 (mapped, raw value kept). Raising `llevel` above the upper level drags the upper level along (observed in SLOPe: `LLEVel 0.3` with both levels 0 left HLEVel at 0.3 and writing LLEVel back did not undo it): the result carries a note when the upper level moved without being written. `copy`: `FROMtrigger` only, alone in its call, with search ON, mode EDGE, trigger type EDGE, the trigger source equal to the search source and both slopes RISing, read just before; it changes the search EDGE level (observed twice in that state: 0 to 1.65 V, the trigger level, search source and slope unchanged; the trigger slope was not read in the run), has no read-back and the result reports the search source, slope and level before and after and the trigger source and slope. `TOTRigger` and `CANCel` were never sent.
- **`sds_measure_advanced`, 2026-12-10**: items 1, 2 and 5 to 12: type FREQ, source1 C2 and enable were each set and read back (measurement ON, mode ADVanced), sent in the long form `:MEASure:ADVanced:P<n>:TYPE`, `:SOURce1`, `:P<n> ON|OFF`. The result reads back the items the call touched. Items 5 to 12 had source1 `***` (none); that value cannot be written back (`SOURce1 ***` answers -101), so after a source was set they read C2 (the items are off). Types other than the fifteen and a second source are refused as before (OVSP and ALL were written back as restores in the run and are not added).
- **`sds_decode` on bus 2**: the twelve protocol selections and the fields the run set (every field of the protocols of the tool except the CAN FD nominal baud) with decode ON, bus 2 ON and the protocol selected, bus 1 not gated (the run had it OFF; the 2026-12-09 bus 2 switch had it ON). Number format `BINary` and `HEX` only, UART parity `NONE` and `ODD` only, LIN baud also in the `19200bps` form; CAN FD `bauddata` on bus 2 takes `5Mbps` and `10Mbps` only. The bus 2 decode RESULT was read in a later run (see `sds_decode_result`: UART HEX with parity NONE, IIC, SPI, CAN HEX). Everything else about decode is as before.
- **`sds_decode`, CAN FD baud values, 2026-12-10 (bus 1, decode ON, bus 1 ON, CAN FD selected, each set and read back equal, values sent exactly as written here with their unit token)**: `baudnominal` `100kbps`, `1Mbps`, `250kbps`, `50kbps`, `25kbps`, `10kbps` (bus 1 only); `bauddata` `5Mbps`, `10Mbps`, `2Mbps`, `500kbps`, `1Mbps`, `8Mbps`. The nominal `500kbps` was refused by the unit with `-224` (the value stayed `50kbps`) and is never sent; the earlier statement that only `100kbps` works was wrong. `bauddata` `CUSTom` and any other value were not tried and are refused.

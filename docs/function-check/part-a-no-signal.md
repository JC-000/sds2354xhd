# Function check, part A: nothing connected to the inputs

Unit: Siglent SDS2354X HD, no options reported. The unit arrived in a damaged
shipping box. This part covers what can be checked remotely with all four
inputs and all outputs open. Part B (a signal is needed) is planned at the end.

This file is the summary. The full per-range tables are in the appendix.

Two runs are reported. The main text and the first appendix describe the run of
2026-12-07, before any self-calibration. The unit was self-calibrated that
evening, and the analog checks were repeated on 2026-12-08: see "Re-run after
self-calibration" and the second appendix. Statements in the main text that the
re-run changes carry a note pointing there. Later the same day (2026-12-08) two
follow-up measurements were made on the warm unit, a repeat of the offset steps
and a second self-calibration: see "Follow-ups on 2026-12-08". They cover only
the offset-step slopes (at 2, 5 and 10 V/div), not the rest of part A.

Note added 2026-12-26: what this record says the driver does or does not do (in the anomalies list too) describes the driver on the
days of these runs. It has changed since: `docs/protocol-notes.md`, "Live check of the function-check fixes" and later sections.

## Method

- Everything went through the typed driver methods, one operation at a time,
  with the error queue checked after every setter. No raw passthrough, no
  50 ohm, no self-calibration or self-test, no cursors, generator, file
  save/recall or network commands. About 6 400 driver operations were logged;
  the stop rule (hang error, USB write timeout or silence) never triggered.
- Start and end state: factory default (the end snapshot equals the baseline).
- Analog checks: one channel on at a time, 1 Mohm, DC, full bandwidth, probe
  1X, offset 0, edge trigger AUTO, 20 us/div at 2 GSa/s (400 000 points per
  record), WORD-width waveform fetch.
- Analysis on the raw 16-bit codes with the descriptor scaling: rms about the
  record mean, mean, pk-pk, code histogram, periodogram, autocorrelation.
  "LSB" is one 12-bit ADC code, 1/480 division.
- Spec numbers are from the SDS2000X HD datasheet revision EN01A as quoted in
  `docs/research/prior-art-and-scpi-surface.md`. They are typical values under
  different conditions (the 65 uV noise figure is 50 ohm, 1 mV/div), so the
  comparisons are approximate. Full scale for the offset-accuracy formula is
  taken as 8 divisions.
- Two complete 14-step sweeps per channel (pass A, then pass B after the other
  tests) separate channel differences from run-to-run variation.

## Headline

No fault found with the inputs open. All four channels behave alike over the
full vertical range and in every coupling, bandwidth, invert and offset
setting, channel combination, acquisition type and trigger test.

- Noise at the sensitive ranges is 62-72 uV rms at 0.5-5 mV/div, in line with
  the datasheet figure.
- Mean offsets at zero offset setting are at most about 0.32 of the datasheet
  offset-accuracy limit.
- The offset DAC is linear with the right sign: all 16 fitted slopes are
  0.998-1.005, and the largest error at any step is 0.37 of the limit.
  (Before calibration. After it the slopes at 5 V/div are 0.991-1.003 and the
  largest error is 0.62 of the limit: see "Re-run after self-calibration". After a
  second calibration, on a warm healthy unit, the 5 V/div slopes were 0.998-1.002
  and the largest error 0.17 of the limit: see "Follow-ups on 2026-12-08".)
- No missing or stuck codes, clipping or spikes in 112 records. The only tonal
  feature is a small interleaving spur at fs/4, the same on all channels.
- The instrument never hung, timed out or queued an unexpected error.

Weak points, none disqualifying:

- CH2 has a larger repeatable DC offset at 5 and 10 V/div (about +33 mV, and
  +58 to +100 mV), inside the +/-201 and +/-401 mV limits. CH4 shows it less.
  (After calibration CH2 reads +21 to +29 mV and +44 to +52 mV, and CH1 reads
  more than CH2 at 10 V/div, +54 to +81 mV: CH2 is no longer the outlier.)
- CH1 and CH2 are noisier than CH3 and CH4 at the top ranges: (CH1+CH2)/(CH3+CH4)
  is +13 to +19 % at 2 V/div (+16 % mean of the passes), +6 to +15 % at 5 V/div
  (+10 %) and +19 to +21 % at 10 V/div (+20 %); at 1 V/div and below the
  per-pass figure runs from -12.2 % (100 mV/div, pass B) to +3.5 %, and the means of the
  passes are within +/-7 %. The pairing matches the ADC sharing. There is no spec to judge it
  against. (Still there after the calibration: +13 % at 2 V/div, +7 % at
  5 V/div and +19 % at 10 V/div as means of the passes.)
- Found only after the self-calibration: at 5 V/div the trace moves less than
  the offset setting asks for, by about 0.25 % on CH1, 0.55 % on CH3 and
  0.85 % on CH4 (CH2: 0.3 % more).
  The largest resulting error is 0.62 of the limit (CH4 at -20 V offset), so
  it is in spec, but it was not there the day before. The cause is not
  established: see "Re-run after self-calibration". It did not go away with
  warm-up (7 h) and a second calibration moved it back towards the earlier values: see "Follow-ups on
  2026-12-08".

**This part cannot show the front end is undamaged where a shipping injury
matters most: gain, attenuator accuracy, bandwidth, input impedance,
connectors, timebase accuracy and triggering on real edges all need part B.**

## Results in brief

### Noise and offset (open input, 1 Mohm, DC, full bandwidth)

Noise rms, mean of both passes:

| V/div | CH1 | CH2 | CH3 | CH4 |
|---|---|---|---|---|
| 0.5 mV | 64 uV | 66 uV | 65 uV | 64 uV |
| 1 mV | 66 uV | 66 uV | 65 uV | 67 uV |
| 2 mV | 66 uV | 65 uV | 64 uV | 64 uV |
| 5 mV | 67 uV | 68 uV | 68 uV | 71 uV |
| 10 mV | 115 uV | 114 uV | 113 uV | 119 uV |
| 20 mV | 144 uV | 144 uV | 144 uV | 153 uV |
| 50 mV | 274 uV | 319 uV | 277 uV | 315 uV |
| 100 mV | 531 uV | 549 uV | 537 uV | 601 uV |
| 200 mV | 1.47 mV | 1.41 mV | 1.44 mV | 1.53 mV |
| 500 mV | 2.73 mV | 2.90 mV | 2.70 mV | 2.95 mV |
| 1 V | 5.04 mV | 5.48 mV | 5.37 mV | 5.93 mV |
| 2 V | 14.98 mV | 16.21 mV | 13.22 mV | 13.71 mV |
| 5 V | 24.36 mV | 30.84 mV | 23.67 mV | 26.32 mV |
| 10 V | 52.99 mV | 54.28 mV | 44.17 mV | 45.51 mV |

- Noise is flat from 0.5 to 5 mV/div (analog noise), steps up at 10 mV/div on
  all four channels alike (a range change), and is ADC-dominated (2-4 LSB)
  from 50 mV/div.
- Channel spread (largest over smallest of the four channels, mean of the passes):
  2-7 % up to 20 mV/div, 9-18 % at 50 mV to 1 V/div (the same channel differs by
  up to 15.6 % between passes, CH3 at 100 mV/div), 23-30 % at 2, 5 and 10 V/div.
- Mean offsets are 0.00 to +0.12 mV (the appendix table, rounded to 0.01 mV) up to 5 mV/div (limit +/-1 mV) and a few LSB
  above that. CH2 at 5 V/div reproduced within 1 mV between passes; at
  10 V/div it varied by 40 mV.
- Integrity of the 112 records: no samples at either rail, no missing codes
  within +/-2 sigma, no odd/even code imbalance, largest excursion 5.8 sigma,
  every low nibble zero.
- Spectrum: a spur at exactly fs/4 (500 MHz) on every channel and range,
  0.2-0.6 LSB rms, with weaker lines at 250 and 750 MHz. No isolated line at
  mains frequencies in a 200 ms record.

### Offset, bandwidth limit, coupling, invert

- Offset is a display position on this firmware. A positive offset moves the
  zero-volt trace up; the reported voltage of the open input stays near 0.
  Offset read-back equalled the setting at every step (-4 to +4 divisions at
  2 mV, 50 mV, 1 V and 5 V/div).
- 20 MHz limit: noise falls to 0.44-0.46 of full bandwidth at 2 mV/div on all
  channels, and to 0.82-0.95 at 100 mV and 1 V/div.
- 200 MHz limit: 0.77-0.81 at 2 mV/div. At 100 mV and 1 V/div the noise is
  0-14 % higher than full bandwidth on most channels (not investigated).
- GND coupling: 0.34-0.39 of the DC noise at 2 mV/div (22-25 uV). AC gives the
  same noise as DC.
- Invert flips the sign of the open-input offset and keeps the trace at the
  offset position.

### Channel combinations, acquisition types, memory depth

| Channels on | Sample rate per channel | Memory depths accepted |
|---|---|---|
| any one | 2 GSa/s | 20k, 200k, 2M, 20M |
| C1+C3, C2+C4, C1+C4, C2+C3 | 2 GSa/s | 20k, 200k, 2M, 20M |
| C1+C2, C3+C4 | 1 GSa/s | 10k, 100k, 1M, 10M |
| three or four | 1 GSa/s | 10k, 100k, 1M, 10M |

- Other depth values answer `-224` with no side effect.
- No combination changes any channel's noise beyond single-record scatter.
- Average falls as 1/sqrt(N) to N=16 (0.51 at 4, 0.25 at 16) and flattens at
  64 (0.17). ERES falls to 0.39 (2 mV/div) and 0.20 (1 V/div) at 3 bits. Peak
  detect on a decimated record doubles the apparent noise, as it should.
- Full-record fetches at 20k, 200k, 2M and 20M points returned exactly
  `:ACQ:POIN?` points. The 20M record took 68 s (0.59 MB/s: 40 MB of WORD samples) and arrived
  as 20 pages with no dropped or duplicated page.

### Timebase

From 1 ns/div (the minimum offered) to 20 ms/div, points equal rate times
window, the waveform time step equals 1/rate, and the descriptor interval
agrees to better than 1e-7 relative. Roll-mode timebases (50 ms/div and
slower) were not tried. In the timebase table of the appendix the "Fetched"
column reads 1 000 000 from 100 us/div on: the fetch was deliberately limited
to the first 1 M points of those longer records (the time step and rate were
checked on that slice, the point count against `:ACQ:POIN?`).

### Trigger path with no signal

- AUTO free-runs and consecutive records differ. NORMAL with the level outside
  the noise stays `Ready`, and the driver's wait times out cleanly. Single and
  force trigger behave as documented.
- Each channel is selectable as the edge-trigger source.
- Level sweep at 0.5 mV/div (NORMAL, rising edge): every channel triggers over
  a band of levels (about 0.14-0.45 mV) and not outside it. The four
  comparators agree within about 0.05 mV. At 2 mV/div no level triggered,
  which fits a trigger hysteresis of roughly 0.8 division (inferred, not
  measured directly).

### DVM, counter, simple measurements

DC readings are near 0 on every channel (largest 10.4 mV, CH3 at 1 V/div, limit
+/-41 mV). DVM, simple measurements and waveform statistics agree as far as
different records of a noisy signal can. The counter reads below range.

## Re-run after self-calibration (2026-12-08)

### What happened between the two runs

- The first run ended with the unit at factory default. About 25 minutes
  after its last record the unit stopped acquiring (time from the session
  notes): no trace, yet every status the driver read looked normal.
  `docs/protocol-notes.md`, "Dead acquisition (observed)", has the symptoms.
  The records of the first run were all taken before that.
- The self-calibration was run remotely that evening
  (`docs/protocol-notes.md`, "Self-calibration (observed)"). **The unit was
  still in the dead-acquisition state when it calibrated.** Whether a
  calibration done in that state is valid is not known.
- The dead state survived `*RST` and a factory-default recall. A hard power
  cycle the next morning cleared it (session notes; `docs/protocol-notes.md`
  does not record the cure yet).
- The health check just before the re-run found factory defaults, trigger
  status `Auto`, the panel lock off, and `:ACQ:NUMACq?` at 9644 on ten
  consecutive reads while the screen showed a live trace. So this counter does
  sit flat at a non-zero value on a healthy unit, which
  `docs/protocol-notes.md` lists as suspected and unchecked.

### Conditions

- Nothing connected, same settings and same analysis as the first run (see
  Method). The check scripts are those of the first run with a trace guard
  added; the other script differences between the runs were not audited for
  this report.
- Driver commit `ee61d71`. Every record came from a fresh acquisition that the
  driver stopped before reading it (stop-first fetch), then set running again.
  The driver commit of the first run is not recorded in its data; its records
  also show the trigger status `Stop` after each fetch.
- **The unit was cold.** The re-run started a few minutes after the power
  cycle and lasted 17 minutes. The first run was made on a unit that had been
  on for more than three hours (session notes). How long the unit was off is
  not recorded.
- Re-measured: the two 14-step noise and offset sweeps (pass B straight after
  pass A this time), the offset steps at 2 mV, 50 mV, 1 V and 5 V/div, the
  bandwidth-limit, coupling and invert checks, and the trigger level sweep at
  0.5 mV/div. The 5 V/div offset steps were then run twice more.
- About 3 950 driver operations were logged. No operation raised an error,
  the stop rule for a hang never triggered, the error queue was empty at every
  check and `*ESR?` read 0 at the end.
- A screenshot guard counted trace pixels during the run. It stopped the run
  once, on a count of 0 in the screenshot taken straight after CH4 was
  switched to GND coupling at 2 mV/div. A second screenshot showed the trace
  (5 579 pixels) and the run was resumed. The trace was present at the start
  and at the end (2 454 and 2 583 pixels).
- The run ended with a factory-default recall. The two extra offset runs came
  after it, and the log ends with CH4 as the only channel on at 1 V/div and
  5 us/div. Whether the default was restored afterwards is not recorded.

### Unchanged within the scatter

- **Noise.** The mean of the two passes changed by -10.1 % to +9.4 % over the
  56 channel and range combinations (both extremes at 50 mV/div), while the
  same channel differs between two passes of one run by up to 14.5 % before
  and 17.5 % after. No change is resolved. At 0.5-5 mV/div the single passes
  read 62.5-69.9 uV (62.4-72.2 uV before).
- 10 V/div is the one range where all four channels rose by more than 3 %
  (+6.5, +3.9, +5.7 and +5.4 %). The pass-to-pass difference there is up to
  5.3 % before and 7.3 % after, so this is not established as a change.
- **CH1/CH2 against CH3/CH4.** The gap at the top ranges is still there (table
  below). At 1 V/div and below the means of the passes are within +/-8 %.
- **Integrity** of the 112 records: no samples at either rail, no missing
  codes within +/-2 sigma, no odd/even imbalance, largest excursion
  6.0 sigma, every low nibble zero.
- **Bandwidth limit, coupling, invert.** At 2 mV/div the 20 MHz limit gives
  0.43-0.47 of the full-bandwidth noise, the 200 MHz limit 0.76-0.78 and GND
  coupling 0.35-0.39. At 100 mV and 1 V/div the 20 MHz limit gives 0.83-0.95,
  and the 200 MHz limit is again 3-11 % above full bandwidth on all eight
  combinations. Offset read-back equalled the setting at every step.
- **Trigger level sweep.** Every channel again triggers over one band of
  levels and not outside it. The lower edges are at 0.12-0.18 mV (0.14-0.20 mV
  before) and the upper edges at 0.35-0.45 mV (0.40-0.45 mV before).

| V/div | Noise change CH1 / CH2 / CH3 / CH4 (%) | (CH1+CH2)/(CH3+CH4) before | after |
|---|---|---|---|
| 2 V | -0.3 / -7.9 / -2.0 / -2.3 | +15.8 % | +13.4 % |
| 5 V | +0.9 / -4.4 / -0.5 / +2.8 | +10.4 % | +6.8 % |
| 10 V | +6.5 / +3.9 / +5.7 / +5.4 | +19.6 % | +19.3 % |

### Zero-offset readings moved, all in spec

Mean offset at zero offset setting, mean of both passes, in mV:

| V/div | CH1 | CH2 | CH3 | CH4 | limit |
|---|---|---|---|---|---|
| 2 V | +15.0 -> +9.6 | +15.4 -> +14.5 | +0.4 -> -13.6 | +10.4 -> -15.9 | ±81 |
| 5 V | +1.4 -> +23.9 | +33.4 -> +24.9 | -3.8 -> -18.4 | +23.4 -> +0.1 | ±201 |
| 10 V | +1.4 -> +67.7 | +79.2 -> +48.0 | -1.2 -> -28.1 | +9.2 -> +1.7 | ±401 |

- The largest single-pass reading is 0.29 of the limit (CH2 at 1 V/div,
  +11.8 mV against ±41 mV); it was 0.32 before (CH4 at 200 mV/div).
- From 20 mV/div up, the means moved by 0.2 to 6.7 LSB; at 5 and 10 V/div by
  0.4 to 3.2 LSB. At 10 mV/div and below they moved by at most 0.23 mV
  (limits ±1.0 to ±1.4 mV).
- The CH2 offset at the top ranges shrank and CH1 grew. At 10 V/div CH1 now
  reads +81 and +54 mV in the two passes (0.20 of the limit at most), more
  than CH2 (+52 and +44 mV).
- These shifts are a few LSB, and two passes of one run differ by up to
  4.4 LSB above 20 mV/div. Most shifts are within that. The largest are CH3
  at 50 and 500 mV/div and CH4 at 2 V/div (6.2 to 6.7 LSB).

### New: the offset-step slope at 5 V/div changed

The offset steps move the trace by -4 to +4 divisions and fit the trace
position against the setting. A slope of 1 means the trace moves exactly as
far as the offset setting says.

| Channel | Slope before | After, run 1 | run 2 | run 3 | Largest error after (mV) | Error / limit |
|---|---|---|---|---|---|---|
| CH1 | 1.0017 | 0.9974 | 0.9972 | 0.9978 | +80.9 at -20 V | 0.27 |
| CH2 | 1.0010 | 1.0030 | 1.0028 | 1.0031 | +97.7 at +20 V | 0.33 |
| CH3 | 1.0009 | 0.9947 | 0.9946 | 0.9944 | -119.3 at +20 V | 0.41 |
| CH4 | 0.9998 | 0.9917 | 0.9917 | 0.9914 | +187.5 at -20 V | 0.62 |

"Largest error" is the largest reported voltage of the open input in any of
the three runs; "error / limit" is the largest ratio in any of the three runs
(for CH2 and CH3 that is at +15 V, where the limit is ±276 mV).

- Before the calibration all four slopes at 5 V/div were within 0.2 % of 1.
  After it CH1, CH3 and CH4 are low by 0.25, 0.55 and 0.85 %, and CH2 is high
  by 0.3 %.
- It repeats. Three runs over 12 minutes agree within 0.0006 in slope on every
  channel, and the largest error on CH4 was +182, +186 and +188 mV.
- It is in spec. The limit at ±20 V offset is ±301 mV (0.5 % of the offset
  plus 0.5 % of full scale plus 1 mV), so the worst case uses 0.62 of it.
  CH4's slope error alone is about 170 mV at 20 V, more than the 100 mV that
  the 0.5 %-of-offset term allows by itself: the fixed terms are what keep it
  inside.
- Zero offset setting is not affected (the readings at 0 V in these runs are
  -39 to +39 mV).
- The other three ranges did not change: the 12 slopes at 2 mV, 50 mV and
  1 V/div are 1.0001-1.0043 after, 0.9980-1.0047 before, and their largest
  error is 0.39 of the limit (0.37 before).
- What it means in use: at 5 V/div with a large offset dialled in, a DC
  reading is off by up to about 0.9 % of the offset setting.

The cause is not established. The two runs differ in three ways at once: the
self-calibration, the fact that it ran while the acquisition was dead, and a
cold unit against a warm one. Nothing here separates them.

### Not re-measured

- Offset steps at 10 V/div and at 2 V/div. They were not part of the first run
  either, so there is no before or after for the two ranges next to the one
  that changed. (They were measured later: see "Follow-ups on 2026-12-08".)
- Channel combinations and memory depths, acquisition types, full-record
  fetches, the timebase table, trigger modes and sources, DVM, counter and
  simple measurements, and the 200 ms records.
- The fs/4 spur amplitudes were not recomputed for the new records.
- The self-test was not run, and the calibration status query
  `:SYSTem:SELFCal?` was never sent.

### Open follow-ups

1. Repeat the 5 V/div offset steps on the unit after at least 30 minutes of
   warm-up. This costs nothing and tells a warm-up effect from a calibration
   effect. (Done 2026-12-08, after more than 7 h: not a warm-up effect.)
2. Measure the offset steps at 2 V/div and 10 V/div. (Done 2026-12-08, with
   no baseline from before the first calibration.)
3. Consider a second self-calibration on the healthy, warmed-up unit, then
   repeat the offset steps to see whether the slope moves. (Done 2026-12-08:
   it moved.)
4. Part B remains the real test of the 5 V/div range: DC gain with a signal.

## Follow-ups on 2026-12-08

Both follow-ups used the typed driver methods with all inputs open, one
operation at a time, and the same offset-step method as above: per channel, seven
offset settings (-20, -15, -5, 0, +5, +15, +20 V at 5 V/div; -8 to +8 V at
2 V/div; -40 to +40 V at 10 V/div), a stop-first WORD fetch at each, and a fit of
the trace position against the setting (the mean code converted to divisions).
With the inputs open, the slopes do not show absolute gain. Each follow-up ran to its
end with no stop rule firing, the error queue empty at every check and the
settings back at the follow-up's baseline afterwards.

### Warm re-run: the slope change is not warm-up

Run 7 h 17 min after the unit's last power-on (the owner's time, read as 437
minutes before the first run), and again at 439 and 441 minutes, so three 5 V/div
runs over about 4 minutes. The unit had been on continuously since the power cycle
of the morning.

| Channel | Slopes at 5 V/div, warm, runs 1 / 2 / 3 | Cold runs of the re-run above |
|---|---|---|
| CH1 | 0.9973 / 0.9973 / 0.9973 | 0.9974 / 0.9972 / 0.9978 |
| CH2 | 1.0023 / 1.0027 / 1.0027 | 1.0030 / 1.0028 / 1.0031 |
| CH3 | 0.9944 / 0.9944 / 0.9943 | 0.9947 / 0.9946 / 0.9944 |
| CH4 | 0.9916 / 0.9918 / 0.9918 | 0.9917 / 0.9917 / 0.9914 |

- The warm slopes are within 0.001 of the cold ones on every channel, so the
  change that appeared after the first calibration was still there after more than
  7 hours of power. The run's own verdict, decided on CH3 and CH4, was
  "not warm-up". It says the slope does not come back with warm-up within that time;
  it does not say the calibration caused it (the `*RST`, the factory-default
  recall, the power cycle, 17 hours and a script difference that was not
  audited all lay between the two reference runs).
- Neighbouring ranges, two single passes each, no baseline from before the first
  calibration:

| Channel | 2 V/div, pass A / B | 10 V/div, pass A / B |
|---|---|---|
| CH1 | 1.0018 / 1.0017 | 0.9999 / 1.0000 |
| CH2 | 1.0027 / 1.0026 | 1.0013 / 1.0012 |
| CH3 | 0.9941 / 0.9942 | 0.9931 / 0.9930 |
| CH4 | 0.9933 / 0.9930 | 0.9912 / 0.9917 |

CH3 and CH4 are low by 0.6 to 0.7 % at 2 V/div and 0.7 to 0.9 % at 10 V/div
(they are also low at 5 V/div), and below the slopes of 0.9980-1.0047 seen at
2 mV, 50 mV and 1 V/div before the first calibration (after it the same three
ranges read 1.0001-1.0043, and CH1 at 10 V/div, 0.9999, is just outside that
band). CH1 and CH2 are within the 0.9980-1.0047 band at 2 and 10 V/div.
Without a baseline this does not say whether these two ranges were different
before the first calibration.

### Second self-calibration

Sent on the warm unit (about 10.5 hours after power-on, acquisition running,
trigger status `Auto`, counter flat at 9644, lock off), with every input and the
probe-compensation output open. Before it the unit was moved about half a metre
from other powered equipment, still on. The slopes measured just before the
calibration (three 5 V/div runs at 632 to 635 minutes, one each at 2 and 10 V/div)
equalled those of the warm re-run: the 5 V/div means differ by -0.0001, 0.0000,
+0.0001 and -0.0002 (CH1 to CH4), so the bench move did not change these slopes
measurably. The calibration's duration, display and dialog are in
`docs/protocol-notes.md`, "Self-calibration (observed)", second run: about 6
minutes or less, one observation.

Slopes, 5 V/div (mean of three runs each, except the 2026-12-07 column, which
is one run) in the order of the four states of this unit:

| Channel | Before the first calibration (2026-12-07) | After the first | Just before the second | After the second | After second minus original |
|---|---|---|---|---|---|
| CH1 | 1.0017 | 0.9975 | 0.9972 | 1.0014 | -0.0003 |
| CH2 | 1.0010 | 1.0030 | 1.0026 | 0.9994 | -0.0016 |
| CH3 | 1.0009 | 0.9946 | 0.9945 | 1.0018 | +0.0009 |
| CH4 | 0.9998 | 0.9916 | 0.9915 | 0.9983 | -0.0015 |

(The "after the first" column is the mean of the three cold runs in the re-run
table above. The three runs after the second calibration agree within 0.0006 per
channel, and the three before it within 0.0004.)

Single runs at the two neighbouring ranges, before and after the second
calibration, with no value from before the first:

| Channel | 2 V/div before -> after | 10 V/div before -> after |
|---|---|---|
| CH1 | 1.0015 -> 1.0031 | 0.9997 -> 1.0007 |
| CH2 | 1.0028 -> 0.9998 | 1.0010 -> 0.9982 |
| CH3 | 0.9945 -> 1.0022 | 0.9933 -> 1.0009 |
| CH4 | 0.9932 -> 0.9997 | 0.9911 -> 0.9980 |

- **The run's own verdict: TOWARD_PRE**, decided on CH3 and CH4. CH3 and CH4
  moved towards their pre-calibration values by more than the run-to-run
  tolerance, CH3 back to within 0.0009 of its original value (the run labelled it
  "back") and CH4 most of the way, to within 0.0015 (labelled "toward"). CH1 and
  CH2, supporting only, moved the same way (CH1 back, CH2 toward). The run's
  wording: the calibration changes this slope, and a calibration in the healthy
  state is better than the one made in the dead state; whether a further
  calibration or more time converges is not shown. ("Better" here means closer
  to the 2026-12-07 values; there is no reference behind it, and the dead state
  is not separated from the other differences, see below.)
- At 2 V/div and 10 V/div all eight slopes also moved (by 0.0010 to 0.0077 in
  size, CH3 and CH4 the most, each +0.0065 to +0.0077), in the same direction as at
  5 V/div. These are single runs; the run called them supporting evidence only.
- **Offset error.** Judged against the limit used above (+/-201 mV at 0 V offset,
  +/-226 mV at +/-5 V, +/-276 mV at +/-15 V, +/-301 mV at +/-20 V), the worst
  reported voltage of the open input at 5 V/div fell from +204.8 mV (CH4, -20 V
  offset, 0.68 of the limit, in the three runs just before the second calibration;
  the first re-run's worst was +187.5 mV, 0.62) to 51.5 mV after it (CH3, +20 V,
  0.17 of the limit, in the three runs). The largest after it, per channel, are
  +46.7 mV (CH1), +38.7 mV (CH2), +51.5 mV (CH3) and -43.4 mV (CH4), all at +/-20 V.
- Not shown (printed by the run, and added to):
  - The inputs are open and the offset is an internal setting, so the slope tests
    the offset and ADC path only, not gain or accuracy with a signal.
  - One calibration at one bench position is one observation. The original
    values are one run of another day; the first post-calibration values are the
    mean of three cold runs of another day.
  - A move back does not show what spoilt the first calibration. The dead
    acquisition it ran in, the unit being only minutes old when its effect was
    measured, and the `*RST`, factory-default recall and power cycle in between all
    differed. The warm re-run above removes warm-up of the slope itself as an
    explanation, but dead state at calibration against the other differences is
    not separated.
  - Not shown that the calibration is correct against any reference, only that
    it changed this slope. 2 V/div and 10 V/div have no value from before the
    first calibration.

## Anomalies

Classification: (likely hardware), (likely firmware or driver), (expected).

1. **CH2 offset and noise outliers at the top ranges; CH1/CH2 noisier than
   CH3/CH4** (likely hardware, tolerance level). All inside the datasheet
   offset limits (largest 0.25 of the limit). Whether this is shipping damage
   or ordinary unit variation cannot be told without part B. After the
   self-calibration the offsets were redistributed (CH1 is now the largest at
   10 V/div, 0.20 of the limit) and the noise gap between the pairs is
   unchanged.
2. **Interleaving spur at fs/4 on all channels** (expected).
3. **Simple measurements return stale values and error text** (likely
   firmware, with a driver gap). After a range change the first `measure()`
   call returned the previous range's values in 12 of 12 cases, and some were
   still stale seconds later. The driver passes them on without a warning.
4. **DVM readings lag a mode change by about 1 s** (expected for a slow
   meter; the driver gives no hint).
5. **ERES 4.0 bits coerced to 3.0 without an error** (likely firmware; the
   driver lists 4.0 as valid).
6. **`:ACQ:SRAT?` and `:ACQ:POIN?` are stale for about a second after a
   memory-depth change** (likely firmware). 38 of 48 accepted depth changes
   returned the previous rate and point count in the driver's own read-back.
   A waveform fetch right after a depth change could use wrong values.
7. **Edge trigger does not fire on noise below roughly 0.8 division**
   (expected).
8. **Different memory-depth sets per channel combination** (expected).
9. **200 MHz limit does not lower the noise at ADC-limited ranges** (likely
   hardware design; mild).
10. **Run-to-run scatter of ratios up to 15.6 %** (expected: low-frequency noise
    dominates the variance).
11. **`*ESR?` read 48 at the end with an empty error queue** (likely
    firmware): the execution-error bit is explained by the `-224` rejections;
    the command-error bit has no queued error.
12. **Utility menu pane left open after a factory-default recall** (expected,
    cosmetic).
13. **Offset-step slope at 5 V/div changed after the self-calibration**
    (cause not established: the calibration, the dead-acquisition state it
    ran in, or the cold unit). Up to 0.85 % low (CH4), repeatable in three
    runs, largest error 0.62 of the limit. See "Re-run after
    self-calibration". Follow-up 2026-12-08: unchanged after more than 7 h
    of warm-up; a second calibration on a warm healthy unit moved the slopes
    back towards the pre-calibration values (largest error then 0.17 of the
    limit); the cause of the first change is still not separated. See
    "Follow-ups on 2026-12-08".
14. **Acquisition stopped between the two runs and stayed dead until a hard
    power cycle** (likely firmware; cause unknown). Not a finding of this
    check: recorded in `docs/protocol-notes.md`, "Dead acquisition
    (observed)".

## Driver findings

These are the findings of the first run. The driver has changed since
(`docs/protocol-notes.md`, "Live check of the function-check fixes"); the
re-run did not test these calls again.

No needed call was refused. Calls that misbehaved:

- `set_timebase` with a value below the minimum, while the scale already sits
  at the minimum, raises "accepted but unchanged after three tries" when it
  should report a coerced value.
- `fetch_waveform` immediately after `run()` then `stop()` raises a preamble
  error that does not say the record was just cleared by the restart.
- `measure()` returns stale numbers or error text as values (anomaly 3).
- `set_acquisition()` returns a stale rate and point count after a depth
  change (anomaly 6) and the coerced ERES value without a note (anomaly 5).
- `set_dvm(mode=...)` returns the previous mode's value for about a second.
- The counter value 1.0 for "below range" cannot be told from a measured 1 Hz.

## What this part cannot show

With nothing connected, nothing here exercises the signal path. Not shown:

- absolute DC gain at any V/div (the offset-DAC slopes are relative);
- attenuator and relay accuracy and frequency compensation;
- input impedance and the 50 ohm path (not selected);
- bandwidth, flatness, rise time, overshoot;
- the condition of the BNC connectors;
- timebase accuracy and drift;
- channel-to-channel skew and triggering on real edges, the other trigger
  types, the external trigger input and the probe-compensation output;
- whether calibration is correct (a self-calibration has since been run, see
  "Re-run after self-calibration"; the self-test has not, and no external
  reference has been applied);
- the front panel, touch screen, knobs, fan, display and the other ports.

A fault that appears only with a signal (a cracked attenuator relay contact,
a damaged input-protection network) would not show in open-input noise and
offsets.

## Part B plan: probe-compensation output as the stimulus

Nominal signal: a 0 to 3 V, 1 kHz square wave per the user manual. No
amplitude or frequency tolerance is published, so it is a consistency
reference between channels and for edge shape, not an absolute voltage
reference. Inputs stay at 1 Mohm. The agent drives the scope; the owner only
connects and moves things.

Equipment: one 10X passive probe; for step B3, three BNC tees and four BNC
leads of equal length, plus a lead that can clip to the compensation terminal.

**B1. 10X probe on CH1** (hook on the compensation terminal, ground clip on
the ground terminal), then the same probe moved to CH2, CH3 and CH4. On each
channel:

- amplitude (high, low, pk-pk) from the waveform, simple measurements and DVM;
  duty cycle;
- frequency from the counter and the record period;
- edge shape at 1-10 us/div: rise time, overshoot, flat-top droop (probe
  compensation; report, do not adjust unseen);
- amplitude at 500 mV, 1 V, 2 V and 5 V/div, and with the probe ratio set to
  1X at 50-500 mV/div: look for steps between ranges;
- probe-ratio handling at 1X, 10X, 100X;
- AC-coupling droop (about 0.8 % of pk-pk over a half cycle expected);
- 20 MHz bandwidth limit: the edge slows;
- trigger on a real edge: slope, coupling, level sweep through the edge,
  NORMAL, SINGLE, force, and the verified pulse-trigger settings;
- invert, and offset with a signal.

The four sets of numbers are the amplitude and edge consistency test.

**B2 (only if B1 shows a difference on one channel).** A BNC lead in place of
the probe on that channel and on CH1, to tell a channel fault from a probe
effect.

**B3. All four channels at once.** The compensation terminal through tees to
CH1-CH4 with equal-length leads. Checks: simultaneous amplitude agreement;
channel-to-channel timing averaged over many edges (the datasheet says under
100 ps); loading of the output; then swap the leads on CH1 and CH2 and repeat
the timing, so that skew that follows the cable is told from skew that stays
with the channel; trigger source on each channel in turn.

Order that minimises cable changes: B1 on CH1, CH2, CH3, CH4 (three moves),
B3 (one change plus one swap), B2 only if needed. About six physical changes.

## Appendix: full tables (first run, before self-calibration)

Generated by a script from the saved analysis (`tables.json`); no number is copied by hand. Pass A and pass B are the two complete 14-step sweeps per channel.

### Noise rms (uV), pass A / pass B (open input, 1 Mohm, DC, full bandwidth, 20 us/div, 2 GSa/s)

| V/div | CH1 | CH2 | CH3 | CH4 |
|---|---|---|---|---|
| 0.5 mV | 65.0 / 62.9 | 65.4 / 66.4 | 64.2 / 66.0 | 62.7 / 64.7 |
| 1 mV | 65.5 / 65.9 | 63.8 / 67.9 | 65.6 / 65.3 | 66.1 / 67.8 |
| 2 mV | 65.3 / 65.9 | 64.7 / 64.5 | 64.8 / 62.4 | 64.6 / 63.7 |
| 5 mV | 65.9 / 67.1 | 68.1 / 67.6 | 69.3 / 67.5 | 72.2 / 69.6 |
| 10 mV | 114.2 / 115.8 | 114.7 / 114.1 | 112.9 / 112.8 | 121.3 / 116.2 |
| 20 mV | 142.8 / 144.9 | 140.9 / 146.3 | 141.7 / 145.6 | 151.8 / 154.1 |
| 50 mV | 274.1 / 273.2 | 306.1 / 332.8 | 269.9 / 283.7 | 325.2 / 304.1 |
| 100 mV | 540.7 / 521.1 | 554.0 / 544.1 | 494.8 / 578.5 | 567.4 / 634.4 |
| 200 mV | 1459.2 / 1486.7 | 1411.4 / 1401.8 | 1466.1 / 1407.6 | 1574.9 / 1489.2 |
| 500 mV | 2732.8 / 2723.3 | 2831.2 / 2965.1 | 2627.8 / 2775.5 | 2913.9 / 2976.8 |
| 1 V | 5020.5 / 5053.4 | 5316.1 / 5647.3 | 4976.8 / 5772.8 | 5754.2 / 6096.3 |
| 2 V | 15295.7 / 14659.2 | 16261.6 / 16163.5 | 13077.2 / 13361.7 | 13524.8 / 13902.6 |
| 5 V | 24176.0 / 24536.0 | 30240.7 / 31440.1 | 24215.4 / 23116.3 | 26932.3 / 25715.6 |
| 10 V | 53716.0 / 52267.6 | 52802.7 / 55756.8 | 43261.3 / 45084.9 | 44911.5 / 46107.0 |

### Mean offset (mV) at zero offset setting, pass A / pass B, with the datasheet offset-accuracy limit

| V/div | CH1 | CH2 | CH3 | CH4 | spec limit at 0 V offset |
|---|---|---|---|---|---|
| 0.5 mV | +0.02 / +0.02 | +0.00 / +0.04 | +0.09 / +0.08 | +0.09 / +0.08 | ±1.0 |
| 1 mV | +0.05 / +0.04 | +0.03 / +0.04 | +0.07 / +0.04 | +0.10 / +0.08 | ±1.0 |
| 2 mV | +0.06 / +0.04 | +0.04 / +0.05 | +0.07 / +0.03 | +0.11 / +0.08 | ±1.1 |
| 5 mV | +0.09 / +0.07 | +0.08 / +0.05 | +0.06 / +0.04 | +0.12 / +0.07 | ±1.2 |
| 10 mV | +0.00 / +0.05 | +0.07 / +0.14 | +0.07 / -0.01 | +0.14 / +0.20 | ±1.4 |
| 20 mV | +0.26 / +0.16 | +0.31 / +0.18 | +0.30 / +0.22 | +0.19 / +0.16 | ±1.8 |
| 50 mV | +0.54 / +0.63 | +0.25 / +0.32 | +0.68 / +0.63 | +0.11 / -0.03 | ±3.0 |
| 100 mV | -0.12 / +0.40 | +1.07 / +0.40 | +0.76 / +0.82 | +0.24 / +0.28 | ±5.0 |
| 200 mV | +2.01 / +2.46 | +2.72 / +2.81 | +1.32 / +1.30 | +2.87 / +1.03 | ±9.0 |
| 500 mV | +4.85 / +5.56 | +3.08 / +3.04 | +5.79 / +4.15 | +0.61 / -0.12 | ±21.0 |
| 1 V | -1.93 / -1.72 | +10.66 / +7.64 | +4.20 / +4.15 | +1.51 / +1.59 | ±41.0 |
| 2 V | +14.23 / +15.84 | +18.24 / +12.49 | -5.50 / +6.33 | +8.05 / +12.66 | ±81.0 |
| 5 V | -4.85 / +7.57 | +33.94 / +32.85 | -5.06 / -2.46 | +21.35 / +25.37 | ±201.0 |
| 10 V | -8.25 / +11.07 | +99.88 / +58.43 | -5.39 / +3.00 | +7.89 / +10.58 | ±401.0 |

### Peak-to-peak (mV), mean of both passes, and one 12-bit LSB

| V/div | CH1 | CH2 | CH3 | CH4 | 1 LSB (12 bit) |
|---|---|---|---|---|---|
| 0.5 mV | 0.580 | 0.602 | 0.579 | 0.575 | 0.001042 mV |
| 1 mV | 0.620 | 0.615 | 0.610 | 0.615 | 0.002083 mV |
| 2 mV | 0.598 | 0.610 | 0.592 | 0.619 | 0.004167 mV |
| 5 mV | 0.599 | 0.615 | 0.651 | 0.661 | 0.01042 mV |
| 10 mV | 1.062 | 1.031 | 1.052 | 1.073 | 0.02083 mV |
| 20 mV | 1.312 | 1.312 | 1.333 | 1.333 | 0.04167 mV |
| 50 mV | 2.604 | 2.604 | 2.448 | 2.552 | 0.1042 mV |
| 100 mV | 4.688 | 4.688 | 4.896 | 5.208 | 0.2083 mV |
| 200 mV | 13.958 | 13.125 | 13.125 | 13.750 | 0.4167 mV |
| 500 mV | 25.000 | 25.000 | 23.958 | 23.958 | 1.042 mV |
| 1 V | 47.917 | 47.917 | 48.958 | 47.917 | 2.083 mV |
| 2 V | 131.250 | 141.667 | 122.917 | 118.750 | 4.167 mV |
| 5 V | 218.750 | 260.417 | 218.750 | 218.750 | 10.42 mV |
| 10 V | 500.000 | 479.167 | 395.833 | 406.250 | 20.83 mV |

### Noise rms in 12-bit LSB (1/480 division), mean of both passes

| V/div | CH1 | CH2 | CH3 | CH4 |
|---|---|---|---|---|
| 0.5 mV | 61.36 | 63.27 | 62.49 | 61.15 |
| 1 mV | 31.53 | 31.60 | 31.42 | 32.14 |
| 2 mV | 15.75 | 15.50 | 15.25 | 15.40 |
| 5 mV | 6.38 | 6.51 | 6.57 | 6.81 |
| 10 mV | 5.52 | 5.49 | 5.42 | 5.70 |
| 20 mV | 3.45 | 3.45 | 3.45 | 3.67 |
| 50 mV | 2.63 | 3.07 | 2.66 | 3.02 |
| 100 mV | 2.55 | 2.64 | 2.58 | 2.88 |
| 200 mV | 3.54 | 3.38 | 3.45 | 3.68 |
| 500 mV | 2.62 | 2.78 | 2.59 | 2.83 |
| 1 V | 2.42 | 2.63 | 2.58 | 2.84 |
| 2 V | 3.59 | 3.89 | 3.17 | 3.29 |
| 5 V | 2.34 | 2.96 | 2.27 | 2.53 |
| 10 V | 2.54 | 2.61 | 2.12 | 2.18 |

### Offset-DAC linearity: fits of reported voltage against offset setting (-4 to +4 divisions)

| V/div | Channel | slope (div/div) | intercept (mV) | max residual (div) | largest reported error (mV) | spec limit there (mV) | error / limit |
|---|---|---|---|---|---|---|---|
| 2 mV | CH1 | 1.0047 | +0.064 | 0.0163 | +0.12 | 1.1 | 0.11 |
| 2 mV | CH2 | 0.9980 | +0.057 | 0.0118 | +0.09 | 1.1 | 0.08 |
| 2 mV | CH3 | 1.0018 | +0.065 | 0.0229 | +0.11 | 1.1 | 0.11 |
| 2 mV | CH4 | 1.0016 | +0.071 | 0.0192 | +0.10 | 1.1 | 0.09 |
| 50 mV | CH1 | 1.0037 | +0.480 | 0.0077 | +1.49 | 4.0 | 0.37 |
| 50 mV | CH2 | 1.0011 | +0.122 | 0.0081 | +0.74 | 4.0 | 0.19 |
| 50 mV | CH3 | 1.0033 | +0.659 | 0.0069 | +1.46 | 4.0 | 0.37 |
| 50 mV | CH4 | 1.0014 | +0.178 | 0.0034 | +0.42 | 4.0 | 0.10 |
| 1 V | CH1 | 1.0031 | -0.401 | 0.0043 | -11.78 | 56.0 | 0.21 |
| 1 V | CH2 | 1.0012 | +7.902 | 0.0032 | +12.35 | 46.0 | 0.27 |
| 1 V | CH3 | 1.0017 | +6.289 | 0.0032 | +13.51 | 61.0 | 0.22 |
| 1 V | CH4 | 1.0003 | +1.647 | 0.0022 | +3.15 | 41.0 | 0.08 |
| 5 V | CH1 | 1.0017 | -2.003 | 0.0032 | +46.03 | 301.0 | 0.15 |
| 5 V | CH2 | 1.0010 | +21.890 | 0.0023 | +49.82 | 301.0 | 0.17 |
| 5 V | CH3 | 1.0009 | +1.919 | 0.0032 | +25.10 | 301.0 | 0.08 |
| 5 V | CH4 | 0.9998 | +26.651 | 0.0036 | +49.35 | 301.0 | 0.16 |

### Bandwidth limit and GND coupling at 2 mV/div

| Channel | FULL (µV) | 20M (µV) | 20M / FULL | 200M (µV) | 200M / FULL | GND (µV) | GND / FULL |
|---|---|---|---|---|---|---|---|
| CH1 | 65.2 | 28.7 | 0.441 (0.437-0.444) | 50.3 | 0.772 (0.742-0.792) | 23.0 | 0.354 (0.352-0.354) |
| CH2 | 64.2 | 29.6 | 0.462 (0.408-0.502) | 51.9 | 0.809 (0.765-0.894) | 22.1 | 0.344 (0.342-0.346) |
| CH3 | 64.5 | 29.1 | 0.451 (0.443-0.459) | 50.9 | 0.789 (0.750-0.843) | 23.2 | 0.359 (0.347-0.368) |
| CH4 | 63.8 | 29.0 | 0.455 (0.403-0.488) | 49.3 | 0.772 (0.758-0.788) | 24.6 | 0.385 (0.341-0.425) |

### Bandwidth limit, AC and GND coupling at 100 mV/div and 1 V/div

| V/div | Channel | FULL (µV) | 20M / FULL | 200M / FULL | AC / FULL | GND / FULL |
|---|---|---|---|---|---|---|
| 100 mV | CH1 | 517 | 0.845 | 1.042 | 0.987 | 0.863 |
| 100 mV | CH2 | 528 | 0.859 | 1.098 | 1.022 | 0.857 |
| 100 mV | CH3 | 525 | 0.884 | 1.106 | 0.988 | 0.926 |
| 100 mV | CH4 | 580 | 0.898 | 0.997 | 0.981 | 0.820 |
| 1 V | CH1 | 5308 | 0.815 | 1.032 | 1.012 | 0.843 |
| 1 V | CH2 | 5483 | 0.883 | 1.100 | 0.981 | 0.897 |
| 1 V | CH3 | 5276 | 0.929 | 1.137 | 1.152 | 0.961 |
| 1 V | CH4 | 5632 | 0.946 | 1.131 | 1.098 | 0.933 |

### Coupling, invert and offset position at 2 mV/div

| Channel | DC | AC | GND | invert, offset 0 | invert, offset +1 div (trace position, div) | no invert, offset +1 div (trace position, div) |
|---|---|---|---|---|---|---|
| CH1 | +0.061 | +0.004 | +0.032 | -0.037 | +0.970 | +1.031 |
| CH2 | +0.044 | +0.024 | +0.014 | -0.073 | +1.006 | +1.023 |
| CH3 | +0.055 | +0.035 | +0.015 | -0.101 | +0.971 | +1.044 |
| CH4 | +0.064 | +0.025 | +0.059 | -0.058 | +0.962 | +1.061 |

### Coupling, invert and offset position at 1 V/div

| Channel | DC | AC | GND | invert, offset 0 | invert, offset +1 div (position, div) | no invert, offset +1 div (position, div) |
|---|---|---|---|---|---|---|
| CH1 | +0.31 | +1.20 | +1.02 | -3.63 | +1.000 | +1.005 |
| CH2 | +9.21 | +7.79 | +6.90 | -10.27 | +0.994 | +1.014 |
| CH3 | +4.71 | +3.57 | +6.00 | -7.48 | +0.993 | +1.010 |
| CH4 | +3.44 | +4.47 | +5.44 | -5.59 | +0.998 | +1.002 |

### Channel combinations: sample rate, accepted memory depths and noise

| Channels on | Rate at 20 µs/div | Memory depths accepted (rate at 1 ms/div after settling) | Noise 2 mV/div (µV) | Noise 1 V/div (mV) |
|---|---|---|---|---|
| C1 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C1 63.7 | C1 5.10 |
| C2 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C2 63.9 | C2 5.38 |
| C3 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C3 65.4 | C3 5.15 |
| C4 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C4 62.1 | C4 5.88 |
| C1 + C2 | 1 GSa/s | 10k (1 MSa/s), 100k (10 MSa/s), 1M (100 MSa/s), 10M (1000 MSa/s) | C1 64.5, C2 65.7 | C1 5.99, C2 5.43 |
| C3 + C4 | 1 GSa/s | 10k (1 MSa/s), 100k (10 MSa/s), 1M (100 MSa/s), 10M (1000 MSa/s) | C3 67.8, C4 64.3 | C3 5.35, C4 5.87 |
| C1 + C3 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C1 67.6, C3 63.0 | C1 5.41, C3 5.71 |
| C2 + C4 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C2 64.3, C4 65.4 | C2 5.52, C4 5.66 |
| C1 + C4 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C1 64.0, C4 65.3 | C1 5.24, C4 6.05 |
| C2 + C3 | 2 GSa/s | 20k (2 MSa/s), 200k (20 MSa/s), 2M (200 MSa/s), 20M (2000 MSa/s) | C2 63.5, C3 65.9 | C2 5.38, C3 5.16 |
| C1 + C2 + C3 | 1 GSa/s | 10k (1 MSa/s), 100k (10 MSa/s), 1M (100 MSa/s), 10M (1000 MSa/s) | C1 69.8, C2 66.5, C3 66.4 | C1 5.75, C2 5.76, C3 4.96 |
| C1 + C2 + C3 + C4 | 1 GSa/s | 10k (1 MSa/s), 100k (10 MSa/s), 1M (100 MSa/s), 10M (1000 MSa/s) | C1 65.2, C2 67.6, C3 67.3, C4 65.1 | C1 6.28, C2 5.25, C3 4.93, C4 5.53 |

### Acquisition types: noise against Normal

| Type | 2 mV/div noise (µV) | ratio to Normal | 1 V/div noise (mV) | ratio to Normal | unique codes (2 mV/div) |
|---|---|---|---|---|---|
| Normal | 63.9 | 1.00 | 5.15 | 1.00 | 138 |
| Average 4 | 32.5 | 0.51 | 2.53 | 0.49 | 983 |
| Average 16 | 16.1 | 0.25 | 1.40 | 0.27 | 505 |
| Average 64 | 10.7 | 0.17 | 0.69 | 0.13 | 322 |
| ERES 0.5 bit | 58.5 | 0.92 | 4.16 | 0.81 | 244 |
| ERES 1.0 | 45.0 | 0.70 | 3.05 | 0.59 | 362 |
| ERES 2.0 | 28.4 | 0.44 | 1.79 | 0.35 | 864 |
| ERES 3.0 | 25.0 | 0.39 | 1.03 | 0.20 | 656 |
| ERES 4.0 requested (reads back 3.0) | 24.7 | 0.39 | 1.01 | 0.20 | 646 |
| Normal, 20 kpts over 200 µs (100 MSa/s) | 65.4 | 1.00 | 5.56 | 1.00 | 120 |
| Peak detect, same record | 121.6 | 1.86 | 11.05 | 1.99 | 133 |

### Memory-depth fetches (WORD)

| Depth | `:ACQ:POIN?` | Points received | Fetch time (WORD) | Mean (µV) | pk-pk (µV) | Noise rms (µV) |
|---|---|---|---|---|---|---|
| 20k | 20000 | 20000 | 1.7 s | +89 | 529 | 67.7 |
| 200k | 200000 | 200000 | 2.3 s | +94 | 604 | 68.1 |
| 2M | 2000000 | 2000000 | 8.1 s | +82 | 679 | 70.0 |
| 20M | 20000000 | 20000000 | 68.2 s | +64 | 713 | n/a (not computed) |

### Timebase: points, rate, waveform step and descriptor

| Timebase | Window | Sample rate | Points (`:ACQ:POIN?`) | Expected rate × window | Fetched | Waveform dt | 1 / sample rate | Status |
|---|---|---|---|---|---|---|---|---|
| 1 ns/div | 10 ns | 2000 MSa/s | 20 | 20 | 20 | 0.5 ns | 0.5 ns | Auto |
| 2 ns/div | 20 ns | 2000 MSa/s | 40 | 40 | 40 | 0.5 ns | 0.5 ns | Auto |
| 5 ns/div | 50 ns | 2000 MSa/s | 100 | 100 | 100 | 0.5 ns | 0.5 ns | Auto |
| 10 ns/div | 100 ns | 2000 MSa/s | 200 | 200 | 200 | 0.5 ns | 0.5 ns | Auto |
| 50 ns/div | 500 ns | 2000 MSa/s | 1000 | 1000 | 1000 | 0.5 ns | 0.5 ns | Auto |
| 100 ns/div | 1 µs | 2000 MSa/s | 2000 | 2000 | 2000 | 0.5 ns | 0.5 ns | Auto |
| 1 µs/div | 10 µs | 2000 MSa/s | 20000 | 20000 | 20000 | 0.5 ns | 0.5 ns | Auto |
| 10 µs/div | 100 µs | 2000 MSa/s | 200000 | 200000 | 200000 | 0.5 ns | 0.5 ns | Auto |
| 100 µs/div | 1 ms | 2000 MSa/s | 2000000 | 2e+06 | 1000000 | 0.5 ns | 0.5 ns | Auto |
| 1 ms/div | 10 ms | 2000 MSa/s | 20000000 | 2e+07 | 1000000 | 0.5 ns | 0.5 ns | Auto |
| 10 ms/div | 100 ms | 200 MSa/s | 20000000 | 2e+07 | 1000000 | 5 ns | 5 ns | Auto |
| 20 ms/div | 200 ms | 100 MSa/s | 20000000 | 2e+07 | 1000000 | 10 ns | 10 ns | Auto |

Memory-depth changes whose `:ACQ:SRAT?` / `:ACQ:POIN?` read-back was stale: 38 of 48.

### Trigger level windows (NORMAL, rising edge, 0.5 mV/div): status per level, R = Ready, T = Trig'd, A = Auto

```
C1 @0.0005 V/div: wave min/mean/max -0.244/+0.034/+0.316 mV; levels with status other than Ready: [0.18, 0.2, 0.25, 0.3, 0.35, 0.4]
    {0.1: 'R', 0.12: 'R', 0.14: 'R', 0.16: 'R', 0.18: 'T', 0.2: 'T', 0.25: 'T', 0.3: 'T', 0.35: 'T', 0.4: 'T', 0.45: 'R', 0.5: 'R', 0.55: 'R'}
C2 @0.0005 V/div: wave min/mean/max -0.247/+0.037/+0.338 mV; levels with status other than Ready: [0.14, 0.16, 0.18, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45]
    {0.1: 'R', 0.12: 'R', 0.14: 'T', 0.16: 'T', 0.18: 'T', 0.2: 'T', 0.25: 'AT', 0.3: 'T', 0.35: 'T', 0.4: 'T', 0.45: 'RT', 0.5: 'R', 0.55: 'R'}
C3 @0.0005 V/div: wave min/mean/max -0.259/+0.041/+0.331 mV; levels with status other than Ready: [0.18, 0.2, 0.25, 0.3, 0.35, 0.4]
    {0.1: 'R', 0.12: 'R', 0.14: 'R', 0.16: 'R', 0.18: 'T', 0.2: 'T', 0.25: 'T', 0.3: 'T', 0.35: 'AT', 0.4: 'T', 0.45: 'R', 0.5: 'R', 0.55: 'R'}
C4 @0.0005 V/div: wave min/mean/max -0.216/+0.088/+0.392 mV; levels with status other than Ready: [0.2, 0.25, 0.3, 0.35, 0.4]
    {0.1: 'R', 0.12: 'R', 0.14: 'R', 0.16: 'R', 0.18: 'R', 0.2: 'T', 0.25: 'AT', 0.3: 'AT', 0.35: 'T', 0.4: 'T', 0.45: 'R', 0.5: 'R', 0.55: 'R'}
```

### DVM, counter and simple measurements, CH2-CH4 (raw log of the check; the first measurement after a range change is stale)

```
C2 0.002 V/div: wave mean +0.0009 mV std 0.0663 mV pkpk 0.608 mV rms 0.0663 mV max +0.292 min -0.317
   measure#0: {'MEAN': '1.5396E-03', 'RMS': '5.6189E-03', 'PKPK': '5.000E-02', 'STDEV': '5.4039E-03', 'MAX': '2.500E-02', 'MIN': '-2.9167E-04', 'FREQ': '5.4187544E+04'} []
   measure#1: {'MEAN': '4.01807E-05', 'RMS': '7.59745E-05', 'PKPK': '6.2917E-04', 'STDEV': '6.44797E-05', 'MAX': '3.3750E-04', 'MIN': '-2.6667E-04', 'FREQ': '4.3314533E+04'} []
   measure#2: {'MEAN': '4.19268E-05', 'RMS': '7.63857E-05', 'PKPK': '6.2500E-04', 'STDEV': '6.38508E-05', 'MAX': '3.5833E-04', 'MIN': '-2.3750E-04', 'FREQ': '1.3044342E+04'} []
   dvm: {'DCavg': [4.91e-05, 4.59e-05, 4.78e-05, 4.78e-05], 'DCRMs': [4.78e-05, 7.94e-05, 8.19e-05, 7.86e-05], 'ACRMs': [7.86e-05, 6.68e-05, 6.68e-05, 6.71e-05], 'PKPK': [6.71e-05, 6.71e-05, 0.000762, 0.000762], 'AMPLitude': [0.000762, 0.000762, 0.000762, 0.000725]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C2 0.1 V/div: wave mean +0.8441 mV std 0.6089 mV pkpk 4.792 mV rms 1.0408 mV max +3.333 min -1.458
   measure#0: {'MEAN': '5.09501E-05', 'RMS': '8.21681E-05', 'PKPK': '5.9583E-04', 'STDEV': '6.44645E-05', 'MAX': '3.5833E-04', 'MIN': '-2.3750E-04', 'FREQ': '****'} []
   measure#1: {'MEAN': '8.8968E-04', 'RMS': '1.04984E-03', 'PKPK': '4.792E-03', 'STDEV': '5.5734E-04', 'MAX': '3.333E-03', 'MIN': '-1.458E-03', 'FREQ': '****'} []
   measure#2: {'MEAN': '8.8968E-04', 'RMS': '1.04984E-03', 'PKPK': '4.792E-03', 'STDEV': '5.5734E-04', 'MAX': '3.333E-03', 'MIN': '-1.458E-03', 'FREQ': '****'} []
   dvm: {'DCavg': [0.000468, 0.000495, 0.000639, 0.000639], 'DCRMs': [0.000677, 0.000808, 0.000767, 0.000736], 'ACRMs': [0.000736, 0.000486, 0.000476, 0.000476], 'PKPK': [0.000476, 0.000476, 0.00542, 0.00542], 'AMPLitude': [0.00542, 0.00542, 0.00563, 0.00563]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C2 1 V/div: wave mean +10.9295 mV std 5.6605 mV pkpk 52.083 mV rms 12.3083 mV max +35.417 min -16.667
   measure#0: {'MEAN': '8.8968E-04', 'RMS': '1.04984E-03', 'PKPK': '4.792E-03', 'STDEV': '5.5734E-04', 'MAX': '3.333E-03', 'MIN': '-1.458E-03', 'FREQ': '****'} []
   measure#1: {'MEAN': '8.5316E-03', 'RMS': '1.00818E-02', 'PKPK': '4.583E-02', 'STDEV': '5.3716E-03', 'MAX': '3.125E-02', 'MIN': '-1.250E-02', 'FREQ': '****'} []
   measure#2: {'MEAN': '9.6939E-03', 'RMS': '1.10703E-02', 'PKPK': '4.375E-02', 'STDEV': '5.3460E-03', 'MAX': '3.125E-02', 'MIN': '-1.250E-02', 'FREQ': '****'} []
   dvm: {'DCavg': [0.00563, 0.00563, 0.00572, 0.00632], 'DCRMs': [0.00632, 0.00766, 0.00868, 0.00831], 'ACRMs': [0.00831, 0.00473, 0.00467, 0.00467], 'PKPK': [0.00467, 0.00467, 0.0542, 0.0542], 'AMPLitude': [0.0542, 0.0542, 0.0521, 0.0521]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C3 0.002 V/div: wave mean +0.0217 mV std 0.0652 mV pkpk 0.621 mV rms 0.0687 mV max +0.321 min -0.300
   measure#0: {'MEAN': '9.7957E-03', 'RMS': '1.12785E-02', 'PKPK': '5.000E-02', 'STDEV': '5.5901E-03', 'MAX': '3.333E-02', 'MIN': '-1.667E-02', 'FREQ': '****'} []
   measure#1: {'MEAN': '9.7957E-03', 'RMS': '1.12785E-02', 'PKPK': '5.000E-02', 'STDEV': '5.5901E-03', 'MAX': '3.333E-02', 'MIN': '-1.667E-02', 'FREQ': '1.9736782E+04'} []
   measure#2: {'MEAN': '6.28403E-05', 'RMS': '9.08550E-05', 'PKPK': '6.0000E-04', 'STDEV': '6.56180E-05', 'MAX': '3.6667E-04', 'MIN': '-2.3333E-04', 'FREQ': '1.9736782E+04'} []
   dvm: {'DCavg': [6.48e-05, 8.19e-05, 7.72e-05, 7.72e-05], 'DCRMs': [7.72e-05, 0.000104, 0.000103, 9.8e-05], 'ACRMs': [9.8e-05, 6.9e-05, 6.71e-05, 6.71e-05], 'PKPK': [6.71e-05, 6.71e-05, 0.000737, 0.000737], 'AMPLitude': [0.000737, 0.000737, 0.000733, 0.000733]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C3 0.1 V/div: wave mean +0.6577 mV std 0.5546 mV pkpk 4.583 mV rms 0.8604 mV max +2.917 min -1.667
   measure#0: {'MEAN': '6.28403E-05', 'RMS': '9.08550E-05', 'PKPK': '6.0000E-04', 'STDEV': '6.56180E-05', 'MAX': '3.6667E-04', 'MIN': '-2.3333E-04', 'FREQ': '1.9736782E+04'} []
   measure#1: {'MEAN': '6.28403E-05', 'RMS': '9.08550E-05', 'PKPK': '6.0000E-04', 'STDEV': '6.56180E-05', 'MAX': '3.6667E-04', 'MIN': '-2.3333E-04', 'FREQ': '1.9736782E+04'} []
   measure#2: {'MEAN': '6.28403E-05', 'RMS': '9.08550E-05', 'PKPK': '6.0000E-04', 'STDEV': '6.56180E-05', 'MAX': '3.6667E-04', 'MIN': '-2.3333E-04', 'FREQ': '1.9736782E+04'} []
   dvm: {'DCavg': [0.000733, 0.000877, 0.000877, 0.000921], 'DCRMs': [0.000927, 0.000927, 0.000904, 0.001], 'ACRMs': [0.001, 0.000503, 0.000508, 0.000508], 'PKPK': [0.000508, 0.000508, 0.00521, 0.00521], 'AMPLitude': [0.00521, 0.00521, 0.00521, 0.00521]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C3 1 V/div: wave mean +8.1922 mV std 5.1080 mV pkpk 47.917 mV rms 9.6542 mV max +31.250 min -16.667
   measure#0: {'MEAN': '6.28403E-05', 'RMS': '9.08550E-05', 'PKPK': '6.0000E-04', 'STDEV': '6.56180E-05', 'MAX': '3.6667E-04', 'MIN': '-2.3333E-04', 'FREQ': '****'} []
   measure#1: {'MEAN': '8.0873E-03', 'RMS': '9.5771E-03', 'PKPK': '4.583E-02', 'STDEV': '5.1300E-03', 'MAX': '3.125E-02', 'MIN': '-1.458E-02', 'FREQ': '****'} []
   measure#2: {'MEAN': '8.0873E-03', 'RMS': '9.5771E-03', 'PKPK': '4.583E-02', 'STDEV': '5.1300E-03', 'MAX': '3.125E-02', 'MIN': '-1.667E-02', 'FREQ': '****'} []
   dvm: {'DCavg': [0.0104, 0.0094, 0.00978, 0.00978], 'DCRMs': [0.00978, 0.00978, 0.0101, 0.00917], 'ACRMs': [0.00917, 0.00535, 0.00529, 0.00529], 'PKPK': [0.00529, 0.00529, 0.0563, 0.0563], 'AMPLitude': [0.0563, 0.0563, 0.0542, 0.0542]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C4 0.002 V/div: wave mean +0.0591 mV std 0.0635 mV pkpk 0.575 mV rms 0.0868 mV max +0.346 min -0.229
   measure#0: {'MEAN': '7.3877E-03', 'RMS': '9.2018E-03', 'PKPK': '4.792E-02', 'STDEV': '5.4860E-03', 'MAX': '3.125E-02', 'MIN': '-1.667E-02', 'FREQ': '****'} []
   measure#1: {'MEAN': '7.3877E-03', 'RMS': '9.2018E-03', 'PKPK': '4.792E-02', 'STDEV': '5.4860E-03', 'MAX': '3.125E-02', 'MIN': '-1.667E-02', 'FREQ': '****'} []
   measure#2: {'MEAN': '7.3877E-03', 'RMS': '9.2018E-03', 'PKPK': '4.792E-02', 'STDEV': '5.4860E-03', 'MAX': '3.125E-02', 'MIN': '-1.667E-02', 'FREQ': '****'} []
   dvm: {'DCavg': [6.18e-05, 5.64e-05, 5.64e-05, 5.6e-05], 'DCRMs': [9.35e-05, 9.35e-05, 9e-05, 8.93e-05], 'ACRMs': [8.93e-05, 6.65e-05, 6.62e-05, 6.62e-05], 'PKPK': [6.62e-05, 6.62e-05, 0.000717, 0.000717], 'AMPLitude': [0.000717, 0.000717, 0.000725, 0.000725]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C4 0.1 V/div: wave mean +0.2292 mV std 0.5439 mV pkpk 5.208 mV rms 0.5902 mV max +3.125 min -2.083
   measure#0: {'MEAN': '7.3877E-03', 'RMS': '9.2018E-03', 'PKPK': '4.792E-02', 'STDEV': '5.4860E-03', 'MAX': '3.125E-02', 'MIN': '-1.667E-02', 'FREQ': '****'} []
   measure#1: {'MEAN': '2.4332E-04', 'RMS': '5.9051E-04', 'PKPK': '4.792E-03', 'STDEV': '5.3806E-04', 'MAX': '2.500E-03', 'MIN': '-2.292E-03', 'FREQ': '****'} []
   measure#2: {'MEAN': '1.5915E-04', 'RMS': '5.5744E-04', 'PKPK': '4.792E-03', 'STDEV': '5.3424E-04', 'MAX': '2.708E-03', 'MIN': '-2.083E-03', 'FREQ': '****'} []
   dvm: {'DCavg': [0.000725, -5.93e-05, -1.88e-05, -1.88e-05], 'DCRMs': [-1.88e-05, 0.000462, 0.000467, 0.000482], 'ACRMs': [0.000482, 0.000458, 0.000462, 0.000462], 'PKPK': [0.000462, 0.000462, 0.00521, 0.00521], 'AMPLitude': [0.00521, 0.00521, 0.00521, 0.005]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
C4 1 V/div: wave mean +2.2446 mV std 5.5687 mV pkpk 47.917 mV rms 6.0041 mV max +27.083 min -20.833
   measure#0: {'MEAN': '1.9928E-04', 'RMS': '6.0308E-04', 'PKPK': '5.000E-03', 'STDEV': '5.6920E-04', 'MAX': '2.917E-03', 'MIN': '-2.083E-02', 'FREQ': '****'} []
   measure#1: {'MEAN': '2.4263E-03', 'RMS': '6.4452E-03', 'PKPK': '4.792E-02', 'STDEV': '5.9710E-03', 'MAX': '2.708E-02', 'MIN': '-2.083E-02', 'FREQ': '****'} []
   measure#2: {'MEAN': '2.1976E-03', 'RMS': '6.6660E-03', 'PKPK': '5.000E-02', 'STDEV': '6.2933E-03', 'MAX': '2.708E-02', 'MIN': '-2.292E-02', 'FREQ': '****'} []
   dvm: {'DCavg': [0.005, -0.00229, -0.00141, -0.00141], 'DCRMs': [-0.00141, 0.00474, 0.00452, 0.00451], 'ACRMs': [0.00451, 0.00446, 0.00447, 0.00447], 'PKPK': [0.00447, 0.00447, 0.0479, 0.0479], 'AMPLitude': [0.0479, 0.0479, 0.0479, 0.0479]}
   counter: [1.0, 1.0, 1.0, 1.0, 1.0] FREQuency
```

## Appendix: post-calibration tables (2026-12-08)

Generated by a script from the saved analysis of the pre-calibration and post-calibration records; no number is copied by hand. "Pre" is the run of 2026-12-07 tabulated above, "post" the re-run after the self-calibration. Pass A and pass B are the two complete 14-step sweeps of each run. Same conditions as the tables above.

### Noise rms (uV), mean of both passes: pre -> post (change)

| V/div | CH1 | CH2 | CH3 | CH4 |
|---|---|---|---|---|
| 0.5 mV | 63.9 -> 63.1 (-1.3 %) | 65.9 -> 66.6 (+1.1 %) | 65.1 -> 63.2 (-2.9 %) | 63.7 -> 62.9 (-1.3 %) |
| 1 mV | 65.7 -> 63.2 (-3.7 %) | 65.8 -> 64.2 (-2.4 %) | 65.4 -> 64.6 (-1.3 %) | 67.0 -> 64.3 (-4.0 %) |
| 2 mV | 65.6 -> 63.9 (-2.6 %) | 64.6 -> 65.2 (+1.0 %) | 63.6 -> 65.3 (+2.8 %) | 64.1 -> 64.1 (-0.1 %) |
| 5 mV | 66.5 -> 69.0 (+3.8 %) | 67.8 -> 68.6 (+1.1 %) | 68.4 -> 66.2 (-3.2 %) | 70.9 -> 69.3 (-2.3 %) |
| 10 mV | 115.0 -> 111.2 (-3.3 %) | 114.4 -> 114.2 (-0.1 %) | 112.8 -> 111.7 (-1.0 %) | 118.7 -> 113.3 (-4.5 %) |
| 20 mV | 143.8 -> 149.4 (+3.8 %) | 143.6 -> 148.5 (+3.4 %) | 143.7 -> 147.1 (+2.4 %) | 153.0 -> 153.5 (+0.4 %) |
| 50 mV | 273.6 -> 299.2 (+9.4 %) | 319.5 -> 287.3 (-10.1 %) | 276.8 -> 276.5 (-0.1 %) | 314.7 -> 301.0 (-4.3 %) |
| 100 mV | 530.9 -> 543.2 (+2.3 %) | 549.1 -> 573.2 (+4.4 %) | 536.6 -> 550.2 (+2.5 %) | 600.9 -> 561.4 (-6.6 %) |
| 200 mV | 1472.9 -> 1423.8 (-3.3 %) | 1406.6 -> 1513.1 (+7.6 %) | 1436.9 -> 1499.1 (+4.3 %) | 1532.0 -> 1577.8 (+3.0 %) |
| 500 mV | 2728.1 -> 2675.6 (-1.9 %) | 2898.2 -> 2858.4 (-1.4 %) | 2701.6 -> 2888.4 (+6.9 %) | 2945.3 -> 3126.8 (+6.2 %) |
| 1 V | 5036.9 -> 5499.3 (+9.2 %) | 5481.7 -> 5410.3 (-1.3 %) | 5374.8 -> 5208.2 (-3.1 %) | 5925.2 -> 5660.6 (-4.5 %) |
| 2 V | 14977.4 -> 14930.2 (-0.3 %) | 16212.6 -> 14937.9 (-7.9 %) | 13219.5 -> 12955.4 (-2.0 %) | 13713.7 -> 13391.9 (-2.3 %) |
| 5 V | 24356.0 -> 24574.4 (+0.9 %) | 30840.4 -> 29488.7 (-4.4 %) | 23665.9 -> 23544.6 (-0.5 %) | 26324.0 -> 27071.9 (+2.8 %) |
| 10 V | 52991.8 -> 56451.3 (+6.5 %) | 54279.7 -> 56398.3 (+3.9 %) | 44173.1 -> 46669.3 (+5.7 %) | 45509.3 -> 47953.5 (+5.4 %) |

### Noise rms (uV) after calibration, pass A / pass B

| V/div | CH1 | CH2 | CH3 | CH4 |
|---|---|---|---|---|
| 0.5 mV | 63.0 / 63.2 | 66.5 / 66.8 | 63.6 / 62.8 | 63.2 / 62.5 |
| 1 mV | 63.4 / 63.1 | 64.1 / 64.4 | 65.0 / 64.2 | 63.9 / 64.7 |
| 2 mV | 65.0 / 62.9 | 66.6 / 63.9 | 67.8 / 62.9 | 64.0 / 64.2 |
| 5 mV | 69.8 / 68.3 | 68.4 / 68.8 | 66.6 / 65.8 | 68.6 / 69.9 |
| 10 mV | 110.6 / 111.8 | 112.9 / 115.6 | 112.9 / 110.4 | 114.0 / 112.6 |
| 20 mV | 149.5 / 149.3 | 146.7 / 150.2 | 144.9 / 149.2 | 151.6 / 155.4 |
| 50 mV | 293.2 / 305.3 | 290.6 / 284.1 | 298.8 / 254.2 | 294.5 / 307.6 |
| 100 mV | 522.1 / 564.3 | 536.1 / 610.3 | 573.5 / 526.9 | 554.3 / 568.5 |
| 200 mV | 1422.8 / 1424.9 | 1527.6 / 1498.5 | 1442.5 / 1555.8 | 1639.9 / 1515.7 |
| 500 mV | 2673.8 / 2677.5 | 3000.1 / 2716.7 | 2894.3 / 2882.5 | 3121.6 / 3132.0 |
| 1 V | 5399.5 / 5599.1 | 5421.0 / 5399.6 | 5221.0 / 5195.3 | 5826.2 / 5495.0 |
| 2 V | 14996.8 / 14863.7 | 15031.8 / 14844.1 | 12960.8 / 12950.0 | 13370.0 / 13413.9 |
| 5 V | 24649.8 / 24499.0 | 29921.4 / 29056.0 | 23378.7 / 23710.5 | 25761.8 / 28381.9 |
| 10 V | 54327.3 / 58575.4 | 56485.4 / 56311.1 | 46672.0 / 46666.6 | 47498.9 / 48408.2 |

### Largest pass A to pass B difference of the noise rms of one channel (%), per range

| V/div | pre | post |
|---|---|---|
| 0.5 mV | 3.3 | 1.3 |
| 1 mV | 6.0 | 1.3 |
| 2 mV | 3.8 | 7.9 |
| 5 mV | 3.7 | 2.2 |
| 10 mV | 4.4 | 2.3 |
| 20 mV | 3.7 | 2.9 |
| 50 mV | 8.0 | 17.5 |
| 100 mV | 14.5 | 12.2 |
| 200 mV | 5.8 | 8.2 |
| 500 mV | 5.3 | 10.4 |
| 1 V | 13.8 | 6.0 |
| 2 V | 4.3 | 1.3 |
| 5 V | 4.8 | 9.2 |
| 10 V | 5.3 | 7.3 |

### Noise of CH1 and CH2 against CH3 and CH4: (CH1+CH2)/(CH3+CH4) - 1, mean of the passes (pass A, pass B)

| V/div | pre | post |
|---|---|---|
| 0.5 mV | +0.8 % (+2.8, -1.1) | +2.8 % (+2.1, +3.6) |
| 1 mV | -0.7 % (-1.9, +0.5) | -1.1 % (-1.1, -1.1) |
| 2 mV | +2.0 % (+0.5, +3.5) | -0.2 % (-0.2, -0.2) |
| 5 mV | -3.6 % (-5.3, -1.7) | +1.6 % (+2.2, +1.0) |
| 10 mV | -0.9 % (-2.2, +0.4) | +0.2 % (-1.5, +2.0) |
| 20 mV | -3.1 % (-3.4, -2.9) | -0.9 % (-0.1, -1.7) |
| 50 mV | +0.3 % (-2.5, +3.1) | +1.6 % (-1.6, +4.9) |
| 100 mV | -5.1 % (+3.1, -12.2) | +0.4 % (-6.2, +7.2) |
| 200 mV | -3.0 % (-5.6, -0.3) | -4.6 % (-4.3, -4.8) |
| 500 mV | -0.4 % (+0.4, -1.1) | -8.0 % (-5.7, -10.3) |
| 1 V | -6.9 % (-3.7, -9.8) | +0.4 % (-2.1, +2.9) |
| 2 V | +15.8 % (+18.6, +13.1) | +13.4 % (+14.0, +12.7) |
| 5 V | +10.4 % (+6.4, +14.6) | +6.8 % (+11.1, +2.8) |
| 10 V | +19.6 % (+20.8, +18.5) | +19.3 % (+17.7, +20.8) |

### Mean offset (mV) at zero offset setting after calibration, pass A / pass B, with the datasheet offset-accuracy limit

| V/div | CH1 | CH2 | CH3 | CH4 | spec limit at 0 V offset |
|---|---|---|---|---|---|
| 0.5 mV | -0.04 / -0.02 | +0.05 / +0.01 | +0.03 / +0.04 | +0.10 / +0.07 | ±1.0 |
| 1 mV | -0.03 / -0.03 | -0.04 / +0.01 | +0.03 / +0.04 | +0.08 / +0.08 | ±1.0 |
| 2 mV | -0.01 / -0.02 | +0.02 / +0.04 | +0.00 / -0.04 | +0.09 / +0.06 | ±1.1 |
| 5 mV | -0.05 / -0.06 | -0.01 / +0.01 | -0.02 / -0.05 | +0.08 / +0.10 | ±1.2 |
| 10 mV | +0.18 / +0.10 | +0.11 / +0.05 | -0.02 / +0.01 | -0.04 / -0.08 | ±1.4 |
| 20 mV | +0.11 / +0.09 | -0.01 / +0.07 | +0.15 / +0.04 | +0.08 / +0.04 | ±1.8 |
| 50 mV | +0.38 / +0.44 | +0.28 / +0.49 | -0.14 / +0.05 | +0.49 / +0.39 | ±3.0 |
| 100 mV | +0.56 / +0.77 | +1.05 / +1.09 | -0.08 / -0.23 | +0.31 / +0.51 | ±5.0 |
| 200 mV | +1.17 / +1.95 | +0.63 / +1.61 | +1.02 / +0.83 | +1.00 / +1.21 | ±9.0 |
| 500 mV | +0.92 / +5.44 | +2.92 / +2.87 | -1.61 / -1.42 | +3.91 / +3.19 | ±21.0 |
| 1 V | +6.66 / +5.80 | +10.14 / +11.76 | -1.35 / -2.68 | +4.70 / +5.92 | ±41.0 |
| 2 V | +8.59 / +10.64 | +12.79 / +16.27 | -12.92 / -14.23 | -15.32 / -16.46 | ±81.0 |
| 5 V | +23.65 / +24.11 | +28.52 / +21.26 | -22.31 / -14.58 | +4.85 / -4.69 | ±201.0 |
| 10 V | +81.43 / +54.04 | +51.62 / +44.35 | -36.97 / -19.23 | -6.03 / +9.39 | ±401.0 |

### Mean offset (mV) at zero offset setting, mean of both passes: pre -> post (change in 12-bit LSB)

| V/div | CH1 | CH2 | CH3 | CH4 | 1 LSB (mV) |
|---|---|---|---|---|---|
| 0.5 mV | +0.02 -> -0.03 (-48.0) | +0.02 -> +0.03 (+5.2) | +0.08 -> +0.03 (-48.6) | +0.09 -> +0.08 (-5.6) | 0.001042 |
| 1 mV | +0.04 -> -0.03 (-32.7) | +0.03 -> -0.02 (-24.2) | +0.06 -> +0.03 (-11.2) | +0.09 -> +0.08 (-5.2) | 0.002083 |
| 2 mV | +0.05 -> -0.02 (-16.5) | +0.05 -> +0.03 (-4.8) | +0.05 -> -0.02 (-17.1) | +0.09 -> +0.07 (-5.3) | 0.004167 |
| 5 mV | +0.08 -> -0.06 (-13.0) | +0.06 -> -0.00 (-6.2) | +0.05 -> -0.03 (-8.3) | +0.09 -> +0.09 (-0.6) | 0.01042 |
| 10 mV | +0.02 -> +0.14 (+5.6) | +0.10 -> +0.08 (-1.2) | +0.03 -> -0.00 (-1.6) | +0.17 -> -0.06 (-11.0) | 0.02083 |
| 20 mV | +0.21 -> +0.10 (-2.6) | +0.24 -> +0.03 (-5.0) | +0.26 -> +0.10 (-3.8) | +0.17 -> +0.06 (-2.7) | 0.04167 |
| 50 mV | +0.59 -> +0.41 (-1.7) | +0.29 -> +0.38 (+0.9) | +0.65 -> -0.05 (-6.7) | +0.04 -> +0.44 (+3.8) | 0.1042 |
| 100 mV | +0.14 -> +0.66 (+2.5) | +0.73 -> +1.07 (+1.6) | +0.79 -> -0.16 (-4.5) | +0.26 -> +0.41 (+0.7) | 0.2083 |
| 200 mV | +2.24 -> +1.56 (-1.6) | +2.77 -> +1.12 (-4.0) | +1.31 -> +0.92 (-0.9) | +1.95 -> +1.11 (-2.0) | 0.4167 |
| 500 mV | +5.21 -> +3.18 (-1.9) | +3.06 -> +2.89 (-0.2) | +4.97 -> -1.51 (-6.2) | +0.25 -> +3.55 (+3.2) | 1.042 |
| 1 V | -1.83 -> +6.23 (+3.9) | +9.15 -> +10.95 (+0.9) | +4.18 -> -2.02 (-3.0) | +1.55 -> +5.31 (+1.8) | 2.083 |
| 2 V | +15.04 -> +9.62 (-1.3) | +15.36 -> +14.53 (-0.2) | +0.41 -> -13.58 (-3.4) | +10.36 -> -15.89 (-6.3) | 4.167 |
| 5 V | +1.36 -> +23.88 (+2.2) | +33.40 -> +24.89 (-0.8) | -3.76 -> -18.45 (-1.4) | +23.36 -> +0.08 (-2.2) | 10.42 |
| 10 V | +1.41 -> +67.74 (+3.2) | +79.15 -> +47.98 (-1.5) | -1.19 -> -28.10 (-1.3) | +9.24 -> +1.68 (-0.4) | 20.83 |

### Offset-DAC linearity after calibration (run 1): fits of reported voltage against offset setting (-4 to +4 divisions)

Same columns as the pre-calibration table above, with the pre-calibration slope repeated for comparison.

| V/div | Channel | slope pre | slope post | intercept (mV) | max residual (div) | largest reported error (mV) | spec limit there (mV) | error / limit |
|---|---|---|---|---|---|---|---|---|
| 2 mV | CH1 | 1.0047 | 1.0043 | +0.016 | 0.0148 | +0.06 | 1.1 | 0.05 |
| 2 mV | CH2 | 0.9980 | 1.0030 | +0.061 | 0.0141 | +0.10 | 1.1 | 0.09 |
| 2 mV | CH3 | 1.0018 | 1.0033 | -0.015 | 0.0183 | -0.06 | 1.1 | 0.05 |
| 2 mV | CH4 | 1.0016 | 1.0021 | +0.072 | 0.0285 | +0.11 | 1.1 | 0.10 |
| 50 mV | CH1 | 1.0037 | 1.0035 | +0.507 | 0.0052 | +1.38 | 4.0 | 0.35 |
| 50 mV | CH2 | 1.0011 | 1.0028 | +0.470 | 0.0082 | +1.44 | 4.0 | 0.36 |
| 50 mV | CH3 | 1.0033 | 1.0012 | -0.093 | 0.0058 | +0.44 | 4.0 | 0.11 |
| 50 mV | CH4 | 1.0014 | 1.0001 | +0.433 | 0.0013 | +0.47 | 3.0 | 0.16 |
| 1 V | CH1 | 1.0031 | 1.0033 | +5.718 | 0.0043 | +18.02 | 61.0 | 0.30 |
| 1 V | CH2 | 1.0012 | 1.0033 | +10.585 | 0.0033 | +23.65 | 61.0 | 0.39 |
| 1 V | CH3 | 1.0017 | 1.0008 | -1.175 | 0.0047 | -6.66 | 46.0 | 0.14 |
| 1 V | CH4 | 1.0003 | 1.0005 | +3.228 | 0.0042 | +7.74 | 61.0 | 0.13 |
| 5 V | CH1 | 1.0017 | 0.9974 | +19.690 | 0.0016 | +78.93 | 301.0 | 0.26 |
| 5 V | CH2 | 1.0010 | 1.0030 | +37.289 | 0.0018 | +97.69 | 301.0 | 0.32 |
| 5 V | CH3 | 1.0009 | 0.9947 | -18.125 | 0.0028 | -114.39 | 301.0 | 0.38 |
| 5 V | CH4 | 0.9998 | 0.9917 | -0.686 | 0.0037 | +182.29 | 301.0 | 0.61 |

### Offset steps at 5 V/div: reported voltage of the open input (mV) at each offset setting, before and in three runs after calibration

Spec limit: ±201 mV at 0 V, ±226 mV at ±5 V, ±276 mV at ±15 V, ±301 mV at ±20 V. "Largest error / limit" is the largest ratio over the seven steps of that run.

| Channel | Run | slope | -20 V | -15 V | -5 V | 0 V | +5 V | +15 V | +20 V | largest error / limit |
|---|---|---|---|---|---|---|---|---|---|---|
| CH1 | pre | 1.0017 | -20.3 | -35.2 | -11.9 | -10.1 | -5.4 | +22.9 | +46.0 | 0.15 |
| CH1 | post, run 1 | 0.9974 | +78.9 | +51.8 | +37.2 | +11.6 | +2.8 | -20.0 | -24.5 | 0.26 |
| CH1 | post, run 2 | 0.9972 | +80.9 | +57.8 | +31.4 | +9.6 | -2.4 | -31.3 | -23.5 | 0.27 |
| CH1 | post, run 3 | 0.9978 | +73.1 | +56.1 | +20.6 | +23.0 | +4.6 | -19.9 | -9.1 | 0.24 |
| CH2 | pre | 1.0010 | +7.4 | +7.7 | +5.4 | +20.8 | +32.5 | +29.6 | +49.8 | 0.17 |
| CH2 | post, run 1 | 1.0030 | -17.3 | -10.7 | +13.5 | +31.9 | +61.5 | +84.3 | +97.7 | 0.32 |
| CH2 | post, run 2 | 1.0028 | -19.9 | -6.7 | +15.0 | +38.5 | +47.2 | +68.5 | +94.8 | 0.31 |
| CH2 | post, run 3 | 1.0031 | -15.4 | -13.5 | +15.4 | +24.8 | +59.1 | +91.5 | +95.4 | 0.33 |
| CH3 | pre | 1.0009 | -1.0 | -23.0 | -11.6 | -1.0 | +7.8 | +17.2 | +25.1 | 0.08 |
| CH3 | post, run 1 | 0.9947 | +101.5 | +50.0 | +2.2 | -18.7 | -42.6 | -104.8 | -114.4 | 0.38 |
| CH3 | post, run 2 | 0.9946 | +102.1 | +52.1 | +1.1 | -39.4 | -35.7 | -112.3 | -113.8 | 0.41 |
| CH3 | post, run 3 | 0.9944 | +104.3 | +71.8 | +5.8 | -25.0 | -22.5 | -107.7 | -119.3 | 0.40 |
| CH4 | pre | 0.9998 | +49.4 | +21.8 | +22.9 | +11.4 | +23.1 | +28.5 | +29.6 | 0.16 |
| CH4 | post, run 1 | 0.9917 | +182.3 | +104.8 | +37.4 | +1.2 | -44.4 | -119.9 | -166.1 | 0.61 |
| CH4 | post, run 2 | 0.9917 | +185.7 | +123.3 | +47.4 | +5.3 | -34.6 | -116.3 | -156.6 | 0.62 |
| CH4 | post, run 3 | 0.9914 | +187.5 | +118.6 | +48.0 | +0.2 | -42.1 | -125.9 | -167.1 | 0.62 |

### Bandwidth limit and GND coupling at 2 mV/div after calibration (mean of three, range of the three ratios)

| Channel | FULL (µV) | 20M (µV) | 20M / FULL | 200M (µV) | 200M / FULL | GND (µV) | GND / FULL |
|---|---|---|---|---|---|---|---|
| CH1 | 62.4 | 29.0 | 0.464 (0.434-0.525) | 47.7 | 0.765 (0.750-0.784) | 22.9 | 0.367 (0.350-0.395) |
| CH2 | 64.9 | 30.0 | 0.462 (0.410-0.526) | 49.7 | 0.766 (0.744-0.797) | 23.0 | 0.354 (0.345-0.370) |
| CH3 | 64.3 | 27.9 | 0.434 (0.402-0.470) | 50.0 | 0.779 (0.750-0.821) | 22.9 | 0.355 (0.343-0.374) |
| CH4 | 63.7 | 29.8 | 0.468 (0.441-0.499) | 49.5 | 0.777 (0.750-0.798) | 24.6 | 0.386 (0.366-0.396) |

### Bandwidth limit, AC and GND coupling at 100 mV/div and 1 V/div after calibration

| V/div | Channel | FULL (µV) | 20M / FULL | 200M / FULL | AC / FULL | GND / FULL |
|---|---|---|---|---|---|---|
| 100 mV | CH1 | 567 | 0.835 | 1.030 | 0.955 | 0.883 |
| 100 mV | CH2 | 551 | 0.895 | 1.063 | 1.028 | 0.895 |
| 100 mV | CH3 | 526 | 0.901 | 1.107 | 1.060 | 0.864 |
| 100 mV | CH4 | 568 | 0.950 | 1.087 | 1.023 | 0.986 |
| 1 V | CH1 | 5704 | 0.854 | 1.053 | 0.952 | 0.859 |
| 1 V | CH2 | 5332 | 0.919 | 1.032 | 1.012 | 0.885 |
| 1 V | CH3 | 5753 | 0.845 | 1.026 | 0.989 | 0.836 |
| 1 V | CH4 | 5343 | 0.922 | 1.107 | 1.012 | 0.941 |

### Coupling, invert and offset position at 2 mV/div after calibration (mean in mV; position in divisions)

| Channel | DC | AC | GND | invert, offset 0 | invert, offset +1 div (position, div) | no invert, offset +1 div (position, div) |
|---|---|---|---|---|---|---|
| CH1 | +0.012 | -0.019 | -0.014 | +0.041 | +1.017 | +1.001 |
| CH2 | +0.046 | -0.046 | +0.035 | -0.046 | +0.995 | +1.039 |
| CH3 | -0.019 | -0.050 | -0.022 | +0.015 | +1.011 | +1.011 |
| CH4 | +0.036 | +0.025 | +0.040 | -0.048 | +0.986 | +1.043 |

### Coupling, invert and offset position at 1 V/div after calibration (mean in mV; position in divisions)

| Channel | DC | AC | GND | invert, offset 0 | invert, offset +1 div (position, div) | no invert, offset +1 div (position, div) |
|---|---|---|---|---|---|---|
| CH1 | +6.19 | +4.36 | +5.09 | -7.18 | +0.996 | +1.009 |
| CH2 | +8.77 | +9.96 | +9.50 | -11.22 | +0.989 | +1.014 |
| CH3 | -0.85 | -0.16 | +0.05 | -0.01 | +0.999 | +1.001 |
| CH4 | +4.27 | +6.24 | +7.90 | -8.72 | +0.993 | +1.005 |

### Trigger level windows after calibration (NORMAL, rising edge, 0.5 mV/div): status per level, R = Ready, T = Trig'd, A = Auto

```
C1 @0.0005 V/div: wave min/mean/max -0.313/-0.011/+0.310 mV; levels with status other than Ready: [0.12, 0.14, 0.16, 0.18, 0.2, 0.25, 0.3, 0.35]
    {0.1: 'R', 0.12: 'RT', 0.14: 'T', 0.16: 'T', 0.18: 'T', 0.2: 'T', 0.25: 'AT', 0.3: 'T', 0.35: 'T', 0.4: 'R', 0.45: 'R', 0.5: 'R', 0.55: 'R'}
C2 @0.0005 V/div: wave min/mean/max -0.345/-0.028/+0.277 mV; levels with status other than Ready: [0.12, 0.14, 0.16, 0.18, 0.2, 0.25, 0.3, 0.35, 0.4]
    {0.1: 'R', 0.12: 'T', 0.14: 'T', 0.16: 'T', 0.18: 'T', 0.2: 'T', 0.25: 'T', 0.3: 'AT', 0.35: 'T', 0.4: 'RT', 0.45: 'R', 0.5: 'R', 0.55: 'R'}
C3 @0.0005 V/div: wave min/mean/max -0.288/+0.049/+0.317 mV; levels with status other than Ready: [0.16, 0.18, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45]
    {0.1: 'R', 0.12: 'R', 0.14: 'R', 0.16: 'RT', 0.18: 'T', 0.2: 'T', 0.25: 'T', 0.3: 'T', 0.35: 'T', 0.4: 'T', 0.45: 'RT', 0.5: 'R', 0.55: 'R'}
C4 @0.0005 V/div: wave min/mean/max -0.240/+0.062/+0.349 mV; levels with status other than Ready: [0.18, 0.2, 0.25, 0.3, 0.35, 0.4]
    {0.1: 'R', 0.12: 'R', 0.14: 'R', 0.16: 'R', 0.18: 'T', 0.2: 'T', 0.25: 'T', 0.3: 'T', 0.35: 'T', 0.4: 'T', 0.45: 'R', 0.5: 'R', 0.55: 'R'}
```

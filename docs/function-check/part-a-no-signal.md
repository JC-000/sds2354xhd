# Function check, part A: nothing connected to the inputs

Unit: Siglent SDS2354X HD, no options reported. The unit arrived in a damaged
shipping box. This part covers what can be checked remotely with all four
inputs and all outputs open. Part B (a signal is needed) is planned at the end.

This file is the summary. The full per-range tables are in the appendix.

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
- No missing or stuck codes, clipping or spikes in 112 records. The only tonal
  feature is a small interleaving spur at fs/4, the same on all channels.
- The instrument never hung, timed out or queued an unexpected error.

Weak points, none disqualifying:

- CH2 has a larger repeatable DC offset at 5 and 10 V/div (about +33 mV, and
  +58 to +100 mV), inside the +/-201 and +/-401 mV limits. CH4 shows it less.
- CH1 and CH2 are noisier than CH3 and CH4 at the top ranges: (CH1+CH2)/(CH3+CH4)
  is +13 to +19 % at 2 V/div (+16 % mean of the passes), +6 to +15 % at 5 V/div
  (+10 %) and +19 to +21 % at 10 V/div (+20 %); at 1 V/div and below the
  per-pass figure runs from -12.2 % (100 mV/div, pass B) to +3.5 %, and the means of the
  passes are within +/-7 %. The pairing matches the ADC sharing. There is no spec to judge it
  against.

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

## Anomalies

Classification: (likely hardware), (likely firmware or driver), (expected).

1. **CH2 offset and noise outliers at the top ranges; CH1/CH2 noisier than
   CH3/CH4** (likely hardware, tolerance level). All inside the datasheet
   offset limits (largest 0.25 of the limit). Whether this is shipping damage
   or ordinary unit variation cannot be told without part B.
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

## Driver findings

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
- whether calibration is current (self-calibration and self-test not run);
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

## Appendix: full tables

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

# SDS2354X HD: SCPI command matrix (hardware-verified against the guide)

> Note: the JSON next to this file keeps only facts (headers, forms, terse syntax, allowed values, guide page) and
> what this instrument answered. Descriptions and prose from the guide are intentionally omitted; see the guide
> revision named below.

**This is the record of the 2026-12-07 run.** Later findings differ from it: `:CURSor:MITem?` is the only known hanging query
(the `:TRIGger:PATTern:INPut` setter was followed by USB write timeouts; `:CURSor:IXDelta?` got no reply and `-200` with the unit alive), the cursor value queries answer with cursors on, and many
queries and setters not sent here have been since. Current state: ../surface-status.md, ../protocol-notes.md and ../safety.md.

Source of truth for the command list: Siglent "SDS Series Digital Oscilloscope Programming Guide",
revision **EN11G** (855 pp), fetched from
`https://www.int.siglent.com/u_file/document/SDS5000X_ProgrammingGuide_EN11G.pdf`.
Instrument: SDS2354X HD, firmware string `2.5.0.1.2.3.4`, `*OPT?` = eleven zeros.
Machine-readable companion: `command-matrix.json` (one entry per guide command, plus the SDG-style WGEN
commands, the handheld-only METEr commands and a few undocumented common commands).

Everything here was collected over USBTMC with queries only (plus `*CLS`, `:WAV:SOUR`, `:WAV:WIDT` and one
authorised restore, see below). Serials, IPs and MACs are redacted as `<serial>`, `<ip>`, `<mac>`.

Result vocabulary in the JSON: `answered`, `no_reply`, `error:<code>`, `not_sent:<reason>`,
`write_only_untested`. A header counts as `answered` when at least one variant (channel index, argument)
answered; per-variant rows are in `variants`.

## 1. Headline numbers

| Item | Count |
|---|---|
| Tree-style commands parsed from the guide | 680 (637 with a query form, 43 set-only) |
| Query form answered | 560 |
| No reply, `-113` undefined header | 5 (`:MEASure:DITMe<n>:EDGE1/EDGE2/SLOPe1/SLOPe2/THReshold1`) |
| No reply, hung the whole instrument | 2 (`:CURSor:IXDelta?`, `:CURSor:MITem?`) |
| No reply, `-200` execution error (instrument survived) | 1 (`:FUNCtion1:FILTer:HFRequency?`) |
| Not sent: sibling of a `-200`/`-113` family mark | 2 (`:FUNCtion<x>:FILTer:LFRequency`, `:MEASure:DITMe<n>:THReshold2`) |
| Not sent: cursor family hung the instrument | 52 |
| Not sent: computed-result query, feature off, same class as the hang | 14 |
| Not sent: action query | 1 (`:SYSTem:SELFCal?`) |
| Write-only (never sent) | 43 |
| METEr commands (SHS800X/SHS1000X handheld only) | 23 listed, not sent |
| WGEN (SDG-style) commands | 6, all answered |

Query rows (one per header x index x argument): 1062 planned, 859 actually sent. Median reply latency 3.0 ms.
Slow replies: `:PRINt? PNG,NORMal` 1.75 s (20,700-byte PNG), `:WAVeform:DATA?` about 150 to 270 ms for 10 to 20 kB.

## 2. The hang (read this first)

**What happened.** With the cursor subsystem OFF (`:CURSor?` = `OFF`), a guide-spelled value query hung the
entire instrument application.

Timeline (seconds relative to the last normal reply; wall-clock times are intentionally omitted):

| Time (relative to the last normal reply) | Event |
|---|---|
| T+0 s | Last normal reply: `:CURSor:YREFerence?` answered `OFFSet` in 2.9 ms. Before it, the four other CURSor queries (`:CURSor?`, `TAGStyle?`, `XREFerence?`, `YREFerence?`) all answered in under 3 ms. |
| T+8 s | `:CURSor:IXDelta?` sent (1.5 s timeout), no reply; sent again (6 s timeout), no reply. The error queue then held two `-200,"Execution error"` entries (one per attempt) and `SYST:ERR?` still answered, so the instrument was alive. |
| T+19 s | `:CURSor:MITem?` sent twice (1.5 s and 6 s), no reply. The following `SYST:ERR?` timed out. |
| T+28 s | Health check `*IDN?` (3 s, then 6 s): no reply. Scan stopped. |
| T+105 s to T+139 s | Recovery ladder, none worked: single `*IDN?` (no reply); `INITIATE_ABORT_BULK_IN` + `CHECK_ABORT_BULK_IN_STATUS` + `clear_halt` (control requests succeeded, `*IDN?` no reply); `INITIATE_CLEAR` + `CHECK_CLEAR_STATUS` (success, not pending, `*IDN?` no reply); close, 10 s wait, reopen (`*IDN?` no reply). The USB layer stayed alive throughout (enumerated, control transfers answered) while SCPI was dead. |
| later | Owner observations: the display stayed lit but the on-screen clock was frozen; touchscreen and front-panel buttons did nothing; unplugging the USB cable had no effect; a short press of the power button did nothing; only press-and-hold forced it off. So the **whole instrument application hung**, not only the SCPI task. |
| T+3173 s | After the owner's power-cycle the first `*IDN?` answered at once (no boot wait needed). |

Unresponsive for at least 52 minutes (T+8 s to the first reply at T+3173 s; the exact power-cycle time is not
known). All settings were back at the found defaults after the forced power-off (see section 3).

**Which query did it.** Evidence points at `:CURSor:MITem?`: after `:CURSor:IXDelta?` the instrument still
answered `SYST:ERR?` (twice `-200`), after `:CURSor:MITem?` it did not. But `IXDelta?` is not harmless: it returned
no reply plus `-200`, the same signature. The log cannot rule out that the second `-200` condition or the retry
(a second send of the same query) contributed. Treat both as poison.

**A `-200` plus no reply does not always mean a hang.** `:FUNCtion1:FILTer:HFRequency?` (math function 1 is OFF)
gave `-200,"Execution error"` and no reply, the instrument answered `*IDN?` 2 s later and carried on.
`:FUNCtion<x>:FILTer:TYPe?` answered for F1 to F4. So `-200`-class failures are the symptom of "feature not active", and
some of them freeze the firmware.

**MCP safety design implications.**
- Never send a value-returning query for a feature whose on/off query says OFF. Query the on/off header
  first (`:CURSor?`, `:MEASure?`, `:SEARch?`, `:DECode?`, `:HISTORy?`, `:MTESt?`, `:DVM?`, `:COUNter?`,
  `:FUNCtion<x>?`) and gate the value queries on it.
- Do not retry an unanswered query that left anything other than `-113` in the error queue.
- After any timeout, a late reply may arrive for an earlier request. The USBTMC `bTag` must be checked and stale
  messages discarded (it happened at T+3452 s: a late `0,"No error"` with tag 120 arrived while tag 123 was
  expected, and the next `SYST:ERR?` read returned a zero-length header). That glitch made the scan wrongly mark
  `:MEASure:DITMe<n>` as stalled: those headers are plain `-113` undefined.
- Every unanswered query appends one error-queue entry per attempt (a query sent twice leaves two `-113`).
- A hang needs a physical long-press of the power button. No software recovery exists (abort, device clear, and
  reopen were all tried, USB reset was deliberately not tried).

## 3. State after the power-cycle and later side effects

- Post-boot comparison against the state first recorded for this unit: identical. CH1 on, CH2 to CH4 off, 1 V/div,
  DC, 1 Mohm, 1X, full bandwidth, 0 V offset, 1 us/div, 2 GSa/s, 20M, 20k points, AUTO edge on C1 at 0 V rising,
  `:WAV:WIDT` BYTE, `:WAV:SOUR` C1, error queue empty, `*STB?` and `*ESR?` 0.
- **Side effect of `:WAV:SOUR Cn` on an off channel.** During the WORD/BYTE characterisation, pointing the readout
  at C2, C3 and C4 (all off) left those channels ON. Observed afterwards: `:CHAN1..4:SWIT?` all `ON`, acquisition
  changed to 1 GSa/s, 10M, 10k points (from 2 GSa/s, 20M, 20k). No `:CHANn:SWIT` command was sent by us.
  What the log can and cannot show: in the first run the sequence for C2 was `:WAV:SOUR C2`, `:WAV:WIDT BYTE`,
  read-backs, `:WAV:PRE?` (normal 358 bytes), `:WAV:DATA?` which returned only a 24-byte non-block reply that
  begins `C2:WF DAT2,#90000000` (first 20 bytes seen; the rest was not logged, probably line feeds); the run then
  aborted on a parsing error. The next run started with 10M / 1 GSa/s (C1 + C2 on), so C2 turned on during or
  after that sequence. In the second run C3 and C4 turned on the same way. We never read `:CHANn:SWIT?` between
  the steps, so we **cannot distinguish** "`:WAV:SOUR Cn` alone" from "`:WAV:PRE?`/`:WAV:DATA?` after it". With
  channels on, `:WAV:DATA?` for C2 to C4 returned normal 10,000-sample blocks of the open input (all -1 or 0).
- With the owner's authorisation, exactly three writes restored the found state: `:CHAN2:SWIT OFF`,
  `:CHAN3:SWIT OFF`, `:CHAN4:SWIT OFF`. Each read back OFF with a clean error queue (one stray `-113` for an
  interrupted scan query was present). Acquisition returned by itself to 2.00E+09 / 20M / 2.00E+04, no memory-depth
  write was needed. Final health check: CH1 ON, CH2 to CH4 OFF, 2 GSa/s, 20M, source C1, BYTE, queue empty.
- **Rows collected with four channels on** (T+3189 s to T+3373 s, 85 query rows, flagged
  `collected_with_4_channels_on` in the JSON): DISPlay 13, MEASure 23, SYSTem 22, TIMebase 7, TRIGger 10,
  WAVeform 10. Values in those rows that depend on the acquisition (`:WAVeform:POINt?`, the WAVEDESC table below,
  the 4-channel `:WAVeform:DATA?` block size) reflect 1 GSa/s and 10M, not the found state. Acquisition-dependent
  rows from other subsystems (ACQuire, DVM, COUNter, ...) were taken in the found state (one channel on).
- Rule going forward: never point `:WAV:SOUR` at a source that is not already on.

## 4. WAVEDESC, BYTE and WORD findings

`:WAVeform:PREamble?` returns `#9000000346` + 346 bytes + one LF (358 bytes). Little endian (`COMM_ORDER` 0).
Table decoded field by field against guide Table 1 (EN11G p.754-755). Values are from the four-channel state
(10,000-point frame at 1 GSa/s, 1 us/div); only non-zero reserved fields are listed.

| Offset | Type | Field | BYTE fetch | WORD fetch |
|---|---|---|---|---|
| 0 | char16 | DESCRIPTOR_NAME | WAVEDESC | WAVEDESC |
| 16 | char16 | TEMPLATE_NAME | WAVEACE | WAVEACE |
| 32 | i16 | COMM_TYPE | 0 | 1 |
| 34 | i16 | COMM_ORDER | 0 (LSB) | 0 (LSB) |
| 36 | i32 | WAVE_DESCRIPTOR_LENGTH | 346 | 346 |
| 60 | i32 | WAVE_ARRAY_1 (bytes) | 10000 | 20000 |
| 76 | char16 | INSTRUMENT_NAME | Siglent SDS | Siglent SDS |
| 92 | i32 | reserved | 52651 | 52651 |
| 112 | i32 | reserved | 10000 | 10000 |
| 116 | i32 | WAVE_ARRAY_COUNT (points) | 10000 | 10000 |
| 120 | i32 | reserved | 9998 | 9998 |
| 128 | i32 | reserved | 9999 | 9999 |
| 132 | i32 | FIRST_POINT | 0 | 0 |
| 136 | i32 | DATA_INTERVAL | 1 | 1 |
| 140 | i32 | reserved | -1 | -1 |
| 144 | i32 | READ_FRAMES | 5000000 | 5000000 |
| 148 | i32 | SUM_FRAMES | 1 | 1 |
| 156 | f32 | VERTICAL_GAIN (V/div, no probe factor) | 1 | 1 |
| 160 | f32 | VERTICAL_OFFSET | 0 | 0 |
| 164 | f32 | CODE_PER_DIV | **7680** | **7680** |
| 172 | i16 | ADC_BIT | **16** | **16** |
| 174 | i16 | FRAME_INDEX | -1 | -1 |
| 176 | f32 | HORIZ_INTERVAL (s) | 1.0e-9 | 1.0e-9 |
| 180 | f64 | HORIZ_OFFSET (s) | 0 | 0 |
| 196 | raw48 | reserved | starts with ASCII `V`, rest zero | same |
| 244 | raw48 | reserved | starts with ASCII `S`, rest zero | same |
| 292 | f32 | reserved | 1.0e-9 (equals HORIZ_INTERVAL) | same |
| 316 | i16 x4 | reserved | 0, 0, 0, 1 | same |
| 324 | i16 | TIME_BASE_ENUM | 11 (1 us/div, guide Table 2) | 11 |
| 326 | i16 | VERT_COUPLING | 0 (DC) | 0 |
| 328 | f32 | PROBE_ATTENUATION | 1 | 1 |
| 332 | i16 | FIXED_VERT_GAIN_ENUM | 17 (1 V/div) | 17 |
| 334 | i16 | BW_LIMIT | 0 (off) | 0 |
| 336 | f32 x2 | reserved | 1.0, 0.0 | same |
| 344 | i16 | WAVE_SOURCE | 0 (C1) | 0 |

The reserved fields at 196 and 244 look like unit strings (`V`, `S`); that is an inference, the guide marks them
reserved. The BYTE and WORD descriptors differ only in `COMM_TYPE` and `WAVE_ARRAY_1`.

**Data blocks.** `:WAVeform:DATA?` returns `#` + digit count + decimal length (`#510000` for 10,000 bytes,
`#520000` for 20,000, `#540000` for 40,000 at 20k points), then the payload, then **two** LF bytes (`0A 0A`).
Parse by the declared length. `:WAVeform:BYTeorder?` exists and returned `LSB`.

**WORD samples.** 16-bit, little endian, 12-bit codes **left aligned** (shifted by 4): the low nibble was 0 in all
30,000 words of three fetches, every value was a multiple of 16, values ranged from -192 to +160 on the open input.
Reading the same words big endian gives nonsense (range -32768 to 28927). This agrees with the guide's prose
("left aligned, the lower bit is zero filled") and disagrees with the guide's own Python sample, which treats the
word as right aligned.

**BYTE samples.** Signed 8 bit, all -1 or 0 on the open input, consistent with the WORD value shifted right by 8
(16-code steps land in -1 or 0). Scaling follows `CODE_PER_DIV` 7680 for 16-bit words, so BYTE is 7680/256 = 30
codes/div and WORD is 7680 codes/div (480 codes/div of true 12-bit data times 16). The descriptor reports
ADC_BIT 16 and CODE_PER_DIV 7680 in both widths, so a reader must use COMM_TYPE to know the width.
Voltage = code x (VERTICAL_GAIN / CODE_PER_DIV) - VERTICAL_OFFSET for WORD; for BYTE multiply the code by 256 first
(or use 30 codes/div).

These are statistics of **different acquisitions** of the open input (no `:TRIGger:STOP`, the scope was free
running), not a sample-by-sample comparison. The two WORD sets and two BYTE sets are mutually consistent.

**Other.** `:WAVeform:MAXPoint?` = 5000000. `:WAVeform:POINt?` read `0` at first contact (probe findings),
`5000000` in later runs, we never wrote it. `:WAVeform:SEQuence?` = `4294967295,1`. 10,000 points arrive in about
160 ms, 20,000 in about 175 to 210 ms, so latency is dominated by the scope. Memory depth, timebase and
point count were not changed, so transfers beyond 20 kpts were not tested.

## 5. Per-subsystem summary

Counts are headers with a query form, answered / total, from the JSON.

| Subsystem | Result |
|---|---|
| Common (`*`) | `*IDN?`, `*OPC?` documented and answered. Undocumented but working: `*ESR?`, `*STB?`, `*OPT?` (eleven zeros), `*SRE?`, `*ESE?`, `*CLS`, `:SYSTem:ERRor?`, `:SYSTem:ERRor:NEXT?`, `:SYSTem:VERSion?` (1999.0). `*RST` write-only, `*TST?` and `*CAL?` not sent. |
| Root | `:PRINt? PNG,NORMal` answers a bare PNG (20,700 bytes, no `#` header). `:FORMat:DATA?` answers `CUSTOM,3` (guide shows `CUSTom,<n>`). `:AUToset` write-only. |
| ACQuire | 12 of 12 queries. `:ACQuire:RESolution?` answers `16Bits` although the guide lists `{8Bits|10Bits}` for SDS2000X Plus only. `:ACQuire:NUMACq?` answers a live counter. |
| CHANnel | 14 of 14, all four channels. |
| TIMebase | 7 of 7. |
| TRIGger | 242 of 242 query headers answered, including all non-edge trigger types (slope, pulse, video, window, interval, dropout, runt, pattern, qualified, delay, Nth edge, setup/hold, IIC, SPI, UART, CAN, LIN, FlexRay, CAN FD, IIS, SENT). Settings of inactive trigger types are readable. `:TRIGger:FREQuency?` answers `0.00E+00` with no signal. |
| WAVeform | 10 of 10. |
| DISPlay | 13 of 13 queries. `:DISPlay:HIDemenu` is set-only. |
| MEASure | Config queries answered (mode, simple source, thresholds, strategy, gate, advanced line number, statistics config, `P<n>:TYPE/SOURce1/SOURce2` which show `***` when unused). `:MEASure:DITMe<n>:*` undefined. Value queries (`SIMPle:VALue?`, `ADVanced:P<n>:VALue/STATistics/SHIStory`) not sent. |
| CURSor | 4 answered (`:CURSor?`, `TAGStyle`, `XREFerence`, `YREFerence`), 2 hang, 52 not sent. |
| DECode | 88 of 90 query headers answered (both buses, all protocols). `:DECode:BUS<n>:RESult` and `:DECode:LIST<n>:RESult` not sent. |
| SEARch | 31 answered. `:SEARch:COUNt?`, `:SEARch:EVENt?` not sent. |
| FUNCtion (math/FFT) | 37 answered over F1 to F4. `FILTer:HFRequency?` gave `-200`; `LFRequency?` not sent. `:FUNCtion<x>:FFT:SEARch:RESult?` not sent. |
| DVM / COUNter | Config answered. `:COUNter:CURRent?` answered `0.00E+00` with the counter OFF and `:COUNter:STATistics:VALue?` answered `OFF` (no hang). `:DVM:CURRent?` not sent in this run (answered `0.00E+00` in the first probe). |
| DIGital | 13 of 13 answered. `:DIGital:D<d>?` returns `SUPPORT_OFF` (no digital probe). |
| HISTORy | 3 answered (`:HISTORy?`, `INTERval?`, `PLAY?` = `AUTO`, not in the guide's enumeration). `LIST`, `FRAMe`, `TIME` not sent. |
| MEMory / REF | All answered for M1 to M4 and REFA to REFD (note the letter suffix, not digits). |
| MTEst | 9 answered; `:MTESt:COUNt?` not sent. |
| SAVE / RECall | Set-only (11 commands), never sent. |
| SYSTem | 19 answered. `:SYSTem:EDUMode?` returns extra fields beyond the guide (`IMPedance`, `LANConfig`, `TOUChshutdown`, `DEFaultWeb`). `:SYSTem:SELFCal?` not sent. `:SYSTem:NSTorage?` answered (redacted). |
| WGEN | All six SDG-style queries answered, see section 7. |
| METEr | Handheld-only, not sent. |

## 6. Guide vs. this firmware

1. `:MEASure:DITMe<n>:EDGE1/EDGE2/SLOPe1/SLOPe2/THReshold1` are in the guide (new in E11G) but undefined here
   (`-113`). This firmware (1.2.3.4) predates them; `THReshold2` was not sent after a stale-reply glitch.
2. `:CURSor:IXDelta?` and `:CURSor:MITem?`: documented, accepted by the parser, but freeze or error when the cursor
   function is off (section 2).
3. `:FUNCtion<x>:FILTer:HFRequency?`: `-200`, no reply, with the filter operator not selected.
4. WGEN: the guide describes SDG-style commands; those work (`C1:BSWV?` etc.). The tree-style `:WGEN:*` spellings tried
   earlier are undefined. `*OPT?` reports no options yet the generator subsystem answers, so the `*OPT?` zeros do not
   prove the generator is absent. Output state is `OFF`; whether the licence permits enabling it is untested.
5. `:ACQuire:RESolution?` answers on the HD (guide: SDS2000X Plus).
6. `:HISTORy:PLAY?` returns `AUTO`; `:DIGital:D<d>?` returns `SUPPORT_OFF`; `:FORMat:DATA?` returns upper-case
   `CUSTOM,3`; `:SYSTem:EDUMode?` returns extra items; `:MEASure:ADVanced:P<n>:SOURce1/2?` return `***` when unused.
7. `:WAVeform:PREamble?` / `DATA?` header conventions match the guide (`#9` fixed for PRE, variable digits for DATA,
   `0A 0A` trailer). In BYTE mode the descriptor still says ADC_BIT 16 and CODE_PER_DIV 7680. FRAME_INDEX is -1 (the
   guide says default 1). READ_FRAMES equals MAXPoint (5000000) with sequence off.
8. WORD 12-bit codes are left aligned, little endian, matching the guide prose and contradicting the guide's Python.
9. `:MTESt:TYPE` is printed in the guide without a `?` in its query syntax; the query form works.
10. `:WAVeform:SOURce` on an off channel enables it (section 3); the guide documents no side effect.
11. `:WAVeform:DATA?` on a still-off channel returned a 24-byte legacy-style non-block reply, not an error.
12. Many documented query headers are accepted for features that are off, but a few (cursor, filter) are not. The
    guide gives no indication which.
13. Undocumented but working: `*ESR?`, `*STB?`, `*OPT?`, `*SRE?`, `*ESE?`, `*CLS`, `:SYSTem:ERRor?`.

## 7. WGEN (SDG-style) replies, redacted

| Query | Reply |
|---|---|
| `C1:BSWV?` (also `C1:BaSic_WaVe?`) | `C1:BSWV WVTP,SINE,FRQ,1000HZ,PERI,0.001S,AMP,3V,AMPVRMS,1.0605Vrms,MAX_OUTPUT_AMP,6V,OFST,0V,HLEV,1.5V,LLEV,-1.5V,PHSE,0` |
| `C1:OUTP?` | `C1:OUTP OFF,LOAD,HZ,PLRT,NOR` |
| `C1:ARWV?` | `C1:ARWV INDEX,2,NAME,StairUp` |
| `C1:SYNC?` | `C1:SYNC OFF,TYPE,CH1` |
| `VOLTPRT?` | `ON` |
| `STL?` | `STL M10, ExpFal, M11, ExpRise, ...` (built-in arbitrary waveform list) |

The 1 kHz, 3 Vpp sine setting is the generator's idle configuration (possibly the probe-compensation or default
setting). Output is OFF. Enabling it is a write and was not tested.

## 8. Prioritised feature list for the MCP

### (i) Safe to expose now (verified headers, read and write forms exist per the guide)

1. Identity and health: `*IDN?`, `*OPT?`, `*STB?`, `*ESR?`, `SYST:ERR?` (drain), `*CLS`.
2. Acquisition: `:ACQuire:TYPE`, `MODE`, `MDEPth`, `SRATe`, `POINts`, `NUMACq`, `MMANagement`, `SEQuence`, `SEQuence:COUNt`.
3. Channels 1 to 4: `:CHANnel<n>:SWITch`, `SCALe`, `OFFSet`, `COUPling`, `IMPedance`, `PROBe`, `BWLimit`, `INVert`, `UNIT`,
   `SKEW`, `LABel`, `VISible`.
4. Timebase: `:TIMebase:SCALe`, `DELay`, `REFerence`, `REFerence:POSition`, `WINDow`, `WINDow:SCALe`, `WINDow:DELay`.
5. Trigger: `:TRIGger:MODE`, `TYPE`, `STATus`, `FREQuency`, and per-type `:TRIGger:EDGE:*` (`SOURce`, `SLOPe`, `LEVel`,
   `COUPling`, `HLDTime`, `HOLDoff`, `IMPedance`, ...); other trigger types are readable (242 headers answered).
6. Waveform transfer: `:WAVeform:SOURce`, `WIDTh`, `STARt`, `POINt`, `INTerval`, `MAXPoint`, `BYTeorder`, `PREamble`, `DATA`, `SEQuence`
   (only for sources that are already on).
7. Screenshot: `:PRINt? PNG,NORMal` (bare PNG, 1.8 s).
8. Display and system config: `:DISPlay:*` (13), `:SYSTem:DATE/TIME/LANGuage/BUZZer/CLOCk/REMote/...` readbacks.
9. Measure configuration: `:MEASure:MODE`, `SIMPle:SOURce`, `THReshold:*`, `ASTRategy:*`, `GATE:*`, `ADVanced:P<n>:TYPE/SOURce1`.
10. Math/FFT configuration: `:FUNCtion<x>:OPERation`, `SOURce1/2`, `SCALe`, `POSition`, `FFT:*` (except FILTer frequencies).
11. Memory and reference traces: `:MEMory<m>:*`, `:REF<r>:*` (r = A to D).
12. Decode and trigger-bus configuration: `:DECode:BUS<n>:*` for both buses (88 headers), `:SEARch:*` config.
13. Counter and DVM configuration and the counter readout: `:COUNter`, `:COUNter:SOURce`, `:COUNter:CURRent?`.
14. Generator readback (SDG-style): `C1:BSWV?`, `C1:OUTP?`, `C1:ARWV?`, `STL?`, `C1:SYNC?`, `VOLTPRT?`.

### (ii) Needs the feature switched on before values can be read

For each, the gate is the on/off query; the value queries were deliberately **not sent** in this run.

| Feature | On/off query (answered, currently OFF) | Value queries not sent |
|---|---|---|
| Cursors | `:CURSor?` | all `:CURSor:*` value/position queries (52 not sent), `:CURSor:IXDelta?`, `:CURSor:MITem?` (hang) |
| Measurements | `:MEASure?`, `:MEASure:ADVanced:P<n>?` | `:MEASure:SIMPle:VALue? <item>` (every item incl. `ALL`), `:MEASure:ADVanced:P<n>:VALue?`, `:STATistics? <type>`, `:SHIStory?` |
| Search | `:SEARch?` | `:SEARch:COUNt?`, `:SEARch:EVENt?` |
| Decode | `:DECode?`, `:DECode:LIST?` | `:DECode:BUS<n>:RESult?`, `:DECode:LIST<n>:RESult?` |
| History | `:HISTORy?` | `:HISTORy:LIST?`, `:FRAMe?`, `:TIME?` |
| Mask test | `:MTESt?` | `:MTESt:COUNt?` |
| DVM | `:DVM?` | `:DVM:CURRent?` (the first probe got `0.00E+00` with DVM off) |
| FFT peaks | `:FUNCtion<x>?` | `:FUNCtion<x>:FFT:SEARch:RESult?`, `:FUNCtion<x>:FILTer:HFRequency?`/`LFRequency?` (need the filter operator) |
| Counter statistics | `:COUNter:STATistics?` | none; `:COUNter:CURRent?` and `STATistics:VALue?` answered while OFF |

### (iii) Absent or unusable on this unit

- `:MEASure:DITMe<n>:*` (delta-time items): undefined on firmware 1.2.3.4.
- Tree-style `:WGEN:*`: undefined (SDG-style is the real surface).
- Digital channels: `:DIGital:D<d>?` returns `SUPPORT_OFF`; no digital probe.
- Self-calibration status `:SYSTem:SELFCal?` and `*TST?`/`*CAL?`: not sent on purpose.
- METEr (multimeter): handheld models only.
- Anything option-gated cannot be judged from `*OPT?` (all zeros): serial decoders and all trigger and decode
  families answered anyway, so licensing is not visible through SCPI.
- Not tested at all: writes, set-only commands (43), save/recall, memory depth above 20M, sequence mode, history frames.

## 9. What was not done

- No set-command or action query was tested. The three `:CHANn:SWIT OFF` writes were a restore, and `:WAV:SOUR` /
  `:WAV:WIDT` were set and restored.
- Value queries for cursors, measurements, search, decode, history, mask test and FFT peaks, and all cursor sub-queries
  after the hang.
- Large transfers beyond 20 kpts, `:WAVeform:SEQuence` frames, `:WAVeform:BYTeorder MSB`.
- `:PRINt? BMP` (about 1.8 MB, not needed).
- The raw logs and scan scripts stay in the scratch area outside the repository.
